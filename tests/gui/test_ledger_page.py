"""The Ledger page: the Overview and the Transactions as two tabs of one page, on one filter."""
import unittest
from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from budgie.ledger.records.categorization import Categorization
from budgie.ledger.records.transaction import TransactionRecord
from budgie.utils.timeutil import as_utc
from budgie.viewmodels.keys import key_of

from tests.gui.test_gui_smoke import HAVE_QT, GuiCase, flush

pytestmark = pytest.mark.integration

if HAVE_QT:
    from PyQt5.QtCore import QPoint, Qt
    from PyQt5.QtGui import QKeySequence
    from PyQt5.QtTest import QTest
    from PyQt5.QtWidgets import QShortcut

    from budgie.gui.widgets.category_pie import CategoryPieCard
    from budgie.gui.widgets.overview_cards import CashFlowCard, TopExpensesCard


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
        groups._choose(key_of(self.condo.id))
        groups._analyze()
        self.assertEqual("overview", self.ledger.current_view())
        self.assertEqual(self.window.stack.currentIndex(), self.window._page_index["Ledger"])
        state = self.ledger.dashboard._panel.state()
        self.assertEqual((frozenset({self.condo.id}), False, ""), (state.groups, state.ungrouped, state.search))
        self.assertEqual({t.id for t in self.members}, {e.id for e in self.ledger.dashboard._visible})

    def test_the_transactions_tab_has_the_same_set(self):
        self.page("Groups")._choose(key_of(self.other.id))
        self.page("Groups")._analyze()
        self.ledger.show_view("transactions")
        self.assertEqual(["PAYROLL DEPOSIT"], [e.txn.description for e in self.ledger.transactions._visible])

    def test_the_groups_page_has_no_cards_of_its_own_any_more(self):
        import budgie.gui.pages.groups_page as module
        for name in ("StatCard", "DashboardCard", "GroupedBarChart"):
            self.assertFalse(hasattr(module, name), name)


