"""
budgie/gui/project_manager.py

The desktop's adapter over ``budgie.app.workspace.Workspace``, the one open project (a ``Session`` of the ledger, saved
to one ``.budgie`` file) and the list of recent projects. It holds no logic of its own: each method calls the workspace,
and each event of the workspace becomes a Qt signal, so a page that has not moved to a viewmodel still connects to
signals and asks ``projects`` for the state, while a viewmodel takes ``projects.workspace`` directly.

Pages and sidebar widgets subscribe to the signals instead of having the project threaded through
their constructors:

* ``projectChanged`` - a project was opened, created or closed (rebuild everything).
* ``stateChanged``   - the ledger changed (commit, undo, redo): redraw what depends on the data.
* ``dirtyChanged``   - whether there are unsaved changes flipped (only possible with auto-save off, or after a
  failed save).
* ``autosaveChanged`` - auto-save was turned on or off.
* ``openStarted`` / ``openFinished`` / ``openFailed`` - a project is read in the background (``open_project_async``).
"""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Optional, TypeVar

from PyQt5.QtCore import QObject, pyqtSignal, pyqtSlot

from budgie.app.commands import Command
from budgie.app.events import (
    AutosaveChanged, DirtyChanged, Event, FiltersChanged, ProjectClosed, ProjectOpened, SaveFailed, StateChanged,
)
from budgie.app.settings import ProjectSettings
from budgie.app.workspace import MAX_RECENT, PROJECT_SUFFIX, OpenedProject, Workspace
from budgie.gui.settings import QtMachineSettings
from budgie.ledger.state import LedgerState
from budgie.session.history import History
from budgie.session.session import Change, Preview, Session
from budgie.utils.errors import Refused, Violation

if TYPE_CHECKING:
    from budgie.gui.tasks import TaskManager

T = TypeVar("T")

FILE_FILTER = f"Budgie projects (*{PROJECT_SUFFIX});;All files (*)"


