"""
budgie/gui/widgets/budget_list.py

The rows of the "Budget" card: for each budget its name, a bar that fills as the allowance is used up with a marker where
an even pace would stand (or, for a budget counted by periods, a tick for each period that grows under the pointer and
says its period and where the goal stands), what is left, and under them the figures. A budget that holds others has a chevron that opens them under it; a click anywhere else on a row shows the
transactions of its category.
"""
from __future__ import annotations

from functools import partial
from typing import Optional

from PyQt5.QtCore import QEvent, QRect, QRectF, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QFontMetrics, QHelpEvent, QMouseEvent, QPainter, QPaintEvent
from PyQt5.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QToolButton, QToolTip, QVBoxLayout, QWidget

from budgie.gui.app import BudgieApp
from budgie.gui.logic.budget_card import BudgetRow, Tick
from budgie.gui.logic.stat_changes import Tone
from budgie.gui.widgets.dashboard_charts import ClickableRow
from budgie.gui.widgets.layouts import clear_layout
from budgie.gui.widgets.tone import tone_color
from budgie.gui.widgets.transparent import make_transparent
from budgie.ledger.ids import CategoryId

_BAR = 8            # the height of the bar
_MARKER_OVERHANG = 2  # how far the pace marker stands out above and below the bar
_NAME = 190         # the width of the cell that holds the indent, the chevron and the name, so every bar starts alike
_CHEVRON = 20       # the size of the chevron button, or the room kept for it
_INDENT = 18        # how far a row inside a budget steps in
_GAP = 4            # between the chevron and the name