class TestClickThrough(GuiCase):
    """A click on a card of the Overview shows the transactions behind it, on top of the filter and without changing it."""

    def setUp(self):
        super().setUp()
        self.seed()
        self.ledger = self.page("Ledger")
        self.dashboard = self.ledger.dashboard
        self.transactions = self.ledger.transactions
        flush()

    def card(self, kind):
        """The card of the Overview that is a ``kind``."""
        return next(card for card in self.dashboard._cards if isinstance(card, kind))

    def click_first_period(self):
        chart = self.card(CashFlowCard)._chart
        chart.resize(600, 240)
        chart.grab()                                                       # paints, so the zones exist
        x0, x1 = chart._zones[0][0], chart._zones[0][1]
        QTest.mouseClick(chart, Qt.LeftButton, pos=QPoint(int((x0 + x1) / 2), 100))

    def click_first_category(self):
        from budgie.gui.widgets.dashboard_charts import ClickableRow
        clickable = self.card(TopExpensesCard)._list.findChildren(ClickableRow)
        self.assertTrue(clickable)
        QTest.mouseClick(clickable[0], Qt.LeftButton)

    def test_a_click_on_a_period_shows_its_transactions_and_leaves_the_filter_alone(self):
        self.dashboard._panel._search.setText("a")                         # something every description has
        before = self.dashboard._panel.state()
        self.click_first_period()
        self.assertEqual("transactions", self.ledger.current_view())
        self.assertTrue(self.ledger.in_drill)
        self.assertEqual(before, self.transactions._panel.state())
        self.assertEqual(before, self.dashboard._panel.state())
        self.assertEqual("Jan 2026", self.transactions._subtitle.text())

    def test_a_click_on_a_period_shows_only_the_days_of_it_within_the_filter(self):
        from datetime import date
        self.dashboard._panel._search.setText("tim")
        self.click_first_period()
        self.assertEqual(["TIM HORTONS #1"], [e.txn.description for e in self.transactions._visible])
        self.transactions.end_drill()
        self.transactions.drill_into_period(date(2026, 1, 3), date(2026, 1, 3))   # a day with no match for "tim"
        self.assertEqual([], self.transactions._visible)

    def test_a_click_on_a_ranked_category_shows_that_category_and_leaves_the_filter_alone(self):
        tim = next(t for t in self.projects.state.transactions.values() if t.description.startswith("TIM"))
        self.projects.apply(lambda s: s.with_(Categorization(self.coffee.id).for_transaction(tim.id)), "Coffee")
        flush()
        before = self.dashboard._panel.state()
        self.click_first_category()                                        # the largest: what is not categorized
        self.assertEqual("transactions", self.ledger.current_view())
        self.assertEqual(before, self.transactions._panel.state())
        self.assertIsNone(self.transactions._panel.state().categories)    # the filter did not get the category
        self.assertEqual(["IGA EXTRA", "MYSTERY SHOP", "PAYROLL DEPOSIT"],
                         sorted(e.txn.description for e in self.transactions._visible))
        self.assertNotEqual("", self.transactions._subtitle.text())

    def test_the_drill_stays_inside_the_filter(self):
        self.dashboard._panel._search.setText("zzz")                       # the filter lets nothing through
        self.ledger.drill_into_categories({("cat", self.food.id)})
        self.assertEqual([], self.transactions._visible)

    def test_the_tabs_give_way_to_a_way_back_and_the_panel_stays(self):
        self.click_first_category()
        self.assertTrue(self.transactions._tabs.isHidden())
        self.assertFalse(self.transactions._back.isHidden())
        self.assertEqual("← Overview", self.transactions._back.text())
        self.assertFalse(self.transactions._panel.isHidden())

    def test_the_way_back_shows_the_overview_as_it_was_and_the_list_whole_again(self):
        self.dashboard._panel._search.setText("a")
        self.click_first_category()
        before = self.dashboard._panel.state()
        self.transactions._back.click()
        self.assertEqual("overview", self.ledger.current_view())
        self.assertFalse(self.ledger.in_drill)
        self.assertEqual(before, self.dashboard._panel.state())
        self.assertFalse(self.transactions._tabs.isHidden())
        self.assertTrue(self.transactions._back.isHidden())
        self.assertTrue(self.transactions._subtitle.isHidden())
        self.assertEqual(["IGA EXTRA", "PAYROLL DEPOSIT"], sorted(e.txn.description for e in self.transactions._visible))

    def test_a_change_of_the_filter_while_drilled_stays_when_the_user_returns(self):
        self.click_first_category()
        self.transactions._panel._search.setText("zzz")
        self.assertEqual([], self.transactions._visible)
        self.transactions._back.click()
        self.assertEqual("zzz", self.dashboard._panel.state().search)

    def test_the_sidebar_the_keys_and_other_pages_end_the_drill(self):
        for leave in (lambda: self.window._switch_page(self.window._page_index["Ledger"]),
                      lambda: self.window._switch_page(self.window._page_index["Groups"]),
                      lambda: self.ledger.show_view("overview")):
            self.click_first_category()
            self.assertTrue(self.ledger.in_drill)
            leave()
            self.assertFalse(self.ledger.in_drill)
            self.assertEqual(4, len(self.transactions._visible))

    def test_the_tab_on_screen_in_a_drill_is_not_a_way_out(self):
        self.click_first_category()
        self.ledger.show_view("transactions")                              # Ctrl+2 on the drill
        self.assertTrue(self.ledger.in_drill)

    def test_the_other_ways_to_the_transactions_show_the_whole_filtered_list(self):
        self.click_first_category()
        self.window._show_transactions()
        self.assertFalse(self.ledger.in_drill)
        self.assertEqual("transactions", self.ledger.current_view())
        self.assertEqual(4, len(self.transactions._visible))

    def test_a_drill_does_not_reach_the_kept_filter_or_the_hub(self):
        self.projects.set_remember_filter(True)
        self.click_first_category()
        self.app.filter_memory.flush()
        self.assertIsNone(self.projects.last_filter())                     # no change of the filter, so nothing to keep

    def test_a_drill_of_a_page_that_was_stale_reads_the_current_categories(self):
        from budgie.gui.widgets.lazy import ReloadingPage
        ReloadingPage.lazy = True
        self.projects.apply(lambda s: s.with_(), "Nothing")    # stales the pages that are not on screen
        self.ledger.drill_into_categories({("cat", self.food.id)})
        self.assertFalse(self.transactions.is_stale)

    def test_a_click_on_a_pie_slice_shows_that_slice_and_the_link_shows_the_category(self):
        by_text = {t.description: t for t in self.projects.state.transactions.values()}
        self.projects.apply(lambda s: s.with_(Categorization(self.coffee.id).for_transaction(by_text["TIM HORTONS #1"].id), Categorization(self.food.id).for_transaction(by_text["IGA EXTRA"].id)), "Food")   # filed at Food itself
        flush()
        card = self.card(CategoryPieCard)
        card._on_slice(0)                                                      # opens Food
        slices = {s.label: i for i, s in enumerate(card._slices)}
        self.assertEqual({"Coffee", "Directly assigned"}, set(slices))
        before = self.dashboard._panel.state()
        card._on_slice(slices["Coffee"])
        self.assertEqual(["TIM HORTONS #1"], [e.txn.description for e in self.transactions._visible])
        self.assertEqual(before, self.transactions._panel.state())
        self.assertIn("Coffee", self.transactions._subtitle.text())
        self.transactions._back.click()
        card._on_slice(slices["Directly assigned"])
        self.assertEqual(["IGA EXTRA"], [e.txn.description for e in self.transactions._visible])
        self.transactions._back.click()
        card._view_transactions()                                              # the link: the whole category
        self.assertEqual(["IGA EXTRA", "TIM HORTONS #1"], sorted(e.txn.description for e in self.transactions._visible))

    def test_the_ranked_list_reports_the_keys_of_the_row_that_was_clicked(self):
        from budgie.gui.widgets.dashboard_charts import RankedBarList, ClickableRow
        lst = RankedBarList("#D85A30")
        self.addCleanup(lst.deleteLater)
        got = []
        lst.rowClicked.connect(got.append)
        lst.set_data([("A", 2.0), ("B", 1.0)], [frozenset({"ka"}), frozenset({"kb"})])
        rows = lst.findChildren(ClickableRow)
        QTest.mouseClick(rows[1], Qt.LeftButton)
        self.assertEqual([frozenset({"kb"})], got)

    def test_a_ranked_list_without_keys_cannot_be_clicked(self):
        from budgie.gui.widgets.dashboard_charts import RankedBarList, ClickableRow
        lst = RankedBarList("#D85A30")
        self.addCleanup(lst.deleteLater)
        got = []
        lst.rowClicked.connect(got.append)
        lst.set_data([("A", 2.0)])
        QTest.mouseClick(lst.findChildren(ClickableRow)[0], Qt.LeftButton)
        self.assertEqual([], got)

    def test_a_click_outside_every_period_does_nothing(self):
        chart = self.card(CashFlowCard)._chart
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


