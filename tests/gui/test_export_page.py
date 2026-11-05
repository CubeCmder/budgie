"""The Export page: the filter panel makes a selection, the summary shows what it gives, and the button writes a project."""
import time
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pytest
from PyQt5.QtCore import QDate
from PyQt5.QtWidgets import QApplication, QFileDialog, QPushButton, QScrollArea

from budgie.gui.pages.export_page import ExportPage
from budgie.gui.widgets.export_panel import ExportFilterPanel
from budgie.gui.widgets.filter_panel import FilterPanel
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.categorization import Categorization
from budgie.ledger.records.goals import GoalRecord, GoalUnit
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


class TestThePanel(ExportCase):
    def setUp(self):
        super().setUp()
        self.seed()
        flush()
        self.page_ = self.page("Export")
        self.panel = self.page_._panel

    def counts(self):
        return self.page_._extraction.counts

    def test_the_page_is_registered_and_filters_with_the_ledger_panel(self):
        self.assertIsInstance(self.page_, ExportPage)
        self.assertIsInstance(self.panel, ExportFilterPanel)
        self.assertIsInstance(self.panel, FilterPanel)

    def test_the_boxes_of_the_panel_do_not_make_it_wider_than_the_ledgers(self):
        # The panel has no horizontal bar: a label that is too long would push every control out of view on the right.
        # Compared with the Ledger's panel and not with a number, so that it holds with any font.
        def needed(panel):
            return panel.findChild(QScrollArea).widget().minimumSizeHint().width()
        self.assertLessEqual(needed(self.panel), needed(self.page("Transactions")._panel))

    def test_every_include_box_says_what_it_does(self):
        boxes = {"Transactions": self.panel._keep_transactions, "Category assignments": self.panel._keep_categorizations,
                 "Rules of the categories": self.panel._keep_rules, "Groups": self.panel._keep_groups,
                 "Goals": self.panel._keep_goals}
        for label, box in boxes.items():
            with self.subTest(label):
                self.assertEqual(label, box.text())
                self.assertGreater(len(box.toolTip()), 40)          # a sentence, not a repeat of the label

    def test_the_tooltips_name_what_clearing_the_box_does(self):
        for box in (self.panel._keep_transactions, self.panel._keep_categorizations, self.panel._keep_rules,
                    self.panel._keep_groups, self.panel._keep_goals):
            with self.subTest(box.text()):
                self.assertIn("Clear it", box.toolTip())

    def test_the_panel_keeps_a_filter_of_its_own(self):
        ledger_panel = self.page("Transactions")._panel
        self.assertNotIn(self.panel, self.app.filters.panels())
        self.panel._search.setText("payroll")
        flush()
        self.assertEqual("", ledger_panel.state().search)

    def test_the_ledgers_filter_does_not_move_this_panel(self):
        self.page("Transactions")._panel._search.setText("payroll")
        flush()
        self.assertEqual("", self.panel.state().search)

    def test_the_summary_starts_with_the_whole_ledger(self):
        state = self.projects.state
        self.assertEqual((len(state.accounts), len(state.transactions), len(state.categories)),
                         (self.counts().accounts, self.counts().transactions, self.counts().categories))
        self.assertEqual(4, self.counts().transactions)

    def test_the_account_boxes_decide_the_accounts_and_the_transactions(self):
        self.panel._owners.apply(set())
        self.page_._refresh_summary()
        self.assertEqual((0, 0, 0), (self.counts().accounts, self.counts().transactions, self.counts().persons))

    def test_the_dates_limit_the_transactions_and_both_ends_are_included(self):
        self.panel._date_from.setDate(QDate(2026, 1, 3))
        self.panel._date_to.setDate(QDate(2026, 1, 4))
        self.page_._refresh_summary()
        self.assertEqual(2, self.counts().transactions)
        self.assertEqual(1, self.counts().accounts)         # the account stays: no filter on accounts

    def test_the_search_limits_the_transactions_and_not_the_categories(self):
        self.panel._search.setText("payroll")
        self.page_._refresh_summary()
        self.assertEqual(1, self.counts().transactions)
        self.assertEqual(len(self.projects.state.categories), self.counts().categories)

    def test_one_category_choice_narrows_both_the_transactions_and_the_definitions(self):
        tim = next(t for t in self.projects.state.transactions.values() if "TIM" in t.description)
        self.projects.apply(lambda s: s.with_categorizations({tim.id: Categorization(self.coffee.id)}), "File")
        flush()
        self.panel.focus_categories({("sub", self.coffee.id)})
        self.page_._refresh_summary()
        self.assertEqual({tim.id}, {t.id for t in self.page_._extraction.state.transactions.values()})
        self.assertEqual({self.expense.id, self.food.id, self.coffee.id}, set(self.page_._extraction.state.categories))
        self.assertEqual({self.rule.id}, set(self.page_._extraction.state.rules))
        self.assertTrue(any("came with" in note for note in self.page_._extraction.notes))

    def test_an_account_with_no_transaction_is_listed_and_can_be_exported(self):
        idle = AccountRecord(uuid4(), "Idle", AccountType.SAVINGS, owner_id=self.person.id)
        self.projects.apply(lambda s: s.with_accounts([idle]), "Add account")
        flush()
        self.assertIn(idle.id, self.panel._owners.all_ids())
        self.panel._owners.apply({idle.id})
        self.page_._refresh_summary()
        self.assertEqual((1, 0), (self.counts().accounts, self.counts().transactions))

    def test_the_include_boxes_reach_the_selection(self):
        self.panel._keep_rules.setChecked(False)
        self.panel._keep_groups.setChecked(False)
        selection = self.page_._selection()
        self.assertEqual((True, True, False, False), (selection.keep_transactions, selection.keep_categorizations,
                                                      selection.keep_rules, selection.keep_groups))
        self.page_._refresh_summary()
        self.assertEqual(0, self.counts().rules)

    def test_the_goals_box_reaches_the_selection_and_the_summary(self):
        goal = GoalRecord(uuid4(), Decimal("500"), category_id=self.food.id, per=GoalUnit.MONTH)
        self.projects.apply(lambda s: s.with_goals([goal]), "Set goal")
        flush()
        self.page_._refresh_summary()
        self.assertEqual(1, self.counts().goals)
        self.assertTrue(self.page_._selection().keep_goals)
        self.panel._keep_goals.setChecked(False)
        self.assertFalse(self.page_._selection().keep_goals)
        self.page_._refresh_summary()
        self.assertEqual(0, self.counts().goals)

    def test_without_transactions_the_accounts_and_the_categories_still_come(self):
        self.panel._keep_transactions.setChecked(False)
        self.page_._refresh_summary()
        self.assertEqual((0, 1, 5), (self.counts().transactions, self.counts().accounts, self.counts().categories))

    def test_a_panel_that_narrows_nothing_exports_the_ledger_itself(self):
        self.assertIs(self.projects.state, self.page_._extraction.state)

    def test_the_summary_waits_until_the_panel_is_still(self):
        self.panel._keep_rules.setChecked(False)
        self.assertTrue(self.page_._build_timer.isActive())
        self.assertEqual(1, self.counts().rules)       # not redone yet
        self.wait_for(lambda: self.counts().rules == 0)

    def test_nothing_chosen_leaves_the_export_button_off(self):
        self.panel._owners.apply(set())
        self.panel.focus_categories(set())
        self.page_._refresh_summary()
        self.assertEqual((0, 0, 0), (self.counts().accounts, self.counts().transactions, self.counts().categories))
        self.assertFalse(self.button(self.page_, "Export to file").isEnabled())

    def test_a_change_of_the_ledger_keeps_the_choice(self):
        self.panel._search.setText("payroll")
        self.panel._owners.apply(set())
        extra = AccountRecord(uuid4(), "Extra", AccountType.SAVINGS)
        self.projects.apply(lambda s: s.with_accounts([extra]), "Add account")
        flush()
        self.assertEqual("payroll", self.panel.state().search)
        self.assertEqual({extra.id}, self.panel._owners.checked_ids())        # a new account is ticked, the old one stays off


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

    def test_the_button_writes_a_project_with_what_the_panel_says(self):
        self.page_._panel._date_from.setDate(QDate(2026, 1, 4))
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
