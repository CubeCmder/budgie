"""The streams card of the Overview and its chart: the shape on the screen, the band under the pointer, the options."""
from datetime import datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from budgie.analysis.aggregate import Period
from budgie.analysis.entries import CategoryView, build_entries
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord, CategoryType
from budgie.ledger.records.categorization import Categorization, CategorizationSource
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.state import LedgerState
from budgie.utils.timeutil import as_utc
from tests.gui.test_gui_smoke import HAVE_QT, GuiCase

pytestmark = pytest.mark.integration

if HAVE_QT:
    from PyQt5.QtCore import QEvent, QPoint, QPointF, Qt
    from PyQt5.QtGui import QColor, QMouseEvent
    from PyQt5.QtTest import QTest
    from PyQt5.QtWidgets import QAction, QApplication, QPushButton

    from budgie.gui.app import BudgieApp
    from budgie.gui.logic import stream_card
    from budgie.gui.logic.money import fmt_money
    from budgie.gui.widgets.overview_card import CardContext
    from budgie.gui.widgets.overview_cards import StreamsCard
    from budgie.gui.widgets.stream_chart import StreamChart
    from budgie.gui.widgets.category_pie import LegendRow

E, I, S = CategoryType.Expense, CategoryType.Income, CategoryType.Savings


def world():
    """Four expense categories, one income and one savings category over four months, as a card context."""
    expense = CategoryRecord(uuid4(), "Expense", CategoryLevel.One)
    income = CategoryRecord(uuid4(), "Income", CategoryLevel.One)
    savings = CategoryRecord(uuid4(), "Savings", CategoryLevel.One)
    spending = [CategoryRecord(uuid4(), name, CategoryLevel.Two, expense.id) for name in ("Rent", "Food", "Fuel", "Fun")]
    pay = CategoryRecord(uuid4(), "Pay", CategoryLevel.Two, income.id)
    tfsa = CategoryRecord(uuid4(), "TFSA", CategoryLevel.Two, savings.id)
    account = AccountRecord(uuid4(), "Main", AccountType.CHECKING)
    txns, filed = [], {}
    for month in range(1, 5):
        for k, cat in enumerate(spending):
            amount = Decimal(-(100 * (k + 1) + 30 * ((month * (k + 2)) % 5)))
            t = TransactionRecord(uuid4(), account.id, as_utc(datetime(2026, month, 3 + k)), amount, "X")
            txns.append(t)
            filed[t.id] = cat
        for amount, cat in ((Decimal(2000), pay), (Decimal(-150), tfsa)):
            t = TransactionRecord(uuid4(), account.id, as_utc(datetime(2026, month, 1)), amount, "Y")
            txns.append(t)
            filed[t.id] = cat
    state = LedgerState().with_categories([expense, income, savings, *spending, pay, tfsa]).with_accounts([account])
    state = state.with_transactions(txns).with_categorizations(
        {tid: Categorization(cat.id, CategorizationSource.MANUAL) for tid, cat in filed.items()})
    return CardContext(build_entries(state), CategoryView(state)), spending, pay, tfsa


def move(widget, pos):
    """A real mouse move over a widget (``QTest.mouseMove`` bypasses the widget's own handlers)."""
    QApplication.sendEvent(widget, QMouseEvent(QEvent.MouseMove, QPointF(pos), QPointF(widget.mapToGlobal(pos)),
                                               Qt.NoButton, Qt.NoButton, Qt.NoModifier))


class ChartCase(GuiCase):
    def setUp(self):
        super().setUp()
        self.context, self.spending, self.pay, self.tfsa = world()
        self.figure = stream_card.build_figure(self.context.entries, E, Period.MONTH, self.context.view)
        self.chart = StreamChart()
        self.addCleanup(self.chart.deleteLater)
        self.chart.resize(640, 300)
        self.chart.set_figure(self.figure, ["#cc3333", "#33cc33", "#3333cc", "#cccc33"], "nothing here")


