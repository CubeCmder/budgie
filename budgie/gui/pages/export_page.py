"""
budgie/gui/pages/export_page.py

The Export page: choose a part of the ledger with the same filter panel as the Ledger (and a few boxes for what comes
with it), see what the file would hold, and write it as a project of its own. The page decides nothing about the export:
it turns the panel into an ``ExportSelection``, shows what ``extract`` says and hands the writing to ``export_project`` on
a worker. The filter is one choice for everything: the transactions it lets through are exported, and so are the accounts
and the categories it names. Like every page it keeps no data of its own and redraws from the open project.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from PyQt5.QtCore import QTimer, QUrl, pyqtSlot
from PyQt5.QtGui import QDesktopServices
from PyQt5.QtWidgets import QFileDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout, QWidget

from budgie.analysis.entries import CategoryView, build_entries
from budgie.gui.app import BudgieApp
from budgie.gui.logic.export_form import count_lines, default_file_name, to_selection
from budgie.gui.logic.text import plural
from budgie.gui.project_manager import FILE_FILTER, PROJECT_SUFFIX
from budgie.gui.tasks import TaskBusy, TaskContext, TaskSpec
from budgie.gui.widgets.export_panel import ExportFilterPanel
from budgie.gui.widgets.layouts import clear_layout
from budgie.gui.widgets.lazy import ReloadingPage
from budgie.gui.widgets.master_detail import hint_label, page_header, widget_detail
from budgie.interchange.exporter import ExportedProject, ExportSelection, Extraction, export_project, extract
from budgie.ledger.state import LedgerState


class ExportPage(ReloadingPage):
    """The filter panel on the left, what it gives on the right."""

    SUMMARY_DELAY_MS = 150          # the summary follows the panel once it has been still for this long

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        app = BudgieApp.instance()
        s = app.sizing
        self._state: Optional[LedgerState] = None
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

        self._panel = ExportFilterPanel()
        body, self._summary = widget_detail(self._panel)
        layout.addLayout(body, stretch=1)
        self._panel.changed.connect(self._schedule_summary)

        app.projects.projectChanged.connect(self._forget_written)
        app.projects.projectChanged.connect(self._request_reload)
        app.projects.stateChanged.connect(self._request_reload)
        self._reload()

    # =========================================================================
    # Drawing
    # =========================================================================

    @pyqtSlot()
    def _reload(self) -> None:
        """Give the panel the open project's ledger and redraw the summary."""
        state = self._state = BudgieApp.instance().projects.state
        self._panel.blockSignals(True)         # the panel keeps its choice; only the summary needs to know that it changed
        if state is None:
            self._extraction = None
            self._subtitle.setText("No project open")
            self._panel.set_data([], [], [], [], [])
        else:
            persons = sorted(state.persons.values(), key=lambda person: person.name.lower())
            self._panel.set_data(build_entries(state), persons, CategoryView(state).groups(), list(state.accounts.values()),
                                 list(state.groups.values()))
            self._subtitle.setText("Copy part of the ledger to a project of its own")
        self._panel.blockSignals(False)
        self._refresh_summary()

    @pyqtSlot()
    def _forget_written(self) -> None:
        """Another project is open: what the last export wrote is no news about it."""
        self._written = None

    def _schedule_summary(self) -> None:
        """Redo the summary once the panel has been still for a moment (a click on a person changes many boxes at once)."""
        self._build_timer.start()

    def _selection(self) -> ExportSelection:
        """The selection that the panel and its boxes describe."""
        return to_selection(self._panel.state(), self._panel.universe(), self._panel.include())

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
        selection = self._selection()       # what the panel says now, not what the summary showed a moment ago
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
