"""
budgie/gui/widgets/overview_cards.py

The cards of the Overview grid, each one an ``OverviewCard``: the cash flow over time, the biggest movers against the
span before, the budget, the ranking of the expense categories, the latest transactions and the health of the
categorization.
Each one names its entry in ``logic.card_registry`` (``info``); ``CARD_TYPES`` finds a card by id and ``build_cards``
makes them in the order the page shows them.
"""
from __future__ import annotations

from collections.abc import Iterable
from datetime import date
from heapq import nlargest

from typing import Optional

from PyQt5.QtCore import QSize, Qt, pyqtSlot
from PyQt5.QtWidgets import QHBoxLayout, QLabel, QPushButton, QToolButton, QVBoxLayout, QWidget

from budgie.analysis import measures
from budgie.analysis.aggregate import Period
from budgie.analysis.entries import Entry
from budgie.gui.app import BudgieApp
from budgie.gui.logic import dashboard_data as data
from budgie.gui.logic.budget_card import COUNT_CHOICES, ORDERS, Count, Order, budget_rows, empty_message, unfollowed_note
from budgie.gui.logic.card_registry import DEFAULT_ORDER, card_info
from budgie.gui.logic import stream_card
from budgie.gui.logic.movers_card import COUNTS, FLOWS, mover_lists
from budgie.gui.widgets.budget_list import BudgetList
from budgie.gui.widgets.category_colors import category_color, direct_tone, subcategory_tone
from budgie.gui.widgets.category_pie import CategoryPieCard, LegendRow, PieSlice
from budgie.gui.widgets.dashboard_charts import GroupedBarChart, HealthBars, RankedBarList, RecentList
from budgie.gui.widgets.layouts import clear_layout
from budgie.gui.widgets.mover_list import MoverList
from budgie.gui.widgets.overview_card import CardContext, OverviewCard, choice_menu
from budgie.gui.widgets.stream_chart import StreamChart
from budgie.gui.widgets.transparent import make_transparent
from budgie.gui.style import painted_icon
from budgie.ledger.ids import CategoryId
from budgie.ledger.records.categories import CategoryType


class CashFlowCard(OverviewCard):
    """Income, expenses and savings for every day, week or month of the set, as grouped bars.

    A click on a group shows the transactions of that period. The options button chooses the length of a period.
    """

    info = card_info("cash_flow")

    def __init__(self) -> None:
        super().__init__()
        app = BudgieApp.instance()
        p, t = app.palette, app.typo
        self._mode = "monthly"
        self._bounds: list[tuple[date, date]] = []      # the first and last day of each group of bars
        self._entries: list[Entry] = []

        options = self.options_button()
        options.setToolTip("Periodization")
        choice_menu(options, data.PERIOD_MODES, self._mode, self._set_mode)

        # Legend: three fixed series, identity carried by dot + label (text stays in muted ink, never the series color).
        legend = QHBoxLayout()
        legend.setSpacing(14)
        for name, color in (("Income", p.income), ("Expenses", p.expense), ("Savings", p.savings)):
            item = QHBoxLayout()
            item.setSpacing(5)
            dot = QLabel("●")
            dot.setStyleSheet(f"color: {color}; font-size: {t.size_xs - 1}pt; border: none;")
            item.addWidget(dot)
            label_widget = QLabel(name)
            label_widget.setStyleSheet(f"color: {p.text_muted}; font-size: {t.size_sm}pt; border: none;")
            item.addWidget(label_widget)
            legend.addLayout(item)
        legend.addStretch()
        self.body.addLayout(legend)

        self._chart = GroupedBarChart()
        self._chart.periodClicked.connect(self._on_period_clicked)
        self.body.addWidget(self._chart, stretch=1)

    def refresh(self, context: CardContext) -> None:
        """Plot the periods of the set, and keep the dates of each group for a click."""
        self._entries = context.entries
        self._draw()

    def _draw(self) -> None:
        self._chart.set_data(data.periodize(self._entries, self._mode))
        self._bounds = data.period_bounds(self._entries, self._mode)

    def _set_mode(self, mode: str) -> None:
        self._mode = mode
        self._draw()

    @pyqtSlot(int)
    def _on_period_clicked(self, index: int) -> None:
        """A group of the chart was clicked: list the transactions of that period."""
        if 0 <= index < len(self._bounds):
            self.showPeriod.emit(*self._bounds[index])


