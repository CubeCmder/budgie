"""The phase 1 gate (design 14.3): every query pattern Budgie needs is written with the public primitives only.

Nothing here imports a private module or reads a private attribute: ``get``, ``has``, ``all``, ``count``,
``resolve``, ``where``, ``referrers``, ``find``, ``ancestors``, ``descendants``, ``plan_delete``, the schema's
introspection and ``derived``. A pattern that cannot be written this way is a missing primitive.
"""
from decimal import Decimal
from unittest import TestCase
from uuid import UUID

from graph_testmodel import (
    Account, AccountType, Categorization, Category, CategoryGoal, CategoryKind, GoalUnit, Group, GroupGoal,
    Membership, Person, RegexSpec, Rule, Transaction, build_schema,
)
from graph_world import day, make_world

from budgie.graph import Graph, Node, derived, edge

PARENT = edge(Category, "parent")
ACCOUNT_OF = edge(Transaction, "account")
MEMBER_GROUP = edge(Membership, "group")
MEMBER_TRANSACTION = edge(Membership, "transaction")


class Fixture:
    """The small world plus a deeper category tree, a second person, goals at several levels and a rule."""

    def __init__(self) -> None:
        w = make_world()
        self.w = w
        done = w.schema.complete  # records with a derived identity get their id from the schema
        self.bob = Person("Bob", "#222")
        self.bob_card = Account("Card", AccountType.CARD, True, None, self.bob.id)
        self.fruit = Category("Fruit", "", w.groceries.id)
        self.coffee = Category("Coffee", "", w.food.id)
        self.pay = Category("Pay", "", CategoryKind.INCOME)
        self.t4 = Transaction(self.bob_card.id, day(3), Decimal("-4"), "cafe", "ext-4")
        self.t5 = Transaction(w.account.id, day(4), Decimal("-5"), "grocer", "ext-5")
        self.fruit_rule = Rule(self.fruit.id, RegexSpec("apple"))
        self.kind_rule = Rule(CategoryKind.EXPENSE, RegexSpec("anything"))
        self.c4 = done(Categorization(self.t4.id, self.coffee.id))
        self.c5 = done(Categorization(self.t5.id, self.fruit.id, self.fruit_rule.id))
        self.goal_fruit = done(CategoryGoal(self.fruit.id, GoalUnit.WEEK, Decimal(10)))
        self.goal_groceries = done(CategoryGoal(w.groceries.id, GoalUnit.MONTH, Decimal(200)))
        self.goal_kind = done(CategoryGoal(CategoryKind.EXPENSE, GoalUnit.MONTH, Decimal(900)))
        self.trip_goal = done(GroupGoal(w.group.id, GoalUnit.MONTH, Decimal(50)))
        self.graph, _ = w.graph.commit(put=[
            self.bob, self.bob_card, self.fruit, self.coffee, self.pay, self.t4, self.t5, self.fruit_rule,
            self.kind_rule, self.c4, self.c5, self.goal_fruit, self.goal_groceries, self.goal_kind, self.trip_goal,
        ])