class TestTheChart(ChartCase):
    def test_a_figure_that_can_be_drawn_has_a_band_for_each_stream(self):
        self.assertEqual(4, len(self.figure.bands))
        self.assertEqual(4, self.chart.bands_drawn())

    def test_a_figure_with_nothing_to_draw_shows_its_text_and_no_band(self):
        empty = stream_card.build_figure([], E, None, self.context.view)
        self.chart.set_figure(empty, [], "nothing here")
        self.assertEqual(0, self.chart.bands_drawn())
        self.assertIsNone(self.chart.band_at(QPoint(300, 150)))
        # Too short is not drawn either, though it has bands
        short = stream_card.build_figure(self.context.entries[:1], E, Period.MONTH, self.context.view)
        self.assertFalse(short.drawable)
        self.chart.set_figure(short, ["#000000"], "too short")
        self.assertEqual(0, self.chart.bands_drawn())

    def agree(self, figure, step):
        """Every point of the chart is in exactly the band that ``band_at`` says, by the painted outline."""
        from budgie.gui.logic.stream_geometry import curve_value
        self.chart.set_figure(figure, ["#cc3333", "#33cc33", "#3333cc", "#cccc33"][:len(figure.bands)], "nothing")
        xs, tops, bottoms = self.chart._curves()
        paths = [self.chart._band_path(xs, tops[b], bottoms[b]) for b in range(len(figure.bands))]
        checked = 0
        for x in range(int(xs[0]) + 3, int(xs[-1]) - 2, 11):
            edges = [curve_value(xs, row, x) for row in tops + bottoms]
            for y in range(10, self.chart.height() - 20, step):
                if any(abs(y - edge) < 1.5 for edge in edges):        # on a seam: either neighbour may claim it
                    continue
                found = self.chart.band_at(QPoint(x, y))
                painted = [b for b, path in enumerate(paths) if path.contains(QPointF(x, y))]
                self.assertEqual(painted, [] if found is None else [found[0]], (x, y))
                checked += 1
        return checked

    def test_the_band_under_a_point_is_the_one_that_is_painted_there(self):
        # The hit test uses the curve and the paint uses Bezier pieces: they have to agree everywhere
        self.assertGreater(self.agree(self.figure, 5), 400)

    def test_they_agree_on_sharp_peaks_where_the_curve_leaves_the_straight_line(self):
        from budgie.gui.logic.stream_card import Band, Figure
        from datetime import date
        spiky = Figure(E, Period.MONTH, tuple(date(2026, m, 1) for m in range(1, 7)), (
            Band("a", "A", (1.0, 9.0, 1.0, 9.0, 1.0, 5.0), 26.0, 6, frozenset()),
            Band("b", "B", (9.0, 1.0, 9.0, 1.0, 9.0, 2.0), 31.0, 6, frozenset()),
            Band("c", "C", (2.0, 2.0, 7.0, 7.0, 2.0, 6.0), 26.0, 6, frozenset())))
        self.assertGreater(self.agree(spiky, 3), 1500)

    @staticmethod
    def _at(xs, row, x):
        from budgie.gui.logic.stream_geometry import curve_value
        return curve_value(xs, row, x)

    def test_nothing_is_under_a_point_off_the_figure(self):
        xs, *_ = self.chart._curves()
        self.assertIsNone(self.chart.band_at(QPoint(int(xs[0]) - 3, 150)))
        self.assertIsNone(self.chart.band_at(QPoint(int(xs[-1]) + 3, 150)))
        self.assertIsNone(self.chart.band_at(QPoint(300, 2)))                 # above the figure
        self.assertIsNotNone(self.chart.band_at(QPoint(300, 150)))

    def test_the_period_is_the_one_nearest_the_pointer(self):
        xs, *_ = self.chart._curves()
        for index, x in enumerate(xs):
            self.assertEqual(index, self.chart.band_at(QPoint(round(x), 150))[1])
        mid = round((xs[1] + xs[2]) / 2 - 2)
        self.assertEqual(1, self.chart.band_at(QPoint(mid, 150))[1])

    def test_the_tooltip_names_the_category_the_period_the_amount_and_its_share(self):
        band = 0
        text = self.chart.tip(band, 1)
        self.assertEqual(f"{self.figure.bands[band].label} — February 2026", text.splitlines()[0])
        amount = self.figure.bands[band].amounts[1]
        total = sum(other.amounts[1] for other in self.figure.bands)
        self.assertIn(fmt_money(amount), text)
        self.assertIn(f"{100 * amount / total:.0f}% of the period", text)

    def test_hovering_marks_the_band_and_the_period_and_leaving_clears_them(self):
        self.assertIsNone(self.chart._hover)
        move(self.chart, QPoint(300, 150))
        self.assertEqual(self.chart.band_at(QPoint(300, 150)), self.chart._hover)
        move(self.chart, QPoint(300, 2))
        self.assertIsNone(self.chart._hover)
        move(self.chart, QPoint(300, 150))
        QApplication.sendEvent(self.chart, QEvent(QEvent.Leave))
        self.assertIsNone(self.chart._hover)

    def test_a_click_on_a_band_says_which_and_a_click_elsewhere_says_nothing(self):
        clicked = []
        self.chart.bandClicked.connect(clicked.append)
        QTest.mouseClick(self.chart, Qt.LeftButton, pos=QPoint(300, 150))
        QTest.mouseClick(self.chart, Qt.LeftButton, pos=QPoint(300, 2))
        QTest.mouseClick(self.chart, Qt.RightButton, pos=QPoint(300, 150))
        self.assertEqual([self.chart.band_at(QPoint(300, 150))[0]], clicked)

    def test_the_drawing_does_not_fail_in_any_state(self):
        for hover in (None, QPoint(300, 150)):
            if hover is not None:
                move(self.chart, hover)
            self.chart.grab()
        self.chart.set_figure(stream_card.build_figure([], E, None, self.context.view), [], "nothing")
        self.chart.grab()


