"""``Graph.changes_since``: found from what the commits recorded, and always equal to the structural ``diff``."""
import gc
import random
import weakref
from dataclasses import replace
from unittest import TestCase
from unittest.mock import patch

import test_graph_delta  # its random operations are reused: importing the module collects nothing twice
from graph_testmodel import Transaction, build_schema
from graph_world import make_world

from budgie.graph import CommitRejected, Delta, Graph, diff


def a_run(seed: int, steps: int) -> list[Graph]:
    """The graphs of ``steps`` random commits on the test schema, oldest first, the empty graph included.

    Cascades, unlinks, no-ops (the same graph again, not repeated in the list), records changed and changed back,
    and removed and re-added all occur in such a run (a refused commit is skipped).
    """
    rng = random.Random(seed)
    graphs = [Graph.empty(make_world().schema)]
    for counter in range(steps):
        puts, deletes = test_graph_delta.TestRandomRun.operation(None, rng, graphs[-1], counter)
        try:
            new, _ = graphs[-1].commit(put=puts, delete=deletes)
        except CommitRejected:
            continue
        if new is not graphs[-1]:
            graphs.append(new)
    return graphs


class TestTheAnswerIsTheDiff(TestCase):
    def check(self, before: Graph, after: Graph, *, never_diff: bool) -> None:
        """``changes_since`` equals the structural diff; with ``never_diff`` it must not have run it."""
        expected = diff(before, after)
        if never_diff:
            with patch("budgie.graph.diff.diff", side_effect=AssertionError("fell back to the structural diff")):
                found = after.changes_since(before)
        else:
            found = after.changes_since(before)
        self.assertEqual(found, expected)

    def test_forwards_and_backwards_over_random_histories_without_the_structural_diff(self):
        for seed in (1, 2, 3):
            graphs = a_run(seed, 120)
            self.assertGreater(len(graphs), 40)
            rng = random.Random(seed)
            for _ in range(80):
                a, b = rng.choice(graphs), rng.choice(graphs)
                self.check(a, b, never_diff=True)

    def test_every_consecutive_pair_and_the_whole_run(self):
        graphs = a_run(7, 150)
        for before, after in zip(graphs, graphs[1:]):
            self.check(before, after, never_diff=True)
        self.check(graphs[0], graphs[-1], never_diff=True)
        self.check(graphs[-1], graphs[0], never_diff=True)

    def test_across_a_fork_it_is_the_structural_diff(self):
        graphs = a_run(11, 60)
        fork = graphs[30]
        rng = random.Random(5)
        branch = [fork]
        for counter in range(100, 140):
            puts, deletes = test_graph_delta.TestRandomRun.operation(None, rng, branch[-1], counter)
            try:
                new, _ = branch[-1].commit(put=puts, delete=deletes)
            except CommitRejected:
                continue
            branch.append(new)
        self.assertGreater(len(branch), 5)
        for a, b in ((graphs[-1], branch[-1]), (branch[-1], graphs[-1]), (graphs[40], branch[3]), (branch[-1], graphs[10])):
            self.check(a, b, never_diff=False)
        # a fork walks no chain: the answer comes from the structural diff, whichever way round
        with patch("budgie.graph.diff.diff", wraps=diff) as spy:
            branch[-1].changes_since(graphs[-1])
        self.assertEqual(spy.call_count, 1)

    def test_with_intermediate_graphs_dropped(self):
        for seed in (21, 22):
            graphs = a_run(seed, 120)
            rng = random.Random(seed)
            keep = [graphs[0], graphs[-1]] + [g for g in graphs[1:-1] if rng.random() < 0.3]
            expected = [(a, b, diff(a, b)) for a in keep for b in keep]
            weak = [weakref.ref(g) for g in graphs if not any(g is k for k in keep)]
            del graphs
            gc.collect()
            self.assertTrue(any(ref() is None for ref in weak))  # something really was dropped
            for a, b, want in expected:
                self.assertEqual(b.changes_since(a), want)

    def test_the_same_graph_is_an_empty_delta(self):
        graph = a_run(3, 20)[-1]
        with patch("budgie.graph.diff.diff", side_effect=AssertionError("no diff for the same graph")):
            found = graph.changes_since(graph)
        self.assertEqual(found, Delta())
        self.assertFalse(found)

    def test_a_record_changed_and_changed_back_is_nothing(self):
        w = make_world()
        g1, _ = w.graph.commit(put=[replace(w.t1, description="other")])
        g2, _ = g1.commit(put=[w.t1])
        self.assertFalse(g2.changes_since(w.graph))
        self.assertFalse(w.graph.changes_since(g2))

    def test_removed_and_added_again_is_nothing_when_equal(self):
        w = make_world()
        g1, _ = w.graph.commit(delete=[w.t3])
        g2, _ = g1.commit(put=[w.t3])
        self.assertFalse(g2.changes_since(w.graph))

    def test_an_undo_is_the_inverse(self):
        w = make_world()
        edited = replace(w.t1, description="other")
        g1, _ = w.graph.commit(put=[edited])
        change = w.graph.changes_since(g1).of(Transaction).changed[w.t1.id]
        self.assertEqual((change.old, change.new), (edited, w.t1))

    def test_graphs_of_two_schemas_behave_as_diff_does(self):
        one, two = Graph.empty(build_schema()), Graph.empty(build_schema())
        with self.assertRaises(ValueError):
            one.changes_since(two)


