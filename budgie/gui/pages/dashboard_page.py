"""
budgie/gui/pages/dashboard_page.py

Read-only dashboard (§3 of the design spec): answers "how did this period
go?" at a glance. The numbers come from ``dashboard_data``; this module draws them.

Layout (left to right): reused filter panel | content column | card store,
where the content column stacks the topbar (title + Auto-categorize / Re-run /
Customize), a row of four stat cards (Income, Expenses, Savings, Net), and a
2-column grid of cards. The page knows no card: it gives each one the set the
filters let through and relays what a card asks to show.

Which cards are in the grid, and in which order, is a ``Layout``
(``logic.dashboard_layout``) that the project keeps (``ProjectManager.view_setting``):
it is read when a project opens and written with every change, outside the
ledger (no undo step). "Customize" swaps the grid for a board of the cards
folded to their titles (``widgets.card_arranger``), where they are dragged to
another place, taken off and brought back from the store at the right; the
stat cards stay where they are. A card is made the first time it is shown and
kept; a card that is off the dashboard is hidden and not redrawn.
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
from budgie.gui.widgets.master_detail import hint_label
from budgie.gui.widgets.card_arranger import CardArranger, CardBoard, CardStore
from budgie.gui.logic.dashboard_layout import SETTING, Layout, decode, default_layout, encode, widths
from budgie.gui.logic.filter_state import data_span, scope_of, span_of, undated_scope
from budgie.gui.logic.money import fmt_money
from budgie.gui.logic.stat_changes import stat_changes
from budgie.analysis.entries import CategoryView, Entry, build_entries
from budgie.gui.widgets.lazy import ReloadingPage
from budgie.gui.widgets.filter_panel import FilterPanel
from budgie.gui.logic.card_grid import place
from budgie.gui.widgets.dashboard_cards import StatCard
from budgie.gui.widgets.overview_card import CardContext, OverviewCard
from budgie.gui.widgets.overview_cards import CARD_TYPES
from budgie.gui.style import painted_icon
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

        self._layout: Layout = default_layout()
        self._built: dict[str, OverviewCard] = {}      # every card made so far, by id; the hidden ones too
        self._cards: list[OverviewCard] = []           # the cards of the grid, in the order of the layout
        self._context: Optional[CardContext] = None    # what the cards last drew
        self._fresh: set[str] = set()                  # the ids of the cards that have drawn it
        self._arranging = False
        self._folded_filters = False                   # customize mode folded the filter panel away

        self._panel = FilterPanel()
        self._panel.changed.connect(self._apply)
        self._panel.applied.connect(self._request_reload)      # another page changed the shared filter
        column = side_panel_layout(self, self._panel)
        self._store = CardStore()
        root = self.layout()
        assert root is not None
        root.addWidget(self._store)                    # at the right of the content column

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

        auto_btn = self._auto_btn = QPushButton("Auto-categorize")
        auto_btn.setProperty("role", "primary")
        auto_btn.setCursor(Qt.PointingHandCursor)
        auto_btn.setIcon(app.icons.state_tinted("magic", p.on_accent, p.on_accent))
        auto_btn.setToolTip("Preview and apply automatic categorization")
        auto_btn.clicked.connect(self._auto_categorize)
        topbar.addWidget(auto_btn, alignment=Qt.AlignTop)

        rerun_btn = self._rerun_btn = QPushButton("Re-run")
        rerun_btn.setCursor(Qt.PointingHandCursor)
        rerun_btn.setIcon(app.icons.tinted("refresh", p.text_muted))
        rerun_btn.setToolTip("Reload data and recompute every card")
        rerun_btn.clicked.connect(self._reload)
        topbar.addWidget(rerun_btn, alignment=Qt.AlignTop)

        # Customize mode: "Customize" gives way to "Done" and the button of the card store
        self._customize_btn = QPushButton("Customize")
        self._customize_btn.setCursor(Qt.PointingHandCursor)
        self._customize_btn.setIcon(painted_icon("grid", p.text_muted))
        self._customize_btn.setToolTip("Choose the cards of the dashboard and their order")
        self._customize_btn.clicked.connect(self._customize)
        topbar.addWidget(self._customize_btn, alignment=Qt.AlignTop)

        self._done_btn = QPushButton("Done")
        self._done_btn.setProperty("role", "primary")
        self._done_btn.setCursor(Qt.PointingHandCursor)
        self._done_btn.setToolTip("Go back to the dashboard")
        self._done_btn.clicked.connect(self._finish)
        topbar.addWidget(self._done_btn, alignment=Qt.AlignTop)
        self._store_toggle = self._store.make_toggle()
        topbar.addWidget(self._store_toggle, alignment=Qt.AlignTop)

        column.addLayout(topbar)
        # Hidden only now: the buttons have a parent since the topbar is in the column
        self._done_btn.hide()
        self._store_toggle.hide()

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

        # Card grid: the cards of the layout, each in the cell that ``card_grid.place`` gives it
        self._grid_host = QWidget()
        grid = self._grid = QGridLayout(self._grid_host)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(s.spacing_md)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        body_layout.addWidget(self._grid_host)
        self._empty = hint_label(body_layout, "No card is on the dashboard. Press Customize to choose some.")
        self._empty.hide()

        # Customize mode: the same cards folded to their titles, in place of the grid
        self._arrange_host = QWidget()
        arrange = QVBoxLayout(self._arrange_host)
        arrange.setContentsMargins(0, 0, 0, 0)
        arrange.setSpacing(s.spacing_sm)
        note = QLabel("Drag a card to move it. Drop it on the list at the right, or press its ×, to take it off.")
        note.setWordWrap(True)
        note.setProperty("role", "muted")
        arrange.addWidget(note)
        self._board = CardBoard()
        arrange.addWidget(self._board)
        arrange.addStretch(1)
        # The stretch is the host's: with the board at its own height, the room under it would go to the stat cards
        body_layout.addWidget(self._arrange_host, stretch=1)
        self._arrange_host.hide()
        # A stretch of 1, not 0: with no card in the grid, a spacer of 0 leaves the spare room to the size policies,
        # and the stat cards above grew to fill it
        body_layout.addStretch(1)

        self._arranger = CardArranger(self._board, self._store, self)
        self._arranger.changed.connect(self._on_layout_changed)

        # The layout first: the reload that follows draws the cards of the new project, not of the last one
        app.projects.projectChanged.connect(self._on_project_changed)
        app.projects.projectChanged.connect(self._request_reload)
        app.projects.stateChanged.connect(self._request_reload)
        self._load_layout()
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
        # Only the cards of the dashboard draw; one that comes back later draws then (``_place_cards``)
        self._context = context
        self._fresh = set()
        for card in self._cards:
            card.refresh(context)
            self._fresh.add(card.info.id)

    # =========================================================================
    # The cards of the dashboard and customize mode
    # =========================================================================

    def is_arranging(self) -> bool:
        """Whether the page is in customize mode (the board of folded cards in place of the grid)."""
        return self._arranging

    def card_layout(self) -> Layout:
        """Which cards the dashboard shows, in order, and which were taken off."""
        return self._layout

    def _card(self, card_id: str) -> OverviewCard:
        """The card with an id, made the first time it is asked for."""
        card = self._built.get(card_id)
        if card is None:
            card = self._built[card_id] = CARD_TYPES[card_id]()
            card.showCategories.connect(self.showTransactionsFor)
            card.showPeriod.connect(self.showTransactionsInPeriod)
            card.showAll.connect(self.viewTransactions)
        return card

    def _place_cards(self) -> None:
        """Put the cards of the layout in the grid, hide the others and draw the ones that are behind."""
        shown = [card_id for card_id in self._layout.shown if card_id in CARD_TYPES]
        while self._grid.count():
            self._grid.takeAt(0)                       # the cards stay children of the host; only their cells go
        for card_id, card in self._built.items():
            if card_id not in shown:
                card.hide()
        self._cards = [self._card(card_id) for card_id in shown]
        for cell in place(widths(shown)):
            card = self._cards[cell.index]
            self._grid.addWidget(card, cell.row, cell.column, 1, cell.span)
            card.show()                                # after it has a parent, or it would be a window for a moment
            if self._context is not None and card.info.id not in self._fresh:
                card.refresh(self._context)
                self._fresh.add(card.info.id)
        self._empty.setVisible(not self._cards and not self._arranging)

    def _load_layout(self) -> None:
        """Take the layout that the open project keeps (the default one with no project, or with none kept)."""
        projects = BudgieApp.instance().projects
        self._layout = decode(projects.view_setting(SETTING))
        self._place_cards()
        self._arranger.set_layout(self._layout)
        self._customize_btn.setEnabled(projects.state is not None)      # a layout is kept in a project

    @pyqtSlot(object)
    def _on_project_changed(self, session: object) -> None:
        """Another project, or none: leave customize mode and show the dashboard that this one keeps."""
        self._set_arranging(False)
        self._context = None                           # the cards wait for the reload that follows
        self._fresh = set()
        self._load_layout()

    @pyqtSlot(object)
    def _on_layout_changed(self, layout: Layout) -> None:
        """The person arranged the cards: show the new layout and keep it with the project, at once."""
        self._layout = layout
        BudgieApp.instance().projects.set_view_setting(SETTING, encode(layout))
        self._place_cards()

    @pyqtSlot()
    def _customize(self) -> None:
        self._set_arranging(True)

    @pyqtSlot()
    def _finish(self) -> None:
        self._set_arranging(False)

    def _set_arranging(self, on: bool) -> None:
        """Go into customize mode or out of it.

        Parameters
        ----------
        on : bool
            ``True`` to fold the cards onto the board and open the card store; ``False`` to show the grid again.
        """
        if on == self._arranging:
            return
        self._arranging = on
        self._arranger.cancel()                        # a card in the hand goes back
        self._grid_host.setVisible(not on)
        self._arrange_host.setVisible(on)
        self._empty.setVisible(not self._cards and not on)
        for button in (self._auto_btn, self._rerun_btn, self._customize_btn):
            button.setVisible(not on)
        self._done_btn.setVisible(on)
        self._store_toggle.setVisible(on)
        self._store_toggle.setChecked(on)              # slides the store in, or away
        # The filters have no say in the order of the cards: their panel gives its room to the board and the store,
        # and comes back with the dashboard unless the person brought it back before
        if on:
            self._folded_filters = self._filter_toggle.isChecked()
            self._filter_toggle.setChecked(False)
        elif self._folded_filters:
            self._folded_filters = False
            self._filter_toggle.setChecked(True)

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
        counts = totals.counts
        accounts = {r.account.id for r in self._visible}

        self._stat_income.set_value(
            fmt_money(totals.counted(CategoryType.Income)),
            f"{counts[CategoryType.Income]} transactions",
        )
        self._stat_expenses.set_value(
            fmt_money(totals.counted(CategoryType.Expense)),
            f"{counts[CategoryType.Expense]} transactions",
        )
        self._stat_savings.set_value(
            fmt_money(totals.counted(CategoryType.Savings)),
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
