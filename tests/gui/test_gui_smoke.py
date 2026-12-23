"""The desktop UI, driven without a screen (Qt's offscreen platform): every page builds, shows the
project, and every edit goes through the project so it is saved and can be undone.

Nothing here opens a modal dialog: pages are driven through the same methods their buttons call.
"""
import dataclasses
import os
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PyQt5.QtCore import QEvent, QSettings
    from budgie.gui.settings import app_settings
    from PyQt5.QtWidgets import QApplication, QDialog, QLabel, QLineEdit, QMessageBox
    HAVE_QT = True
except ImportError:   # pragma: no cover
    HAVE_QT = False

from budgie.ledger.records.categorization import Categorization
from budgie.gui.logic.category_ops import rules_of
from budgie.analysis.entries import build_entries
from budgie.ledger.grouping import create_group_with, members_of
from budgie.project import ProjectFile
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord
from budgie.ledger.records.groups import GroupRecord
from budgie.ledger.records.person import PersonRecord
from tests.interchange.test_interchange_categories import rules_json
from budgie.ledger.records.rules import KeywordSpec, RuleRecord
from budgie.matching.matcher import describe

STATEMENT = (
    "Date,Description,Amount,Merchant\n"
    "2026-01-02,TIM HORTONS #1,-4.50,Tim\n"
    "2026-01-03,IGA EXTRA,-30.00,IGA\n"
    "2026-01-04,MYSTERY SHOP,-9.99,\n"
    "2026-01-05,PAYROLL DEPOSIT,1000.00,Boss\n"
)

pytestmark = pytest.mark.integration   # builds real windows: slower than the rest


def flush() -> None:
    """Run pending events, including widgets removed with deleteLater."""
    QApplication.processEvents()
    QApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    QApplication.processEvents()


def require_isolated_settings() -> None:
    """Refuse to go on when the settings are the real ones of the person who runs this.

    ``GuiCase`` clears the app's settings (the recent projects, the startup option, the import layouts). ``conftest.py``
    points them at a temporary file for a run of pytest; a script that imports ``GuiCase`` (a screenshot, a probe) has no
    conftest, and clearing then wipes the settings of the user. Such a script sets ``BUDGIE_SETTINGS_FILE`` first.

    Raises
    ------
    RuntimeError
        When ``BUDGIE_SETTINGS_FILE`` is not set.
    """
    from budgie.gui.settings import OVERRIDE_VARIABLE
    if not os.environ.get(OVERRIDE_VARIABLE):
        raise RuntimeError(
            f"GuiCase clears the app settings and {OVERRIDE_VARIABLE} is not set, so these would be the real ones. "
            "Run under pytest, or set the variable to a temporary file before importing anything of budgie.")


@unittest.skipUnless(HAVE_QT, "PyQt5 is not installed")
class GuiCase(unittest.TestCase):
    app = None

    @classmethod
    def setUpClass(cls):
        from budgie.gui.app import BudgieApp
        require_isolated_settings()
        app_settings().clear()
        cls.app = BudgieApp.instance() or BudgieApp([])

    def setUp(self):
        from budgie.gui.app import MainWindow
        from budgie.gui.widgets.lazy import ReloadingPage
        require_isolated_settings()
        app_settings().clear()
        # These tests read pages they never show: every page redraws at once here (test_lazy_pages covers the rest).
        ReloadingPage.lazy = False
        self.addCleanup(setattr, ReloadingPage, "lazy", True)
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        # The manager's settings (recent projects, auto-save) live in a file of this test, not in the registry:
        # a QSettings object that is cleared and reused loses later writes, and tests must not touch real settings.
        self.app.projects.machine.store = QSettings(str(Path(self.folder.name) / "settings.ini"), QSettings.IniFormat)
        self.projects = self.app.projects
        self.addCleanup(self._destroy_window)   # registered first, so it runs after the cleanups below
        self.addCleanup(self.projects.close_project)
        self.window = MainWindow()
        self.addCleanup(self.window.close)
        self.csv = Path(self.folder.name) / "statement.csv"
        self.csv.write_text(STATEMENT, encoding="utf-8")

    def _destroy_window(self):
        """Delete this test's window. One hidden window per test would keep listening to the shared project
        manager, and every later edit would redraw all of them (the suite took six minutes)."""
        window = getattr(self, "window", None)
        if window is not None:
            window.deleteLater()
        flush()

    def open_project(self):
        assert self.projects.new_project(Path(self.folder.name) / "test.budgie"), self.projects.last_error

    def seed(self):
        """A project with a person, an account, categories with a rule, and the statement imported."""
        from budgie.gui.logic.import_flow import build_preview
        from budgie.readers.parsed import ColumnMapping
        self.open_project()
        self.person = PersonRecord(uuid4(), "Alex", "#1D9E75")
        self.account = AccountRecord(uuid4(), "Main", AccountType.CHECKING, owner_id=self.person.id)
        self.expense = CategoryRecord(uuid4(), "Expense", CategoryLevel.One)
        self.income = CategoryRecord(uuid4(), "Income", CategoryLevel.One)
        self.food = CategoryRecord(uuid4(), "Food", CategoryLevel.Two, self.expense.id)
        self.coffee = CategoryRecord(uuid4(), "Coffee", CategoryLevel.Three, self.food.id)
        self.pay = CategoryRecord(uuid4(), "Employment", CategoryLevel.Two, self.income.id)
        self.rule = RuleRecord(uuid4(), self.coffee.id, KeywordSpec("tim hortons"))
        self.projects.apply(
            lambda s: s.with_(self.person).with_(self.account)
            .with_(self.expense, self.income, self.food, self.coffee, self.pay).with_(self.rule),
            "Seed")
        layout = ColumnMapping(date="Date", amount="Amount", description="Description", merchant="Merchant")
        preview = build_preview(self.projects.state, self.account.id, self.csv, layout)
        self.projects.apply(preview.plan.verdict(), "Import")

    def page(self, name):
        return self.window._pages[name]


class TestShell(GuiCase):
    def test_every_page_builds_and_shows_without_a_project(self):
        for index in range(self.window.stack.count()):
            self.window._switch_page(index)
            flush()
        self.assertEqual("Budgie", self.window.windowTitle())

    def test_the_title_follows_the_project(self):
        self.open_project()
        self.assertEqual("Budgie — test", self.window.windowTitle())
        self.projects.close_project()
        self.assertEqual("Budgie", self.window.windowTitle())

    def test_every_page_shows_a_seeded_project(self):
        self.seed()
        for index in range(self.window.stack.count()):
            self.window._switch_page(index)
            flush()
        self.assertIn("4 transactions", self.page("Transactions")._set_line.text())
        self.assertIn("1 person · 1 account", self.page("Accounts & Persons")._subtitle.text())
        self.assertIn("2 categories · 1 subcategories", self.page("Categories")._subtitle.text())
        self.assertIn("4 transactions", self.page("Dashboard")._set_line.text())

    def test_a_destroyed_window_stops_listening_to_the_project(self):
        """Pages connect with bound slots: a lambda would stay connected and call into deleted widgets."""
        from budgie.gui.app import MainWindow
        signals = (self.projects.stateChanged, self.projects.projectChanged, self.projects.dirtyChanged)
        before = [self.projects.receivers(signal) for signal in signals]
        extra = MainWindow()
        self.assertGreater(self.projects.receivers(self.projects.stateChanged), before[0])
        extra.deleteLater()
        flush()
        self.assertEqual([self.projects.receivers(signal) for signal in signals], before)


class TestUndo(GuiCase):
    def test_ctrl_z_undoes_and_redo_redoes_the_last_change(self):
        self.seed()
        before = len(self.projects.state.transactions)
        page = self.page("Transactions")
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            page._delete_rows([page._visible[0]])
        self.assertEqual(before - 1, len(self.projects.state.transactions))
        self.window._undo()
        self.assertEqual(before, len(self.projects.state.transactions))
        self.window._redo()
        self.assertEqual(before - 1, len(self.projects.state.transactions))

    def test_undo_with_nothing_to_undo_or_no_project_does_nothing(self):
        self.window._undo()      # no project
        self.open_project()
        self.window._undo()      # nothing done yet
        self.window._redo()
        self.assertEqual(0, len(self.projects.state.transactions))

    def test_every_change_is_saved_and_reopens(self):
        self.seed()
        path = self.projects.path
        _, state = ProjectFile.open(path)
        self.assertEqual(4, len(state.transactions))
        self.window._undo()      # undo the import
        _, state = ProjectFile.open(path)
        self.assertEqual(0, len(state.transactions))