class TestDrillLogic(unittest.TestCase):
    def test_the_words_for_a_period(self):
        from datetime import date
        from budgie.gui.logic.drill import period_text
        self.assertEqual("Jan 2026", period_text(date(2026, 1, 1), date(2026, 1, 31)))
        self.assertEqual("Feb 2028", period_text(date(2028, 2, 1), date(2028, 2, 29)))
        self.assertEqual("2026-03-04", period_text(date(2026, 3, 4), date(2026, 3, 4)))
        self.assertEqual("2026-03-02 – 2026-03-08", period_text(date(2026, 3, 2), date(2026, 3, 8)))
        self.assertEqual("2026-01-01 – 2026-01-30", period_text(date(2026, 1, 1), date(2026, 1, 30)))    # not a whole month

    def test_a_drill_adds_a_condition_for_each_thing_clicked(self):
        from datetime import date
        from budgie.analysis.scope import DateRange, InCategories
        from budgie.gui.logic.drill import Drill, drill_criteria
        expand = lambda keys: frozenset({"expanded"}) | frozenset(keys)
        self.assertEqual([InCategories(frozenset({"expanded", "k"}))], drill_criteria(Drill(categories=frozenset({"k"})), expand))
        self.assertEqual([DateRange(date(2026, 1, 1), date(2026, 1, 2))],
                         drill_criteria(Drill(first=date(2026, 1, 1), last=date(2026, 1, 2)), expand))
        self.assertEqual([], drill_criteria(Drill(), expand))


