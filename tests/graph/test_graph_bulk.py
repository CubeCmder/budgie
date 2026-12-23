"""``Graph.load`` builds a graph in one pass but must be a commit of everything into the empty graph: the same
graph when the data is valid, the same violations when it is not (the loading path runs every check)."""
import random
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest import TestCase
from uuid import UUID

from graph_smallmodel import Note, Tag, build_small
from graph_testmodel import (
    Account, AccountType, Categorization, Category, CategoryGoal, CategoryKind, GoalUnit, Group, Membership,
    Person, Transaction, build_schema,
)
from graph_world import make_world

from budgie.graph import (
    CommitRejected, ConflictingWrites, ConstraintBroken, DuplicateKey, Graph, Id, IdentityMismatch, IdReused, Node,
    ReferenceCycle, ReferenceDangling, ReferenceInvalid, ReferenceMissing, ReferenceWrongType, RuleBroken,
    TypeUnknown, Violation, node,
)


def signature(violations: tuple[Violation, ...]) -> list[Violation]:
    """The violations, ordered, for comparing two refusals: they are frozen dataclasses, so equal means every fact
    is equal (the type, the id, the field, the target, the holders...)."""
    return sorted(violations, key=lambda v: (type(v).__name__, v.node_type.__qualname__, v.id.int, v.render()))


def both(schema, records):
    """The graph or the violations, from the commit and from the loader."""
    outcomes = []
    for build in (lambda: Graph.empty(schema).commit(put=records)[0], lambda: Graph.load(schema, records)):
        try:
            outcomes.append(build())
        except CommitRejected as error:
            outcomes.append(error)
    return outcomes


class TestValidDataGivesTheSameGraph(TestCase):
    def assert_same(self, schema, records):
        committed, loaded = both(schema, records)
        self.assertIsInstance(committed, Graph)
        self.assertIsInstance(loaded, Graph)
        for cls in schema.types:
            self.assertEqual(dict(loaded.all(cls)), dict(committed.all(cls)), cls.__name__)
        self.assertEqual(loaded.index.snapshot(), committed.index.snapshot())
        self.assertEqual(dict(loaded.index.ids), dict(committed.index.ids))
        self.assertEqual(loaded.verify_index(), ())

    def test_the_small_world(self):
        w = make_world()
        records = [r for cls in w.schema.types for r in w.graph.all(cls).values()]
        self.assert_same(w.schema, records)

    def test_an_empty_set_of_records(self):
        schema = build_schema()
        graph = Graph.load(schema, [])
        self.assertEqual(sum(graph.count(cls) for cls in schema.types), 0)
        self.assertEqual(graph.verify_index(), ())

    def test_a_random_ledger_with_buckets_larger_than_the_small_limit(self):
        rng = random.Random(4)
        schema = build_schema()
        people = [Person(f"P{i}", "#000") for i in range(3)]
        accounts = [Account(f"A{i}", AccountType.CARD, True, None, people[i % 3].id if i % 4 else None)
                    for i in range(6)]
        kinds = list(CategoryKind)
        roots = [Category(f"C{i}", "", kinds[i % 4]) for i in range(8)]
        subs = [Category(f"S{i}", "", rng.choice(roots).id) for i in range(30)]
        start = datetime(2026, 1, 1, tzinfo=UTC)
        transactions = [Transaction(rng.choice(accounts).id, start + timedelta(hours=i), Decimal(i % 7), f"d{i % 40}",
                                    f"x{i}" if i % 3 else None) for i in range(1500)]
        targets = [*[c.id for c in roots + subs], *kinds]
        filed = [Categorization(t.id, rng.choice(targets)) for t in transactions if rng.random() < 0.8]
        group = Group("trip")
        members = [Membership(group.id, t.id) for t in rng.sample(transactions, 100)]
        goals = [CategoryGoal(rng.choice(targets), GoalUnit.MONTH, Decimal(5)) for _ in range(3)]
        records = [*people, *accounts, *roots, *subs, *transactions, *filed, group, *members, *goals]
        rng.shuffle(records)
        self.assert_same(schema, list({r.id if r.id.assigned else id(r): r for r in records}.values()))

    def test_collections_of_references_are_indexed_item_by_item(self):
        schema = build_small()
        tags = [Tag(f"t{i}") for i in range(3)]
        notes = [Note("a", (tags[0].id, tags[1].id), frozenset({tags[2].id})), Note("b", (), frozenset()),
                 Note("c", (tags[0].id, tags[0].id), frozenset({tags[0].id, tags[2].id}))]
        self.assert_same(schema, [*tags, *notes])

    def test_the_loaded_graph_is_an_ordinary_graph_that_can_be_committed_to(self):
        w = make_world()
        records = [r for cls in w.schema.types for r in w.graph.all(cls).values()]
        loaded = Graph.load(w.schema, records)
        edited, delta = loaded.commit(put=[replace(w.t1, description="changed")])
        self.assertEqual(len(delta), 1)
        self.assertEqual(edited.verify_index(), ())
        gone, removed = loaded.commit(delete=[w.account])
        self.assertGreater(len(removed), 1)
        self.assertEqual(gone.verify_index(), ())


