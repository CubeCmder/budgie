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
    # the viewmodels: what a screen shows and does, in plain Python, on top of the application layer
    "viewmodels": {"utils", "ledger", "analysis", "matching", "session", "project", "readers", "interchange", "reports",
                   "app"},
    # the views: Qt and the viewmodels. The rest is what a page that has not moved yet still imports (NOT_YET_MOVED).
    "gui": {"utils", "ledger", "analysis", "matching", "session", "project", "readers", "interchange", "reports", "app",
            "viewmodels"},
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


class TestViewsKnowNothingOfTheDomain(TestCase):
    """A view imports Qt and the viewmodels. The files below have not been moved yet; the list shrinks, never grows."""

    #: The packages a view may not import (``utils`` holds no domain, and the kernel is checked elsewhere).
    DOMAIN = frozenset(ALLOWED["viewmodels"]) - {"utils"}

    #: Files of ``gui/`` that still import the domain or the application layer (``budgie/gui``-relative, sorted).
    NOT_YET_MOVED = (
        "app.py", "dialogs/categorize_preview.py", "dialogs/category_dialogs.py", "dialogs/category_picker.py",
        "dialogs/import_wizard.py", "dialogs/rule_editor.py", "dialogs/transaction_editor.py",
        "logic/account_filter.py", "logic/budget_card.py", "logic/category_filter.py", "logic/category_ops.py",
        "logic/dashboard_data.py", "logic/drill.py", "logic/export_form.py", "logic/filter_state.py",
        "logic/goal_form.py", "logic/group_filter.py", "logic/history_rows.py", "logic/import_flow.py",
        "logic/movers_card.py", "logic/period_choice.py", "logic/presentation.py", "logic/set_summary.py",
        "logic/stat_changes.py", "logic/stream_card.py", "pages/accounts_page.py", "pages/audit_page.py",
        "pages/categories_page.py", "pages/dashboard_page.py", "pages/export_page.py", "pages/transactions_page.py",
        "project_manager.py", "widgets/account_filter.py", "widgets/budget_list.py", "widgets/category_colors.py",
        "widgets/category_detail.py", "widgets/category_pie.py", "widgets/category_rows.py",
        "widgets/dashboard_charts.py", "widgets/edits.py", "widgets/filter_panel.py", "widgets/goal_editor.py",
        "widgets/group_filter.py", "widgets/overview_card.py", "widgets/overview_cards.py", "widgets/set_line.py",
        "widgets/transaction_card.py", "widgets/transaction_table.py",
    )

    def found(self) -> list[str]:
        """The files of ``gui/`` that import a package of the domain or of the application layer."""
        files = []
        for path in sorted((PACKAGE / "gui").rglob("*.py")):
            owners = {m.split(".")[1] for m in imports_of(path) if m.startswith("budgie.")}
            if owners & self.DOMAIN:
                files.append(path.relative_to(PACKAGE / "gui").as_posix())
        return files

    def test_the_files_not_yet_moved_are_exactly_these(self):
        self.assertEqual(list(self.NOT_YET_MOVED), self.found())

    #: The views that have been moved, with the adapter they use.
    MOVED = ("binding.py", "pages/groups_page.py", "dialogs/group_dialogs.py", "dialogs/group_pick.py")

    def test_a_moved_page_and_its_adapter_import_no_domain(self):
        for name in self.MOVED:
            with self.subTest(file=name):
                self.assertNotIn(name, self.found())

    def test_a_view_calls_its_viewmodel_only_inside_acting(self):
        """``acting`` shows the notice of a refusal and keeps a bug from ending the process: a call outside it loses both."""
        for name in self.MOVED:
            with self.subTest(file=name):
                self.assertEqual([], unguarded_intents((PACKAGE / "gui" / name).read_text(encoding="utf-8")))

    def test_the_detector_of_unguarded_calls_sees_them(self):
        self.assertEqual([1], unguarded_intents("self._vm.delete()"))
        self.assertEqual([2], unguarded_intents("with other(self):\n    self._vm.delete()"))
        self.assertEqual([], unguarded_intents("with acting(self, self._vm):\n    x = self._vm.form()\n    if x: self._vm.go()"))
        self.assertEqual([], unguarded_intents("state = self._vm.state"))

    def test_viewmodels_import_no_qt_and_nothing_of_the_gui(self):
        for path in (PACKAGE / "viewmodels").rglob("*.py"):
            with self.subTest(file=path.name):
                self.assertFalse([m for m in imports_of(path) if m.startswith(("PyQt5", "PyQt6", "PySide", "budgie.gui"))])


