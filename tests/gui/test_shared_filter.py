"""The filter the Dashboard and the Transactions page share: the groups in it (a union, plus the transactions that are
in no group), the panels that follow each other, and the line that says what the filter lets through."""
import os
import tempfile
import unittest
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QEvent, QSettings
from PyQt5.QtWidgets import QApplication

from budgie.analysis.entries import build_entries
from budgie.analysis.scope import InGroups
from budgie.gui.logic.filter_state import FilterState, scope_of
from budgie.gui.logic.group_filter import build_group_lines
from budgie.gui.logic.set_summary import money, set_text, summarize_set
from budgie.ledger.grouping import add_to_group
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord, CategoryType
from budgie.ledger.records.categorization import Categorization
from budgie.ledger.records.groups import GroupRecord
from budgie.ledger.records.person import PersonRecord
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.state import LedgerState
from budgie.utils.timeutil import as_utc

pytestmark = pytest.mark.integration

ANA = PersonRecord(uuid4(), "Ana", "#1D9E75")
MAIN = AccountRecord(uuid4(), "Main", AccountType.CHECKING, owner_id=ANA.id)
INCOME = CategoryRecord(uuid4(), "Income", CategoryLevel.One)
EXPENSE = CategoryRecord(uuid4(), "Expense", CategoryLevel.One)
CONDO = GroupRecord(uuid4(), "Condo", "#7F77DD")
TRIP = GroupRecord(uuid4(), "Trip", "#378ADD")


def txn(day, amount, text):
    return TransactionRecord(uuid4(), MAIN.id, as_utc(datetime(2026, 1, day)), Decimal(amount), text)


PAY = txn(1, "1000", "PAY")                   # in no group
DEPOSIT = txn(2, "-300", "DEPOSIT")           # Condo
SOFA = txn(3, "-200", "SOFA")                 # Condo and Trip
FLIGHT = txn(4, "-100", "FLIGHT")             # Trip
COFFEE = txn(5, "-5", "COFFEE")               # in no group


def ledger():
    state = (LedgerState().with_persons([ANA]).with_accounts([MAIN]).with_categories([INCOME, EXPENSE])
             .with_groups([CONDO, TRIP]).with_transactions([PAY, DEPOSIT, SOFA, FLIGHT, COFFEE]))
    state = state.with_categorizations({PAY.id: Categorization(INCOME.id), **{
        t.id: Categorization(EXPENSE.id) for t in (DEPOSIT, SOFA, FLIGHT, COFFEE)}})
    state = add_to_group(CONDO.id, [DEPOSIT.id, SOFA.id])(state)
    return add_to_group(TRIP.id, [SOFA.id, FLIGHT.id])(state)


def names(entries):
    return sorted(e.txn.description for e in entries)


class TestGroupLines(unittest.TestCase):
    def test_lines_count_the_members_and_the_transactions_in_no_group(self):
        state = ledger()
        lines, ungrouped = build_group_lines(state.groups.values(), build_entries(state))
        self.assertEqual([("Condo", 2), ("Trip", 2)], [(line.name, line.count) for line in lines])
        self.assertEqual(2, ungrouped)

    def test_a_group_with_no_transaction_still_has_a_line(self):
        empty = GroupRecord(uuid4(), "Empty")
        state = ledger().with_groups([empty])
        lines, _ = build_group_lines(state.groups.values(), build_entries(state))
        self.assertEqual(0, next(line.count for line in lines if line.id == empty.id))


