"""
budgie/gui/widgets/mover_list.py

One list of the "Biggest movers" card: for each category its name, a bar for the size of its change, the change, and
under them the figure now against the figure before. A row can be clicked to show the transactions of its category.
"""
from __future__ import annotations

from functools import partial

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtGui import QFont, QFontMetrics
from PyQt5.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from budgie.gui.app import BudgieApp
from budgie.gui.logic.movers_card import MoverRow
from budgie.gui.widgets.dashboard_charts import ClickableRow, ProportionBar
from budgie.gui.widgets.layouts import clear_layout
from budgie.gui.widgets.tone import tone_color
from budgie.gui.widgets.transparent import make_transparent


class MoverList(QWidget):
    """The rows of one list of movers.

    Signals
    -------
    rowClicked : pyqtSignal(object)
        A row was clicked; the argument is the ``frozenset`` of filter keys of its category.
    """

    rowClicked = pyqtSignal(object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(10)

    def set_rows(self, rows: list[MoverRow], empty: str) -> None:
        """Draw the rows again.

        Parameters
        ----------
        rows : list[MoverRow]
            The categories to show, in order.
        empty : str
            What to say when there is no row ("Nothing rose").
        """
        clear_layout(self._layout)
        app = BudgieApp.instance()
        p, t = app.palette, app.typo
        if not rows:
            hint = QLabel(empty)
            hint.setStyleSheet(f"color: {p.text_hint}; border: none;")
            self._layout.addWidget(hint)
            self._layout.addStretch()
            return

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
            name = QLabel(QFontMetrics(label_font).elidedText(row.name, Qt.TextElideMode.ElideRight, 120))
            name.setToolTip(row.name)
            name.setFixedWidth(120)
            name.setStyleSheet(f"color: {p.text_primary}; font-size: {t.size_body}pt; border: none;")
            line.addWidget(name)
            bar = ProportionBar(color)
            bar.set_fraction(row.fraction)
            line.addWidget(bar, stretch=1)
            change = QLabel(row.change)
            change.setFixedWidth(64)
            change.setAlignment(Qt.Alignment(Qt.AlignmentFlag.AlignRight) | Qt.AlignmentFlag.AlignVCenter)
            change.setStyleSheet(f"color: {color}; font-size: {t.size_body}pt; font-weight: {t.weight_semibold};"
                                 " border: none;")
            line.addWidget(change)
            column.addLayout(line)

            detail = QLabel(row.detail)
            detail.setStyleSheet(f"color: {p.text_muted}; font-size: {t.size_sm}pt; border: none;")
            column.addWidget(detail)
            self._layout.addWidget(box)
        self._layout.addStretch()


__all__ = ["MoverList"]
