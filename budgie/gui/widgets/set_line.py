"""
budgie/gui/widgets/set_line.py

One line under the title of a page: how many transactions the filter lets through and what they add up to. The
Dashboard and the Transactions page show the same line, because they study the same set.
"""
from __future__ import annotations

from typing import Optional

from PyQt5.QtWidgets import QLabel, QWidget

from budgie.analysis.entries import Entry
from budgie.gui.app import BudgieApp
from budgie.gui.logic.set_summary import set_text, summarize_set


class SetLine(QLabel):
    """The count and the totals of the transactions that pass the filter."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        app = BudgieApp.instance()
        self.setStyleSheet(f"color: {app.palette.text_muted}; font-size: {app.typo.size_sm}pt;")

    def set_entries(self, shown: list[Entry], total: int) -> None:
        """Say what the filter lets through.

        Parameters
        ----------
        shown : list[Entry]
            The entries that pass the filter.
        total : int
            How many entries the ledger has.
        """
        self.setText(set_text(summarize_set(shown, total)))


__all__ = ["SetLine"]
