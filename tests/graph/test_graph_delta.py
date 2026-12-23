"""Deltas, their composition, the structural diff, and a seeded random run that keeps all of them honest."""
import random
from dataclasses import replace
from decimal import Decimal
from unittest import TestCase
from unittest.mock import patch

from graph_testmodel import (
    Account, AccountType, Categorization, Category, CategoryKind, Group, Membership, Person, Transaction,
)
from graph_world import day, make_world

from budgie.graph import Change, CommitRejected, Delta, Graph, TypeDelta, diff


class TestCommitDelta(TestCase):
    def test_added_removed_changed(self):
        w = make_world()
        fresh = Transaction(w.account.id, day(9), Decimal(1), "new")
        edited = replace(w.t3, description="edited")
        new, delta = w.graph.commit(put=[fresh, edited], delete=[w.t2])
        part = delta.of(Transaction)
        self.assertEqual(dict(part.added), {fresh.id: fresh})
        self.assertEqual(dict(part.changed), {w.t3.id: Change(w.t3, edited)})
        self.assertEqual(part.removed[w.t2.id], w.t2)  # the record as it was
        self.assertTrue(delta)
        self.assertEqual(set(delta.types), {Transaction, Categorization})  # c2 went with t2
        self.assertEqual(len(delta), 4)

    def test_the_cascade_is_in_the_delta(self):
        w = make_world()
        _, delta = w.graph.commit(delete=[w.person])
        self.assertEqual({id for id in delta.of(Account).removed}, {w.account.id})
        self.assertEqual({id for id in delta.of(Transaction).removed}, {w.t1.id, w.t2.id})
        self.assertEqual({id for id in delta.of(Membership).removed}, {w.member.id})

    def test_an_unlink_is_a_change(self):
        w = make_world()
        _, delta = w.graph.commit(delete=[w.rule])
        change = delta.of(Categorization).changed[w.c1.id]
        self.assertEqual((change.old.matched_rule, change.new.matched_rule), (w.rule.id, None))

    def test_an_untouched_type_is_empty(self):
        w = make_world()
        _, delta = w.graph.commit(put=[replace(w.t3, description="x")])
        self.assertFalse(delta.of(Person))
        self.assertEqual(len(delta.of(Person)), 0)
        self.assertEqual(delta.of(Person), TypeDelta.build({}, {}, {}))

    def test_a_delta_cannot_be_altered(self):
        w = make_world()
        _, delta = w.graph.commit(put=[replace(w.t3, description="x")])
        with self.assertRaises(TypeError):
            delta.of(Transaction).added[w.t3.id] = w.t3  # type: ignore[index]
        with self.assertRaises(TypeError):
            delta.parts[Person] = TypeDelta.build({}, {}, {})  # type: ignore[index]
        self.assertIn("Transaction", repr(delta))


