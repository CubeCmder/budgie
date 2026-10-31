"""
budgie/gui/dialogs/import_wizard.py

CSV import flow: file picker, then a preview step with column-mapping controls (date / description /
amount / optional merchant & bank id), then a confirm step that shows what the import would do and
lets the user decide about rows held back as probable duplicates.

The logic (reading, planning, describing rows) lives in ``import_flow``; this module is the dialog.
The last-used column mapping is remembered per account (QSettings), so re-importing a statement
from the same bank is a two-click affair.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from PyQt5.QtCore import Qt, pyqtSlot
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from budgie.gui.app import BudgieApp
from budgie.gui.widgets.padded_table import pad_columns
from budgie.gui.logic.import_flow import HELD, KNOWN, NEW, PROBLEM, DraftPreview, build_preview, read_headers
from budgie.gui.settings import app_settings
from budgie.ledger.accounts import account_labels
from budgie.gui.style import painted_icon
from budgie.interchange.core import SuspectedRun, Verdict
from budgie.readers.parsed import ColumnMapping
from budgie.readers.suggest import suggest_column_mapping
from budgie.ledger.records.account import AccountRecord, SignConvention

_NONE_LABEL = "— none —"
_AUTO_LABEL = "Auto-detect"
_PREVIEW_ROWS = 60          # rows shown in the table

_DELIMITERS: list[tuple[str, Optional[str]]] = [
    (_AUTO_LABEL, None), ("Comma  ( , )", ","), ("Semicolon  ( ; )", ";"), ("Tab", "\t"),
]

# Sign options: None = follow the account's own convention.
_SIGN_OPTIONS: list[tuple[str, Optional[SignConvention]]] = [
    ("Auto — follow account type", None),
    ("Positive is expense (credit cards)", SignConvention.PositiveIsExpense),
    ("Negative is expense (checking/savings)", SignConvention.NegativeIsExpense),
]

# (field of ColumnMapping, label, optional)
_MAPPING_ROWS = [
    ("date", "Date column", False),
    ("amount", "Amount column", False),
    ("description", "Description column", False),
    ("merchant", "Merchant column", True),
    ("ext_id", "Bank ID column", True),
]

_STATUS_TEXT = {NEW: "new", KNOWN: "already imported", HELD: "held back", PROBLEM: "problem"}


class ImportWizard(QDialog):
    """
    Three-step modal import flow: pick file → map & preview → confirm.

    On Import the transactions are added to the chosen account as one change of the project (it is
    saved and can be undone); ``imported_count`` carries the result.
    """

    def __init__(self, parent: QWidget | None = None, path: Optional[str] = None) -> None:
        super().__init__(parent)
        app = BudgieApp.instance()
        self._p = app.palette
        self._projects = app.projects
        self._settings = app_settings()

        self._path: Optional[Path] = None
        self._headers: list[str] = []
        self._preview: Optional[DraftPreview] = None
        self._run_checks: list[tuple[QCheckBox, SuspectedRun]] = []
        self.imported_count = 0

        self.setWindowTitle("Import transactions")
        self.setModal(True)
        self.resize(720, 520)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 12)
        layout.setSpacing(10)

        self._step_title = QLabel("")
        self._step_title.setStyleSheet(
            f"font-size: {app.typo.size_h2}pt; font-weight: 600;"
        )
        layout.addWidget(self._step_title)

        self._stack = QStackedWidget()
        self._stack.addWidget(self._build_pick_page())
        self._stack.addWidget(self._build_map_page())
        self._stack.addWidget(self._build_confirm_page())
        layout.addWidget(self._stack, stretch=1)

        footer = QHBoxLayout()
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        footer.addWidget(cancel_btn)
        footer.addStretch()
        self._back_btn = QPushButton("Back")
        self._back_btn.clicked.connect(self._go_back)
        footer.addWidget(self._back_btn)
        self._next_btn = QPushButton("Continue")
        self._next_btn.setProperty("role", "primary")
        self._next_btn.clicked.connect(self._go_next)
        footer.addWidget(self._next_btn)
        layout.addLayout(footer)

        self._set_step(0)
        if path:
            self._set_file(path)

    # =========================================================================
    # Pages
    # =========================================================================

    def _build_pick_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addStretch()
        browse = QPushButton("   Choose a CSV file…")
        browse.setProperty("role", "add-dashed")
        browse.setCursor(Qt.PointingHandCursor)
        browse.setIcon(painted_icon("folder", self._p.text_hint))
        browse.setFixedHeight(72)
        browse.clicked.connect(self._browse)
        layout.addWidget(browse)
        hint = QLabel("Bank statement exports — headers required for CSV.")
        hint.setAlignment(Qt.AlignCenter)
        hint.setStyleSheet(f"color: {self._p.text_hint};")
        layout.addWidget(hint)
        layout.addStretch()
        return page

    def _build_map_page(self) -> QWidget:
        app = BudgieApp.instance()
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setSpacing(10)

        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(6)

        def _label(text: str) -> QLabel:
            lbl = QLabel(text)
            lbl.setStyleSheet(f"color: {self._p.text_muted};")
            return lbl

        # Left column: destination
        self._account = QComboBox()
        self._account.currentIndexChanged.connect(self._on_account_changed)
        self._sign = QComboBox()
        for label, _value in _SIGN_OPTIONS:
            self._sign.addItem(label)
        self._sign.currentIndexChanged.connect(lambda _: self._reparse())
        # The day/month order of the dates: detected, unless the file is ambiguous and the user decides.
        self._date_format = QComboBox()
        self._date_format.addItem(_AUTO_LABEL, None)
        self._date_format.currentIndexChanged.connect(lambda _: self._reparse())
        grid.addWidget(_label("Account"), 0, 0)
        grid.addWidget(self._account, 0, 1)
        grid.addWidget(_label("Sign"), 1, 0)
        grid.addWidget(self._sign, 1, 1)
        grid.addWidget(_label("Date format"), 2, 0)
        grid.addWidget(self._date_format, 2, 1)

        # Right column: CSV column mapping
        self._map_combos: dict[str, QComboBox] = {}
        for row_index, (key, label_text, _optional) in enumerate(_MAPPING_ROWS):
            combo = QComboBox()
            combo.currentIndexChanged.connect(lambda _: self._reparse())
            self._map_combos[key] = combo
            grid.addWidget(_label(label_text), row_index, 2)
            grid.addWidget(combo, row_index, 3)

        self._delimiter = QComboBox()
        for label, _value in _DELIMITERS:
            self._delimiter.addItem(label)
        self._delimiter.currentIndexChanged.connect(lambda _: self._on_delimiter_changed())
        grid.addWidget(_label("Delimiter"), len(_MAPPING_ROWS), 2)
        grid.addWidget(self._delimiter, len(_MAPPING_ROWS), 3)

        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        layout.addLayout(grid)

        self._table = QTableWidget()
        self._table.setColumnCount(5)
        pad_columns(self._table)
        self._table.setHorizontalHeaderLabels(
            ["Date", "Description", "Merchant", "Amount", "Status"]
        )
        self._table.verticalHeader().setVisible(False)
        self._table.setEditTriggers(QTableWidget.NoEditTriggers)
        self._table.setSelectionMode(QTableWidget.NoSelection)
        self._table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        layout.addWidget(self._table, stretch=1)

        self._status = QLabel("")
        self._status.setWordWrap(True)
        self._status.setStyleSheet(
            f"color: {self._p.text_muted}; font-size: {app.typo.size_sm}pt;"
        )
        layout.addWidget(self._status)
        return page

    def _build_confirm_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addStretch()
        card = QFrame()
        card.setProperty("role", "card")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(20, 16, 20, 16)
        card_layout.setSpacing(6)
        self._summary = QLabel("")
        self._summary.setTextFormat(Qt.RichText)
        self._summary.setWordWrap(True)
        card_layout.addWidget(self._summary)
        # One checkbox per run of probable duplicates, filled in when the step opens.
        self._runs_box = QVBoxLayout()
        self._runs_box.setSpacing(4)
        card_layout.addLayout(self._runs_box)
        layout.addWidget(card)
        layout.addStretch()
        return page

    # =========================================================================
    # Step flow
    # =========================================================================

    def _set_step(self, index: int) -> None:
        self._stack.setCurrentIndex(index)
        titles = ["Choose a file", "Map columns and preview", "Confirm import"]
        self._step_title.setText(titles[index])
        self._back_btn.setVisible(index > 0)
        self._next_btn.setVisible(index > 0)
        self._next_btn.setText("Import" if index == 2 else "Continue")

    def _go_back(self) -> None:
        self._set_step(max(0, self._stack.currentIndex() - 1))

    def _go_next(self) -> None:
        step = self._stack.currentIndex()
        if step == 1:
            self._populate_confirm()
            self._set_step(2)
        elif step == 2:
            self._run_import()

    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Choose statement file", "",
            "Statements (*.csv);;All files (*)",
        )
        if path:
            self._set_file(path)

    # =========================================================================
    # File loading
    # =========================================================================

    def _set_file(self, path: str) -> None:
        self._path = Path(path)
        if not self._load_headers():
            self._path = None
            return

        # Populate account combo once per open (accounts don't change mid-flow).
        self._account.blockSignals(True)
        self._account.clear()
        labels = account_labels(self._projects.state) if self._projects.state else {}
        for account in self._accounts():
            self._account.addItem(labels[account.id])
        self._account.blockSignals(False)

        self._apply_suggested_mapping()
        self._apply_saved_mapping()
        self._reparse()
        self._set_step(1)

    def _accounts(self) -> list[AccountRecord]:
        state = self._projects.state
        if state is None:
            return []
        labels = account_labels(state)
        return sorted(state.accounts.values(), key=lambda a: (labels[a.id].lower(), str(a.id)))

    def _load_headers(self) -> bool:
        try:
            self._headers, _ = read_headers(self._path, self._current_delimiter())
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, "Cannot read CSV", str(exc))
            return False
        return True

    def _on_delimiter_changed(self) -> None:
        if self._path is None:
            return
        if self._load_headers():
            self._apply_suggested_mapping()
            self._reparse()

    # ── Column mapping ───────────────────────────────────────────────────────

    def _apply_suggested_mapping(self) -> None:
        """Fill the combos from the headers, preselecting name-based guesses."""
        suggested = suggest_column_mapping(self._headers)
        for key, combo in self._map_combos.items():
            optional = next(o for k, _, o in _MAPPING_ROWS if k == key)
            combo.blockSignals(True)
            combo.clear()
            if optional:
                combo.addItem(_NONE_LABEL)
            combo.addItems(self._headers)
            guess = suggested.get(key)
            if guess in self._headers:
                combo.setCurrentText(guess)
            elif optional:
                combo.setCurrentIndex(0)
            combo.blockSignals(False)

    def _apply_saved_mapping(self) -> None:
        """Restore the account's last-used mapping when it fits this file."""
        raw = self._settings.value(self._mapping_key(), "")
        if not raw:
            return
        try:
            saved = json.loads(raw)
        except (TypeError, ValueError):
            return
        columns = [saved.get(k) for k in ("date", "amount", "description")]
        if not all(c in self._headers for c in columns):
            return                     # different file shape — keep suggestions
        for key, combo in self._map_combos.items():
            value = saved.get(key)
            combo.blockSignals(True)
            if value in self._headers:
                combo.setCurrentText(value)
            elif combo.itemText(0) == _NONE_LABEL:
                combo.setCurrentIndex(0)
            combo.blockSignals(False)
        sign_index = saved.get("sign", 0)
        if 0 <= sign_index < len(_SIGN_OPTIONS):
            self._sign.setCurrentIndex(sign_index)

    def _save_mapping(self) -> None:
        payload = {key: self._column(key) for key in self._map_combos}
        payload["sign"] = self._sign.currentIndex()
        self._settings.setValue(self._mapping_key(), json.dumps(payload))

    def _mapping_key(self) -> str:
        """Where the column layout of the chosen account is remembered. By id: two accounts can have one name."""
        account = self._current_account()
        return f"import_mapping/{account.id if account is not None else ''}"

    def _on_account_changed(self) -> None:
        if self._path is not None:
            self._apply_saved_mapping()
        self._reparse()

    # ── Current selections ───────────────────────────────────────────────────

    def _current_account(self) -> Optional[AccountRecord]:
        accounts = self._accounts()
        index = self._account.currentIndex()
        return accounts[index] if 0 <= index < len(accounts) else None

    def _current_delimiter(self) -> Optional[str]:
        return _DELIMITERS[self._delimiter.currentIndex()][1]

    def _column(self, key: str) -> Optional[str]:
        text = self._map_combos[key].currentText()
        return None if text in ("", _NONE_LABEL) else text

    def _current_mapping(self) -> ColumnMapping:
        return ColumnMapping(
            date=self._column("date") or "",
            amount=self._column("amount") or "",
            description=self._column("description") or "",
            merchant=self._column("merchant"),
            ext_id=self._column("ext_id"),
            date_format=self._date_format.currentData(),
        )

    def _sign_convention(self) -> Optional[SignConvention]:
        """The convention chosen here, or ``None`` to follow the account."""
        return _SIGN_OPTIONS[self._sign.currentIndex()][1]

    # =========================================================================
    # Preview
    # =========================================================================

    def _reparse(self) -> None:
        """Read and plan the file under the current choices, and show the result."""
        account = self._current_account()
        state = self._projects.state
        if self._path is None or account is None or state is None:
            return
        required_set = all(self._column(k) for k in ("date", "amount", "description"))
        if not required_set:
            self._show_error("Choose the date, amount and description columns.")
            return

        preview = build_preview(
            state, account.id, self._path, self._current_mapping(),
            self._current_delimiter(), self._sign_convention(),
        )
        self._preview = preview
        if preview.plan is None:
            self._offer_date_formats(preview.date_candidates)
            self._show_error(preview.error)
            return
        self._fill_table(preview)
        self._status.setText(self._status_line(preview))
        self._next_btn.setEnabled(preview.importable)

    def _show_error(self, message: str) -> None:
        self._status.setText(f"Cannot parse file: {message}" if message else "")
        self._table.setRowCount(0)
        self._next_btn.setEnabled(False)

    def _offer_date_formats(self, candidates: tuple[str, ...]) -> None:
        """List the formats that fit an ambiguous date column, keeping the user's choice if it still fits."""
        if not candidates:
            return
        current = self._date_format.currentData()
        self._date_format.blockSignals(True)
        self._date_format.clear()
        self._date_format.addItem(_AUTO_LABEL, None)
        for fmt in candidates:
            self._date_format.addItem(fmt, fmt)
        index = self._date_format.findData(current)
        self._date_format.setCurrentIndex(max(index, 0))
        self._date_format.blockSignals(False)

    def _fill_table(self, preview: DraftPreview) -> None:
        shown = preview.rows[:_PREVIEW_ROWS]
        self._table.setRowCount(len(shown))
        for i, row in enumerate(shown):
            amount_text = f"{row.amount:,.2f}" if row.status != PROBLEM else ""
            status_text = row.detail if row.status == PROBLEM else _STATUS_TEXT[row.status]
            values = [row.date, row.description, row.merchant, amount_text, status_text]
            for col, value in enumerate(values):
                item = QTableWidgetItem(value)
                if row.status in (PROBLEM, HELD):
                    item.setForeground(QColor(self._p.amber))
                elif row.status == KNOWN:
                    item.setForeground(QColor(self._p.text_hint))
                elif col == 3:
                    item.setForeground(QColor(self._p.signed_amount_color(row.amount)))
                if col == 3:
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self._table.setItem(i, col, item)

    @staticmethod
    def _status_line(preview: DraftPreview) -> str:
        """One line under the table: counts first, then what the reader wants confirmed."""
        note = f"{preview.total} rows"
        if preview.total > _PREVIEW_ROWS:
            note += f" · showing first {_PREVIEW_ROWS}"
        note += f" · {preview.count(NEW)} new"
        if preview.count(KNOWN):
            note += f" · {preview.count(KNOWN)} already imported"
        if preview.count(HELD):
            note += f" · {preview.count(HELD)} held back as probable duplicates"
        if preview.count(PROBLEM):
            note += f" · {preview.count(PROBLEM)} with issues (skipped)"
        for extra in preview.notes:
            note += f"\n{extra}"
        return note

    # =========================================================================
    # Confirm & import
    # =========================================================================

    def _populate_confirm(self) -> None:
        account = self._current_account()
        preview = self._preview
        sign = (self._sign_convention() or account.effective_sign_convention)
        sign_text = ("positive raw amounts become expenses" if sign == SignConvention.PositiveIsExpense
                     else "negative raw amounts are expenses")
        muted = self._p.text_muted
        lines = [
            f"<b>{self._path.name}</b>",
            f"<span style='color:{muted}'>into</span> <b>{account_labels(self._projects.state)[account.id]}</b>"
            f" <span style='color:{muted}'>({sign_text})</span>",
            f"<span style='color:{muted}'>to add:</span> {len(preview.plan.fresh)}",
        ]
        if preview.plan.known:
            lines.append(f"<span style='color:{muted}'>already imported:</span> {len(preview.plan.known)}")
        if preview.count(PROBLEM):
            lines.append(
                f"<span style='color:{self._p.amber}'>{preview.count(PROBLEM)} row(s) had issues"
                f" and will be skipped.</span>"
            )
        if preview.plan.suspected:
            lines.append("")
            lines.append(
                f"<span style='color:{self._p.amber}'>These rows look like a statement you already imported."
                " Tick the ones to import anyway:</span>"
            )
        else:
            lines.append("")
            lines.append(f"<span style='color:{muted}'>Click Import to add them to the project."
                         " You can undo it afterwards.</span>")
        self._summary.setText("<br>".join(lines))

        # Rebuild the run checkboxes (the plan may have changed since the step was last open).
        while self._runs_box.count():
            item = self._runs_box.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        self._run_checks = []
        for run in preview.plan.suspected:
            first, last = run.records[0], run.records[-1]
            text = (f"{len(run)} rows · {first.date:%Y-%m-%d}"
                    + (f" – {last.date:%Y-%m-%d}" if last.date != first.date else "")
                    + f" · {first.description[:40]}" + (" …" if len(run) > 1 else ""))
            box = QCheckBox(text)
            self._runs_box.addWidget(box)
            self._run_checks.append((box, run))

    def _run_import(self) -> None:
        preview = self._preview
        state = self._projects.state
        if preview is None or preview.plan is None or state is None:
            return
        plan = preview.plan
        if not plan.is_current(state):   # the ledger changed under the dialog: the plan no longer fits it
            self._reparse()
            self._set_step(1)
            QMessageBox.information(self, "The project changed",
                                    "The project changed while this window was open. Check the preview, then continue.")
            return
        verdict = Verdict.keeping(run for box, run in self._run_checks if box.isChecked())
        try:
            change = plan.verdict(verdict, f"Import {self._path.name}")
            self._projects.apply(change, change.label)
        except Exception as exc:
            QMessageBox.warning(self, "Import failed", str(exc))
            return

        self._save_mapping()
        self.imported_count = len(change.records)
        self.accept()


