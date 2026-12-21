"""What mypy --strict sees on the graph's reading API: ``get`` and ``all`` return the type that was asked for.

Skipped when mypy is not installed (run with ``uv run --with mypy pytest tests/graph/test_graph_api_typing.py``).
"""
import importlib.util
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path
from unittest import TestCase, skipIf

ROOT = Path(__file__).resolve().parents[2]

SOURCE = textwrap.dedent(
    """
    from budgie.graph import Graph, Id, Node, Ref, node, Delta, diff
    from uuid import UUID


    @node
    class Person(Node):
        name: str


    @node
    class Account(Node):
        name: str
        owner: Ref[Person] | None = None


    def use(graph: Graph, account_id: Id[Account], plain: UUID) -> None:
        found = graph.get(Account, account_id)
        reveal_type(found)
        reveal_type(graph.all(Person))
        reveal_type(graph.commit())
        graph.get(Account, plain)
        graph.get(Account, 5)                               # ERROR
        graph.begin().put("not a record")                   # ERROR
        graph.begin().put(found).delete(Account, account_id)
        reveal_type(diff(graph, graph))
    """
)


@skipIf(importlib.util.find_spec("mypy") is None, "mypy is not installed")
class TestGraphApiTypes(TestCase):
    def run_mypy(self) -> list[str]:
        with tempfile.TemporaryDirectory() as folder:
            probe = Path(folder) / "probe.py"
            probe.write_text(SOURCE, encoding="utf-8")
            done = subprocess.run(
                [sys.executable, "-m", "mypy", "--strict", "--no-incremental", "--show-error-codes", str(probe)],
                cwd=ROOT, capture_output=True, text=True, env={"MYPYPATH": str(ROOT), "PATH": "/usr/bin:/bin"},
            )
        return [line.split("probe.py:", 1)[1] for line in done.stdout.splitlines() if "probe.py:" in line]

    def test_only_the_marked_lines_are_errors(self):
        lines = self.run_mypy()
        errors = sorted(int(line.split(":")[0]) for line in lines if " error:" in line)
        marked = [n for n, line in enumerate(SOURCE.splitlines(), start=1) if line.rstrip().endswith("# ERROR")]
        self.assertEqual(len(marked), 2)
        self.assertEqual(errors, marked, lines)

    def test_the_results_have_the_asked_for_types(self):
        text = "\n".join(self.run_mypy())
        self.assertIn('Revealed type is "probe.Account"', text)
        self.assertIn("immutables._map.Map[uuid.UUID, probe.Person]", text)
        self.assertIn("tuple[budgie.graph.graph.Graph, budgie.graph.delta.Delta]", text)