@dataclass(frozen=True, slots=True)
class NoGoals(RuleBroken):
    """A rule of a test schema."""

    def render(self) -> str:
        return f"no goals allowed ({self.id})"


class TestInvalidDataGivesTheSameViolations(TestCase):
    """Each way a set of records can be wrong is fed to both paths; the refusals must be identical."""

    def check(self, records, schema=None, expect=None):
        schema = schema or build_schema()
        committed, loaded = both(schema, records)
        self.assertIsInstance(committed, CommitRejected)
        self.assertIsInstance(loaded, CommitRejected)
        self.assertEqual(signature(loaded.violations), signature(committed.violations))
        if expect is not None:
            self.assertIn(expect, {type(v) for v in loaded.violations})

    def base(self):
        w = make_world()
        return w, [r for cls in w.schema.types for r in w.graph.all(cls).values()]

    def test_a_dangling_reference(self):
        w, records = self.base()
        records.append(Transaction(Id.new(Account), w.t1.date, Decimal(1), "lost"))
        self.check(records, w.schema, ReferenceDangling)

    def test_a_reference_to_the_wrong_kind(self):
        w, records = self.base()
        records.append(Transaction(UUID(int=w.person.id.int), w.t1.date, Decimal(1), "wrong"))
        self.check(records, w.schema, ReferenceWrongType)

    def test_a_required_reference_holding_none(self):
        w, records = self.base()
        records.append(Transaction(None, w.t1.date, Decimal(1), "nobody"))  # type: ignore[arg-type]
        self.check(records, w.schema, ReferenceMissing)

    def test_an_enum_member_the_field_cannot_hold(self):
        w, records = self.base()
        records.append(Category("Odd", "", AccountType.CARD))  # type: ignore[arg-type]
        self.check(records, w.schema, ReferenceInvalid)

    def test_a_uniqueness_clash(self):
        w, records = self.base()
        records.append(Account("chequing ", AccountType.CARD, True, None, w.person.id))
        self.check(records, w.schema, DuplicateKey)

    def test_a_cycle(self):
        w, records = self.base()
        a = Category("A", "", CategoryKind.EXPENSE)
        b = Category("B", "", a.id)
        records += [replace(a, parent=b.id), b]
        self.check(records, w.schema, ReferenceCycle)

    def test_a_constraint_that_fails(self):
        w, records = self.base()
        records.append(CategoryGoal(w.groceries.id, GoalUnit.WEEK, Decimal(0)))
        self.check(records, w.schema, ConstraintBroken)

    def test_a_wrong_derived_id(self):
        w, records = self.base()
        records.append(Categorization(w.t3.id, w.food.id, id=Id.new(Categorization)))
        self.check(records, w.schema, IdentityMismatch)

    def test_two_different_records_with_one_id(self):
        w, records = self.base()
        records.append(replace(w.t1, description="again"))
        self.check(records, w.schema, ConflictingWrites)

    def test_one_id_in_two_types(self):
        w, records = self.base()
        records.append(Group("clash", id=Id(UUID(int=w.t1.id.int), Group)))
        self.check(records, w.schema, IdReused)

    def test_a_record_of_a_type_the_schema_does_not_know(self):
        w, records = self.base()

        @node
        class Stranger(Node):
            name: str

        records.append(Stranger("x"))
        self.check(records, w.schema, TypeUnknown)

    def test_a_schema_rule(self):
        def no_goals(before, after, delta):
            return [NoGoals(CategoryGoal, goal.id) for goal in after.all(CategoryGoal).values()]

        schema = build_schema(rules=(no_goals,))
        w = make_world()
        records = [r for cls in w.schema.types for r in w.graph.all(cls).values()]
        committed, loaded = both(schema, records)
        self.assertIsInstance(loaded, CommitRejected)
        self.assertEqual(signature(loaded.violations), signature(committed.violations))
        self.assertEqual({type(v) for v in loaded.violations}, {NoGoals})

    def test_several_problems_at_once_are_reported_together(self):
        w, records = self.base()
        records += [Transaction(Id.new(Account), w.t1.date, Decimal(1), "lost"),
                    CategoryGoal(w.groceries.id, GoalUnit.WEEK, Decimal(-1)),
                    Account("JOINT", AccountType.CARD, True, None, None)]
        self.check(records, w.schema)
        committed, loaded = both(w.schema, records)
        self.assertEqual({type(v) for v in loaded.violations}, {ReferenceDangling, ConstraintBroken, DuplicateKey})

    def test_a_reference_to_a_record_that_is_not_in_the_set(self):
        w, records = self.base()
        records = [r for r in records if r.id != w.account.id]  # the account is gone, its transactions remain
        self.check(records, w.schema, ReferenceDangling)
