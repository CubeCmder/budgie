"""The cards of the Overview: one interface, and each card keeps its own options when the set changes."""
from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from budgie.analysis.aggregate import Period
from budgie.analysis.entries import CategoryView, build_entries
from budgie.analysis.span import Span
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord
from budgie.ledger.records.categorization import Categorization, CategorizationSource
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.state import LedgerState
from budgie.utils.timeutil import as_utc
from tests.gui.test_gui_smoke import HAVE_QT, GuiCase

pytestmark = pytest.mark.integration

if HAVE_QT:
    from PyQt5.QtCore import Qt
    from PyQt5.QtTest import QTest
    from PyQt5.QtWidgets import QAction, QLabel, QPushButton

    from budgie.gui.app import BudgieApp
    from budgie.gui.widgets.category_pie import CategoryPieCard
    from budgie.gui.widgets.dashboard_charts import ClickableRow
    from budgie.gui.widgets.overview_card import CardContext, OverviewCard
    from budgie.gui.widgets.overview_cards import (
        CashFlowCard, CompareCard, HealthCard, RecentCard, TopExpensesCard, build_cards)

NAMES = ["Rent", "Food", "Fuel", "Fun", "Gym", "Gifts", "Pets"]


def world():
    """Seven expense categories with one transaction each, on seven days of March 2026."""
    expense = CategoryRecord(uuid4(), "Expense", CategoryLevel.One)
    cats = [CategoryRecord(uuid4(), name, CategoryLevel.Two, expense.id) for name in NAMES]
    account = AccountRecord(uuid4(), "Main", AccountType.CHECKING)
    txns = [TransactionRecord(uuid4(), account.id, as_utc(datetime(2026, 3, 1 + i)), Decimal(-10 * (i + 1)), "X")
            for i in range(len(cats))]
    state = LedgerState().with_categories([expense, *cats]).with_accounts([account]).with_transactions(txns)
    state = state.with_categorizations(
        {t.id: Categorization(c.id, CategorizationSource.MANUAL) for t, c in zip(txns, cats)})
    return CardContext(build_entries(state), CategoryView(state))


def pick(card, text):
    """Choose an entry of the card's options menu."""
    actions = [a for a in card.findChildren(QAction) if a.text() == text]
    assert len(actions) == 1, text
    actions[0].trigger()


class TestTheInterface(GuiCase):
    def test_every_card_is_an_overview_card_and_draws_an_empty_set(self):
        cards = build_cards()
        for card in cards:
            self.assertIsInstance(card, OverviewCard)
            card.refresh(CardContext([], None))                 # nothing open: nothing to draw, nothing to fail
            card.refresh(world())
            card.deleteLater()

    def test_a_card_that_does_not_draw_says_so(self):
        class Bare(OverviewCard):
            pass

        card = Bare("Bare")
        self.addCleanup(card.deleteLater)
        with self.assertRaises(NotImplementedError):
            card.refresh(CardContext([], None))

    def test_the_overview_shows_these_cards_in_this_order(self):
        self.seed()
        shown = self.window._pages["Dashboard"]._cards
        self.assertEqual([CompareCard, CashFlowCard, CategoryPieCard, TopExpensesCard, RecentCard, HealthCard],
                         [type(c) for c in shown])

    def test_the_cards_sit_in_the_grid_where_they_always_did(self):
        self.seed()
        page = self.window._pages["Dashboard"]
        got = [page._grid.getItemPosition(page._grid.indexOf(card)) for card in page._cards]
        # row, column, row span, column span: the comparison, the chart and the pie take the width, the ranking and the
        # recent list share a row
        self.assertEqual([(0, 0, 1, 2), (1, 0, 1, 2), (2, 0, 1, 2), (3, 0, 1, 1), (3, 1, 1, 1), (4, 0, 1, 2)], got)

    def test_an_options_menu_checks_the_current_choice_and_one_choice_at_a_time(self):
        card = CashFlowCard()
        self.addCleanup(card.deleteLater)

        def checked():
            return sorted(a.text() for a in card.findChildren(QAction) if a.isChecked())

        self.assertEqual(["Monthly"], checked())
        pick(card, "Daily")
        self.assertEqual(["Daily"], checked())
        pick(card, "Weekly")
        self.assertEqual(["Weekly"], checked())


