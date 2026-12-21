"""``@derived``: a bounded memo of a pure function of a graph, held outside the graph and weakly keyed by it."""
import gc
import importlib.util
import subprocess
import sys
import tempfile
import textwrap
import threading
from dataclasses import replace
from pathlib import Path
from unittest import TestCase, skipIf

from graph_testmodel import Transaction
from graph_world import make_world

from budgie.graph import Graph, derived

ROOT = Path(__file__).resolve().parents[2]


class Counter:
    """Counts how often a derived function really runs."""

    def __init__(self) -> None:
        self.runs = 0


class TestCaching(TestCase):
    def setUp(self):
        self.world = make_world()
        self.counter = Counter()
        counter = self.counter

        @derived
        def total(graph: Graph, scale: int = 1) -> int:
            counter.runs += 1
            return int(sum(t.amount for t in graph.all(Transaction).values())) * scale

        self.total = total

    def test_the_same_graph_returns_the_cached_value(self):
        graph = self.world.graph
        first = self.total(graph)
        self.assertEqual(first, -60)
        self.assertEqual(self.total(graph), first)
        self.assertEqual(self.counter.runs, 1)
        self.assertEqual(self.total.cache_info().hits, 1)

    def test_another_graph_recomputes_even_with_equal_content(self):
        graph = self.world.graph
        edited, _ = graph.commit(put=[replace(self.world.t1, amount=self.world.t1.amount - 5)])
        self.assertEqual(self.total(graph), -60)
        self.assertEqual(self.total(edited), -65)
        self.assertEqual(self.counter.runs, 2)
        self.assertEqual(self.total(graph), -60)  # the first graph is still remembered
        self.assertEqual(self.counter.runs, 2)

    def test_arguments_are_part_of_the_key(self):
        graph = self.world.graph
        self.assertEqual((self.total(graph), self.total(graph, 2), self.total(graph, scale=3)), (-60, -120, -180))
        self.assertEqual(self.total(graph, 2), -120)
        self.assertEqual(self.counter.runs, 3)

    def test_an_unhashable_argument_and_a_non_graph_are_refused(self):
        with self.assertRaises(TypeError):
            self.total(self.world.graph, [1])  # type: ignore[arg-type]
        with self.assertRaisesRegex(TypeError, "must be a Graph"):
            self.total("not a graph")  # type: ignore[arg-type]

    def test_an_exception_is_not_cached(self):
        calls = []

        @derived
        def flaky(graph: Graph) -> int:
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("first time")
            return 7

        with self.assertRaises(RuntimeError):
            flaky(self.world.graph)
        self.assertEqual(flaky(self.world.graph), 7)
        self.assertEqual(flaky(self.world.graph), 7)
        self.assertEqual(len(calls), 2)

    def test_a_commit_that_changes_nothing_keeps_the_graph_and_so_the_cache(self):
        graph = self.world.graph
        same, delta = graph.commit(put=[self.world.t1])
        self.assertIs(same, graph)
        self.total(graph)
        self.total(same)
        self.assertEqual(self.counter.runs, 1)

    def test_clear_forgets_everything(self):
        self.total(self.world.graph)
        self.total.cache_clear()
        self.assertEqual(self.total.cache_info(), (0, 0, 0, 0))
        self.total(self.world.graph)
        self.assertEqual(self.counter.runs, 2)

    def test_the_name_and_docstring_are_kept(self):
        self.assertEqual(self.total.__name__, "total")
        self.assertEqual(self.total.__wrapped__.__name__, "total")


class TestBounds(TestCase):
    def graphs(self, count):
        world = make_world()
        out = [world.graph]
        for i in range(count - 1):
            out.append(out[-1].commit(put=[replace(world.t1, amount=world.t1.amount - i - 1)])[0])
        return out

    def test_the_entries_bound_evicts_the_least_recently_used(self):
        runs = []

        @derived(entries=2)
        def square(graph: Graph, n: int) -> int:
            runs.append(n)
            return n * n

        graph = make_world().graph
        square(graph, 1)
        square(graph, 2)
        square(graph, 1)   # 1 is now the most recent
        square(graph, 3)   # evicts 2
        self.assertEqual(square.cache_info().entries, 2)
        square(graph, 1)
        square(graph, 3)
        self.assertEqual(runs, [1, 2, 3])
        square(graph, 2)
        self.assertEqual(runs, [1, 2, 3, 2])

    def test_the_graphs_bound_evicts_the_least_recently_used_graph(self):
        runs = []

        @derived(graphs=2)
        def size(graph: Graph) -> int:
            runs.append(1)
            return graph.count(Transaction)

        a, b, c = self.graphs(3)
        size(a), size(b)
        size(a)            # a is the most recent
        size(c)            # evicts b
        self.assertEqual(size.cache_info().graphs, 2)
        size(a)
        self.assertEqual(len(runs), 3)
        size(b)
        self.assertEqual(len(runs), 4)

    def test_bounds_must_be_positive(self):
        with self.assertRaises(ValueError):
            derived(entries=0)
        with self.assertRaises(ValueError):
            derived(graphs=0)