class TestScopeOfGroups(unittest.TestCase):
    def setUp(self):
        self.entries = build_entries(ledger())

    def pick(self, **kw):
        return names(scope_of(FilterState(**kw)).select(self.entries))

    def test_the_default_filters_nothing(self):
        self.assertEqual([], [c for c in scope_of(FilterState()).criteria if isinstance(c, InGroups)])
        self.assertEqual(5, len(self.pick()))

    def test_one_group_is_isolated_with_no_ungrouped(self):
        self.assertEqual(["DEPOSIT", "SOFA"], self.pick(groups=frozenset({CONDO.id}), ungrouped=False))

    def test_two_groups_are_a_union_and_a_transaction_in_both_counts_once(self):
        self.assertEqual(["DEPOSIT", "FLIGHT", "SOFA"],
                         self.pick(groups=frozenset({CONDO.id, TRIP.id}), ungrouped=False))

    def test_the_ungrouped_can_be_taken_alone(self):
        self.assertEqual(["COFFEE", "PAY"], self.pick(groups=frozenset(), ungrouped=True))

    def test_leaving_the_ungrouped_out_keeps_every_group(self):
        self.assertEqual(["DEPOSIT", "FLIGHT", "SOFA"], self.pick(ungrouped=False))

    def test_a_transaction_in_a_shown_and_an_unchecked_group_still_shows(self):
        self.assertEqual(["FLIGHT", "SOFA"], self.pick(groups=frozenset({TRIP.id}), ungrouped=False))


class TestSetText(unittest.TestCase):
    def test_the_line_gives_the_count_and_the_sums(self):
        entries = build_entries(ledger())
        text = set_text(summarize_set(entries, len(entries)))
        self.assertEqual("5 transactions · Income $1,000 · Expenses $605 · Net +$395", text)

    def test_a_filtered_set_says_how_many_of_the_whole(self):
        entries = build_entries(ledger())
        shown = scope_of(FilterState(groups=frozenset({CONDO.id}), ungrouped=False)).select(entries)
        self.assertEqual("2 of 5 transactions · Income $0 · Expenses $500 · Net −$500",
                         set_text(summarize_set(shown, len(entries))))

    def test_one_transaction_is_singular_and_zero_has_no_sign(self):
        self.assertEqual("1 of 5 transaction", set_text(summarize_set(build_entries(ledger())[:1], 5)).split(" · ")[0])
        self.assertEqual("$0", money(Decimal("0"), signed=True))

    def test_savings_show_only_when_there_are_some(self):
        saving = CategoryRecord(uuid4(), "Savings", CategoryLevel.One)
        state = ledger().with_categories([saving]).with_categorizations({COFFEE.id: Categorization(saving.id)})
        text = set_text(summarize_set(build_entries(state), 5))
        self.assertIn("Savings", text)
        self.assertNotIn("Savings", set_text(summarize_set(build_entries(ledger()), 5)))


class WidgetCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from budgie.gui.app import BudgieApp
        cls.app = BudgieApp.instance() or BudgieApp([])

    def panel(self, state=None):
        from budgie.analysis.entries import CategoryView
        from budgie.gui.pages.transactions_page import FilterPanel
        state = state or ledger()
        panel = FilterPanel()
        self.addCleanup(panel.deleteLater)
        panel.set_data(build_entries(state), list(state.persons.values()), CategoryView(state).groups(),
                       list(state.accounts.values()), list(state.groups.values()))
        return panel