class TestTransactionsPage(GuiCase):
    def test_categorizing_by_hand_is_manual_and_clearing_removes_it(self):
        self.seed()
        page = self.page("Transactions")
        target = next(r for r in page._all_rows if r.txn.description == "IGA EXTRA")
        page._picker_pending = [target.id]
        page._on_picker_chosen(self.coffee.id)
        assignment = self.projects.state.categorizations[target.id]
        self.assertEqual((self.coffee.id, True), (assignment.target_id, assignment.source.is_manual))
        page._picker_pending = [target.id]
        page._on_picker_chosen(None)
        self.assertNotIn(target.id, self.projects.state.categorizations)

    def test_search_filters_the_visible_rows(self):
        self.seed()
        page = self.page("Transactions")
        self.assertEqual(4, len(page._visible))
        page._panel._search.setText("iga")
        flush()
        self.assertEqual(["IGA EXTRA"], [r.txn.description for r in page._visible])

    def test_the_amount_filter_keeps_both_extremes(self):
        self.seed()
        page = self.page("Transactions")
        self.assertEqual(4, len(page._visible))   # the slider starts at the smallest and the largest amount

    def test_delete_is_one_undoable_change(self):
        self.seed()
        page = self.page("Transactions")
        entry = page._visible[0]
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            page._delete_rows([entry])
        self.assertEqual(3, len(self.projects.state.transactions))
        self.assertNotIn(entry.id, self.projects.state.transactions)
        self.assertEqual("Delete 1 transaction(s)", self.projects.history().current.label)
        self.window._undo()
        self.assertIn(entry.id, self.projects.state.transactions)

    def test_edit_keeps_the_categorization(self):
        from budgie.gui.dialogs.transaction_editor import TransactionEditor
        self.seed()
        page = self.page("Transactions")
        entry = next(r for r in page._all_rows if r.txn.description == "IGA EXTRA")
        self.projects.apply(lambda s: s.with_(Categorization(self.coffee.id).for_transaction(entry.id)))
        values = (self.account, entry.txn.date, float(entry.txn.amount), "IGA EXTRA FOODS", entry.txn.merchant,
                  entry.txn.notes)
        with patch.object(TransactionEditor, "exec_", return_value=QDialog.Accepted), \
                patch.object(TransactionEditor, "values", return_value=values):
            page._edit_transaction(entry)
        self.assertEqual("Edit transaction IGA EXTRA FOODS", self.projects.history().current.label)
        self.assertIn(entry.id, self.projects.state.categorizations)
        self.assertEqual("IGA EXTRA FOODS", self.projects.state.transactions[entry.id].description)

    def test_a_short_list_is_drawn_whole(self):
        self.seed()
        page = self.page("Transactions")
        self.assertEqual(4, len(page._window.cards))


class TestCategoriesPage(GuiCase):
    def test_selecting_each_kind_of_node_draws_its_detail(self):
        self.seed()
        page = self.page("Categories")
        for selection in (("cat", self.food.id), ("sub", self.coffee.id), ("uncat", None)):
            page._select(selection)
            flush()
        self.assertEqual(("uncat", None), page._selection)

    def test_the_rule_hits_are_counted_live(self):
        self.seed()
        page = self.page("Categories")
        page._select(("sub", self.coffee.id))
        flush()
        from budgie.gui.logic.category_ops import rule_matches
        result = rule_matches(self.projects.state, rules_of(self.projects.state, self.coffee.id))
        self.assertEqual((1,), result.hits)

    def test_a_deleted_selection_clears_itself(self):
        self.seed()
        page = self.page("Categories")
        page._select(("sub", self.coffee.id))
        self.projects.apply(lambda s: s.without(self.coffee.id), "Delete")
        flush()
        self.assertIsNone(page._selection)

    def test_deleting_a_category_keeps_its_rules_detached(self):
        self.seed()
        self.projects.apply(lambda s: s.without(self.coffee.id), "Delete")
        self.assertIn(self.rule.id, self.projects.state.rules)

    def test_rename_and_add_rule_are_changes(self):
        self.seed()
        page = self.page("Categories")
        page._select(("sub", self.coffee.id))
        page._detail._rename(self.coffee, "Cafe")
        self.assertEqual("Cafe", self.projects.state.categories[self.coffee.id].name)
        row = page._detail._build_add_pattern_editor(self.projects.state.categories[self.coffee.id])
        row.findChild(QLineEdit).setText("starbucks")
        row.findChild(QLineEdit).returnPressed.emit()
        self.assertEqual(2, len(rules_of(self.projects.state, self.coffee.id)))
        self.assertEqual(f"Add rule {describe(KeywordSpec('starbucks'))} to Cafe", self.projects.history().current.label)
        self.window._undo()
        self.assertEqual(1, len(rules_of(self.projects.state, self.coffee.id)))


class TestUpdateCategoriesFromFile(GuiCase):
    """Import / update: a changed file brings the categories of the project up to date, in one undoable step."""

    def tree_file(self, keys=("tim hortons",), extra=None) -> Path:
        import json
        coffee = {"rules": rules_json(keys=keys), "description": "Coffee shops"}
        tree = {"Expense": {"subs": {"Food": {"subs": {"Coffee": coffee, **(extra or {})}}}}, "Income": {"subs": {"Employment": {}}}}
        path = Path(self.folder.name) / "tree.json"
        path.write_text(json.dumps(tree), encoding="utf-8")
        return path

    def dialog_for(self, path: Path):
        from budgie.gui.dialogs.category_dialogs import ImportCategoriesDialog
        dialog = ImportCategoriesDialog(self.projects.state)
        self.addCleanup(dialog.close)
        dialog._path.setText(str(path))
        dialog._update_preview()
        return dialog

    def test_the_preview_says_what_would_change(self):
        self.seed()
        dialog = self.dialog_for(self.tree_file(keys=("tim hortons", "starbucks")))
        self.assertIn("1 updated (1 rule added, 1 description)", dialog._hint.text())
        self.assertTrue(dialog._import_btn.isEnabled())
        self.assertIn("Coffee: +1 rule", dialog._details.text())

    def test_a_file_that_agrees_leaves_nothing_to_apply(self):
        self.seed()
        self.projects.apply(lambda s: s.with_(dataclasses.replace(self.coffee, description="Coffee shops")), "Describe")
        dialog = self.dialog_for(self.tree_file())
        self.assertFalse(dialog._import_btn.isEnabled())

    def test_switching_updates_off_leaves_only_new_categories(self):
        self.seed()
        path = self.tree_file(keys=("tim hortons", "starbucks"))
        dialog = self.dialog_for(path)
        dialog._update_existing.setChecked(False)
        self.assertFalse(dialog._remove_missing.isEnabled())
        self.assertFalse(dialog._import_btn.isEnabled())            # nothing is new, and updating is off

    def test_the_removal_option_changes_the_plan(self):
        self.seed()
        path = self.tree_file(keys=("starbucks",))
        dialog = self.dialog_for(path)
        self.assertEqual(0, dialog.sync().rules_removed)
        dialog._remove_missing.setChecked(True)
        self.assertEqual(1, dialog.sync().rules_removed)

    def test_the_page_applies_the_update_and_undo_reverts_it(self):
        from PyQt5.QtWidgets import QDialog
        from budgie.gui.dialogs.category_dialogs import ImportCategoriesDialog
        self.seed()
        page = self.page("Categories")
        path = self.tree_file(keys=("tim hortons", "starbucks"), extra={"Bakery": {"rules": rules_json(keys=["boulangerie"])}})

        def accept(dialog):
            dialog._path.setText(str(path))
            dialog._update_preview()
            return QDialog.Accepted
        original = ImportCategoriesDialog.exec_
        ImportCategoriesDialog.exec_ = accept
        self.addCleanup(setattr, ImportCategoriesDialog, "exec_", original)
        page._import_json()
        state = self.projects.state
        self.assertEqual(2, len(rules_of(self.projects.state, self.coffee.id)))
        self.assertEqual("Coffee shops", state.categories[self.coffee.id].description)
        self.assertIn("Bakery", {c.name for c in state.categories.values()})
        self.window._undo()
        self.assertEqual(1, len(rules_of(self.projects.state, self.coffee.id)))
        self.assertNotIn("Bakery", {c.name for c in self.projects.state.categories.values()})


