"""
budgie/gui/tasks.py

Runs long work in worker threads and reports it to the interface: progress, errors, cancellation.

The rule that keeps this safe: a worker never touches the ``Session`` or a widget. It receives what it
needs (an immutable ``LedgerState`` is safe to share) and returns a value. The ``on_done`` callback of the
task then runs on the interface thread, where it may preview, commit or open a dialog. A worker's only
way to talk back is the ``TaskContext``, whose signals Qt delivers to the interface thread.

* ``TaskSpec``    what to run (a title, the work, what to do with its result).
* ``Task``        one run, observable: status, progress, error.
* ``TaskManager`` starts tasks, lists them and cancels them.
"""
from __future__ import annotations

import threading
import time
import traceback
from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable, Generic, Optional, TypeVar

from PyQt5.QtCore import QObject, QRunnable, QThreadPool, pyqtSignal

from budgie.utils.progress import Cancelled

T = TypeVar("T")

#: Shortest time between two progress signals of one task. Faster reports are dropped, except the last.
PROGRESS_INTERVAL = 0.05


class TaskStatus(Enum):
    """Where a task is in its life. ``QUEUED`` and ``RUNNING`` are active; the others are final."""

    QUEUED = "Queued"
    RUNNING = "Running"
    DONE = "Done"
    FAILED = "Failed"
    CANCELLED = "Cancelled"

    @property
    def active(self) -> bool:
        """``True`` while the task has not ended."""
        return self in (TaskStatus.QUEUED, TaskStatus.RUNNING)


class TaskBusy(Exception):
    """Raised by ``TaskManager.submit`` when an active task already holds the same ``exclusive`` key."""


@dataclass(frozen=True)
class TaskSpec(Generic[T]):
    """What to run.

    Attributes
    ----------
    title : str
        Shown in the task list, for example ``"Auto-categorize 50,000 transactions"``.
    work : Callable[[TaskContext], T]
        Runs on a worker thread. It must not touch widgets or the session. Report progress with
        ``context.progress`` (which also raises ``Cancelled`` when the user cancelled).
    on_done : Callable[[T], None]
        Runs on the interface thread with the return value of ``work``, only if the task was not
        cancelled. An exception from it makes the task ``FAILED``.
    exclusive : str, optional
        At most one active task may hold a given key. ``None`` means no limit.
    scoped : bool
        When true (default) the task is cancelled when the open project changes, because its result
        belongs to the old project.
    """

    title: str
    work: Callable[["TaskContext"], T]
    on_done: Callable[[T], None]
    exclusive: Optional[str] = None
    scoped: bool = True


@dataclass(frozen=True)
class Summary:
    """What the sidebar shows for the task list.

    Attributes
    ----------
    text : str
        One line, empty when there is nothing to show (the pill hides).
    short : str
        A few characters for the collapsed sidebar: the number running, ``"!"`` for a failure, ``"✓"``.
    fraction : float or None
        Progress of the oldest active task (0 to 1), ``None`` when idle or unknown.
    alert : bool
        True when a failure has not been looked at (the pill turns amber).
    """

    text: str
    short: str
    fraction: Optional[float]
    alert: bool


def summarize(active: list[Task], finished: int, unseen_failures: int) -> Summary:
    """Describe the task list in one line.

    Parameters
    ----------
    active : list[Task]
        The queued and running tasks, oldest first.
    finished : int
        How many tasks have ended (kept in the list).
    unseen_failures : int
        Failed tasks the user has not looked at.

    Returns
    -------
    Summary
        Running work wins over a failure alert, which wins over the idle line.
    """
    if active:
        first = active[0]
        fraction = first.fraction
        if len(active) == 1:
            text = first.title if fraction is None else f"{fraction:.0%}  {first.title}"   # the percent first: a long title is clipped at the end
        else:
            text = f"{len(active)} tasks running"
        return Summary(text, str(len(active)), fraction, unseen_failures > 0)
    if unseen_failures:
        plural = "s" if unseen_failures != 1 else ""
        return Summary(f"{unseen_failures} task{plural} failed", "!", None, True)
    if finished:
        return Summary(f"Tasks · {finished} finished", "✓", None, False)
    return Summary("", "", None, False)


class _Signals(QObject):
    """The channel from a worker thread to its ``Task``. Emitting from another thread queues the delivery."""

    started = pyqtSignal()
    progress = pyqtSignal(int, int, str)
    succeeded = pyqtSignal(object)
    failed = pyqtSignal(str, str)
    cancelled = pyqtSignal()


