from __future__ import annotations

"""The query primitives: ``find`` (unique keys), ``ancestors``, ``descendants``, edge handles and ``Schema.edge``."""
from dataclasses import replace
from unittest import TestCase
from uuid import UUID, uuid4

from graph_testmodel import (
    Account, AccountType, Category, CategoryKind, Group, Membership, Person, Transaction, build_schema,
)
from graph_smallmodel import Folder, Mate, Pair
from graph_world import make_world

from budgie.graph import Edge, Graph, Node, Ref, Schema, SchemaError, edge, node

PARENT = edge(Category, "parent")


@node
class Part(Node):
    """A part that needs other parts: a collection edge to its own type (a DAG)."""

    name: str
    needs: tuple[Ref[Part], ...] = ()


def tree() -> tuple[Graph, dict[str, Category]]:
    """Expense > Food > Groceries > Fruit, Food > Coffee, and Income > Pay."""
    schema = build_schema()
    food = Category("Food", "", CategoryKind.EXPENSE)
    groceries = Category("Groceries", "", food.id)
    coffee = Category("Coffee", "", food.id)
    fruit = Category("Fruit", "", groceries.id)
    pay = Category("Pay", "", CategoryKind.INCOME)
    graph, _ = Graph.empty(schema).commit(put=[food, groceries, coffee, fruit, pay])
    return graph, {"food": food, "groceries": groceries, "coffee": coffee, "fruit": fruit, "pay": pay}


class TestFind(TestCase):
    def test_finds_the_record_by_its_unique_key(self):
        w = make_world()
        self.assertEqual(w.graph.find(Account, owner=w.person.id, name="Chequing"), w.account)

    def test_the_key_is_normalized_like_the_index_does(self):
        w = make_world()
        self.assertEqual(w.graph.find(Account, owner=w.person.id, name="  CHEQUING "), w.account)

    def test_none_is_a_value_of_the_key(self):
        w = make_world()
        self.assertEqual(w.graph.find(Account, owner=None, name="joint"), w.shared)
        self.assertIsNone(w.graph.find(Account, owner=None, name="Chequing"))

    def test_a_plain_uuid_finds_like_an_id(self):
        w = make_world()
        self.assertEqual(w.graph.find(Account, owner=UUID(int=w.person.id.int), name="Chequing"), w.account)

    def test_no_match_is_none(self):
        w = make_world()
        self.assertIsNone(w.graph.find(Account, owner=w.person.id, name="Nope"))
        self.assertIsNone(w.graph.find(Account, owner=uuid4(), name="Chequing"))

    def test_the_names_must_be_exactly_one_unique_key(self):
        w = make_world()
        for bad in ({"name": "Chequing"}, {"owner": None}, {"owner": None, "name": "x", "type": 1}, {}):
            with self.subTest(bad=bad), self.assertRaisesRegex(TypeError, "unique key"):
                w.graph.find(Account, **bad)
        with self.assertRaisesRegex(TypeError, "keys: none"):
            w.graph.find(Person, name="Ana")

    def test_the_order_of_the_names_does_not_matter(self):
        w = make_world()
        self.assertEqual(w.graph.find(Category, name="food", parent=CategoryKind.EXPENSE), w.food)

    def test_it_follows_edits_and_deletes(self):
        w = make_world()
        renamed, _ = w.graph.commit(put=[replace(w.account, name="Everyday")])
        self.assertIsNone(renamed.find(Account, owner=w.person.id, name="Chequing"))
        self.assertEqual(renamed.find(Account, owner=w.person.id, name="everyday").id, w.account.id)
        gone, _ = renamed.commit(delete=[w.person])  # the owner cascades
        self.assertIsNone(gone.find(Account, owner=w.person.id, name="everyday"))

    def test_an_unregistered_type_is_a_key_error(self):
        w = make_world()
        with self.assertRaises(KeyError):
            w.graph.find(int, name="x")  # type: ignore[type-var]

    def test_it_is_one_probe_of_the_index_not_a_scan(self):
        w = make_world()
        many, _ = w.graph.commit(put=[Account(f"a{i}", AccountType.CARD, True, None, w.person.id) for i in range(300)])
        calls = []
        original = type(many.index).lookup_key

        class Spy(type(many.index)):
            def lookup_key(self, *args):
                calls.append(args)
                return original(self, *args)

        spy = Graph(many.schema, dict(many._maps), Spy(many.index.ids, many.index.slots))
        self.assertIsNotNone(spy.find(Account, owner=w.person.id, name="a150"))
        self.assertEqual(len(calls), 1)