class TestAccountsPage(GuiCase):
    def test_balances_and_counts_come_from_the_transactions(self):
        self.seed()
        page = self.page("Accounts & Persons")
        self.assertEqual(Decimal("955.51"), page._balances[self.account.id])
        self.assertEqual(4, page._activity[self.account.id][0])

    def test_a_person_added_through_the_page_appears(self):
        self.seed()
        page = self.page("Accounts & Persons")
        from budgie.gui.pages.accounts_page import PersonDialog
        with patch.object(PersonDialog, "exec_", return_value=QDialog.Accepted), \
                patch.object(PersonDialog, "name", return_value="Sam"):
            page._add_person()
        self.assertEqual(2, len(page._persons()))
        self.assertEqual("Add person Sam", self.projects.history().current.label)

    def test_name_checks_ignore_case(self):
        from budgie.gui.pages.accounts_page import PersonDialog
        from budgie.gui.widgets.edits import REFUSED_TITLE
        self.seed()
        page = self.page("Accounts & Persons")
        before = self.projects.state
        with patch.object(PersonDialog, "exec_", return_value=QDialog.Accepted), \
                patch.object(PersonDialog, "name", return_value=" ALEX "), \
                patch.object(QMessageBox, "warning") as warning:
            page._add_person()
        self.assertIs(before, self.projects.state)
        self.assertEqual(REFUSED_TITLE, warning.call_args.args[1])
        self.assertIn("Alex", warning.call_args.args[2])


class TestAppIcon(GuiCase):
    def test_the_icon_file_exists_and_the_window_uses_it(self):
        from budgie.gui.app import app_icon
        icon = app_icon()
        self.assertFalse(icon.isNull())
        self.assertFalse(icon.pixmap(32, 32).isNull())
        self.assertFalse(self.window.windowIcon().isNull())


class TestEnterConfirmsDialogs(GuiCase):
    """Enter must press the confirming button, not Cancel (which is added first to the footer)."""

    def test_enter_in_the_person_dialog_accepts_it(self):
        from PyQt5.QtCore import Qt
        from PyQt5.QtTest import QTest
        from budgie.gui.pages.accounts_page import PersonDialog
        dialog = PersonDialog()
        dialog.show()
        QTest.keyClicks(dialog._name, "Alex")
        QTest.keyClick(dialog._name, Qt.Key_Return)
        self.assertEqual(PersonDialog.Accepted, dialog.result())
        self.assertEqual("Alex", dialog.name())

    def test_the_account_dialog_defaults_to_save_not_cancel(self):
        from PyQt5.QtWidgets import QPushButton
        from budgie.gui.pages.accounts_page import AccountDialog
        self.seed()
        dialog = AccountDialog(list(self.app.projects.state.persons.values()))
        buttons = {b.text(): b for b in dialog.findChildren(QPushButton)}
        self.assertTrue(buttons["Save"].isDefault())
        self.assertFalse(buttons["Cancel"].autoDefault())


class TestDashboard(GuiCase):
    def test_the_stat_cards_add_up_the_rows(self):
        self.seed()
        self.projects.apply(lambda s: s.with_(
            *[Categorization(self.pay.id).for_transaction(t.id) for t in s.transactions.values() if t.amount > 0]), "Pay")
        flush()
        page = self.page("Dashboard")
        self.assertEqual("$1,000", page._stat_income._value.text())
        self.assertEqual("$44", page._stat_expenses._value.text())   # 4.50 + 30 + 9.99, a magnitude, to the dollar
        self.assertIn("4 transactions", page._set_line.text())

    def test_drilling_into_a_pie_slice_and_back(self):
        self.seed()
        self.projects.apply(lambda s: s.with_(
            *[Categorization(self.coffee.id).for_transaction(t.id) for t in s.transactions.values() if t.amount < 0]), "Cats")
        flush()
        from budgie.gui.widgets.category_pie import CategoryPieCard
        card = next(c for c in self.page("Dashboard")._cards if isinstance(c, CategoryPieCard))
        self.assertEqual(["Food"], [s.label for s in card._slices])
        card._on_slice(0)
        self.assertEqual(["Coffee"], [s.label for s in card._slices])
        card._go_up()
        self.assertEqual(["Food"], [s.label for s in card._slices])


class TestImportWizard(GuiCase):
    def test_the_wizard_imports_the_statement_and_remembers_the_mapping(self):
        from budgie.gui.dialogs.import_wizard import ImportWizard
        self.open_project()
        account = AccountRecord(uuid4(), "Main", AccountType.CHECKING)
        self.projects.apply(lambda s: s.with_(account), "Account")
        wizard = ImportWizard(path=str(self.csv))
        self.assertEqual("4 rows · 4 new", wizard._status.text().split("\n")[0])
        self.assertTrue(wizard._next_btn.isEnabled())
        wizard._go_next()          # the confirm step
        wizard._go_next()          # Import
        self.assertEqual(4, wizard.imported_count)
        self.assertEqual(4, len(self.projects.state.transactions))
        self.window._undo()
        self.assertEqual(0, len(self.projects.state.transactions))

    def test_a_reimport_is_held_back_until_the_user_releases_it(self):
        from budgie.gui.dialogs.import_wizard import ImportWizard
        self.seed()
        wizard = ImportWizard(path=str(self.csv))
        self.assertIn("4 held back", wizard._status.text())
        wizard._go_next()
        self.assertEqual(1, len(wizard._run_checks))
        wizard._go_next()          # Import with the run unticked: nothing is added
        self.assertEqual(4, len(self.projects.state.transactions))
        wizard = ImportWizard(path=str(self.csv))
        wizard._go_next()
        wizard._run_checks[0][0].setChecked(True)
        wizard._go_next()
        self.assertEqual(8, len(self.projects.state.transactions))

    def test_a_wrong_mapping_disables_continue_and_explains(self):
        from budgie.gui.dialogs.import_wizard import ImportWizard
        self.seed()
        wizard = ImportWizard(path=str(self.csv))
        wizard._map_combos["amount"].setCurrentText("Date")   # not an amount: every row has an issue
        self.assertFalse(wizard._next_btn.isEnabled())


class TestAutoCategorize(GuiCase):
    def test_the_preview_lists_what_would_change_and_commit_applies_it(self):
        from budgie.matching.categorizer import categorize
        from budgie.gui.dialogs.categorize_preview import proposed_changes
        self.seed()
        preview = self.projects.preview(categorize(self.projects.state, label="Auto-categorize"))
        changes = proposed_changes(preview)
        self.assertEqual(["TIM HORTONS #1"], [c.description for c in changes])
        self.assertEqual(("Uncategorized", "Expense > Food > Coffee"), (changes[0].current, changes[0].proposed))
        self.assertEqual(0, len(self.projects.state.categorizations))      # nothing applied yet
        self.projects.commit(preview)
        self.assertEqual(1, len(self.projects.state.categorizations))
        self.window._undo()
        self.assertEqual(0, len(self.projects.state.categorizations))