class TaskContext:
    """What a worker sees of its task: a progress report and a cancel check.

    Used from the worker thread only. ``progress`` has the shape of ``budgie.utils.progress.ProgressCallback``
    (with an optional message), so it can be passed straight to functions such as ``categorize``.
    """

    def __init__(self, signals: _Signals, stop: threading.Event) -> None:
        self._signals = signals
        self._stop = stop
        self._last = 0.0

    @property
    def cancelled(self) -> bool:
        """``True`` once the user asked to stop."""
        return self._stop.is_set()

    def progress(self, done: int, total: int, message: str = "") -> None:
        """Report progress, and stop the work if it was cancelled.

        Parameters
        ----------
        done : int
            Units finished.
        total : int
            Units in all; 0 when unknown (the bar then shows no fraction).
        message : str, optional
            What the task is doing now. Default: the previous message stays.

        Raises
        ------
        Cancelled
            If the user cancelled. Let it propagate: the manager ends the task as cancelled.
        """
        if self._stop.is_set():
            raise Cancelled()
        now = time.monotonic()
        if now - self._last >= PROGRESS_INTERVAL or (total and done >= total):
            self._last = now
            self._signals.progress.emit(done, total, message)


class _Runner(QRunnable):
    """Runs the work of one task on a pool thread and turns every outcome into one signal."""

    def __init__(self, work: Callable[[TaskContext], Any], signals: _Signals, stop: threading.Event) -> None:
        super().__init__()
        self._work = work
        self._signals = signals
        self._stop = stop

    def run(self) -> None:
        """Run the work; emit ``succeeded``, ``failed`` or ``cancelled`` (exactly one of them)."""
        signals = self._signals
        if self._stop.is_set():   # cancelled while it waited in the queue
            signals.cancelled.emit()
            return
        signals.started.emit()
        try:
            result = self._work(TaskContext(signals, self._stop))
        except Cancelled:
            signals.cancelled.emit()
        except BaseException as error:   # a worker must never take the application down
            signals.failed.emit(f"{type(error).__name__}: {error}", traceback.format_exc())
        else:
            # Work that never checked for cancellation still counts as cancelled: its result is dropped.
            if self._stop.is_set():
                signals.cancelled.emit()
            else:
                signals.succeeded.emit(result)