class BudgetBar(QWidget):
    """A bar for the share of an allowance that is used up.

    The solid part is the filtered spending, the lighter part behind it the household's when that is more, and a thin
    line stands where an even pace over the span would be.
    """

    def __init__(self, color: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._color = color
        self._used = 0.0
        self._household = 0.0
        self._pace: Optional[float] = None
        self.setFixedHeight(_BAR + 2 * _MARKER_OVERHANG)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_values(self, used: float, household: float, pace: Optional[float]) -> None:
        """Set what the bar shows.

        Parameters
        ----------
        used : float
            The filtered spending as a share of the allowance; the bar is full at 1 and stays full above it.
        household : float
            The household's, drawn lighter behind the solid part.
        pace : Optional[float]
            Where an even pace would stand, as a share of the allowance; ``None`` draws no marker.
        """
        self._used = min(1.0, max(0.0, used))
        self._household = min(1.0, max(0.0, household))
        self._pace = None if pace is None else min(1.0, max(0.0, pace))
        self.update()

    def paintEvent(self, event: Optional[QPaintEvent]) -> None:
        p = BudgieApp.instance().palette
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        width, top = float(self.width()), float(_MARKER_OVERHANG)
        painter.setBrush(QColor(p.main_bg))
        painter.drawRoundedRect(QRectF(0, top, width, _BAR), _BAR / 2, _BAR / 2)
        fill = QColor(self._color)
        if self._household > self._used:
            light = QColor(fill)
            light.setAlpha(80)
            painter.setBrush(light)
            painter.drawRoundedRect(QRectF(0, top, width * self._household, _BAR), _BAR / 2, _BAR / 2)
        if width * self._used > 1:
            painter.setBrush(fill)
            painter.drawRoundedRect(QRectF(0, top, width * self._used, _BAR), _BAR / 2, _BAR / 2)
        if self._pace is not None:
            painter.setBrush(QColor(p.text_primary))
            x = min(max(width * self._pace, 1.0), width - 1.0)
            painter.drawRect(QRectF(x - 1, 0, 2, _BAR + 2 * _MARKER_OVERHANG))
        painter.end()


class TickStrip(QWidget):
    """A tick for each period of a budget counted by periods: green where it was kept, coral where it was not.

    The tick under the pointer grows (a little wider, and as tall as the strip), and pointing at it for a moment says its
    period, its figures and where the goal stands. With no ticks (too many periods to draw) only the track shows.
    """

    def __init__(self, ticks: tuple[Tick, ...], parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._ticks = ticks
        self._hover: Optional[int] = None
        self.setFixedHeight(_BAR + 2 * _MARKER_OVERHANG)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setMouseTracking(True)                         # a move with no button down, to grow the tick under it

    @property
    def ticks(self) -> tuple[Tick, ...]:
        """The ticks drawn, oldest first."""
        return self._ticks

    def _slot(self) -> float:
        """The width of the room of one tick."""
        return self.width() / len(self._ticks) if self._ticks else 0.0

    def _index_at(self, x: float) -> Optional[int]:
        """The position in ``ticks`` of the tick whose room holds the horizontal position ``x``; ``None`` outside them."""
        slot = self._slot()
        index = int(x // slot) if slot else -1
        return index if 0 <= index < len(self._ticks) else None

    def tick_at(self, x: float) -> Optional[Tick]:
        """The tick whose room holds the horizontal position ``x``; ``None`` outside the ticks."""
        index = self._index_at(x)
        return None if index is None else self._ticks[index]

    @property
    def hovered(self) -> Optional[int]:
        """The position of the tick that the pointer is on, grown; ``None`` when it is on none."""
        return self._hover

    def _hover_to(self, index: Optional[int]) -> None:
        """Grow the tick at ``index`` (``None`` for none) and redraw when that is another one."""
        if index != self._hover:
            self._hover = index
            self.update()

    def mouseMoveEvent(self, event: Optional[QMouseEvent]) -> None:
        if event is not None:
            self._hover_to(self._index_at(event.pos().x()))
        super().mouseMoveEvent(event)

    def leaveEvent(self, event: Optional[QEvent]) -> None:
        self._hover_to(None)
        super().leaveEvent(event)

    def event(self, event: Optional[QEvent]) -> bool:
        if isinstance(event, QHelpEvent):                   # a tip that follows the tick under the pointer
            index = self._index_at(event.pos().x())
            if index is None:
                QToolTip.hideText()
                event.ignore()
            else:
                slot = self._slot()
                # the rectangle makes the tip give way to the next tick's as the pointer crosses into it
                room = QRect(int(index * slot), 0, max(1, int(slot)), self.height())
                QToolTip.showText(event.globalPos(), self._ticks[index].tip, self, room)
            return True
        return super().event(event)

    def paintEvent(self, event: Optional[QPaintEvent]) -> None:
        p = BudgieApp.instance().palette
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        width, top = float(self.width()), float(_MARKER_OVERHANG)
        painter.setBrush(QColor(p.main_bg))
        painter.drawRoundedRect(QRectF(0, top, width, _BAR), _BAR / 2, _BAR / 2)
        slot = self._slot()
        gap = 1.0 if slot > 4 else 0.0
        for index, tick in enumerate(self._ticks):
            painter.setBrush(QColor(tone_color(Tone.GOOD if tick.met else Tone.BAD)))
            rect = QRectF(index * slot, top, max(1.0, slot - gap), _BAR)
            if index == self._hover:                        # grown: the whole height of the strip, and wider by a pixel
                rect = QRectF(rect.left() - 1, 0, rect.width() + 2, self.height())
            painter.drawRoundedRect(rect, 1.5, 1.5)
        painter.end()


class BudgetList(QWidget):
    """The rows of the card.

    Rows start closed. The list remembers which are open (by category) across new rows, so a change of the filter or an
    edit does not fold them; opening or closing one draws the rows it already has, with no new measure. A total (the
    budget for all expenses) is drawn first with a rule under it.

    Signals
    -------
    rowClicked : pyqtSignal(object)
        A row was clicked; the argument is the ``frozenset`` of filter keys of its category. The chevron does not send it.
    """

    rowClicked = pyqtSignal(object)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._rows: list[BudgetRow] = []
        self._open: set[CategoryId] = set()
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(10)

    def set_rows(self, rows: list[BudgetRow]) -> None:
        """Draw the rows again.

        Parameters
        ----------
        rows : list[BudgetRow]
            The budgets to show, in order; a row with ``children`` can be opened.
        """
        self._rows = rows
        self._draw()

    def _toggle(self, category_id: CategoryId) -> None:
        """Open a closed row or close an open one."""
        self._open ^= {category_id}
        self._draw()

    def _draw(self) -> None:
        clear_layout(self._layout)
        for row in self._rows:
            self._add(row, 0)
            if row.total:
                self._layout.addWidget(self._rule())
        self._layout.addStretch()

    def _rule(self) -> QFrame:
        """The thin line under a total."""
        rule = QFrame()
        rule.setFixedHeight(1)
        rule.setStyleSheet(f"background: {BudgieApp.instance().palette.border}; border: none;")
        return rule

    def _add(self, row: BudgetRow, depth: int) -> None:
        """Add the row, then the rows inside it when it is open."""
        app = BudgieApp.instance()
        p, t = app.palette, app.typo
        color = tone_color(row.tone)
        is_open = row.id in self._open

        box = ClickableRow()
        make_transparent(box)
        box.setCursor(Qt.CursorShape.PointingHandCursor)
        box.setToolTip("Show these transactions")
        box.clicked.connect(partial(self.rowClicked.emit, row.keys))
        column = QVBoxLayout(box)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(2)

        line = QHBoxLayout()
        line.setSpacing(10)
        cell = QWidget()                                    # the indent, the chevron and the name in a cell of one width
        make_transparent(cell)
        cell.setFixedWidth(_NAME)
        head = QHBoxLayout(cell)
        head.setContentsMargins(depth * _INDENT, 0, 0, 0)
        head.setSpacing(_GAP)
        if row.children:
            chevron = QToolButton()
            chevron.setObjectName("chevron")
            chevron.setAutoRaise(True)
            chevron.setFixedSize(_CHEVRON, _CHEVRON)
            chevron.setCursor(Qt.CursorShape.PointingHandCursor)
            chevron.setIcon(app.icons.tinted("chevron_down" if is_open else "chevron_right", p.text_muted))
            chevron.setIconSize(QSize(10, 10))
            chevron.setToolTip("Hide the budgets inside" if is_open else "Show the budgets inside")
            chevron.clicked.connect(partial(self._toggle, row.id))      # the button takes the click: the row does not
            head.addWidget(chevron)
        else:
            head.addSpacing(_CHEVRON + _GAP)                # a spacer gets no gap of its own after it
        name_font = QFont(self.font())
        name_font.setPointSizeF(float(t.size_body))
        room = _NAME - depth * _INDENT - _CHEVRON - _GAP
        name = QLabel(QFontMetrics(name_font).elidedText(row.name, Qt.TextElideMode.ElideRight, room))
        name.setObjectName("name")
        name.setToolTip(row.name)
        name.setStyleSheet(f"color: {p.text_primary}; font-size: {t.size_body}pt; border: none;")
        head.addWidget(name, stretch=1)
        line.addWidget(cell)
        if row.ticks is None:
            bar = BudgetBar(color)
            bar.set_values(row.used, row.household, row.pace)
            line.addWidget(bar, stretch=1)
        else:
            strip = TickStrip(row.ticks)
            strip.setObjectName("ticks")
            line.addWidget(strip, stretch=1)
        left = QLabel(row.left)
        left.setObjectName("left")
        left.setFixedWidth(84)
        if row.ticks is not None:
            left.setToolTip(row.detail)                     # "9 of 10 months within budget"
        left.setAlignment(Qt.Alignment(Qt.AlignmentFlag.AlignRight) | Qt.AlignmentFlag.AlignVCenter)
        left.setStyleSheet(f"color: {color}; font-size: {t.size_body}pt; font-weight: {t.weight_semibold};"
                           " border: none;")
        line.addWidget(left)
        column.addLayout(line)

        says_note = bool(row.note) and not is_open          # inside a budget that is open the rows say it themselves
        if row.ticks is None or says_note:                  # a row of ticks has no figures: the ticks say them
            figures = QHBoxLayout()
            figures.setContentsMargins(depth * _INDENT + _CHEVRON + _GAP, 0, 0, 0)       # under the name
            figures.setSpacing(_GAP)
            muted = f"color: {p.text_muted}; font-size: {t.size_sm}pt; border: none;"
            if row.ticks is None:
                detail = QLabel(row.detail)
                detail.setObjectName("detail")
                detail.setStyleSheet(muted)
                figures.addWidget(detail)
            if says_note:
                if row.ticks is None:
                    dot = QLabel("·")
                    dot.setStyleSheet(muted)
                    figures.addWidget(dot)
                note = QLabel(row.note)
                note.setObjectName("note")
                note.setStyleSheet(f"color: {tone_color(row.note_tone)}; font-size: {t.size_sm}pt; border: none;")
                figures.addWidget(note)
            figures.addStretch()
            column.addLayout(figures)
        self._layout.addWidget(box)

        if is_open:
            for child in row.children:
                self._add(child, depth + 1)


__all__ = ["BudgetBar", "BudgetList", "TickStrip"]