class TestBackgroundCategorize(GuiCase):
    """The button runs the engine as a task; the dialog opens on the interface thread when it ends."""

    def setUp(self):
        super().setUp()
        self.tasks = self.app.tasks
        self.addCleanup(self.tasks.shutdown)
        self.tasks.clear_finished()

    def wait_for(self, condition, timeout=5.0):
        import time
        end = time.monotonic() + timeout
        while not condition():
            QApplication.processEvents()
            self.assertLess(time.monotonic(), end, "timed out")
            time.sleep(0.002)

    def run_categorize(self, answer, applied):
        from unittest.mock import patch
        from PyQt5.QtWidgets import QDialog
        from budgie.gui.dialogs.categorize_preview import CategorizePreviewDialog, auto_categorize
        with patch.object(CategorizePreviewDialog, "exec_", return_value=answer):
            task = auto_categorize(self.window, applied.append)
            self.assertIsNotNone(task)
            self.wait_for(lambda: not task.status.active)
        return task

    def test_accepting_the_preview_commits_one_undoable_change(self):
        from PyQt5.QtWidgets import QDialog
        from budgie.gui.tasks import TaskStatus
        self.seed()
        applied = []
        task = self.run_categorize(QDialog.Accepted, applied)
        self.assertEqual(TaskStatus.DONE, task.status)
        self.assertEqual(([1], 1), (applied, len(self.projects.state.categorizations)))
        self.window._undo()
        self.assertEqual(0, len(self.projects.state.categorizations))

    def test_rejecting_the_preview_changes_nothing(self):
        from PyQt5.QtWidgets import QDialog
        self.seed()
        applied = []
        self.run_categorize(QDialog.Rejected, applied)
        self.assertEqual(([], 0), (applied, len(self.projects.state.categorizations)))

    def test_a_ledger_that_changed_meanwhile_fails_the_task_instead_of_applying_a_stale_run(self):
        from unittest.mock import patch
        from PyQt5.QtWidgets import QDialog
        from budgie.matching.categorizer import categorize as real
        from budgie.gui.dialogs import categorize_preview
        from budgie.gui.tasks import TaskStatus
        self.seed()

        def categorize_then_edit(state, **kw):
            run = real(state, **kw)
            # the user edits while the engine works: the run's base is no longer the current state
            self.projects.session.apply(lambda s: s.with_(AccountRecord(uuid4(), "New", AccountType.CASH)))
            return run

        applied = []
        with patch.object(categorize_preview, "categorize", categorize_then_edit):
            task = self.run_categorize(QDialog.Accepted, applied)
        self.assertEqual((TaskStatus.FAILED, [], 0), (task.status, applied, len(self.projects.state.categorizations)))
        self.assertIn("StalePlanError", task.error)

    def test_a_second_click_while_it_runs_starts_nothing(self):
        import threading
        from unittest.mock import patch
        from budgie.matching.categorizer import categorize as real
        from budgie.gui.dialogs import categorize_preview
        from budgie.gui.dialogs.categorize_preview import auto_categorize
        self.seed()
        release = threading.Event()

        def slow(state, **kw):
            release.wait(5)
            return real(state, **kw)

        with patch.object(categorize_preview, "categorize", slow), \
                patch.object(categorize_preview.CategorizePreviewDialog, "exec_", return_value=0):
            first = auto_categorize(self.window)
            self.assertIsNone(auto_categorize(self.window))
            self.assertEqual(1, len(self.tasks.active))
            release.set()
            self.wait_for(lambda: not first.status.active)

    def test_closing_the_project_cancels_the_run(self):
        import threading
        from unittest.mock import patch
        from budgie.matching.categorizer import categorize as real
        from budgie.gui.dialogs import categorize_preview
        from budgie.gui.dialogs.categorize_preview import auto_categorize
        from budgie.gui.tasks import TaskStatus
        self.seed()
        started = threading.Event()

        def slow(state, progress=None, **kw):
            started.set()
            while True:
                progress(0, 0)
                import time
                time.sleep(0.005)

        with patch.object(categorize_preview, "categorize", slow):
            task = auto_categorize(self.window)
            started.wait(5)
            self.projects.close_project()
            self.wait_for(lambda: not task.status.active)
        self.assertEqual(TaskStatus.CANCELLED, task.status)


class TestAutosaveToggle(GuiCase):
    """Auto-save is on by default; with it off, changes wait in memory until saved, and leaving asks first."""

    def setUp(self):
        super().setUp()
        # Runs before the window closes (cleanups run last-in first): the close must not meet unsaved changes.
        self.addCleanup(self.projects.save)
        self.seed()
        self.dirty_events = []
        self.projects.dirtyChanged.connect(self.dirty_events.append)

    def on_disk(self):
        """The ledger as the project file holds it."""
        _, state = ProjectFile.open(self.projects.path)
        return state

    def edit(self, name="Extra"):
        self.projects.apply(lambda s: s.with_(AccountRecord(uuid4(), name, AccountType.CASH)), f"Add {name}")

    def test_on_by_default_every_change_reaches_the_file(self):
        self.assertTrue(self.projects.autosave_enabled)
        self.edit()
        self.assertFalse(self.projects.is_dirty)
        self.assertEqual(2, len(self.on_disk().accounts))
        self.assertEqual([], self.dirty_events)

    def test_off_changes_wait_in_memory_and_the_project_shows_it(self):
        self.projects.set_autosave_enabled(False)
        self.edit()
        self.assertTrue(self.projects.is_dirty)
        self.assertEqual(1, len(self.on_disk().accounts))                    # the file has not moved
        self.assertEqual([True], self.dirty_events)
        self.assertTrue(self.window.windowTitle().endswith("●"))
        switcher = self.window.sidebar._switcher
        self.assertIn("●", switcher._name_label.text())
        self.assertIn("Unsaved", switcher._sub_label.text())

    def test_saving_clears_the_marks(self):
        self.projects.set_autosave_enabled(False)
        self.edit()
        self.assertTrue(self.projects.save())
        self.assertFalse(self.projects.is_dirty)
        self.assertEqual(2, len(self.on_disk().accounts))
        self.assertEqual([True, False], self.dirty_events)
        self.assertFalse(self.window.windowTitle().endswith("●"))
        self.assertNotIn("●", self.window.sidebar._switcher._name_label.text())

    def test_turning_it_on_saves_what_was_made_while_it_was_off(self):
        self.projects.set_autosave_enabled(False)
        self.edit("A")
        self.edit("B")
        self.assertTrue(self.projects.set_autosave_enabled(True))
        self.assertFalse(self.projects.is_dirty)
        self.assertEqual(3, len(self.on_disk().accounts))
        self.edit("C")
        self.assertEqual(4, len(self.on_disk().accounts))                    # and saves each change again

    def test_undo_while_off_is_unsaved_too(self):
        self.projects.set_autosave_enabled(False)
        self.edit()
        self.projects.save()
        self.window._undo()
        self.assertTrue(self.projects.is_dirty)
        self.assertEqual(2, len(self.on_disk().accounts))

    def test_the_setting_is_remembered_for_the_next_project(self):
        self.projects.set_autosave_enabled(False)
        self.projects.new_project(Path(self.folder.name) / "other.budgie")
        self.assertFalse(self.projects.autosave_enabled)
        self.edit()
        self.assertTrue(self.projects.is_dirty)
        self.projects.save()

    def test_ctrl_s_saves_and_does_nothing_when_clean(self):
        self.projects.set_autosave_enabled(False)
        self.edit()
        self.window._save()
        self.assertFalse(self.projects.is_dirty)
        self.window._save()                                                  # nothing to do, no error

    def test_the_popup_toggle_and_save_row_drive_the_manager(self):
        popup = self.window.sidebar._switcher._popup
        popup.autosaveToggled.emit()
        self.assertFalse(self.projects.autosave_enabled)
        self.edit()
        popup.rebuild()
        flush()                                                              # the rows of the old list are deleted
        from PyQt5.QtWidgets import QLabel
        (label,) = [l for l in popup.findChildren(QLabel) if l.text().startswith("Save now")]
        self.assertTrue(label.parent().isEnabled())                          # unsaved changes: the row is live
        popup.saveRequested.emit()
        popup.rebuild()
        flush()
        (label,) = [l for l in popup.findChildren(QLabel) if l.text().startswith("Save now")]
        self.assertFalse(label.parent().isEnabled())                         # nothing to save
        self.assertFalse(self.projects.is_dirty)
        popup.autosaveToggled.emit()
        self.assertTrue(self.projects.autosave_enabled)

    def test_save_with_no_project_open_does_nothing(self):
        self.projects.close_project()
        self.assertFalse(self.projects.save())
        self.assertFalse(self.projects.is_dirty)

    def test_a_failed_save_leaves_the_project_dirty_and_says_so(self):
        from unittest.mock import patch
        from budgie.project import ProjectError
        from budgie.project.violations import FileRefused
        failures = []
        self.projects.saveFailed.connect(failures.append)
        from PyQt5.QtWidgets import QMessageBox
        with patch.object(ProjectFile, "save", side_effect=ProjectError([FileRefused("disk full")])),                 patch.object(QMessageBox, "warning") as warned:                # the window would show a box
            self.edit()                                                      # auto-save fails
        # Windows of earlier tests are still connected to the shared manager; count only this window's box.
        self.assertEqual(1, sum(1 for call in warned.call_args_list if call.args[0] is self.window))
        self.assertEqual((1, True), (len(failures), self.projects.is_dirty))
        self.assertTrue(self.projects.save())                                # a later save works
        self.assertFalse(self.projects.is_dirty)


