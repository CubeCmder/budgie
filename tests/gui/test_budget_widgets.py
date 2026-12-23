"""The Budget card, its bars and its rows."""
from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from budgie.analysis.aggregate import Period
from budgie.analysis.entries import build_entries
from budgie.analysis.span import Span
from budgie.gui.logic.budget_card import BudgetRow, Count, Order, Tick
from budgie.gui.logic.stat_changes import Tone
from budgie.ledger.goals import set_category_goal
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord
from budgie.ledger.records.categorization import Categorization, CategorizationSource
from budgie.ledger.records.goals import GoalUnit
from budgie.ledger.records.transaction import TransactionRecord
from budgie.utils.timeutil import as_utc
from tests.gui.test_budget_card import AFTER, BudgetCase, DATA, FREE, MARCH, MID
from tests.gui.test_gui_smoke import HAVE_QT, GuiCase

pytestmark = pytest.mark.integration

if HAVE_QT:
    from PyQt5.QtCore import QDate, QEvent, QPoint, Qt
    from PyQt5.QtGui import QColor, QHelpEvent, QMouseEvent
    from PyQt5.QtTest import QTest
    from PyQt5.QtWidgets import QAction, QApplication, QFrame, QLabel, QToolButton, QToolTip

    from budgie.gui.app import BudgieApp
    from budgie.gui.widgets.budget_list import BudgetBar, BudgetList, TickStrip
    from budgie.gui.widgets.dashboard_charts import ClickableRow
    from budgie.gui.widgets.overview_card import CardContext, OverviewCard
    from budgie.gui.widgets.overview_cards import BudgetCard


def row_of(name="Food", used=0.5, household=0.5, pace=0.25, tone=Tone.GOOD, children=(), note="",
           note_tone=Tone.NEUTRAL, total=False):
    return BudgetRow(name, used, household, pace, "$250 left", "$250 of $500", frozenset({("cat", name)}), tone, name,
                     tuple(children), note, note_tone, total)


def rows_of(budget_list):
    """``(name, left, detail)`` of every row drawn in a list, in order (the detail of a count is in the tip of ``left``)."""
    found = []
    for row in budget_list.findChildren(ClickableRow):
        name, left, detail = (row.findChild(QLabel, label) for label in ("name", "left", "detail"))
        found.append((name.toolTip(), left.text(), left.toolTip() if detail is None else detail.text()))   # a count has no label
    return found


def chevrons(budget_list):
    """The buttons that open a row, in order."""
    return budget_list.findChildren(QToolButton, "chevron")


def note_of(budget_list, index):
    """The note of the row at ``index`` (the text under it that says what is wrong inside), or ``None``."""
    note = budget_list.findChildren(ClickableRow)[index].findChild(QLabel, "note")
    return None if note is None else note.text()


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

    def test_a_long_name_is_cut_and_the_tooltip_keeps_it_whole(self):
        self.list.set_rows([row_of("A" * 80)])
        name = self.list.findChild(QLabel, "name")
        self.assertTrue(name.text().endswith("…"))
        self.assertEqual("A" * 80, name.toolTip())