class TestAncestors(TestCase):
    def test_nearest_first_and_stops_below_the_kind(self):
        graph, c = tree()
        self.assertEqual(graph.ancestors(c["fruit"], PARENT), (c["groceries"].id, c["food"].id))
        self.assertEqual(graph.ancestors(c["fruit"].id, PARENT), (c["groceries"].id, c["food"].id))
        self.assertEqual(graph.ancestors(c["food"], PARENT), ())

    def test_the_three_ways_to_name_the_edge_agree(self):
        graph, c = tree()
        edge_object = next(e for e in graph.schema.edges_of(Category) if e.field == "parent")
        answers = {graph.ancestors(c["fruit"], via) for via in (PARENT, (Category, "parent"), edge_object)}
        self.assertEqual(len(answers), 1)

    def test_an_unknown_record_is_a_key_error(self):
        graph, _ = tree()
        with self.assertRaises(KeyError):
            graph.ancestors(uuid4(), PARENT)

    def test_an_edge_that_leaves_its_type_is_refused(self):
        graph, c = tree()
        w = make_world()
        with self.assertRaisesRegex(ValueError, "does not point at"):
            w.graph.ancestors(w.t1, edge(Transaction, "account"))

    def test_it_reads_only_the_way_up(self):
        graph, c = tree()
        more, _ = graph.commit(put=[Category(f"x{i}", "", c["coffee"].id) for i in range(200)])
        reads = []
        original = Graph.get

        class Spy(Graph):
            def get(self, node_type, id):
                reads.append(id)
                return original(self, node_type, id)

        spy = Spy(more.schema, dict(more._maps), more.index)
        spy.ancestors(c["fruit"], PARENT)
        self.assertEqual(len(reads), 3)  # fruit, groceries, food