class TestLeavingWithUnsavedChanges(GuiCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(self.projects.save)
        self.seed()
        self.projects.set_autosave_enabled(False)
        self.projects.apply(lambda s: s.with_(AccountRecord(uuid4(), "Extra", AccountType.CASH)), "Add")

    def settle(self, button):
        from unittest.mock import patch
        from PyQt5.QtWidgets import QMessageBox
        from budgie.gui.dialogs.unsaved import settle_unsaved
        with patch.object(QMessageBox, "exec_", return_value=button):
            return settle_unsaved(self.projects, self.window)

    def test_save_saves_and_lets_you_go(self):
        from PyQt5.QtWidgets import QMessageBox
        self.assertTrue(self.settle(QMessageBox.Save))
        self.assertFalse(self.projects.is_dirty)

    def test_discard_lets_you_go_and_keeps_the_file_as_it_was(self):
        from PyQt5.QtWidgets import QMessageBox
        self.assertTrue(self.settle(QMessageBox.Discard))
        self.assertTrue(self.projects.is_dirty)                              # the caller drops the project
        _, state = ProjectFile.open(self.projects.path)
        self.assertEqual(1, len(state.accounts))

    def test_cancel_stays(self):
        from PyQt5.QtWidgets import QMessageBox
        self.assertFalse(self.settle(QMessageBox.Cancel))
        self.assertTrue(self.projects.is_dirty)

    def test_a_failed_save_stays_too(self):
        from unittest.mock import patch
        from PyQt5.QtWidgets import QMessageBox
        from budgie.project import ProjectError
        from budgie.project.violations import FileRefused
        with patch.object(ProjectFile, "save", side_effect=ProjectError([FileRefused("disk full")])),                 patch.object(QMessageBox, "warning"):
            self.assertFalse(self.settle(QMessageBox.Save))
        self.assertTrue(self.projects.is_dirty)

    def test_nothing_is_asked_when_nothing_is_unsaved(self):
        from unittest.mock import patch
        from PyQt5.QtWidgets import QMessageBox
        from budgie.gui.dialogs.unsaved import settle_unsaved
        self.projects.save()
        with patch.object(QMessageBox, "exec_", side_effect=AssertionError("asked for nothing")):
            self.assertTrue(settle_unsaved(self.projects, self.window))

    def test_closing_the_window_asks_and_cancel_keeps_it_open(self):
        from PyQt5.QtGui import QCloseEvent
        from PyQt5.QtWidgets import QMessageBox
        from unittest.mock import patch
        with patch.object(QMessageBox, "exec_", return_value=QMessageBox.Cancel):
            event = QCloseEvent()
            self.window.closeEvent(event)
        self.assertFalse(event.isAccepted())
        with patch.object(QMessageBox, "exec_", return_value=QMessageBox.Save):
            event = QCloseEvent()
            self.window.closeEvent(event)
        self.assertTrue(event.isAccepted())
        self.assertFalse(self.projects.is_dirty)

    def test_closing_the_project_from_the_switcher_asks_first(self):
        from unittest.mock import patch
        from PyQt5.QtWidgets import QMessageBox
        switcher = self.window.sidebar._switcher
        with patch.object(QMessageBox, "exec_", return_value=QMessageBox.Cancel):
            switcher._close_project()
        self.assertIsNotNone(self.projects.session)
        with patch.object(QMessageBox, "exec_", return_value=QMessageBox.Discard):
            switcher._close_project()
        self.assertIsNone(self.projects.session)


class TestTaskList(GuiCase):
    def setUp(self):
        super().setUp()
        self.tasks = self.app.tasks
        self.addCleanup(self.tasks.shutdown)
        self.tasks.clear_finished()
        self.pill = self.window.sidebar._tasks_pill

    def finish(self, task):
        import time
        end = time.monotonic() + 5
        while task.status.active and time.monotonic() < end:
            QApplication.processEvents()
            time.sleep(0.002)
        QApplication.processEvents()

    def test_the_pill_is_hidden_until_a_task_exists_then_shows_what_ran(self):
        from budgie.gui.tasks import TaskSpec
        self.window.show()
        self.assertTrue(self.pill.isHidden())
        self.finish(self.tasks.submit(TaskSpec("Quick", lambda c: 1, lambda r: None)))
        self.assertFalse(self.pill.isHidden())
        self.assertEqual("Tasks · 1 finished", self.pill.toolTip())

    def test_a_failure_turns_the_pill_amber_until_the_list_is_opened(self):
        from budgie.gui.tasks import TaskSpec
        self.window.show()
        self.finish(self.tasks.submit(TaskSpec("Broken", lambda c: 1 / 0, lambda r: None)))
        self.assertEqual("1 task failed", self.pill.toolTip())
        self.assertIn(self.app.palette.amber, self.pill._label.styleSheet())
        self.pill.popup.popup_beside(self.pill)
        self.assertEqual(0, self.tasks.unseen_failures)
        self.assertEqual("Tasks · 1 finished", self.pill.toolTip())
        self.pill.popup.hide()

    def test_the_popup_lists_every_task_with_its_error(self):
        from budgie.gui.tasks import TaskSpec
        self.window.show()
        self.finish(self.tasks.submit(TaskSpec("Fine", lambda c: 1, lambda r: None)))
        self.finish(self.tasks.submit(TaskSpec("Broken", lambda c: 1 / 0, lambda r: None)))
        popup = self.pill.popup
        popup.popup_beside(self.pill)
        rows = list(popup._rows.values())
        self.assertEqual(["Broken", "Fine"], [r.task.title for r in rows])
        self.assertIn("division by zero", rows[0]._message.text())
        self.assertFalse(rows[0]._message.isHidden())
        self.assertTrue(rows[1]._message.isHidden())
        self.assertTrue(rows[0]._cancel.isHidden())         # finished tasks have nothing to cancel
        popup.hide()

    def test_the_collapsed_sidebar_shows_the_short_form(self):
        from budgie.gui.tasks import TaskSpec
        self.window.show()
        self.finish(self.tasks.submit(TaskSpec("Quick", lambda c: 1, lambda r: None)))
        self.pill.set_compact(True)
        self.assertEqual("✓", self.pill._label.text())
        self.pill.set_compact(False)
        self.assertEqual("Tasks · 1 finished", self.pill.toolTip())


if __name__ == "__main__":
    unittest.main()


class TestUndoHistoryUi(GuiCase):
    """The undo and redo buttons, their drop-downs, the history popup and the note after a step."""

    def setUp(self):
        super().setUp()
        self.bar = self.window.sidebar.history_bar
        self.window.show()

    def add_people(self, *names):
        for name in names:
            person = PersonRecord(uuid4(), name, "#123456")
            self.projects.apply(lambda s, p=person: s.with_(p), f"Add {name}")

    def test_the_buttons_are_off_without_changes_and_name_the_action_when_on(self):
        self.assertFalse(self.bar.undo_button.isEnabled())
        self.assertEqual("Nothing to undo", self.bar.undo_button.toolTip())
        self.open_project()
        self.add_people("Ann")
        flush()
        self.assertTrue(self.bar.undo_button.isEnabled())
        self.assertIn("Undo: Add Ann", self.bar.undo_button.toolTip())
        self.assertFalse(self.bar.redo_button.isEnabled())

    def test_clicking_undo_undoes_one_step_and_the_note_offers_redo(self):
        self.open_project()
        self.add_people("Ann", "Bob")
        self.bar.undo_button.click()
        self.assertEqual({"Ann"}, {p.name for p in self.projects.state.persons.values()})
        self.assertEqual("Undid: Add Bob", self.window.note._text.text())
        self.assertEqual("Redo", self.window.note._action.text())
        self.window.note._action.click()
        self.assertEqual(2, len(self.projects.state.persons))

    def test_a_drop_down_lists_the_next_steps_and_choosing_one_jumps(self):
        self.open_project()
        self.add_people("Ann", "Bob", "Cy")
        menu = self.bar.undo_button.menu()
        menu.aboutToShow.emit()
        titles = [a.text().split("\t")[0] for a in menu.actions() if a.isEnabled()]
        self.assertEqual(["Add Cy", "Add Bob", "Add Ann"], titles)
        next(a for a in menu.actions() if a.text().startswith("Add Bob")).trigger()     # undo Bob and Cy
        self.assertEqual({"Ann"}, {p.name for p in self.projects.state.persons.values()})
        redo_menu = self.bar.redo_button.menu()
        redo_menu.aboutToShow.emit()
        self.assertEqual(["Add Bob", "Add Cy"], [a.text().split("\t")[0] for a in redo_menu.actions() if a.isEnabled()])

    def test_the_popup_lists_every_commit_with_the_current_one_marked(self):
        from budgie.gui.widgets.history_widgets import _RowButton
        from budgie.gui.logic.history_rows import RowKind
        self.open_project()
        self.add_people("Ann", "Bob", "Cy")
        self.projects.undo()
        self.bar.popup.rebuild()
        rows = [w.row for w in self.bar.popup.findChildren(_RowButton)]
        self.assertEqual(["Add Cy", "Add Bob", "Add Ann", "Start"], [r.title for r in rows])
        self.assertEqual([RowKind.UNDONE, RowKind.CURRENT, RowKind.APPLIED, RowKind.START], [r.kind for r in rows])

    def test_clicking_a_row_jumps_there_in_one_redraw_and_back_returns(self):
        from budgie.gui.widgets.history_widgets import _RowButton
        self.open_project()
        self.add_people("Ann", "Bob", "Cy")
        redraws = []
        self.projects.stateChanged.connect(redraws.append)
        self.bar.popup.rebuild()
        start = next(w for w in self.bar.popup.findChildren(_RowButton) if w.row.title == "Start")
        start.click()
        self.assertEqual(0, len(self.projects.state.persons))
        self.assertEqual(1, len(redraws))                                   # three steps, one redraw
        self.assertEqual("Went back to the start", self.window.note._text.text())
        self.window.note._action.click()                                    # Back
        self.assertEqual(3, len(self.projects.state.persons))

    def test_the_saved_point_is_marked(self):
        from budgie.gui.widgets.history_widgets import _RowButton
        self.open_project()
        self.add_people("Ann", "Bob")
        self.projects.set_autosave_enabled(False)
        self.addCleanup(self.projects.save)       # leave nothing unsaved: closing the window would ask about it
        self.projects.save()                      # the file now holds Ann and Bob
        self.add_people("Cy")                     # not saved: auto-save is off
        self.projects.undo()
        self.bar.popup.rebuild()
        saved = [w.row.title for w in self.bar.popup.findChildren(_RowButton) if w.row.saved]
        self.assertEqual(["Add Bob"], saved)

    def test_the_popup_opens_with_ctrl_h_and_says_so_when_empty(self):
        from PyQt5.QtWidgets import QLabel
        self.open_project()
        self.addCleanup(self.bar.popup.hide)
        self.bar.open_history()
        self.assertTrue(self.bar.popup.isVisible())
        self.assertTrue(any("Nothing has been changed" in label.text() for label in self.bar.popup.findChildren(QLabel)))
        self.bar.popup.hide()

    def test_the_buttons_follow_a_change_made_elsewhere(self):
        self.open_project()
        self.assertFalse(self.bar.undo_button.isEnabled())
        self.add_people("Ann")
        self.assertTrue(self.bar.undo_button.isEnabled())
        self.window._undo()
        self.assertTrue(self.bar.redo_button.isEnabled())

    def test_the_collapsed_sidebar_keeps_only_the_history_button(self):
        self.bar.set_compact(True)
        self.assertEqual((True, True, ""), (self.bar.undo_button.isHidden(), self.bar.redo_button.isHidden(), self.bar.history_button.text()))
        self.bar.set_compact(False)
        self.assertEqual("History", self.bar.history_button.text())


class TestTooltipsStayReadable(GuiCase):
    def test_no_widget_with_a_tooltip_inherits_a_selectorless_stylesheet(self):
        """A bare ``background: transparent;`` on a widget (or any ancestor) also applies to its tooltip, which
        then paints black text on a transparent, dark panel. Use a selector (``QPushButton { ... }``) instead."""
        from PyQt5.QtWidgets import QWidget
        self.seed()
        self.window.show()
        flush()
        offenders = []
        roots = [*self.window._pages.values(), self.window.sidebar]
        for root in roots:
            for widget in [root, *root.findChildren(QWidget)]:
                if not widget.toolTip():
                    continue
                node = widget
                while node is not None and node is not self.window:
                    sheet = node.styleSheet()
                    if sheet and "{" not in sheet:
                        offenders.append((type(widget).__name__, widget.toolTip()[:30], sheet[:40]))
                        break
                    node = node.parentWidget()
        self.assertEqual([], offenders)


class TestCategoryFilterWindow(GuiCase):
    """The category filter is a tree window: any category or subcategory can be picked."""

    def setUp(self):
        super().setUp()
        self.seed()
        by_text = {t.description: t for t in self.projects.state.transactions.values()}
        self.tim, self.iga = by_text["TIM HORTONS #1"], by_text["IGA EXTRA"]
        self.mystery, self.payroll = by_text["MYSTERY SHOP"], by_text["PAYROLL DEPOSIT"]
        self.projects.apply(lambda s: s.with_(Categorization(self.coffee.id).for_transaction(self.tim.id), Categorization(self.food.id).for_transaction(self.iga.id), Categorization(self.pay.id).for_transaction(self.payroll.id)), "File")
        flush()
        self.panel = self.page("Transactions")._panel

    def passing(self):
        """Descriptions of the transactions that pass the panel's category filter."""
        from budgie.analysis.entries import build_entries
        from budgie.gui.logic.filter_state import scope_of
        scope = scope_of(self.panel.state())
        return sorted(r.txn.description for r in build_entries(self.projects.state) if scope.matches(r))

    def open_dialog(self):
        from budgie.gui.dialogs.category_filter_dialog import CategoryFilterDialog
        dialog = CategoryFilterDialog(self.panel._cat_roots, self.panel._selected_leaves())
        self.addCleanup(dialog.close)
        return dialog

    def apply_through_the_panel(self, change):
        """Open the window from the panel, let ``change(dialog)`` act, and press Apply."""
        from PyQt5.QtWidgets import QDialog
        from budgie.gui.dialogs.category_filter_dialog import CategoryFilterDialog
        original = CategoryFilterDialog.exec_

        def run(dialog):
            change(dialog)
            return QDialog.Accepted
        CategoryFilterDialog.exec_ = run
        try:
            self.panel._open_categories()
        finally:
            CategoryFilterDialog.exec_ = original

    def leaf(self, dialog, key):
        return next(item for item, node in dialog._leaves if node.key == key)

    def test_nothing_is_filtered_at_first(self):
        self.assertEqual("All categories", self.panel._cat_button.text())
        self.assertIsNone(self.panel.state().categories)
        self.assertEqual(4, len(self.passing()))

    def test_a_subcategory_can_be_unchecked_on_its_own(self):
        from PyQt5.QtCore import Qt
        self.apply_through_the_panel(lambda d: self.leaf(d, ("sub", self.coffee.id)).setCheckState(0, Qt.Unchecked))
        self.assertEqual(["IGA EXTRA", "MYSTERY SHOP", "PAYROLL DEPOSIT"], self.passing())     # only the Coffee one is out
        self.assertEqual("Uncategorized, Income, Food › Directly in Food", self.panel._cat_button.toolTip())

    def test_only_a_subcategory_shows_just_its_transactions(self):
        self.panel.focus_categories({("sub", self.coffee.id)})
        self.assertEqual(["TIM HORTONS #1"], self.passing())

    def test_a_category_key_from_another_page_means_the_category_and_its_subcategories(self):
        self.panel.focus_categories({("cat", self.food.id)})                  # "View all matches" of Food
        self.assertEqual(["IGA EXTRA", "TIM HORTONS #1"], self.passing())

    def test_uncategorized_is_a_line_of_its_own(self):
        self.panel.focus_categories({"uncat"})
        self.assertEqual(["MYSTERY SHOP"], self.passing())

    def test_unchecking_one_child_leaves_the_parent_partly_checked_and_all_children_check_it(self):
        from PyQt5.QtCore import Qt
        dialog = self.open_dialog()
        food = next(item for item, node in dialog._items if node.ref == self.food.id and node.kind == "cat")
        self.assertEqual(Qt.Checked, food.checkState(0))
        self.leaf(dialog, ("sub", self.coffee.id)).setCheckState(0, Qt.Unchecked)
        self.assertEqual(Qt.PartiallyChecked, food.checkState(0))
        self.leaf(dialog, ("sub", self.coffee.id)).setCheckState(0, Qt.Checked)
        self.assertEqual(Qt.Checked, food.checkState(0))

    def test_checking_a_category_checks_everything_below_it(self):
        from PyQt5.QtCore import Qt
        dialog = self.open_dialog()
        dialog._set_visible(False)
        self.assertEqual(frozenset(), dialog.selected())
        food = next(item for item, node in dialog._items if node.ref == self.food.id and node.kind == "cat")
        food.setCheckState(0, Qt.Checked)
        self.assertEqual({("sub", self.coffee.id), ("cat", self.food.id)}, set(dialog.selected()))

    def test_the_search_hides_what_does_not_match_and_select_all_acts_on_what_is_shown(self):
        dialog = self.open_dialog()
        dialog._set_visible(False)
        dialog._search.setText("coffee")
        dialog._set_visible(True)
        self.assertEqual({("sub", self.coffee.id)}, set(dialog.selected()))
        shown = [node.label for item, node in dialog._leaves if not dialog._is_hidden(item)]
        self.assertEqual(["Coffee"], shown)

    def test_a_search_that_matches_a_category_shows_everything_below_it(self):
        dialog = self.open_dialog()
        dialog._search.setText("food")
        shown = {node.label for item, node in dialog._leaves if not dialog._is_hidden(item)}
        self.assertEqual({"Coffee", "Directly in Food"}, shown)

    def test_hide_empty_hides_lines_without_transactions(self):
        empty = CategoryRecord(uuid4(), "Dining", CategoryLevel.Three, self.food.id)        # nothing is filed there
        self.projects.apply(lambda s: s.with_(empty), "Add")
        flush()
        dialog = self.open_dialog()
        before = len([1 for item, _ in dialog._leaves if not dialog._is_hidden(item)])
        dialog._hide_empty.setChecked(True)
        after = {node.label for item, node in dialog._leaves if not dialog._is_hidden(item)}
        self.assertLess(len(after), before)
        self.assertTrue(all(node.count > 0 for item, node in dialog._leaves if not dialog._is_hidden(item)))

    def test_invert_swaps_the_lines_shown(self):
        dialog = self.open_dialog()
        dialog._set_visible(False)
        from PyQt5.QtCore import Qt
        self.leaf(dialog, ("sub", self.coffee.id)).setCheckState(0, Qt.Checked)
        dialog._invert_visible()
        self.assertNotIn(("sub", self.coffee.id), dialog.selected())
        self.assertIn("uncat", dialog.selected())

    def test_only_this_checks_a_line_and_what_is_below_it(self):
        dialog = self.open_dialog()
        food = next(item for item, node in dialog._items if node.ref == self.food.id and node.kind == "cat")
        dialog._only(food)
        self.assertEqual({("sub", self.coffee.id), ("cat", self.food.id)}, set(dialog.selected()))

    def test_the_footer_counts_categories_and_transactions(self):
        dialog = self.open_dialog()
        self.assertIn("transactions", dialog._summary.text())
        dialog._set_visible(False)
        self.assertTrue(dialog._summary.text().startswith("0 of"))

    def test_the_button_names_what_is_selected_and_reset_restores_everything(self):
        self.panel.focus_categories({("sub", self.coffee.id)})
        self.assertEqual("Food › Coffee", self.panel._cat_button.toolTip())
        self.panel.reset()
        self.assertEqual("All categories", self.panel._cat_button.text())
        self.assertIsNone(self.panel.state().categories)

    def test_a_category_added_later_starts_checked_and_what_was_unchecked_stays_so(self):
        self.panel.focus_categories({("sub", self.coffee.id)})
        extra = CategoryRecord(uuid4(), "Dining", CategoryLevel.Three, self.food.id)
        self.projects.apply(lambda s: s.with_(extra), "Add")
        flush()
        self.assertIn(("sub", extra.id), self.panel._selected_leaves())      # new lines start checked
        self.assertNotIn(("cat", self.pay.id), self.panel._selected_leaves())  # what was unchecked stays unchecked

    def test_the_dashboard_panel_filters_the_same_way(self):
        dashboard_panel = self.page("Dashboard")._panel
        dashboard_panel.focus_categories({("sub", self.coffee.id)})
        self.assertEqual({("sub", self.coffee.id)}, set(dashboard_panel.state().categories))


class TestGroupsUi(GuiCase):
    """Groups from the Transactions page and the Groups page, and their effect on the dashboard."""

    def setUp(self):
        super().setUp()
        self.seed()
        by_text = {t.description: t for t in self.projects.state.transactions.values()}
        self.tim, self.iga = by_text["TIM HORTONS #1"], by_text["IGA EXTRA"]
        self.mystery, self.payroll = by_text["MYSTERY SHOP"], by_text["PAYROLL DEPOSIT"]
        self.transactions = self.page("Transactions")
        self.groups_page = self.page("Groups")

    def rows_of(self, *txns):
        wanted = {t.id for t in txns}
        return [r for r in build_entries(self.projects.state) if r.id in wanted]

    def make_group(self, name="Condo", *txns):
        group = GroupRecord(uuid4(), name, "#7F77DD", "")
        self.projects.apply(create_group_with(group, [t.id for t in txns]), f"New group {name}")
        flush()
        return group

    def answer_group_dialog(self, name, note=""):
        """Make the next GroupDialog 'typed' with these values and its Save pressed; returns the dialogs that were shown."""
        from budgie.gui.dialogs import group_dialogs
        original = group_dialogs.GroupDialog.exec_
        shown = []

        def run(dialog):
            shown.append(dialog)
            dialog._name.setText(name)
            dialog._note.setPlainText(note)
            dialog.accept()                 # what the Save button does: the form makes the group, or refuses
            return dialog.result()
        group_dialogs.GroupDialog.exec_ = run
        self.addCleanup(setattr, group_dialogs.GroupDialog, "exec_", original)
        return shown

    def test_the_groups_page_is_in_the_sidebar_after_categories(self):
        names = list(self.window._page_index)
        self.assertEqual(names.index("Categories") + 1, names.index("Groups"))

    def test_with_no_group_the_page_explains_what_a_group_is(self):
        texts = [label.text() for label in self.groups_page.findChildren(QLabel)]
        self.assertTrue(any("Groups collect the transactions" in t for t in texts))

    def test_new_group_from_a_selection_makes_the_group_and_fills_it_in_one_undo_step(self):
        self.answer_group_dialog("Condo")
        self.transactions._new_group_with([self.tim.id, self.iga.id])
        state = self.projects.state
        group = next(g for g in state.groups.values() if g.name == "Condo")
        self.assertEqual({self.tim.id, self.iga.id}, set(members_of(state, group.id)))
        self.window._undo()
        self.assertEqual((0, 0), (len(self.projects.state.groups), len(self.projects.state.memberships)))

    def test_a_group_name_that_exists_is_refused(self):
        from PyQt5.QtWidgets import QMessageBox
        self.make_group("Condo")
        dialogs = self.answer_group_dialog("condo", note="kept")
        shown = []
        original = QMessageBox.warning
        QMessageBox.warning = staticmethod(lambda *a, **k: shown.append(a[2]))
        self.addCleanup(setattr, QMessageBox, "warning", original)
        self.transactions._new_group_with([self.tim.id])
        self.assertEqual(1, len(self.projects.state.groups))
        self.assertTrue(shown and "There is already a group called" in shown[0])
        # the form stays open, with what was typed (the dialog used to close and the text was lost)
        (dialog,) = dialogs
        self.assertEqual((QDialog.Rejected, "condo", "kept"), (dialog.result(), dialog._name.text(), dialog._note.toPlainText()))

    def test_the_menu_actions_add_and_remove_with_one_undo_step_each(self):
        group = self.make_group("Condo")
        rows = self.rows_of(self.tim, self.iga)
        self.transactions._apply_group_action(("add", group), rows)
        self.assertEqual(2, len(members_of(self.projects.state, group.id)))
        flush()
        self.transactions._apply_group_action(("remove", group), self.rows_of(self.tim))
        self.assertEqual({self.iga.id}, set(members_of(self.projects.state, group.id)))
        self.window._undo()
        self.assertEqual(2, len(members_of(self.projects.state, group.id)))

    def test_the_context_menu_lists_the_groups_and_only_removes_from_groups_the_selection_is_in(self):
        from PyQt5.QtWidgets import QMenu
        condo = self.make_group("Condo", self.tim)
        self.make_group("Trip")
        menu = QMenu()
        actions = self.transactions._add_group_menus(menu, self.rows_of(self.tim))
        by_kind = {}
        for action, (kind, group) in actions.items():
            by_kind.setdefault(kind, []).append(group.name if group else None)
        self.assertEqual({"add": ["Condo", "Trip"], "new": [None], "remove": ["Condo"]}, {k: sorted(v, key=str) for k, v in by_kind.items()})
        self.assertEqual(condo.id, next(g.id for kind, g in actions.values() if kind == "remove"))

    def test_the_menu_is_off_without_a_selection(self):
        from PyQt5.QtWidgets import QMenu
        self.make_group("Condo", self.tim)
        menu = QMenu()
        self.transactions._add_group_menus(menu, [])
        self.assertEqual({"Add to group": False, "Remove from group": False}, {a.text(): a.isEnabled() for a in menu.actions()})

    def test_a_card_shows_the_groups_of_its_transaction(self):
        self.make_group("Condo", self.tim)
        self.window.show()
        flush()
        texts = {label.text() for card in self.transactions._window.cards for label in card.findChildren(QLabel) if card.entry.id == self.tim.id}
        self.assertIn("▪ Condo", texts)

    def test_the_groups_page_summarizes_the_chosen_group(self):
        self.make_group("Condo", self.tim, self.iga, self.payroll)
        page = self.groups_page
        self.assertEqual("1 group", page._subtitle.text())
        detail = page._vm.state.detail
        self.assertEqual(3, detail.count)
        self.assertEqual(3, page._table.rowCount())
        self.assertTrue(detail.facts.endswith("total +$966"), detail.facts)          # 1000.00 - 4.50 - 30.00, rounded as always

    def test_redrawing_leaves_exactly_one_table_and_no_stale_widgets(self):
        from PyQt5.QtWidgets import QTableWidget
        self.make_group("Condo", self.tim, self.iga)
        for _ in range(3):
            self.groups_page._reload()
        flush()
        tables = [t for t in self.groups_page.findChildren(QTableWidget) if t.parentWidget() is not None]
        self.assertEqual(1, len(tables))
        names = [label.text() for label in self.groups_page.findChildren(QLabel) if label.text() == "Condo"]
        self.assertEqual(2, len(names))                 # the list item and the header of the detail, not more

    def test_removing_selected_rows_takes_them_out_of_the_group_only(self):
        group = self.make_group("Condo", self.tim, self.iga)
        page = self.groups_page
        self.assertEqual("IGA EXTRA", page._table.item(0, 1).text())            # newest first
        page._table.selectRow(1)                                                # the older one: TIM HORTONS
        page._remove_selected()
        self.assertEqual({self.iga.id}, set(members_of(self.projects.state, group.id)))
        self.assertEqual(4, len(self.projects.state.transactions))

    def test_delete_asks_first_and_keeps_the_transactions(self):
        from unittest import mock
        from budgie.gui import binding
        group = self.make_group("Condo", self.tim)
        with mock.patch.object(binding, "_ask", return_value=1) as ask:            # the person says No
            self.groups_page._delete_group()
        self.assertIn("Delete “Condo”?", ask.call_args.args[1].text)
        self.assertIn(group.id, self.projects.state.groups)                         # nothing was changed before the answer
        with mock.patch.object(binding, "_ask", return_value=0):                    # and Yes
            self.groups_page._delete_group()
        state = self.projects.state
        self.assertEqual((0, 0, 4), (len(state.groups), len(state.memberships), len(state.transactions)))
        self.assertNotIn(group.id, state.groups)

    def test_edit_renames_and_sets_the_note(self):
        group = self.make_group("Condo", self.tim)
        self.answer_group_dialog("Condo 2026", note="closing costs")
        self.groups_page._edit_group()
        saved = self.projects.state.groups[group.id]
        self.assertEqual(("Condo 2026", "closing costs"), (saved.name, saved.note))

    def test_the_new_group_button_adds_an_empty_group(self):
        self.answer_group_dialog("Trip")
        self.groups_page._new_group()
        self.assertEqual(["Trip"], [g.name for g in self.projects.state.groups.values()])
        self.assertEqual(0, self.groups_page._vm.state.detail.count)

    def test_the_picker_lists_what_is_not_in_the_group_and_adds_the_checked(self):
        from PyQt5.QtCore import Qt
        from budgie.gui.dialogs.group_pick import AddTransactionsDialog
        group = self.make_group("Condo", self.tim)
        dialog = AddTransactionsDialog(self.groups_page._vm.add_transactions())
        self.addCleanup(dialog.close)
        self.assertEqual(3, dialog._table.rowCount())
        self.assertFalse(dialog._add.isEnabled())
        dialog._search.setText("iga")
        self.assertEqual(1, dialog._table.rowCount())
        dialog._table.item(0, 0).setCheckState(Qt.Checked)
        dialog._search.setText("")                                       # the choice survives a new search
        self.assertEqual("Add 1", dialog._add.text())
        dialog.accept()
        self.assertEqual({self.tim.id, self.iga.id}, set(members_of(self.projects.state, group.id)))

    def test_the_page_opens_the_picker_for_the_chosen_group_and_it_adds(self):
        from budgie.gui.pages import groups_page
        group = self.make_group("Condo", self.tim)
        original = groups_page.AddTransactionsDialog
        picked = [self.iga, self.mystery]

        class Fake:
            def __init__(self, picker, *args, **kwargs):
                self.picker = picker

            def exec_(self):
                from budgie.viewmodels.keys import key_of
                for txn in picked:
                    self.picker.check(key_of(txn.id), True)
                return QDialog.Accepted if self.picker.submit() else QDialog.Rejected
        groups_page.AddTransactionsDialog = Fake
        self.addCleanup(setattr, groups_page, "AddTransactionsDialog", original)
        self.groups_page._add_transactions()
        self.assertEqual({self.tim.id, self.iga.id, self.mystery.id}, set(members_of(self.projects.state, group.id)))


class TestRuleLimitsDialog(GuiCase):
    """The composite rule dialog: optional amount and date limits that need a text condition."""

    def dialog(self):
        from budgie.gui.dialogs.rule_editor import RuleEditorDialog
        dialog = RuleEditorDialog()
        self.addCleanup(dialog.deleteLater)
        return dialog

    def type_condition(self, dialog, text):
        kind, expr, negate, _ = dialog._condition_rows[0]
        expr.setText(text)

    def test_nothing_is_limited_until_a_row_is_switched_on(self):
        dialog = self.dialog()
        self.assertEqual((), dialog._limits.constraints())
        self.assertFalse(dialog._limits._minimum.isEnabled())
        self.assertFalse(dialog._limits._start.isEnabled())

    def test_switching_a_row_on_enables_its_fields_and_the_dates_follow_their_own_switch(self):
        limits = self.dialog()._limits
        limits._amount_on.setChecked(True)
        self.assertTrue(limits._minimum.isEnabled())
        limits._date_on.setChecked(True)
        self.assertFalse(limits._start.isEnabled())            # the Date row is on, but "From" is not
        limits._start_on.setChecked(True)
        self.assertTrue(limits._start.isEnabled())
        limits._date_on.setChecked(False)
        self.assertFalse(limits._start.isEnabled())            # the row is off again: so is every field in it

    def test_an_amount_range_reads_as_exact_money(self):
        from budgie.ledger.records.rules import AmountConstraint, Direction
        limits = self.dialog()._limits
        limits._amount_on.setChecked(True)
        limits._direction.setCurrentIndex(1)
        limits._minimum.setValue(788.42)
        limits._maximum.setValue(788.42)
        self.assertEqual((AmountConstraint(Decimal("788.42"), Decimal("788.42"), Direction.EXPENSE),), limits.constraints())

    def test_a_maximum_of_zero_means_no_maximum(self):
        limits = self.dialog()._limits
        limits._amount_on.setChecked(True)
        limits._minimum.setValue(500)
        self.assertIsNone(limits.constraints()[0].maximum)

    def test_the_date_row_reads_weekdays_days_and_the_range(self):
        from datetime import date
        from PyQt5.QtCore import QDate
        limits = self.dialog()._limits
        limits._date_on.setChecked(True)
        limits._weekday_boxes[0].setChecked(True)
        limits._weekday_boxes[4].setChecked(True)
        limits._days.setText("1, 15")
        limits._start_on.setChecked(True)
        limits._start.setDate(QDate(2026, 7, 1))
        (found,) = limits.constraints()
        self.assertEqual((frozenset({0, 4}), frozenset({1, 15}), date(2026, 7, 1), None),
                         (found.weekdays, found.days_of_month, found.start, found.end))

    def test_a_row_that_limits_nothing_or_makes_no_sense_is_a_value_error(self):
        limits = self.dialog()._limits
        limits._date_on.setChecked(True)
        with self.assertRaises(ValueError):
            limits.constraints()                               # no weekday, no day, no dates
        limits._days.setText("40")
        with self.assertRaises(ValueError):
            limits.constraints()

    def test_the_dialog_builds_a_rule_with_limits(self):
        from budgie.ledger.records.rules import RegexSpec
        dialog = self.dialog()
        self.type_condition(dialog, "iga")
        dialog._limits._amount_on.setChecked(True)
        dialog._limits._minimum.setValue(100)
        dialog.accept()
        built = dialog.built_rule()
        self.assertEqual(RegexSpec("iga"), built.spec)
        self.assertEqual(Decimal("100.00"), built.constraints[0].minimum)
        self.assertEqual(100.0, built.confidence)

    def test_limits_without_a_text_condition_are_refused_with_a_message(self):
        from PyQt5.QtWidgets import QMessageBox
        dialog = self.dialog()
        dialog._limits._amount_on.setChecked(True)
        dialog._limits._minimum.setValue(100)
        shown = []
        original = QMessageBox.warning
        QMessageBox.warning = staticmethod(lambda *args: shown.append(args[2]))
        self.addCleanup(setattr, QMessageBox, "warning", original)
        dialog.accept()
        self.assertIsNone(dialog.built_rule())
        self.assertEqual(1, len(shown))
        self.assertIn("condition", shown[0])

    def test_a_rule_without_limits_is_unchanged(self):
        from budgie.ledger.records.rules import RegexSpec
        dialog = self.dialog()
        self.type_condition(dialog, "iga")
        dialog.accept()
        built = dialog.built_rule()
        self.assertEqual((RegexSpec("iga"), ()), (built.spec, built.constraints))