class TestWeakKeys(TestCase):
    def test_a_collected_graph_frees_its_entries(self):
        @derived
        def size(graph: Graph) -> int:
            return graph.count(Transaction)

        world = make_world()
        kept = world.graph
        dropped, _ = kept.commit(put=[replace(world.t1, description="other")])
        size(kept)
        size(dropped)
        self.assertEqual(size.cache_info().graphs, 2)
        del dropped
        gc.collect()
        info = size.cache_info()
        self.assertEqual((info.graphs, info.entries), (1, 1))
        self.assertEqual(size(kept), 3)

    def test_the_cache_does_not_keep_a_graph_alive(self):
        import weakref

        @derived
        def size(graph: Graph) -> int:
            return graph.count(Transaction)

        world = make_world()
        graph = world.graph.commit(put=[replace(world.t1, description="x")])[0]
        size(graph)
        watcher = weakref.ref(graph)
        del graph
        gc.collect()
        self.assertIsNone(watcher())

    def test_a_result_that_holds_the_graph_keeps_it_alive_which_is_documented(self):
        import weakref

        @derived
        def itself(graph: Graph) -> Graph:
            return graph

        world = make_world()
        graph = world.graph.commit(put=[replace(world.t1, description="y")])[0]
        itself(graph)
        watcher = weakref.ref(graph)
        del graph
        gc.collect()
        self.assertIsNotNone(watcher())  # why the module says a result must not hold its graph


class TestThreads(TestCase):
    def test_threads_see_one_answer_and_a_derived_function_can_call_another(self):
        @derived
        def count(graph: Graph) -> int:
            return graph.count(Transaction)

        @derived
        def doubled(graph: Graph) -> int:
            return count(graph) * 2

        graph = make_world().graph
        results: list[int] = []
        errors: list[BaseException] = []

        def work() -> None:
            try:
                for _ in range(200):
                    results.append(doubled(graph))
            except BaseException as error:  # noqa: BLE001
                errors.append(error)

        threads = [threading.Thread(target=work) for _ in range(8)]
        for each in threads:
            each.start()
        for each in threads:
            each.join()
        self.assertEqual(errors, [])
        self.assertEqual(set(results), {6})


SOURCE = textwrap.dedent(
    """
    from budgie.graph import Graph, derived


    @derived
    def total(graph: Graph, scale: int, *, label: str = "") -> int:
        return scale


    @derived(entries=4)
    def names(graph: Graph) -> list[str]:
        return []


    def use(graph: Graph) -> None:
        reveal_type(total(graph, 2, label="x"))
        reveal_type(names(graph))
        total(graph, "two")          # ERROR
        total(graph)                 # ERROR
        total(5, 2)                  # ERROR
        reveal_type(total.cache_info())
    """
)


@skipIf(importlib.util.find_spec("mypy") is None, "mypy is not installed")
class TestSignatureSurvives(TestCase):
    def test_mypy_keeps_the_signature_of_the_decorated_function(self):
        with tempfile.TemporaryDirectory() as folder:
            probe = Path(folder) / "probe.py"
            probe.write_text(SOURCE, encoding="utf-8")
            done = subprocess.run(
                [sys.executable, "-m", "mypy", "--strict", "--no-incremental", "--show-error-codes", str(probe)],
                cwd=ROOT, capture_output=True, text=True, env={"MYPYPATH": str(ROOT), "PATH": "/usr/bin:/bin"},
            )
        lines = [line.split("probe.py:", 1)[1] for line in done.stdout.splitlines() if "probe.py:" in line]
        errors = sorted(int(line.split(":")[0]) for line in lines if " error:" in line)
        source_lines = SOURCE.splitlines()
        marked = [n for n, text in enumerate(source_lines, start=1) if "# ERROR" in text]
        self.assertEqual(errors, marked, "\n".join(lines))
        shown = " ".join(lines)
        self.assertIn('Revealed type is "int"', shown)
        self.assertIn('Revealed type is "list[str]"', shown)
