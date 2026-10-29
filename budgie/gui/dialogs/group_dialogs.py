"""
budgie/gui/dialogs/group_dialogs.py

The small forms for groups: make one or edit one, and the colours new groups take in turn.
"""
from __future__ import annotations

from typing import Optional

from PyQt5.QtWidgets import (
    QCheckBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from budgie.gui.app import BudgieApp
from budgie.gui.widgets.dialog_buttons import make_default
from budgie.ledger.records.groups import GroupRecord


def group_colors() -> list[str]:
    """The colours new groups take in turn: the semantic colours of the palette, then its accent."""
    p = BudgieApp.instance().palette
    return [p.savings, p.accent, p.income, p.expense, p.amber, p.transfer]


def next_group_color(existing: int) -> str:
    """The colour for a group when ``existing`` groups already exist (they rotate)."""
    colors = group_colors()
    return colors[existing % len(colors)]


def name_taken(name: str, groups: list[GroupRecord], keep: Optional[GroupRecord] = None) -> bool:
    """Whether another group already has this name (ignoring case).

    Parameters
    ----------
    name : str
        The wanted name.
    groups : list[GroupRecord]
        The groups that exist.
    keep : GroupRecord, optional
        A group that does not count (the one being renamed).
    """
    return any(g.name.lower() == name.lower() for g in groups if keep is None or g.id != keep.id)


class GroupDialog(QDialog):
    """Name, note and the "hide from dashboard totals" switch of a group.

    Parameters
    ----------
    group : GroupRecord, optional
        The group to edit; a blank form for a new one.
    parent : QWidget, optional
        The window it belongs to.
    """

    def __init__(self, group: Optional[GroupRecord] = None, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Edit Group" if group is not None else "New Group")
        self.setModal(True)
        self.setMinimumWidth(360)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 12)
        layout.setSpacing(10)
        form = QFormLayout()
        self._name = QLineEdit(group.name if group is not None else "")
        self._name.setPlaceholderText("Condo, Trip to Japan…")
        form.addRow("Name", self._name)
        self._note = QPlainTextEdit(group.note if group is not None else "")
        self._note.setFixedHeight(64)
        self._note.setPlaceholderText("What this group is for (optional)")
        form.addRow("Note", self._note)
        layout.addLayout(form)
        self._hide = QCheckBox("Leave these transactions out of the dashboard totals")
        self._hide.setToolTip("They stay in their accounts and categories, and in the Transactions page.")
        self._hide.setChecked(bool(group.hide_from_totals) if group is not None else False)
        layout.addWidget(self._hide)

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
        if not self._name.text().strip():
            QMessageBox.warning(self, "Invalid name", "Name cannot be empty.")
            return
        super().accept()

    def values(self) -> tuple[str, str, bool]:
        """``(name, note, hide_from_totals)`` as typed (name and note trimmed)."""
        return self._name.text().strip(), self._note.toPlainText().strip(), self._hide.isChecked()
