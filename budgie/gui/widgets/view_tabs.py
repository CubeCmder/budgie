"""
budgie/gui/widgets/view_tabs.py

The title of a page that has more than one view, as tabs: "Overview" and "Transactions" in the size of a page title,
the one on screen dark and the other grey. Each view of the page has its own copy of the tabs in its topbar, and the
host keeps them equal.
"""
from __future__ import annotations

from typing import Optional

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import QButtonGroup, QHBoxLayout, QSizePolicy, QToolButton, QWidget

#: The views of the page, in order: the key the host uses and the words on the tab.
VIEWS: tuple[tuple[str, str], ...] = (("overview", "Overview"), ("transactions", "Transactions"))


class ViewTabs(QWidget):
    """A row of tabs that look like a page title.

    Signals
    -------
    chosen : pyqtSignal(str)
        The user clicked a tab; the argument is its key (``"overview"`` or ``"transactions"``).
    """

    chosen = pyqtSignal(str)

    def __init__(self, current: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Preferred)      # the actions give way, not the title
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._buttons: dict[str, QToolButton] = {}
        for key, text in VIEWS:
            button = QToolButton()
            button.setText(text)
            button.setProperty("role", "view-tab")
            button.setCheckable(True)
            button.setCursor(Qt.PointingHandCursor)
            button.setToolTip(f"Show the {text.lower()}")
            button.clicked.connect(lambda _checked=False, k=key: self.chosen.emit(k))
            self._group.addButton(button)
            layout.addWidget(button)
            self._buttons[key] = button
        self.set_current(current)

    def set_current(self, key: str) -> None:
        """Mark a tab as the one on screen, without reporting a choice.

        Parameters
        ----------
        key : str
            ``"overview"`` or ``"transactions"``.
        """
        self._buttons[key].setChecked(True)

    def current(self) -> str:
        """The key of the tab that is marked."""
        return next(key for key, button in self._buttons.items() if button.isChecked())


__all__ = ["VIEWS", "ViewTabs"]