class Task(QObject):
    """One run of a ``TaskSpec``, observable from the interface thread.

    Signals
    -------
    changed : pyqtSignal()
        Status, progress or message changed.
    finished : pyqtSignal(object)
        The task reached a final status; carries the task.
    """

    changed = pyqtSignal()
    finished = pyqtSignal(object)

    def __init__(self, spec: TaskSpec[Any], parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self.spec = spec
        self.status = TaskStatus.QUEUED
        self.done = 0
        self.total = 0
        self.message = ""
        self.error = ""            # one line, set when FAILED
        self.details = ""          # the traceback, set when FAILED by an exception in the work
        self.seen = False          # whether the user has looked at a failure
        self.started_at: Optional[float] = None
        self.ended_at: Optional[float] = None
        self._stop = threading.Event()
        self._signals = _Signals()
        # Bound methods of this QObject: Qt delivers them on this object's thread (the interface thread).
        self._signals.started.connect(self._on_started)
        self._signals.progress.connect(self._on_progress)
        self._signals.succeeded.connect(self._on_succeeded)
        self._signals.failed.connect(self._on_failed)
        self._signals.cancelled.connect(self._on_cancelled)

    @property
    def title(self) -> str:
        """The title of the spec."""
        return self.spec.title

    @property
    def fraction(self) -> Optional[float]:
        """Progress from 0 to 1, or ``None`` when the total is unknown."""
        return min(1.0, self.done / self.total) if self.total > 0 else None

    @property
    def elapsed(self) -> float:
        """Seconds since the task started (0 while queued); frozen once it ended."""
        if self.started_at is None:
            return 0.0
        return (self.ended_at if self.ended_at is not None else time.monotonic()) - self.started_at

    def request_cancel(self) -> None:
        """Ask the work to stop. It stops at its next progress report; the status changes then."""
        self._stop.set()

    def _runner(self) -> _Runner:
        """The pool job for this task."""
        return _Runner(self.spec.work, self._signals, self._stop)

    def _end(self, status: TaskStatus, notify: bool = True) -> None:
        """Move to a final status and tell the listeners.

        ``notify=False`` withholds ``finished`` so the caller can still change the outcome first.
        """
        self.status = status
        self.ended_at = time.monotonic()
        self.changed.emit()
        if notify:
            self.finished.emit(self)

    def _on_started(self) -> None:
        self.status = TaskStatus.RUNNING
        self.started_at = time.monotonic()
        self.changed.emit()

    def _on_progress(self, done: int, total: int, message: str) -> None:
        if self.status.active:
            self.done, self.total = done, total
            if message:
                self.message = message
            self.changed.emit()

    def _on_succeeded(self, result: Any) -> None:
        if self._stop.is_set():   # cancelled after the work ended, before this signal arrived
            self._end(TaskStatus.CANCELLED)
            return
        self.done = self.total
        self._end(TaskStatus.DONE, notify=False)   # shown as done while on_done runs (it may open a dialog)
        try:
            self.spec.on_done(result)
        except Exception as error:   # the result could not be used (for example the ledger changed meanwhile)
            self.error = f"{type(error).__name__}: {error}"
            self.details = traceback.format_exc()
            self._end(TaskStatus.FAILED, notify=False)
        self.finished.emit(self)

    def _on_failed(self, error: str, details: str) -> None:
        self.error, self.details = error, details
        self._end(TaskStatus.FAILED)

    def _on_cancelled(self) -> None:
        self._end(TaskStatus.CANCELLED)


class TaskManager(QObject):
    """Starts tasks on a thread pool and keeps the list the interface shows.

    Parameters
    ----------
    projects : QObject, optional
        An object with a ``projectChanged`` signal (the ``ProjectManager``). Tasks that are ``scoped`` are
        cancelled when it fires.
    parent : QObject, optional
        Qt parent.
    max_threads : int
        Tasks that run at the same time (default 2); the rest wait as ``QUEUED``.
    history : int
        How many finished tasks to keep for the list (default 30).

    Signals
    -------
    taskAdded : pyqtSignal(object)
        A task was submitted.
    taskFinished : pyqtSignal(object)
        A task reached a final status.
    changed : pyqtSignal()
        Anything in the list changed (add, progress, end, clear): redraw the list.
    activeChanged : pyqtSignal(int)
        The number of active tasks changed.
    """

    taskAdded = pyqtSignal(object)
    taskFinished = pyqtSignal(object)
    changed = pyqtSignal()
    activeChanged = pyqtSignal(int)

    def __init__(
        self,
        projects: Optional[QObject] = None,
        parent: Optional[QObject] = None,
        max_threads: int = 2,
        history: int = 30,
    ) -> None:
        super().__init__(parent)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(max_threads)
        self._history = history
        self._tasks: list[Task] = []   # oldest first
        self._active = 0
        if projects is not None:
            projects.projectChanged.connect(self._on_project_changed)   # type: ignore[attr-defined]

    @property
    def tasks(self) -> list[Task]:
        """Active tasks first (oldest first), then finished ones, newest first."""
        active = [t for t in self._tasks if t.status.active]
        final = [t for t in reversed(self._tasks) if not t.status.active]
        return active + final

    @property
    def active(self) -> list[Task]:
        """The tasks that are queued or running, oldest first."""
        return [t for t in self._tasks if t.status.active]

    @property
    def unseen_failures(self) -> int:
        """How many failed tasks the user has not looked at."""
        return sum(1 for t in self._tasks if t.status is TaskStatus.FAILED and not t.seen)

    def summary(self) -> Summary:
        """The one-line description of the list for the sidebar."""
        finished = sum(1 for t in self._tasks if not t.status.active)
        return summarize(self.active, finished, self.unseen_failures)

    def is_busy(self, key: str) -> bool:
        """Whether an active task holds the ``exclusive`` key ``key``."""
        return any(t.spec.exclusive == key for t in self.active)

    def submit(self, spec: TaskSpec[Any]) -> Task:
        """Start a task.

        Parameters
        ----------
        spec : TaskSpec
            What to run.

        Returns
        -------
        Task
            The new task, ``QUEUED`` until a pool thread takes it.

        Raises
        ------
        TaskBusy
            If ``spec.exclusive`` is set and an active task holds the same key.
        """
        if spec.exclusive is not None and self.is_busy(spec.exclusive):
            raise TaskBusy(f"{spec.title}: another {spec.exclusive!r} task is still running")
        task = Task(spec, self)
        task.changed.connect(self._on_task_changed)
        task.finished.connect(self._on_task_finished)
        self._tasks.append(task)
        self.taskAdded.emit(task)
        self._refresh_active()
        self.changed.emit()
        self._pool.start(task._runner())
        return task

    def cancel(self, task: Task) -> None:
        """Ask a task to stop (see ``Task.request_cancel``). Ignored when it already ended."""
        if task.status.active:
            task.request_cancel()

    def cancel_scoped(self) -> None:
        """Ask every active ``scoped`` task to stop."""
        for task in self.active:
            if task.spec.scoped:
                task.request_cancel()

    def mark_failures_seen(self) -> None:
        """Mark every failed task as looked at (the alert on the sidebar clears)."""
        for task in self._tasks:
            task.seen = True
        self.changed.emit()

    def clear_finished(self) -> None:
        """Drop the finished tasks from the list."""
        self._tasks = [t for t in self._tasks if t.status.active]
        self.changed.emit()

    def shutdown(self, timeout_ms: int = 3000) -> bool:
        """Cancel everything and wait for the workers; call when the application quits.

        Returns
        -------
        bool
            ``True`` when every worker ended within ``timeout_ms``.
        """
        for task in self.active:
            task.request_cancel()
        return self._pool.waitForDone(timeout_ms)

    def _on_project_changed(self, _session: object) -> None:
        self.cancel_scoped()

    def _on_task_changed(self) -> None:
        self._refresh_active()
        self.changed.emit()

    def _on_task_finished(self, task: Task) -> None:
        self._refresh_active()
        finished = [t for t in self._tasks if not t.status.active]
        for old in finished[: max(0, len(finished) - self._history)]:   # the oldest beyond the history limit
            self._tasks.remove(old)
        self.taskFinished.emit(task)
        self.changed.emit()

    def _refresh_active(self) -> None:
        count = len(self.active)
        if count != self._active:
            self._active = count
            self.activeChanged.emit(count)