class StreamsCard(OverviewCard):
    """The categories of one kind of money through the period, as a smooth streamgraph with a legend.

    It opens and closes like the breakdown pie. A click on the stream of a category that has subcategories (or on its
    row of the legend) opens it: the streams are then its subcategories, in tones of its colour, and the button at the
    left of the title goes back. A click on a stream that cannot be opened shows its transactions, and so does the
    "View transactions" link of the header (everything on screen, the whole category when it is open).

    The options button picks the kind of money (each choice keeps only the entries of that type and closes the category)
    and the length of a period (left to the card by default: days for a few weeks of data, weeks, then months).
    """

    info = card_info("category_streams")
    _LEGEND_WIDTH = 230

    def __init__(self) -> None:
        flow = stream_card.FLOWS[0][0]
        super().__init__(stream_card.title(flow))         # the title follows the kind of money from here on
        app = BudgieApp.instance()
        self._flow = flow
        self._choice: Optional[Period] = None
        self._context = CardContext([], None)
        self._bands: list[stream_card.Band] = []
        self._drilled: Optional[tuple[CategoryId, str]] = None      # the category that is open: its id and its name

        # The way back sits left of the title and shows only inside a category
        palette, sizing = app.palette, app.sizing
        self._back_btn = QToolButton()
        self._back_btn.setProperty("role", "tool")
        self._back_btn.setIcon(painted_icon("chevrons_left", palette.text_muted))
        self._back_btn.setIconSize(QSize(sizing.icon_sm, sizing.icon_sm))
        self._back_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._back_btn.clicked.connect(self._go_up)
        self._back_btn.hide()
        self._header.insertWidget(0, self._back_btn)

        view_btn = QPushButton("View transactions →")
        view_btn.setProperty("role", "ghost")
        view_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        view_btn.setToolTip("Open the Transactions page scoped to this view")
        view_btn.clicked.connect(self._view_transactions)
        self.add_header_widget(view_btn)

        options = self.options_button()
        options.setToolTip("What to follow, and the length of a period")
        menu = choice_menu(options, list(stream_card.FLOWS), self._flow, self._set_flow)
        choice_menu(options, list(stream_card.PERIODS), self._choice, self._set_choice, menu=menu)

        row = QHBoxLayout()
        row.setSpacing(app.sizing.spacing_md)
        self._chart = StreamChart()
        self._chart.bandClicked.connect(self._on_band)
        row.addWidget(self._chart, stretch=1)
        legend_host = QWidget()
        legend_host.setFixedWidth(self._LEGEND_WIDTH)
        make_transparent(legend_host)
        self._legend = QVBoxLayout(legend_host)
        self._legend.setContentsMargins(0, 0, 0, 0)
        self._legend.setSpacing(2)
        row.addWidget(legend_host, alignment=Qt.AlignmentFlag.AlignVCenter)
        self.body.addLayout(row)

    def refresh(self, context: CardContext) -> None:
        """Follow the kind of money in the entries that the filters let through."""
        self._context = context
        self._draw()

    def _draw(self) -> None:
        """Build the figure for the current options and give it to the chart and the legend."""
        view = self._context.view
        opened = self._drilled[0] if self._drilled is not None else None
        name = self._drilled[1] if self._drilled is not None else None
        figure = (stream_card.build_figure(self._context.entries, self._flow, self._choice, view, opened)
                  if view is not None else stream_card.Figure(self._flow, self._choice or Period.MONTH, (), ()))
        self.set_title(stream_card.title(self._flow, name))
        self._back_btn.setVisible(self._drilled is not None)
        self._back_btn.setToolTip(f"Back to {dict(stream_card.FLOWS).get(self._flow, self._flow.value).lower()}")
        self._bands = list(figure.bands) if figure.drawable else []
        colors = [self._color(band) for band in figure.bands]
        self._chart.set_figure(figure if figure.drawable else stream_card.Figure(figure.flow, figure.period, (), ()),
                               colors, stream_card.empty_message(figure, name))
        clear_layout(self._legend)
        total = sum(band.size for band in self._bands)
        for index, band in enumerate(self._bands):
            piece = PieSlice(band.key, band.label, band.size, band.count, colors[index], band.drillable,
                             band.filter_keys)
            legend_row = LegendRow(piece, total)
            legend_row.clicked.connect(lambda i=index: self._on_band(i))
            self._legend.addWidget(legend_row)

    def _color(self, band: stream_card.Band) -> str:
        """The colour of a stream, as on the pie: the hue of its category, a tone of it for a subcategory, amber for
        uncategorized, grey for the folded ones."""
        palette = BudgieApp.instance().palette
        key = band.key
        if key == "uncat":
            return palette.amber
        if key == "other":
            return palette.text_hint
        assert isinstance(key, tuple)
        if key[0] == "type":
            return palette.text_muted
        base = category_color(self._drilled[0]) if self._drilled is not None else palette.text_hint
        if key[0] == "sub":
            return subcategory_tone(base, band.tone_index, band.tone_count)
        if key[0] == "direct":
            return direct_tone(base)
        return category_color(key[1])

    def _set_flow(self, flow: CategoryType) -> None:
        self._flow = flow
        self._drilled = None                                   # another kind of money has other categories
        self._draw()

    def _set_choice(self, choice: Optional[Period]) -> None:
        self._choice = choice
        self._draw()

    def _on_band(self, index: int) -> None:
        """A stream or a row of the legend was clicked: open the category, or list its transactions when it cannot open."""
        if not 0 <= index < len(self._bands):
            return
        band = self._bands[index]
        if band.drillable:
            assert isinstance(band.key, tuple)
            self._drilled = (band.key[1], band.label)
            self._draw()
        elif band.filter_keys:
            self.showCategories.emit(set(band.filter_keys))

    def _go_up(self) -> None:
        """Close the category."""
        self._drilled = None
        self._draw()

    def _view_transactions(self) -> None:
        """The header link: open Transactions scoped to everything on screen, the whole category when one is open."""
        keys: set[object] = set().union(*(band.filter_keys for band in self._bands)) if self._bands else set()
        if self._drilled is not None:
            keys = {("cat", self._drilled[0])}         # also the part that is too small to be a stream
        if keys:
            self.showCategories.emit(keys)


