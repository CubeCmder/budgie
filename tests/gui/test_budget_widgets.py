"""The Budget card, its bars and its rows."""
from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from budgie.analysis.aggregate import Period
from budgie.analysis.entries import build_entries
from budgie.analysis.span import Span
from budgie.gui.logic.budget_card import BudgetRow, Order
from budgie.gui.logic.stat_changes import Tone
from budgie.ledger.goals import set_category_goal
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord
from budgie.ledger.records.categorization import Categorization, CategorizationSource
from budgie.ledger.records.goals import GoalUnit
from budgie.ledger.records.transaction import TransactionRecord
from budgie.utils.timeutil import as_utc
from tests.gui.test_budget_card import BudgetCase, MARCH, MID
from tests.gui.test_gui_smoke import HAVE_QT, GuiCase

pytestmark = pytest.mark.integration

if HAVE_QT:
    from PyQt5.QtGui import QColor
    from PyQt5.QtWidgets import QAction, QLabel

    from budgie.gui.app import BudgieApp
    from budgie.gui.widgets.budget_list import BudgetBar, BudgetList
    from budgie.gui.widgets.dashboard_charts import ClickableRow
    from budgie.gui.widgets.overview_card import CardContext, OverviewCard
    from budgie.gui.widgets.overview_cards import BudgetCard


def row_of(name="Food", used=0.5, household=0.5, pace=0.25, tone=Tone.GOOD):
    return BudgetRow(name, used, household, pace, "$250 left", "$250 of $500", frozenset({("cat", name)}), tone)


def rows_of(budget_list):
    """``(name, left, detail)`` of every row of a list, in order."""
    found = []
    for row in budget_list.findChildren(ClickableRow):
        name, left, detail = row.findChildren(QLabel)
        found.append((name.toolTip(), left.text(), detail.text()))
    return found


def checked(widget):
    return sorted(a.text() for a in widget.findChildren(QAction) if a.isChecked())


def pick(card, text):
    actions = [a for a in card.findChildren(QAction) if a.text() == text]
    assert len(actions) == 1, text
    actions[0].trigger()


