"""
budgie/gui/pages/ledger_page.py

The page that studies the ledger: an Overview (the Dashboard cards) and the Transactions (the list), as two tabs of one
page. Both show the same set of transactions, because their filter panels are kept equal (see ``FilterHub``).
"""
from __future__ import annotations

from datetime import date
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
        self.transactions.backRequested.connect(self.leave_drill)
        for number, (key, _) in enumerate(VIEWS, start=1):
            QShortcut(QKeySequence(f"Ctrl+{number}"), self, activated=partial(self.show_view, key))

    def show_view(self, key: str) -> None:
        """Show one of the tabs.

        Parameters
        ----------
        key : str
            ``"overview"`` or ``"transactions"``.
        """
        if key == "overview" or self.current_view() != key:
            self.transactions.end_drill()       # a tab of its own: what was clicked on the Overview is let go
        page = self._order[key]
        self._stack.setCurrentWidget(page)
        for each in self._order.values():
            each._tabs.set_current(key)
        if isinstance(page, ReloadingPage):
            page.refresh_if_stale()      # the page may not be shown yet (and so gets no show event)

    def drill_into_categories(self, keys: set) -> None:
        """Show the transactions of the categories that were clicked, within the filter (which stays as it is).

        Parameters
        ----------
        keys : set
            Category keys in the roll-up vocabulary of the other pages.
        """
        self._show_for_drill()
        self.transactions.drill_into_categories(keys)

    def drill_into_period(self, first: date, last: date) -> None:
        """Show the transactions of the days that were clicked, within the filter (which stays as it is)."""
        self._show_for_drill()
        self.transactions.drill_into_period(first, last)

    def _show_for_drill(self) -> None:
        """Bring the Transactions tab to the screen and up to date, without changing what it shows yet."""
        self._stack.setCurrentWidget(self.transactions)
        for each in self._order.values():
            each._tabs.set_current("transactions")
        self.transactions.refresh_if_stale()     # the drill is read against the categories the tab knows

    def leave_drill(self) -> None:
        """Back to the Overview, which was never changed, when a drill is on screen; the drill ends."""
        if self.in_drill:
            self.show_view("overview")

    @property
    def in_drill(self) -> bool:
        """Whether the Transactions tab shows what was clicked on the Overview."""
        return self.transactions.in_drill

    def refresh_if_stale(self) -> None:
        """Redraw the tab that is shown when the project changed while it was not (the other tab waits for its turn)."""
        page = self._stack.currentWidget()
        if isinstance(page, ReloadingPage):
            page.refresh_if_stale()

    def current_view(self) -> str:
        """The key of the tab that is shown."""
        return next(key for key, page in self._order.items() if page is self._stack.currentWidget())


__all__ = ["LedgerPage"]
