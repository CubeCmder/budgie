"""
budgie/gui/pages/transactions_page.py

Transactions working view: animated filter panel, card list with
multi-select and a context menu, sort/density toggles, auto-categorize.

Layout (left to right): filter panel | content column, where the content
column stacks the topbar (title + actions), a subheader (live count +
sort/density icon toggles), and the scrollable card list.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from typing import Callable, Optional
from uuid import uuid4

from PyQt5.QtWidgets import (
    QWidget,
    QFrame,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QToolButton,
    QDialog,
    QScrollArea,
    QMenu,
    QActionGroup,
    QMessageBox,
)
from PyQt5.QtCore import (
    Qt, QSize, QTimer, pyqtSignal, pyqtSlot,
)
from PyQt5.QtGui import QCursor

from budgie.ledger.records.categorization import Categorization
from budgie.gui.app import BudgieApp
from budgie.gui.dialogs.category_picker import CategoryPicker
from budgie.gui.dialogs.group_dialogs import GroupDialog, name_taken, next_group_color
from budgie.gui.widgets.menus import ShadowLessQMenu
from budgie.ledger.grouping import add_to_group, create_group_with, remove_from_group
from budgie.ledger.records.groups import GroupRecord
from budgie.analysis.entries import CategoryView, Entry, Precision, build_entries
from budgie.gui.style import painted_icon
from budgie.ledger.accounts import account_labels
from budgie.ledger.ids import CategoryId, TransactionId
from budgie.ledger.records.account import AccountRecord
from budgie.gui.logic.filter_state import scope_of
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.state import LedgerState
from budgie.utils.timeutil import as_utc
from budgie.gui.widgets.layouts import side_panel_layout
from budgie.gui.widgets.transaction_card import TransactionCard
from budgie.gui.widgets.filter_panel import FilterPanel
from budgie.gui.dialogs.transaction_editor import TransactionEditor
from budgie.gui.widgets.lazy import ReloadingPage
from budgie.gui.widgets.set_line import SetLine
from budgie.gui.widgets.view_tabs import ViewTabs
from budgie.gui.widgets.layouts import clear_layout
from budgie.gui.logic.drill import Drill, drill_criteria, period_text
from budgie.gui.widgets.edits import apply_or_warn







# ── Small display widgets ──────────────────────────────────────────────────────







# ── Transaction card ───────────────────────────────────────────────────────────



# ── Filter widgets ─────────────────────────────────────────────────────────────






# ── Transaction editor ─────────────────────────────────────────────────────────



# ── Page ───────────────────────────────────────────────────────────────────────

@dataclass
class _Anchor:
    """Where the user was in the list, so that a rebuild can bring the user back to the same transactions.

    Attributes
    ----------
    ids : list
        The ids of the rows, in the order the list had.
    row : int
        The row at the top of the view.
    offset : int
        How far into that row the view starts, in pixels.
    heights : dict
        The measured height of the rows that were measured, by row id (the rows keep their height after an edit).
    """

    ids: list
    row: int
    offset: int
    heights: dict


class TransactionsPage(ReloadingPage):
    """
    The transactions working view (§2 of the design spec).

    Redraws from ``ProjectManager.stateChanged``; every edit (categorize, clear, delete, import,
    auto-categorize) is a change of the project, so it is saved and can be undone.
    """

    backRequested = pyqtSignal()      # the user left a drill (the Return button)

    # A card is a whole widget tree: about 1 ms to build, and more to lay out and paint, a cost that grows with the
    # number of cards in the list. So the list keeps a window of cards: the first ``_FIRST`` when it is built, a few
    # (``_CHUNK``) more each time the view comes near an end of the window, and the cards that are far from the view
    # are dropped. The rows without a card keep their room as a blank above and a blank below the window, of the
    # measured height of each row (``_heights``) or, for a row that never had a card, the average. The scrollbar so
    # stands for the whole list: its range and its handle do not change as the user scrolls, and dragging the handle
    # anywhere moves the window to the rows there.
    _FIRST = 30
    _CHUNK = 6
    _MAX_DRAWN = 90
    _SETTLE_MS = 60       # a drag of the handle moves the window once it has stopped for this long

    _SORTS = [
        ("date_desc",   "Date (newest first)"),
        ("date_asc",    "Date (oldest first)"),
        ("amount_desc", "Amount (largest first)"),
        ("amount_asc",  "Amount (smallest first)"),
        ("category",    "Category"),
        ("source",      "Source"),
    ]

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        app = BudgieApp.instance()
        p = app.palette
        s = app.sizing
        icons = app.icons
        self._p = p

        self._state: Optional[LedgerState] = None
        self._all_rows: list[Entry] = []
        self._visible: list[Entry] = []
        self._shown = 0               # the window ends before this row; the rows from it on are the blank below
        self._lo = 0                  # the first row that has a card; the rows before it are the blank above
        self._heights: dict[int, int] = {}      # the measured height of each row that had a card
        self._height_sum = 0
        self._avg = 60.0              # a guess for the rows that never had a card, then the mean of the measured ones
        self._top = QWidget()         # the blank above the window (replaced with the list)
        self._bottom = QWidget()      # the blank below it
        self._show_account = False
        self._settle = QTimer(self)
        self._settle.setSingleShot(True)
        self._settle.setInterval(self._SETTLE_MS)
        self._settle.timeout.connect(self._on_settled)
        self._pending_value: Optional[int] = None     # where to put the scrollbar once the layout has its new range
        self._top_next = False                        # the next rebuild starts from the top (another project)
        self._cards: list[TransactionCard] = []
        self._selected_ids: set[TransactionId] = set()
        self._anchor_index: Optional[int] = None
        self._sort_key = "date_desc"
        self._compact = False
        self._picker = CategoryPicker(self)
        self._picker.chosen.connect(self._on_picker_chosen)
        self._picker_pending: list[TransactionId] = []
        self._drill: Optional[Drill] = None       # what the user clicked on the Overview, on top of the filter
        self._drill_label = ""
        self._note = ""                           # the result of the last import or auto-categorize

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
        self._tabs = ViewTabs("transactions")      # the title: switches to the overview of the same set
        title_box.addWidget(self._tabs)
        self._back = QToolButton()                 # in a drill the tabs give way to the way back
        self._back.setText("← Overview")
        self._back.setProperty("role", "view-tab")
        self._back.setProperty("back", True)       # a heading that is a button: muted, dark under the mouse
        self._back.setCursor(Qt.PointingHandCursor)
        self._back.setToolTip("Back to the overview")
        self._back.clicked.connect(self.backRequested)
        self._back.setVisible(False)
        title_box.addWidget(self._back, alignment=Qt.AlignLeft)
        self._subtitle = QLabel("")
        self._subtitle.setProperty("role", "page-subtitle")
        self._subtitle.setVisible(False)
        title_box.addWidget(self._subtitle)
        topbar.addLayout(title_box)
        topbar.addStretch()

        new_btn = QPushButton("New")
        new_btn.setToolTip("New transaction")
        new_btn.setCursor(Qt.PointingHandCursor)
        new_btn.setIcon(painted_icon("plus", p.text_muted))
        new_btn.clicked.connect(self._new_transaction)
        topbar.addWidget(new_btn, alignment=Qt.AlignTop)

        auto_btn = QPushButton("Auto-categorize")
        auto_btn.setProperty("role", "primary")
        auto_btn.setCursor(Qt.PointingHandCursor)
        auto_btn.setIcon(icons.state_tinted('magic', p.on_accent, p.on_accent))
        auto_btn.setToolTip("Preview and apply automatic categorization")
        auto_btn.clicked.connect(self._auto_categorize)
        topbar.addWidget(auto_btn, alignment=Qt.AlignTop)
        self._auto_btn = auto_btn

        import_btn = QPushButton("Import CSV")
        import_btn.setCursor(Qt.PointingHandCursor)
        import_btn.setIcon(painted_icon("folder", p.text_muted))
        import_btn.clicked.connect(self._import_csv)
        topbar.addWidget(import_btn, alignment=Qt.AlignTop)

        column.addLayout(topbar)

        self._set_line = SetLine()      # what the filter lets through, and what it adds up to
        column.addWidget(self._set_line)

        # Subheader: live count + sort/density toggles
        subheader = QHBoxLayout()
        self._count_lbl = QLabel("")
        self._count_lbl.setStyleSheet(
            f"color: {p.text_muted}; font-size: {app.typo.size_sm}pt;"
        )
        subheader.addWidget(self._count_lbl)
        subheader.addStretch()

        sort_btn = QToolButton()
        sort_btn.setProperty("role", "tool")
        sort_btn.setIcon(painted_icon("sort", p.text_muted))
        sort_btn.setIconSize(QSize(s.icon_sm, s.icon_sm))
        sort_btn.setCursor(Qt.PointingHandCursor)
        sort_btn.setToolTip("Sort")
        sort_btn.setPopupMode(QToolButton.InstantPopup)
        sort_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        sort_menu = ShadowLessQMenu(sort_btn)
        sort_group = QActionGroup(sort_menu)
        sort_group.setExclusive(True)
        for key, label in self._SORTS:
            action = sort_menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(key == self._sort_key)
            action.triggered.connect(lambda _, k=key: self._set_sort(k))
            sort_group.addAction(action)
        sort_btn.setMenu(sort_menu)
        subheader.addWidget(sort_btn)

        density_btn = QToolButton()
        density_btn.setProperty("role", "tool")
        density_btn.setIcon(painted_icon("rows", p.text_muted))
        density_btn.setIconSize(QSize(s.icon_sm, s.icon_sm))
        density_btn.setCheckable(True)
        density_btn.setCursor(Qt.PointingHandCursor)
        density_btn.setToolTip("Compact density")
        density_btn.toggled.connect(self._set_compact)
        subheader.addWidget(density_btn)

        column.addLayout(subheader)

        # Card list
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        list_widget = QWidget()
        list_widget.setObjectName('txn_list')
        scroll.setStyleSheet("QScrollArea {background: transparent;}"
                             "#txn_list {background: transparent;}")
        self._list_layout = QVBoxLayout(list_widget)
        self._list_layout.setContentsMargins(0, 0, 6, 0)
        self._list_layout.setSpacing(6)
        scroll.setWidget(list_widget)
        column.addWidget(scroll, stretch=1)
        self._scroll = scroll
        scroll.verticalScrollBar().valueChanged.connect(self._on_scrolled)
        scroll.verticalScrollBar().rangeChanged.connect(self._on_scroll_range)     # the layout settles after a draw
        scroll.verticalScrollBar().sliderReleased.connect(self._on_settled)

        app.projects.projectChanged.connect(self._on_project_changed)
        app.projects.stateChanged.connect(self._request_reload)
        self._reload()

    # =========================================================================
    # Data loading
    # =========================================================================

    @pyqtSlot(object)
    def _on_project_changed(self, session) -> None:
        self._selected_ids.clear()
        self._anchor_index = None
        self._top_next = True
        self._request_reload()

    @pyqtSlot()
    def _reload(self) -> None:
        """Rebuild the row model and filter-panel data from the project's current ledger."""
        self._state = BudgieApp.instance().projects.state
        self._all_rows = [] if self._state is None else build_entries(self._state)
        self._note = ""
        self._refresh_subtitle()
        persons = sorted(self._state.persons.values(), key=lambda person: person.name.lower()) if self._state else []
        groups = CategoryView(self._state).groups() if self._state else []
        self._panel.blockSignals(True)
        self._panel.set_data(self._all_rows, persons, groups, list(self._state.accounts.values()) if self._state else [],
                              list(self._state.groups.values()) if self._state else [])
        self._panel.blockSignals(False)
        keep, self._top_next = not self._top_next, False
        self._apply(keep_position=keep)

    # =========================================================================
    # Filtering / sorting / list build
    # =========================================================================

    def _sorted(self, rows: list[Entry]) -> list[Entry]:
        key = self._sort_key
        if key == "date_desc":
            return sorted(rows, key=lambda r: r.txn.date, reverse=True)
        if key == "date_asc":
            return sorted(rows, key=lambda r: r.txn.date)
        if key == "amount_desc":
            return sorted(rows, key=lambda r: abs(r.txn.amount), reverse=True)
        if key == "amount_asc":
            return sorted(rows, key=lambda r: abs(r.txn.amount))
        if key == "category":
            # Uncategorized rows sink to the bottom.
            return sorted(rows, key=lambda r: (not r.is_categorized, r.path_text))
        if key == "source":
            order = {"review": 0, "manual": 1, "auto": 2}
            return sorted(rows, key=lambda r: min(
                order.get(c, 9) for c in r.statuses
            ))
        return rows

    def _apply(self, keep_position: bool = True) -> None:
        """Re-filter, re-sort, and rebuild the visible card list.

        Parameters
        ----------
        keep_position : bool
            ``True`` (default) brings the view back to the transactions it showed (an edit, a change of the filter);
            ``False`` starts from the top (a new sort, a drill, another project).
        """
        anchor = self._anchor() if keep_position else None
        scope = scope_of(self._panel.state())
        if self._drill is not None:
            scope = scope.and_(*drill_criteria(self._drill, self._panel.leaf_keys))
        visible = scope.select(self._all_rows)
        self._visible = self._sorted(visible)
        self._set_line.set_entries(visible, len(self._all_rows))

        # Drop selections that fell out of view.
        visible_ids = {r.id for r in self._visible}
        self._selected_ids &= visible_ids

        need_review = sum(1 for r in self._visible if r.needs_review)
        self._count_lbl.setText(f"{need_review} need review" if need_review else "")     # the set line has the count
        self._rebuild_cards(anchor)

    def _anchor(self) -> Optional[_Anchor]:
        """Where the view is now, as the transaction at its top and how far into it (``None`` for an empty list)."""
        if not self._visible or not self._cards:
            return None
        value = self._scroll.verticalScrollBar().value()
        row = min(self._row_at(value), len(self._visible) - 1)
        gap = self._list_layout.spacing()
        top = self._room(0, row) + (gap if row > 0 else 0)
        return _Anchor([r.id for r in self._visible], row, max(0, value - top),
                       {self._visible[i].id: h for i, h in self._heights.items() if i < len(self._visible)})

    def _rebuild_cards(self, anchor: Optional[_Anchor] = None, keep_heights: bool = True) -> None:
        """Rebuild the cards from the rows that are visible.

        Parameters
        ----------
        anchor : _Anchor, optional
            Where the user was. The view comes back to the same transaction, or when it is gone to the next one that is
            left (else the one before it). Without it the list starts from the top.
        keep_heights : bool
            Whether the measured heights of the rows that remain are still true (not after a change of density).
        """
        host = self._list_layout.parentWidget()
        host.setUpdatesEnabled(False)       # no half-built list is painted
        try:
            self._fill_cards(anchor, keep_heights)
        finally:
            host.setUpdatesEnabled(True)

    @staticmethod
    def _surviving_row(anchor: _Anchor, row_of: dict) -> Optional[int]:
        """The new row of the anchor's transaction, else of the next one that is still listed, else of the one before."""
        for ids in (anchor.ids[anchor.row:], reversed(anchor.ids[:anchor.row])):
            for entry_id in ids:
                if entry_id in row_of:
                    return int(row_of[entry_id])
        return None

    def _fill_cards(self, anchor: Optional[_Anchor] = None, keep_heights: bool = True) -> None:
        """Replace the cards of the list by the ones of the rows that are visible, around the anchor (else from the top)."""
        bar = self._scroll.verticalScrollBar()
        clear_layout(self._list_layout)
        self._cards = []
        self._shown = self._lo = 0
        self._heights = {}
        self._height_sum = 0
        self._pending_value = None
        row_of = {r.id: i for i, r in enumerate(self._visible)}
        if anchor is not None and keep_heights:
            for entry_id, height in anchor.heights.items():
                if entry_id in row_of:
                    self._record(row_of[entry_id], height)

        self._show_account = len({r.account.id for r in self._all_rows}) > 1
        self._list_layout.setSpacing(3 if self._compact else 6)

        if not self._visible:
            hint = QLabel(
                "No project open" if self._state is None else "No matching transactions"
            )
            hint.setAlignment(Qt.AlignCenter)
            hint.setStyleSheet(
                f"color: {self._p.text_hint};"
                f" font-size: {BudgieApp.instance().typo.size_lg}pt;"
            )
            self._list_layout.addSpacing(60)
            self._list_layout.addWidget(hint)
            self._list_layout.addStretch()
            return

        self._top = QWidget()                   # first: the room of the rows above the window
        self._top.setVisible(False)
        self._list_layout.addWidget(self._top)
        self._bottom = QWidget()                # then the room of the rows below it
        self._bottom.setVisible(False)
        self._list_layout.addWidget(self._bottom)
        self._list_layout.addStretch()          # last: the cards go in between the blanks

        if not self._heights:                   # nothing measured: guess from a card of this density
            probe = self._make_card(0)
            self._avg = float(max(24, probe.sizeHint().height()))
            probe.deleteLater()

        target = None                           # where the scrollbar goes: the anchor's row, or the top
        row = None if anchor is None else self._surviving_row(anchor, row_of)
        if row is not None:
            gap = self._list_layout.spacing()
            offset = anchor.offset if anchor.ids[anchor.row] in row_of else 0       # only if it is still the same row
            target = self._room(0, row) + (gap if row > 0 else 0) + offset
            start = self._row_at(max(0, target - max(600, int(bar.pageStep() * 1.5)) // 2))
            self._lo = self._shown = max(0, min(start, len(self._visible) - self._FIRST))
        self._draw(self._FIRST)
        self._set_blanks()
        bar.blockSignals(True)
        bar.setValue(0 if target is None else target)
        bar.blockSignals(False)
        if target is not None:
            self._pending_value = target        # the layout has not run: the range may still be the old one
            QTimer.singleShot(0, self._restore_scroll)

    @pyqtSlot()
    def _restore_scroll(self) -> None:
        """Put the scrollbar where the rebuild wanted it, now that the layout has the range of the new list."""
        if self._pending_value is not None:
            bar = self._scroll.verticalScrollBar()
            bar.setValue(min(self._pending_value, bar.maximum()))
            self._pending_value = None

    def _make_card(self, index: int) -> TransactionCard:
        """The card of one visible row."""
        entry = self._visible[index]
        card = TransactionCard(entry, compact=self._compact, show_account=self._show_account)
        card.index = index
        card.pressed.connect(self._on_card_pressed)
        card.checkToggled.connect(self._on_card_checked)
        card.editRequested.connect(self._on_card_edit)
        card.categorizeRequested.connect(self._on_card_categorize)
        if entry.id in self._selected_ids:
            card.set_selected(True)
        return card

    def _draw(self, count: int) -> None:
        """Draw the next ``count`` cards after the ones that are drawn (fewer when the rows run out)."""
        stop = min(self._shown + count, len(self._visible))
        for index in range(self._shown, stop):
            card = self._make_card(index)
            self._list_layout.insertWidget(self._list_layout.count() - 2, card)      # before the lower blank and the stretch
            self._cards.append(card)
        self._shown = stop

    def _draw_above(self, count: int) -> None:
        """Draw the ``count`` rows just above the window again (fewer at the top of the list)."""
        start = max(0, self._lo - count)
        for index in range(self._lo - 1, start - 1, -1):
            card = self._make_card(index)
            self._list_layout.insertWidget(1, card)
            self._cards.insert(0, card)
        self._lo = start

    # ── The blanks and the heights ───────────────────────────────────────────

    def _record(self, row: int, height: int) -> None:
        """Remember the measured height of a row, and with it the average that stands for the rows never measured."""
        self._height_sum += height - self._heights.get(row, 0)
        self._heights[row] = height
        self._avg = self._height_sum / len(self._heights)

    def _measure(self) -> None:
        """Measure the cards. The hint is the height the layout gives a card, and it does not wait for the layout to run
        (the geometry of a card that was just added is not up to date, so positions are worked out from the heights)."""
        for card in self._cards:
            self._record(card.index, card.sizeHint().height())

    def _height_of(self, row: int) -> float:
        """The height of a row: measured, or the average when it never had a card."""
        return self._heights.get(row, self._avg)

    def _room(self, first: int, stop: int) -> int:
        """The height that the rows ``first`` to ``stop - 1`` take in the list when each is followed by the gap (the
        first one is not preceded by it: the layout puts a gap before the blank)."""
        if stop <= first:
            return 0
        gap = self._list_layout.spacing()
        return int(round(sum(self._height_of(row) for row in range(first, stop)) + gap * (stop - first - 1)))

    def _set_blanks(self) -> None:
        """Size the two blanks so that every card is where it would be if every row had a card."""
        self._top.setVisible(self._lo > 0)
        if self._lo > 0:
            self._top.setFixedHeight(self._room(0, self._lo))
        rest = len(self._visible) > self._shown
        self._bottom.setVisible(rest)
        if rest:
            self._bottom.setFixedHeight(self._room(self._shown, len(self._visible)))

    def _row_at(self, y: int) -> int:
        """The row that is at height ``y`` of the whole list, from the heights known and the average for the rest."""
        gap = self._list_layout.spacing()
        top = 0.0
        for row in range(len(self._visible)):
            top += self._height_of(row) + gap
            if top > y:
                return row
        return len(self._visible) - 1

    # ── The window ───────────────────────────────────────────────────────────

    def _drop(self, cards: list[TransactionCard]) -> None:
        """Take cards out of the list for good (their rows keep their room in a blank)."""
        for card in cards:
            self._list_layout.removeWidget(card)
            card.hide()
            card.setParent(None)
            card.deleteLater()

    def _rewindow(self, row: int) -> None:
        """Put the window at ``row``: the cards are dropped and the first batch from ``row`` is drawn."""
        self._drop(self._cards)
        self._cards = []
        row = max(0, min(row, len(self._visible) - self._FIRST))
        self._lo = self._shown = row
        self._draw(self._FIRST)

    def _adjust_window(self, settled: bool = False) -> None:
        """Keep cards where the user looks: more below or above when the view comes near an end of the window, none far
        from the view (so the list never grows heavy), and a jump of the window when the view is in a blank.

        One step is a few cards, and each step changes the layout, which asks again: a long way is covered by many short
        steps with the interface answering in between, not by one long freeze. While the handle is being dragged a
        jump waits until it has stopped (``settled``), so a fast drag does not rebuild the window at every pixel.

        Parameters
        ----------
        settled : bool
            ``True`` when the drag has stopped (or there is none): a jump may happen now.
        """
        host = self._list_layout.parentWidget()
        if not self._cards or not host.isVisible():
            return
        bar = self._scroll.verticalScrollBar()
        self._measure()
        view_top, page = bar.value(), bar.pageStep()
        view_bottom = view_top + page
        ahead = max(600, int(page * 1.5))
        gap = self._list_layout.spacing()
        window_top = self._room(0, self._lo) + gap if self._lo > 0 else 0
        window_bottom = window_top + self._room(self._lo, self._shown)
        host.setUpdatesEnabled(False)
        try:
            if view_bottom < window_top or view_top > window_bottom:           # the view is in a blank
                if bar.isSliderDown() and not settled:
                    self._settle.start()
                    return
                self._rewindow(self._row_at(max(0, view_top - ahead // 2)))
            elif self._lo > 0 and view_top - ahead <= window_top:
                self._draw_above(self._CHUNK)
                self._trim_below(view_bottom + ahead)
            elif self._shown < len(self._visible) and view_bottom + ahead >= window_bottom:
                self._draw(self._CHUNK)
                self._trim_above(view_top - ahead)
            self._set_blanks()
        finally:
            host.setUpdatesEnabled(True)

    def _trim_above(self, limit: int) -> None:
        """Drop cards that end above ``limit`` while the window is bigger than ``_MAX_DRAWN`` (their height is kept)."""
        gap = self._list_layout.spacing()
        bottom = self._room(0, self._lo) + gap if self._lo > 0 else 0       # the top of the window
        gone = 0
        while len(self._cards) - gone > self._MAX_DRAWN:
            bottom += self._height_of(self._cards[gone].index)
            if bottom >= limit:
                break
            bottom += gap
            gone += 1
        if gone:
            self._drop(self._cards[:gone])
            del self._cards[:gone]
            self._lo += gone

    def _trim_below(self, limit: int) -> None:
        """Drop cards that start below ``limit`` while the window is bigger than ``_MAX_DRAWN`` (they are drawn again)."""
        gap = self._list_layout.spacing()
        top = (self._room(0, self._lo) + gap if self._lo > 0 else 0) + self._room(self._lo, self._shown)   # the window's end
        gone = 0
        while len(self._cards) - gone > self._MAX_DRAWN:
            top -= self._height_of(self._cards[-1 - gone].index)
            if top <= limit:
                break
            top -= gap
            gone += 1
        if gone:
            self._drop(self._cards[-gone:])
            del self._cards[-gone:]
            self._shown = self._lo + len(self._cards)

    @pyqtSlot(int)
    def _on_scrolled(self, _value: int) -> None:
        self._adjust_window()

    @pyqtSlot(int, int)
    def _on_scroll_range(self, _low: int, _high: int) -> None:
        self._adjust_window()

    @pyqtSlot()
    def _on_settled(self) -> None:
        """The drag of the handle stopped (or ended): the window may move to the view."""
        self._adjust_window(settled=True)

    # =========================================================================
    # Selection
    # =========================================================================

    def _selected_rows(self) -> list[Entry]:
        return [r for r in self._visible if r.id in self._selected_ids]

    def _sync_selection_visuals(self) -> None:
        for card in self._cards:
            card.set_selected(card.entry.id in self._selected_ids)

    def _on_card_pressed(self, card: TransactionCard, event) -> None:
        txn_id = card.entry.id
        modifiers = event.modifiers()

        if event.button() == Qt.RightButton:
            if txn_id not in self._selected_ids:
                self._selected_ids = {txn_id}
                self._anchor_index = card.index
                self._sync_selection_visuals()
            self._show_context_menu(QCursor.pos())
            return

        if modifiers & Qt.ControlModifier:
            self._selected_ids.symmetric_difference_update({txn_id})
            self._anchor_index = card.index
        elif modifiers & Qt.ShiftModifier and self._anchor_index is not None:
            lo = min(self._anchor_index, card.index)
            hi = max(self._anchor_index, card.index)
            self._selected_ids = {self._visible[i].id for i in range(lo, hi + 1)}
        else:
            self._selected_ids = {txn_id}
            self._anchor_index = card.index
        self._sync_selection_visuals()

    def _on_card_checked(self, card: TransactionCard, checked: bool) -> None:
        txn_id = card.entry.id
        if checked:
            self._selected_ids.add(txn_id)
        else:
            self._selected_ids.discard(txn_id)
        self._anchor_index = card.index
        self._sync_selection_visuals()

    # =========================================================================
    # Context menu / actions
    # =========================================================================

    def _show_context_menu(self, global_pos) -> None:
        selected = self._selected_rows()
        menu = ShadowLessQMenu(self)

        edit_action = menu.addAction("Edit Item…")
        edit_action.setEnabled(len(selected) == 1)
        categorize_action = menu.addAction("Categorize Selected")
        categorize_action.setEnabled(bool(selected))
        clear_action = menu.addAction("Clear Category")
        clear_action.setEnabled(bool(selected))
        menu.addSeparator()
        group_actions = self._add_group_menus(menu, selected)
        menu.addSeparator()
        delete_action = menu.addAction(f"Delete {len(selected)} Item(s)")
        delete_action.setEnabled(bool(selected))
        menu.addSeparator()
        select_all_action = menu.addAction("Select All")
        deselect_action = menu.addAction("Deselect All")

        chosen = menu.exec_(global_pos)
        if chosen is not None and chosen in group_actions:
            self._apply_group_action(group_actions[chosen], selected)
        elif chosen is edit_action:
            self._edit_transaction(selected[0])
        elif chosen is categorize_action:
            self._open_picker(selected, global_pos)
        elif chosen is clear_action:
            ids = [r.id for r in selected]
            self._edit(lambda s: s.without_categorizations(ids), f"Clear category of {len(ids)} transaction(s)")
        elif chosen is delete_action:
            self._delete_rows(selected)
        elif chosen is select_all_action:
            self._selected_ids = {r.id for r in self._visible}
            self._sync_selection_visuals()
        elif chosen is deselect_action:
            self._selected_ids.clear()
            self._sync_selection_visuals()

    def _add_group_menus(self, menu: QMenu, selected: list[Entry]) -> dict:
        """Add "Add to group" and "Remove from group" submenus; return what each action does.

        Parameters
        ----------
        menu : QMenu
            The context menu.
        selected : list[Entry]
            The selected rows; the submenus are disabled when there are none.

        Returns
        -------
        dict
            ``{action: (kind, group)}`` with kind ``"add"``, ``"remove"`` or ``"new"`` (``group`` is ``None`` for
            ``"new"``), for ``_apply_group_action``.
        """
        actions: dict = {}
        state = self._state
        groups = sorted(state.groups.values(), key=lambda g: g.name.lower()) if state is not None else []
        add_menu = ShadowLessQMenu("Add to group", menu)
        add_menu.setEnabled(bool(selected))
        for group in groups:
            actions[add_menu.addAction(group.name)] = ("add", group)
        if groups:
            add_menu.addSeparator()
        actions[add_menu.addAction("New group…")] = ("new", None)
        menu.addMenu(add_menu)
        member_of = {g.id: g for entry in selected for g in entry.groups}
        remove_menu = ShadowLessQMenu("Remove from group", menu)
        remove_menu.setEnabled(bool(member_of))
        for group in sorted(member_of.values(), key=lambda g: g.name.lower()):
            actions[remove_menu.addAction(group.name)] = ("remove", group)
        menu.addMenu(remove_menu)
        return actions

    def _apply_group_action(self, action: tuple, selected: list[Entry]) -> None:
        """Do what a group submenu item says with the selected rows.

        Parameters
        ----------
        action : tuple
            ``(kind, group)`` from ``_add_group_menus``.
        selected : list[Entry]
            The rows the menu was opened for.
        """
        kind, group = action
        ids = [r.id for r in selected]
        if kind == "add":
            self._edit(add_to_group(group.id, ids), f"Add {len(ids)} transaction(s) to {group.name}")
        elif kind == "remove":
            self._edit(remove_from_group(group.id, ids), f"Remove {len(ids)} transaction(s) from {group.name}")
        else:
            self._new_group_with(ids)

    def _new_group_with(self, transaction_ids: list) -> None:
        """Ask for a name, then make the group and put the transactions in it (one undo step)."""
        state = self._state
        if state is None:
            return
        dialog = GroupDialog(parent=self.window())
        if dialog.exec_() != QDialog.Accepted:
            return
        name, note = dialog.values()
        existing = list(state.groups.values())
        if name_taken(name, existing):
            QMessageBox.warning(self, "Cannot add group", f"A group named “{name}” already exists.")
            return
        group = GroupRecord(uuid4(), name, next_group_color(len(existing)), note)
        self._edit(create_group_with(group, transaction_ids), f"New group {name} with {len(transaction_ids)} transaction(s)")

    def _select_solo(self, card: TransactionCard) -> None:
        self._selected_ids = {card.entry.id}
        self._anchor_index = card.index
        self._sync_selection_visuals()

    def _on_card_edit(self, card: TransactionCard) -> None:
        self._select_solo(card)
        self._edit_transaction(card.entry)

    def _on_card_categorize(self, card: TransactionCard) -> None:
        self._select_solo(card)
        self._open_picker([card.entry], QCursor.pos())

    # ── Create / edit dialogs ────────────────────────────────────────────────

    def _new_transaction(self) -> None:
        if self._state is None:
            return
        accounts = self._accounts()
        if not accounts:
            QMessageBox.information(
                self, "No accounts",
                "Create an account first — transactions belong to an account.",
            )
            return
        dialog = TransactionEditor(accounts, account_labels(self._state), parent=self.window())
        if dialog.exec_() != QDialog.Accepted:
            return
        account, date, amount, description, merchant, notes = dialog.values()
        record = TransactionRecord(
            uuid4(), account.id, as_utc(date), Decimal(str(amount)), description, merchant, notes,
        )
        self._edit(lambda s: s.with_transactions([record]), f"Add transaction {description}")

    def _edit_transaction(self, entry: Entry) -> None:
        if self._state is None:
            return
        dialog = TransactionEditor(self._accounts(), account_labels(self._state), entry=entry, parent=self.window())
        if dialog.exec_() != QDialog.Accepted:
            return
        account, date, amount, description, merchant, notes = dialog.values()
        # replace keeps what the dialog does not show (bank id, transfer link); the categorization stays.
        edited = replace(
            entry.txn, account_id=account.id, date=as_utc(date), amount=Decimal(str(amount)),
            description=description, merchant=merchant, notes=notes,
        )
        self._edit(lambda s: s.with_transactions([edited]), f"Edit transaction {description}")

    def _accounts(self) -> list[AccountRecord]:
        """The ledger's accounts by label (what the editor lists)."""
        if self._state is None:
            return []
        labels = account_labels(self._state)
        return sorted(self._state.accounts.values(), key=lambda a: (labels[a.id].lower(), str(a.id)))

    def _open_picker(self, rows: list[Entry], global_pos) -> None:
        if self._state is None or not rows:
            return
        self._picker_pending = [r.id for r in rows]
        counts: dict = {}
        for entry in self._all_rows:
            target = entry.target
            if target is None:
                continue
            if entry.precision is Precision.SUBCATEGORY:
                counts[("sub", target.id)] = counts.get(("sub", target.id), 0) + 1
            elif entry.precision is Precision.CATEGORY:
                counts[("cat", target.id)] = counts.get(("cat", target.id), 0) + 1
        current = rows[0].target.id if len(rows) == 1 and rows[0].target is not None else None
        self._picker.popup_at(global_pos, CategoryView(self._state).groups(), counts, current)

    def _on_picker_chosen(self, target_id: Optional[CategoryId]) -> None:
        ids, self._picker_pending = self._picker_pending, []
        if target_id is None:
            self._edit(lambda s: s.without_categorizations(ids), f"Clear category of {len(ids)} transaction(s)")
            return
        # A hand-made assignment: source MANUAL at full confidence, so no automatic run replaces it.
        assignment = Categorization(target_id)
        name = self._state.categories[target_id].name
        self._edit(lambda s: s.with_categorizations({i: assignment for i in ids}),
                   f"Categorize {len(ids)} transaction(s) as {name}")

    def _delete_rows(self, rows: list[Entry]) -> None:
        confirm = QMessageBox.question(
            self,
            "Delete transactions",
            f"Delete {len(rows)} transaction(s)? You can undo it with Undo.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if confirm != QMessageBox.Yes:
            return
        ids = [r.id for r in rows]
        self._selected_ids.clear()
        self._edit(lambda s: s.without_transactions(ids), f"Delete {len(ids)} transaction(s)")

    def _import_csv(self) -> None:
        """Launch the import wizard; every page redraws from the project's change."""
        if self._state is None:
            return
        if not self._state.accounts:
            QMessageBox.information(
                self, "No accounts",
                "Create an account first — imported transactions need a home.",
            )
            return
        # Imported here to keep page start-up light.
        from budgie.gui.dialogs.import_wizard import ImportWizard
        wizard = ImportWizard(parent=self.window())
        if wizard.exec_() == QDialog.Accepted:
            self._note = f"imported {wizard.imported_count} transactions"
            self._refresh_subtitle()

    def _auto_categorize(self) -> None:
        """Compute the categorization, show what it would do, and apply it only after confirmation."""
        if self._state is None:
            return
        # Imported here to keep page start-up light.
        from budgie.gui.dialogs.categorize_preview import auto_categorize
        def applied(changed: int) -> None:
            self._note = f"auto-categorized {changed} transaction(s)"
            self._refresh_subtitle()
        auto_categorize(self.window(), applied)

    def _edit(self, change: Callable[[LedgerState], LedgerState], label: str) -> bool:
        """Apply a change to the project: it is saved, can be undone, and every page redraws."""
        return apply_or_warn(self, change, label)

    # =========================================================================
    # Cross-page entry point
    # =========================================================================

    def focus_category(self, key) -> None:
        """
        Reset filters and scope the list to one category bucket.

        Parameters
        ----------
        key
            A category filter key: ``("cat", id)``, ``("type", name)``, or
            ``"uncat"`` — same vocabulary as ``_category_key``.
        """
        self.focus_categories({key})

    def focus_categories(self, keys: set) -> None:
        """
        Clear the filter, then scope the list to a set of category buckets.

        Parameters
        ----------
        keys : set
            Category filter keys in the ``_category_key`` vocabulary.
        """
        self._panel.reset()
        self._panel.focus_categories(set(keys))

    # =========================================================================
    # Drill
    # =========================================================================

    @property
    def in_drill(self) -> bool:
        """Whether the list shows what the user clicked on the Overview (the way back replaces the tabs)."""
        return self._drill is not None

    def drill_into_categories(self, keys: set) -> None:
        """Show the transactions of some categories, within the filter (which is not changed).

        Parameters
        ----------
        keys : set
            Category keys in the roll-up vocabulary (``("cat", id)`` is the category and everything below it). The
            page must have its data (``refresh_if_stale`` first), because the keys are read against its tree.
        """
        self._begin_drill(Drill(categories=frozenset(keys)), self._panel.category_summary(keys))

    def drill_into_period(self, first: date, last: date) -> None:
        """Show the transactions of the days from ``first`` to ``last``, both included, within the filter."""
        self._begin_drill(Drill(first=first, last=last), period_text(first, last))

    def _begin_drill(self, drill: Drill, label: str) -> None:
        self._drill, self._drill_label = drill, label
        self._show_drill_bar(True)
        self._apply(keep_position=False)

    def end_drill(self) -> None:
        """Show the filter alone again (nothing happens when there is no drill)."""
        if self._drill is None:
            return
        self._drill, self._drill_label = None, ""
        self._show_drill_bar(False)
        self._apply(keep_position=False)

    def _show_drill_bar(self, drilled: bool) -> None:
        """The way back and the drill's name instead of the tabs, or the other way round."""
        self._tabs.setVisible(not drilled)
        self._back.setVisible(drilled)
        self._refresh_subtitle()

    def _refresh_subtitle(self) -> None:
        """The line under the title: what was drilled into and the result of the last import; empty it is hidden."""
        parts = [text for text in (self._drill_label, self._note) if text]
        self._subtitle.setText("  —  ".join(parts))
        self._subtitle.setVisible(bool(parts))

    # =========================================================================
    # View toggles
    # =========================================================================

    def _set_sort(self, key: str) -> None:
        self._sort_key = key
        self._apply(keep_position=False)

    def _set_compact(self, compact: bool) -> None:
        self._compact = compact
        self._rebuild_cards(self._anchor(), keep_heights=False)      # the cards change height, the transaction stays
