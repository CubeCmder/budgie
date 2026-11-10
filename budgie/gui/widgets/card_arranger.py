"""
budgie/gui/widgets/card_arranger.py

Customize mode of the Overview: the cards are folded to their titles on a board (``CardBoard``) where they are dragged
to another place, and the cards that are off the dashboard wait in a panel at the right (``CardStore``), from which
they are dragged back or added with a click. ``CardArranger`` holds the two together: it owns the layout while it is
arranged and the drag, and says ``changed`` with every new layout.

The rules are not here: where a card goes is ``logic.card_grid`` (rows are always full, a dragged card goes to the
place nearest the pointer) and what a layout is, ``logic.dashboard_layout``. This module draws them and follows the
pointer.

The drag is made by hand and not with ``QDrag``: a ``QDrag`` runs an event loop of its own until the drop, which a
test cannot drive, and it would paint the system's "forbidden" cursor between the cards. Here the board takes the
mouse for the length of the drag (``CardBoard.track``), so the moves and the release reach one widget that stays,
whatever happens to the card that was picked up.
"""
from __future__ import annotations

from collections.abc import Sequence
from typing import Optional

from PyQt5.QtCore import (
    QAbstractAnimation, QEasingCurve, QEvent, QObject, QPoint, QPropertyAnimation, QRect, QSize, Qt, pyqtSignal,
    pyqtSlot,
)
from PyQt5.QtGui import QHideEvent, QKeyEvent, QMouseEvent, QResizeEvent
from PyQt5.QtWidgets import (
    QApplication, QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QPushButton, QScrollArea, QSizePolicy,
    QToolButton, QVBoxLayout, QWidget,
)

from budgie.gui.app import BudgieApp
from budgie.gui.logic.card_grid import cell_rects, drop_index, grid_height, place
from budgie.gui.logic.card_registry import DEFAULT_ORDER, CardInfo, card_info
from budgie.gui.logic.dashboard_layout import Layout, default_layout, gallery, hide, put, show, widths
from budgie.gui.style import painted_icon
from budgie.gui.widgets.layouts import clear_layout
from budgie.gui.widgets.sliding_panel import SlidingPanel
from budgie.gui.widgets.transparent import make_transparent


def _restyle(widget: QWidget) -> None:
    """Make the style sheet look at the properties of ``widget`` again (it reads them once, when it polishes)."""
    style = widget.style()
    if style is not None:
        style.unpolish(widget)
        style.polish(widget)


def _grip() -> QLabel:
    """The six dots that say "drag me", as a label."""
    app = BudgieApp.instance()
    size = app.sizing.icon_sm
    label = QLabel()
    label.setPixmap(painted_icon("grip", app.palette.text_hint, size).pixmap(size, size))
    label.setFixedWidth(size)
    make_transparent(label)
    return label


class DragSource(QFrame):
    """A frame that stands for a card and can be picked up with the mouse.

    It only says that it was picked up (``picked``), once the pointer has gone the distance that tells a drag from a
    click; what follows is the arranger's.

    Parameters
    ----------
    card_id : str
        The id of the card it stands for.
    parent : Optional[QWidget]
        The parent widget.

    Signals
    -------
    picked : pyqtSignal(str, QPoint)
        The id of the card and where the pointer is, in the coordinates of the screen.
    """

    picked = pyqtSignal(str, QPoint)

    def __init__(self, card_id: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.card_id = card_id
        self._press: Optional[QPoint] = None      # where the button went down, while a drag can still start
        self.setCursor(Qt.CursorShape.OpenHandCursor)

    def mousePressEvent(self, event: Optional[QMouseEvent]) -> None:
        if event is not None and event.button() == Qt.MouseButton.LeftButton:
            self._press = event.pos()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: Optional[QMouseEvent]) -> None:
        if event is not None and self._press is not None:
            if not int(event.buttons()) & int(Qt.MouseButton.LeftButton):
                # The release was lost (another window came in front with the button down): this is no drag
                self._press = None
            elif (event.pos() - self._press).manhattanLength() >= QApplication.startDragDistance():
                self._press = None
                self.picked.emit(self.card_id, event.globalPos())
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: Optional[QMouseEvent]) -> None:
        self._press = None
        super().mouseReleaseEvent(event)


