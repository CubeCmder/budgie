"""
budgie/gui/widgets/task_widgets.py

The task list on screen: a one-line pill at the foot of the sidebar (collapsed) and the popup it opens
(the full list, with progress bars, errors and cancel buttons).
"""
from __future__ import annotations

from typing import Optional

from PyQt5.QtCore import QPoint, Qt
from PyQt5.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from budgie.gui.app import BudgieApp
from budgie.gui.tasks import Task, TaskManager, TaskStatus
from budgie.gui.widgets.transparent import make_transparent


def _bar(track: str, fill: str) -> QProgressBar:
    """A thin progress bar without text. Range 0-1000 so a fraction maps to an integer."""
    bar = QProgressBar()
    bar.setRange(0, 1000)
    bar.setTextVisible(False)
    bar.setFixedHeight(4)
    bar.setStyleSheet(
        f"QProgressBar {{ background: {track}; border: none; border-radius: 2px; }}"
        f"QProgressBar::chunk {{ background: {fill}; border-radius: 2px; }}"
    )
    return bar


def _set_bar(bar: QProgressBar, fraction: Optional[float]) -> None:
    """Show ``fraction`` (0-1), or a sliding busy bar when it is unknown."""
    if fraction is None:
        bar.setRange(0, 0)
    else:
        bar.setRange(0, 1000)
        bar.setValue(int(fraction * 1000))