@pytest.mark.integration
class TestNoRepeatedCounts(GuiCase):
    def setUp(self):
        super().setUp()
        self.seed()
        self.ledger = self.page("Ledger")
        flush()

    def test_the_count_is_in_the_set_line_alone(self):
        transactions, dashboard = self.ledger.transactions, self.ledger.dashboard
        self.assertIn("4 transactions", transactions._set_line.text())
        self.assertNotIn("txns", transactions._count_lbl.text())
        self.assertNotIn("transactions", transactions._subtitle.text())
        self.assertTrue(transactions._subtitle.isHidden())                 # nothing to say: no empty line
        self.assertNotIn("transactions", dashboard._subtitle.text())
        self.assertIn("categorized", dashboard._subtitle.text())

    def test_the_review_count_is_shown_only_when_there_is_something_to_review(self):
        label = self.ledger.transactions._count_lbl
        self.assertRegex(label.text(), r"^\d+ need review$")               # the seed is not categorized: all need review
        everything = {t.id: Categorization(self.coffee.id) for t in self.projects.state.transactions.values()}
        self.projects.apply(lambda s: s.with_(*(filing.for_transaction(transaction_id) for transaction_id, filing in everything.items())), "All coffee")
        flush()
        self.assertEqual("", label.text())


@pytest.mark.integration
class TestNoStrayWindows(GuiCase):
    """A widget with no parent that is shown is a window of its own: it flashes on screen. Redrawing must never do it."""

    def setUp(self):
        super().setUp()
        from PyQt5.QtCore import QEvent, QObject
        from PyQt5.QtWidgets import QWidget
        self.seed()
        self.ledger = self.page("Ledger")
        self.window.show()
        flush()
        self.strays = []
        outer = self

        class Watch(QObject):
            def eventFilter(self, obj, event):
                if event.type() == QEvent.Show and isinstance(obj, QWidget) and obj.isWindow() and obj is not outer.window:
                    outer.strays.append(f"{type(obj).__name__} {obj.geometry().getRect()}")
                return False

        self.watch = Watch()
        self.app.installEventFilter(self.watch)
        self.addCleanup(self.app.removeEventFilter, self.watch)

    def test_nothing_redrawn_shows_a_window_of_its_own(self):
        panel = self.ledger.dashboard._panel
        self.ledger.dashboard._reload()                                    # the Re-run button
        self.ledger.transactions._reload()
        panel._search.setText("a")                                         # a change of the filter
        self.ledger.show_view("transactions")                              # the tabs
        flush()
        self.ledger.show_view("overview")
        flush()
        extra = TransactionRecord(uuid4(), self.account.id, as_utc(datetime(2026, 2, 3)), Decimal("-7"), "NEW")
        self.projects.apply(lambda s: s.with_(extra), "Add")   # an edit
        flush()
        self.ledger.drill_into_period(date(2026, 1, 1), date(2026, 1, 31))   # a drill and the way back
        flush()
        self.ledger.leave_drill()
        flush()
        self.assertEqual([], self.strays)


@pytest.mark.integration
class TestAPageDoesNotPauseItself(GuiCase):
    """A page reloads inside its own show event. Pausing the updates of the page around that (``setUpdatesEnabled``)
    left the Transactions tab black and blank on Windows: the repaint that follows the show never came. (The offscreen
    platform does not show it, so the rule is checked directly.)"""

    def test_reloading_a_page_never_switches_its_updates_off(self):
        self.seed()
        calls = []
        pages = (self.page("Dashboard"), self.page("Transactions"))
        for page in pages:
            original = page.setUpdatesEnabled
            page.setUpdatesEnabled = lambda enabled, original=original, page=page: (calls.append(type(page).__name__),
                                                                                    original(enabled))
        for page in pages:
            page._reload()
        self.assertEqual([], calls)


