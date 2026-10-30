"""The Ledger page: the Overview and the Transactions as two tabs of one page, on one filter."""
import unittest

import pytest

from tests.gui.test_gui_smoke import HAVE_QT, GuiCase, flush

pytestmark = pytest.mark.integration

if HAVE_QT:
    from PyQt5.QtCore import QPoint, Qt
    from PyQt5.QtGui import QKeySequence
    from PyQt5.QtTest import QTest
    from PyQt5.QtWidgets import QShortcut


class TestLedgerPage(GuiCase):
    def setUp(self):
        super().setUp()
        self.ledger = self.page("Ledger")

    def test_the_sidebar_has_one_entry_for_both_views(self):
        labels = [button.text().strip() for button in self.window.sidebar._group.buttons()]
        self.assertIn("Ledger", labels)
        self.assertNotIn("Dashboard", labels)
        self.assertNotIn("Transactions", labels)

    def test_the_old_names_still_reach_the_two_tabs(self):
        self.assertIs(self.ledger.dashboard, self.page("Dashboard"))
        self.assertIs(self.ledger.transactions, self.page("Transactions"))
        self.assertEqual(self.window._page_index["Dashboard"], self.window._page_index["Transactions"])

    def test_it_opens_on_the_overview(self):
        self.assertEqual("overview", self.ledger.current_view())

    def test_a_tab_shows_its_view_and_both_titles_agree(self):
        self.ledger.transactions._tabs._buttons["transactions"].click()
        self.assertEqual("transactions", self.ledger.current_view())
        self.assertIs(self.ledger._stack.currentWidget(), self.ledger.transactions)
        self.assertEqual({"transactions"}, {self.ledger.dashboard._tabs.current(), self.ledger.transactions._tabs.current()})
        self.ledger.transactions._tabs._buttons["overview"].click()
        self.assertEqual("overview", self.ledger.current_view())
        self.assertEqual({"overview"}, {self.ledger.dashboard._tabs.current(), self.ledger.transactions._tabs.current()})

    def test_clicking_the_tab_that_is_on_screen_changes_nothing(self):
        self.ledger.dashboard._tabs._buttons["overview"].click()
        self.assertEqual("overview", self.ledger.current_view())

    def test_the_keys_switch_the_tabs(self):
        shortcuts = {s.key().toString(): s for s in self.ledger.findChildren(QShortcut)}
        self.assertEqual({"Ctrl+1", "Ctrl+2"}, set(shortcuts))
        shortcuts["Ctrl+2"].activated.emit()
        self.assertEqual("transactions", self.ledger.current_view())
        shortcuts["Ctrl+1"].activated.emit()
        self.assertEqual("overview", self.ledger.current_view())

    def test_the_view_all_link_of_the_overview_shows_the_transactions_tab(self):
        self.page("Dashboard").viewTransactions.emit()
        self.assertEqual("transactions", self.ledger.current_view())
        self.assertEqual(self.window.stack.currentIndex(), self.window._page_index["Ledger"])

    def test_the_filter_is_the_same_when_the_tab_changes(self):
        self.seed()
        self.ledger.dashboard._panel._search.setText("iga")
        self.ledger.show_view("transactions")
        self.assertEqual("iga", self.ledger.transactions._panel._search.text())
        self.assertEqual(["IGA EXTRA"], [e.txn.description for e in self.ledger.transactions._visible])

    def test_a_category_sent_from_another_page_lands_on_the_transactions_tab(self):
        self.seed()
        self.window._show_transactions_for(("cat", self.food.id))
        self.assertEqual("transactions", self.ledger.current_view())


class TestAnalyzeAGroup(GuiCase):
    def setUp(self):
        super().setUp()
        from uuid import uuid4
        from budgie.ledger.grouping import create_group_with
        from budgie.ledger.records.groups import GroupRecord
        self.seed()
        self.ledger = self.page("Ledger")
        self.condo = GroupRecord(uuid4(), "Condo", "#7F77DD")
        self.other = GroupRecord(uuid4(), "Trip", "#378ADD")
        by_text = {t.description: t for t in self.projects.state.transactions.values()}
        self.members = [by_text["IGA EXTRA"], by_text["MYSTERY SHOP"]]
        self.projects.apply(create_group_with(self.condo, [t.id for t in self.members]), "Condo")
        self.projects.apply(create_group_with(self.other, [by_text["PAYROLL DEPOSIT"].id]), "Trip")
        flush()

    def test_analyze_shows_only_that_group_on_the_overview_and_clears_the_other_filters(self):
        self.ledger.show_view("transactions")
        self.ledger.transactions._panel._search.setText("zzz")           # a filter that would hide everything
        groups = self.page("Groups")
        groups._choose(self.condo.id)
        groups._analyze()
        self.assertEqual("overview", self.ledger.current_view())
        self.assertEqual(self.window.stack.currentIndex(), self.window._page_index["Ledger"])
        state = self.ledger.dashboard._panel.state()
        self.assertEqual((frozenset({self.condo.id}), False, ""), (state.groups, state.ungrouped, state.search))
        self.assertEqual({t.id for t in self.members}, {e.id for e in self.ledger.dashboard._visible})

    def test_the_transactions_tab_has_the_same_set(self):
        self.page("Groups")._choose(self.other.id)
        self.page("Groups")._analyze()
        self.ledger.show_view("transactions")
        self.assertEqual(["PAYROLL DEPOSIT"], [e.txn.description for e in self.ledger.transactions._visible])

    def test_the_groups_page_has_no_cards_of_its_own_any_more(self):
        import budgie.gui.pages.groups_page as module
        for name in ("StatCard", "DashboardCard", "GroupedBarChart"):
            self.assertFalse(hasattr(module, name), name)


