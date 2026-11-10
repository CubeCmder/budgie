"""
budgie/gui/widgets/sliding_panel.py

A panel at the side of a page that slides and fades in and out: the filter panel on the left of the Ledger, the card
store on the right of the Overview. The panel has one width (``WIDTH``); the slide moves its maximum width between
that and nothing, so the content beside it takes the room as it goes.
"""
from __future__ import annotations

from typing import Optional

from PyQt5.QtCore import (
    QAbstractAnimation, QEasingCurve, QParallelAnimationGroup, QPropertyAnimation, QVariantAnimation,
)
from PyQt5.QtWidgets import QFrame, QGraphicsOpacityEffect, QWidget


class SlidingPanel(QFrame):
    """A side panel of a fixed width that ``slide_to`` shows and folds away.

    Parameters
    ----------
    parent : Optional[QWidget]
        The parent widget.
    shown : bool
        Whether the panel starts at its full width (the default) or folded away.
    """

    #: The width of the panel when it is shown, in pixels.
    WIDTH = 280

    def __init__(self, parent: Optional[QWidget] = None, shown: bool = True) -> None:
        super().__init__(parent)
        self._fx = QGraphicsOpacityEffect(self)          # the fade of the slide
        self._fx.setOpacity(1.0 if shown else 0.0)
        self.setGraphicsEffect(self._fx)
        self._slide: Optional[QAbstractAnimation] = None
        self._open = shown
        if shown:
            self.setFixedWidth(self.WIDTH)
        else:
            self.setMinimumWidth(0)
            self.setMaximumWidth(0)

    def is_open(self) -> bool:
        """Whether the panel is shown or on its way in (``False`` once it was told to fold away)."""
        return self._open

    def slide_to(self, visible: bool) -> None:
        """Slide and fade the panel in or out.

        Parameters
        ----------
        visible : bool
            ``True`` to show the panel at its full width, ``False`` to fold it away.
        """
        self._open = visible
        if self._slide is not None:
            self._slide.stop()
        self.setMinimumWidth(0)

        slide = QPropertyAnimation(self, b"maximumWidth")
        slide.setDuration(200)
        slide.setEasingCurve(QEasingCurve.InOutCubic)
        slide.setStartValue(self.maximumWidth())
        slide.setEndValue(self.WIDTH if visible else 0)

        fade = QVariantAnimation()
        fade.setDuration(180)
        fade.setStartValue(float(self._fx.opacity()))
        fade.setEndValue(1.0 if visible else 0.0)
        fade.valueChanged.connect(lambda v: self._fx.setOpacity(float(v)))

        group = QParallelAnimationGroup(self)
        group.addAnimation(slide)
        group.addAnimation(fade)

        def _done() -> None:
            self._slide = None
            if visible:
                self.setFixedWidth(self.WIDTH)
        group.finished.connect(_done)
        self._slide = group
        group.start(QAbstractAnimation.DeletionPolicy.DeleteWhenStopped)


__all__ = ["SlidingPanel"]
