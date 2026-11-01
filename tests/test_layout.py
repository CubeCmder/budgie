"""The package layers: a module may import only from its own layer and the ones below it."""
import ast
from pathlib import Path
from unittest import TestCase

PACKAGE = Path(__file__).resolve().parents[1] / "budgie"

#: layer -> the layers it may import (besides itself). Lower layers know nothing of higher ones.
ALLOWED = {
    "utils": set(),
    "ledger": {"utils"},
    "analysis": {"utils", "ledger"},
    "matching": {"utils", "ledger"},
    "session": {"utils", "ledger"},
    "readers": {"utils", "ledger"},
    "project": {"utils", "ledger", "matching", "session"},
    "interchange": {"utils", "ledger", "analysis", "matching", "readers", "project"},
    "reports": {"utils", "ledger", "analysis", "interchange"},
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