class ProjectManager(QObject):
    """Single owner of the open project, as Qt signals and the methods the pages already use.

    Every edit goes through ``preview`` / ``commit`` / ``apply`` / ``undo`` / ``redo`` so that the
    signals fire and the project file is saved after each change (``AutoSave``).

    Signals
    -------
    projectChanged : pyqtSignal(object)
        Emitted with the new ``Session`` after a project is opened or created, and with ``None``
        after it is closed.
    stateChanged : pyqtSignal(object)
        Emitted with the new ``LedgerState`` after every change of the open project.
    saveFailed : pyqtSignal(str)
        Emitted with a message when a save fails. The change stays in memory.
    dirtyChanged : pyqtSignal(bool)
        Emitted with the new value of ``is_dirty`` whenever it flips.
    autosaveChanged : pyqtSignal(bool)
        Emitted with the new value of ``autosave_enabled`` when the user turns auto-save on or off.
    filtersChanged : pyqtSignal()
        Emitted when a named filter was kept or forgotten.
    openStarted : pyqtSignal(str)
        Emitted with the project's name when a background open begins.
    openFinished : pyqtSignal()
        Emitted when it ends, whatever the outcome (the project is active by then if it worked).
    openFailed : pyqtSignal(str)
        Emitted with the reason, before ``openFinished``, when the file could not be opened.

    Attributes
    ----------
    workspace : Workspace
        The one open project itself, for the viewmodels (they never take this manager).
    machine : QtMachineSettings
        The machine's settings the workspace reads and writes; ``machine.store`` may be replaced (a test does).
    last_error : str
        Why the last ``open_project`` or ``new_project`` returned ``False``.
    """

    projectChanged = pyqtSignal(object)
    stateChanged = pyqtSignal(object)
    saveFailed = pyqtSignal(str)
    dirtyChanged = pyqtSignal(bool)
    autosaveChanged = pyqtSignal(bool)
    filtersChanged = pyqtSignal()
    openStarted = pyqtSignal(str)
    openFinished = pyqtSignal()
    openFailed = pyqtSignal(str)

    MAX_RECENT: int = MAX_RECENT

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self.machine = QtMachineSettings()
        self.workspace = Workspace(self.machine)
        self.workspace.subscribe(self._on_event)
        self.last_error: str = ""
        self._opening = False

    def _on_event(self, event: Event) -> None:
        """Turn an event of the workspace into the signal of the same meaning."""
        match event:
            case ProjectOpened():
                self.projectChanged.emit(self.workspace.session)
            case ProjectClosed():
                self.projectChanged.emit(None)
            case StateChanged(state):
                self.stateChanged.emit(state)
            case SaveFailed(violations):
                self.saveFailed.emit(_sentence(violations))
            case DirtyChanged(dirty):
                self.dirtyChanged.emit(dirty)
            case AutosaveChanged(enabled):
                self.autosaveChanged.emit(enabled)
            case FiltersChanged():
                self.filtersChanged.emit()

    # ── State ────────────────────────────────────────────────────────────────

    @property
    def session(self) -> Optional[Session]:
        """The open project's session, or ``None`` when no project is open."""
        return self.workspace.session

    @property
    def state(self) -> Optional[LedgerState]:
        """The current ledger, or ``None`` when no project is open."""
        return self.workspace.state

    @property
    def path(self) -> Optional[Path]:
        """Path of the open project file, or ``None`` when no project is open."""
        return self.workspace.path

    @property
    def name(self) -> str:
        """Display name of the open project (file stem), or ``"No project"``."""
        return self.workspace.name or "No project"

    @property
    def autosave_enabled(self) -> bool:
        """Whether every change is saved as it is made. A per-machine setting, on by default."""
        return self.workspace.autosave_enabled

    @property
    def is_dirty(self) -> bool:
        """Whether the open project has changes that are not saved (always ``False`` with no project)."""
        return self.workspace.is_dirty

    def set_autosave_enabled(self, enabled: bool) -> bool:
        """Turn auto-save on or off, for this project now and for every project from now on.

        Turning it on saves everything that was changed while it was off.

        Parameters
        ----------
        enabled : bool
            The new setting.

        Returns
        -------
        bool
            ``False`` when turning it on had to save and the save failed (``saveFailed`` was emitted and
            the setting is on anyway: the next change tries again); ``True`` otherwise.
        """
        return self._told(lambda: self.workspace.set_autosave(enabled))

    def save(self) -> bool:
        """Save the open project now (whatever the auto-save setting).

        Returns
        -------
        bool
            ``True`` when the project is saved (also when it already was); ``False`` when no project is
            open or the save failed (``saveFailed`` was emitted).
        """
        if not self.workspace.is_open:
            return False
        return self._told(self.workspace.save)

    def _told(self, save: Callable[[], None]) -> bool:
        """Run a save that was asked for: a refusal is told as ``saveFailed`` (``False``), as an automatic one is."""
        try:
            save()
        except Refused as refusal:
            self.saveFailed.emit(str(refusal))
            return False
        return True

    def recent_projects(self, include_missing: bool = False) -> list[Path]:
        """Recently opened project files, most recent first.

        Parameters
        ----------
        include_missing : bool
            ``False`` (default) leaves out the files that are gone from the disk; ``True`` keeps them, so a
            list can show them as missing.

        Returns
        -------
        list[Path]
            No path twice, capped at ``MAX_RECENT``.
        """
        return self.workspace.recent_projects(include_missing)

    def forget_recent(self, path: str | Path) -> None:
        """Take a project off the recent list. The file is not touched."""
        self.workspace.forget_recent(path)

    @property
    def reopen_last(self) -> bool:
        """Whether the app opens the most recent project at startup (default ``True``)."""
        return self.machine.reopen_last

    @reopen_last.setter
    def reopen_last(self, value: bool) -> None:
        self.machine.reopen_last = value

    # ── Lifecycle ────────────────────────────────────────────────────────────

    def open_project(self, path: str | Path) -> bool:
        """Open the project file at ``path`` and make it the active one.

        Parameters
        ----------
        path : str or Path
            A ``.budgie`` file. It is upgraded (with a backup) when it is from an older version.

        Returns
        -------
        bool
            ``True`` on success. ``False`` when the file cannot be opened; ``last_error`` says why
            and the previous project, if any, stays active.
        """
        return self._opened(lambda: self.workspace.open(path))

    def _opened(self, open_it: Callable[[], None]) -> bool:
        """Run an open or a create; a refusal is kept as ``last_error`` and the answer is ``False``."""
        try:
            open_it()
        except Refused as refusal:
            self.last_error = str(refusal)
            return False
        return True

    @property
    def is_opening(self) -> bool:
        """Whether a background open is running."""
        return self._opening

    def open_project_async(self, path: str | Path, tasks: "TaskManager") -> bool:
        """Read a project file on a worker thread, then make it the active one.

        The file is read (and upgraded) off the interface thread, so the interface can show that work is going on.
        Making the project active, and the pages drawing it, still happen on the interface thread.

        Parameters
        ----------
        path : str or Path
            A ``.budgie`` file.
        tasks : TaskManager
            Runs the read.

        Returns
        -------
        bool
            ``False`` when another open is still running (nothing is started); otherwise ``True``. The outcome
            comes through ``openFailed`` and ``openFinished``.
        """
        from budgie.gui.tasks import TaskBusy, TaskSpec      # tasks.py is a sibling that may import this module

        source = Path(path)
        spec = TaskSpec(
            title=f"Open {source.stem}",
            work=lambda _context: Workspace.read(source),
            on_done=self._finish_open,
            exclusive="open-project",
            scoped=False,                       # its result is the new project, not a result about the old one
        )
        try:
            task = tasks.submit(spec)
        except TaskBusy:
            return False
        self._opening = True
        task.finished.connect(self._on_open_task_finished)
        self.openStarted.emit(source.stem)
        return True

    def _finish_open(self, opened: OpenedProject) -> None:
        """Make the project that a worker read the active one (runs on the interface thread)."""
        self.workspace.activate(opened)

    @pyqtSlot(object)
    def _on_open_task_finished(self, task: object) -> None:
        """A background open ended: report a failure, then say it is over."""
        self._opening = False
        error = getattr(task, "error", "")
        if error:
            self.last_error = error.split(": ", 1)[-1]      # "ProjectError: <reason>" -> "<reason>"
            self.openFailed.emit(self.last_error)
        self.openFinished.emit()

    def new_project(self, path: str | Path) -> bool:
        """Create an empty project file at ``path`` and open it.

        Returns
        -------
        bool
            ``True`` on success. ``False`` when the file cannot be created (it exists, or the
            folder is missing); ``last_error`` says why.
        """
        return self._opened(lambda: self.workspace.create(path))

    def close_project(self) -> None:
        """Close the open project and emit ``projectChanged(None)``. Nothing is lost: every change was saved."""
        self.workspace.close()

    # ── Filters the user keeps ───────────────────────────────────────────────
    #
    # They belong to the project file, but not to the ledger: no undo step, no change of the state.

    @property
    def remember_filter(self) -> bool:
        """Whether a project opens with the filter it was closed with. A per-machine setting, off by default."""
        return self.machine.remember_filter

    def set_remember_filter(self, enabled: bool) -> None:
        """Turn on or off the return to the last filter when a project opens.

        Parameters
        ----------
        enabled : bool
            The new setting.
        """
        self.machine.remember_filter = enabled

    def saved_filters(self) -> dict[str, str]:
        """The filters the user named, name to text (empty with no project open)."""
        return self._read(lambda settings: settings.saved_filters(), {})

    def save_filter(self, name: str, body: str) -> bool:
        """Keep a filter under a name and tell ``filtersChanged``.

        Returns
        -------
        bool
            ``False`` when no project is open or the file could not be written (``saveFailed`` says why).
        """
        return self._write(lambda settings: settings.save_filter(name, body))

    def delete_filter(self, name: str) -> bool:
        """Forget a named filter and tell ``filtersChanged`` (``False`` as for ``save_filter``)."""
        return self._write(lambda settings: settings.delete_filter(name))

    def last_filter(self) -> Optional[str]:
        """The filter in use when the project was last closed, or ``None``."""
        return self._read(lambda settings: settings.last_filter(), None)

    def set_last_filter(self, body: Optional[str]) -> bool:
        """Keep the filter in use for the next time the project opens (``None`` forgets it)."""
        return self._write(lambda settings: settings.set_last_filter(body))

    def view_setting(self, name: str) -> Optional[str]:
        """A text that the interface keeps with the open project (``ProjectFile.view_setting``), or ``None``."""
        return self._read(lambda settings: settings.view_setting(name), None)

    def set_view_setting(self, name: str, body: Optional[str]) -> bool:
        """Keep a text of the interface with the open project (``None`` forgets it).

        Parameters
        ----------
        name : str
            The name of the setting.
        body : Optional[str]
            The text to keep.

        Returns
        -------
        bool
            ``False`` when no project is open or the file could not be written (``saveFailed`` says why).
        """
        return self._write(lambda settings: settings.set_view_setting(name, body))

    def _read(self, read: Callable[[ProjectSettings], T], default: T) -> T:
        """Read from the settings of the open project; ``default`` with none open or when the file cannot be read."""
        if not self.workspace.is_open:
            return default
        try:
            return read(self.workspace.settings)
        except Refused as refusal:
            self.saveFailed.emit(str(refusal))
            return default

    def _write(self, write: Callable[[ProjectSettings], None]) -> bool:
        """Write to the settings of the open project; ``False`` with none open or when the file cannot be written."""
        if not self.workspace.is_open:
            return False
        try:
            write(self.workspace.settings)
        except Refused as refusal:
            self.saveFailed.emit(str(refusal))
            return False
        return True

    # ── Changes ──────────────────────────────────────────────────────────────

    def preview(self, change: Change) -> Preview:
        """Compute a change without applying it. See ``Workspace.preview``."""
        return self.workspace.preview(change)

    def commit(self, preview: Preview) -> LedgerState:
        """Apply a previewed change. See ``Workspace.commit``."""
        return self.workspace.commit(preview)

    def apply(self, change: Change, label: str = "") -> Preview:
        """Preview and commit a change in one step. See ``Workspace.run``.

        A page passes a ``Command`` and no label. A change that is not a command (a test's, a script's) is given the
        ``label`` of the history, in a ``Command`` made here; a command is applied as it is.
        """
        if not label:
            return self.workspace.run(change)
        return self.workspace.run(Command(label, change, report=getattr(change, "report", None)))

    def undo(self) -> Optional[Preview]:
        """Undo the last change; ``None`` when there is nothing to undo."""
        return self.workspace.undo()

    def redo(self) -> Optional[Preview]:
        """Redo the last undone change; ``None`` when there is nothing to redo."""
        return self.workspace.redo()

    def jump_to(self, position: int) -> int:
        """Go to the state after ``position`` commits, undoing or redoing several at once (one redraw).

        Parameters
        ----------
        position : int
            0 is the state before the oldest kept commit; ``len(history())`` the latest.

        Returns
        -------
        int
            Commits undone (negative) or redone (positive); 0 when already there.
        """
        return self.workspace.jump_to(position)

    def history(self) -> History:
        """The commits the open project remembers (empty with no project open). See ``Session.history``."""
        return self.workspace.history()

    def saved_position(self) -> Optional[int]:
        """Where in ``history()`` the project file stands, or ``None`` (no project, or no kept state is the saved one)."""
        return self.workspace.saved_position()

    @property
    def can_undo(self) -> bool:
        """Whether there is a change to undo."""
        return self.workspace.can_undo

    @property
    def can_redo(self) -> bool:
        """Whether there is an undone change to redo."""
        return self.workspace.can_redo

    @property
    def undo_label(self) -> Optional[str]:
        """What undo would revert, or ``None``."""
        return self.workspace.undo_label

    @property
    def redo_label(self) -> Optional[str]:
        """What redo would reapply, or ``None``."""
        return self.workspace.redo_label


def _sentence(violations: tuple[Violation, ...]) -> str:
    """The violations of a save that nobody asked for, as the one text of ``saveFailed``."""
    return str(Refused(violations))