class TestThen(TestCase):
    def setUp(self):
        self.w = make_world()
        self.g0 = self.w.graph

    def step(self, graph, **kw):
        return graph.commit(**kw)

    def test_changed_twice_is_one_change_from_the_first_old_to_the_last_new(self):
        g1, d1 = self.step(self.g0, put=[replace(self.w.t1, description="b")])
        g2, d2 = self.step(g1, put=[replace(self.w.t1, description="c")])
        net = d1.then(d2)
        change = net.of(Transaction).changed[self.w.t1.id]
        self.assertEqual((change.old.description, change.new.description), ("market", "c"))
        self.assertEqual(net, diff(self.g0, g2))

    def test_added_then_removed_leaves_nothing(self):
        extra = Group("x")
        g1, d1 = self.step(self.g0, put=[extra])
        g2, d2 = self.step(g1, delete=[extra])
        self.assertFalse(d1.then(d2))
        self.assertFalse(diff(self.g0, g2))

    def test_removed_then_added_again_is_a_change(self):
        g1, d1 = self.step(self.g0, delete=[self.w.group])
        again = replace(self.w.group, name="Trip 2")
        g2, d2 = self.step(g1, put=[again])
        net = d1.then(d2)
        self.assertEqual(dict(net.of(Group).changed), {again.id: Change(self.w.group, again)})
        self.assertFalse(net.of(Group).added)
        self.assertEqual(net, diff(self.g0, g2))

    def test_removed_then_added_back_equal_is_nothing(self):
        g1, d1 = self.step(self.g0, delete=[self.w.t3])
        g2, d2 = self.step(g1, put=[self.w.t3])
        self.assertFalse(d1.then(d2).of(Transaction))

    def test_changed_then_changed_back_is_dropped(self):
        g1, d1 = self.step(self.g0, put=[replace(self.w.t1, description="b")])
        g2, d2 = self.step(g1, put=[self.w.t1])
        self.assertFalse(d1.then(d2))

    def test_added_then_changed_is_added_with_the_final_content(self):
        extra = Group("x")
        g1, d1 = self.step(self.g0, put=[extra])
        edited = replace(extra, name="y")
        g2, d2 = self.step(g1, put=[edited])
        net = d1.then(d2)
        self.assertEqual(dict(net.of(Group).added), {extra.id: edited})

    def test_a_delta_that_does_not_start_where_the_first_ended_is_refused(self):
        g1, d1 = self.step(self.g0, put=[replace(self.w.t1, description="b")])
        _, unrelated = self.step(self.g0, put=[replace(self.w.t1, description="z")])
        with self.assertRaises(ValueError):
            d1.then(unrelated)

    def test_then_with_an_empty_delta(self):
        _, d1 = self.step(self.g0, put=[Group("x")])
        self.assertEqual(d1.then(Delta()), d1)
        self.assertEqual(Delta().then(d1), d1)

    def test_a_long_run_is_folded_in_one_pass_and_not_copied_at_every_step(self):
        """A large delta and many small ones: folding two by two would copy the large one each time (2.7 s for an import
        of 20,000 and 450 edits, against 0.01 s)."""
        graph, first = self.step(self.g0, put=[Group(f"group {i}") for i in range(20)])
        deltas = [first]
        for i in range(30):
            graph, delta = self.step(graph, put=[replace(self.w.t1, description=f"edit {i}")])
            deltas.append(delta)
        with patch.object(TypeDelta, "build", wraps=TypeDelta.build) as build:
            net = Delta.compose(deltas)
        self.assertEqual(build.call_count, 2)       # once for each type that changed, whatever the number of deltas
        self.assertEqual(net, diff(self.g0, graph))
        self.assertEqual(Delta.compose([]), Delta())


class TestDiff(TestCase):
    def test_the_same_graph_has_no_difference(self):
        w = make_world()
        self.assertFalse(diff(w.graph, w.graph))

    def test_a_type_with_the_same_map_object_is_skipped_without_being_read(self):
        w = make_world()

        class Poison:
            """Stands in for a Map: reading it at all fails the test."""

            def __getattr__(self, name):
                raise AssertionError(f"diff read an untouched type ({name})")

            def __len__(self):
                raise AssertionError("diff read an untouched type")

        before = w.graph._with_maps({Group: Poison()})  # type: ignore[dict-item]
        after = before._with_maps({Transaction: before.all(Transaction).delete(w.t3.id)})
        delta = diff(before, after)
        self.assertEqual(delta.types, (Transaction,))
        self.assertEqual(list(delta.of(Transaction).removed), [w.t3.id])

    def test_the_diff_of_two_unrelated_graphs(self):
        w = make_world()
        other, _ = Graph.empty(w.schema).commit(put=[Group("only here")])
        delta = diff(w.graph, other)
        self.assertEqual(len(delta.of(Group).added), 1)
        self.assertEqual(len(delta.of(Group).removed), 1)
        self.assertEqual(len(delta.of(Transaction).removed), 3)

    def test_graphs_of_two_schemas_cannot_be_compared(self):
        from graph_testmodel import build_schema
        with self.assertRaises(ValueError):
            diff(Graph.empty(build_schema()), Graph.empty(build_schema()))

    def test_a_diff_is_ordered_by_id(self):
        w = make_world()
        empty = Graph.empty(w.schema)
        added = list(diff(empty, w.graph).of(Transaction).added)
        self.assertEqual(added, sorted(added, key=lambda i: i.int))

    def test_diff_does_not_walk_a_type_whose_map_is_the_same_object(self):
        w = make_world()
        new, _ = w.graph.commit(put=[Group("g2")])
        for cls in w.schema.types:
            if cls is not Group:
                self.assertIs(new.all(cls), w.graph.all(cls))
        self.assertEqual(diff(w.graph, new).types, (Group,))