class TestCashFlow(GuiCase):
    def setUp(self):
        super().setUp()
        self.card = CashFlowCard()
        self.addCleanup(self.card.deleteLater)

    def test_a_period_choice_stays_when_the_set_changes(self):
        self.card.refresh(world())
        self.assertEqual([(date(2026, 3, 1), date(2026, 3, 31))], self.card._bounds)      # monthly, to begin with
        pick(self.card, "Daily")
        self.card.refresh(world())
        self.assertEqual(7, len(self.card._bounds))              # one group for each of the seven days
        self.assertEqual((date(2026, 3, 1), date(2026, 3, 1)), self.card._bounds[0])

    def test_a_click_on_a_period_asks_for_its_days(self):
        self.card.refresh(world())
        got = []
        self.card.showPeriod.connect(lambda first, last: got.append((first, last)))
        pick(self.card, "Weekly")
        self.card._chart.periodClicked.emit(0)
        self.assertEqual([(date(2026, 2, 23), date(2026, 3, 1))], got)

    def test_a_click_outside_the_periods_asks_for_nothing(self):
        self.card.refresh(world())
        got = []
        self.card.showPeriod.connect(lambda *days: got.append(days))
        self.card._chart.periodClicked.emit(99)
        self.card._chart.periodClicked.emit(-1)                  # not the last period, as a list index would read it
        self.assertEqual([], got)


class TestTopExpenses(GuiCase):
    def setUp(self):
        super().setUp()
        self.card = TopExpensesCard()
        self.addCleanup(self.card.deleteLater)

    def rows(self):
        return self.card._list.findChildren(ClickableRow)

    def test_it_shows_five_and_the_choice_of_more_stays_when_the_set_changes(self):
        self.card.refresh(world())
        self.assertEqual(5, len(self.rows()))
        pick(self.card, "Top 8")
        self.assertEqual(7, len(self.rows()))                    # all there are
        self.card.refresh(world())
        self.assertEqual(7, len(self.rows()))

    def test_it_shows_nothing_while_no_project_is_open(self):
        self.card.refresh(CardContext([], None))
        self.assertEqual(0, len(self.rows()))

    def test_a_click_on_a_row_asks_for_its_category(self):
        self.card.refresh(world())
        got = []
        self.card.showCategories.connect(got.append)
        QTest.mouseClick(self.rows()[0], Qt.LeftButton)
        self.assertEqual(1, len(got))


class TestRecent(GuiCase):
    def setUp(self):
        super().setUp()
        self.card = RecentCard()
        self.addCleanup(self.card.deleteLater)

    def test_it_lists_the_five_latest_and_the_link_asks_for_all(self):
        self.card.refresh(world())
        shown = sorted(label.text() for label in self.card._list.findChildren(QLabel) if label.text().startswith("-$"))
        self.assertEqual(["-$30.00", "-$40.00", "-$50.00", "-$60.00", "-$70.00"], shown)      # days 3 to 7
        got = []
        self.card.showAll.connect(lambda: got.append(True))
        link = next(b for b in self.card.findChildren(QPushButton) if b.text().startswith("View all"))
        link.click()
        self.assertEqual([True], got)


class TestHealth(GuiCase):
    def test_it_draws_the_set(self):
        card = HealthCard()
        self.addCleanup(card.deleteLater)
        card.refresh(world())
        self.assertEqual("7 · 100%", card._bars._counts["manual"].text())
        card.refresh(CardContext([], None))
        self.assertEqual("0 · 0%", card._bars._counts["manual"].text())