class TestOpeningRows(GuiCase):
    """Food holds Coffee, and Fun holds nothing."""

    def setUp(self):
        super().setUp()
        self.list = BudgetList()
        self.addCleanup(self.list.deleteLater)
        self.rows = [row_of("Food", children=[row_of("Coffee"), row_of("Games")]), row_of("Fun")]
        self.list.set_rows(self.rows)

    def names(self):
        return [name for name, _, _ in rows_of(self.list)]

    def test_only_a_row_with_rows_inside_has_a_chevron(self):
        self.assertEqual(1, len(chevrons(self.list)))
        self.assertTrue(self.list.findChildren(ClickableRow)[0].isAncestorOf(chevrons(self.list)[0]))

    def test_the_rows_start_closed(self):
        self.assertEqual(["Food", "Fun"], self.names())

    def test_the_chevron_opens_the_rows_under_their_row_and_closes_them_again(self):
        chevrons(self.list)[0].click()
        self.assertEqual(["Food", "Coffee", "Games", "Fun"], self.names())
        chevrons(self.list)[0].click()
        self.assertEqual(["Food", "Fun"], self.names())

    def test_the_tip_of_the_chevron_follows_the_state(self):
        self.assertEqual("Show the budgets inside", chevrons(self.list)[0].toolTip())
        chevrons(self.list)[0].click()
        self.assertEqual("Hide the budgets inside", chevrons(self.list)[0].toolTip())

    def test_the_chevron_points_down_while_the_row_is_open(self):
        app = BudgieApp.instance()

        def picture(name):
            return app.icons.tinted(name, app.palette.text_muted).pixmap(10, 10).toImage()

        def shown():
            return chevrons(self.list)[0].icon().pixmap(10, 10).toImage()

        self.assertNotEqual(picture("chevron_right"), picture("chevron_down"))
        self.assertEqual(picture("chevron_right"), shown())
        chevrons(self.list)[0].click()
        self.assertEqual(picture("chevron_down"), shown())

    def test_a_row_stays_open_when_new_rows_come(self):
        chevrons(self.list)[0].click()
        self.list.set_rows([row_of("Food", children=[row_of("Coffee")]), row_of("Fun")])
        self.assertEqual(["Food", "Coffee", "Fun"], self.names())

    def test_a_row_is_opened_by_its_category_not_by_its_place(self):
        chevrons(self.list)[0].click()
        self.list.set_rows([row_of("Fun"), self.rows[0]])
        self.assertEqual(["Fun", "Food", "Coffee", "Games"], self.names())

    def test_a_click_on_the_chevron_opens_the_row_and_does_not_show_transactions(self):
        shown = []
        self.list.rowClicked.connect(shown.append)
        QTest.mouseClick(chevrons(self.list)[0], Qt.LeftButton)
        self.assertEqual([], shown)
        self.assertEqual(["Food", "Coffee", "Games", "Fun"], self.names())

    def test_a_click_on_the_name_shows_the_transactions_and_does_not_open_the_row(self):
        shown = []
        self.list.rowClicked.connect(shown.append)
        QTest.mouseClick(self.list.findChildren(QLabel, "name")[0], Qt.LeftButton)
        self.assertEqual([frozenset({("cat", "Food")})], shown)
        self.assertEqual(["Food", "Fun"], self.names())

    def test_a_row_inside_steps_in_and_the_bars_still_start_together(self):
        chevrons(self.list)[0].click()
        self.list.resize(700, 400)
        self.list.grab()                                            # lays the rows out

        def at(widget):
            return widget.mapTo(self.list, QPoint(0, 0)).x()

        names = self.list.findChildren(QLabel, "name")
        self.assertEqual(18, at(names[1]) - at(names[0]))
        self.assertEqual(at(names[0]), at(names[3]))                # Fun has no chevron and still lines up with Food
        self.assertEqual(1, len({at(bar) for bar in self.list.findChildren(BudgetBar)}))

    def test_the_figures_start_under_the_name(self):
        chevrons(self.list)[0].click()
        self.list.resize(700, 400)
        self.list.grab()
        for name, detail in zip(self.list.findChildren(QLabel, "name"), self.list.findChildren(QLabel, "detail")):
            self.assertEqual(name.mapTo(self.list, QPoint(0, 0)).x(), detail.mapTo(self.list, QPoint(0, 0)).x())

    def test_the_note_of_a_closed_row_says_what_is_wrong_inside(self):
        self.list.set_rows([row_of("Food", note="Coffee over", note_tone=Tone.BAD, children=[row_of("Coffee")])])
        self.assertEqual("Coffee over", note_of(self.list, 0))

    def test_the_note_goes_while_the_row_is_open(self):
        self.list.set_rows([row_of("Food", note="Coffee over", note_tone=Tone.BAD, children=[row_of("Coffee")])])
        chevrons(self.list)[0].click()
        self.assertIsNone(note_of(self.list, 0))
        chevrons(self.list)[0].click()
        self.assertEqual("Coffee over", note_of(self.list, 0))

    def test_the_note_takes_the_colour_of_its_tone(self):
        from budgie.gui.widgets.tone import tone_color
        self.list.set_rows([row_of("Food", note="Coffee over", note_tone=Tone.BAD, children=[row_of("Coffee")])])
        self.assertIn(tone_color(Tone.BAD), self.list.findChild(QLabel, "note").styleSheet())

    def test_a_row_with_nothing_wrong_has_no_note(self):
        self.assertIsNone(note_of(self.list, 0))