class TestClickThrough(GuiCase):
    """A click on a card of the Overview narrows the filter and shows the Transactions tab."""

    def setUp(self):
        super().setUp()
        self.seed()
        self.ledger = self.page("Ledger")
        self.dashboard = self.ledger.dashboard
        flush()

    def test_a_click_on_a_period_adds_its_days_to_the_filter_and_keeps_the_rest(self):
        from datetime import date
        self.dashboard._panel._search.setText("a")                         # something every description has
        chart = self.dashboard._chart
        chart.resize(600, 240)
        chart.grab()                                                       # paints, so the zones exist
        x0, x1 = chart._zones[0][0], chart._zones[0][1]
        QTest.mouseClick(chart, Qt.LeftButton, pos=QPoint(int((x0 + x1) / 2), 100))
        self.assertEqual("transactions", self.ledger.current_view())
        state = self.ledger.transactions._panel.state()
        self.assertEqual((date(2026, 1, 1), date(2026, 1, 31), "a"), (state.date_from, state.date_to, state.search))
        self.assertEqual(state, self.dashboard._panel.state())             # one filter: the Overview has it too

    def test_a_click_on_a_ranked_category_adds_it_to_the_filter_and_keeps_the_rest(self):
        self.dashboard._panel._search.setText("tim")
        from budgie.gui.pages.dashboard_page import _ClickableRow
        clickable = self.dashboard._top_list.findChildren(_ClickableRow)
        self.assertTrue(clickable)
        QTest.mouseClick(clickable[0], Qt.LeftButton)
        self.assertEqual("transactions", self.ledger.current_view())
        state = self.ledger.transactions._panel.state()
        self.assertEqual("tim", state.search)                              # the search survived the click
        self.assertIsNotNone(state.categories)                             # and a category was added
        self.assertEqual(["TIM HORTONS #1"], [e.txn.description for e in self.ledger.transactions._visible])

    def test_the_ranked_list_reports_the_keys_of_the_row_that_was_clicked(self):
        from budgie.gui.pages.dashboard_page import RankedBarList, _ClickableRow
        lst = RankedBarList("#D85A30")
        self.addCleanup(lst.deleteLater)
        got = []
        lst.rowClicked.connect(got.append)
        lst.set_data([("A", 2.0), ("B", 1.0)], [frozenset({"ka"}), frozenset({"kb"})])
        rows = lst.findChildren(_ClickableRow)
        QTest.mouseClick(rows[1], Qt.LeftButton)
        self.assertEqual([frozenset({"kb"})], got)

    def test_a_ranked_list_without_keys_cannot_be_clicked(self):
        from budgie.gui.pages.dashboard_page import RankedBarList, _ClickableRow
        lst = RankedBarList("#D85A30")
        self.addCleanup(lst.deleteLater)
        got = []
        lst.rowClicked.connect(got.append)
        lst.set_data([("A", 2.0)])
        QTest.mouseClick(lst.findChildren(_ClickableRow)[0], Qt.LeftButton)
        self.assertEqual([], got)

    def test_a_click_outside_every_period_does_nothing(self):
        chart = self.dashboard._chart
        chart.resize(600, 240)
        chart.grab()
        got = []
        chart.periodClicked.connect(got.append)
        QTest.mouseClick(chart, Qt.LeftButton, pos=QPoint(2, 100))     # in the axis margin
        self.assertEqual([], got)


class TestPeriodDates(unittest.TestCase):
    def test_the_last_day_of_a_period(self):
        from datetime import date
        from budgie.gui.logic.dashboard_data import period_end
        self.assertEqual(date(2026, 3, 4), period_end(date(2026, 3, 4), "daily"))
        self.assertEqual(date(2026, 3, 8), period_end(date(2026, 3, 2), "weekly"))
        self.assertEqual(date(2026, 1, 31), period_end(date(2026, 1, 1), "monthly"))
        self.assertEqual(date(2026, 2, 28), period_end(date(2026, 2, 1), "monthly"))
        self.assertEqual(date(2028, 2, 29), period_end(date(2028, 2, 1), "monthly"))
        self.assertEqual(date(2026, 12, 31), period_end(date(2026, 12, 1), "monthly"))