class MoversCard(OverviewCard):
    """The categories that grew the most and the ones that shrank the most against the span before, in two lists.

    The date range of the filter is the span; a part of a period that is not over is set against the same part of the
    one before. The options button chooses the bucket (expenses or income) and how many rows each list shows. A click on
    a row shows the transactions of its category. Where there is nothing before the period, a sentence says so.
    """

    info = card_info("biggest_movers")

    def __init__(self) -> None:
        super().__init__()
        app = BudgieApp.instance()
        p, t = app.palette, app.typo
        self._flow = CategoryType.Expense
        self._n = 5
        self._context = CardContext([], None)

        options = self.options_button()
        options.setToolTip("What to compare, and how many rows")
        menu = choice_menu(options, list(FLOWS), self._flow, self._set_flow)
        choice_menu(options, [(n, f"Top {n}") for n in COUNTS], self._n, self._set_n, menu=menu)

        muted = f"color: {p.text_muted}; font-size: {t.size_sm}pt; border: none;"
        self._caption = QLabel("")
        self._caption.setStyleSheet(muted)
        self.body.addWidget(self._caption)
        self._message = QLabel("")
        self._message.setStyleSheet(muted)
        self._message.setWordWrap(True)
        self.body.addWidget(self._message)

        self._columns = QHBoxLayout()
        self._columns.setSpacing(24)
        self._heads: list[QLabel] = []
        self._lists: list[MoverList] = []
        for _ in range(2):
            column = QVBoxLayout()
            column.setSpacing(10)
            head = QLabel("")
            head.setStyleSheet(f"color: {p.text_hint}; font-size: {t.size_xs}pt; font-weight: {t.weight_bold};"
                               " letter-spacing: 1.4px; border: none;")
            column.addWidget(head)
            mover_list = MoverList()
            mover_list.rowClicked.connect(self.showCategories)
            column.addWidget(mover_list)
            column.addStretch()
            self._columns.addLayout(column, stretch=1)
            self._heads.append(head)
            self._lists.append(mover_list)
        self.body.addLayout(self._columns)
        self._show_columns(False)

    def refresh(self, context: CardContext) -> None:
        """Find what grew and what shrank against the span before, or say why that cannot be done."""
        self._context = context
        found = mover_lists(context.undated, context.span, context.data_span, context.as_of, self._flow, context.view,
                            self._n)
        if found is None:
            self._say("Pick a week, month, quarter or year with data before it to see what moved.")
            return
        self._caption.setText(f"Compared with {found.against}")
        self._caption.show()
        if not found.rose and not found.fell:
            self._columns_hidden("Nothing moved between the two periods.")
            return
        self._message.hide()
        for head, mover_list, heading, rows, empty in (
                (self._heads[0], self._lists[0], found.rose_heading, found.rose, "Nothing rose"),
                (self._heads[1], self._lists[1], found.fell_heading, found.fell, "Nothing fell")):
            head.setText(heading.upper())
            mover_list.set_rows(rows, empty)
        self._show_columns(True)

    def _say(self, text: str) -> None:
        """Show a sentence in place of the lists, with no caption."""
        self._caption.hide()
        self._columns_hidden(text)

    def _columns_hidden(self, text: str) -> None:
        self._show_columns(False)
        self._message.setText(text)
        self._message.show()

    def _show_columns(self, shown: bool) -> None:
        for widget in (*self._heads, *self._lists):
            widget.setVisible(shown)

    def _set_flow(self, flow: CategoryType) -> None:
        self._flow = flow
        self.refresh(self._context)

    def _set_n(self, n: int) -> None:
        self._n = n
        self.refresh(self._context)


