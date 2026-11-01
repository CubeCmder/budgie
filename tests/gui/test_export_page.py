"""The Export page: the boxes make a selection, the summary shows what it gives, and the button writes a project file."""
import time
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pytest
from PyQt5.QtCore import QDate
from PyQt5.QtWidgets import QApplication, QFileDialog, QPushButton

from budgie.gui.pages.export_page import ExportPage
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.categorization import Categorization
from budgie.project import ProjectFile
from tests.gui.test_gui_smoke import GuiCase, flush

pytestmark = pytest.mark.integration


class ExportCase(GuiCase):
    def setUp(self):
        super().setUp()
        self.tasks = self.app.tasks
        self.addCleanup(self.tasks.shutdown)
        self.tasks.clear_finished()

    def wait_for(self, condition, timeout=5.0):
        end = time.monotonic() + timeout
        while not condition():
            QApplication.processEvents()
            self.assertLess(time.monotonic(), end, "timed out")
            time.sleep(0.002)

    def button(self, page, text):
        found = [b for b in page.findChildren(QPushButton) if b.text().startswith(text)]
        return found[0] if found else None

    def export_to(self, page, path):
        """Click the export button with the save dialog answering ``path``; wait for the worker; return its task."""
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(path), "")):
            self.button(page, "Export to file").click()
        task = self.tasks.tasks[-1]
        self.wait_for(lambda: not task.status.active)
        flush()
        return task


class TestTheForm(ExportCase):
    def setUp(self):
        super().setUp()
        self.seed()
        flush()
        self.page_ = self.page("Export")

    def test_the_page_is_registered_and_is_no_placeholder(self):
        self.assertIsInstance(self.page_, ExportPage)

    def test_the_summary_starts_with_the_whole_ledger(self):
        counts = self.page_._extraction.counts
        state = self.projects.state
        self.assertEqual((len(state.accounts), len(state.transactions), len(state.categories)),
                         (counts.accounts, counts.transactions, counts.categories))
        self.assertEqual(4, counts.transactions)

    def test_the_account_boxes_decide_the_accounts(self):
        self.page_._accounts.apply(set())
        self.page_._refresh_summary()
        self.assertEqual(0, self.page_._extraction.counts.accounts)
        self.assertEqual(0, self.page_._extraction.counts.transactions)

    def test_the_dates_limit_the_transactions_and_both_ends_are_included(self):
        self.page_._first.setDate(QDate(2026, 1, 3))
        self.page_._last.setDate(QDate(2026, 1, 4))
        self.page_._refresh_summary()
        self.assertEqual(2, self.page_._extraction.counts.transactions)

    def test_clearing_the_categories_leaves_the_transactions_without_one_and_says_so(self):
        tim = next(t for t in self.projects.state.transactions.values() if "TIM" in t.description)
        self.projects.apply(lambda s: s.with_categorizations({tim.id: Categorization(self.coffee.id)}), "File")
        flush()
        self.page_._categories.check_none()
        self.page_._refresh_summary()
        counts = self.page_._extraction.counts
        self.assertEqual((0, 0, 4), (counts.categories, counts.categorizations, counts.transactions))
        self.assertTrue(any("lose their category" in note for note in self.page_._extraction.notes))

    def test_ticking_a_subcategory_ticks_what_is_above_it(self):
        self.page_._categories.check_none()
        line = self.page_._categories._items[self.coffee.id]
        line.setCheckState(0, 2)         # Qt.Checked
        self.assertEqual({self.expense.id, self.food.id, self.coffee.id}, set(self.page_._categories.checked_ids()))

    def test_the_include_boxes_reach_the_selection(self):
        self.page_._keep_rules.setChecked(False)
        self.page_._keep_groups.setChecked(False)
        selection = self.page_._selection()
        self.assertEqual((False, False, True), (selection.keep_rules, selection.keep_groups, selection.keep_categorizations))
        self.page_._refresh_summary()
        self.assertEqual(0, self.page_._extraction.counts.rules)

    def test_the_summary_waits_until_the_boxes_are_still(self):
        self.page_._keep_rules.setChecked(False)
        self.assertTrue(self.page_._build_timer.isActive())
        self.assertEqual(1, self.page_._extraction.counts.rules)       # not redone yet
        self.wait_for(lambda: self.page_._extraction.counts.rules == 0)

    def test_nothing_chosen_leaves_the_export_button_off(self):
        self.page_._accounts.apply(set())
        self.page_._categories.check_none()
        self.page_._refresh_summary()
        self.assertFalse(self.button(self.page_, "Export to file").isEnabled())

    def test_a_change_of_the_ledger_keeps_the_choice(self):
        self.page_._categories.check_none()
        self.page_._accounts.apply(set())
        extra = AccountRecord(uuid4(), "Extra", AccountType.SAVINGS)
        self.projects.apply(lambda s: s.with_accounts([extra]), "Add account")
        flush()
        self.assertEqual(frozenset(), self.page_._categories.checked_ids())
        self.assertEqual({extra.id}, self.page_._accounts.checked_ids())        # a new account is ticked, the old one stays off