def unguarded_intents(source: str) -> list[int]:
    """The lines of a view that call a method of its viewmodel (``self._vm``) outside a ``with acting(...)``."""
    def is_acting(item: ast.withitem) -> bool:
        call = item.context_expr
        return isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == "acting"

    def visit(node: ast.AST, guarded: bool) -> None:
        if isinstance(node, ast.With):
            guarded = guarded or any(is_acting(item) for item in node.items)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            owner = node.func.value
            if isinstance(owner, ast.Attribute) and owner.attr == "_vm" and not guarded:
                found.append(node.lineno)
        for child in ast.iter_child_nodes(node):
            visit(child, guarded)

    found: list[int] = []
    visit(ast.parse(source), False)
    return found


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


#: The nine stores, as the old per-store write methods named them.
_STORES = ("persons", "accounts", "transactions", "categories", "categorizations", "rules", "groups", "memberships",
           "goals")
OLD_WRITERS = frozenset(f"{verb}_{store}" for verb in ("with", "without") for store in _STORES)
ROOT = PACKAGE.parent


def old_writer_uses(source: str) -> list[str]:
    """The old per-store write methods (``with_persons``, ``without_rules`` ...) that a source text uses or defines.

    A use is an attribute access (a call or a reference), a definition of such a method, a string that is exactly such
    a name (``getattr``) or an f-string that builds one (``f"with_{store}"``).
    """
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Attribute) and node.attr in OLD_WRITERS:
            found.append(node.attr)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in OLD_WRITERS:
            found.append(node.name)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in OLD_WRITERS:
            found.append(node.value)
        elif isinstance(node, ast.JoinedStr):
            head = node.values[0] if node.values else None
            if isinstance(head, ast.Constant) and isinstance(head.value, str) and head.value in ("with_", "without_"):
                found.append(head.value + "{...}")
    return found


class TestOneWritePath(TestCase):
    """``with_``, ``without`` and ``edit`` are the one way to write; the old per-store methods are gone."""

    def test_the_detector_sees_every_spelling_of_an_old_writer(self):
        for source in ("s.with_persons(x)", "f = s.without_rules", "getattr(s, 'with_groups')", "getattr(s, f'with_{store}')",
                       "s.with_accounts(x).without_goals(y)", "def with_persons(self): pass"):
            with self.subTest(source=source):
                self.assertTrue(old_writer_uses(source))
        for source in ("s.with_(x)", "s.without(x)", "s.edit(put=x)", "s.with_name(x)", "x = 'with_nothing'"):
            with self.subTest(source=source):
                self.assertFalse(old_writer_uses(source))

    def test_no_such_method_exists_or_is_used_anywhere(self):
        for folder in (PACKAGE, ROOT / "tools", ROOT / "tests"):
            for path in folder.rglob("*.py"):
                if path == Path(__file__):
                    continue
                with self.subTest(file=str(path.relative_to(ROOT))):
                    self.assertEqual(old_writer_uses(path.read_text(encoding="utf-8")), [])


#: Where a command may be built: inside a function that is itself inside another (the builder a page hands to
#: ``apply_or_warn``, a local ``def build()``), or inside a lambda. A command built in the body of a method is built
#: outside the ``try`` of the helper, and a refusal raised there would leave the Qt slot.
_BUILDERS = (ast.Lambda, ast.FunctionDef, ast.AsyncFunctionDef)


