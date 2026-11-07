"""
budgie/gui/widgets/overview_cards.py

The cards of the Overview grid, each one an ``OverviewCard``: the figures against the span before, the cash flow over
time, the ranking of the expense categories, the latest transactions and the health of the categorization.
``build_cards`` makes them in the order the page shows them.
"""
from __future__ import annotations

from datetime import date
from heapq import nlargest

from PyQt5.QtCore import Qt, pyqtSlot
from PyQt5.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from budgie.analysis import measures
from budgie.analysis.compare import compare
from budgie.analysis.entries import Entry
from budgie.gui.app import BudgieApp
from budgie.gui.logic import dashboard_data as data
from budgie.gui.logic.compare_card import CompareRow, Tone, compare_rows, nothing_to_compare
from budgie.gui.logic.period_choice import compared_with
from budgie.gui.widgets.category_pie import CategoryPieCard
from budgie.gui.widgets.dashboard_charts import GroupedBarChart, HealthBars, RankedBarList, RecentList
from budgie.gui.widgets.overview_card import CardContext, OverviewCard, choice_menu


class _Tile(QWidget):
    """One figure of the comparison: its name, its value, the change and the value before."""

    def __init__(self, name: str) -> None:
        super().__init__()
        app = BudgieApp.instance()
        self._palette, self._typo = app.palette, app.typo
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(3)
        p, t = self._palette, self._typo
        self._name = self._label(name.upper(), p.text_hint, t.size_xs, t.weight_bold, "letter-spacing: 1.4px;")
        self._now = self._label("—", p.text_primary, t.size_h1 + 4, t.weight_bold)
        self._change = self._label("", p.text_muted, t.size_md, t.weight_semibold)
        self._before = self._label("", p.text_muted, t.size_sm, t.weight_normal)
        for label in (self._name, self._now, self._change, self._before):
            column.addWidget(label)
        column.addStretch()

    @staticmethod
    def _label(text: str, color: str, size: float, weight: int, extra: str = "") -> QLabel:
        label = QLabel(text)
        label.setStyleSheet(f"color: {color}; font-size: {size}pt; font-weight: {weight}; border: none; {extra}")
        return label

    def show_row(self, row: CompareRow) -> None:
        """Write a row: the change is green for good news, coral for bad, muted when nothing moved."""
        p, t = self._palette, self._typo
        color = {Tone.GOOD: p.income, Tone.BAD: p.expense, Tone.NEUTRAL: p.text_muted}[row.tone]
        self._name.setText(row.name.upper())
        self._now.setText(row.now)
        self._change.setText(f"{row.arrow} {row.change}".strip())
        self._change.setStyleSheet(f"color: {color}; font-size: {t.size_md}pt; font-weight: {t.weight_semibold};"
                                   f" border: none;")
        self._before.setText(row.before)


class CompareCard(OverviewCard):
    """Income, expenses and net for the date range of the filter, each with its change against the span before.

    A part of a period that is not over is set against the same part of the one before (12 days of March against 12 days
    of February). The title says what it is set against ("Compared with February 2026"). Where there is nothing to
    compare, a sentence says why instead of the figures.
    """

    columns = 2
    _NAMES = ("Income", "Expenses", "Net")
    _TITLE = "Compared with before"

    def __init__(self) -> None:
        super().__init__(self._TITLE)
        app = BudgieApp.instance()
        muted = f"color: {app.palette.text_muted}; font-size: {app.typo.size_sm}pt; border: none;"
        self._message = QLabel("")
        self._message.setStyleSheet(muted)
        self._message.setWordWrap(True)
        self.body.addWidget(self._message)

        self._tiles = [_Tile(name) for name in self._NAMES]
        self._strip = QWidget()
        row = QHBoxLayout(self._strip)
        row.setContentsMargins(0, 4, 0, 0)
        row.setSpacing(24)
        for tile in self._tiles:
            row.addWidget(tile, stretch=1)
        self.body.addWidget(self._strip)

    def refresh(self, context: CardContext) -> None:
        """Compare the span of the filter with the one before it, or say why that cannot be done."""
        why = nothing_to_compare(context.span, context.data_span, context.as_of)
        comparison = None
        if why is None and context.span is not None:
            comparison = compare(context.undated, context.span, context.as_of)
        if comparison is None or context.span is None:
            self.set_title(self._TITLE)
            self._strip.hide()
            self._message.setText(why or "There are no transactions to compare.")
            self._message.show()
            return
        before = compared_with(context.span.first, context.span.last, context.data_span, context.as_of)
        self.set_title(f"Compared with {before}" if before else self._TITLE)
        self._message.hide()
        for tile, row in zip(self._tiles, compare_rows(comparison)):
            tile.show_row(row)
        self._strip.show()


class CashFlowCard(OverviewCard):
    """Income, expenses and savings for every day, week or month of the set, as grouped bars.

    A click on a group shows the transactions of that period. The options button chooses the length of a period.
    """

    columns = 2

    def __init__(self) -> None:
        super().__init__("Cash flow")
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


class TopExpensesCard(OverviewCard):
    """The expense categories that took the most money, as a ranked list; a click shows a category's transactions."""

    columns = 1
    _CHOICES = (5, 8, 10)

    def __init__(self) -> None:
        super().__init__("Top expense categories")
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

    columns = 1
    _SHOWN = 5

    def __init__(self) -> None:
        super().__init__("Recent transactions")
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

    columns = 2

    def __init__(self) -> None:
        super().__init__("Categorization health")
        self._bars = HealthBars()
        self.body.addWidget(self._bars)

    def refresh(self, context: CardContext) -> None:
        """Count the entries by who filed them."""
        result = measures.health(context.entries)
        self._bars.set_data(result.counts, len(context.entries), result.unmatched)


def build_cards() -> list[OverviewCard]:
    """Make the cards of the Overview.

    Returns
    -------
    list[OverviewCard]
        One new card of each kind, in the order the grid shows them.
    """
    return [CompareCard(), CashFlowCard(), CategoryPieCard(), TopExpensesCard(), RecentCard(), HealthCard()]


__all__ = ["CashFlowCard", "CompareCard", "HealthCard", "RecentCard", "TopExpensesCard", "build_cards"]
