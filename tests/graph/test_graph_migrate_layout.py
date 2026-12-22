"""Layout rules of the migration code: steps import no schema code (design 6.1 and 8), and the kernel imports no
test-only dependency."""
import ast
from pathlib import Path
from unittest import TestCase

HERE = Path(__file__).parent
KERNEL = HERE.parents[1] / "budgie" / "graph"

#: What a step module may import besides the standard library: the operations of the engine, nothing else.
ALLOWED = {"budgie.graph.migrate"}


def imports(path: Path) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.add(node.module)
    return found


class TestLayout(TestCase):
    def test_a_step_module_imports_no_schema_or_domain_code(self):
        stdlib = {"__future__", "typing", "uuid", "re", "decimal", "datetime", "json", "collections", "itertools"}
        for step_module in sorted(HERE.glob("toy_steps*.py")):
            for name in imports(step_module):
                with self.subTest(module=step_module.name, imports=name):
                    self.assertTrue(name in ALLOWED or name.split(".")[0] in stdlib, name)

    def test_the_check_would_catch_a_step_that_imports_the_schema(self):
        sample = HERE / "_never_written.py"
        self.assertFalse(sample.exists())
        tree = ast.parse("from toy_v3 import Shelf\nfrom budgie.graph import Node\nimport budgie.graph.schema")
        names = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | {
            a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        self.assertFalse(names <= ALLOWED)
        self.assertEqual(sorted(names - ALLOWED), ["budgie.graph", "budgie.graph.schema", "toy_v3"])

    def test_the_kernel_does_not_import_hypothesis_or_a_test_module(self):
        for module in sorted(KERNEL.glob("*.py")):
            for name in imports(module):
                with self.subTest(module=module.name, imports=name):
                    self.assertNotEqual(name.split(".")[0], "hypothesis")
                    self.assertFalse(name.startswith(("toy_", "graph_", "tests")), name)