def two_months():
    """Income and an expense in February and in March 2026: 1000 and 200, then 1100 and 150."""
    income = CategoryRecord(uuid4(), "Income", CategoryLevel.One)
    pay = CategoryRecord(uuid4(), "Pay", CategoryLevel.Two, income.id)
    expense = CategoryRecord(uuid4(), "Expense", CategoryLevel.One)
    food = CategoryRecord(uuid4(), "Food", CategoryLevel.Two, expense.id)
    account = AccountRecord(uuid4(), "Main", AccountType.CHECKING)
    lines = [(2, 5, "1000", pay), (2, 10, "-200", food), (3, 5, "1100", pay), (3, 10, "-150", food)]
    txns = [TransactionRecord(uuid4(), account.id, as_utc(datetime(2026, m, day)), Decimal(amount), "X")
            for m, day, amount, _ in lines]
    state = (LedgerState().with_categories([income, pay, expense, food]).with_accounts([account])
             .with_transactions(txns))
    state = state.with_categorizations(
        {t.id: Categorization(line[3].id, CategorizationSource.MANUAL) for t, line in zip(txns, lines)})
    return state


def compare_context(span, as_of, data=(date(2026, 2, 5), date(2026, 3, 10)), dated=False, state=None):
    """What the page hands the comparison: the entries cut by the dates, or not, for ``dated``."""
    state = state or two_months()
    entries = build_entries(state)
    shown = [e for e in entries if span is not None and span.contains(e.txn.date.date())]
    return CardContext(shown, CategoryView(state), entries if not dated else shown, span, data, as_of)


MARCH_SPAN = Span.of(Period.MONTH, date(2026, 3, 15))


