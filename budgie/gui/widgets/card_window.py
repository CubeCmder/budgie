"""
budgie/gui/widgets/card_window.py

A long list of cards that keeps only a window of them. A card is a whole widget tree: about 1 ms to build, and more to
lay out and paint, a cost that grows with the number of cards in the list. So the list keeps a window of cards: the first
``_FIRST`` when it is built, a few (``_CHUNK``) more each time the view comes near an end of the window, and the cards
that are far from the view are dropped. The rows without a card keep their room as a blank above and a blank below the
window, of the measured height of each row (``_heights``) or, for a row that never had a card, the average. The scrollbar
so stands for the whole list: its range and its handle do not change as the user scrolls, and dragging the handle
anywhere moves the window to the rows there. A rebuild brings the view back to the same row (``Anchor``).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional

from PyQt5.QtCore import Qt, QTimer, pyqtSlot
from PyQt5.QtWidgets import QFrame, QLabel, QScrollArea, QVBoxLayout, QWidget

from budgie.gui.app import BudgieApp
from budgie.gui.widgets.layouts import clear_layout


@dataclass
class Anchor:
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



class CardWindow(QScrollArea):
    """A scrolling list of cards of which only a window is alive (see the module text).

    The cards are made by a function the owner gives, one row at a time; the window numbers each card (``card.index``)
    and decides which ones exist. The owner keeps the rows and what a click on a card does.
    """

    _FIRST = 30
    _CHUNK = 6
    _MAX_DRAWN = 90
    _SETTLE_MS = 60       # a drag of the handle moves the window once it has stopped for this long

    def __init__(self, make_card: Callable[[int], QWidget], parent: QWidget | None = None) -> None:
        """
        Parameters
        ----------
        make_card : Callable[[int], QWidget]
            Makes the card of a row from its index in the list.
        parent : QWidget, optional
            The parent widget.
        """
        super().__init__(parent)
        self._make_card = make_card
        self._ids: list = []          # the id of each row of the list
        self._shown = 0               # the window ends before this row; the rows from it on are the blank below
        self._lo = 0                  # the first row that has a card; the rows before it are the blank above
        self._heights: dict[int, int] = {}      # the measured height of each row that had a card
        self._height_sum = 0
        self._avg = 60.0              # a guess for the rows that never had a card, then the mean of the measured ones
        self._top = QWidget()         # the blank above the window (replaced with the list)
        self._bottom = QWidget()      # the blank below it
        self._settle = QTimer(self)
        self._settle.setSingleShot(True)
        self._settle.setInterval(self._SETTLE_MS)
        self._settle.timeout.connect(self._on_settled)
        self._pending_value: Optional[int] = None     # where to put the scrollbar once the layout has its new range
        self._cards: list[QWidget] = []

        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        list_widget = QWidget()
        list_widget.setObjectName('txn_list')
        self.setStyleSheet("QScrollArea {background: transparent;}"
                           "#txn_list {background: transparent;}")
        self._list_layout = QVBoxLayout(list_widget)
        self._list_layout.setContentsMargins(0, 0, 6, 0)
        self._list_layout.setSpacing(6)
        self.setWidget(list_widget)
        self.verticalScrollBar().valueChanged.connect(self._on_scrolled)
        self.verticalScrollBar().rangeChanged.connect(self._on_scroll_range)     # the layout settles after a draw
        self.verticalScrollBar().sliderReleased.connect(self._on_settled)

    @property
    def cards(self) -> list[QWidget]:
        """The cards that exist now, in row order (only the window, not every row)."""
        return self._cards

    def anchor(self) -> Optional[Anchor]:
        """Where the view is now, as the transaction at its top and how far into it (``None`` for an empty list)."""
        if not self._ids or not self._cards:
            return None
        value = self.verticalScrollBar().value()
        row = min(self._row_at(value), len(self._ids) - 1)
        gap = self._list_layout.spacing()
        top = self._room(0, row) + (gap if row > 0 else 0)
        return Anchor(list(self._ids), row, max(0, value - top),
                       {self._ids[i]: h for i, h in self._heights.items() if i < len(self._ids)})

    def rebuild(self, ids: list, anchor: Optional[Anchor] = None, keep_heights: bool = True, spacing: int = 6,
                empty_text: str = "") -> None:
        """Rebuild the cards for a new list of rows.

        Parameters
        ----------
        ids : list
            The id of each row, in the order of the list (a card is made for a row by the ``make_card`` function).
        anchor : Anchor, optional
            Where the user was. The view comes back to the same transaction, or when it is gone to the next one that is
            left (else the one before it). Without it the list starts from the top.
        keep_heights : bool
            Whether the measured heights of the rows that remain are still true (not after a change of density).
        spacing : int
            The gap between two cards in pixels.
        empty_text : str
            What the list says when there are no rows.
        """
        self._ids = ids
        host = self._list_layout.parentWidget()
        host.setUpdatesEnabled(False)       # no half-built list is painted
        try:
            self._fill_cards(anchor, keep_heights, spacing, empty_text)
        finally:
            host.setUpdatesEnabled(True)

    @staticmethod
    def _surviving_row(anchor: Anchor, row_of: dict) -> Optional[int]:
        """The new row of the anchor's transaction, else of the next one that is still listed, else of the one before."""
        for ids in (anchor.ids[anchor.row:], reversed(anchor.ids[:anchor.row])):
            for entry_id in ids:
                if entry_id in row_of:
                    return int(row_of[entry_id])
        return None

    def _fill_cards(self, anchor: Optional[Anchor], keep_heights: bool, spacing: int, empty_text: str) -> None:
        """Replace the cards of the list by the ones of the rows that are visible, around the anchor (else from the top)."""
        bar = self.verticalScrollBar()
        clear_layout(self._list_layout)
        self._cards = []
        self._shown = self._lo = 0
        self._heights = {}
        self._height_sum = 0
        self._pending_value = None
        row_of = {row_id: i for i, row_id in enumerate(self._ids)}
        if anchor is not None and keep_heights:
            for entry_id, height in anchor.heights.items():
                if entry_id in row_of:
                    self._record(row_of[entry_id], height)

        self._list_layout.setSpacing(spacing)

        if not self._ids:
            hint = QLabel(empty_text)
            hint.setAlignment(Qt.AlignCenter)
            hint.setStyleSheet(
                f"color: {BudgieApp.instance().palette.text_hint};"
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
            probe = self._make(0)
            self._avg = float(max(24, probe.sizeHint().height()))
            probe.deleteLater()

        target = None                           # where the scrollbar goes: the anchor's row, or the top
        row = None if anchor is None else self._surviving_row(anchor, row_of)
        if row is not None:
            gap = self._list_layout.spacing()
            offset = anchor.offset if anchor.ids[anchor.row] in row_of else 0       # only if it is still the same row
            target = self._room(0, row) + (gap if row > 0 else 0) + offset
            start = self._row_at(max(0, target - max(600, int(bar.pageStep() * 1.5)) // 2))
            self._lo = self._shown = max(0, min(start, len(self._ids) - self._FIRST))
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
            bar = self.verticalScrollBar()
            bar.setValue(min(self._pending_value, bar.maximum()))
            self._pending_value = None

    def _make(self, index: int) -> QWidget:
        """The card of one row: made by the page, and numbered so that the window knows which row it shows."""
        card = self._make_card(index)
        card.index = index              # type: ignore[attr-defined]
        return card

    def _draw(self, count: int) -> None:
        """Draw the next ``count`` cards after the ones that are drawn (fewer when the rows run out)."""
        stop = min(self._shown + count, len(self._ids))
        for index in range(self._shown, stop):
            card = self._make(index)
            self._list_layout.insertWidget(self._list_layout.count() - 2, card)      # before the lower blank and the stretch
            self._cards.append(card)
        self._shown = stop

    def _draw_above(self, count: int) -> None:
        """Draw the ``count`` rows just above the window again (fewer at the top of the list)."""
        start = max(0, self._lo - count)
        for index in range(self._lo - 1, start - 1, -1):
            card = self._make(index)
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
        rest = len(self._ids) > self._shown
        self._bottom.setVisible(rest)
        if rest:
            self._bottom.setFixedHeight(self._room(self._shown, len(self._ids)))

    def _row_at(self, y: int) -> int:
        """The row that is at height ``y`` of the whole list, from the heights known and the average for the rest."""
        gap = self._list_layout.spacing()
        top = 0.0
        for row in range(len(self._ids)):
            top += self._height_of(row) + gap
            if top > y:
                return row
        return len(self._ids) - 1

    # ── The window ───────────────────────────────────────────────────────────

    def _drop(self, cards: list[QWidget]) -> None:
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
        row = max(0, min(row, len(self._ids) - self._FIRST))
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
        bar = self.verticalScrollBar()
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
            elif self._shown < len(self._ids) and view_bottom + ahead >= window_bottom:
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


__all__ = ["Anchor", "CardWindow"]
