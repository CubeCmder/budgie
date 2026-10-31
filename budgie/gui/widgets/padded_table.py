"""
budgie/gui/widgets/padded_table.py

Air between the columns of a table. A stylesheet ``padding`` on ``QTableView::item`` only widens the cell on its
right (the text still starts at the left edge), so the padding is done by a delegate that draws the text inside
the cell, the same on both sides.
"""
from __future__ import annotations

from PyQt5.QtCore import QModelIndex, QSize, Qt
from PyQt5.QtGui import QPainter, QPalette
from PyQt5.QtWidgets import QAbstractItemView, QStyle, QStyledItemDelegate, QStyleOptionViewItem


class PaddedDelegate(QStyledItemDelegate):
    """Draws the text of a cell with ``pad`` pixels of room on its left and on its right.

    Parameters
    ----------
    pad : int
        The room on each side, in pixels.
    parent : QObject, optional
        The owner (the table).
    """

    def __init__(self, pad: int = 12, parent=None) -> None:
        super().__init__(parent)
        self._pad = pad

    def sizeHint(self, option: QStyleOptionViewItem, index: QModelIndex) -> QSize:
        """The size of the cell: the text and the room on both sides."""
        size = super().sizeHint(option, index)
        return QSize(size.width() + 2 * self._pad, size.height())

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        """Draw the background and the selection as usual, then the text inside the padded rectangle."""
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        text, opt.text = opt.text, ""
        widget = option.widget
        style = widget.style() if widget is not None else None
        if style is None:
            return super().paint(painter, option, index)
        style.drawControl(QStyle.CE_ItemViewItem, opt, painter, widget)           # background, selection, focus
        role = QPalette.HighlightedText if opt.state & QStyle.State_Selected else QPalette.Text
        painter.save()
        painter.setFont(opt.font)
        painter.setPen(opt.palette.color(QPalette.Active, role))
        rect = option.rect.adjusted(self._pad, 0, -self._pad, 0)
        painter.drawText(rect, int(opt.displayAlignment), opt.fontMetrics.elidedText(text, Qt.ElideRight, rect.width()))
        painter.restore()


def pad_columns(table: QAbstractItemView, pad: int = 12) -> None:
    """Give a table air between its columns.

    Parameters
    ----------
    table : QAbstractItemView
        The table (or list) to change.
    pad : int
        The room on each side of a cell's text, in pixels.
    """
    table.setItemDelegate(PaddedDelegate(pad, table))
