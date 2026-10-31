"""The Ledger page: the Overview and the Transactions as two tabs of one page, on one filter."""
import unittest
from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from budgie.ledger.records.categorization import Categorization
from budgie.ledger.records.transaction import TransactionRecord
from budgie.utils.timeutil import as_utc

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
    """A click on a card of the Overview shows the transactions behind it, on top of the filter and without changing it."""

    def setUp(self):
        super().setUp()
        self.seed()
        self.ledger = self.page("Ledger")
        self.dashboard = self.ledger.dashboard
        self.transactions = self.ledger.transactions
        flush()

    def click_first_period(self):
        chart = self.dashboard._chart
        chart.resize(600, 240)
        chart.grab()                                                       # paints, so the zones exist
        x0, x1 = chart._zones[0][0], chart._zones[0][1]
        QTest.mouseClick(chart, Qt.LeftButton, pos=QPoint(int((x0 + x1) / 2), 100))

    def click_first_category(self):
        from budgie.gui.pages.dashboard_page import _ClickableRow
        clickable = self.dashboard._top_list.findChildren(_ClickableRow)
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
        self.projects.apply(lambda s: s.with_categorizations({tim.id: Categorization(self.coffee.id)}), "Coffee")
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
        self.projects.apply(lambda s: s.with_categories([]), "Nothing")    # stales the pages that are not on screen
        self.ledger.drill_into_categories({("cat", self.food.id)})
        self.assertFalse(self.transactions.is_stale)

    def test_a_click_on_a_pie_slice_shows_that_slice_and_the_link_shows_the_category(self):
        by_text = {t.description: t for t in self.projects.state.transactions.values()}
        self.projects.apply(lambda s: s.with_categorizations({
            by_text["TIM HORTONS #1"].id: Categorization(self.coffee.id),      # a subcategory of Food
            by_text["IGA EXTRA"].id: Categorization(self.food.id)}), "Food")   # filed at Food itself
        flush()
        card = self.dashboard._pie_card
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
        self.projects.apply(lambda s: s.with_categorizations(everything), "All coffee")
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
        self.projects.apply(lambda s: s.with_transactions([extra]), "Add")   # an edit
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
class TestTheListIsDrawnInBatches(GuiCase):
    """A card costs a few milliseconds, so the list draws the first batch, and one more each time the user nears the end."""

    ROWS = 100

    def setUp(self):
        super().setUp()
        from budgie.gui.widgets.lazy import ReloadingPage
        ReloadingPage.lazy = True
        self.seed()
        account = self.account
        extra = [TransactionRecord(uuid4(), account.id, as_utc(datetime(2026, 2, 1 + i % 27)), Decimal(f"-{i + 1}"), f"SHOP {i:03d}")
                 for i in range(self.ROWS - 4)]
        self.projects.apply(lambda s: s.with_transactions(extra), "Many")
        self.ledger = self.page("Ledger")
        self.page_ = self.ledger.transactions
        self.window.resize(1200, 800)
        self.window.show()
        self.ledger.show_view("transactions")
        flush()

    def settle(self):
        for _ in range(4):
            flush()

    def test_only_the_first_batch_is_drawn_at_first(self):
        self.assertEqual(self.ROWS, len(self.page_._visible))
        self.assertGreaterEqual(len(self.page_._cards), self.page_._FIRST)
        self.assertLess(len(self.page_._cards), self.ROWS)

    def test_scrolling_to_the_end_draws_more_until_everything_is_there(self):
        bar = self.page_._scroll.verticalScrollBar()
        drawn = [len(self.page_._cards)]
        for _ in range(30):
            bar.setValue(bar.maximum())
            self.settle()
            drawn.append(len(self.page_._cards))
            if drawn[-1] == self.ROWS:
                break
        self.assertEqual(self.ROWS, drawn[-1])
        self.assertTrue(all(b >= a for a, b in zip(drawn, drawn[1:])))
        self.assertEqual(list(range(self.ROWS)), [card.index for card in self.page_._cards])      # in order, none twice
        self.assertEqual([e.id for e in self.page_._visible], [card.entry.id for card in self.page_._cards])

    def test_a_new_filter_starts_again_from_the_first_batch(self):
        bar = self.page_._scroll.verticalScrollBar()
        for _ in range(3):
            bar.setValue(bar.maximum())
            self.settle()
        self.assertGreater(len(self.page_._cards), self.page_._FIRST + self.page_._BATCH)
        self.page_._panel._search.setText("shop")
        self.settle()
        cards = self.page_._cards
        self.assertGreaterEqual(len(cards), self.page_._FIRST)
        self.assertLessEqual(len(cards), self.page_._FIRST + 2 * self.page_._BATCH)
        self.assertLess(len(cards), self.ROWS - 4)
        self.assertEqual(list(range(len(cards))), [card.index for card in cards])          # from the first row again

    def test_a_card_that_is_drawn_later_shows_that_it_is_selected(self):
        self.page_._selected_ids = {e.id for e in self.page_._visible}        # "Select All"
        self.page_._sync_selection_visuals()
        bar = self.page_._scroll.verticalScrollBar()
        for _ in range(30):
            bar.setValue(bar.maximum())
            self.settle()
            if len(self.page_._cards) == self.ROWS:
                break
        self.assertTrue(all(card.property("selected") == "true" for card in self.page_._cards))

    def test_a_list_that_is_too_short_to_scroll_still_fills_the_screen(self):
        self.window.resize(1200, 2400)                                          # more room than one batch fills
        self.settle()
        self.assertGreater(len(self.page_._cards), self.page_._FIRST)
