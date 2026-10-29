"""
budgie/gui/widgets/lazy.py

A page that draws the project only while it is on screen. Every page used to redraw on every change of the project,
also the pages nobody looks at: opening a big project redrew five pages, and each edit redrew them all. Now a page that
is not visible only notes that it is out of date and redraws when it is shown.
"""
from __future__ import annotations

from typing import ClassVar, Optional

from PyQt5.QtCore import pyqtSlot
from PyQt5.QtGui import QShowEvent
from PyQt5.QtWidgets import QWidget


class ReloadingPage(QWidget):
    """A page with a ``_reload`` method that redraws it from the open project.

    A subclass connects the project's signals to ``_request_reload`` (not to ``_reload``) and writes ``_reload`` as
    before. ``_reload`` runs at once while the page is visible, and when the page is next shown after a change.

    Attributes
    ----------
    lazy : bool
        ``True`` (default) holds back the redraw of a page that is not visible. A test that reads a page it never
        shows sets it to ``False`` on the class; every page then redraws at once, as it did before.
    """

    lazy: ClassVar[bool] = True

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._stale = False

    def _reload(self) -> None:
        """Redraw the page from the open project. A subclass writes this."""
        raise NotImplementedError

    @property
    def is_stale(self) -> bool:
        """Whether the project changed since the page was drawn (it redraws when it is shown)."""
        return self._stale

    @pyqtSlot()
    def _request_reload(self) -> None:
        """The project changed: redraw now when the page is visible, else remember to do it when it is shown."""
        if self.lazy and not self.isVisible():
            self._stale = True
        else:
            self._stale = False
            self._reload()

    def refresh_if_stale(self) -> None:
        """Redraw the page when the project changed while it was not visible."""
        if self._stale:
            self._stale = False
            self._reload()

    def showEvent(self, event: QShowEvent) -> None:
        """Bring the page up to date when it appears."""
        super().showEvent(event)
        self.refresh_if_stale()


__all__ = ["ReloadingPage"]