class BudgetCard(OverviewCard):
    """How much of each expense budget is used up, against how much of the period is over.

    A budget is a cap on an expense category. The caps below it (Coffee under Food) are rows that a chevron opens under
    it, closed at the start, and a closed row says in its figures what is wrong inside; a cap on all expenses is a total
    drawn above the rest. Every goal is followed over a calendar period (a goal of a longer unit over its own period)
    and the filters narrow what counts as spent. The bar fills with the spending, a line marks an even pace, and a click
    on a row shows the transactions of its category. Over a free range, and for a budget shorter than the period looked
    at when the options button says so, a budget is counted by the whole periods it holds: a tick for each, green where
    it was kept. The options button chooses the order and that count. A line under the rows names the budgets with no
    period to count in the range. Where no budget is set, a sentence says where to set one.
    """

    info = card_info("budget")

    def __init__(self) -> None:
        super().__init__()
        p, t = BudgieApp.instance().palette, BudgieApp.instance().typo
        self._order = Order.MOST_USED
        self._count = Count.TOTAL
        self._context = CardContext([], None)

        options = self.options_button()
        options.setToolTip("How to order the budgets, and how to count those shorter than the period")
        menu = choice_menu(options, list(ORDERS), self._order, self._set_order)
        choice_menu(options, list(COUNT_CHOICES), self._count, self._set_count, menu=menu)
        # the count has no say over a free range, which always counts by periods
        self._count_actions = [a for a in menu.actions() if not a.isSeparator()][len(ORDERS):]

        muted = f"color: {p.text_muted}; font-size: {t.size_sm}pt; border: none;"
        self._message = QLabel("")
        self._message.setStyleSheet(muted)
        self._message.setWordWrap(True)
        self.body.addWidget(self._message)
        self._list = BudgetList()
        self._list.rowClicked.connect(self.showCategories)
        self.body.addWidget(self._list)
        self._left_out = QLabel("")
        self._left_out.setStyleSheet(muted)
        self._left_out.setWordWrap(True)
        self.body.addWidget(self._left_out)
        self.body.addStretch()

    def refresh(self, context: CardContext) -> None:
        """Measure every budget over the date range, or say why that cannot be done."""
        self._context = context
        rows = budget_rows(context.state, context.everything, context.undated, context.span, context.as_of, self._order,
                           context.data_span, self._count)
        left_out = unfollowed_note(context.state, context.span, context.as_of, context.data_span, self._count)
        for action in self._count_actions:
            action.setEnabled(context.span is not None and context.span.unit is not None)
        if not rows:
            self._say(empty_message(rows, left_out))
        else:
            self._message.hide()
            self._list.set_rows(rows)
            self._list.show()
            self._left_out.setText(left_out)
            self._left_out.setVisible(bool(left_out))

    def _say(self, text: str) -> None:
        """Show a sentence in place of the rows."""
        self._list.hide()
        self._left_out.hide()
        self._message.setText(text)
        self._message.show()

    def _set_count(self, count: Count) -> None:
        self._count = count
        self.refresh(self._context)

    def _set_order(self, order: Order) -> None:
        self._order = order
        self.refresh(self._context)


