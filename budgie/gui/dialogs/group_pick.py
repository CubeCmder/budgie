"""
budgie/gui/dialogs/group_pick.py

The window that picks transactions to add to a group from inside the Groups page: a searchable list of the
transactions that are not in the group yet, newest first, with a check box on each.
"""
from __future__ import annotations

from typing import Optional

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from budgie.gui.app import BudgieApp
from budgie.gui.widgets.dialog_buttons import make_default
from budgie.gui.widgets.padded_table import pad_columns
from budgie.analysis.entries import Entry
from budgie.ledger.ids import TransactionId

#: The most rows the list draws at once; a search narrows it. Keeps a project of tens of thousands responsive.
SHOWN_LIMIT = 500


def matching_rows(rows: list[Entry], text: str, limit: int = SHOWN_LIMIT) -> tuple[list[Entry], int]:
    """The rows whose description or merchant contains ``text``, newest first.

    Parameters
    ----------
    rows : list[Entry]
        The candidates.
    text : str
        What to look for (ignoring case); empty matches everything.
    limit : int
        Most rows to return.

    Returns
    -------
    tuple[list[Entry], int]
        At most ``limit`` rows, and how many matched in all.
    """
    needle = text.strip().lower()
    found = [r for r in rows if not needle or needle in f"{r.txn.description} {r.txn.merchant}".lower()]
    found.sort(key=lambda r: (r.txn.date, str(r.txn.id)), reverse=True)
    return found[:limit], len(found)


class AddTransactionsDialog(QDialog):
    """Pick transactions to put in a group.

    Parameters
    ----------
    group_name : str
        Shown in the title.
    rows : list[Entry]
        The transactions that are not in the group yet.
    parent : QWidget, optional
        The window it belongs to.
    """

    def __init__(self, group_name: str, rows: list[Entry], parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._rows = rows
        self._checked: set[TransactionId] = set()
        self._shown: list[Entry] = []
        self._loading = False
        p = BudgieApp.instance().palette
        self.setWindowTitle(f"Add transactions to {group_name}")
        self.setModal(True)
        self.resize(720, 560)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 12)
        layout.setSpacing(8)
        self._search = QLineEdit()
        self._search.setPlaceholderText("Search description or merchant…")
        self._search.setClearButtonEnabled(True)
        self._search.textChanged.connect(lambda _: self._fill())
        layout.addWidget(self._search)

        tools = QHBoxLayout()
        for text, checked in (("Check shown", True), ("Uncheck shown", False)):
            button = QPushButton(text)
            button.setProperty("role", "ghost")
            button.setCursor(Qt.PointingHandCursor)
            button.clicked.connect(lambda _c=False, v=checked: self._set_shown(v))
            tools.addWidget(button)
        tools.addStretch()
        layout.addLayout(tools)

        self._table = QTableWidget(0, 4)
        self._table.setHorizontalHeaderLabels(["Date", "Description", "Account", "Amount"])
        self._table.verticalHeader().hide()
        pad_columns(self._table)
        self._table.setSelectionMode(QAbstractItemView.NoSelection)
        self._table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        header = self._table.horizontalHeader()
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        self._table.itemChanged.connect(self._on_item_changed)
        layout.addWidget(self._table, stretch=1)

        self._summary = QLabel()
        self._summary.setStyleSheet(f"color: {p.text_muted};")
        layout.addWidget(self._summary)

        footer = QHBoxLayout()
        footer.addStretch()
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        footer.addWidget(cancel)
        self._add = QPushButton("Add")
        self._add.setProperty("role", "primary")
        self._add.clicked.connect(self.accept)
        footer.addWidget(self._add)
        make_default(self._add, cancel)
        layout.addLayout(footer)
        self._fill()

    def selected_ids(self) -> list[TransactionId]:
        """The ids of the transactions checked (also those a later search hid)."""
        return [r.id for r in self._rows if r.id in self._checked]

    def _fill(self) -> None:
        """Draw the rows that match the search."""
        self._shown, total = matching_rows(self._rows, self._search.text())
        self._loading = True
        self._table.setRowCount(len(self._shown))
        for index, entry in enumerate(self._shown):
            amount = float(entry.txn.amount)
            cells = [entry.txn.date.strftime("%Y-%m-%d"), entry.txn.description, entry.account_label, f"{amount:,.2f}"]
            for column, text in enumerate(cells):
                item = QTableWidgetItem(text)
                flags = Qt.ItemIsEnabled
                if column == 0:
                    flags |= Qt.ItemIsUserCheckable
                    item.setCheckState(Qt.Checked if entry.id in self._checked else Qt.Unchecked)
                if column == 3:
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                item.setFlags(flags)
                self._table.setItem(index, column, item)
        self._loading = False
        more = f" (the newest {len(self._shown)} of {total:,} are shown; search to narrow)" if total > len(self._shown) else ""
        self._more = more
        self._update_summary()

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if self._loading or item.column() != 0:
            return
        entry = self._shown[item.row()]
        if item.checkState() == Qt.Checked:
            self._checked.add(entry.id)
        else:
            self._checked.discard(entry.id)
        self._update_summary()

    def _set_shown(self, checked: bool) -> None:
        """Check or uncheck every row that is shown."""
        self._loading = True
        for index, entry in enumerate(self._shown):
            self._table.item(index, 0).setCheckState(Qt.Checked if checked else Qt.Unchecked)
            (self._checked.add if checked else self._checked.discard)(entry.id)
        self._loading = False
        self._update_summary()

    def _update_summary(self) -> None:
        count = len(self._checked)
        self._summary.setText(f"{count} transaction{'s' * (count != 1)} checked{self._more}")
        self._add.setEnabled(bool(count))
        self._add.setText(f"Add {count}" if count else "Add")
