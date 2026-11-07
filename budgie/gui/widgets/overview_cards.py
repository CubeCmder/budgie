"""
budgie/gui/widgets/overview_cards.py

The cards of the Overview grid, each one an ``OverviewCard``: the cash flow over time, the ranking of the expense
categories, the latest transactions and the health of the categorization. ``build_cards`` makes them in the order the
page shows them.
"""
from __future__ import annotations

from datetime import date
from heapq import nlargest

from PyQt5.QtCore import Qt, pyqtSlot
from PyQt5.QtWidgets import QHBoxLayout, QLabel, QPushButton

from budgie.analysis import measures
from budgie.analysis.entries import Entry
from budgie.gui.app import BudgieApp
from budgie.gui.logic import dashboard_data as data
from budgie.gui.widgets.category_pie import CategoryPieCard
from budgie.gui.widgets.dashboard_charts import GroupedBarChart, HealthBars, RankedBarList, RecentList
from budgie.gui.widgets.overview_card import CardContext, OverviewCard, choice_menu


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
    return [CashFlowCard(), CategoryPieCard(), TopExpensesCard(), RecentCard(), HealthCard()]


__all__ = ["CashFlowCard", "HealthCard", "RecentCard", "TopExpensesCard", "build_cards"]