class CardCase(GuiCase):
    def setUp(self):
        super().setUp()
        self.context, self.spending, self.pay, self.tfsa = world()
        self.card = StreamsCard()
        self.addCleanup(self.card.deleteLater)
        self.card.refresh(self.context)

    def labels(self):
        return [row.findChildren(type(self.card._title_lbl))[1].text() for row in self.card.findChildren(LegendRow)]

    def pick(self, text):
        actions = [a for a in self.card.findChildren(QAction) if a.text() == text]
        self.assertEqual(1, len(actions), text)
        actions[0].trigger()

    def checked(self):
        return sorted(a.text() for a in self.card.findChildren(QAction) if a.isChecked())


class TestTheCard(CardCase):
    def test_it_starts_with_expenses_and_a_stream_for_each_category(self):
        self.assertEqual("Expenses over time", self.card._title_lbl.text())
        self.assertEqual(["Rent", "Food", "Fuel", "Fun"][::-1], self.labels())      # the largest first: the last one costs most
        self.assertEqual(4, self.card._chart.bands_drawn())

    def test_each_kind_of_money_is_a_filter(self):
        self.pick("Income")
        self.assertEqual("Income over time", self.card._title_lbl.text())
        self.assertEqual(["Pay"], self.labels())
        self.pick("Savings")
        self.assertEqual("Savings over time", self.card._title_lbl.text())
        self.assertEqual(["TFSA"], self.labels())
        self.pick("Expenses")
        self.assertEqual(4, len(self.labels()))

    def test_the_menu_checks_one_kind_and_one_length_of_period(self):
        self.assertEqual(["Automatic periods", "Expenses"], self.checked())
        self.pick("Income")
        self.pick("Monthly")
        self.assertEqual(["Income", "Monthly"], self.checked())

    def test_the_length_of_a_period_can_be_chosen(self):
        self.assertEqual(Period.WEEK, self.card._chart._figure.period)        # about four months: weeks
        self.pick("Monthly")
        self.assertEqual(Period.MONTH, self.card._chart._figure.period)
        self.assertEqual(4, len(self.card._chart._figure.starts))
        self.pick("Weekly")
        self.assertEqual(Period.WEEK, self.card._chart._figure.period)
        self.pick("Automatic periods")
        self.assertEqual(Period.WEEK, self.card._chart._figure.period)

    def test_a_kind_with_no_entry_says_so_and_draws_nothing(self):
        only_expenses = CardContext([e for e in self.context.entries if e.flow == E], self.context.view)
        self.card.refresh(only_expenses)
        self.pick("Income")
        self.assertEqual(0, self.card._chart.bands_drawn())
        self.assertEqual([], self.labels())
        self.assertEqual("No income in the current filters", self.card._chart._empty_text)

    def test_no_project_draws_nothing(self):
        self.card.refresh(CardContext([], None))
        self.assertEqual(0, self.card._chart.bands_drawn())
        self.assertEqual([], self.labels())

    def test_a_click_on_a_stream_or_its_legend_row_shows_its_transactions(self):
        asked = []
        self.card.showCategories.connect(asked.append)
        top = self.card._bands[0]
        self.card._chart.bandClicked.emit(0)
        self.card.findChildren(LegendRow)[0].clicked.emit()
        self.assertEqual([set(top.filter_keys)] * 2, asked)
        self.assertEqual({("cat", self.spending[-1].id)}, asked[0])
        self.card._chart.bandClicked.emit(99)                               # no such band: nothing
        self.assertEqual(2, len(asked))

    def test_the_streams_of_one_category_have_the_colour_of_that_category_on_the_pie(self):
        from budgie.gui.widgets.category_colors import category_color
        colors = self.card._chart._colors
        self.assertEqual([category_color(c.id) for c in reversed(self.spending)], colors)

    def test_it_draws_when_it_is_grabbed(self):
        self.card.resize(900, 360)
        self.card.grab()


