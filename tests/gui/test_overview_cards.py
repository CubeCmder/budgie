"""The cards of the Overview: one interface, and each card keeps its own options when the set changes."""
from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from budgie.analysis.entries import CategoryView, build_entries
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

    from budgie.gui.logic.card_registry import CARDS, DEFAULT_ORDER, CardGroup, CardInfo
    from budgie.gui.widgets.category_pie import CategoryPieCard
    from budgie.gui.widgets.dashboard_charts import ClickableRow
    from budgie.gui.widgets.overview_card import CardContext, OverviewCard
    from budgie.gui.widgets.overview_cards import (
        CARD_TYPES, BudgetCard, CashFlowCard, HealthCard, MoversCard, RecentCard, StreamsCard, TopExpensesCard, build_cards)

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
            info = CardInfo("bare", "Bare", "A card that draws nothing.", CardGroup.UPKEEP, 1)

        card = Bare("Bare")
        self.addCleanup(card.deleteLater)
        with self.assertRaises(NotImplementedError):
            card.refresh(CardContext([], None))

    def test_every_card_is_in_the_registry_and_every_entry_of_it_is_a_card(self):
        # a card with no entry has no id to be kept by; an entry with no card is a gallery line that shows nothing
        self.assertEqual(set(DEFAULT_ORDER), set(CARD_TYPES))
        for card_id, cls in CARD_TYPES.items():
            self.assertEqual(card_id, cls.info.id)

    def test_a_card_takes_its_title_and_width_from_the_registry(self):
        for info in CARDS:
            card = CARD_TYPES[info.id]()
            self.addCleanup(card.deleteLater)
            self.assertEqual(info.columns, card.columns, info.id)
            if info.id not in ("category_breakdown", "category_streams"):    # the cards whose heading follows what they show
                self.assertEqual(info.title, card._title_lbl.text(), info.id)

    def test_a_card_can_start_with_a_heading_of_its_own(self):
        card = CategoryPieCard()
        self.addCleanup(card.deleteLater)
        self.assertEqual("Expense breakdown", card._title_lbl.text())

    def test_the_cards_are_made_in_the_order_of_the_ids_given(self):
        cards = build_cards(["recent_transactions", "cash_flow"])
        for card in cards:
            self.addCleanup(card.deleteLater)
        self.assertEqual([RecentCard, CashFlowCard], [type(c) for c in cards])

    def test_an_id_that_no_card_has_and_an_id_seen_twice_are_skipped(self):
        cards = build_cards(["cash_flow", "gone_in_a_later_version", "cash_flow", "recent_transactions"])
        for card in cards:
            self.addCleanup(card.deleteLater)
        self.assertEqual([CashFlowCard, RecentCard], [type(c) for c in cards])

    def test_no_ids_make_no_cards(self):
        self.assertEqual([], build_cards([]))

    def test_the_overview_shows_these_cards_in_this_order(self):
        self.seed()
        shown = self.window._pages["Dashboard"]._cards
        self.assertEqual([CashFlowCard, CategoryPieCard, StreamsCard, MoversCard, BudgetCard, TopExpensesCard, RecentCard,
                          HealthCard], [type(c) for c in shown])

    def test_the_cards_sit_in_the_grid_where_they_always_did(self):
        self.seed()
        page = self.window._pages["Dashboard"]
        got = [page._grid.getItemPosition(page._grid.indexOf(card)) for card in page._cards]
        # row, column, row span, column span: the chart, the pie, the streams, the movers and the budget take the width,
        # the ranking and the recent list share a row
        self.assertEqual([(0, 0, 1, 2), (1, 0, 1, 2), (2, 0, 1, 2), (3, 0, 1, 2), (4, 0, 1, 2), (5, 0, 1, 1),
                          (5, 1, 1, 1), (6, 0, 1, 2)], got)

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