class CardTile(DragSource):
    """A card of the dashboard folded to its title: a grip, the title and a button that takes it off.

    Parameters
    ----------
    info : CardInfo
        The card's entry in the registry.
    parent : Optional[QWidget]
        The parent widget (the board).

    Signals
    -------
    removeAsked : pyqtSignal(str)
        The id of the card, when its × was clicked.
    """

    removeAsked = pyqtSignal(str)

    def __init__(self, info: CardInfo, parent: Optional[QWidget] = None) -> None:
        super().__init__(info.id, parent)
        app = BudgieApp.instance()
        p, t = app.palette, app.typo
        self.setProperty("role", "card-tile")
        self._slot = False

        row = QHBoxLayout(self)
        row.setContentsMargins(10, 0, 6, 0)
        row.setSpacing(8)
        self._grip = _grip()
        row.addWidget(self._grip)
        self._title = QLabel(info.title)
        self._title.setStyleSheet(f"color: {p.text_primary}; font-size: {t.size_md}pt;"
                                  f" font-weight: {t.weight_semibold}; border: none; background: transparent;")
        row.addWidget(self._title, stretch=1)
        self._remove = QToolButton()
        self._remove.setProperty("role", "row-remove")
        self._remove.setText("×")
        self._remove.setCursor(Qt.CursorShape.PointingHandCursor)
        self._remove.setToolTip("Take this card off the dashboard")
        self._remove.clicked.connect(self._ask_removal)
        row.addWidget(self._remove)

    @pyqtSlot()
    def _ask_removal(self) -> None:
        self.removeAsked.emit(self.card_id)

    def is_slot(self) -> bool:
        """Whether the tile is drawn as the place a dragged card would take."""
        return self._slot

    def set_slot(self, on: bool) -> None:
        """Draw the tile as itself, or as the empty place that the card in the hand would take.

        Parameters
        ----------
        on : bool
            ``True`` for a dashed outline with nothing in it (the card itself follows the pointer).
        """
        if on == self._slot:
            return
        self._slot = on
        self.setProperty("role", "card-slot" if on else "card-tile")
        for part in (self._grip, self._title, self._remove):
            part.setVisible(not on)
        _restyle(self)


class StoreEntry(DragSource):
    """A card that is off the dashboard, as the store offers it: its title, what it shows and a + that adds it.

    Parameters
    ----------
    info : CardInfo
        The card's entry in the registry.
    parent : Optional[QWidget]
        The parent widget.

    Signals
    -------
    addAsked : pyqtSignal(str)
        The id of the card, when its + was clicked.
    """

    addAsked = pyqtSignal(str)

    def __init__(self, info: CardInfo, parent: Optional[QWidget] = None) -> None:
        super().__init__(info.id, parent)
        app = BudgieApp.instance()
        p, t = app.palette, app.typo
        self.setProperty("role", "card-tile")

        row = QHBoxLayout(self)
        row.setContentsMargins(10, 8, 6, 8)
        row.setSpacing(8)
        row.addWidget(_grip(), alignment=Qt.AlignmentFlag.AlignTop)
        words = QVBoxLayout()
        words.setSpacing(2)
        title = QLabel(info.title)
        title.setStyleSheet(f"color: {p.text_primary}; font-weight: {t.weight_semibold}; border: none;"
                            " background: transparent;")
        words.addWidget(title)
        about = QLabel(info.description)
        about.setWordWrap(True)
        about.setStyleSheet(f"color: {p.text_muted}; font-size: {t.size_sm}pt; border: none; background: transparent;")
        words.addWidget(about)
        row.addLayout(words, stretch=1)
        add = QToolButton()
        add.setProperty("role", "tool")
        add.setIcon(painted_icon("plus", p.text_muted, 14))
        add.setIconSize(QSize(14, 14))
        add.setCursor(Qt.CursorShape.PointingHandCursor)
        add.setToolTip("Add this card to the dashboard")
        add.clicked.connect(self._ask_to_add)
        row.addWidget(add, alignment=Qt.AlignmentFlag.AlignTop)

    @pyqtSlot()
    def _ask_to_add(self) -> None:
        self.addAsked.emit(self.card_id)