def deep_world():
    """Expense > Food > (Groceries, Coffee) with some money filed at Food itself, Rent without subcategories."""
    expense = CategoryRecord(uuid4(), "Expense", CategoryLevel.One)
    food = CategoryRecord(uuid4(), "Food", CategoryLevel.Two, expense.id)
    rent = CategoryRecord(uuid4(), "Rent", CategoryLevel.Two, expense.id)
    groceries = CategoryRecord(uuid4(), "Groceries", CategoryLevel.Three, food.id)
    coffee = CategoryRecord(uuid4(), "Coffee", CategoryLevel.Three, food.id)
    account = AccountRecord(uuid4(), "Main", AccountType.CHECKING)
    lines = []
    for month in range(1, 5):
        lines += [(groceries, -80 - month), (coffee, -20 - 2 * month), (food, -15), (rent, -500)]
    txns = [TransactionRecord(uuid4(), account.id, as_utc(datetime(2026, month, 2 + i)), Decimal(amount), "X")
            for i, ((_, amount), month) in enumerate(zip(lines, [m for m in range(1, 5) for _ in range(4)]))]
    state = LedgerState().with_categories([expense, food, rent, groceries, coffee]).with_accounts([account])
    state = state.with_transactions(txns).with_categorizations(
        {t.id: Categorization(cat.id, CategorizationSource.MANUAL) for t, (cat, _) in zip(txns, lines)})
    return CardContext(build_entries(state), CategoryView(state)), food, rent, groceries, coffee


