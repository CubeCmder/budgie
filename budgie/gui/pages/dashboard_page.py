"""
budgie/gui/pages/dashboard_page.py

Read-only dashboard (§3 of the design spec): answers "how did this period
go?" at a glance. The numbers come from ``dashboard_data``; this module draws them.

Layout (left to right): reused filter panel | content column, where the
content column stacks the topbar (title + Auto-categorize / Re-run), a row
of four stat cards (Income, Expenses, Savings, Net), and a fixed 2-column
card grid: periodic cash-flow chart, top expense categories, recent
transactions, and categorization health. The drag-and-drop flow grid is a
later iteration per the spec — v1 uses fixed slots.
"""
from __future__ import annotations

from datetime import date
from heapq import nlargest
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
    QActionGroup,
)
from PyQt5.QtCore import (
    Qt, pyqtSignal, pyqtSlot,
)

from budgie.analysis import measures
from budgie.gui.logic import dashboard_data as data
from budgie.gui.app import BudgieApp
from budgie.gui.widgets.menus import ShadowLessQMenu
from budgie.gui.widgets.set_line import SetLine
from budgie.gui.widgets.view_tabs import ViewTabs
from budgie.gui.widgets.layouts import side_panel_layout
from budgie.gui.logic.filter_state import scope_of
from budgie.gui.logic.money import fmt_money
from budgie.analysis.entries import CategoryView, Entry, build_entries
from budgie.gui.widgets.lazy import ReloadingPage
from budgie.gui.widgets.filter_panel import FilterPanel
from budgie.gui.widgets.dashboard_cards import DashboardCard, StatCard
from budgie.gui.widgets.dashboard_charts import GroupedBarChart, HealthBars, RankedBarList, RecentList
from budgie.gui.widgets.category_pie import CategoryPieCard
from budgie.ledger.records.categories import CategoryType
from budgie.ledger.state import LedgerState


# ── Formatting ─────────────────────────────────────────────────────────────────

# ── Stat cards ─────────────────────────────────────────────────────────────────



# ── Card chrome ────────────────────────────────────────────────────────────────



# ── Chart / meter widgets ──────────────────────────────────────────────────────















# ── Category breakdown pie ─────────────────────────────────────────────────────

















# ── Page ───────────────────────────────────────────────────────────────────────