class _TaskRow(QFrame):
    """One task in the popup. ``refresh`` updates it in place, so a click is never lost to a rebuild."""

    def __init__(self, task: Task, manager: TaskManager, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.task = task
        p = BudgieApp.instance().palette
        self._p = p
        make_transparent(self)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(4)

        head = QHBoxLayout()
        head.setSpacing(8)
        self._title = QLabel(task.title)
        self._title.setStyleSheet(f"color: {p.text_primary}; font-weight: 600;")
        self._title.setWordWrap(True)
        head.addWidget(self._title, stretch=1)
        self._status = QLabel()
        head.addWidget(self._status)
        self._cancel = QPushButton("Cancel")
        self._cancel.setFlat(True)
        self._cancel.setCursor(Qt.PointingHandCursor)
        self._cancel.setStyleSheet(f"color: {p.text_muted}; padding: 0 2px; text-decoration: underline;")
        self._cancel.clicked.connect(lambda: manager.cancel(task))
        head.addWidget(self._cancel)
        layout.addLayout(head)

        self._bar = _bar(p.border, p.accent)
        layout.addWidget(self._bar)

        self._message = QLabel()
        self._message.setWordWrap(True)
        layout.addWidget(self._message)

        self._details_btn = QPushButton("Details")
        self._details_btn.setFlat(True)
        self._details_btn.setCursor(Qt.PointingHandCursor)
        self._details_btn.setStyleSheet(f"color: {p.text_muted}; text-decoration: underline; text-align: left;")
        self._details_btn.clicked.connect(self._toggle_details)
        layout.addWidget(self._details_btn, alignment=Qt.AlignLeft)
        self._details = QLabel(task.details)
        self._details.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._details.setWordWrap(True)
        self._details.setStyleSheet(f"color: {p.text_muted}; font-family: monospace;")
        self._details.hide()
        layout.addWidget(self._details)
        self.refresh()

    def _toggle_details(self) -> None:
        """Show or hide the traceback of a failed task."""
        self._details.setVisible(not self._details.isVisible())

    def refresh(self) -> None:
        """Redraw status, bar, message and buttons from the task."""
        task, p = self.task, self._p
        status = task.status
        colors = {
            TaskStatus.QUEUED: p.text_hint, TaskStatus.RUNNING: p.accent, TaskStatus.DONE: p.income,
            TaskStatus.FAILED: p.expense, TaskStatus.CANCELLED: p.text_muted,
        }
        text = status.value
        if status is TaskStatus.RUNNING and task.fraction is not None:
            text = f"{task.fraction:.0%}"
        if not status.active and task.elapsed >= 0.1:
            text += f" · {task.elapsed:.1f} s"
        self._status.setText(text)
        self._status.setStyleSheet(f"color: {colors[status]}; font-weight: 600;")
        self._bar.setVisible(status.active)
        if status.active:
            _set_bar(self._bar, task.fraction if status is TaskStatus.RUNNING else 0.0)
        self._cancel.setVisible(status.active)
        self._message.setText(task.error if status is TaskStatus.FAILED else task.message)
        self._message.setStyleSheet(f"color: {p.expense if status is TaskStatus.FAILED else p.text_muted};")
        self._message.setVisible(bool(self._message.text()))
        self._details.setText(task.details)
        self._details_btn.setVisible(bool(task.details))


class TaskPopup(QWidget):
    """Light card listing every task: the running ones first, then the finished ones, newest first."""

    WIDTH = 340

    def __init__(self, manager: TaskManager, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._manager = manager
        self._rows: dict[Task, _TaskRow] = {}
        self._anchor: Optional[QWidget] = None
        self.setWindowFlags(Qt.Popup | Qt.WindowStaysOnTopHint | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedWidth(self.WIDTH)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        card = QFrame()
        card.setProperty("role", "popup-card")
        outer.addWidget(card)
        self._layout = QVBoxLayout(card)
        self._layout.setContentsMargins(4, 4, 4, 4)
        self._layout.setSpacing(0)
        manager.changed.connect(self._on_changed)

    def rebuild(self) -> None:
        """Draw the whole list again from the manager."""
        p = BudgieApp.instance().palette
        while self._layout.count():
            item = self._layout.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        self._rows.clear()

        header = QLabel("TASKS")
        header.setProperty("role", "popup-section")
        self._layout.addWidget(header)
        tasks = self._manager.tasks
        if not tasks:
            empty = QLabel("Nothing has run yet")
            empty.setStyleSheet(f"color: {p.text_hint}; padding: 4px 12px 8px 12px; font-style: italic;")
            self._layout.addWidget(empty)
        for task in tasks:
            row = _TaskRow(task, self._manager)
            self._rows[task] = row
            self._layout.addWidget(row)
        if any(not t.status.active for t in tasks):
            clear = QPushButton("Clear finished")
            clear.setProperty("role", "popup-item")
            clear.setCursor(Qt.PointingHandCursor)
            clear.clicked.connect(self._manager.clear_finished)
            self._layout.addWidget(clear)
        self.adjustSize()

    def _on_changed(self) -> None:
        """Redraw only what changed; rebuild when tasks were added, removed or reordered."""
        if not self.isVisible():
            return
        if list(self._rows) != self._manager.tasks:
            self.rebuild()
            self._reanchor()
        else:
            for row in self._rows.values():
                row.refresh()

    def popup_beside(self, anchor: QWidget) -> None:
        """Open to the right of ``anchor``, with the bottom edges level.

        Parameters
        ----------
        anchor : QWidget
            The widget the popup grows out of (the pill).
        """
        self._anchor = anchor
        self.rebuild()
        self._reanchor()
        self._manager.mark_failures_seen()
        self.show()

    def _reanchor(self) -> None:
        """Keep the bottom edge of the popup level with the bottom of the anchor as the list grows."""
        if self._anchor is None:
            return
        bottom_right = self._anchor.mapToGlobal(self._anchor.rect().bottomRight())
        self.move(bottom_right + QPoint(6, -self.sizeHint().height()))


class TaskPill(QWidget):
    """One line at the foot of the sidebar: what runs now, or how many tasks ended. Click opens the list."""

    def __init__(self, manager: TaskManager, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._manager = manager
        self._compact = False
        app = BudgieApp.instance()
        self._p = app.palette
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setObjectName("taskPill")
        self.setStyleSheet("#taskPill { background: transparent; }")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 8, 14, 8)
        layout.setSpacing(5)
        self._label = QLabel()
        layout.addWidget(self._label)
        self._bar = _bar(self._p.sidebar_hover, self._p.accent)
        layout.addWidget(self._bar)
        for child in self.findChildren(QWidget):
            child.setAttribute(Qt.WA_TransparentForMouseEvents, True)

        self.popup = TaskPopup(manager, self)
        manager.changed.connect(self.refresh)
        self.refresh()

    def set_compact(self, compact: bool) -> None:
        """Show only a few characters (the collapsed sidebar is 60 px wide)."""
        self._compact = compact
        self.refresh()

    def refresh(self) -> None:
        """Redraw from the manager; hide when there is nothing to show."""
        summary = self._manager.summary()
        self.setVisible(bool(summary.text))
        color = self._p.amber if summary.alert else self._p.sidebar_text
        # Elide to the width of the pill (before the first layout it has none: use the sidebar's inner width).
        width = (self.width() if self.width() > 60 else 190) - 28
        text = summary.short if self._compact else self._label.fontMetrics().elidedText(summary.text, Qt.ElideRight, width)
        self._label.setText(text)
        self._label.setAlignment(Qt.AlignCenter if self._compact else Qt.AlignLeft | Qt.AlignVCenter)
        self._label.setStyleSheet(
            f"color: {color}; font-size: {BudgieApp.instance().typo.size_sm}pt; background: transparent;"
        )
        self.setToolTip(summary.text)
        self._bar.setVisible(bool(self._manager.active) and not self._compact)
        if self._manager.active:
            _set_bar(self._bar, summary.fraction)

    def resizeEvent(self, event) -> None:
        """Re-elide the text for the new width (the sidebar animates between two widths)."""
        super().resizeEvent(event)
        self.refresh()

    def mousePressEvent(self, event) -> None:
        """Open the full task list."""
        self.popup.popup_beside(self)