class TopExpensesCard(OverviewCard):
    """The expense categories that took the most money, as a ranked list; a click shows a category's transactions."""

    info = card_info("top_expenses")
    _CHOICES = (5, 8, 10)

    def __init__(self) -> None:
        super().__init__()
        self._n = 5
        self._context = CardContext([], None)

        options = self.options_button()
        options.setToolTip("How many categories to show")
        choice_menu(options, [(n, f"Top {n}") for n in self._CHOICES], self._n, self._set_n)

        self._list = RankedBarList(BudgieApp.instance().palette.expense)
        self._list.rowClicked.connect(self.showCategories)
        self.body.addWidget(self._list)
        self.body.addStretch()

    def refresh(self, context: CardContext) -> None:
        """Rank the expense magnitudes rolled up to category granularity."""
        self._context = context
        top = data.top_expense_lines(context.entries, self._n, context.view) if context.view is not None else []
        self._list.set_data([(name, value) for name, value, _ in top], [keys for _, _, keys in top])

    def _set_n(self, n: int) -> None:
        self._n = n
        self.refresh(self._context)


class RecentCard(OverviewCard):
    """The latest transactions of the set, with a link to all of them."""

    info = card_info("recent_transactions")
    _SHOWN = 5

    def __init__(self) -> None:
        super().__init__()
        view_all = QPushButton("View all →")
        view_all.setProperty("role", "ghost")
        view_all.setCursor(Qt.CursorShape.PointingHandCursor)
        view_all.clicked.connect(self.showAll)
        self.add_header_widget(view_all)

        self._list = RecentList()
        self.body.addWidget(self._list)

    def refresh(self, context: CardContext) -> None:
        """Show the entries with the latest dates."""
        self._list.set_data(nlargest(self._SHOWN, context.entries, key=lambda entry: entry.txn.date))


class HealthCard(OverviewCard):
    """Who filed the transactions of the set (the rules, a person, an import, nobody), and the commonest unmatched text."""

    info = card_info("categorization_health")

    def __init__(self) -> None:
        super().__init__()
        self._bars = HealthBars()
        self.body.addWidget(self._bars)

    def refresh(self, context: CardContext) -> None:
        """Count the entries by who filed them."""
        result = measures.health(context.entries)
        self._bars.set_data(result.counts, len(context.entries), result.unmatched)


#: The class of every card, by id. A card is on the Overview only when it is here and in ``logic.card_registry``.
CARD_TYPES: dict[str, type[OverviewCard]] = {
    cls.info.id: cls
    for cls in (CashFlowCard, CategoryPieCard, StreamsCard, MoversCard, BudgetCard, TopExpensesCard, RecentCard,
                HealthCard)}


def build_cards(ids: Iterable[str] = DEFAULT_ORDER) -> list[OverviewCard]:
    """Make the cards of the Overview.

    Parameters
    ----------
    ids : Iterable[str]
        The ids of the cards to make, in the order the grid shows them; the registry's order by default. An id that
        no card has (a card a later version dropped) and an id seen before are skipped.

    Returns
    -------
    list[OverviewCard]
        One new card for each id.
    """
    cards: list[OverviewCard] = []
    seen: set[str] = set()
    for card_id in ids:
        if card_id in CARD_TYPES and card_id not in seen:
            seen.add(card_id)
            cards.append(CARD_TYPES[card_id]())
    return cards


__all__ = ["BudgetCard", "CARD_TYPES", "CashFlowCard", "HealthCard", "MoversCard", "RecentCard", "StreamsCard",
           "TopExpensesCard", "build_cards"]
