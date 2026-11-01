"""
budgie/gui/dialogs/transaction_editor.py

The dialog that adds or edits one transaction.
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from PyQt5.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QFormLayout,
    QLineEdit,
    QPushButton,
    QComboBox,
    QDateEdit,
    QDoubleSpinBox,
    QDialog,
    QMessageBox,
)
from PyQt5.QtCore import (
    QDate,
)

from budgie.analysis.entries import Entry
from budgie.ledger.ids import AccountId
from budgie.ledger.records.account import AccountRecord
from budgie.gui.widgets.dialog_buttons import make_default


class TransactionEditor(QDialog):
    """
    Small modal form for creating or editing a transaction.

    Categorization is not edited here — that's the category pill / picker's
    job. Pass ``entry`` to edit an existing transaction; omit it to create.
    ``labels`` names each account in the list (see ``account_labels``): two accounts can have one name.
    """

    def __init__(
        self,
        accounts: list[AccountRecord],
        labels: dict[AccountId, str],
        entry: Optional[Entry] = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._accounts = accounts
        self.setWindowTitle("Edit Transaction" if entry else "New Transaction")
        self.setModal(True)
        self.setMinimumWidth(360)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 12)
        layout.setSpacing(10)

        form = QFormLayout()
        form.setSpacing(8)

        self._account = QComboBox()
        for account in accounts:
            self._account.addItem(labels[account.id])
        self._date = QDateEdit()
        self._date.setCalendarPopup(True)
        self._date.setDisplayFormat("yyyy-MM-dd")
        self._amount = QDoubleSpinBox()
        self._amount.setRange(-1_000_000_000, 1_000_000_000)
        self._amount.setDecimals(2)
        self._amount.setPrefix("$ ")
        self._description = QLineEdit()
        self._merchant = QLineEdit()
        self._notes = QLineEdit()

        form.addRow("Account", self._account)
        form.addRow("Date", self._date)
        form.addRow("Amount", self._amount)
        form.addRow("Description", self._description)
        form.addRow("Merchant", self._merchant)
        form.addRow("Notes", self._notes)
        layout.addLayout(form)

        footer = QHBoxLayout()
        footer.addStretch()
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        footer.addWidget(cancel_btn)
        save_btn = QPushButton("Save")
        save_btn.setProperty("role", "primary")
        save_btn.clicked.connect(self.accept)
        footer.addWidget(save_btn)
        make_default(save_btn, cancel_btn)
        layout.addLayout(footer)

        if entry is not None:
            self._account.setCurrentIndex(next(i for i, a in enumerate(accounts) if a.id == entry.account.id))
            date = entry.txn.date
            self._date.setDate(QDate(date.year, date.month, date.day))
            self._amount.setValue(float(entry.txn.amount))
            self._description.setText(entry.txn.description)
            self._merchant.setText(entry.txn.merchant)
            self._notes.setText(entry.txn.notes)
        else:
            self._date.setDate(QDate.currentDate())

    def accept(self) -> None:
        """Validate the Transaction invariants before closing."""
        if not self._description.text().strip():
            QMessageBox.warning(self, "Invalid transaction", "Description cannot be empty.")
            return
        if round(self._amount.value(), 2) == 0:
            QMessageBox.warning(self, "Invalid transaction", "Amount cannot be zero.")
            return
        super().accept()

    def values(self) -> tuple[AccountRecord, datetime, float, str, str, str]:
        """
        Return the edited fields.

        Returns
        -------
        tuple
            ``(account, date, amount, description, merchant, notes)``.
        """
        account = self._accounts[self._account.currentIndex()]
        qdate = self._date.date()
        return (
            account,
            datetime(qdate.year(), qdate.month(), qdate.day()),
            round(self._amount.value(), 2),
            self._description.text().strip(),
            self._merchant.text().strip(),
            self._notes.text().strip(),
        )
