"""
budgie/gui/widgets/transaction_table.py

The one table that lists transactions. Every page and dialog that shows transactions as rows (Groups, Audit, the group
picker, the import preview, the categorize preview) uses it, so they look and behave the same: no row numbers, no grid,
the description takes the spare room, the amount is on the right and green or red, and the columns have air between
them (``widgets/padded_table.py``).

``TransactionTable`` takes the text of the cells. ``EntryTable`` is the same table for ``Entry`` rows.
"""
from __future__ import annotations

from typing import Callable, Optional, Sequence

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QBrush, QColor
from PyQt5.QtWidgets import QAbstractItemView, QHeaderView, QTableWidget, QTableWidgetItem, QWidget

from budgie.analysis.entries import Entry
from budgie.gui.app import BudgieApp
from budgie.gui.logic.money import fmt_cents
from budgie.gui.logic.presentation import pill_text
from budgie.gui.widgets.padded_table import pad_columns
from budgie.ledger.ids import TransactionId

AMOUNT = "Amount"
DESCRIPTION = "Description"


class TransactionTable(QTableWidget):
    """A read-only table of transactions (or things like them), filled with ``set_rows``.

    Parameters
    ----------
    headers : Sequence[str]
        The column titles. The column titled ``"Description"`` takes the spare room and the one titled ``"Amount"`` is
        right-aligned and coloured by its sign; the others fit their content.
    selection : QAbstractItemView.SelectionMode
        How rows are selected (default: several rows, whole rows).
    parent : QWidget, optional
        The owner.
    """

    def __init__(self, headers: Sequence[str], selection: QAbstractItemView.SelectionMode = QAbstractItemView.ExtendedSelection,
                 parent: Optional[QWidget] = None) -> None:
        super().__init__(0, len(headers), parent)
        self._headers = list(headers)
        self.setHorizontalHeaderLabels(self._headers)
        self.verticalHeader().hide()
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(selection)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setShowGrid(False)
        pad_columns(self)
        header = self.horizontalHeader()
        for index, title in enumerate(self._headers):
            header.setSectionResizeMode(index, QHeaderView.Stretch if title == DESCRIPTION else QHeaderView.ResizeToContents)

    def set_rows(self, rows: Sequence[Sequence[str]], amounts: Optional[Sequence[float]] = None,
                 colors: Optional[Sequence[Optional[str]]] = None) -> None:
        """Replace the rows.

        Parameters
        ----------
        rows : Sequence[Sequence[str]]
            The text of each cell, one sequence per row, as many cells as headers.
        amounts : Sequence[float], optional
            The amount of each row, to colour the ``"Amount"`` cell green or red. Without it the cell has the colour
            of the text.
        colors : Sequence[str or None], optional
            A colour for the whole of a row (for rows that need attention, or are already known); ``None`` keeps the
            ordinary colours. It wins over the colour of the amount.
        """
        p = BudgieApp.instance().palette
        amount_at = self._headers.index(AMOUNT) if AMOUNT in self._headers else None
        self.setRowCount(len(rows))
        for r, cells in enumerate(rows):
            for c, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if c == amount_at:
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    if amounts is not None:
                        item.setForeground(QBrush(QColor(p.signed_amount_color(amounts[r]))))
                if colors is not None and colors[r] is not None:
                    item.setForeground(QBrush(QColor(colors[r])))
                self.setItem(r, c, item)

    def fit_height(self, most: int = 420) -> None:
        """Make the table as tall as its rows, so a short list leaves no empty room; a long one stops at a limit and scrolls.

        Parameters
        ----------
        most : int
            The tallest the table may be, in pixels.
        """
        wanted = 38 + 30 * max(self.rowCount(), 1)                  # the header and a row each
        if wanted <= most:
            self.setFixedHeight(wanted)
        else:
            self.setMinimumHeight(most)
            self.setMaximumHeight(16777215)                         # Qt's QWIDGETSIZE_MAX: no limit above


#: The columns an ``EntryTable`` can show, by key: the title and how to read the cell from an entry (and the function
#: that writes the account).
_ENTRY_COLUMNS: dict[str, tuple[str, Callable[[Entry, Callable[[Entry], str]], str]]] = {
    "date": ("Date", lambda e, name: e.txn.date.strftime("%Y-%m-%d")),
    "description": (DESCRIPTION, lambda e, name: e.txn.description),
    "account": ("Account", lambda e, name: name(e)),
    "category": ("Category", lambda e, name: pill_text(e)),
    "amount": (AMOUNT, lambda e, name: fmt_cents(e.txn.amount)),
}


class EntryTable(TransactionTable):
    """A ``TransactionTable`` of ledger entries, filled with ``set_entries``.

    Parameters
    ----------
    columns : Sequence[str]
        Which columns, left to right, by key: ``"date"``, ``"description"``, ``"account"``, ``"category"``, ``"amount"``.
    selection : QAbstractItemView.SelectionMode
        How rows are selected.
    parent : QWidget, optional
        The owner.
    """

    def __init__(self, columns: Sequence[str] = ("date", "description", "account", "category", "amount"),
                 selection: QAbstractItemView.SelectionMode = QAbstractItemView.ExtendedSelection,
                 parent: Optional[QWidget] = None) -> None:
        super().__init__([_ENTRY_COLUMNS[key][0] for key in columns], selection, parent)
        self._keys = list(columns)

    def set_entries(self, entries: Sequence[Entry], name: Callable[[Entry], str] = lambda e: e.account_label,
                    checked: Optional[set[TransactionId]] = None) -> None:
        """Replace the rows by these entries.

        Parameters
        ----------
        entries : Sequence[Entry]
            The entries, one per row, in the order to show.
        name : Callable[[Entry], str]
            How to write the account of an entry (default: its label; a page may add the owner).
        checked : set[TransactionId], optional
            Makes the first column checkable (its box set for the ids in the set); without it there are no boxes. The
            caller listens to ``itemChanged`` and reads ``item(row, 0).checkState()``.
        """
        self.set_rows([[_ENTRY_COLUMNS[key][1](e, name) for key in self._keys] for e in entries],
                      [float(e.txn.amount) for e in entries])
        if checked is not None:
            for r, entry in enumerate(entries):
                item = self.item(r, 0)
                item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
                item.setCheckState(Qt.Checked if entry.id in checked else Qt.Unchecked)
