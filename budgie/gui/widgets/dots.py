"""
budgie/gui/widgets/dots.py

The small filled circle that marks a colour (a group, an account type, a category type). One drawing for the pages and
widgets that need it: as a pixmap (cached), as an icon for a chip or a button, or as a label for a layout.
"""
from __future__ import annotations

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QColor, QIcon, QPainter, QPixmap
from PyQt5.QtWidgets import QLabel

_cache: dict[tuple[str, int], QPixmap] = {}


def dot_pixmap(color: str, px: int = 8) -> QPixmap:
    """A filled circle, drawn at twice the resolution so it is sharp on a high-density screen.

    Parameters
    ----------
    color : str
        The fill, as a colour name or ``#RRGGBB``.
    px : int
        The diameter in logical pixels.

    Returns
    -------
    QPixmap
        The circle on a transparent square. The same pixmap is returned for the same arguments: do not paint on it.
    """
    key = (color, px)
    cached = _cache.get(key)
    if cached is not None:
        return cached
    scale = 2
    pixmap = QPixmap(px * scale, px * scale)
    pixmap.setDevicePixelRatio(scale)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(color))
    painter.drawEllipse(0, 0, px, px)
    painter.end()
    _cache[key] = pixmap
    return pixmap


def dot_icon(color: str, px: int = 7) -> QIcon:
    """The dot as an icon, for a chip or a button.

    Parameters
    ----------
    color : str
        The fill.
    px : int
        The diameter in logical pixels.

    Returns
    -------
    QIcon
        An icon of ``dot_pixmap(color, px)``.
    """
    return QIcon(dot_pixmap(color, px))


def dot_label(color: str, px: int = 10) -> QLabel:
    """The dot as a label, to put in a layout.

    Parameters
    ----------
    color : str
        The fill.
    px : int
        The diameter in logical pixels (the label has exactly this size).

    Returns
    -------
    QLabel
        A fixed-size label showing the dot.
    """
    label = QLabel()
    label.setFixedSize(px, px)
    label.setPixmap(dot_pixmap(color, px))
    return label


__all__ = ["dot_icon", "dot_label", "dot_pixmap"]