class CardBoard(QWidget):
    """The folded cards of the dashboard, each in the cell that the grid gives it.

    The board has no layout: it puts every tile at the rectangle of its cell (``card_grid.cell_rects``) and, when the
    order changes, slides the tiles that move to their new places. A tile is made the first time its card is shown
    and kept; a card that is off the dashboard only has its tile hidden.

    While a card is dragged the board has the mouse and the keyboard (``track``) and passes on what the pointer
    does.

    Signals
    -------
    picked : pyqtSignal(str, QPoint)
        A tile was picked up: the id of its card and the pointer, in the coordinates of the screen.
    removeAsked : pyqtSignal(str)
        The × of a tile was clicked.
    pointerMoved : pyqtSignal(QPoint)
        Where the pointer went during a drag, in the coordinates of the screen.
    pointerReleased : pyqtSignal()
        The button was let go during a drag.
    dragStopped : pyqtSignal()
        The drag cannot go on: Esc was pressed, the window lost the keyboard or the board was hidden.
    """

    picked = pyqtSignal(str, QPoint)
    removeAsked = pyqtSignal(str)
    pointerMoved = pyqtSignal(QPoint)
    pointerReleased = pyqtSignal()
    dragStopped = pyqtSignal()

    #: The height of a folded card and the room between two of them, in pixels.
    ROW_HEIGHT = 44
    GAP = 10
    #: How long a tile takes to slide to another cell, in milliseconds (0: it jumps; the tests set that).
    DURATION_MS = 160

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setMinimumWidth(240)
        self._order: tuple[str, ...] = ()
        self._slot: Optional[str] = None
        self._tiles: dict[str, CardTile] = {}
        self._targets: dict[str, QRect] = {}              # where each tile of the order is or is going
        self._moves: dict[str, QPropertyAnimation] = {}
        self._tracking = False

        self._hint = QLabel("No card is on the dashboard. Drag one here from the list, or press its +.", self)
        self._hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._hint.setStyleSheet(f"color: {BudgieApp.instance().palette.text_hint}; background: transparent;")
        self._lay(animate=False)

    # ── What is shown ────────────────────────────────────────────────────────

    def order(self) -> tuple[str, ...]:
        """The ids of the cards on the board, as last given to ``show_order``."""
        return self._order

    def slot(self) -> Optional[str]:
        """The id of the card that is drawn as an empty place, or ``None``."""
        return self._slot

    def tile(self, card_id: str) -> Optional[CardTile]:
        """The tile of a card, or ``None`` when the board never showed it."""
        return self._tiles.get(card_id)

    def target(self, card_id: str) -> Optional[QRect]:
        """Where the tile of a card is, or is sliding to; ``None`` when the card is not on the board."""
        return self._targets.get(card_id)

    def show_order(self, ids: Sequence[str], slot: Optional[str] = None, animate: bool = True) -> None:
        """Show these cards, in this order.

        Parameters
        ----------
        ids : Sequence[str]
            The ids of the cards, in the order a layout keeps them.
        slot : Optional[str]
            One of ``ids`` to draw as an empty place: the card that is in the hand.
        animate : bool
            Whether a tile that changes cell slides there (it jumps otherwise). A tile that was not on the board
            appears in its cell.
        """
        if (tuple(ids), slot) == (self._order, self._slot):
            return                                      # the pointer moved and nothing changed: no slide starts over
        self._order, self._slot = tuple(ids), slot
        self._lay(animate)

    def drop_index(self, others: Sequence[str], card_id: str, at: QPoint) -> int:
        """Where a dragged card would go (``card_grid.drop_index`` with the geometry of the board).

        Parameters
        ----------
        others : Sequence[str]
            The ids of the other cards of the dashboard, in order.
        card_id : str
            The card that is dragged.
        at : QPoint
            The pointer, in the coordinates of the board.

        Returns
        -------
        int
            The place among ``others`` to put the card at.
        """
        return drop_index(widths(others), card_info(card_id).columns, (at.x(), at.y()), self.width(), self.ROW_HEIGHT,
                          self.GAP)

    def _lay(self, animate: bool) -> None:
        """Put every tile of the order at its cell and hide the others."""
        cells = place(widths(self._order))
        rects = cell_rects(cells, self.width(), self.ROW_HEIGHT, self.GAP)
        self.setFixedHeight(max(grid_height(cells, self.ROW_HEIGHT, self.GAP), self.ROW_HEIGHT))
        self._hint.setGeometry(0, 0, self.width(), self.ROW_HEIGHT)
        self._hint.setVisible(not self._order)

        before = self._targets
        self._targets = {}
        for cell, rect in zip(cells, rects):
            card_id = self._order[cell.index]
            tile = self._tile(card_id)
            tile.set_slot(card_id == self._slot)
            target = QRect(*rect)
            self._targets[card_id] = target
            # A tile slides only from a cell it had: one that comes to the board has no place to come from
            if animate and self.DURATION_MS > 0 and card_id in before:
                self._slide(card_id, tile, target)
            else:
                self._stop(card_id)
                tile.setGeometry(target)
            tile.show()
        for card_id, tile in self._tiles.items():
            if card_id not in self._targets:
                self._stop(card_id)
                tile.hide()

    def _tile(self, card_id: str) -> CardTile:
        """The tile of a card, made when the board shows the card for the first time."""
        tile = self._tiles.get(card_id)
        if tile is None:
            tile = self._tiles[card_id] = CardTile(card_info(card_id), self)
            tile.picked.connect(self.picked)
            tile.removeAsked.connect(self.removeAsked)
        return tile

    def _slide(self, card_id: str, tile: CardTile, target: QRect) -> None:
        """Send a tile to a rectangle; a slide that is already going there is left alone."""
        move = self._moves.get(card_id)
        if move is None:
            move = self._moves[card_id] = QPropertyAnimation(tile, b"geometry", self)
            move.setDuration(self.DURATION_MS)
            move.setEasingCurve(QEasingCurve.OutCubic)
        if move.state() == QAbstractAnimation.State.Running and move.endValue() == target:
            return
        move.stop()
        if tile.geometry() == target:
            return
        move.setStartValue(tile.geometry())
        move.setEndValue(target)
        move.start()

    def _stop(self, card_id: str) -> None:
        """Stop the slide of a tile where it is."""
        move = self._moves.get(card_id)
        if move is not None:
            move.stop()

    def resizeEvent(self, event: Optional[QResizeEvent]) -> None:
        """Follow the width at once: the cells are fractions of it, and a slide would lag behind the window."""
        super().resizeEvent(event)
        self._lay(animate=False)

    # ── The drag ─────────────────────────────────────────────────────────────

    def is_tracking(self) -> bool:
        """Whether the board has the mouse for a drag."""
        return self._tracking

    def track(self, on: bool) -> None:
        """Take the mouse and the keyboard for a drag, or give them back.

        While it has them, every move and the release come to the board whatever is under the pointer (the store,
        another page part) and whatever became of the tile that was picked up, and Esc is seen whoever has the focus.

        Parameters
        ----------
        on : bool
            ``True`` when a drag begins, ``False`` when it ends.
        """
        if on == self._tracking:
            return
        self._tracking = on
        if on:
            self.grabMouse(Qt.CursorShape.ClosedHandCursor)
            self.grabKeyboard()
        else:
            self.releaseMouse()
            self.releaseKeyboard()

    def mouseMoveEvent(self, event: Optional[QMouseEvent]) -> None:
        if self._tracking and event is not None:
            self.pointerMoved.emit(event.globalPos())
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: Optional[QMouseEvent]) -> None:
        if self._tracking and event is not None and event.button() == Qt.MouseButton.LeftButton:
            self.pointerReleased.emit()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event: Optional[QKeyEvent]) -> None:
        if self._tracking and event is not None:
            if event.key() == Qt.Key.Key_Escape:
                self.dragStopped.emit()
            return                                      # no other key does anything while a card is in the hand
        super().keyPressEvent(event)

    def event(self, event: Optional[QEvent]) -> bool:
        # Another window took over in the middle of a drag: the release will never come here
        if self._tracking and event is not None and event.type() == QEvent.Type.WindowDeactivate:
            self.dragStopped.emit()
        return super().event(event)

    def hideEvent(self, event: Optional[QHideEvent]) -> None:
        if self._tracking:
            self.dragStopped.emit()
        super().hideEvent(event)