class TestOpeningACategoryOnTheCard(CardCase):
    def setUp(self):
        super().setUp()
        self.context, self.food, self.rent, self.groceries, self.coffee = deep_world()
        self.card.refresh(self.context)
        self.asked = []
        self.card.showCategories.connect(self.asked.append)

    def index(self, label):
        return next(i for i, band in enumerate(self.card._bands) if band.label == label)

    def test_a_click_on_a_category_with_subcategories_opens_it(self):
        self.assertEqual(["Rent", "Food"], self.labels())
        self.card._chart.bandClicked.emit(self.index("Food"))
        self.assertEqual("Expenses › Food over time", self.card._title_lbl.text())
        self.assertEqual({"Groceries", "Coffee", "Directly assigned"}, set(self.labels()))
        self.assertFalse(self.card._back_btn.isHidden())
        self.assertEqual([], self.asked)

    def test_the_legend_row_opens_it_too_and_says_so(self):
        row = self.card.findChildren(LegendRow)[self.index("Food")]
        self.assertEqual("Open breakdown", row.toolTip())
        self.assertEqual("View transactions", self.card.findChildren(LegendRow)[self.index("Rent")].toolTip())
        row.clicked.emit()
        self.assertEqual("Expenses › Food over time", self.card._title_lbl.text())

    def test_a_click_on_a_category_that_cannot_open_shows_its_transactions(self):
        self.card._chart.bandClicked.emit(self.index("Rent"))
        self.assertEqual([{("cat", self.rent.id)}], self.asked)
        self.assertEqual("Expenses over time", self.card._title_lbl.text())

    def test_a_click_on_a_subcategory_shows_its_transactions_and_one_level_is_all_there_is(self):
        self.card._chart.bandClicked.emit(self.index("Food"))
        self.card._chart.bandClicked.emit(self.index("Coffee"))
        self.assertEqual([{("sub", self.coffee.id)}], self.asked)
        self.card._chart.bandClicked.emit(self.index("Directly assigned"))
        self.assertEqual({("direct", self.food.id)}, self.asked[-1])
        self.assertEqual("Expenses › Food over time", self.card._title_lbl.text())

    def test_the_way_back(self):
        self.assertTrue(self.card._back_btn.isHidden())
        self.card._chart.bandClicked.emit(self.index("Food"))
        self.card._back_btn.click()
        self.assertEqual("Expenses over time", self.card._title_lbl.text())
        self.assertTrue(self.card._back_btn.isHidden())
        self.assertEqual(["Rent", "Food"], self.labels())

    def test_the_view_transactions_button_shows_what_is_on_screen_and_the_whole_category_when_open(self):
        button = next(b for b in self.card.findChildren(QPushButton) if b.text() == "View transactions →")
        button.click()
        self.assertEqual([{("cat", self.rent.id), ("cat", self.food.id)}], self.asked)
        self.card._chart.bandClicked.emit(self.index("Food"))
        button.click()
        self.assertEqual({("cat", self.food.id)}, self.asked[-1])

    def test_another_kind_of_money_closes_the_category(self):
        self.card._chart.bandClicked.emit(self.index("Food"))
        self.pick("Income")
        self.assertEqual("Income over time", self.card._title_lbl.text())
        self.assertTrue(self.card._back_btn.isHidden())
        self.pick("Expenses")
        self.assertEqual(["Rent", "Food"], self.labels())

    def test_an_open_category_that_has_nothing_left_says_so(self):
        self.card._chart.bandClicked.emit(self.index("Food"))
        self.card.refresh(CardContext([e for e in self.context.entries if e.target.id == self.rent.id], self.context.view))
        self.assertEqual(0, self.card._chart.bands_drawn())
        self.assertEqual("No transactions for Food in the current filters", self.card._chart._empty_text)
        self.assertFalse(self.card._back_btn.isHidden())                   # the way back is still there

    def test_subcategories_are_tones_of_the_colour_of_their_category(self):
        from budgie.gui.widgets.category_colors import category_color, direct_tone, subcategory_tone
        self.card._chart.bandClicked.emit(self.index("Food"))
        base = category_color(self.food.id)
        colors = dict(zip(self.labels(), self.card._chart._colors))
        bands = {band.label: band for band in self.card._bands}
        self.assertEqual(subcategory_tone(base, bands["Coffee"].tone_index, 2), colors["Coffee"])
        self.assertEqual(subcategory_tone(base, bands["Groceries"].tone_index, 2), colors["Groceries"])
        self.assertEqual(direct_tone(base), colors["Directly assigned"])
        self.assertNotEqual(colors["Coffee"], colors["Groceries"])

    def test_daily_is_in_the_menu_and_a_period_for_each_day(self):
        self.assertIn("Daily", [a.text() for a in self.card.findChildren(QAction)])
        self.pick("Daily")
        self.assertEqual(Period.DAY, self.card._chart._figure.period)
        self.assertEqual(["Daily", "Expenses"], self.checked())


