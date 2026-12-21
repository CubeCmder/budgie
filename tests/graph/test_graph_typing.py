"""What mypy --strict sees: ``Id[Account]`` and ``Id[Person]`` are different types, ``Ref[T]`` is ``Id[T]``.

The test runs mypy on a small file. It is skipped when mypy is not installed in the test environment
(run it with ``uv run --with mypy pytest tests/graph/test_graph_typing.py``).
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
    from budgie.graph import Id, Node, Ref, node, ref, field, positive, OnDelete
    from decimal import Decimal


    @node
    class Person(Node):
        name: str


    @node
    class Account(Node):
        name: str
        owner: Ref[Person] | None = ref(on_delete=OnDelete.CASCADE, default=None)


    @node
    class Transaction(Node):
        account: Ref[Account]
        amount: Decimal = field(check=positive, default=Decimal(1))


    person_id: Id[Person] = Id.new(Person)
    account_id: Id[Account] = Id.new(Account)
    wrong: Id[Person] = account_id                    # ERROR
    ok = Transaction(account_id)                       # positional, a Ref[Account] takes an Id[Account]
    bad = Transaction(person_id)                       # ERROR
    named = Account("main", person_id)                 # positional with a default-carrying ref field
    reveal_type(Account("a").id)
    reveal_type(account_id.kind)
    ref_alias: Ref[Account] = account_id               # Ref[T] is Id[T]
    ref_alias2: Ref[Person] = account_id               # ERROR
    """
)


@skipIf(importlib.util.find_spec("mypy") is None, "mypy is not installed")
class TestMypyDistinguishesKinds(TestCase):
    def run_mypy(self) -> list[str]:
        with tempfile.TemporaryDirectory() as folder:
            probe = Path(folder) / "probe.py"
            probe.write_text(SOURCE, encoding="utf-8")
            done = subprocess.run(
                [sys.executable, "-m", "mypy", "--strict", "--no-incremental", "--show-error-codes", str(probe)],
                cwd=ROOT, capture_output=True, text=True, env={"MYPYPATH": str(ROOT), "PATH": "/usr/bin:/bin"},
            )
        return [line.split("probe.py:", 1)[1] for line in done.stdout.splitlines() if "probe.py:" in line]

    def test_only_the_kind_mismatches_are_errors(self):
        lines = self.run_mypy()
        errors = sorted(int(line.split(":")[0]) for line in lines if " error:" in line)
        marked = [n for n, line in enumerate(SOURCE.splitlines(), start=1) if line.rstrip().endswith("# ERROR")]
        self.assertEqual(len(marked), 3)
        self.assertEqual(errors, marked, lines)

    def test_reveal_type_shows_the_kind(self):
        lines = "\n".join(self.run_mypy())
        self.assertIn("Id[Any]", lines)
        self.assertIn("type[probe.Account]", lines)
