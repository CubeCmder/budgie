"""
budgie/gui/pages/export_page.py

The Export page: choose a part of the ledger on the left (accounts, dates, category definitions, what comes with them),
and on the right see what the file would hold and write it as a project of its own. The page decides nothing about the
export: it builds an ``ExportSelection`` from its boxes, shows what ``extract`` says and hands the writing to
``export_project`` on a worker. Like every page it keeps no data of its own and redraws from the open project.
"""
from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Optional

from PyQt5.QtCore import QDate, QTimer, QUrl, pyqtSlot
from PyQt5.QtGui import QDesktopServices
from PyQt5.QtWidgets import (
    QCheckBox,
    QDateEdit,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from budgie.gui.app import BudgieApp
from budgie.gui.logic.account_filter import build_groups
from budgie.gui.logic.export_form import ExportChoice, category_tree, count_lines, default_file_name, to_selection
from budgie.gui.logic.text import plural
from budgie.gui.project_manager import FILE_FILTER, PROJECT_SUFFIX
from budgie.gui.tasks import TaskBusy, TaskContext, TaskSpec
from budgie.gui.widgets.account_filter import AccountFilter
from budgie.gui.widgets.category_picker import CategoryPicker
from budgie.gui.widgets.layouts import clear_layout
from budgie.gui.widgets.lazy import ReloadingPage
from budgie.gui.widgets.master_detail import hint_label, master_detail, page_header
from budgie.interchange.exporter import ExportedProject, ExportSelection, Extraction, export_project, extract
from budgie.ledger.ids import AccountId
from budgie.ledger.state import LedgerState


class ExportPage(ReloadingPage):
    """The choices on the left, what they give on the right."""

    FORM_WIDTH = 380
    SUMMARY_DELAY_MS = 150          # the summary follows the boxes once they have been still for this long
    CATEGORY_TREE_HEIGHT = 240

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        app = BudgieApp.instance()
        s = app.sizing
        self._state: Optional[LedgerState] = None
        self._span: Optional[tuple[date, date]] = None      # first and last day of the transactions
        self._extraction: Optional[Extraction] = None
        self._written: Optional[ExportedProject] = None     # what the last export of this project wrote
        self._build_timer = QTimer(self)
        self._build_timer.setSingleShot(True)
        self._build_timer.setInterval(self.SUMMARY_DELAY_MS)
        self._build_timer.timeout.connect(self._refresh_summary)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(s.spacing_lg, s.spacing_md, s.spacing_lg, s.spacing_md)
        layout.setSpacing(s.spacing_sm)
        topbar, self._subtitle = page_header("Export")
        layout.addLayout(topbar)

        columns = master_detail(self.FORM_WIDTH)
        self._form, self._summary = columns.master, columns.detail
        layout.addLayout(columns.body, stretch=1)
        self._build_form()

        app.projects.projectChanged.connect(self._forget_written)
        app.projects.projectChanged.connect(self._request_reload)
        app.projects.stateChanged.connect(self._request_reload)
        self._reload()

    # =========================================================================
    # The form
    # =========================================================================

    def _build_form(self) -> None:
        """The boxes: accounts, dates, categories and what comes with them."""
        self._section("Persons & accounts")
        self._accounts = AccountFilter()
        self._accounts.changed.connect(self._schedule_summary)
        self._form.addWidget(self._accounts)

        self._section("Dates")
        row = QHBoxLayout()
        self._first, self._last = QDateEdit(), QDateEdit()
        for edit in (self._first, self._last):
            edit.setCalendarPopup(True)
            edit.setDisplayFormat("yyyy-MM-dd")
            edit.dateChanged.connect(self._schedule_summary)
        to_label = QLabel("to")
        to_label.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Preferred)
        row.addWidget(self._first)
        row.addWidget(to_label)
        row.addWidget(self._last)
        self._form.addLayout(row)

        self._section("Categories")
        self._categories = CategoryPicker()
        self._categories.setFixedHeight(self.CATEGORY_TREE_HEIGHT)
        self._categories.changed.connect(self._schedule_summary)
        buttons = QHBoxLayout()
        for text, action in (("All", self._categories.check_all), ("None", self._categories.check_none)):
            button = QPushButton(text)
            button.setProperty("role", "ghost")
            button.clicked.connect(action)
            buttons.addWidget(button)
        buttons.addStretch()
        self._form.addLayout(buttons)
        self._form.addWidget(self._categories)

        self._section("Include")
        self._keep_categorizations = QCheckBox("The category of each transaction")
        self._keep_rules = QCheckBox("The rules of the categories")
        self._keep_groups = QCheckBox("Groups, with their transactions that are left")
        for box in (self._keep_categorizations, self._keep_rules, self._keep_groups):
            box.setChecked(True)
            box.toggled.connect(self._schedule_summary)
            self._form.addWidget(box)
        self._form.addStretch()

    def _section(self, title: str) -> None:
        """A small tracked heading above a part of the form."""
        label = QLabel(title.upper())
        label.setProperty("role", "filter-section")
        self._form.addWidget(label)

    def _choice(self) -> ExportChoice:
        """What the boxes say now."""
        return ExportChoice(
            accounts=frozenset(self._accounts.checked_ids()),
            first=self._first.date().toPyDate(),
            last=self._last.date().toPyDate(),
            categories=self._categories.checked_ids(),
            keep_categorizations=self._keep_categorizations.isChecked(),
            keep_rules=self._keep_rules.isChecked(),
            keep_groups=self._keep_groups.isChecked(),
        )

    def _selection(self) -> ExportSelection:
        """The selection that the boxes describe, for the open project."""
        assert self._state is not None
        return to_selection(self._choice(), frozenset(self._state.accounts), frozenset(self._state.categories), self._span)

    # =========================================================================
    # Drawing
    # =========================================================================

    @pyqtSlot()
    def _reload(self) -> None:
        """Fill the form from the open project and redraw the summary."""
        self._state = BudgieApp.instance().projects.state
        if self._state is None:
            self._span, self._extraction, self._written = None, None, None
            self._subtitle.setText("No project open")
            self._accounts.set_groups([])
            self._categories.set_tree([])
            self._draw_summary()
            return
        state = self._state
        counts: dict[AccountId, int] = {}
        days = []
        for txn in state.transactions.values():
            counts[txn.account_id] = counts.get(txn.account_id, 0) + 1
            days.append(txn.date.date())
        span = (min(days), max(days)) if days else None
        self._set_dates(span)
        self._span = span
        self._accounts.set_groups(build_groups(state.persons.values(), state.accounts.values(), counts, keep_empty=True))
        self._categories.set_tree(category_tree(state))
        self._subtitle.setText("Copy part of the ledger to a project of its own")
        self._refresh_summary()

    def _set_dates(self, span: Optional[tuple[date, date]]) -> None:
        """Put the dates at the ends of the new span, but leave one the person moved where it is.

        Parameters
        ----------
        span : tuple[date, date] or None
            The first and last day of the transactions, or ``None`` when there are none.
        """
        old = self._span
        today = date.today()
        new = span if span is not None else (today, today)
        for edit, day, was in ((self._first, new[0], old[0] if old else None), (self._last, new[1], old[1] if old else None)):
            if old is None or edit.date().toPyDate() == was:
                edit.blockSignals(True)
                edit.setDate(QDate(day.year, day.month, day.day))
                edit.blockSignals(False)

    @pyqtSlot()
    def _forget_written(self) -> None:
        """Another project is open: what the last export wrote is no news about it."""
        self._written = None

    def _schedule_summary(self, *_args: object) -> None:
        """Redo the summary once the boxes have been still for a moment (a click on a person changes many at once)."""
        self._build_timer.start()

    @pyqtSlot()
    def _refresh_summary(self) -> None:
        """Work out what the selection would give and draw it."""
        self._build_timer.stop()
        self._extraction = extract(self._state, self._selection()) if self._state is not None else None
        self._draw_summary()

    def _draw_summary(self) -> None:
        """The right side: what the file would hold, the notes, and the button."""
        clear_layout(self._summary)
        if self._state is None or self._extraction is None:
            hint_label(self._summary, "No project open")
            return
        app = BudgieApp.instance()
        p, t = app.palette, app.typo
        title = QLabel("The file will hold")
        title.setStyleSheet(f"color: {p.text_primary}; font-size: {t.size_h1}pt; font-weight: {t.weight_bold};")
        self._summary.addWidget(title)

        lines = count_lines(self._extraction.counts)
        for line in lines or ["Nothing"]:
            label = QLabel(line)
            label.setStyleSheet(f"color: {p.text_primary if lines else p.text_hint};")
            self._summary.addWidget(label)
        for note in self._extraction.notes:
            label = QLabel(note)
            label.setWordWrap(True)
            label.setStyleSheet(f"color: {p.attention_text};")     # amber is for "look at this"
            self._summary.addWidget(label)

        privacy = QLabel("The file holds the real data you chose. Keep it as safe as the project itself.")
        privacy.setWordWrap(True)
        privacy.setStyleSheet(f"color: {p.text_muted};")
        self._summary.addWidget(privacy)

        export = QPushButton("Export to file…")
        export.setProperty("role", "primary")
        export.setEnabled(bool(lines))
        export.clicked.connect(self._export)
        row = QHBoxLayout()
        row.addWidget(export)
        row.addStretch()
        self._summary.addLayout(row)

        if self._written is not None:
            self._draw_written(self._written)
        self._summary.addStretch()

    def _draw_written(self, done: ExportedProject) -> None:
        """What the last export wrote, with a way to find it.

        Parameters
        ----------
        done : ExportedProject
            The result of the export.
        """
        p = BudgieApp.instance().palette
        said = QLabel(f"Wrote {done.path.name} with {plural(done.counts.transactions, 'transaction')}.")
        said.setWordWrap(True)
        said.setStyleSheet(f"color: {p.income};")
        self._summary.addWidget(said)
        show = QPushButton("Show in folder")
        show.setProperty("role", "ghost")
        show.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(done.path.parent))))
        row = QHBoxLayout()
        row.addWidget(show)
        row.addStretch()
        self._summary.addLayout(row)

    # =========================================================================
    # Writing
    # =========================================================================

    @pyqtSlot()
    def _export(self) -> None:
        """Ask where to write, and write on a worker."""
        app = BudgieApp.instance()
        state, current = app.projects.state, app.projects.path
        if state is None:
            return
        selection = self._selection()       # what the boxes say now, not what the summary showed a moment ago
        folder = current.parent if current is not None else Path.home()
        name = default_file_name(app.projects.name) + PROJECT_SUFFIX
        chosen, _ = QFileDialog.getSaveFileName(self.window(), "Export to a project file", str(folder / name), FILE_FILTER)
        if not chosen:
            return
        sink = Path(chosen)
        protect = [current] if current is not None else []

        def work(_context: TaskContext) -> ExportedProject:
            # runs on a worker: it reads the immutable state and touches no widget
            return export_project(state, selection, sink, overwrite=True, protect=protect)

        spec = TaskSpec(f"Export to {sink.name}", work, self._exported, exclusive="export")
        try:
            app.tasks.submit(spec)
        except TaskBusy:
            QMessageBox.information(self.window(), "Export", "An export is already running.")

    def _exported(self, done: ExportedProject) -> None:
        """The export finished: say what was written."""
        self._written = done
        self._draw_summary()


__all__ = ["ExportPage"]