def commands_built_outside_a_callable(source: str) -> list[str]:
    """The calls to a function of ``budgie.app.commands`` that are not made inside a lambda or a nested function.

    A call is ``commands.name(...)``, or ``name(...)`` for a ``name`` imported from ``budgie.app.commands`` (the ``Command``
    class itself is not a command). It is allowed inside a lambda, inside a function defined in another function, and
    inside the body of ``with acting(...)`` (the viewmodels' own helper, which does the same catching).

    Parameters
    ----------
    source : str
        The Python source.

    Returns
    -------
    list[str]
        The names called, in source order; empty when every call is inside a callable.
    """
    tree = ast.parse(source)
    imported = {alias.asname or alias.name for node in ast.walk(tree)
                if isinstance(node, ast.ImportFrom) and node.module == "budgie.app.commands"
                for alias in node.names if alias.name not in ("Command",)}
    found: list[str] = []

    def visit(node: ast.AST, functions: int, lambdas: int, acting: bool) -> None:
        if isinstance(node, ast.Call):
            func = node.func
            name = None
            if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id == "commands":
                name = func.attr
            elif isinstance(func, ast.Name) and func.id in imported:
                name = func.id
            if name is not None and not (acting or lambdas or functions >= 2):
                found.append(name)
        if isinstance(node, ast.With) and any(
                isinstance(item.context_expr, ast.Call) and getattr(item.context_expr.func, "id", "") == "acting"
                for item in node.items):
            for item in node.items:
                visit(item, functions, lambdas, acting)
            for child in node.body:
                visit(child, functions, lambdas, True)
            return
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.Lambda):
                visit(child, functions, lambdas + 1, acting)
            elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                visit(child, functions + 1, lambdas, acting)
            else:
                visit(child, functions, lambdas, acting)

    visit(tree, 0, 0, False)
    return found


class TestPagesBuildCommandsInsideTheHelper(TestCase):
    """A command can be refused as it is built (a record gone, an amount wrong): it must be built where it is caught."""

    def test_the_detector_tells_a_builder_from_a_bare_call(self):
        bare = ("from budgie.app import commands\n"
                "class P:\n    def go(self):\n        apply_or_warn(self, commands.delete_person(s, i))\n")
        self.assertEqual(["delete_person"], commands_built_outside_a_callable(bare))
        imported = ("from budgie.app.commands import delete_person\n"
                    "class P:\n    def go(self):\n        delete_person(s, i)\n")
        self.assertEqual(["delete_person"], commands_built_outside_a_callable(imported))
        module_level = "from budgie.app import commands\ncommands.add_person('a', 'b')\n"
        self.assertEqual(["add_person"], commands_built_outside_a_callable(module_level))
        for fine in ("class P:\n    def go(self):\n        apply_or_warn(self, lambda: commands.add_person(n, c))\n",
                     "class P:\n    def go(self):\n        def build():\n            return commands.add_person(n, c)\n",
                     "class P:\n    def go(self):\n        with acting(self, vm):\n            commands.add_person(n, c)\n",
                     "class P:\n    def go(self):\n        return Command('x', change)\n",
                     "from budgie.app.commands import Command\nclass P:\n    def go(self):\n        return Command('x', c)\n"):
            with self.subTest(source=fine):
                self.assertEqual([], commands_built_outside_a_callable(fine))

    def test_the_detector_sees_through_a_nested_expression(self):
        source = ("class P:\n    def go(self):\n        if ok:\n            x = [commands.add_person(n, c) for n in names]\n")
        self.assertEqual(["add_person"], commands_built_outside_a_callable(source))
        nested = ("class P:\n    def go(self):\n        apply_or_warn(self, lambda: self.f(commands.add_person(n, c)))\n")
        self.assertEqual([], commands_built_outside_a_callable(nested))

    def test_no_file_of_the_interface_builds_a_command_outside_a_callable(self):
        checked = 0
        for path in (PACKAGE / "gui").rglob("*.py"):
            checked += 1
            with self.subTest(file=str(path.relative_to(PACKAGE))):
                self.assertEqual([], commands_built_outside_a_callable(path.read_text(encoding="utf-8")))
        self.assertGreater(checked, 50)
