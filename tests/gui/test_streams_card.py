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
    from PyQt5.QtGui import QMouseEvent
    from PyQt5.QtTest import QTest
    from PyQt5.QtWidgets import QApplication, QAction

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