class TestCompare(GuiCase):
    def setUp(self):
        super().setUp()
        self.card = CompareCard()
        self.addCleanup(self.card.deleteLater)

    def tiles(self):
        return [(t._name.text(), t._now.text(), t._change.text(), t._before.text()) for t in self.card._tiles]

    def test_it_sets_the_month_against_the_month_before(self):
        self.card.refresh(compare_context(MARCH_SPAN, date(2026, 4, 2)))
        self.assertEqual([("INCOME", "$1,100", "▲ +$100 · +10%", "was $1,000"),
                          ("EXPENSES", "$150", "▼ -$50 · -25%", "was $200"),
                          ("NET", "+$950", "▲ +$150 · +19%", "was +$800")], self.tiles())
        self.assertEqual("Compared with February 2026", self.card._title_lbl.text())
        self.assertFalse(self.card._strip.isHidden())
        self.assertTrue(self.card._message.isHidden())

    def test_it_uses_the_entries_with_no_date_cut_for_the_month_before(self):
        # The entries of the card are the month alone; the month before is not in them, but it is in ``undated``.
        context = compare_context(MARCH_SPAN, date(2026, 4, 2))
        self.assertTrue(all(e.txn.date.month == 3 for e in context.entries))
        self.card.refresh(context)
        self.assertEqual("was $1,000", self.tiles()[0][3])

    def test_a_month_that_is_not_over_is_set_against_the_same_days_of_the_month_before(self):
        self.card.refresh(compare_context(MARCH_SPAN, date(2026, 3, 7)))               # 7 days: the 10th is not counted
        self.assertEqual("Compared with the first 7 days of February 2026", self.card._title_lbl.text())
        self.assertEqual(("$1,100", "was $1,000"), self.tiles()[0][1::2])
        self.assertEqual(("$0", "was $0"), self.tiles()[1][1::2])

    def test_the_change_is_green_when_it_is_good_news_and_coral_when_it_is_not(self):
        p = BudgieApp.instance().palette
        self.card.refresh(compare_context(MARCH_SPAN, date(2026, 4, 2)))
        income, expenses, _ = self.card._tiles
        self.assertIn(p.income, income._change.styleSheet())                          # more income
        self.assertIn(p.income, expenses._change.styleSheet())                        # less spending
        state = two_months()
        spend = TransactionRecord(uuid4(), next(iter(state.accounts)), as_utc(datetime(2026, 3, 12)), Decimal(-900), "X")
        self.card.refresh(compare_context(MARCH_SPAN, date(2026, 4, 2), state=state.with_transactions([spend])))
        self.assertIn(p.expense, expenses._change.styleSheet())                       # more spending

    def test_a_figure_that_did_not_move_is_muted(self):
        p = BudgieApp.instance().palette
        state = two_months()
        account = next(iter(state.accounts))
        flat = LedgerState().with_accounts(list(state.accounts.values())).with_transactions(
            [TransactionRecord(uuid4(), account, as_utc(datetime(2026, m, 5)), Decimal(1000), "X") for m in (2, 3)])
        self.card.refresh(compare_context(MARCH_SPAN, date(2026, 4, 2), state=flat))
        self.assertEqual(("INCOME", "$1,000", "no change", "was $1,000"), self.tiles()[0])
        self.assertIn(p.text_muted, self.card._tiles[0]._change.styleSheet())

    def test_the_whole_data_says_to_pick_a_period_and_shows_no_figures(self):
        everything = Span.between(date(2026, 2, 5), date(2026, 3, 10))
        self.card.refresh(compare_context(everything, date(2026, 4, 2)))
        self.assertIn("Pick a week, month, quarter or year", self.card._message.text())
        self.assertFalse(self.card._message.isHidden())
        self.assertTrue(self.card._strip.isHidden())
        self.assertEqual("Compared with before", self.card._title_lbl.text())

    def test_a_period_with_nothing_before_it_says_where_the_ledger_starts(self):
        february = Span.of(Period.MONTH, date(2026, 2, 10))
        self.card.refresh(compare_context(february, date(2026, 4, 2), data=(date(2026, 2, 5), date(2026, 3, 10))))
        self.assertIn("The ledger starts on February 5, 2026", self.card._message.text())

    def test_no_data_says_so_and_the_figures_come_back_with_data(self):
        self.card.refresh(CardContext([], None))
        self.assertIn("no transactions", self.card._message.text())
        self.assertTrue(self.card._strip.isHidden())
        self.card.refresh(compare_context(MARCH_SPAN, date(2026, 4, 2)))
        self.assertTrue(self.card._message.isHidden())
        self.assertFalse(self.card._strip.isHidden())


class TestCompareOnThePage(GuiCase):
    """The page gives the card the entries with no date cut, the span of the date filter and today."""

    def setUp(self):
        super().setUp()
        self.seed()
        extra = [TransactionRecord(uuid4(), self.account.id, as_utc(datetime(2026, m, 10)), Decimal(amount), "X")
                 for m, amount in ((2, "100"), (3, "300"))]
        self.projects.apply(lambda s: s.with_transactions(extra), "Add data")
        self.page_ = self.page("Dashboard")
        self.card = next(c for c in self.page_._cards if isinstance(c, CompareCard))

    def test_all_the_data_is_asked_to_pick_a_period(self):
        self.assertIn("Pick a week, month, quarter or year", self.card._message.text())

    def test_a_month_is_set_against_the_month_before_whatever_the_dates_cut(self):
        from budgie.gui.logic.period_choice import Choice
        self.page_._panel._period._chips[Choice.MONTH].click()                         # March 2026: the latest month
        self.assertEqual("Compared with February 2026", self.card._title_lbl.text())
        income = self.card._tiles[0]
        self.assertEqual(("$300", "was $100"), (income._now.text(), income._before.text()))

    def test_a_filter_that_is_not_a_date_narrows_both_months(self):
        from budgie.gui.logic.period_choice import Choice
        self.page_._panel._period._chips[Choice.MONTH].click()
        self.page_._panel._search.setText("no such text")
        self.page_._panel.changed.emit()
        self.assertEqual(("$0", "was $0"), (self.card._tiles[0]._now.text(), self.card._tiles[0]._before.text()))
