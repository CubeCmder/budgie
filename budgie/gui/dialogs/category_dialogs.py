"""
budgie/gui/dialogs/category_dialogs.py

The two dialogs of the Categories page: import (or update from) a categories file, and make a new category.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from budgie.gui.app import BudgieApp
from budgie.interchange.category_sync import CategorySync, plan_sync
from budgie.ledger.records.categories import CategoryType
from budgie.ledger.state import LedgerState
from budgie.gui.widgets.dialog_buttons import make_default


class ImportCategoriesDialog(QDialog):
    """File picker with a live preview of what importing or updating from it would do.

    New categories (paths the project lacks) are always added. Categories that already exist can also be
    brought up to date: the file's rules they lack are added and a changed description is taken over. A second
    option removes the rules the file does not have. Renaming is not detected (a path is the identity of a
    category), and no category is ever deleted.
    """

    PREVIEW_LINES = 8

    def __init__(self, state: LedgerState, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._state = state
        self._sync: Optional[CategorySync] = None
        self.setWindowTitle("Import or Update Categories from JSON")
        self.setModal(True)
        self.setMinimumWidth(460)
        p = BudgieApp.instance().palette
        self._p = p

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 12)
        layout.setSpacing(10)

        form = QFormLayout()
        form.setSpacing(8)

        file_row = QHBoxLayout()
        self._path = QLineEdit()
        self._path.setPlaceholderText("categories.json…")
        self._path.editingFinished.connect(self._update_preview)
        file_row.addWidget(self._path, stretch=1)
        browse_btn = QPushButton("Browse…")
        browse_btn.clicked.connect(self._browse)
        file_row.addWidget(browse_btn)
        form.addRow("File", file_row)
        layout.addLayout(form)

        self._update_existing = QCheckBox("Update existing categories (add missing rules, new descriptions)")
        self._update_existing.setChecked(True)
        self._update_existing.toggled.connect(self._on_options_changed)
        layout.addWidget(self._update_existing)
        self._remove_missing = QCheckBox("Also remove rules that are not in the file")
        self._remove_missing.setToolTip("Rules you tuned or added in the app are removed too. Undo (Ctrl+Z) brings them back.")
        self._remove_missing.toggled.connect(self._on_options_changed)
        layout.addWidget(self._remove_missing)

        self._hint = QLabel("Choose a file to see what would change.")
        self._hint.setWordWrap(True)
        self._hint.setStyleSheet(f"color: {p.text_muted};")
        layout.addWidget(self._hint)
        self._details = QLabel()
        self._details.setWordWrap(True)
        self._details.setStyleSheet(f"color: {p.text_muted}; font-size: 11px;")
        self._details.hide()
        layout.addWidget(self._details)

        footer = QHBoxLayout()
        footer.addStretch()
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        footer.addWidget(cancel_btn)
        self._import_btn = QPushButton("Apply")
        self._import_btn.setProperty("role", "primary")
        self._import_btn.setEnabled(False)
        self._import_btn.clicked.connect(self.accept)
        footer.addWidget(self._import_btn)
        make_default(self._import_btn, cancel_btn)
        layout.addLayout(footer)

    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Choose categories file", "", "JSON (*.json);;All files (*)",
        )
        if path:
            self._path.setText(path)
            self._update_preview()

    def _on_options_changed(self) -> None:
        """Removal only makes sense while updating; then plan again with the new options."""
        self._remove_missing.setEnabled(self._update_existing.isChecked())
        self._update_preview()

    def _update_preview(self) -> None:
        """Read the file and say what applying it would do."""
        self._sync = None
        self._import_btn.setEnabled(False)
        self._details.hide()
        text = self._path.text().strip()
        if not text:
            return
        updating = self._update_existing.isChecked()
        try:
            sync = plan_sync(self._state, Path(text), update_existing=updating,
                             remove_missing=updating and self._remove_missing.isChecked())
        except (OSError, ValueError) as exc:
            self._hint.setStyleSheet(f"color: {self._p.expense};")
            self._hint.setText(f"Cannot read the file: {exc}")
            return
        self._hint.setStyleSheet(f"color: {self._p.amber if sync.problems else self._p.text_muted};")
        self._hint.setText(sync.summary())
        lines = sync.details(self.PREVIEW_LINES)
        if lines:
            self._details.setText("\n".join(lines))
            self._details.show()
        self._sync = sync
        self._import_btn.setEnabled(not sync.is_empty)

    def accept(self) -> None:
        if self._sync is None:
            self._update_preview()
        if self._sync is None:
            QMessageBox.warning(self, "No file", "Choose a JSON file to import.")
            return
        super().accept()

    def sync(self) -> Optional[CategorySync]:
        """The plan for the chosen file and options, ``None`` when the file could not be read."""
        return self._sync

    def updating(self) -> bool:
        """Whether the plan updates the categories that exist (the box is ticked) and not only adds new ones."""
        return self._update_existing.isChecked()


class NewCategoryDialog(QDialog):
    """Minimal modal for adding a top-level category under a chosen type."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("New Category")
        self.setModal(True)
        self.setMinimumWidth(320)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 12)
        layout.setSpacing(10)

        form = QFormLayout()
        form.setSpacing(8)
        self._type = QComboBox()
        for ct in CategoryType:
            self._type.addItem(ct.value)
        self._name = QLineEdit()
        form.addRow("Type", self._type)
        form.addRow("Name", self._name)
        layout.addLayout(form)

        footer = QHBoxLayout()
        footer.addStretch()
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        footer.addWidget(cancel_btn)
        create_btn = QPushButton("Create")
        create_btn.setProperty("role", "primary")
        create_btn.clicked.connect(self.accept)
        footer.addWidget(create_btn)
        make_default(create_btn, cancel_btn)
        layout.addLayout(footer)

    def accept(self) -> None:
        if not self._name.text().strip():
            QMessageBox.warning(self, "Invalid name", "Name cannot be empty.")
            return
        super().accept()

    def values(self) -> tuple[CategoryType, str]:
        return CategoryType(self._type.currentText()), self._name.text().strip()