class TestGroupFilterWidget(WidgetCase):
    def setUp(self):
        self.panel_ = self.panel()
        self.widget = self.panel_._groups
        self.events = []
        self.widget.changed.connect(lambda: self.events.append(1))

    def test_everything_starts_checked_and_filters_nothing(self):
        self.assertTrue(self.widget.all_checked())
        self.assertEqual((None, True), self.widget.selection())

    def test_unchecking_a_group_reports_the_others(self):
        self.widget._boxes[TRIP.id].setChecked(False)
        self.assertEqual((frozenset({CONDO.id}), True), self.widget.selection())
        self.assertEqual(1, len(self.events))

    def test_unchecking_no_group_reports_it(self):
        from budgie.gui.widgets.group_filter import UNGROUPED
        self.widget._boxes[UNGROUPED].setChecked(False)
        self.assertEqual((None, False), self.widget.selection())

    def test_only_checks_that_row_and_unchecks_the_others(self):
        from budgie.gui.widgets.group_filter import UNGROUPED
        self.widget._onlys[CONDO.id].click()
        self.assertEqual((frozenset({CONDO.id}), False), self.widget.selection())
        self.assertEqual([True, False, False], [self.widget._boxes[k].isChecked() for k in (CONDO.id, TRIP.id, UNGROUPED)])
        self.widget._onlys[UNGROUPED].click()
        self.assertEqual((frozenset(), True), self.widget.selection())

    def test_apply_sets_the_boxes_and_says_nothing(self):
        self.widget.apply(frozenset({TRIP.id}), False)
        self.assertEqual([], self.events)
        self.assertEqual((frozenset({TRIP.id}), False), self.widget.selection())
        self.assertFalse(self.widget._boxes[CONDO.id].isChecked())

    def test_the_choice_survives_a_redraw_and_a_new_group_is_checked(self):
        self.widget._boxes[CONDO.id].setChecked(False)
        extra = GroupRecord(uuid4(), "Extra")
        state = ledger().with_groups([extra])
        lines, ungrouped = build_group_lines(state.groups.values(), build_entries(state))
        self.widget.set_groups(lines, ungrouped)
        self.assertEqual((frozenset({TRIP.id, extra.id}), True), self.widget.selection())

    def test_a_group_that_goes_away_is_forgotten(self):
        self.widget._boxes[CONDO.id].setChecked(False)
        state = ledger().without_groups([CONDO.id])
        lines, ungrouped = build_group_lines(state.groups.values(), build_entries(state))
        self.widget.set_groups(lines, ungrouped)
        self.assertTrue(self.widget.all_checked())


class TestPanelGroups(WidgetCase):
    def test_the_section_shows_only_when_there_are_groups(self):
        self.assertFalse(self.panel()._groups.isHidden())
        bare = self.panel(LedgerState().with_persons([ANA]).with_accounts([MAIN]).with_transactions([PAY]))
        self.assertTrue(bare._groups.isHidden())
        self.assertTrue(bare._groups_title.isHidden())

    def test_the_panel_reports_the_groups_and_reset_checks_them_again(self):
        panel = self.panel()
        panel._groups._onlys[CONDO.id].click()
        state = panel.state()
        self.assertEqual((frozenset({CONDO.id}), False), (state.groups, state.ungrouped))
        panel.reset()
        self.assertEqual((None, True), (panel.state().groups, panel.state().ungrouped))


class TestSharedPanels(WidgetCase):
    def setUp(self):
        self.a, self.b = self.panel(), self.panel()
        self.applied = []
        self.b.applied.connect(lambda: self.applied.append(1))
        self.b_changes = []
        self.b.changed.connect(lambda: self.b_changes.append(1))

    def test_a_change_in_one_panel_is_the_state_of_the_other(self):
        self.a._groups._onlys[TRIP.id].click()
        self.assertEqual(self.a.state(), self.b.state())
        self.assertEqual((frozenset({TRIP.id}), False), (self.b.state().groups, self.b.state().ungrouped))

    def test_the_other_panel_says_it_was_applied_and_does_not_report_a_change(self):
        self.a._search.setText("sofa")
        self.assertEqual("sofa", self.b._search.text())
        self.assertEqual([1], self.applied)
        self.assertEqual([], self.b_changes)            # nothing bounces back

    def test_every_dimension_is_carried(self):
        self.a._owners._boxes[MAIN.id].setChecked(False)
        self.a._status._rows[0][1].setChecked(False)
        self.a._amount.set_values(-250.0, 0.0)
        self.a.changed.emit()
        self.assertEqual(self.a.state(), self.b.state())
        self.assertEqual(set(), self.b.state().accounts)
        self.assertEqual({"manual", "review"}, self.b.state().statuses)
        self.assertEqual((-250.0, 0.0), self.b.state().amount)

    def test_reset_in_one_panel_resets_the_other(self):
        self.a._groups._onlys[CONDO.id].click()
        self.a.reset()
        self.assertEqual(FilterState(date_from=date(2026, 1, 1), date_to=date(2026, 1, 5), amount=self.a._amount.values()),
                         self.b.state())

    def test_a_deleted_panel_is_skipped(self):
        from PyQt5 import sip
        from budgie.gui.pages.transactions_page import FilterPanel
        gone = FilterPanel()                             # not cleaned up by the test: it is deleted here
        sip.delete(gone)
        self.a._search.setText("x")                      # no error
        self.assertEqual("x", self.b._search.text())


