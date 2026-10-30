"""
budgie/gui/pages/ledger_page.py

The page that studies the ledger: an Overview (the Dashboard cards) and the Transactions (the list), as two tabs of one
page. Both show the same set of transactions, because their filter panels are kept equal (see ``FilterHub``).
"""
from __future__ import annotations

from functools import partial
from typing import Optional

from PyQt5.QtGui import QKeySequence
from PyQt5.QtWidgets import QShortcut, QStackedWidget, QVBoxLayout, QWidget

from budgie.gui.pages.dashboard_page import DashboardPage
from budgie.gui.pages.transactions_page import TransactionsPage
from budgie.gui.widgets.lazy import ReloadingPage
from budgie.gui.widgets.view_tabs import VIEWS


class LedgerPage(QWidget):
    """Two views of one set of transactions.

    Attributes
    ----------
    dashboard : DashboardPage
        The Overview tab.
    transactions : TransactionsPage
        The Transactions tab.
    """

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.dashboard = DashboardPage()
        self.transactions = TransactionsPage()
        self._order = {"overview": self.dashboard, "transactions": self.transactions}
        self._stack = QStackedWidget()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._stack)
        for key, _ in VIEWS:
            page = self._order[key]
            self._stack.addWidget(page)
            page._tabs.chosen.connect(self.show_view)       # the title of each view is the tabs
        for number, (key, _) in enumerate(VIEWS, start=1):
            QShortcut(QKeySequence(f"Ctrl+{number}"), self, activated=partial(self.show_view, key))

    def show_view(self, key: str) -> None:
        """Show one of the tabs.

        Parameters
        ----------
        key : str
            ``"overview"`` or ``"transactions"``.
        """
        page = self._order[key]
        self._stack.setCurrentWidget(page)
        for each in self._order.values():
            each._tabs.set_current(key)
        if isinstance(page, ReloadingPage):
            page.refresh_if_stale()      # the page may not be shown yet (and so gets no show event)

    def refresh_if_stale(self) -> None:
        """Redraw the tab that is shown when the project changed while it was not (the other tab waits for its turn)."""
        page = self._stack.currentWidget()
        if isinstance(page, ReloadingPage):
            page.refresh_if_stale()

    def current_view(self) -> str:
        """The key of the tab that is shown."""
        return next(key for key, page in self._order.items() if page is self._stack.currentWidget())


__all__ = ["LedgerPage"]
