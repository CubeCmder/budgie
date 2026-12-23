"""
budgie/gui/dialogs/group_dialogs.py

The small form for groups: make one or edit one. A view of ``GroupForm``: it shows what the form holds, hands back what was
typed, and stays open when the form refuses it.
"""
from __future__ import annotations

from typing import Optional

from PyQt5.QtWidgets import (
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from budgie.gui.app import BudgieApp
from budgie.gui.binding import acting
from budgie.gui.widgets.dialog_buttons import make_default
from budgie.viewmodels.groups import GroupForm


def group_colors() -> list[str]:
    """The colours new groups take in turn: the semantic colours of the palette, then its accent."""
    p = BudgieApp.instance().palette
    return [p.savings, p.accent, p.income, p.expense, p.amber, p.transfer]


class GroupDialog(QDialog):
    """Name and note of a group.

    Parameters
    ----------
    form : GroupForm
        What makes or edits the group. The dialog closes when the form says it was done; a refusal is shown and the dialog
        stays, with what was typed.
    parent : QWidget, optional
        The window it belongs to.
    """

    def __init__(self, form: GroupForm, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._vm = form
        state = form.state
        self.setWindowTitle("New Group" if state.is_new else "Edit Group")
        self.setModal(True)
        self.setMinimumWidth(360)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 12)
        layout.setSpacing(10)
        fields = QFormLayout()
        self._name = QLineEdit(state.name)
        self._name.setPlaceholderText("Condo, Trip to Japan…")
        fields.addRow("Name", self._name)
        self._note = QPlainTextEdit(state.note)
        self._note.setFixedHeight(64)
        self._note.setPlaceholderText("What this group is for (optional)")
        fields.addRow("Note", self._note)
        layout.addLayout(fields)

        footer = QHBoxLayout()
        footer.addStretch()
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        footer.addWidget(cancel)
        save = QPushButton("Save")
        save.setProperty("role", "primary")
        save.clicked.connect(self.accept)
        footer.addWidget(save)
        make_default(save, cancel)
        layout.addLayout(footer)
        self._name.setFocus()

    def accept(self) -> None:
        """Hand what was typed to the form; close when it was done, else show why and stay."""
        done = False
        with acting(self, self._vm):
            done = self._vm.submit(self._name.text(), self._note.toPlainText())
        if done:
            super().accept()