class TestChoicesSurviveReloads(WidgetCase):
    def test_a_date_the_user_picked_stays_when_the_data_is_set_again(self):
        from PyQt5.QtCore import QDate
        panel = self.panel()
        panel._date_from.setDate(QDate(2026, 1, 3))
        self.panel_reload(panel)
        self.assertEqual(date(2026, 1, 3), panel.state().date_from)

    def test_a_date_at_the_end_of_the_span_follows_a_bigger_span(self):
        panel = self.panel()
        later = TransactionRecord(uuid4(), MAIN.id, as_utc(datetime(2026, 3, 1)), Decimal("-1"), "LATE")
        state = ledger().with_transactions([later])
        self.panel_reload(panel, state)
        self.assertEqual(date(2026, 3, 1), panel.state().date_to)

    def test_an_amount_range_the_user_picked_stays(self):
        panel = self.panel()
        panel._amount.set_values(-250.0, -50.0)
        self.panel_reload(panel)
        self.assertEqual((-250.0, -50.0), panel._amount.values())

    def panel_reload(self, panel, state=None):
        from budgie.analysis.entries import CategoryView
        state = state or ledger()
        panel.set_data(build_entries(state), list(state.persons.values()), CategoryView(state).groups(),
                       list(state.accounts.values()), list(state.groups.values()))


class TestPagesShareTheFilter(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from budgie.gui.app import BudgieApp
        cls.app = BudgieApp.instance() or BudgieApp([])

    def setUp(self):
        from budgie.gui.pages.dashboard_page import DashboardPage
        from budgie.gui.pages.transactions_page import TransactionsPage
        from budgie.gui.widgets.lazy import ReloadingPage
        ReloadingPage.lazy = False
        self.addCleanup(setattr, ReloadingPage, "lazy", True)
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.projects = self.app.projects
        self.projects._settings = QSettings(str(Path(self.folder.name) / "settings.ini"), QSettings.IniFormat)
        self.addCleanup(self.projects.close_project)
        assert self.projects.new_project(Path(self.folder.name) / "p.budgie"), self.projects.last_error
        self.dashboard, self.transactions = DashboardPage(), TransactionsPage()
        for page in (self.dashboard, self.transactions):
            self.addCleanup(self._drop, page)
        self.projects.apply(lambda _: ledger(), "Seed")

    @staticmethod
    def _drop(page):
        page.deleteLater()
        QApplication.processEvents()
        QApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_a_group_isolated_on_one_page_is_the_set_of_the_other(self):
        self.transactions._panel._groups._onlys[CONDO.id].click()
        self.assertEqual(["DEPOSIT", "SOFA"], names(self.transactions._visible))
        self.assertEqual(["DEPOSIT", "SOFA"], names(self.dashboard._visible))

    def test_both_pages_say_what_the_set_adds_up_to(self):
        self.transactions._panel._groups._onlys[CONDO.id].click()
        expected = "2 of 5 transactions · Income $0 · Expenses $500 · Net −$500"
        self.assertEqual(expected, self.transactions._set_line.text())
        self.assertEqual(expected, self.dashboard._set_line.text())

    def test_a_stale_page_catches_up_when_it_is_shown(self):
        from budgie.gui.widgets.lazy import ReloadingPage
        ReloadingPage.lazy = True                       # a page that is not visible only notes the change
        self.transactions._panel._groups._onlys[TRIP.id].click()
        self.assertTrue(self.dashboard.is_stale)
        self.dashboard.refresh_if_stale()
        self.assertEqual(["FLIGHT", "SOFA"], names(self.dashboard._visible))
