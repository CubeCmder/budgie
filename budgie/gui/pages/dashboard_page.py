"""
budgie/gui/pages/dashboard_page.py

Read-only dashboard (§3 of the design spec): answers "how did this period
go?" at a glance. The numbers come from ``dashboard_data``; this module draws them.

Layout (left to right): reused filter panel | content column, where the
content column stacks the topbar (title + Auto-categorize / Re-run), a row
of four stat cards (Income, Expenses, Savings, Net), and a 2-column grid of
cards (``overview_cards.build_cards``). The page knows no card: it gives each
one the set the filters let through and relays what a card asks to show. The
drag-and-drop flow grid is a later iteration per the spec.
"""
from __future__ import annotations

from datetime import date
from typing import Optional

from PyQt5.QtWidgets import (
    QWidget,
    QFrame,
    QVBoxLayout,
    QHBoxLayout,
    QGridLayout,
    QLabel,
    QPushButton,
    QScrollArea,
)
from PyQt5.QtCore import (
    Qt, pyqtSignal, pyqtSlot,
)

from budgie.analysis import measures
from budgie.gui.app import BudgieApp
from budgie.gui.widgets.set_line import SetLine
from budgie.gui.widgets.view_tabs import ViewTabs
from budgie.gui.widgets.layouts import side_panel_layout
from budgie.gui.logic.filter_state import data_span, scope_of, span_of, undated_scope
from budgie.gui.logic.money import fmt_money
from budgie.gui.logic.stat_changes import stat_changes
from budgie.analysis.entries import CategoryView, Entry, build_entries
from budgie.gui.widgets.lazy import ReloadingPage
from budgie.gui.widgets.filter_panel import FilterPanel
from budgie.gui.logic.card_grid import place
from budgie.gui.widgets.dashboard_cards import StatCard
from budgie.gui.widgets.overview_card import CardContext, OverviewCard
from budgie.gui.widgets.overview_cards import build_cards
from budgie.ledger.records.categories import CategoryType
from budgie.ledger.state import LedgerState