class TestDescendants(TestCase):
    def test_level_by_level_with_ids_ordered_inside_a_level(self):
        graph, c = tree()
        found = graph.descendants(c["food"], PARENT)
        self.assertEqual(found[:2], tuple(sorted((c["groceries"].id, c["coffee"].id), key=lambda i: i.int)))
        self.assertEqual(found[2:], (c["fruit"].id,))
        self.assertEqual(graph.descendants(c["fruit"], PARENT), ())

    def test_an_enum_member_is_a_start(self):
        graph, c = tree()
        self.assertEqual(set(graph.descendants(CategoryKind.EXPENSE, PARENT)),
                         {c["food"].id, c["groceries"].id, c["coffee"].id, c["fruit"].id})
        self.assertEqual(graph.descendants(CategoryKind.INCOME, PARENT), (c["pay"].id,))
        self.assertEqual(graph.descendants(CategoryKind.TRANSFER, PARENT), ())

    def test_a_member_of_an_enum_the_edge_cannot_hold_is_refused(self):
        graph, _ = tree()
        with self.assertRaisesRegex(ValueError, "may hold"):
            graph.descendants(AccountType.CARD, PARENT)

    def test_each_node_once_and_never_the_start(self):
        graph, c = tree()
        found = graph.descendants(c["food"], PARENT)
        self.assertEqual(len(found), len(set(found)))
        self.assertNotIn(c["food"].id, found)

    def test_it_follows_a_move(self):
        graph, c = tree()
        moved, _ = graph.commit(put=[replace(c["groceries"], parent=c["pay"].id)])
        self.assertEqual(set(moved.descendants(c["pay"], PARENT)), {c["groceries"].id, c["fruit"].id})
        self.assertEqual(moved.descendants(c["food"], PARENT), (c["coffee"].id,))
        self.assertEqual(moved.ancestors(c["fruit"], PARENT), (c["groceries"].id, c["pay"].id))

    def test_it_asks_the_index_and_never_reads_unrelated_records(self):
        graph, c = tree()
        more, _ = graph.commit(put=[Category(f"x{i}", "", c["pay"].id) for i in range(500)])
        reads = []
        original = Graph.get

        class Spy(Graph):
            def get(self, node_type, id):
                reads.append(id)
                return original(self, node_type, id)

        spy = Spy(more.schema, dict(more._maps), more.index)
        self.assertEqual(len(spy.descendants(c["food"], PARENT)), 3)
        self.assertLessEqual(len(reads), 1)  # only the start is checked to exist

    def test_an_optional_parent_ends_the_chain_and_a_collection_makes_a_dag(self):
        small = Schema(nodes={"part": Part, "folder": Folder, "pair": Pair, "mate": Mate},
                       namespaces={"part": UUID(int=1), "folder": UUID(int=2), "pair": UUID(int=3),
                                   "mate": UUID(int=4)})
        top = Part("top")
        middle_a, middle_b = Part("a", (top.id,)), Part("b", (top.id,))
        base = Part("base", (middle_a.id, middle_b.id))
        graph, _ = Graph.empty(small).commit(put=[base, middle_a, middle_b, top])
        needs = edge(Part, "needs")
        above = graph.ancestors(base, needs)
        self.assertEqual(above[:2], tuple(sorted((middle_a.id, middle_b.id), key=lambda i: i.int)))
        self.assertEqual(above[2:], (top.id,))  # the shared ancestor once, after its children
        self.assertEqual(set(graph.descendants(top, needs)), {middle_a.id, middle_b.id, base.id})
        # base needs a and top, and a needs top: base is below top on two paths of different length
        short = Part("short", (middle_a.id, top.id))
        more, _ = graph.commit(put=[short])
        found = more.descendants(top, needs)
        self.assertEqual(sorted(found, key=lambda i: i.int), sorted({middle_a.id, middle_b.id, base.id, short.id}, key=lambda i: i.int))
        self.assertEqual(len(found), len(set(found)))
        root = Folder("root")
        leaf = Folder("leaf", root.id)
        graph, _ = Graph.empty(small).commit(put=[root, leaf])
        self.assertEqual(graph.ancestors(leaf, edge(Folder, "parent")), (root.id,))
        self.assertEqual(graph.ancestors(root, edge(Folder, "parent")), ())
        with self.assertRaisesRegex(ValueError, "does not point at"):  # a cycle across two types
            graph.ancestors(root, edge(Pair, "partner"))


class TestEdgeHandles(TestCase):
    def test_a_handle_is_the_pair_and_is_checked_at_once(self):
        handle = edge(Transaction, "account")
        self.assertEqual(handle, (Transaction, "account"))
        self.assertEqual((handle.source, handle.field), (Transaction, "account"))
        with self.assertRaisesRegex(SchemaError, "no field 'acount'"):
            edge(Transaction, "acount")
        with self.assertRaisesRegex(SchemaError, "must be a node type"):
            edge(int, "real")  # type: ignore[arg-type]
        with self.assertRaisesRegex(SchemaError, "no field 'id'"):
            edge(Transaction, "id")

    def test_the_schema_resolves_a_handle_to_its_edge(self):
        schema = build_schema()
        found = schema.edge(edge(Transaction, "account"))
        self.assertIsInstance(found, Edge)
        self.assertEqual((found.source, found.field, found.targets), (Transaction, "account", (Account,)))
        self.assertIs(schema.edge(found), found)
        self.assertIs(schema.edge((Transaction, "account")), found)

    def test_a_field_that_is_not_a_reference_is_not_an_edge(self):
        schema = build_schema()
        with self.assertRaisesRegex(KeyError, "holds no reference"):
            schema.edge(edge(Transaction, "description"))
        with self.assertRaisesRegex(KeyError, "not a registered node type"):
            schema.edge((int, "x"))
        with self.assertRaisesRegex(KeyError, "no field"):
            schema.edge((Transaction, "nothing"))

    def test_referrers_takes_a_handle_and_refuses_a_name_that_is_no_edge(self):
        w = make_world()
        self.assertEqual(w.graph.referrers(w.t1.id, via=edge(Membership, "transaction")), {w.member.id})
        with self.assertRaises(KeyError):
            w.graph.referrers(w.t1.id, via=(Membership, "source"))

    def test_key_fields(self):
        schema = build_schema()
        self.assertEqual(schema.key_fields(Account), (("owner", "name"),))
        self.assertEqual(schema.key_fields(Group), ())