class TestEveryPatternOfSection14_3(TestCase):
    def setUp(self):
        self.f = Fixture()
        self.g: Graph = self.f.graph
        self.schema = self.g.schema
        self.w = self.f.w

    # 1. lookup by id
    def test_lookup_by_id(self):
        self.assertEqual(self.g.get(Transaction, self.w.t1.id), self.w.t1)
        self.assertEqual(self.g.get(Transaction, UUID(int=self.w.t1.id.int)), self.w.t1)  # a plain UUID works
        self.assertTrue(self.g.has(Transaction, self.w.t1.id))
        self.assertFalse(self.g.has(Account, self.w.t1.id))
        self.assertEqual(self.g.resolve(self.w.t1.id), self.w.t1)            # an id of unknown type
        self.assertIsNone(self.g.resolve(UUID(int=99)))
        with self.assertRaises(KeyError):
            self.g.get(Account, self.w.t1.id)

    # 2. a full scan
    def test_a_full_scan(self):
        everything = self.g.all(Transaction)
        self.assertEqual(self.g.count(Transaction), 5)
        self.assertEqual({t.description for t in everything.values()}, {"market", "bakery", "bus", "cafe", "grocer"})
        self.assertIs(self.g.all(Transaction), everything)  # the same object while the type is untouched
        self.assertEqual(sum(self.g.count(t) for t in self.schema.types), len(self.g.index.ids))

    # 3. the transactions of an account
    def test_the_transactions_of_an_account(self):
        expected = {self.w.t1.id, self.w.t2.id, self.f.t5.id}
        self.assertEqual(self.g.where(Transaction, "account", self.w.account.id), expected)
        self.assertEqual(self.g.referrers(self.w.account.id, via=ACCOUNT_OF), expected)
        self.assertEqual(self.g.referrers(self.w.account.id), expected) 

    # 4. the categorization of a transaction
    def test_the_categorization_of_a_transaction(self):
        found = self.g.where(Categorization, "transaction", self.w.t1.id)
        self.assertEqual(found, {self.w.c1.id})
        self.assertEqual(self.g.get(Categorization, next(iter(found))).target, self.w.groceries.id)
        # the identity makes it directly reachable too: the id is derived from the transaction
        derived_id = self.schema.derive_id(Categorization(self.w.t1.id, CategoryKind.INCOME))
        self.assertEqual(derived_id, self.w.c1.id)
        self.assertTrue(self.g.has(Categorization, derived_id))
        self.assertEqual(self.g.where(Categorization, "transaction", self.w.t3.id), frozenset())  # none yet

    # 5. the categorizations of a category's subtree
    def test_the_categorizations_of_a_categorys_subtree(self):
        def filed_under(root: Category | CategoryKind) -> set[UUID]:
            start = root if isinstance(root, CategoryKind) else root.id
            starts = [start, *self.g.descendants(start, PARENT)]
            return {each for start in starts for each in self.g.where(Categorization, "target", start)}

        self.assertEqual(filed_under(self.w.food), {self.w.c1.id, self.f.c4.id, self.f.c5.id})
        self.assertEqual(filed_under(self.w.groceries), {self.w.c1.id, self.f.c5.id})
        self.assertEqual(filed_under(self.f.fruit), {self.f.c5.id})
        # the kind: its own direct categorizations (c2) plus everything in the categories under it
        self.assertEqual(filed_under(CategoryKind.EXPENSE),
                         {self.w.c2.id, self.w.c1.id, self.f.c4.id, self.f.c5.id})
        self.assertEqual(filed_under(CategoryKind.INCOME), frozenset())

    # 6. the rules of a category
    def test_the_rules_of_a_category(self):
        self.assertEqual(self.g.where(Rule, "category", self.w.groceries.id), {self.w.rule.id})
        self.assertEqual(self.g.where(Rule, "category", self.f.fruit.id), {self.f.fruit_rule.id})
        self.assertEqual(self.g.where(Rule, "category", CategoryKind.EXPENSE), {self.f.kind_rule.id})
        self.assertEqual(self.g.where(Rule, "category", self.w.food.id), frozenset())
        # the rules that fire for a transaction's categorization are the reverse edge
        self.assertEqual(self.g.referrers(self.f.fruit_rule.id, via=edge(Categorization, "matched_rule")),
                         {self.f.c5.id})

    # 7. the goals above a goal
    def test_the_goals_above_a_goal(self):
        def goals_above(goal: CategoryGoal) -> list[UUID]:
            """Nearest first: the goals of each ancestor category, then of the kind it sits under."""
            target = goal.target
            if not isinstance(target, UUID):
                return []
            chain = self.g.ancestors(target, PARENT)
            out: list[UUID] = []
            for above in chain:
                out.extend(self.g.where(CategoryGoal, "target", above))
            top = self.g.get(Category, chain[-1] if chain else target)
            if isinstance(top.parent, CategoryKind):
                out.extend(self.g.where(CategoryGoal, "target", top.parent))
            return out

        self.assertEqual(goals_above(self.f.goal_fruit), [self.f.goal_groceries.id, self.w.goal.id, self.f.goal_kind.id])
        self.assertEqual(goals_above(self.f.goal_groceries), [self.w.goal.id, self.f.goal_kind.id])
        self.assertEqual(goals_above(self.f.goal_kind), [])
        self.assertEqual(goals_above(self.w.goal), [self.f.goal_kind.id])

    # 8. the members of a group, and the groups of a transaction
    def test_the_members_of_a_group_and_the_groups_of_a_transaction(self):
        members = {self.g.get(Membership, each).transaction for each in self.g.referrers(self.w.group.id, via=MEMBER_GROUP)}
        self.assertEqual(members, {self.w.t1.id})
        groups = {self.g.get(Membership, each).group for each in self.g.referrers(self.w.t1.id, via=MEMBER_TRANSACTION)}
        self.assertEqual(groups, {self.w.group.id})
        self.assertEqual(self.g.referrers(self.w.t2.id, via=MEMBER_TRANSACTION), frozenset())
        more, _ = self.g.commit(put=[Membership(self.w.group.id, self.w.t2.id)])
        self.assertEqual(len(more.referrers(self.w.group.id, via=MEMBER_GROUP)), 2)
        self.assertEqual(self.g.where(Membership, "group", self.w.group.id), self.g.referrers(self.w.group.id, via=MEMBER_GROUP))

    # 9. a lookup by external_id
    def test_a_lookup_by_external_id(self):
        self.assertEqual(self.g.where(Transaction, "external_id", "ext-4"), {self.f.t4.id})
        self.assertEqual(self.g.where(Transaction, "external_id", "nope"), frozenset())
        self.assertEqual(self.g.where(Transaction, "external_id", None), {self.w.t3.id})  # the rows with no bank id

    # 10. an account by owner and name
    def test_an_account_by_owner_and_name(self):
        self.assertEqual(self.g.find(Account, owner=self.w.person.id, name="chequing"), self.w.account)
        self.assertEqual(self.g.find(Account, owner=self.f.bob.id, name="Card"), self.f.bob_card)
        self.assertIsNone(self.g.find(Account, owner=self.f.bob.id, name="Chequing"))
        self.assertEqual(self.g.find(Account, owner=None, name="Joint"), self.w.shared)
        # the same name for two owners is allowed, and each finds its own
        twin = Account("Card", AccountType.CARD, True, None, self.w.person.id)
        both, _ = self.g.commit(put=[twin])
        self.assertEqual(both.find(Account, owner=self.w.person.id, name="card"), twin)
        self.assertEqual(both.find(Account, owner=self.f.bob.id, name="card"), self.f.bob_card)

    # 11. the root categories and the accounts with no owner
    def test_root_categories_and_accounts_with_no_owner(self):
        roots = {each for kind in CategoryKind for each in self.g.where(Category, "parent", kind)}
        self.assertEqual(roots, {self.w.food.id, self.f.pay.id})
        self.assertEqual(self.g.where(Account, "owner", None), {self.w.shared.id})
        # a sub-tree is a descendants() away from a root
        self.assertEqual(set(self.g.descendants(self.w.food, PARENT)),
                         {self.w.groceries.id, self.f.fruit.id, self.f.coffee.id})
        self.assertEqual(self.g.ancestors(self.f.fruit, PARENT), (self.w.groceries.id, self.w.food.id))

    # 12. what a delete takes
    def test_what_a_delete_takes(self):
        plan = self.g.plan_delete(Person, self.w.person.id)
        taken = {(r.node_type, r.id) for r in plan.deleted}
        self.assertIn((Person, self.w.person.id), taken)
        self.assertIn((Account, self.w.account.id), taken)       # the owner cascades
        self.assertIn((Transaction, self.w.t1.id), taken)
        self.assertIn((Categorization, self.w.c1.id), taken)     # a part of its transaction
        self.assertTrue(next(r for r in plan.deleted if r.id == self.w.c1.id).silent)
        self.assertNotIn((Account, self.w.shared.id), taken)
        rule_plan = self.g.plan_delete(Rule, self.w.rule.id)
        self.assertEqual({(u.node_type, u.id, u.field) for u in rule_plan.unlinked},
                         {(Categorization, self.w.c1.id, "matched_rule")})
        self.assertEqual(rule_plan.blocked, ())
        # the question changes nothing
        self.assertTrue(self.g.has(Person, self.w.person.id))
        self.assertEqual(self.g.count(Account), 3)

    # 13. the export closure: the records a selection needs
    def closure(self, seeds: set[UUID]) -> set[UUID]:
        """Everything a selection needs, from the schema's edges alone: parts it owns, then what they point at.

        Downward: a record that cannot live without a selected one (``in_identity`` edges: its categorization,
        its memberships, the goals on a category). Upward: every reference of every selected record (an
        account's owner, a category's parents, the rule that filed it).
        """
        chosen: set[UUID] = set(seeds)
        pending = list(seeds)
        while pending:
            current = pending.pop()
            record = self.g.resolve(current)
            assert record is not None
            reached: set[UUID] = set()
            for e in self.schema.edges_of(type(record)):                       # upward
                held = getattr(record, e.field)
                for value in (held if e.many and held is not None else (held,)):
                    if isinstance(value, UUID):
                        reached.add(value)
            for e in self.schema.edges_into(type(record)):                      # downward, parts only
                if e.in_identity:
                    reached |= self.g.referrers(current, via=e)
            new = reached - chosen
            chosen |= new
            pending.extend(new)
        return chosen

    def test_the_export_closure(self):
        got = self.closure({self.f.t5.id})
        self.assertEqual(got, {
            self.f.t5.id, self.w.account.id, self.w.person.id,        # the transaction, its account, the owner
            self.f.c5.id, self.f.fruit.id, self.w.groceries.id, self.w.food.id,   # its categorization and the tree
            self.f.fruit_rule.id,                                        # the rule that filed it
            self.f.goal_fruit.id,                                        # a goal of the category it names comes along
            self.f.goal_groceries.id, self.w.goal.id,                    # ... and of each parent that was reached
        })
        self.assertNotIn(self.w.t1.id, got)
        self.assertNotIn(self.f.goal_kind.id, got)  # a kind is not a record: its goal is not needed
        self.assertEqual(self.closure({self.f.pay.id}), {self.f.pay.id})


class TestDerivedViewsOverThePrimitives(TestCase):
    """The ``@derived`` pattern of design 14.1: a joined view computed once per graph."""

    def test_a_joined_view_is_one_computation_per_graph(self):
        runs = []

        @derived
        def entries(graph: Graph) -> tuple[tuple[str, str], ...]:
            runs.append(1)
            out = []
            for transaction in graph.all(Transaction).values():
                found = graph.where(Categorization, "transaction", transaction.id)
                label = "uncategorized"
                for each in found:
                    target = graph.get(Categorization, each).target
                    label = graph.get(Category, target).name if isinstance(target, UUID) else target.name
                out.append((transaction.description, label))
            return tuple(sorted(out))

        f = Fixture()
        first = entries(f.graph)
        self.assertEqual(dict(first)["market"], "Groceries")
        self.assertEqual(dict(first)["bus"], "uncategorized")
        self.assertEqual(dict(first)["bakery"], "EXPENSE")
        entries(f.graph)
        self.assertEqual(len(runs), 1)
