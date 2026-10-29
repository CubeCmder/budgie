"""
budgie/gui/widgets/busy.py

A spinner over a window while a project is read in the background. ``BusyOverlay`` is the picture (a veil, a
spinner in the budgie's green and a line of text); ``OpeningFeedback`` shows it for a window while the
``ProjectManager`` opens a project, and tells the user when the project cannot be opened.
"""
from __future__ import annotations

from typing import Optional

from PyQt5.QtCore import QEvent, QObject, QRectF, Qt, pyqtSlot
from PyQt5.QtGui import QColor, QPainter, QPainterPath
from PyQt5.QtWidgets import QLabel, QMessageBox, QWidget
from pyqtspinner import WaitingSpinner

from budgie.gui.project_manager import ProjectManager

_SPINNER_RADIUS = 16
_LABEL_GAP = 28          # space between the spinner and the text under it


class BusyOverlay(QWidget):
    """A veil with a spinner and a line of text, over the whole of its parent.

    It takes the mouse while it shows, so nothing under it can be clicked. It follows the size of its parent.

    Parameters
    ----------
    parent : QWidget
        The window to cover.
    corner_radius : int
        Rounds the veil's corners, for a parent that has rounded corners (the welcome window).
    """

    def __init__(self, parent: QWidget, corner_radius: int = 0) -> None:
        super().__init__(parent)
        from budgie.gui.app import BudgieApp          # the app owns the palette; it imports the windows

        palette = BudgieApp.instance().palette
        self._veil = QColor(palette.surface)
        self._veil.setAlpha(238)
        self._radius = corner_radius
        self._spinner = WaitingSpinner(
            self, center_on_parent=True, disable_parent_when_spinning=False,
            roundness=100.0, fade=70.0, lines=14, line_length=11, line_width=3, radius=_SPINNER_RADIUS,
            speed=1.1, color=QColor(palette.brand_green),
        )
        self._text = QLabel("", self)
        self._text.setAlignment(Qt.AlignCenter)
        self._text.setStyleSheet(f"color: {palette.text_primary}; background: transparent;")
        self.hide()
        parent.installEventFilter(self)

    @property
    def is_spinning(self) -> bool:
        """Whether the veil is up and the spinner turns."""
        return self._spinner.is_spinning

    def start(self, text: str = "") -> None:
        """Cover the parent and start the spinner.

        Parameters
        ----------
        text : str
            A line under the spinner, for example ``"Opening Home…"``.
        """
        self._text.setText(text)
        self._fit()
        self.show()
        self.raise_()
        self._spinner.start()

    def stop(self) -> None:
        """Stop the spinner and take the veil away."""
        self._spinner.stop()
        self.hide()

    def _fit(self) -> None:
        """Cover the parent and put the text under the middle."""
        parent = self.parentWidget()
        if parent is None:
            return
        self.setGeometry(parent.rect())
        width = max(self.width() - 40, 100)
        self._text.setGeometry(20, self.height() // 2 + _LABEL_GAP, width, self._text.sizeHint().height() + 4)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """Keep up with the size of the parent."""
        if watched is self.parentWidget() and event.type() == QEvent.Resize and self.isVisible():
            self._fit()
        return False

    def paintEvent(self, event: QEvent) -> None:
        """Paint the veil."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        outline = QPainterPath()
        outline.addRoundedRect(QRectF(self.rect()), self._radius, self._radius)
        painter.fillPath(outline, self._veil)

    def mousePressEvent(self, event: QEvent) -> None:
        """Take the click: the window under the veil is not available."""
        event.accept()

    def mouseReleaseEvent(self, event: QEvent) -> None:
        event.accept()


class OpeningFeedback(QObject):
    """Shows a ``BusyOverlay`` on a window while a project opens, and the reason when it does not.

    Several windows can have one: each reacts only while it is visible, so the one the user looks at shows the
    spinner and the message.

    Parameters
    ----------
    window : QWidget
        The window to cover.
    projects : ProjectManager
        Whose ``openStarted``, ``openFinished`` and ``openFailed`` signals to follow.
    corner_radius : int
        See ``BusyOverlay``.
    """

    def __init__(self, window: QWidget, projects: ProjectManager, corner_radius: int = 0) -> None:
        super().__init__(window)
        self._window = window
        self.overlay = BusyOverlay(window, corner_radius)
        projects.openStarted.connect(self._on_started)
        projects.openFinished.connect(self._on_finished)
        projects.openFailed.connect(self._on_failed)

    @pyqtSlot(str)
    def _on_started(self, name: str) -> None:
        if self._window.isVisible():
            self.overlay.start(f"Opening {name}…")

    @pyqtSlot()
    def _on_finished(self) -> None:
        self.overlay.stop()

    @pyqtSlot(str)
    def _on_failed(self, reason: str) -> None:
        if self._window.isVisible():
            self.overlay.stop()
            QMessageBox.warning(self._window, "Open project", reason)


__all__ = ["BusyOverlay", "OpeningFeedback"]