# ── Import tools page ──────────────────────────────────────────────────────────

class ImportPage(QWidget):
    """Thin launcher page for the import flow (Tools › Import)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        app = BudgieApp.instance()
        p = app.palette
        s = app.sizing

        layout = QVBoxLayout(self)
        layout.setContentsMargins(s.spacing_page, 28, s.spacing_page, 28)
        layout.setSpacing(s.spacing_md)

        title = QLabel("Import")
        title.setProperty("role", "page-title")
        layout.addWidget(title)
        self._subtitle = QLabel("Bring bank statements into the active project")
        self._subtitle.setProperty("role", "page-subtitle")
        layout.addWidget(self._subtitle)

        layout.addStretch()
        self._launch = QPushButton("   Import a CSV statement…")
        self._launch.setProperty("role", "add-dashed")
        self._launch.setCursor(Qt.PointingHandCursor)
        self._launch.setIcon(painted_icon("folder", p.text_hint))
        self._launch.setFixedHeight(88)
        self._launch.clicked.connect(self._start)
        layout.addWidget(self._launch)
        layout.addStretch()

        app.projects.projectChanged.connect(self._on_session_changed)
        self._on_project_changed(app.projects.session is not None)

    @pyqtSlot(object)
    def _on_session_changed(self, session: object) -> None:
        """Enable the launcher when a project is open.

        Parameters
        ----------
        session : object
            The open project's session, or ``None`` when no project is open.
        """
        self._on_project_changed(session is not None)

    def _on_project_changed(self, is_open: bool) -> None:
        self._launch.setEnabled(is_open)
        self._subtitle.setText(
            "Bring bank statements into the active project"
            if is_open else "Open a project first"
        )

    def _start(self) -> None:
        state = BudgieApp.instance().projects.state
        if state is None:
            return
        if not state.accounts:
            QMessageBox.information(
                self, "No accounts",
                "Create an account first — imported transactions need a home.",
            )
            return
        ImportWizard(parent=self.window()).exec_()   # commits its own changes to the project