class DashboardPage(ReloadingPage):
    """
    The read-only dashboard view (§3 of the design spec).

    Redraws from ``ProjectManager.stateChanged``. The reused
    ``FilterPanel`` scopes every stat card and grid card at once.

    Signals
    -------
    viewTransactions : pyqtSignal()
        A card asked to show all transactions (the Recent card's "View all" link); the main window
        switches to the Transactions page.
    showTransactionsFor : pyqtSignal(object)
        Set of category filter keys relayed from a card (the pie, the ranking); the
        main window switches to the Transactions page scoped to them.
    showTransactionsInPeriod : pyqtSignal(object, object)
        The first and last day of a period that a card asked to show.
    """

    viewTransactions = pyqtSignal()
    showTransactionsFor = pyqtSignal(object)
    showTransactionsInPeriod = pyqtSignal(object, object)      # first and last day (dates) of a clicked period

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        app = BudgieApp.instance()
        p = app.palette
        t = app.typo
        s = app.sizing
        self._p = p

        self._state: Optional[LedgerState] = None
        self._view: Optional[CategoryView] = None
        self._all_rows: list[Entry] = []
        self._visible: list[Entry] = []
        self._data_span: Optional[tuple[date, date]] = None

        self._panel = FilterPanel()
        self._panel.changed.connect(self._apply)
        self._panel.applied.connect(self._request_reload)      # another page changed the shared filter
        column = side_panel_layout(self, self._panel)

        # Topbar
        topbar = QHBoxLayout()
        topbar.setSpacing(s.spacing_sm)
        self._filter_toggle = self._panel.make_toggle()
        topbar.addWidget(self._filter_toggle, alignment=Qt.AlignTop)

        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        self._tabs = ViewTabs("overview")      # the title: switches to the transactions of the same set
        title_box.addWidget(self._tabs)
        self._subtitle = QLabel("No project open")
        self._subtitle.setProperty("role", "page-subtitle")
        title_box.addWidget(self._subtitle)
        topbar.addLayout(title_box)
        topbar.addStretch()

        auto_btn = QPushButton("Auto-categorize")
        auto_btn.setProperty("role", "primary")
        auto_btn.setCursor(Qt.PointingHandCursor)
        auto_btn.setIcon(app.icons.state_tinted("magic", p.on_accent, p.on_accent))
        auto_btn.setToolTip("Preview and apply automatic categorization")
        auto_btn.clicked.connect(self._auto_categorize)
        topbar.addWidget(auto_btn, alignment=Qt.AlignTop)

        rerun_btn = QPushButton("Re-run")
        rerun_btn.setCursor(Qt.PointingHandCursor)
        rerun_btn.setIcon(app.icons.tinted("refresh", p.text_muted))
        rerun_btn.setToolTip("Reload data and recompute every card")
        rerun_btn.clicked.connect(self._reload)
        topbar.addWidget(rerun_btn, alignment=Qt.AlignTop)

        column.addLayout(topbar)

        self._set_line = SetLine()      # what the filter lets through, and what it adds up to
        column.addWidget(self._set_line)

        # Scrollable body: stat row + card grid
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body = QWidget()
        body.setObjectName("dash_body")
        scroll.setStyleSheet(
            "QScrollArea {background: transparent;}"
            "#dash_body {background: transparent;}"
        )
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(0, s.spacing_sm, 6, 0)
        body_layout.setSpacing(s.spacing_md)
        scroll.setWidget(body)
        column.addWidget(scroll, stretch=1)

        # Stat cards: Income, Expenses, Savings, Net (near-black — it can
        # move either direction, so it carries no fixed semantic color).
        stat_row = QHBoxLayout()
        stat_row.setSpacing(s.spacing_md)
        self._stat_income = StatCard("Income", p.income)
        self._stat_expenses = StatCard("Expenses", p.expense)
        self._stat_savings = StatCard("Savings", p.savings)
        self._stat_net = StatCard("Net", p.text_primary)
        for card in (self._stat_income, self._stat_expenses,
                     self._stat_savings, self._stat_net):
            stat_row.addWidget(card, stretch=1)
        body_layout.addLayout(stat_row)

        # Card grid (the cards flow left to right; drag-and-drop is a later iteration)
        grid = self._grid = QGridLayout()
        grid.setSpacing(s.spacing_md)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)

        self._cards: list[OverviewCard] = build_cards()
        for card, (row, column, span) in zip(self._cards, place([card.columns for card in self._cards])):
            grid.addWidget(card, row, column, 1, span)
            card.showCategories.connect(self.showTransactionsFor)
            card.showPeriod.connect(self.showTransactionsInPeriod)
            card.showAll.connect(self.viewTransactions)
        body_layout.addLayout(grid)
        body_layout.addStretch()

        app.projects.projectChanged.connect(self._request_reload)
        app.projects.stateChanged.connect(self._request_reload)
        self._reload()

    # =========================================================================
    # Data loading
    # =========================================================================

    @pyqtSlot()
    def _reload(self) -> None:
        """Rebuild the row model and filter-panel data from the project's current ledger."""
        self._state = BudgieApp.instance().projects.state
        if self._state is None:
            self._all_rows, self._view = [], None
        else:
            self._all_rows = build_entries(self._state)
            self._view = CategoryView(self._state)
        self._data_span = data_span(self._all_rows)
        persons = sorted(self._state.persons.values(), key=lambda person: person.name.lower()) if self._state else []
        groups = self._view.groups() if self._view else []
        self._panel.blockSignals(True)
        self._panel.set_data(self._all_rows, persons, groups, list(self._state.accounts.values()) if self._state else [],
                              list(self._state.groups.values()) if self._state else [])
        self._panel.blockSignals(False)
        self._apply()

    # =========================================================================
    # Aggregation / card refresh
    # =========================================================================

    def _apply(self) -> None:
        """Re-filter and recompute every stat card and grid card."""
        state = self._panel.state()
        self._visible = scope_of(state).select(self._all_rows)
        self._set_line.set_entries(self._visible, len(self._all_rows))
        self._update_subtitle()
        context = CardContext(self._visible, self._view, undated_scope(state).select(self._all_rows),
                              span_of(state, self._data_span), self._data_span, date.today(), self._state,
                              self._all_rows)
        self._update_stats(context)
        for card in self._cards:
            card.refresh(context)

    def _update_subtitle(self) -> None:
        if self._state is None:
            self._subtitle.setText("No project open")
            return
        total, pct = measures.categorized_share(self._visible)
        self._subtitle.setText(f"{pct:.0f}% categorized" if total else "")      # the set line has the count

    def focus_group(self, group_id) -> None:
        """Show only one group, with every other filter cleared.

        Parameters
        ----------
        group_id : GroupId
            The group; the page must already know it (it is shown first, so a stale page has caught up).
        """
        self._panel.focus_group(group_id)

    def _update_stats(self, context: CardContext) -> None:
        """Write the figures of the stat cards, and how each moved against the span before when the range allows it."""
        totals = measures.flow_totals(self._visible)
        sums, counts = totals.sums, totals.counts
        accounts = {r.account.id for r in self._visible}

        self._stat_income.set_value(
            fmt_money(sums[CategoryType.Income]),
            f"{counts[CategoryType.Income]} transactions",
        )
        self._stat_expenses.set_value(
            fmt_money(sums[CategoryType.Expense]),
            f"{counts[CategoryType.Expense]} transactions",
        )
        self._stat_savings.set_value(
            fmt_money(sums[CategoryType.Savings]),
            f"{counts[CategoryType.Savings]} transactions",
        )
        plural = "account" if len(accounts) == 1 else "accounts"
        self._stat_net.set_value(
            fmt_money(totals.net, signed=True),
            f"income − expenses · {len(accounts)} {plural}",
        )

        found = stat_changes(context.undated, context.span, context.data_span, context.as_of)
        against = found.against if found else ""
        for name, card in (("Income", self._stat_income), ("Expenses", self._stat_expenses), ("Net", self._stat_net)):
            card.set_change(found.rows[name] if found else None, against)

    # =========================================================================
    # Actions
    # =========================================================================

    def _auto_categorize(self) -> None:
        """Preview the categorizer's changes; apply only after confirmation."""
        if self._state is None:
            return
        # Imported here to keep page start-up light.
        from budgie.gui.dialogs.categorize_preview import auto_categorize
        def applied(changed: int) -> None:
            base = self._subtitle.text().split("  —")[0]
            self._subtitle.setText(f"{base}  — auto-categorized {changed} transaction(s)")
        auto_categorize(self.window(), applied)