class TestTheTotalRow(GuiCase):
    def setUp(self):
        super().setUp()
        self.list = BudgetList()
        self.addCleanup(self.list.deleteLater)

    def rules(self):
        return [f for f in self.list.findChildren(QFrame) if type(f) is QFrame and f.maximumHeight() == 1]

    def test_a_total_has_a_rule_under_it(self):
        self.list.set_rows([row_of("All expenses", total=True), row_of("Food")])
        self.assertEqual(1, len(self.rules()))
        self.assertEqual(["All expenses", "Food"], [name for name, _, _ in rows_of(self.list)])

    def test_without_a_total_there_is_no_rule(self):
        self.list.set_rows([row_of("Food"), row_of("Fun")])
        self.assertEqual([], self.rules())

    def test_the_rule_comes_between_the_total_and_the_rest(self):
        self.list.set_rows([row_of("All expenses", total=True), row_of("Food")])
        layout = self.list.layout()
        kinds = [type(layout.itemAt(i).widget()).__name__ for i in range(layout.count()) if layout.itemAt(i).widget()]
        self.assertEqual(["ClickableRow", "QFrame", "ClickableRow"], kinds)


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

    def test_a_goal_below_a_budget_is_a_row_that_the_chevron_opens(self):
        self.goal(self.food, 500)
        self.goal(self.coffee, 50)
        self.card.refresh(self.context())
        self.assertEqual(["Food"], [name for name, _, _ in rows_of(self.card._list)])
        chevrons(self.card._list)[0].click()
        self.assertEqual(["Food", "Coffee"], [name for name, _, _ in rows_of(self.card._list)])

    def test_a_row_that_is_open_stays_open_when_the_card_measures_again(self):
        self.goal(self.food, 500)
        self.goal(self.coffee, 50)
        self.card.refresh(self.context())
        chevrons(self.card._list)[0].click()
        self.card.refresh(self.context(as_of=date(2026, 3, 20)))
        self.assertEqual(["Food", "Coffee"], [name for name, _, _ in rows_of(self.card._list)])

    def test_a_closed_row_says_what_is_wrong_inside(self):
        self.spend(110, self.coffee)
        self.goal(self.food, 500)
        self.goal(self.coffee, 60)
        self.card.refresh(self.context())
        self.assertEqual("Coffee over", note_of(self.card._list, 0))

    def test_a_total_comes_first_with_the_budgets_it_holds_after_it(self):
        self.goal(self.expense, 2000)
        self.goal(self.food, 500)
        self.card.refresh(self.context())
        self.assertEqual(["All expenses", "Food"], [name for name, _, _ in rows_of(self.card._list)])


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
        self.assertEqual(["Most used first", "Total against the budget"], checked(self.card))
        self.assertEqual(["Fun", "Food"], self.names())

    def test_picking_an_order_reorders_the_rows_at_once(self):
        pick(self.card, "By category")
        self.assertEqual(["By category", "Total against the budget"], checked(self.card))
        self.assertEqual(["Food", "Fun"], self.names())
        pick(self.card, "Most used first")
        self.assertEqual(["Fun", "Food"], self.names())

    def test_the_order_holds_inside_an_open_row_too(self):
        self.spend(380, self.groceries)
        self.spend(10, self.coffee)
        self.goal(self.groceries, 400)                              # inside the Food goal of the setup
        self.goal(self.coffee, 100)
        everything = build_entries(self.state)
        self.context = CardContext([], None, everything, MARCH, None, MID, self.state, everything)
        self.card.refresh(self.context)
        chevrons(self.card._list)[0].click()
        inside = ["Groceries", "Coffee"]
        self.assertEqual(inside, [n for n in self.names() if n in inside])
        pick(self.card, "By category")
        self.assertEqual(inside[::-1], [n for n in self.names() if n in inside])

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
        self.projects.apply(lambda s: s.with_(*extra).with_(
            *[Categorization(self.food.id, CategorizationSource.MANUAL).for_transaction(t.id) for t in extra]), "Add data")
        self.projects.apply(set_category_goal(self.food.id, Decimal(500), GoalUnit.MONTH), "Goal")
        self.dash = self.page("Dashboard")
        self.card = next(c for c in self.dash._cards if isinstance(c, BudgetCard))
        self.dash._panel._date_from.setDate(QDate(2026, 3, 1))              # budgets are followed over a whole month
        self.dash._panel._date_to.setDate(QDate(2026, 3, 31))

    def test_a_goal_that_is_set_shows_on_the_card_at_once(self):
        self.assertEqual(["Food"], [name for name, _, _ in rows_of(self.card._list)])

    def test_the_filters_narrow_the_spending_and_the_household_stays_beside_it(self):
        self.dash._panel._search.setText("ALPHA")
        (_, _, detail), = rows_of(self.card._list)
        self.assertIn("household", detail)
        self.assertTrue(detail.startswith("$60 of"))

    def test_a_goal_that_is_removed_takes_the_row_away(self):
        goal, = self.projects.state.category_goals.values()
        from budgie.ledger.goals import remove_goal
        self.projects.apply(remove_goal(goal.id), "Remove the goal")
        self.assertTrue(self.card._list.isHidden())
        self.assertIn("No expense budget yet", self.card._message.text())

    def test_a_row_stays_open_when_the_filters_change(self):
        self.projects.apply(set_category_goal(self.coffee.id, Decimal(50), GoalUnit.MONTH), "Goal under Food")
        chevrons(self.card._list)[0].click()
        self.assertEqual(["Food", "Coffee"], [name for name, _, _ in rows_of(self.card._list)])
        self.dash._panel._search.setText("ALPHA")
        self.assertEqual(["Food", "Coffee"], [name for name, _, _ in rows_of(self.card._list)])

    def test_a_range_with_no_whole_month_says_so(self):
        self.dash._panel._date_to.setDate(QDate(2026, 3, 20))
        self.assertTrue(self.card._list.isHidden())
        self.assertIn("No budget has a complete period", self.card._message.text())
        self.dash._panel._date_to.setDate(QDate(2026, 3, 31))
        self.assertFalse(self.card._list.isHidden())
        self.assertEqual(["Food"], [name for name, _, _ in rows_of(self.card._list)])

    def test_a_free_range_counts_the_months_it_holds(self):
        later = [TransactionRecord(uuid4(), self.account.id, as_utc(datetime(2026, m, 5)), Decimal("-1"), "X")
                 for m in (1, 5)]                               # the data now runs from January to May
        self.projects.apply(lambda s: s.with_(*later), "Cover the months")
        self.dash._panel._date_from.setDate(QDate(2026, 2, 1))
        self.dash._panel._date_to.setDate(QDate(2026, 4, 30))
        (_, left, detail), = rows_of(self.card._list)
        self.assertEqual(("All met", "3 of 3 months within budget"), (left, detail))
        self.assertEqual(3, len(self.card._list.findChildren(TickStrip)[0].ticks))
        self.assertFalse(self.card._left_out.isVisible())

    def test_a_yearly_goal_says_the_year_it_counts(self):
        (_, _, monthly), = rows_of(self.card._list)
        self.assertEqual("$100 of $500", monthly)
        self.projects.apply(set_category_goal(self.food.id, Decimal(6000), GoalUnit.YEAR), "Yearly goal")
        (_, _, yearly), = rows_of(self.card._list)
        self.assertEqual("$100 of $6,000 \u00b7 2026 to Mar 31", yearly)           # March is over: the count ends with it

    def test_the_card_sits_after_the_movers_in_the_default_layout(self):
        from budgie.gui.widgets.overview_cards import MoversCard
        kinds = [type(c) for c in self.dash._cards]
        self.assertEqual(kinds.index(MoversCard) + 1, kinds.index(BudgetCard))


