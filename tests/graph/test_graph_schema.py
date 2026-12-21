"""The Schema: what it derives from the declarations, and every mistake it refuses when it is built."""
from dataclasses import dataclass
from enum import Enum
from unittest import TestCase
from uuid import UUID

from graph_testmodel import (
    NAMESPACES, Account, AccountType, Categorization, Category, CategoryGoal, CategoryKind, Group, GroupGoal,
    Membership, Person, RegexSpec, Rule, Spec, Transaction, build_schema,
)

from budgie.graph import Node, OnDelete, Ref, Schema, SchemaError, node, ref, field, norm


class StrayEnum(Enum):
    ONE = 1


def ns(n: int) -> UUID:
    return UUID(int=n)


class TestIntrospection(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.schema = build_schema()

    def test_types_and_names_both_ways(self):
        s = self.schema
        self.assertEqual(s.types[0], Person)
        self.assertEqual(len(s.types), 10)
        self.assertEqual(s.name_of(Membership), "membership")
        self.assertIs(s.node_type("membership"), Membership)
        self.assertEqual(s.name_of(CategoryKind), "category_kind")
        self.assertIs(s.enum_type("category_kind"), CategoryKind)
        self.assertEqual(s.name_of(RegexSpec), "regex_spec")
        self.assertIs(s.value_type("regex_spec"), RegexSpec)
        self.assertEqual(s.namespace_of(Account), NAMESPACES["account"])
        self.assertEqual(s.namespace_of(CategoryKind), NAMESPACES["category_kind"])
        with self.assertRaises(KeyError):
            s.name_of(int)
        with self.assertRaises(KeyError):
            s.namespace_of(RegexSpec)  # values have no namespace

    def test_fields_identity_unique(self):
        s = self.schema
        self.assertEqual([f.name for f in s.fields(Rule)], ["category", "spec", "limits", "priority"])
        self.assertEqual(s.identity(Categorization), ("transaction",))
        self.assertEqual(s.identity(Person), ())
        self.assertEqual(s.unique(Account)[0].fields, ("owner", "name"))
        self.assertEqual(s.unique(Person), ())
        with self.assertRaises(KeyError):
            s.fields(RegexSpec)  # type: ignore[arg-type]

    def test_the_mappings_are_read_only(self):
        with self.assertRaises(TypeError):
            self.schema.nodes["x"] = Person  # type: ignore[index]

    def edge(self, cls, name):
        return next(e for e in self.schema.edges_of(cls) if e.field == name)

    def test_the_derived_policies(self):
        # required -> cascade, listed
        e = self.edge(Transaction, "account")
        self.assertEqual((e.policy, e.in_identity, e.silent, e.optional, e.overridden),
                         (OnDelete.CASCADE, False, False, False, False))
        # identity -> cascade, silent
        for cls, name in ((Categorization, "transaction"), (Membership, "group"), (Membership, "transaction"),
                          (CategoryGoal, "target"), (GroupGoal, "group")):
            e = self.edge(cls, name)
            self.assertEqual((e.policy, e.silent), (OnDelete.CASCADE, True), (cls, name))
        # optional -> unlink
        for cls, name in ((Categorization, "matched_rule"), (Rule, "category")):
            e = self.edge(cls, name)
            self.assertEqual((e.policy, e.optional, e.silent), (OnDelete.UNLINK, True, False), (cls, name))
        # required, not in identity -> cascade (lists the categorization)
        self.assertEqual(self.edge(Categorization, "target").policy, OnDelete.CASCADE)
        self.assertFalse(self.edge(Categorization, "target").silent)

    def test_the_override_is_the_only_one_and_is_flagged(self):
        overridden = [(e.source, e.field) for cls in self.schema.types for e in self.schema.edges_of(cls)
                      if e.overridden]
        self.assertEqual(overridden, [(Account, "owner")])
        e = self.edge(Account, "owner")
        self.assertEqual((e.policy, e.optional), (OnDelete.CASCADE, True))

    def test_union_targets(self):
        e = self.edge(Category, "parent")
        self.assertEqual((e.targets, e.enums, e.is_union), ((Category,), (CategoryKind,), True))
        self.assertFalse(self.edge(Transaction, "account").is_union)

    def test_edges_into_a_node_type_and_into_an_enum(self):
        s = self.schema
        into_category = {(e.source, e.field) for e in s.edges_into(Category)}
        self.assertEqual(into_category, {(Category, "parent"), (Rule, "category"), (Categorization, "target"),
                                         (CategoryGoal, "target")})
        # the enum is a target too: "what is filed under EXPENSE" is a lookup of these fields
        self.assertEqual({(e.source, e.field) for e in s.edges_into(CategoryKind)}, into_category)
        self.assertEqual({(e.source, e.field) for e in s.edges_into(Person)}, {(Account, "owner")})
        self.assertEqual(s.edges_into(GroupGoal), ())
        with self.assertRaises(KeyError):
            s.edges_into(int)

    def test_indexed_fields_are_references_unique_fields_and_extras(self):
        s = self.schema
        self.assertEqual(s.indexed_fields(Transaction), ("account", "external_id"))
        self.assertEqual(s.indexed_fields(Account), ("owner", "name"))
        self.assertEqual(s.indexed_fields(Person), ())
        self.assertEqual(s.indexed_fields(Categorization), ("transaction", "target", "matched_rule"))

    def test_the_only_cycle_is_the_category_parent(self):
        s = self.schema
        self.assertEqual(s.cyclic_components, ((Category,),))
        self.assertEqual({(e.source, e.field) for e in s.cyclic_edges}, {(Category, "parent")})
        self.assertTrue(s.needs_cycle_check(self.edge(Category, "parent")))
        self.assertFalse(s.needs_cycle_check(self.edge(Transaction, "account")))
        # Rule.category points into the component but is not inside it: no cycle can pass through it
        self.assertFalse(s.needs_cycle_check(self.edge(Rule, "category")))


# ---- a small schema with a cycle across two types and a collection --------------------------------

@node
class Tag(Node):
    name: str


@node
class Doc(Node):
    title: str
    tags: frozenset[Ref[Tag]] = frozenset()
    related: tuple[Ref[Tag], ...] = field(default=())
    pinned: Ref[Tag] | None = ref(on_delete=OnDelete.CASCADE, default=None)
    guarded: Ref[Tag] | None = ref(on_delete=OnDelete.RESTRICT, default=None)


@node
class Slot(Node, identity=("tag",)):
    tag: Ref[Tag] | None


@node
class Left(Node):
    right: Ref[Right] | None = None


@node
class Right(Node):
    left: Ref[Left]
    other: Ref[Tag] | None = None


@node
class Solo(Node):
    boss: Ref[Solo] | None = None


def small(**overrides) -> Schema:
    arguments = {"nodes": {"tag": Tag, "doc": Doc}, "namespaces": {"tag": ns(1), "doc": ns(2)}}
    arguments.update(overrides)
    return Schema(**arguments)


class TestSmallSchema(TestCase):
    def test_collections_unlink_and_overrides_apply(self):
        schema = small()
        edges = {e.field: e for e in schema.edges_of(Doc)}
        self.assertEqual((edges["tags"].policy, edges["tags"].many), (OnDelete.UNLINK, True))
        self.assertEqual((edges["related"].policy, edges["related"].many), (OnDelete.UNLINK, True))
        self.assertEqual((edges["pinned"].policy, edges["pinned"].overridden), (OnDelete.CASCADE, True))
        self.assertEqual(edges["guarded"].policy, OnDelete.RESTRICT)
        self.assertEqual(schema.cyclic_components, ())

    def test_an_optional_identity_reference_still_cascades_silently(self):
        # Identity wins over "optional -> unlink": a slot with no tag and a slot with one are different nodes.
        schema = Schema(nodes={"tag": Tag, "slot": Slot}, namespaces={"tag": ns(1), "slot": ns(2)})
        (edge,) = schema.edges_of(Slot)
        self.assertEqual((edge.policy, edge.optional, edge.silent), (OnDelete.CASCADE, True, True))

    def test_a_cycle_across_two_types_is_found(self):
        schema = Schema(nodes={"tag": Tag, "left": Left, "right": Right},
                        namespaces={"tag": ns(1), "left": ns(2), "right": ns(3)})
        self.assertEqual(schema.cyclic_components, ((Left, Right),))
        self.assertEqual({(e.source, e.field) for e in schema.cyclic_edges}, {(Left, "right"), (Right, "left")})
        self.assertFalse(schema.needs_cycle_check(schema.edges_of(Right)[1]))  # Right.other -> Tag

    def test_a_self_reference_is_a_cycle_component_of_one(self):
        schema = Schema(nodes={"solo": Solo}, namespaces={"solo": ns(1)})
        self.assertEqual(schema.cyclic_components, ((Solo,),))

    def test_an_unlinked_collection_may_be_indexed_only_by_its_elements_not_as_a_field(self):
        with self.assertRaisesRegex(SchemaError, "collection or a value"):
            small(indexes={"doc": ("tags",)})


class TestRefusals(TestCase):
    """Each check is built to fail alone: the valid schema is changed in exactly one way."""

    def refused(self, text, **overrides):
        with self.assertRaisesRegex(SchemaError, text):
            build_schema(**overrides)

    def test_a_reference_to_an_unregistered_node_type(self):
        self.refused(r"Transaction.account: references Account, which is not a registered node type",
                     nodes={k: v for k, v in build_schema().nodes.items() if k != "account"},
                     namespaces={k: v for k, v in NAMESPACES.items() if k != "account"})

    def test_an_enum_used_in_a_field_must_be_registered(self):
        enums = {k: v for k, v in build_schema().enums.items() if k != "account_type"}
        self.refused(r"Account.type: uses enum AccountType, which is not registered", enums=enums,
                     namespaces={k: v for k, v in NAMESPACES.items() if k != "account_type"})

    def test_an_enum_used_only_as_a_reference_target_must_be_registered(self):
        enums = {k: v for k, v in build_schema().enums.items() if k != "category_kind"}
        self.refused(r"Category.parent: uses enum CategoryKind, which is not registered", enums=enums,
                     namespaces={k: v for k, v in NAMESPACES.items() if k != "category_kind"})

    def test_a_value_type_used_in_a_field_must_be_registered(self):
        values = {k: v for k, v in build_schema().values.items() if k != "amount_limit"}
        self.refused(r"Rule.limits: uses value type AmountLimit, which is not registered", values=values)

    def test_a_value_type_used_only_inside_another_value_must_be_registered(self):
        values = {k: v for k, v in build_schema().values.items() if k != "regex_spec"}
        self.refused(r"uses value type RegexSpec, which is not registered", values=values)

    def test_every_node_type_and_enum_needs_a_namespace(self):
        for missing in ("transaction", "goal_unit"):
            with self.subTest(missing=missing):
                self.refused(f"no namespace for {missing}",
                             namespaces={k: v for k, v in NAMESPACES.items() if k != missing})

    def test_a_namespace_for_nothing_is_refused(self):
        self.refused("namespace given for ghost", namespaces={**NAMESPACES, "ghost": ns(99)})

    def test_two_names_cannot_share_a_namespace(self):
        self.refused("same namespace", namespaces={**NAMESPACES, "person": NAMESPACES["account"]})

    def test_a_namespace_is_a_uuid(self):
        self.refused("must be a UUID", namespaces={**NAMESPACES, "person": "nope"})

    def test_stable_names_are_unique_across_registries(self):
        self.refused("'person' is used twice .as node and as value", values={"person": RegexSpec})
        self.refused("'person' is used twice .as node and as enum", enums={"person": StrayEnum})

    def test_a_class_is_registered_once(self):
        nodes = dict(build_schema().nodes)
        nodes["person_again"] = Person
        self.refused("registered twice", nodes=nodes,
                     namespaces={**NAMESPACES, "person_again": ns(77)})

    def test_stable_names_are_plain(self):
        for bad in ("Person", "per son", "1p", ""):
            with self.subTest(name=bad):
                self.refused("stable name", nodes={**build_schema().nodes, bad: Group},
                             namespaces={**NAMESPACES, bad: ns(78)})

    def test_registries_hold_the_right_kind_of_class(self):
        self.refused("not a subclass of Node", nodes={**build_schema().nodes, "plain": int},
                     namespaces={**NAMESPACES, "plain": ns(80)})
        self.refused("neither a node nor an enum", values={**build_schema().values, "v": StrayEnum})
        self.refused("is not an Enum", enums={**build_schema().enums, "e": int},
                     namespaces={**NAMESPACES, "e": ns(81)})

    def test_unique_keys_use_registered_normalizers(self):
        @node
        class Shouty(Node, unique=[(norm("name", "shout"),)]):
            name: str

        with self.assertRaisesRegex(SchemaError, "unknown normalizer 'shout'"):
            Schema(nodes={"shouty": Shouty}, namespaces={"shouty": ns(1)})

    def test_identity_fields_are_refs_enums_or_str(self):
        @node
        class Priced(Node, identity=("amount",)):
            amount: int

        with self.assertRaisesRegex(SchemaError, "Priced.amount: an identity field must be"):
            Schema(nodes={"priced": Priced}, namespaces={"priced": ns(1)})

    def test_unlink_on_a_required_field_is_refused(self):
        @node
        class Needs(Node):
            tag: Ref[Tag] = ref(on_delete=OnDelete.UNLINK)

        with self.assertRaisesRegex(SchemaError, "Needs.tag: UNLINK needs an optional field"):
            Schema(nodes={"tag": Tag, "needs": Needs}, namespaces={"tag": ns(1), "needs": ns(2)})

    def test_an_identity_field_only_cascades(self):
        @node
        class Linked(Node, identity=("tag",)):
            tag: Ref[Tag] = ref(on_delete=OnDelete.RESTRICT)

        with self.assertRaisesRegex(SchemaError, "Linked.tag: an identity field always cascades"):
            Schema(nodes={"tag": Tag, "linked": Linked}, namespaces={"tag": ns(1), "linked": ns(2)})

    def test_indexes_are_checked(self):
        self.refused("'ghost' is not a registered node type", indexes={"ghost": ("a",)})
        self.refused("Transaction has no field 'nope'", indexes={"transaction": ("nope",)})
        self.refused("Rule.spec holds a collection or a value", indexes={"rule": ("spec",)})

    def test_a_rule_must_be_callable(self):
        self.refused("callables", rules=("nope",))

    def test_a_node_class_must_be_a_real_node(self):
        class NotDecorated(Node):
            a: int = 0

        with self.assertRaisesRegex(SchemaError, "not a dataclass"):
            Schema(nodes={"x": NotDecorated}, namespaces={"x": ns(1)})