class DashboardPage(ReloadingPage):
    """
    The read-only dashboard view (§3 of the design spec).

    Redraws from ``ProjectManager.stateChanged``. The reused
    ``FilterPanel`` scopes every stat card and grid card at once.

    Signals
    -------
    viewTransactions : pyqtSignal()
        Emitted by the Recent card's "View all" link; the main window
        switches to the Transactions page.
    showTransactionsFor : pyqtSignal(object)
        Set of category filter keys relayed from the breakdown pie; the
        main window switches to the Transactions page scoped to them.
    """

    viewTransactions = pyqtSignal()
    showTransactionsFor = pyqtSignal(object)
    showTransactionsInPeriod = pyqtSignal(object, object)      # first and last day (dates) of a clicked period

    _TOP_N_CHOICES = (5, 8, 10)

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
        self._period_mode = "monthly"
        self._period_bounds: list[tuple[date, date]] = []      # the dates of each group of the chart
        self._top_n = 5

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

        # Card grid (fixed slots for v1; flow layout is a later iteration)
        grid = QGridLayout()
        grid.setSpacing(s.spacing_md)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)

        grid.addWidget(self._build_chart_card(), 0, 0, 1, 2)
        grid.addWidget(self._build_pie_card(), 1, 0, 1, 2)
        grid.addWidget(self._build_top_card(), 2, 0)
        grid.addWidget(self._build_recent_card(), 2, 1)
        grid.addWidget(self._build_health_card(), 3, 0, 1, 2)
        body_layout.addLayout(grid)
        body_layout.addStretch()

        app.projects.projectChanged.connect(self._request_reload)
        app.projects.stateChanged.connect(self._request_reload)
        self._reload()

    # =========================================================================
    # Card builders
    # =========================================================================

    def _build_chart_card(self) -> DashboardCard:
        """Periodic cash-flow chart with a periodization options menu."""
        app = BudgieApp.instance()
        p, t = app.palette, app.typo
        card = DashboardCard("Cash flow")

        options = card.options_button()
        options.setToolTip("Periodization")
        menu = ShadowLessQMenu(options)
        group = QActionGroup(menu)
        group.setExclusive(True)
        for key, label in data.PERIOD_MODES:
            action = menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(key == self._period_mode)
            action.triggered.connect(lambda _, k=key: self._set_period_mode(k))
            group.addAction(action)
        options.setMenu(menu)

        # Legend: three fixed series, identity carried by dot + label
        # (text stays in muted ink, never the series color).
        legend = QHBoxLayout()
        legend.setSpacing(14)
        for name, color in (("Income", p.income), ("Expenses", p.expense),
                            ("Savings", p.savings)):
            item = QHBoxLayout()
            item.setSpacing(5)
            dot = QLabel("●")
            dot.setStyleSheet(
                f"color: {color}; font-size: {t.size_xs - 1}pt; border: none;"
            )
            item.addWidget(dot)
            lbl = QLabel(name)
            lbl.setStyleSheet(
                f"color: {p.text_muted}; font-size: {t.size_sm}pt; border: none;"
            )
            item.addWidget(lbl)
            legend.addLayout(item)
        legend.addStretch()
        card.body.addLayout(legend)

        self._chart = GroupedBarChart()
        self._chart.periodClicked.connect(self._on_period_clicked)
        card.body.addWidget(self._chart, stretch=1)
        return card

    def _build_pie_card(self) -> CategoryPieCard:
        """Navigable category-breakdown donut under the cash-flow chart."""
        self._pie_card = CategoryPieCard()
        self._pie_card.showTransactions.connect(self.showTransactionsFor)
        return self._pie_card

    def _build_top_card(self) -> DashboardCard:
        """Top expense categories with a count options menu."""
        card = DashboardCard("Top expense categories")
        options = card.options_button()
        options.setToolTip("How many categories to show")
        menu = ShadowLessQMenu(options)
        group = QActionGroup(menu)
        group.setExclusive(True)
        for n in self._TOP_N_CHOICES:
            action = menu.addAction(f"Top {n}")
            action.setCheckable(True)
            action.setChecked(n == self._top_n)
            action.triggered.connect(lambda _, k=n: self._set_top_n(k))
            group.addAction(action)
        options.setMenu(menu)

        self._top_list = RankedBarList(BudgieApp.instance().palette.expense)
        self._top_list.rowClicked.connect(self.showTransactionsFor)
        card.body.addWidget(self._top_list)
        card.body.addStretch()
        return card

    def _build_recent_card(self) -> DashboardCard:
        """Recent transactions with a "View all" pass-through link."""
        card = DashboardCard("Recent transactions")
        view_all = QPushButton("View all →")
        view_all.setProperty("role", "ghost")
        view_all.setCursor(Qt.PointingHandCursor)
        view_all.clicked.connect(self.viewTransactions.emit)
        card.add_header_widget(view_all)

        self._recent_list = RecentList()
        card.body.addWidget(self._recent_list)
        return card

    def _build_health_card(self) -> DashboardCard:
        """Categorization-source breakdown meters and unmatched chips."""
        card = DashboardCard("Categorization health")
        self._health = HealthBars()
        card.body.addWidget(self._health)
        return card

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
        scope = scope_of(self._panel.state())
        self._visible = scope.select(self._all_rows)
        self._set_line.set_entries(self._visible, len(self._all_rows))
        self._update_subtitle()
        self._update_stats()
        self._draw_chart()
        if self._view is not None:
            self._pie_card.set_rows(self._visible, self._view)
        self._update_top_categories()
        self._recent_list.set_data(nlargest(5, self._visible, key=lambda r: r.txn.date))
        self._update_health()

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

    def _update_stats(self) -> None:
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

    def _update_top_categories(self) -> None:
        """Rank expense magnitudes rolled up to category granularity."""
        top = data.top_expense_lines(self._visible, self._top_n, self._view) if self._view is not None else []
        self._top_list.set_data([(name, value) for name, value, _ in top], [keys for _, _, keys in top])

    def _update_health(self) -> None:
        result = measures.health(self._visible)
        self._health.set_data(result.counts, len(self._visible), result.unmatched)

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

    # =========================================================================
    # View toggles
    # =========================================================================

    def _set_period_mode(self, mode: str) -> None:
        self._period_mode = mode
        self._draw_chart()

    def _draw_chart(self) -> None:
        """Plot the periods of the set, and keep the dates of each group for a click."""
        self._chart.set_data(data.periodize(self._visible, self._period_mode))
        self._period_bounds = data.period_bounds(self._visible, self._period_mode)

    @pyqtSlot(int)
    def _on_period_clicked(self, index: int) -> None:
        """A group of the chart was clicked: list the transactions of that period."""
        if 0 <= index < len(self._period_bounds):
            self.showTransactionsInPeriod.emit(*self._period_bounds[index])

    def _set_top_n(self, n: int) -> None:
        self._top_n = n
        self._update_top_categories()