class TestRandomRun(TestCase):
    """Random commits on the shaped schema. Each step: the delta equals the diff, the index is exact, nothing
    dangles, and the folded deltas equal the diff of the first and last graph. A refused commit changes nothing."""

    def operation(self, rng, graph, counter):
        def pick(cls):
            items = sorted(graph.all(cls).values(), key=lambda r: r.id.int)
            return rng.choice(items) if items else None

        choice = rng.randrange(9)
        puts, deletes = [], []
        if choice == 0:
            puts.append(Person(f"p{counter}", "#000"))
        elif choice == 1:
            owner = pick(Person)
            puts.append(Account(f"acct{rng.randrange(6)}", AccountType.CARD, True, None, owner.id if owner and rng.random() < .8 else None))
        elif choice == 2:
            account = pick(Account)
            if account:
                puts.append(Transaction(account.id, day(rng.randrange(40)), Decimal(rng.randrange(100)), f"d{rng.randrange(9)}", f"x{rng.randrange(30)}"))
        elif choice == 3:
            transaction, category = pick(Transaction), pick(Category)
            if transaction:
                target = category.id if category and rng.random() < .7 else rng.choice(list(CategoryKind))
                puts.append(Categorization(transaction.id, target))
        elif choice == 4:
            parent = pick(Category)
            puts.append(Category(f"cat{rng.randrange(8)}", "", parent.id if parent and rng.random() < .5 else rng.choice(list(CategoryKind))))
        elif choice == 5:
            category, parent = pick(Category), pick(Category)
            if category and parent:
                puts.append(replace(category, parent=parent.id))  # may close a cycle: refused
        elif choice == 6:
            puts.append(Group(f"g{counter}"))
            group, transaction = pick(Group), pick(Transaction)
            if group and transaction:
                puts.append(Membership(group.id, transaction.id))
        elif choice == 7:
            victim = pick(rng.choice([Person, Account, Transaction, Category, Group, Categorization, Membership]))
            if victim:
                deletes.append(victim)
        else:
            account = pick(Account)
            if account:
                puts.append(replace(account, name=f"acct{rng.randrange(6)}"))  # may clash: refused
        return puts, deletes

    def check_graph(self, graph):
        self.assertEqual(graph.verify_index(), ())
        for cls in graph.schema.types:
            for record in graph.all(cls).values():
                for edge in graph.schema.edges_of(cls):
                    values = getattr(record, edge.field)
                    for value in (values if edge.many and values is not None else (values,)):
                        if value is not None and not hasattr(value, "name"):
                            self.assertTrue(graph.index.kind_of(value) is not None, f"dangling {cls.__name__}.{edge.field}")

    def test_deltas_diffs_and_the_index_agree_over_many_random_commits(self):
        rng = random.Random(20260101)
        graph = first = Graph.empty(make_world().schema)
        total = Delta()
        committed = refused = 0
        for counter in range(400):
            puts, deletes = self.operation(rng, graph, counter)
            try:
                new, delta = graph.commit(put=puts, delete=deletes)
            except CommitRejected:
                refused += 1
                continue
            committed += 1
            self.assertEqual(delta, diff(graph, new), f"step {counter}")
            if not delta:
                self.assertIs(new, graph)
            total = total.then(delta)
            graph = new
            if counter % 20 == 0:
                self.check_graph(graph)
        self.check_graph(graph)
        self.assertEqual(total, diff(first, graph))
        self.assertGreater(committed, 150)
        self.assertGreater(refused, 3)  # the run really exercises the refusals