class CardStore(SlidingPanel):
    """The panel at the right of the Overview with the cards that are off the dashboard.

    It lists them under the headings of the registry's groups, each with what it shows; a card goes back to the
    dashboard by its + or by a drag. A card of the dashboard that is dropped on the panel is taken off. The panel
    starts folded away and slides like the filter panel.

    Signals
    -------
    picked : pyqtSignal(str, QPoint)
        An entry was picked up: the id of its card and the pointer, in the coordinates of the screen.
    addAsked : pyqtSignal(str)
        The + of an entry was clicked.
    resetAsked : pyqtSignal()
        "Reset to default" was clicked.
    """

    picked = pyqtSignal(str, QPoint)
    addAsked = pyqtSignal(str)
    resetAsked = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent, shown=False)
        self.setProperty("role", "card-store")
        self._ids: list[str] = []

        outer = QVBoxLayout(self)
        outer.setContentsMargins(1, 0, 0, 0)          # the border on the left
        # The content keeps the full width while the panel slides, so the slide uncovers it and the sentences do not
        # wrap again at every step
        content = QWidget()
        content.setFixedWidth(self.WIDTH - 1)
        make_transparent(content)
        outer.addWidget(content)

        column = QVBoxLayout(content)
        column.setContentsMargins(14, 6, 14, 12)
        column.setSpacing(6)
        heading = QLabel("CARDS")
        heading.setProperty("role", "filter-section")
        column.addWidget(heading)
        self._note = QLabel()
        self._note.setWordWrap(True)
        self._note.setProperty("role", "muted")
        column.addWidget(self._note)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea { background: transparent; }")
        body = QWidget()
        make_transparent(body)
        self._list = QVBoxLayout(body)
        self._list.setContentsMargins(0, 0, 0, 0)
        self._list.setSpacing(6)
        scroll.setWidget(body)
        column.addWidget(scroll, stretch=1)

        self._reset = QPushButton("Reset to default")
        self._reset.setProperty("role", "ghost")
        self._reset.setCursor(Qt.CursorShape.PointingHandCursor)
        self._reset.setToolTip("Show every card again, in the order Budgie starts with")
        self._reset.clicked.connect(self.resetAsked)
        column.addWidget(self._reset, alignment=Qt.AlignmentFlag.AlignLeft)
        self.set_drop_target(False)

    def entries(self) -> list[str]:
        """The ids of the cards the panel offers, from the top."""
        return list(self._ids)

    def note(self) -> str:
        """The sentence under the heading."""
        return self._note.text()

    def set_layout(self, layout: Layout) -> None:
        """List the cards that a layout keeps off the dashboard.

        Parameters
        ----------
        layout : Layout
            The layout; its hidden cards are listed (``dashboard_layout.gallery``).
        """
        clear_layout(self._list)
        self._ids = []
        for group, cards in gallery(layout):
            heading = QLabel(group.value.upper())
            heading.setProperty("role", "filter-section")
            self._list.addWidget(heading)
            for info in cards:
                entry = StoreEntry(info)
                entry.picked.connect(self.picked)
                entry.addAsked.connect(self.addAsked)
                self._list.addWidget(entry)
                self._ids.append(info.id)
        if not self._ids:
            hint = QLabel("Every card is on the dashboard.")
            hint.setWordWrap(True)
            hint.setStyleSheet(f"color: {BudgieApp.instance().palette.text_hint}; background: transparent;"
                               " padding: 24px 0px;")
            hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._list.addWidget(hint)
        self._list.addStretch()
        self._reset.setEnabled(layout != default_layout())

    def holds(self, at: QPoint) -> bool:
        """Whether a point of the screen is over the panel while it is open."""
        return self.is_open() and self.rect().contains(self.mapFromGlobal(at))

    def set_drop_target(self, on: bool) -> None:
        """Say, by its tint and its note, whether a drop here would take the card in the hand off the dashboard."""
        self._note.setText("Drop the card here to take it off the dashboard." if on
                           else "The cards that are off the dashboard. Drag one in, or press its +.")
        value = "true" if on else "false"
        if self.property("dropTarget") != value:
            self.setProperty("dropTarget", value)
            _restyle(self)

    def make_toggle(self) -> QToolButton:
        """The button that shows and hides this panel (checkable, checked while the panel is shown).

        Returns
        -------
        QToolButton
            A new button, already connected to ``slide_to``; the caller puts it in its topbar.
        """
        app = BudgieApp.instance()
        button = QToolButton()
        button.setProperty("role", "tool")
        button.setIcon(painted_icon("grid", app.palette.text_muted))
        button.setIconSize(QSize(app.sizing.icon_sm, app.sizing.icon_sm))
        button.setCheckable(True)
        button.setChecked(self.is_open())
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setToolTip("Show or hide the cards that can be added")
        button.toggled.connect(self.slide_to)
        return button