class TestTheTickStrip(GuiCase):
    """Four ticks in a strip 200 pixels wide, 50 for each: kept, missed, kept, kept."""

    WIDTH = 200
    TICKS = (Tick(True, "A"), Tick(False, "B"), Tick(True, "C"), Tick(True, "D"))

    def setUp(self):
        super().setUp()
        self.strip = TickStrip(self.TICKS)
        self.addCleanup(self.strip.deleteLater)
        self.strip.resize(self.WIDTH, self.strip.height())
        self.palette = BudgieApp.instance().palette

    def at(self, x, y=None):
        image = self.strip.grab().toImage()
        return QColor(image.pixel(x, image.height() // 2 if y is None else y)).name().lower()

    def point(self, x, y=5):
        """Tell the strip that the pointer moved to ``x`` (the event, as a tracked move with no button down)."""
        QApplication.sendEvent(self.strip, QMouseEvent(QEvent.MouseMove, QPoint(x, y), Qt.NoButton, Qt.NoButton, Qt.NoModifier))

    def test_a_kept_period_is_green_and_a_missed_one_coral(self):
        from budgie.gui.widgets.tone import tone_color
        self.assertEqual((tone_color(Tone.GOOD).lower(), tone_color(Tone.BAD).lower(), tone_color(Tone.GOOD).lower()),
                         (self.at(25), self.at(75), self.at(125)))

    def test_there_is_a_gap_between_two_ticks(self):
        self.assertEqual(self.palette.main_bg.lower(), self.at(99))

    def test_a_strip_with_no_ticks_is_only_the_track(self):
        empty = TickStrip(())
        self.addCleanup(empty.deleteLater)
        empty.resize(self.WIDTH, empty.height())
        image = empty.grab().toImage()
        self.assertEqual(self.palette.main_bg.lower(), QColor(image.pixel(100, image.height() // 2)).name().lower())
        self.assertIsNone(empty.tick_at(100))

    def test_the_tick_under_a_position_is_the_one_whose_room_holds_it(self):
        self.assertEqual(["A", "B", "C", "D"], [self.strip.tick_at(x).tip for x in (0, 60, 100, 199)])
        self.assertIsNone(self.strip.tick_at(-1))
        self.assertIsNone(self.strip.tick_at(self.WIDTH))

    def test_pointing_at_a_tick_says_its_period(self):
        spot = QPoint(75, 5)
        QApplication.sendEvent(self.strip, QHelpEvent(QEvent.ToolTip, spot, self.strip.mapToGlobal(spot)))
        self.assertEqual("B", QToolTip.text())
        QToolTip.hideText()

    def test_the_ticks_are_kept_in_order(self):
        self.assertEqual(self.TICKS, self.strip.ticks)

    def test_the_tick_under_the_pointer_grows_to_the_height_of_the_strip(self):
        from budgie.gui.widgets.tone import tone_color
        bad, beside = tone_color(Tone.BAD).lower(), self.at(25, 0)
        self.assertNotEqual(bad, self.at(75, 0))                    # at rest the tick stands inside the strip
        self.point(75)
        self.assertEqual(1, self.strip.hovered)
        self.assertEqual(bad, self.at(75, 0))
        self.assertEqual(bad, self.at(75, self.strip.height() - 1))
        self.assertEqual(beside, self.at(25, 0))                    # the others stay as they were

    def test_the_tick_under_the_pointer_is_wider_by_a_pixel_each_side(self):
        from budgie.gui.widgets.tone import tone_color
        good = tone_color(Tone.GOOD).lower()
        self.assertEqual(self.palette.main_bg.lower(), self.at(99))                # the gap after the second tick
        self.point(75)
        self.assertEqual(tone_color(Tone.BAD).lower(), self.at(99))
        self.assertEqual(tone_color(Tone.BAD).lower(), self.at(49))                # the gap before it
        self.assertEqual(good, self.at(25))

    def test_the_growth_follows_the_pointer_and_ends_when_it_leaves(self):
        self.point(25)
        self.assertEqual(0, self.strip.hovered)
        self.point(175)
        self.assertEqual(3, self.strip.hovered)
        self.point(500)                                             # off the ticks
        self.assertIsNone(self.strip.hovered)
        self.point(75)
        QApplication.sendEvent(self.strip, QEvent(QEvent.Leave))
        self.assertIsNone(self.strip.hovered)

    def test_the_strip_is_drawn_again_only_when_the_tick_under_the_pointer_changes(self):
        redraws = []
        self.strip.update = lambda *args: redraws.append(args)
        self.point(75)
        self.point(80)                                              # still the second tick
        self.assertEqual(1, len(redraws))
        self.point(125)
        self.assertEqual(2, len(redraws))

    def test_the_strip_asks_for_moves_without_a_button(self):
        self.assertTrue(self.strip.hasMouseTracking())


class TestRowsCountedByPeriods(BudgetCase, GuiCase):
    """Food at 100 a month over January to March 20: 60 in January, 150 in February."""

    def setUp(self):
        GuiCase.setUp(self)
        BudgetCase.setUp(self)
        self.spend(60, self.food, month=1)
        self.spend(150, self.food, month=2)
        self.goal(self.food, 100)
        self.spend(80, self.fun, day=3)
        self.goal(self.fun, 50, per=GoalUnit.WEEK)
        self.card = BudgetCard()
        self.addCleanup(self.card.deleteLater)

    def show(self, span, as_of, data_span=DATA):
        everything = build_entries(self.state)
        self.card.refresh(CardContext([], None, everything, span, data_span, as_of, self.state, everything))

    def test_a_row_counted_by_periods_has_a_strip_and_no_bar(self):
        self.show(FREE, AFTER)
        self.assertEqual(([], 2), (self.card._list.findChildren(BudgetBar), len(self.card._list.findChildren(TickStrip))))

    def test_a_row_measured_as_a_total_has_a_bar_and_no_strip(self):
        self.show(MARCH, MID)
        self.assertEqual((0, True), (len(self.card._list.findChildren(TickStrip)), bool(self.card._list.findChildren(BudgetBar))))

    def test_the_figures_and_the_missed_count_are_drawn(self):
        self.show(FREE, AFTER)
        food, = [(left, detail) for name, left, detail in rows_of(self.card._list) if name == "Food"]
        self.assertEqual("1 missed", food[0])
        self.assertIn("1 of 2 months within budget", food[1])

    def test_a_count_has_no_figures_line_and_keeps_its_count_in_a_tip(self):
        self.show(FREE, AFTER)
        food = next(row for row in self.card._list.findChildren(ClickableRow) if row.findChild(QLabel, "name").toolTip() == "Food")
        self.assertIsNone(food.findChild(QLabel, "detail"))
        self.assertIsNone(food.findChild(QLabel, "note"))
        self.assertEqual(1, food.layout().count())                  # the line of the bar and nothing under it
        self.assertEqual("1 of 2 months within budget", food.findChild(QLabel, "left").toolTip())

    def test_a_count_with_a_miss_inside_keeps_the_note_and_nothing_else_under_it(self):
        self.spend(80, self.coffee, month=1)
        self.goal(self.coffee, 50)
        self.show(FREE, AFTER)
        food = next(row for row in self.card._list.findChildren(ClickableRow) if row.findChild(QLabel, "name").toolTip() == "Food")
        self.assertIsNone(food.findChild(QLabel, "detail"))
        self.assertEqual("Coffee missed 1", food.findChild(QLabel, "note").text())
        self.assertNotIn("\u00b7", [label.text() for label in food.findChildren(QLabel)])     # no figures for a dot to part
        chevrons(self.card._list)[0].click()                        # open: the rows inside say it, so the note goes
        food = self.card._list.findChildren(ClickableRow)[0]
        self.assertIsNone(food.findChild(QLabel, "note"))

    def test_a_bar_row_still_has_its_figures_line(self):
        self.show(MARCH, MID)
        self.assertEqual(2, len(self.card._list.findChildren(QLabel, "detail")))

    def test_the_count_group_of_the_menu_starts_on_the_total(self):
        self.show(MARCH, MID)
        self.assertEqual(["Most used first", "Total against the budget"], checked(self.card))

    def test_picking_periods_counts_the_budget_shorter_than_the_month_by_its_weeks(self):
        self.show(MARCH, MID)
        weekly = {name: detail for name, _, detail in rows_of(self.card._list)}["Fun"]
        self.assertEqual("$80 of $221", weekly)
        pick(self.card, "Periods within the budget")
        self.assertEqual(Count.PERIODS, self.card._count)
        self.assertEqual(["Most used first", "Periods within the budget"], checked(self.card))
        rows = {name: detail for name, _, detail in rows_of(self.card._list)}
        self.assertEqual("1 of 2 weeks within budget", rows["Fun"])
        self.assertEqual("$0 of $100", rows["Food"])                       # the budget of the month itself stays a bar
        pick(self.card, "Total against the budget")
        self.assertEqual(Count.TOTAL, self.card._count)

    def test_the_choice_of_count_is_for_a_calendar_period_only(self):
        self.show(MARCH, MID)
        self.assertTrue(all(a.isEnabled() for a in self.card._count_actions))
        self.show(FREE, AFTER)
        self.assertFalse(any(a.isEnabled() for a in self.card._count_actions))
        self.show(MARCH, MID)
        self.assertTrue(all(a.isEnabled() for a in self.card._count_actions))

    def test_a_line_under_the_rows_names_the_budgets_that_have_no_period(self):
        self.goal(self.housing, 5000, per=GoalUnit.YEAR)
        self.show(FREE, AFTER)
        self.assertTrue(self.card._left_out.isVisibleTo(self.card))
        self.assertIn("1 yearly budget", self.card._left_out.text())
        self.show(MARCH, MID)
        self.assertFalse(self.card._left_out.isVisibleTo(self.card))

    def test_a_weekly_budget_with_no_week_over_leaves_the_rows_when_counting_by_periods(self):
        self.show(MARCH, date(2026, 3, 3))
        self.assertIn("Fun", [name for name, _, _ in rows_of(self.card._list)])
        pick(self.card, "Periods within the budget")
        self.assertNotIn("Fun", [name for name, _, _ in rows_of(self.card._list)])
        self.assertIn("1 weekly budget", self.card._left_out.text())
        self.assertTrue(self.card._left_out.isVisibleTo(self.card))

    def test_when_no_budget_has_a_period_the_message_stands_alone(self):
        self.state = self.state.without(*list(self.state.category_goals), *list(self.state.group_goals))
        self.goal(self.housing, 5000, per=GoalUnit.YEAR)
        self.show(FREE, AFTER)
        self.assertTrue(self.card._list.isHidden())
        self.assertFalse(self.card._left_out.isVisibleTo(self.card))
        self.assertIn("No budget has a complete period", self.card._message.text())
