"""
budgie/gui/dialogs/categorize_preview.py

Dry-run preview dialog for the auto-categorizer.

Shows every change a categorization run would make - description, current category, proposed
category, confidence, and the rule that matched - before anything is assigned. The dialog reads a
session ``Preview``, the very object the caller commits on Apply, so what it shows is exactly
what Apply does.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from budgie.gui.tasks import Task, TaskContext, TaskSpec
from budgie.gui.widgets.padded_table import pad_columns
from budgie.matching.categorizer import CategorizationReport, Outcome, categorize
from budgie.ledger.records.categorization import Categorization
from budgie.gui.app import BudgieApp
from budgie.analysis.entries import CategoryView
from budgie.session.session import Preview
from budgie.ledger.state import LedgerState
from budgie.gui.widgets.dialog_buttons import make_default


@dataclass(frozen=True)
class ProposedChange:
    """One transaction whose categorization the run would change.

    Attributes
    ----------
    date, description : str
        The transaction.
    current : str
        Its category now (``"Uncategorized"`` when it has none).
    proposed : str
        Its category after the run (``"Uncategorized"`` when the run removes it).
    confidence : str
        ``"85%"``, or ``"-"`` when the run removes the category.
    via : str
        The rule pattern that matched, or why the category goes.
    """

    date: str
    description: str
    current: str
    proposed: str
    confidence: str
    via: str


def proposed_changes(preview: Preview) -> list[ProposedChange]:
    """List the categorization changes of a previewed run, oldest transaction first.

    Parameters
    ----------
    preview : Preview
        A preview of a categorization run (its diff holds the categorizations that change).

    Returns
    -------
    list[ProposedChange]
        One per transaction whose categorization is added, replaced or removed, ordered by date
        and description so the table is stable.
    """
    view = CategoryView(preview.after)
    old_view = CategoryView(preview.before)
    diff = preview.diff.categorizations

    def name(view_: CategoryView, state: LedgerState, categorization: Optional[Categorization]) -> str:
        if categorization is None:
            return "Uncategorized"
        return " > ".join(view_.path(categorization.target_id)) or "Uncategorized"

    entries: list[tuple[str, Optional[Categorization], Optional[Categorization]]] = []
    entries += [(i, None, new) for i, new in diff.added.items()]
    entries += [(i, old, new) for i, (old, new) in diff.changed.items()]
    entries += [(i, old, None) for i, old in diff.removed.items()]

    changes = []
    for txn_id, old, new in entries:
        txn = preview.after.transactions.get(txn_id) or preview.before.transactions[txn_id]
        if new is None:
            proposed, confidence, via = "Uncategorized", "-", "No match - remove auto category"
        else:
            proposed = name(view, preview.after, new)
            confidence = f"{new.confidence:.0f}%"
            via = new.matched_pattern or "sign of the amount"
        changes.append(ProposedChange(
            txn.date.strftime("%Y-%m-%d"), txn.description, name(old_view, preview.before, old),
            proposed, confidence, via,
        ))
    changes.sort(key=lambda c: (c.date, c.description))
    return changes


def skipped_text(report: CategorizationReport) -> str:
    """The "Skipped: ..." line of the dialog.

    Returns
    -------
    str
        What the run left alone and why, joined with `` · ``; empty when it left nothing alone.
    """
    bits = []
    if report.count(Outcome.NO_MATCH):
        bits.append(f"{report.count(Outcome.NO_MATCH)} without a matching rule")
    if report.count(Outcome.UNCHANGED):
        bits.append(f"{report.count(Outcome.UNCHANGED)} already assigned the same category")
    if report.count(Outcome.POLICY_SKIP):
        bits.append(f"{report.count(Outcome.POLICY_SKIP)} protected by the override policy")
    return " · ".join(bits)


class CategorizePreviewDialog(QDialog):
    """
    Modal table of proposed categorization changes.

    Parameters
    ----------
    preview : Preview
        A session preview of ``categorize(...)``; ``preview.report`` is its
        ``CategorizationReport``.
    parent : QWidget, optional
        Dialog parent.

    Accepting the dialog does not mutate anything - the caller commits the preview, so
    persistence stays in one place.
    """

    _COLUMNS = ("Date", "Description", "Current", "Proposed", "Confidence", "Via rule")

    def __init__(self, preview: Preview, parent=None) -> None:
        super().__init__(parent)
        app = BudgieApp.instance()
        p, t = app.palette, app.typo
        report: CategorizationReport = preview.report  # type: ignore[assignment]

        self.setWindowTitle("Auto-categorize — preview")
        self.setModal(True)
        self.resize(860, 500)

        self._changes = proposed_changes(preview)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 12)
        layout.setSpacing(10)

        # Summary: what would change, and why the rest would not.
        summary = QLabel(
            f"{len(self._changes)} of {report.processed} transactions would change"
        )
        summary.setStyleSheet(
            f"color: {p.text_primary}; font-size: {t.size_md}pt;"
            f" font-weight: {t.weight_semibold};"
        )
        layout.addWidget(summary)

        skipped = skipped_text(report)
        if skipped:
            detail = QLabel("Skipped: " + skipped)
            detail.setStyleSheet(f"color: {p.text_muted}; font-size: {t.size_sm}pt;")
            layout.addWidget(detail)
        for warning in (*report.rule_problems, *report.notes):
            note = QLabel(warning)
            note.setWordWrap(True)
            note.setStyleSheet(f"color: {p.amber}; font-size: {t.size_sm}pt;")
            layout.addWidget(note)

        # Proposed-changes table
        table = QTableWidget(len(self._changes), len(self._COLUMNS))
        table.setHorizontalHeaderLabels(self._COLUMNS)
        pad_columns(table)
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setSelectionMode(QAbstractItemView.SingleSelection)
        table.setShowGrid(False)
        table.setAlternatingRowColors(False)

        header = table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        # A category path is long: give it a fixed share so the description column keeps room.
        header.setSectionResizeMode(3, QHeaderView.Interactive)
        table.setColumnWidth(3, 300)

        for row, change in enumerate(self._changes):
            cells = (change.date, change.description, change.current, change.proposed, change.confidence, change.via)
            for col, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if col == 2 and change.current == "Uncategorized":
                    item.setForeground(Qt.gray)
                table.setItem(row, col, item)

        if not self._changes:
            empty = QLabel("Nothing to change — every transaction is either "
                           "categorized or has no matching rule.")
            empty.setAlignment(Qt.AlignCenter)
            empty.setStyleSheet(f"color: {p.text_hint}; font-size: {t.size_lg}pt;")
            layout.addWidget(empty, stretch=1)
        else:
            layout.addWidget(table, stretch=1)

        # Footer
        footer = QHBoxLayout()
        footer.addStretch()
        cancel_btn = QPushButton("Cancel")
        cancel_btn.setCursor(Qt.PointingHandCursor)
        cancel_btn.clicked.connect(self.reject)
        footer.addWidget(cancel_btn)
        apply_btn = QPushButton(f"Apply {len(self._changes)} change(s)")
        apply_btn.setProperty("role", "primary")
        apply_btn.setCursor(Qt.PointingHandCursor)
        apply_btn.setEnabled(bool(self._changes))
        apply_btn.clicked.connect(self.accept)
        footer.addWidget(apply_btn)
        make_default(apply_btn, cancel_btn)
        layout.addLayout(footer)


#: Key under which categorization tasks exclude each other.
TASK_KEY = "categorize"


def auto_categorize(
    parent: Optional[QWidget] = None, on_applied: Optional[Callable[[int], None]] = None
) -> Optional[Task]:
    """Compute a categorization run in the background, show what it would do, and apply it if the user agrees.

    The engine runs as a task (see ``tasks.py``), so the window stays usable and the task list shows its
    progress. When it ends, the preview dialog opens on the interface thread.

    Parameters
    ----------
    parent : QWidget, optional
        The window the preview dialog belongs to.
    on_applied : Callable[[int], None], optional
        Called with how many transactions the run changed, only if the user applied it. The change is one
        step of the project's history, so it can be undone.

    Returns
    -------
    Task or None
        The running task, or ``None`` when no project is open or a categorization is already running.
    """
    app = BudgieApp.instance()
    projects = app.projects
    state = projects.state
    if state is None or app.tasks.is_busy(TASK_KEY):
        return None

    def work(context: TaskContext) -> object:
        # Runs on a worker thread: reads the immutable state, touches nothing else.
        return categorize(state, label="Auto-categorize", progress=context.progress)

    def done(run: object) -> None:
        # Back on the interface thread. A stale run (the ledger changed meanwhile) raises here and the
        # task is shown as failed with that reason.
        preview = projects.preview(run)   # type: ignore[arg-type]
        if CategorizePreviewDialog(preview, parent).exec_() != QDialog.Accepted:
            return
        projects.commit(preview)
        if on_applied is not None:
            on_applied(preview.report.changed)   # type: ignore[union-attr]

    count = len(state.transactions)
    return app.tasks.submit(TaskSpec(
        title=f"Auto-categorize {count:,} transaction{'s' if count != 1 else ''}",
        work=work, on_done=done, exclusive=TASK_KEY,
    ))