class TestWithoutAProject(ExportCase):
    def test_the_page_shows_without_a_project(self):
        page = self.page("Export")
        self.assertEqual("No project open", page._subtitle.text())
        self.assertIsNone(self.button(page, "Export to file"))

    def test_closing_the_project_empties_the_page(self):
        self.seed()
        flush()
        self.projects.close_project()
        flush()
        page = self.page("Export")
        self.assertEqual("No project open", page._subtitle.text())
        self.assertIsNone(page._extraction)


class TestWriting(ExportCase):
    def setUp(self):
        super().setUp()
        self.seed()
        flush()
        self.page_ = self.page("Export")
        self.sink = Path(self.folder.name) / "part.budgie"

    def test_the_button_writes_a_project_with_what_the_boxes_say(self):
        self.page_._first.setDate(QDate(2026, 1, 4))
        task = self.export_to(self.page_, self.sink)
        self.assertFalse(task.status.active)
        _, written = ProjectFile.open(self.sink)
        self.assertEqual({"MYSTERY SHOP", "PAYROLL DEPOSIT"}, {t.description for t in written.transactions.values()})
        self.assertEqual(set(self.projects.state.categories), set(written.categories))

    def test_the_page_says_what_was_written(self):
        self.export_to(self.page_, self.sink)
        self.assertEqual("part.budgie", self.page_._written.path.name)
        self.assertEqual(4, self.page_._written.counts.transactions)
        self.assertIsNotNone(self.button(self.page_, "Show in folder"))

    def test_the_open_project_is_not_changed_by_an_export(self):
        before = self.projects.state
        self.export_to(self.page_, self.sink)
        self.assertIs(before, self.projects.state)

    def test_cancelling_the_dialog_writes_nothing(self):
        with patch.object(QFileDialog, "getSaveFileName", return_value=("", "")):
            self.button(self.page_, "Export to file").click()
        self.assertFalse(self.sink.exists())
        self.assertIsNone(self.page_._written)

    def test_the_open_project_cannot_be_the_target(self):
        open_path = self.projects.path
        task = self.export_to(self.page_, open_path)
        self.assertEqual("FAILED", task.status.name)
        self.assertEqual(4, len(ProjectFile.open(open_path)[1].transactions))

    def test_another_project_forgets_what_was_written(self):
        self.export_to(self.page_, self.sink)
        self.assertTrue(self.projects.new_project(Path(self.folder.name) / "other.budgie"), self.projects.last_error)
        flush()
        self.assertIsNone(self.page_._written)

    def test_a_change_of_the_ledger_keeps_what_was_written(self):
        self.export_to(self.page_, self.sink)
        extra = AccountRecord(uuid4(), "Extra", AccountType.SAVINGS)
        self.projects.apply(lambda s: s.with_accounts([extra]), "Add account")
        flush()
        self.assertIsNotNone(self.page_._written)

    def test_a_file_the_dialog_let_the_person_replace_is_replaced(self):
        self.sink.write_bytes(b"older")
        task = self.export_to(self.page_, self.sink)
        self.assertEqual("DONE", task.status.name)
        self.assertEqual(4, len(ProjectFile.open(self.sink)[1].transactions))
