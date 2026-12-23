"""
budgie/gui/dialogs/group_pick.py

The window that picks transactions to add to a group from inside the Groups page: a searchable list of the
transactions that are not in the group yet, newest first, with a check box on each. A view of ``TransactionPicker``.
"""
from __future__ import annotations

from typing import Optional

from PyQt5.QtCore import Qt, pyqtSlot
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from budgie.gui.app import BudgieApp
from budgie.gui.binding import Binding, acting
from budgie.gui.widgets.dialog_buttons import make_default
from budgie.gui.widgets.transaction_table import TransactionTable
from budgie.viewmodels.groups import PickerState, TransactionPicker
from budgie.viewmodels.keys import Key

#: The columns of the picker; the first one carries the check box.
HEADERS = ("Date", "Description", "Account", "Amount")


class AddTransactionsDialog(QDialog):
    """Pick transactions to put in a group.

    Parameters
    ----------
    picker : TransactionPicker
        What holds the search and the checks, and puts the checked transactions in the group when the dialog is accepted.
    parent : QWidget, optional
        The window it belongs to.
    """

    def __init__(self, picker: TransactionPicker, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._vm = picker
        self._shown: tuple[Key, ...] = ()           # the keys of the rows in the table, to tell a new list from new checks
        self._loading = False                       # the table is being filled: a check that Qt reports is not the person's
        p = BudgieApp.instance().palette
        self.setWindowTitle(f"Add transactions to {picker.state.group_name}")
        self.setModal(True)
        self.resize(720, 560)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 12)
        layout.setSpacing(8)
        self._search = QLineEdit()
        self._search.setPlaceholderText("Search description or merchant…")
        self._search.setClearButtonEnabled(True)
        self._search.textChanged.connect(self._on_search)
        layout.addWidget(self._search)

        tools = QHBoxLayout()
        check = QPushButton("Check shown")
        uncheck = QPushButton("Uncheck shown")
        for button, handler in ((check, self._check_shown), (uncheck, self._uncheck_shown)):
            button.setProperty("role", "ghost")
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(handler)
            tools.addWidget(button)
        tools.addStretch()
        layout.addLayout(tools)

        self._table = TransactionTable(HEADERS, QAbstractItemView.SelectionMode.NoSelection)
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

        Binding(picker, self).changed.connect(self._redraw)
        self._redraw()

    @pyqtSlot()
    def _redraw(self) -> None:
        """Draw the snapshot: a new table when the rows changed (a search), else only the checks, the summary and the button."""
        state = self._vm.state
        keys = tuple(row.key for row in state.rows)
        self._loading = True
        if keys != self._shown:
            self._shown = keys
            self._fill(state)
        else:
            self._sync_checks(state)
        self._loading = False
        count = len(state.checked)
        self._summary.setText(state.summary)
        self._add.setEnabled(bool(count))
        self._add.setText(f"Add {count}" if count else "Add")

    def _fill(self, state: PickerState) -> None:
        """Replace the rows of the table."""
        self._table.set_rows([[row.date, row.description, row.account, row.amount_text] for row in state.rows],
                             [row.amount for row in state.rows])
        for index, row in enumerate(state.rows):
            item = self._box(index)
            item.setFlags(Qt.ItemFlags(Qt.ItemFlag.ItemIsEnabled) | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(_state_of(row.key in state.checked))

    def _box(self, row: int) -> QTableWidgetItem:
        """The cell of a row that carries its check box."""
        item = self._table.item(row, 0)
        assert item is not None, "every shown row has a first cell"
        return item

    def _sync_checks(self, state: PickerState) -> None:
        """Bring the boxes to the snapshot without touching the rows (the table keeps its place)."""
        for index, key in enumerate(self._shown):
            item = self._box(index)
            wanted = _state_of(key in state.checked)
            if item.checkState() != wanted:
                item.setCheckState(wanted)

    @pyqtSlot(str)
    def _on_search(self, text: str) -> None:
        with acting(self, self._vm):
            self._vm.search(text)

    @pyqtSlot(QTableWidgetItem)
    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        """A box was ticked by the person (not by ``_redraw``)."""
        if self._loading or item.column() != 0:
            return
        with acting(self, self._vm):
            self._vm.check(self._shown[item.row()], item.checkState() == Qt.CheckState.Checked)

    @pyqtSlot()
    def _check_shown(self) -> None:
        with acting(self, self._vm):
            self._vm.check_shown(True)

    @pyqtSlot()
    def _uncheck_shown(self) -> None:
        with acting(self, self._vm):
            self._vm.check_shown(False)

    def accept(self) -> None:
        """Put the checked transactions in the group; close when it was done, else show why and stay."""
        done = False
        with acting(self, self._vm):
            done = self._vm.submit()
        if done:
            super().accept()


def _state_of(checked: bool) -> Qt.CheckState:
    """The state of a box."""
    return Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