@pytest.mark.integration
class TestTheListIsAWindow(GuiCase):
    """The list keeps a window of cards: the first batch, a few more near the end, none far from the view, and a blank of the
    exact height for the rows that lost their card (a card costs time to lay out, more with every card in the list)."""

    ROWS = 300

    def setUp(self):
        super().setUp()
        from budgie.gui.widgets.lazy import ReloadingPage
        ReloadingPage.lazy = True
        self.seed()
        account = self.account
        extra = [TransactionRecord(uuid4(), account.id, as_utc(datetime(2026, 2, 1 + i % 27)), Decimal(f"-{i + 1}"), f"SHOP {i:03d}")
                 for i in range(self.ROWS - 4)]
        self.projects.apply(lambda s: s.with_(*extra), "Many")
        self.ledger = self.page("Ledger")
        self.list = self.ledger.transactions
        self.cw = self.list._window
        self.bar = self.cw.verticalScrollBar()
        self.window.resize(1200, 800)
        self.window.show()
        self.ledger.show_view("transactions")
        self.settle()

    def settle(self, turns=8):
        for _ in range(turns):
            flush()

    def scroll_to(self, value, turns=40):
        self.bar.setValue(value)
        self.settle(turns)

    def to_the_end(self):
        """Scroll down, as a user would, until the last row has its card."""
        for _ in range(200):
            self.scroll_to(self.bar.maximum(), 4)
            if self.cw._cards and self.cw._cards[-1].index == self.ROWS - 1:
                return
        self.fail("the last row was never drawn")

    def indexes(self):
        return [card.index for card in self.cw._cards]

    def card_of(self, row):
        return next((card for card in self.cw._cards if card.index == row), None)

    def assertViewCovered(self):
        """Some card is in the view (no blank screen), unless the view is in the blank above, which is then replaced."""
        top, page = self.bar.value(), self.bar.pageStep()
        self.assertTrue(any(card.y() < top + page and card.y() + card.height() > top for card in self.cw._cards))

    def test_only_a_first_batch_is_drawn_at_first(self):
        self.assertEqual(self.ROWS, len(self.list._visible))
        self.assertGreaterEqual(len(self.cw._cards), self.cw._FIRST)
        self.assertLess(len(self.cw._cards), self.ROWS)
        self.assertEqual(0, self.cw._lo)

    def test_scrolling_to_the_end_reaches_the_last_row_with_a_bounded_window(self):
        self.to_the_end()
        self.assertLessEqual(len(self.cw._cards), self.cw._MAX_DRAWN + self.cw._CHUNK)
        self.assertGreater(self.cw._lo, 0)
        rows = self.indexes()
        self.assertEqual(list(range(rows[0], rows[0] + len(rows))), rows)                 # in order, none twice, no gap
        self.assertEqual(self.cw._lo, rows[0])
        self.assertEqual(self.ROWS, self.cw._shown)
        self.assertViewCovered()

    def test_the_blank_above_has_the_height_of_the_rows_that_lost_their_card(self):
        self.to_the_end()
        gap = self.cw._list_layout.spacing()
        rows = range(self.cw._lo)
        self.assertEqual(round(sum(self.cw._height_of(row) for row in rows) + gap * (self.cw._lo - 1)),
                         self.cw._top.height())
        self.assertGreater(self.cw._top.height(), 0)

    def test_a_row_is_where_it_was_when_it_comes_back(self):
        row = 40
        for _ in range(100):
            self.scroll_to(self.bar.value() + 300, 4)
            if self.card_of(row) is not None:
                break
        before = self.card_of(row).y()
        self.to_the_end()
        self.assertIsNone(self.card_of(row))                                              # it lost its card
        for _ in range(200):                                                              # back up, a little at a time
            self.scroll_to(max(0, self.bar.value() - 150), 4)
            if self.card_of(row) is not None:
                break
        self.assertIsNotNone(self.card_of(row))
        self.assertGreater(self.cw._lo, 0)                                              # through the blank, not from the top
        self.assertAlmostEqual(before, self.card_of(row).y(), delta=3)

    def test_scrolling_back_up_draws_the_rows_again_down_to_the_first(self):
        self.to_the_end()
        for _ in range(200):
            self.scroll_to(max(0, self.bar.value() - 600), 4)
            if self.bar.value() == 0 and self.cw._lo == 0:
                break
        self.assertEqual(0, self.cw._lo)
        self.assertEqual(0, self.cw._cards[0].index)
        self.assertTrue(self.cw._top.isHidden())
        self.assertLessEqual(len(self.cw._cards), self.cw._MAX_DRAWN + self.cw._CHUNK)
        self.assertViewCovered()

    def test_a_jump_from_the_end_to_the_top_puts_the_window_at_the_top_at_once(self):
        self.to_the_end()
        self.bar.setValue(0)
        self.assertEqual(0, self.cw._lo)                                                # no event loop in between
        self.settle(60)
        self.assertEqual(0, self.cw._lo)
        self.assertEqual(0, self.cw._cards[0].index)
        self.assertViewCovered()

    def test_a_jump_to_the_middle_of_what_was_scrolled_shows_the_rows_there(self):
        self.to_the_end()
        middle = self.cw._top.height() // 2
        self.scroll_to(middle, 60)
        self.assertViewCovered()
        view_top = self.bar.value()
        shown = [card for card in self.cw._cards if card.y() <= view_top + 10 and card.y() + card.height() >= view_top]
        self.assertTrue(shown)
        self.assertLess(shown[0].index, self.cw._lo + 30)

    # ── The view stays where it was ──────────────────────────────────────────

    def top_entry(self):
        """The transaction at the top of the view, and how far into its card the view starts."""
        value = self.bar.value()
        card = next(card for card in self.cw._cards if card.y() + card.height() > value)
        return card.entry.id, value - card.y()

    def scroll_into_the_list(self, rows=120):
        """Scroll down, a little at a time, until the view is about ``rows`` rows from the top."""
        for _ in range(200):
            self.scroll_to(self.bar.value() + 250, 3)
            if self.cw._cards and self.cw._cards[0].index + len(self.cw._cards) // 2 >= rows:
                break
        self.settle(10)

    def test_an_edit_keeps_the_view_where_it_was(self):
        self.scroll_into_the_list()
        before = self.top_entry()
        value = self.bar.value()
        far = self.list._visible[-1].txn                                                  # edit a row nowhere near the view
        from dataclasses import replace
        self.projects.apply(lambda s: s.with_(replace(far, description="EDITED")), "Edit")
        self.settle(20)
        self.assertEqual(before[0], self.top_entry()[0])
        self.assertAlmostEqual(before[1], self.top_entry()[1], delta=3)
        self.assertAlmostEqual(value, self.bar.value(), delta=3)

    def test_editing_the_row_at_the_top_of_the_view_keeps_it_there_too(self):
        self.scroll_into_the_list()
        entry_id, offset = self.top_entry()
        from dataclasses import replace
        txn = self.projects.state.transactions[entry_id]
        self.projects.apply(lambda s: s.with_(replace(txn, description="EDITED TOP")), "Edit")
        self.settle(20)
        self.assertEqual(entry_id, self.top_entry()[0])
        self.assertAlmostEqual(offset, self.top_entry()[1], delta=3)

    def test_a_change_of_the_filter_keeps_the_transaction_at_the_top_of_the_view(self):
        self.scroll_into_the_list()
        entry_id, offset = self.top_entry()
        self.list._panel._search.setText("shop")                                          # the transaction still matches
        self.settle(20)
        self.assertEqual(entry_id, self.top_entry()[0])
        self.assertAlmostEqual(offset, self.top_entry()[1], delta=3)

    def test_when_the_transaction_is_filtered_out_the_view_goes_to_the_next_one_that_is_left(self):
        self.scroll_into_the_list()
        order = [e.id for e in self.list._visible]
        entry_id, _ = self.top_entry()
        anchor_text = self.list._visible[order.index(entry_id)].txn.description          # "SHOP 123"
        text = next(t for t in ("shop 0", "shop 1", "shop 2") if not anchor_text.lower().startswith(t))
        self.list._panel._search.setText(text)                                           # about a third of the rows, not the anchor
        self.settle(20)
        survivors = [e.id for e in self.list._visible]
        self.assertNotIn(entry_id, survivors)
        expected = next(i for i in order[order.index(entry_id):] if i in survivors)
        self.assertGreater(survivors.index(expected), 5)                                  # so that the view is not just at the top
        self.assertLess(survivors.index(expected), len(survivors) - 20)                   # nor clamped at the end
        self.assertEqual(expected, self.top_entry()[0])

    def test_a_filter_that_leaves_less_than_a_screen_shows_it_from_the_top(self):
        self.scroll_into_the_list()
        self.list._panel._search.setText("shop 001")
        self.settle(20)
        self.assertEqual(0, self.bar.value())
        self.assertGreaterEqual(len(self.cw._cards), 1)

    def test_a_new_sort_a_drill_and_another_project_start_from_the_top(self):
        for change in (lambda: self.list._set_sort("date_asc"),
                       lambda: self.list._begin_drill(__import__('budgie.gui.logic.drill', fromlist=['Drill']).Drill(first=date(2026, 2, 1), last=date(2026, 2, 28)), "Feb"),
                       lambda: (self.list.end_drill(), self.list._on_project_changed(None))):
            self.scroll_into_the_list()
            self.assertGreater(self.bar.value(), 0)
            change()
            self.settle(20)
            self.assertEqual(0, self.bar.value())
            self.assertEqual(0, self.cw._lo)

    def test_a_change_of_density_keeps_the_transaction_at_the_top_of_the_view(self):
        self.scroll_into_the_list()
        entry_id = self.top_entry()[0]
        self.list._set_compact(True)
        self.settle(20)
        self.assertEqual(entry_id, self.top_entry()[0])

    def test_a_card_that_is_drawn_later_shows_that_it_is_selected(self):
        self.list._selected_ids = {e.id for e in self.list._visible}                      # "Select All"
        self.list._sync_selection_visuals()
        self.to_the_end()
        self.assertTrue(all(card.property("selected") == "true" for card in self.cw._cards))

    def test_a_window_taller_than_the_first_batch_still_fills_the_screen(self):
        self.window.resize(1200, 2400)
        self.settle(20)
        self.assertGreater(len(self.cw._cards), self.cw._FIRST)
        self.assertViewCovered()

    # ── The scrollbar stands for the whole list ──────────────────────────────

    def handle(self):
        """The size of the handle as a share of the track."""
        return self.bar.pageStep() / (self.bar.maximum() + self.bar.pageStep())

    def test_the_range_and_the_handle_do_not_change_as_the_user_scrolls(self):
        start_range, start_handle = self.bar.maximum(), self.handle()
        seen = []
        for _ in range(60):
            self.scroll_to(self.bar.value() + 250, 3)
            seen.append((self.bar.maximum(), self.handle()))
        for maximum, handle in seen:
            self.assertAlmostEqual(start_range, maximum, delta=start_range * 0.03)
            self.assertAlmostEqual(start_handle, handle, delta=start_handle * 0.05)

    def test_dragging_the_handle_near_the_end_does_not_move_it(self):
        start_range = self.bar.maximum()
        for share in (0.5, 0.8, 0.9, 0.95, 0.99, 1.0, 0.97, 0.9):
            wanted = int(start_range * share)
            self.scroll_to(wanted, 40)
            self.assertAlmostEqual(wanted, self.bar.value(), delta=3, msg=f"at {share}")
            self.assertAlmostEqual(start_range, self.bar.maximum(), delta=start_range * 0.03, msg=f"at {share}")
            self.assertViewCovered()

    def test_a_fast_drag_waits_for_the_handle_to_stop_before_it_moves_the_window(self):
        window = (self.cw._lo, len(self.cw._cards))
        self.bar.setSliderDown(True)
        for share in (0.2, 0.4, 0.6, 0.8, 0.95):                                          # a quick motion
            self.bar.setValue(int(self.bar.maximum() * share))
        self.assertEqual(window, (self.cw._lo, len(self.cw._cards)))                  # nothing was rebuilt on the way
        self.bar.setSliderDown(False)                                                      # released
        self.assertGreater(self.cw._lo, 0)
        self.settle(40)
        self.assertViewCovered()
        self.assertAlmostEqual(int(self.bar.maximum() * 0.95), self.bar.value(), delta=3)
