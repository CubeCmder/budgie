"""
budgie/gui/widgets/budget_list.py

The rows of the "Budget" card: for each budget its name, a bar that fills as the allowance is used up with a marker where
an even pace would stand, what is left, and under them the figures. A row can be clicked to show the transactions of its
category.
"""
from __future__ import annotations

from functools import partial
from typing import Optional

from PyQt5.QtCore import QRectF, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QFontMetrics, QPainter, QPaintEvent
from PyQt5.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from budgie.gui.app import BudgieApp
from budgie.gui.logic.budget_card import BudgetRow
from budgie.gui.widgets.dashboard_charts import ClickableRow
from budgie.gui.widgets.layouts import clear_layout
from budgie.gui.widgets.tone import tone_color
from budgie.gui.widgets.transparent import make_transparent

_BAR = 8            # the height of the bar
_MARKER_OVERHANG = 2  # how far the pace marker stands out above and below the bar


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


class BudgetList(QWidget):
    """The rows of the card.

    Signals
    -------
    rowClicked : pyqtSignal(object)
        A row was clicked; the argument is the ``frozenset`` of filter keys of its category.
    """

    rowClicked = pyqtSignal(object)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(10)

    def set_rows(self, rows: list[BudgetRow]) -> None:
        """Draw the rows again.

        Parameters
        ----------
        rows : list[BudgetRow]
            The budgets to show, in order.
        """
        clear_layout(self._layout)
        app = BudgieApp.instance()
        p, t = app.palette, app.typo
        label_font = QFont(self.font())
        label_font.setPointSizeF(float(t.size_body))
        for row in rows:
            color = tone_color(row.tone)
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
            name = QLabel(QFontMetrics(label_font).elidedText(row.name, Qt.TextElideMode.ElideRight, 150))
            name.setToolTip(row.name)
            name.setFixedWidth(150)
            name.setStyleSheet(f"color: {p.text_primary}; font-size: {t.size_body}pt; border: none;")
            line.addWidget(name)
            bar = BudgetBar(color)
            bar.set_values(row.used, row.household, row.pace)
            line.addWidget(bar, stretch=1)
            left = QLabel(row.left)
            left.setFixedWidth(84)
            left.setAlignment(Qt.Alignment(Qt.AlignmentFlag.AlignRight) | Qt.AlignmentFlag.AlignVCenter)
            left.setStyleSheet(f"color: {color}; font-size: {t.size_body}pt; font-weight: {t.weight_semibold};"
                               " border: none;")
            line.addWidget(left)
            column.addLayout(line)

            detail = QLabel(row.detail)
            detail.setStyleSheet(f"color: {p.text_muted}; font-size: {t.size_sm}pt; border: none;")
            column.addWidget(detail)
            self._layout.addWidget(box)
        self._layout.addStretch()


__all__ = ["BudgetBar", "BudgetList"]