class CardArranger(QObject):
    """The layout of the Overview while it is arranged, and the drag that changes it.

    It draws the layout on the board and in the store, and turns what the person does there (a drag, a ×, a +, the
    reset) into a new layout, said with ``changed``. During a drag the board shows what a drop *now* would give: the
    other cards make room around a dashed place, or close up when the card is over the store.

    Parameters
    ----------
    board : CardBoard
        The board of the folded cards.
    store : CardStore
        The panel of the cards that are off the dashboard.
    host : QWidget
        A widget that holds both (the page): the picture of the dragged card is its child and moves over it.

    Signals
    -------
    changed : pyqtSignal(object)
        The new ``Layout``, after a change that the person made (not after ``set_layout``).
    """

    changed = pyqtSignal(object)

    #: The width of the picture of a card that follows the pointer, in pixels.
    GHOST_WIDTH = 260

    def __init__(self, board: CardBoard, store: CardStore, host: QWidget) -> None:
        super().__init__(host)
        self._board, self._store, self._host = board, store, host
        self._layout = default_layout()
        self._dragged: Optional[str] = None
        self._preview = self._layout                    # what a drop now would give
        self._ghost: Optional[QLabel] = None
        self._hot = QPoint()                            # the point of the picture that is under the pointer

        board.picked.connect(self.begin)
        board.removeAsked.connect(self._take_off)
        board.pointerMoved.connect(self.move_to)
        board.pointerReleased.connect(self.drop)
        board.dragStopped.connect(self.cancel)
        store.picked.connect(self.begin)
        store.addAsked.connect(self._add)
        store.resetAsked.connect(self._reset)
        self._draw(animate=False)

    def layout(self) -> Layout:
        """The layout as it is kept (a drag that is under way has not changed it)."""
        return self._layout

    def set_layout(self, layout: Layout) -> None:
        """Show another layout, without a slide and without ``changed``. A drag that is under way is given up.

        Parameters
        ----------
        layout : Layout
            The layout to arrange from now on.
        """
        self._end_drag()
        self._layout = layout
        self._draw(animate=False)

    def dragged(self) -> Optional[str]:
        """The id of the card in the hand, or ``None``."""
        return self._dragged

    def preview(self) -> Layout:
        """The layout that a drop now would give (the kept layout while no card is dragged)."""
        return self._preview if self._dragged is not None else self._layout

    # ── The drag ─────────────────────────────────────────────────────────────

    @pyqtSlot(str, QPoint)
    def begin(self, card_id: str, at: QPoint) -> None:
        """Pick a card up.

        Parameters
        ----------
        card_id : str
            The card, from the board or from the store. An id that no card has is ignored, and so is a second card
            while one is in the hand.
        at : QPoint
            The pointer, in the coordinates of the screen.
        """
        if self._dragged is not None or card_id not in DEFAULT_ORDER:
            return
        self._dragged = card_id
        self._preview = self._layout
        height = self._board.ROW_HEIGHT
        tile = self._board.tile(card_id)
        if card_id in self._layout.shown and tile is not None:
            # Hold the picture where the tile was held, as far as the narrower picture allows
            held = tile.mapFromGlobal(at)
            self._hot = QPoint(max(16, min(held.x(), self.GHOST_WIDTH - 40)), max(4, min(held.y(), height - 4)))
        else:
            self._hot = QPoint(24, height // 2)
        self._ghost = self._make_ghost(card_id)
        self._board.track(True)
        self.move_to(at)

    @pyqtSlot(QPoint)
    def move_to(self, at: QPoint) -> None:
        """Follow the pointer with the card in the hand and show what a drop there would give.

        Parameters
        ----------
        at : QPoint
            The pointer, in the coordinates of the screen. Over the open store the card would go off the dashboard;
            anywhere else it would take the place of the board that is nearest.
        """
        card_id = self._dragged
        if card_id is None:
            return
        if self._ghost is not None:
            self._ghost.move(self._host.mapFromGlobal(at) - self._hot)
            self._ghost.show()
            self._ghost.raise_()
        if self._store.holds(at):
            self._preview = hide(self._layout, card_id)
            self._store.set_drop_target(card_id in self._layout.shown)
            self._board.show_order(self._preview.shown)
        else:
            others = [other for other in self._layout.shown if other != card_id]
            index = self._board.drop_index(others, card_id, self._board.mapFromGlobal(at))
            self._preview = put(self._layout, card_id, index)
            self._store.set_drop_target(False)
            self._board.show_order(self._preview.shown, slot=card_id)

    @pyqtSlot()
    def drop(self) -> None:
        """Let the card go: the layout becomes what the board showed."""
        if self._dragged is None:
            return
        found = self._preview
        self._end_drag()
        self._take(found)

    @pyqtSlot()
    def cancel(self) -> None:
        """Give the drag up: the card goes back where it was and the layout is the one before."""
        if self._dragged is None:
            return
        self._end_drag()
        # Only the board showed the drag, and its tiles exist. The list of the store is left alone: a drag is also
        # given up when its window is deleted, and a widget that is made inside a window on its way out aborts Qt.
        self._board.show_order(self._layout.shown, animate=True)

    def _end_drag(self) -> None:
        """Put the card down without a word about where (``drop`` and ``cancel`` say that)."""
        self._dragged = None
        self._preview = self._layout
        if self._ghost is not None:
            self._ghost.hide()
            self._ghost.deleteLater()
            self._ghost = None
        self._board.track(False)
        self._store.set_drop_target(False)

    def _make_ghost(self, card_id: str) -> QLabel:
        """The picture of a folded card that follows the pointer: a label of the host, above everything on it."""
        size = QSize(self.GHOST_WIDTH, self._board.ROW_HEIGHT)
        model = CardTile(card_info(card_id), self._host)      # never shown: it is only drawn into the picture
        model.resize(size)
        picture = model.grab()
        model.deleteLater()

        ghost = QLabel(self._host)
        ghost.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        ghost.setPixmap(picture)
        ghost.resize(size)
        make_transparent(ghost)
        fade = QGraphicsOpacityEffect(ghost)
        fade.setOpacity(0.9)
        ghost.setGraphicsEffect(fade)
        return ghost

    # ── Changes ──────────────────────────────────────────────────────────────

    @pyqtSlot(str)
    def _take_off(self, card_id: str) -> None:
        self._take(hide(self._layout, card_id))

    @pyqtSlot(str)
    def _add(self, card_id: str) -> None:
        self._take(show(self._layout, card_id))

    @pyqtSlot()
    def _reset(self) -> None:
        self._take(default_layout())

    def _take(self, layout: Layout) -> None:
        """Make ``layout`` the layout, draw it, and say ``changed`` when it is another one."""
        differs = layout != self._layout
        self._layout = layout
        self._draw(animate=True)
        if differs:
            self.changed.emit(layout)

    def _draw(self, animate: bool) -> None:
        """Show the kept layout on the board and in the store."""
        self._board.show_order(self._layout.shown, animate=animate)
        self._store.set_layout(self._layout)


__all__ = ["CardArranger", "CardBoard", "CardStore", "CardTile", "DragSource", "StoreEntry"]
