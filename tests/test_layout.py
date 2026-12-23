"""The package layers: a module may import only from its own layer and the ones below it."""
import ast
from pathlib import Path
from unittest import TestCase

PACKAGE = Path(__file__).resolve().parents[1] / "budgie"

#: layer -> the layers it may import (besides itself). Lower layers know nothing of higher ones.
ALLOWED = {
    "graph": set(),  # the domain-agnostic kernel: it imports nothing of Budgie
    "utils": set(),
    "ledger": {"utils", "graph"},  # the records and the state are built on the kernel
    "analysis": {"utils", "ledger"},
    "matching": {"utils", "ledger"},
    "session": {"utils", "ledger"},
    "readers": {"utils", "ledger"},
    "project": {"utils", "ledger", "matching", "session", "graph"},
    "interchange": {"utils", "ledger", "analysis", "matching", "readers", "project"},
    "reports": {"utils", "ledger", "analysis", "interchange"},
    # the application layer: the use cases over the whole domain, with no screen
    "app": {"utils", "ledger", "analysis", "matching", "session", "project", "readers", "interchange", "reports"},
    "gui": {"utils", "ledger", "analysis", "matching", "session", "project", "readers", "interchange", "reports"},
}


def imports_of(path: Path) -> set[str]:
    """Every module a file imports, as dotted names."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
    return found


def private_kernel_imports(source: str) -> list[str]:
    """The private kernel modules (``budgie.graph._*``) that a source text imports, in any spelling."""
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found += [a.name for a in node.names if a.name.startswith("budgie.graph._")]
        elif isinstance(node, ast.ImportFrom) and node.module:
            if node.module.startswith("budgie.graph._"):
                found.append(node.module)
            elif node.module == "budgie.graph":
                found += [f"budgie.graph.{a.name}" for a in node.names if a.name.startswith("_")]
    return found


class TestLayers(TestCase):
    def test_every_package_is_a_known_layer(self):
        packages = {p.name for p in PACKAGE.iterdir() if p.is_dir() and (p / "__init__.py").exists()}
        self.assertEqual(set(ALLOWED), packages)

    def test_a_layer_imports_only_from_layers_below_it(self):
        for layer, allowed in ALLOWED.items():
            for path in (PACKAGE / layer).rglob("*.py"):
                for module in imports_of(path):
                    parts = module.split(".")
                    if parts[0] == "budgie" and len(parts) > 1 and parts[1] != layer:
                        with self.subTest(file=str(path.relative_to(PACKAGE)), imports=module):
                            self.assertIn(parts[1], allowed)

    def test_the_logic_beside_the_pages_does_not_import_qt(self):
        for path in (PACKAGE / "gui" / "logic").rglob("*.py"):
            with self.subTest(file=path.name):
                self.assertFalse([m for m in imports_of(path) if m.startswith("PyQt5")])

    def test_the_analysis_layer_knows_nothing_of_the_screen(self):
        for path in (PACKAGE / "analysis").rglob("*.py"):
            with self.subTest(file=path.name):
                self.assertFalse([m for m in imports_of(path) if m.startswith(("PyQt5", "budgie.gui"))])


class TestTheApplicationLayerHasNoScreen(TestCase):
    def test_app_imports_no_qt_and_nothing_of_the_gui(self):
        for path in (PACKAGE / "app").rglob("*.py"):
            with self.subTest(file=path.name):
                self.assertFalse([m for m in imports_of(path) if m.startswith(("PyQt5", "PyQt6", "PySide", "budgie.gui"))])


def kernel_imports(source: str) -> list[str]:
    """The ``budgie.graph`` modules that a source text imports, in any spelling (``from budgie import graph`` too)."""
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found += [a.name for a in node.names if a.name == "budgie.graph" or a.name.startswith("budgie.graph.")]
        elif isinstance(node, ast.ImportFrom) and node.module:
            if node.module == "budgie.graph" or node.module.startswith("budgie.graph."):
                found.append(node.module)
            elif node.module == "budgie" and any(a.name == "graph" for a in node.names):
                found.append("budgie.graph")
    return found


#: The packages that may import the kernel: the domain's two that persist and describe records.
KERNEL_USERS = frozenset({"graph", "ledger", "project"})


class TestOnlyTheLedgerAndTheProjectImportTheKernel(TestCase):
    def test_the_detector_sees_every_spelling(self):
        for source in ("import budgie.graph", "import budgie.graph.container", "from budgie.graph import Graph",
                       "from budgie.graph.ids import Id", "from budgie import graph"):
            with self.subTest(source=source):
                self.assertTrue(kernel_imports(source))
        for source in ("from budgie.ledger.ids import Id", "import budgie", "from budgie import ledger", "import graphlib"):
            with self.subTest(source=source):
                self.assertFalse(kernel_imports(source))

    def test_no_other_package_of_budgie_imports_the_kernel(self):
        for path in PACKAGE.rglob("*.py"):
            owner = path.relative_to(PACKAGE).parts[0]
            if owner in KERNEL_USERS:
                continue
            with self.subTest(file=str(path.relative_to(PACKAGE))):
                self.assertEqual(kernel_imports(path.read_text(encoding="utf-8")), [])


class TestKernelPrivacy(TestCase):
    def test_the_detector_sees_every_spelling_of_a_private_import(self):
        for source in ("import budgie.graph._components", "from budgie.graph._components import x",
                       "from budgie.graph import _components", "from budgie.graph import ids, _components"):
            with self.subTest(source=source):
                self.assertTrue(private_kernel_imports(source))
        for source in ("from budgie.graph import ids", "import budgie.graph", "from budgie.graph.ids import Id",
                       "from budgie.ledger import _x"):
            with self.subTest(source=source):
                self.assertFalse(private_kernel_imports(source))

    def test_no_module_outside_the_kernel_imports_a_private_kernel_module(self):
        for path in PACKAGE.rglob("*.py"):
            if (PACKAGE / "graph") in path.parents:
                continue
            with self.subTest(file=str(path.relative_to(PACKAGE))):
                self.assertEqual(private_kernel_imports(path.read_text(encoding="utf-8")), [])

    def test_the_kernel_imports_nothing_of_budgie_outside_itself(self):
        for path in (PACKAGE / "graph").rglob("*.py"):
            with self.subTest(file=path.name):
                outside = [m for m in imports_of(path)
                           if m.startswith("budgie") and m != "budgie.graph" and not m.startswith("budgie.graph.")]
                self.assertEqual(outside, [])


#: The nine stores, as the old per-store write methods name them.
_STORES = ("persons", "accounts", "transactions", "categories", "categorizations", "rules", "groups", "memberships",
           "goals")
OLD_WRITERS = frozenset(f"{verb}_{store}" for verb in ("with", "without") for store in _STORES)
ROOT = PACKAGE.parent


def old_writer_uses(source: str) -> list[str]:
    """The old per-store write methods (``with_persons``, ``without_rules`` ...) that a source text uses.

    A use is an attribute access (a call or a reference), a string that is exactly such a name (``getattr``) or an
    f-string that builds one (``f"with_{store}"``). A definition is not a use.
    """
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Attribute) and node.attr in OLD_WRITERS:
            found.append(node.attr)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in OLD_WRITERS:
            found.append(node.value)
        elif isinstance(node, ast.JoinedStr):
            head = node.values[0] if node.values else None
            if isinstance(head, ast.Constant) and isinstance(head.value, str) and head.value in ("with_", "without_"):
                found.append(head.value + "{...}")
    return found


class TestOneWritePath(TestCase):
    """``with_``, ``without`` and ``edit`` are the way to write; the old per-store methods stay only for the pages."""

    def test_the_detector_sees_every_spelling_of_an_old_writer(self):
        for source in ("s.with_persons(x)", "f = s.without_rules", "getattr(s, 'with_groups')", "getattr(s, f'with_{store}')",
                       "s.with_accounts(x).without_goals(y)"):
            with self.subTest(source=source):
                self.assertTrue(old_writer_uses(source))
        for source in ("s.with_(x)", "s.without(x)", "s.edit(put=x)", "def with_persons(self): pass", "s.with_name(x)",
                       "x = 'with_nothing'"):
            with self.subTest(source=source):
                self.assertFalse(old_writer_uses(source))

    def test_nothing_outside_the_pages_calls_an_old_writer(self):
        folders = [PACKAGE, ROOT / "tools", ROOT / "tests"]
        for folder in folders:
            for path in folder.rglob("*.py"):
                relative = path.relative_to(ROOT)
                if relative.parts[:2] == ("budgie", "gui") or path == Path(__file__):
                    continue
                if relative == Path("tests/ledger/test_write_methods.py"):
                    continue  # it tests the old methods against the new ones
                with self.subTest(file=str(relative)):
                    self.assertEqual(old_writer_uses(path.read_text(encoding="utf-8")), [])

    def test_the_old_writers_that_remain_are_exactly_those_the_pages_call(self):
        used = {name for path in (PACKAGE / "gui").rglob("*.py")
                for name in old_writer_uses(path.read_text(encoding="utf-8"))}
        state = ast.parse((PACKAGE / "ledger" / "state.py").read_text(encoding="utf-8"))
        defined = {node.name for node in ast.walk(state) if isinstance(node, ast.FunctionDef) and node.name in OLD_WRITERS}
        self.assertEqual(defined, used)
