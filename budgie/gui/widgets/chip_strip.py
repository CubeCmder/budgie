"""
budgie/gui/widgets/chip_strip.py

A row of chips that scrolls sideways when they do not fit, with a fade at each edge that has more behind it.

The filter panel is narrow and has no horizontal bar; a row of chips that is too wide would push the panel's controls out
of view. Here the row scrolls instead (the wheel, the keyboard, a click on a chip that is half out of view), and the fade
tells the eye that there is more.
"""
from __future__ import annotations

from typing import Optional

from PyQt5.QtCore import QRectF, Qt
from PyQt5.QtGui import QColor, QLinearGradient, QPainter, QPalette, QWheelEvent
from PyQt5.QtWidgets import QAbstractButton, QFrame, QHBoxLayout, QScrollArea, QWidget

#: How far in from an edge the fade reaches, in pixels.
_FADE_WIDTH = 24


class _Fade(QWidget):
    """The gradient over one edge of the strip: the colour behind the strip, solid at the edge and clear inward.

    The colour is read from the palette each time it paints, so it follows the theme. (A graphics effect that fades the
    chips themselves would need no colour, but it paints nothing inside a parent that has an effect of its own, and the
    filter panel has one for its slide.)
    """

    def __init__(self, parent: QWidget, at_left: bool) -> None:
        super().__init__(parent)
        self._at_left = at_left
        self.setAttribute(Qt.WA_TransparentForMouseEvents)      # a click on a chip under the fade still reaches it
        self.hide()

    def paintEvent(self, _event: object) -> None:
        edge = self.palette().color(QPalette.Window)
        clear = QColor(edge)
        clear.setAlpha(0)
        gradient = QLinearGradient(0, 0, self.width(), 0)
        gradient.setColorAt(0.0, edge if self._at_left else clear)
        gradient.setColorAt(1.0, clear if self._at_left else edge)
        QPainter(self).fillRect(QRectF(self.rect()), gradient)


class _Scroller(QScrollArea):
    """A scroll area with no bars that turns the wheel into a sideways move."""

    def wheelEvent(self, event: QWheelEvent) -> None:
        bar = self.horizontalScrollBar()
        if bar.maximum() == 0:
            event.ignore()
            return
        # A mouse wheel turns vertically; a touchpad may already send a sideways move.
        delta = event.angleDelta().x() or event.angleDelta().y()
        bar.setValue(bar.value() - delta)
        event.accept()


class ChipStrip(QWidget):
    """Chips in one row that scrolls sideways, with a fade where more chips are out of view.

    Parameters
    ----------
    parent : Optional[QWidget]
        The owner.
    """

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._scroll = _Scroller(self)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setStyleSheet("QScrollArea { background: transparent; }")

        self._row = QWidget()
        self._layout = QHBoxLayout(self._row)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(4)
        self._layout.addStretch(1)
        self._scroll.setWidget(self._row)

        self._left = _Fade(self, at_left=True)
        self._right = _Fade(self, at_left=False)
        bar = self._scroll.horizontalScrollBar()
        bar.valueChanged.connect(self._update_fades)
        bar.rangeChanged.connect(self._update_fades)

    def add_chip(self, chip: QAbstractButton) -> None:
        """Put a chip at the end of the row."""
        self._layout.insertWidget(self._layout.count() - 1, chip)      # before the stretch
        self.setFixedHeight(self._row.sizeHint().height() + 2)

    def reveal(self, chip: QAbstractButton) -> None:
        """Scroll until ``chip`` is fully in view (the fade would otherwise hide half of it)."""
        self._scroll.ensureWidgetVisible(chip, _FADE_WIDTH, 0)

    def scroll_position(self) -> tuple[int, int]:
        """The sideways position and its largest value; ``(0, 0)`` when everything fits."""
        bar = self._scroll.horizontalScrollBar()
        return bar.value(), bar.maximum()

    def fades(self) -> tuple[bool, bool]:
        """Whether the left and the right edge fade (more chips are out of view on that side)."""
        return not self._left.isHidden(), not self._right.isHidden()

    def resizeEvent(self, event: object) -> None:
        self._scroll.setGeometry(self.rect())
        self._left.setGeometry(0, 0, _FADE_WIDTH, self.height())
        self._right.setGeometry(self.width() - _FADE_WIDTH, 0, _FADE_WIDTH, self.height())
        self._update_fades()

    def _update_fades(self, *_: object) -> None:
        """Fade each side that has chips beyond it."""
        value, largest = self.scroll_position()
        self._left.setVisible(value > 0)
        self._right.setVisible(value < largest)
        self._left.raise_()
        self._right.raise_()


__all__ = ["ChipStrip"]