class TestWhatAGraphRemembers(TestCase):
    def test_an_empty_or_loaded_graph_remembers_nothing(self):
        w = make_world()
        empty = Graph.empty(w.schema)
        loaded = Graph.load(w.schema, [r for cls in w.schema.types for r in w.graph.all(cls).values()])
        for graph in (empty, loaded):
            self.assertIsNone(graph._made)
        edited, _ = loaded.commit(put=[replace(w.t1, description="x")])
        self.assertIsNotNone(edited._made)
        # the loaded graph is a root: it is as far back as an answer can be composed
        with patch("budgie.graph.diff.diff", wraps=diff) as spy:
            self.assertEqual(loaded.changes_since(empty), diff(empty, loaded))
        self.assertEqual(spy.call_count, 1)  # nothing to compose from: the structural diff

    def test_a_graph_never_keeps_an_older_one_alive(self):
        w = make_world()
        first = w.graph
        second, _ = first.commit(put=[replace(w.t1, description="x")])
        third, _ = second.commit(put=[replace(w.t1, description="y")])
        watch_first, watch_second = weakref.ref(first), weakref.ref(second)
        del first, second, w
        gc.collect()
        self.assertIsNone(watch_first())
        self.assertIsNone(watch_second())
        self.assertEqual(len(third.all(Transaction)), 3)  # the survivor is whole

    def test_a_dropped_graph_in_the_chain_falls_back_to_the_structural_diff(self):
        w = make_world()
        base = w.graph
        middle, _ = base.commit(put=[replace(w.t1, description="x")])
        last, _ = middle.commit(put=[replace(w.t2, description="y")])
        expected = diff(base, last)
        del middle
        gc.collect()
        with patch("budgie.graph.diff.diff", wraps=diff) as spy:
            self.assertEqual(last.changes_since(base), expected)
        self.assertEqual(spy.call_count, 1)

    def test_a_long_chain_is_not_walked(self):
        w = make_world()
        graphs = [w.graph]
        for n in range(12):
            graphs.append(graphs[-1].commit(put=[replace(w.t1, description=f"d{n}")])[0])
        with patch.object(Graph, "MAX_CHAIN", 5), patch("budgie.graph.diff.diff", wraps=diff) as spy:
            far = graphs[-1].changes_since(graphs[0])
            near = graphs[-1].changes_since(graphs[-5])
        self.assertEqual(far, diff(graphs[0], graphs[-1]))
        self.assertEqual(near, diff(graphs[-5], graphs[-1]))
        self.assertEqual(spy.call_count, 1)  # the far one fell back; the near one (4 steps) was composed