class TestTheDaysAreDrawnSmoothed(ChartCase):
    def setUp(self):
        super().setUp()
        self.daily = stream_card.build_figure(self.context.entries, E, Period.DAY, self.context.view)
        self.chart.set_figure(self.daily, ["#cc3333", "#33cc33", "#3333cc", "#cccc33"], "nothing here")

    def test_the_bands_are_as_thick_as_the_shape_and_not_as_the_raw_days(self):
        layers = self.chart._layers
        for index, band in enumerate(self.daily.bands):
            for period, drawn in enumerate(band.drawn):
                self.assertAlmostEqual(drawn, layers.upper[index][period] - layers.lower[index][period])
        self.assertNotEqual(self.daily.bands[0].amounts, self.daily.bands[0].drawn)

    def test_the_tooltip_gives_the_amount_of_the_day_and_says_the_stream_is_smoothed(self):
        text = self.chart.tip(0, 3)
        amount = self.daily.bands[0].amounts[3]
        self.assertIn(fmt_money(amount), text)
        self.assertIn("drawn smoothed", text)

    def test_a_figure_that_is_not_smoothed_says_nothing_of_it(self):
        monthly = stream_card.build_figure(self.context.entries, E, Period.MONTH, self.context.view)
        self.chart.set_figure(monthly, ["#cc3333", "#33cc33", "#3333cc", "#cccc33"], "nothing here")
        self.assertNotIn("smoothed", self.chart.tip(0, 1))

    def test_the_hit_test_still_agrees_with_the_painted_outline(self):
        self.assertGreater(self.agree(self.daily, 6), 300)

    def agree(self, figure, step):
        from budgie.gui.logic.stream_geometry import curve_value
        xs, tops, bottoms = self.chart._curves()
        paths = [self.chart._band_path(xs, tops[b], bottoms[b]) for b in range(len(figure.bands))]
        checked = 0
        for x in range(int(xs[0]) + 3, int(xs[-1]) - 2, 13):
            edges = [curve_value(xs, row, x) for row in tops + bottoms]
            for y in range(10, self.chart.height() - 20, step):
                if any(abs(y - edge) < 1.5 for edge in edges):
                    continue
                found = self.chart.band_at(QPoint(x, y))
                painted = [b for b, path in enumerate(paths) if path.contains(QPointF(x, y))]
                self.assertEqual(painted, [] if found is None else [found[0]], (x, y))
                checked += 1
        return checked