class TestTheBar(GuiCase):
    """A bar 200 pixels wide: the track is the page colour, the spending is solid and the household lighter."""

    WIDTH = 200

    def setUp(self):
        super().setUp()
        self.color = BudgieApp.instance().palette.income
        self.bar = BudgetBar(self.color)
        self.addCleanup(self.bar.deleteLater)
        self.bar.resize(self.WIDTH, self.bar.height())

    def at(self, share):
        """The colour of the pixel at a share of the width, in the middle of the bar."""
        image = self.bar.grab().toImage()
        return QColor(image.pixel(int(self.WIDTH * share), image.height() // 2)).name().lower()

    def test_the_spending_is_solid_and_the_rest_is_the_track(self):
        self.bar.set_values(0.5, 0.5, None)
        self.assertEqual(self.color.lower(), self.at(0.25))
        self.assertEqual(BudgieApp.instance().palette.main_bg.lower(), self.at(0.75))

    def test_the_household_is_a_lighter_part_behind_the_spending(self):
        self.bar.set_values(0.3, 0.6, None)
        light = self.at(0.45)
        self.assertNotIn(light, (self.color.lower(), BudgieApp.instance().palette.main_bg.lower()))
        self.assertEqual(self.color.lower(), self.at(0.15))
        self.assertEqual(BudgieApp.instance().palette.main_bg.lower(), self.at(0.8))

    def test_a_line_stands_where_an_even_pace_would_be(self):
        self.bar.set_values(0.1, 0.1, 0.5)
        self.assertEqual(BudgieApp.instance().palette.text_primary.lower(), self.at(0.5))
        self.bar.set_values(0.1, 0.1, None)
        self.assertNotEqual(BudgieApp.instance().palette.text_primary.lower(), self.at(0.5))

    def test_a_bar_that_is_passed_stays_full(self):
        self.bar.set_values(1.4, 1.6, 0.5)
        self.assertEqual(self.color.lower(), self.at(0.97))

    def test_values_are_kept_between_nothing_and_everything(self):
        self.bar.set_values(-1, 3, 4)
        self.assertEqual((0.0, 1.0, 1.0), (self.bar._used, self.bar._household, self.bar._pace))


class TestTheList(GuiCase):
    def setUp(self):
        super().setUp()
        self.list = BudgetList()
        self.addCleanup(self.list.deleteLater)

    def test_every_row_has_a_name_what_is_left_and_the_figures(self):
        self.list.set_rows([row_of("Food"), row_of("Fun")])
        self.assertEqual([("Food", "$250 left", "$250 of $500"), ("Fun", "$250 left", "$250 of $500")],
                         rows_of(self.list))

    def test_the_rows_are_drawn_again_not_added_to(self):
        self.list.set_rows([row_of("Food"), row_of("Fun")])
        self.list.set_rows([row_of("Food")])
        self.assertEqual(1, len(rows_of(self.list)))

    def test_the_amount_left_takes_the_colour_of_the_tone(self):
        from budgie.gui.widgets.tone import tone_color
        self.list.set_rows([row_of(tone=Tone.WARN)])
        left = self.list.findChildren(ClickableRow)[0].findChildren(QLabel)[1]
        self.assertIn(tone_color(Tone.WARN), left.styleSheet())

    def test_each_bar_gets_the_values_of_its_row(self):
        self.list.set_rows([row_of(used=0.4, household=0.7, pace=0.2)])
        bar = self.list.findChildren(BudgetBar)[0]
        self.assertEqual((0.4, 0.7, 0.2), (bar._used, bar._household, bar._pace))

    def test_a_click_sends_the_filter_keys_of_the_row(self):
        got = []
        self.list.rowClicked.connect(got.append)
        self.list.set_rows([row_of("Food"), row_of("Fun")])
        self.list.findChildren(ClickableRow)[1].clicked.emit()
        self.assertEqual([frozenset({("cat", "Fun")})], got)


class TestTheCard(BudgetCase, GuiCase):
    def setUp(self):
        GuiCase.setUp(self)
        BudgetCase.setUp(self)
        self.card = BudgetCard()
        self.addCleanup(self.card.deleteLater)

    def context(self, as_of=MID, span=MARCH, state=True):
        everything = build_entries(self.state)
        return CardContext([], None, everything, span, (date(2026, 1, 2), date(2026, 3, 25)), as_of,
                           self.state if state else None, everything)

    def test_it_is_an_overview_card_of_the_whole_width(self):
        self.assertIsInstance(self.card, OverviewCard)
        self.assertEqual(2, self.card.columns)
        self.assertEqual("Budget", self.card._title_lbl.text())

    def test_it_lists_the_budgets_with_the_most_used_first(self):
        self.spend(100, self.food)
        self.spend(90, self.fun)
        self.goal(self.food, 500)
        self.goal(self.fun, 100)
        self.card.refresh(self.context())
        self.assertEqual([("Fun", "$10 left", "$90 of $100 · on pace for $174"),
                          ("Food", "$400 left", "$100 of $500")], rows_of(self.card._list))
        self.assertTrue(self.card._message.isHidden())

    def test_with_no_goal_it_says_where_to_set_one(self):
        self.card.refresh(self.context())
        self.assertFalse(self.card._message.isHidden())
        self.assertIn("goal on the Categories page", self.card._message.text())
        self.assertTrue(self.card._list.isHidden())

    def test_with_no_project_it_says_there_is_nothing_to_measure(self):
        self.card.refresh(self.context(state=False))
        self.assertIn("Nothing to measure", self.card._message.text())
        self.assertTrue(self.card._list.isHidden())

    def test_the_rows_come_back_when_a_goal_is_set_and_the_sentence_goes(self):
        self.card.refresh(self.context())
        self.goal(self.food, 500)
        self.card.refresh(self.context())
        self.assertTrue(self.card._message.isHidden())
        self.assertFalse(self.card._list.isHidden())
        self.assertEqual(1, len(rows_of(self.card._list)))

    def test_a_click_on_a_row_asks_for_the_transactions_of_its_category(self):
        self.goal(self.food, 500)
        self.card.refresh(self.context())
        asked = []
        self.card.showCategories.connect(asked.append)
        self.card._list.findChildren(ClickableRow)[0].clicked.emit()
        self.assertEqual([frozenset({("cat", self.food.id)})], asked)


class TestTheOptions(BudgetCase, GuiCase):
    def setUp(self):
        GuiCase.setUp(self)
        BudgetCase.setUp(self)
        self.spend(100, self.food)
        self.spend(90, self.fun)
        self.goal(self.food, 500)
        self.goal(self.fun, 100)
        everything = build_entries(self.state)
        self.context = CardContext([], None, everything, MARCH, None, MID, self.state, everything)
        self.card = BudgetCard()
        self.addCleanup(self.card.deleteLater)
        self.card.refresh(self.context)

    def names(self):
        return [name for name, _, _ in rows_of(self.card._list)]

    def test_the_most_used_first_is_checked_at_the_start(self):
        self.assertEqual(["Most used first"], checked(self.card))
        self.assertEqual(["Fun", "Food"], self.names())

    def test_picking_an_order_reorders_the_rows_at_once(self):
        pick(self.card, "By category")
        self.assertEqual(["By category"], checked(self.card))
        self.assertEqual(["Food", "Fun"], self.names())
        pick(self.card, "Most used first")
        self.assertEqual(["Fun", "Food"], self.names())

    def test_the_order_stays_when_the_set_changes(self):
        pick(self.card, "By category")
        self.card.refresh(self.context)
        self.assertEqual(["Food", "Fun"], self.names())
        self.assertEqual(Order.CATEGORY, self.card._order)


class TestOnThePage(GuiCase):
    """March: two Food lines (60 and 40) in the account, and a goal of 500 a month for Food."""

    def setUp(self):
        super().setUp()
        self.seed()
        extra = [TransactionRecord(uuid4(), self.account.id, as_utc(datetime(2026, 3, 10)), Decimal(amount), text)
                 for text, amount in (("ALPHA", "-60"), ("BETA", "-40"))]
        self.projects.apply(lambda s: s.with_transactions(extra).with_categorizations(
            {t.id: Categorization(self.food.id, CategorizationSource.MANUAL) for t in extra}), "Add data")
        self.projects.apply(set_category_goal(self.food.id, Decimal(500), GoalUnit.MONTH), "Goal")
        self.dash = self.page("Dashboard")
        self.card = next(c for c in self.dash._cards if isinstance(c, BudgetCard))

    def test_a_goal_that_is_set_shows_on_the_card_at_once(self):
        self.assertEqual(["Food"], [name for name, _, _ in rows_of(self.card._list)])

    def test_the_filters_narrow_the_spending_and_the_household_stays_beside_it(self):
        self.dash._panel._search.setText("ALPHA")
        (_, _, detail), = rows_of(self.card._list)
        self.assertIn("household", detail)
        self.assertTrue(detail.startswith("$60 of"))

    def test_a_goal_that_is_removed_takes_the_row_away(self):
        goal, = self.projects.state.goals.values()
        from budgie.ledger.goals import remove_goal
        self.projects.apply(remove_goal(goal.id), "Remove the goal")
        self.assertTrue(self.card._list.isHidden())
        self.assertIn("No budget yet", self.card._message.text())

    def test_the_card_sits_after_the_movers_in_the_default_layout(self):
        from budgie.gui.widgets.overview_cards import MoversCard
        kinds = [type(c) for c in self.dash._cards]
        self.assertEqual(kinds.index(MoversCard) + 1, kinds.index(BudgetCard))