class TestTheBoxBesideThePointer(ChartCase):
    """The chart draws its own box: ``QToolTip.showText`` took about 190 ms a call and stalled the app while hovering."""

    def over(self, x, y=150):
        move(self.chart, QPoint(x, y))

    def test_hovering_never_asks_for_a_tooltip(self):
        from unittest import mock
        with mock.patch("PyQt5.QtWidgets.QToolTip.showText") as show, mock.patch("PyQt5.QtWidgets.QToolTip.hideText"):
            for x in range(40, 600, 9):
                self.over(x)
            QApplication.sendEvent(self.chart, QEvent(QEvent.Leave))
            show.assert_not_called()

    def test_there_is_no_box_where_there_is_no_band(self):
        self.assertIsNone(self.chart.tip_box())
        self.over(300, 2)
        self.assertIsNone(self.chart.tip_box())

    def test_the_box_is_beside_the_pointer_and_follows_it(self):
        self.over(200)
        first = self.chart.tip_box()
        self.assertGreater(first.left(), 200)                                  # to the right of the pointer
        self.assertAlmostEqual(first.center().y(), 150, delta=1)
        self.over(230)
        second = self.chart.tip_box()
        self.assertEqual(30, round(second.left() - first.left()))              # moved with it, in the same band or not

    def test_a_move_inside_the_same_band_repaints_so_the_box_follows(self):
        from unittest import mock
        self.over(300)
        with mock.patch.object(self.chart, "update") as update:
            self.over(301)
            update.assert_called()

    def test_the_box_flips_to_the_left_at_the_right_edge_and_stays_inside(self):
        self.over(self.chart.width() - 20)
        box = self.chart.tip_box()
        self.assertLess(box.right(), self.chart.width() - 20)                  # to the left of the pointer
        for x in range(30, self.chart.width() - 10, 25):
            for y in (20, 150, self.chart.height() - 30):
                self.over(x, y)
                box = self.chart.tip_box()
                if box is not None:
                    self.assertGreaterEqual(box.left(), 0)
                    self.assertLessEqual(box.right(), self.chart.width() + 0.5)
                    self.assertGreaterEqual(box.top(), 0)
                    self.assertLessEqual(box.bottom(), self.chart.height() + 0.5)

    def test_the_box_is_as_wide_as_its_longest_line(self):
        from PyQt5.QtGui import QFontMetricsF
        self.over(200)
        box = self.chart.tip_box()
        lines = self.chart.tip(*self.chart._hover).split("\n")
        widest = max(QFontMetricsF(self.chart._tip_font(i == 0)).horizontalAdvance(line) for i, line in enumerate(lines))
        self.assertAlmostEqual(widest + 2 * self.chart._TIP_PAD, box.width())

    def test_the_box_is_painted_when_hovering_and_gone_when_the_pointer_leaves(self):
        palette = BudgieApp.instance().palette
        self.chart.show()
        self.over(200)
        box = self.chart.tip_box()
        at = (int(box.left()) + 3, int(box.bottom()) - 3)                      # inside the box, clear of the text
        painted = self.chart.grab().toImage().pixelColor(*at).name()
        self.assertEqual(QColor(palette.surface).name(), painted)
        QApplication.sendEvent(self.chart, QEvent(QEvent.Leave))
        self.assertIsNone(self.chart.tip_box())
        self.assertNotEqual(QColor(palette.surface).name(), self.chart.grab().toImage().pixelColor(*at).name())

    def test_the_box_stays_inside_the_widget_when_the_pointer_is_at_the_top_or_the_bottom(self):
        self.chart._hover = (0, 1)
        for y in (0, 2, self.chart.height() - 2, self.chart.height()):
            self.chart._pointer = QPoint(200, y)
            box = self.chart.tip_box()
            self.assertGreaterEqual(box.top(), 0, y)
            self.assertLessEqual(box.bottom(), self.chart.height(), y)


class TestTooltipsDoNotStallTheApp(GuiCase):
    def test_the_app_turns_the_tooltip_animation_off(self):
        # Windows rolls a tooltip out as it shows and Qt waits for it, about 200 ms a call: the charts that show a tip as
        # the pointer crosses their parts stalled the whole window. (The offscreen platform of the tests has no such
        # effect, so the call is what is checked.)
        from unittest import mock
        with mock.patch("PyQt5.QtWidgets.QApplication.setEffectEnabled") as set_effect:
            BudgieApp._quiet_tooltips()
        set_effect.assert_called_once_with(Qt.UI_AnimateTooltip, False)

    def test_it_is_done_when_the_app_starts(self):
        import inspect
        self.assertIn("self._quiet_tooltips()", inspect.getsource(BudgieApp.__init__))
