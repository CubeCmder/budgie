"""
budgie/gui/project_manager.py

Owns the open project (a ``Session`` of the ledger, saved to one ``.budgie`` file) and the persisted
list of recent projects.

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
from typing import TYPE_CHECKING, Optional

from PyQt5.QtCore import QObject, QSettings, pyqtSignal, pyqtSlot

from budgie.gui.settings import app_settings
from budgie.project import AutoSave, ProjectError, ProjectFile
from budgie.session.history import History
from budgie.session.session import Change, Preview, Session
from budgie.ledger.state import LedgerState

if TYPE_CHECKING:
    from budgie.gui.tasks import TaskManager

PROJECT_SUFFIX = ".budgie"
FILE_FILTER = f"Budgie projects (*{PROJECT_SUFFIX});;All files (*)"


class ProjectManager(QObject):
    """Single owner of the open project.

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

    MAX_RECENT: int = 6

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._session: Optional[Session] = None
        self._project: Optional[ProjectFile] = None
        self._autosave: Optional[AutoSave] = None
        self._unsubscribe = lambda: None
        self._settings = app_settings()
        self._dirty = False
        self.last_error: str = ""
        self._opening = False

    # ── State ────────────────────────────────────────────────────────────────

    @property
    def session(self) -> Optional[Session]:
        """The open project's session, or ``None`` when no project is open."""
        return self._session

    @property
    def state(self) -> Optional[LedgerState]:
        """The current ledger, or ``None`` when no project is open."""
        return self._session.state if self._session is not None else None

    @property
    def path(self) -> Optional[Path]:
        """Path of the open project file, or ``None`` when no project is open."""
        return self._project.path if self._project is not None else None

    @property
    def name(self) -> str:
        """Display name of the open project (file stem), or ``"No project"``."""
        return self.path.stem if self.path is not None else "No project"

    @property
    def autosave_enabled(self) -> bool:
        """Whether every change is saved as it is made. A per-machine setting, on by default."""
        return bool(self._settings.value("autosave", True, type=bool))

    @property
    def is_dirty(self) -> bool:
        """Whether the open project has changes that are not saved (always ``False`` with no project)."""
        return self._autosave is not None and self._autosave.is_dirty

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
        self._settings.setValue("autosave", enabled)
        ok = True
        if self._autosave is not None:
            if enabled:
                ok = self._autosave.resume()
            else:
                self._autosave.pause()
        self.autosaveChanged.emit(enabled)
        self._refresh_dirty()
        return ok

    def save(self) -> bool:
        """Save the open project now (whatever the auto-save setting).

        Returns
        -------
        bool
            ``True`` when the project is saved (also when it already was); ``False`` when no project is
            open or the save failed (``saveFailed`` was emitted).
        """
        if self._autosave is None:
            return False
        ok = self._autosave.save_now()
        self._refresh_dirty()
        return ok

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
        raw = self._settings.value("recent_projects", [], type=list)
        seen: list[Path] = []
        for entry in raw:
            path = Path(entry)
            if (include_missing or path.exists()) and path not in seen:
                seen.append(path)
        return seen[: self.MAX_RECENT]

    def forget_recent(self, path: str | Path) -> None:
        """Take a project off the recent list. The file is not touched."""
        kept = [str(p) for p in self.recent_projects(include_missing=True) if p != Path(path)]
        self._settings.setValue("recent_projects", kept)

    @property
    def reopen_last(self) -> bool:
        """Whether the app opens the most recent project at startup (default ``True``)."""
        return self._settings.value("reopen_last", True, type=bool)

    @reopen_last.setter
    def reopen_last(self, value: bool) -> None:
        self._settings.setValue("reopen_last", bool(value))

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
        try:
            project, state = ProjectFile.open(Path(path))
        except (ProjectError, OSError) as error:
            self.last_error = str(error)
            return False
        self._activate(project, state)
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
            work=lambda _context: ProjectFile.open(source),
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

    def _finish_open(self, result: tuple[ProjectFile, LedgerState]) -> None:
        """Make the project that a worker read the active one (runs on the interface thread)."""
        project, state = result
        self._activate(project, state)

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
        target = Path(path)
        if not target.suffix:
            target = target.with_suffix(PROJECT_SUFFIX)
        try:
            project = ProjectFile.create(target)
        except (ProjectError, OSError) as error:
            self.last_error = str(error)
            return False
        self._activate(project, project.saved_state)
        return True

    def close_project(self) -> None:
        """Close the open project and emit ``projectChanged(None)``. Nothing is lost: every change was saved."""
        if self._session is None:
            return
        self._release()
        self.projectChanged.emit(None)

    # ── Filters the user keeps ───────────────────────────────────────────────
    #
    # They belong to the project file, but not to the ledger: no undo step, no change of the state.

    @property
    def remember_filter(self) -> bool:
        """Whether a project opens with the filter it was closed with. A per-machine setting, off by default."""
        return bool(self._settings.value("remember_filter", False, type=bool))

    def set_remember_filter(self, enabled: bool) -> None:
        """Turn on or off the return to the last filter when a project opens.

        Parameters
        ----------
        enabled : bool
            The new setting.
        """
        self._settings.setValue("remember_filter", enabled)

    def saved_filters(self) -> dict[str, str]:
        """The filters the user named, name to text (empty with no project open)."""
        if self._project is None:
            return {}
        try:
            return self._project.saved_filters()
        except ProjectError as error:
            self.saveFailed.emit(str(error))
            return {}

    def save_filter(self, name: str, body: str) -> bool:
        """Keep a filter under a name and tell ``filtersChanged``.

        Returns
        -------
        bool
            ``False`` when no project is open or the file could not be written (``saveFailed`` says why).
        """
        return self._keep_in_file(lambda project: project.save_filter(name, body))

    def delete_filter(self, name: str) -> bool:
        """Forget a named filter and tell ``filtersChanged`` (``False`` as for ``save_filter``)."""
        return self._keep_in_file(lambda project: project.delete_filter(name))

    def last_filter(self) -> Optional[str]:
        """The filter in use when the project was last closed, or ``None``."""
        if self._project is None:
            return None
        try:
            return self._project.last_filter()
        except ProjectError as error:
            self.saveFailed.emit(str(error))
            return None

    def set_last_filter(self, body: Optional[str]) -> bool:
        """Keep the filter in use for the next time the project opens (``None`` forgets it)."""
        return self._keep_in_file(lambda project: project.set_last_filter(body), announce=False)

    def view_setting(self, name: str) -> Optional[str]:
        """A text that the interface keeps with the open project (``ProjectFile.view_setting``), or ``None``."""
        if self._project is None:
            return None
        try:
            return self._project.view_setting(name)
        except ProjectError as error:
            self.saveFailed.emit(str(error))
            return None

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
        return self._keep_in_file(lambda project: project.set_view_setting(name, body), announce=False)

    def _keep_in_file(self, write: Callable[[ProjectFile], None], announce: bool = True) -> bool:
        """Run a write on the project file; report a failure through ``saveFailed``."""
        if self._project is None:
            return False
        try:
            write(self._project)
        except ProjectError as error:
            self.saveFailed.emit(str(error))
            return False
        if announce:
            self.filtersChanged.emit()
        return True

    # ── Changes ──────────────────────────────────────────────────────────────

    def preview(self, change: Change, label: str = "") -> Preview:
        """Compute a change without applying it. See ``Session.preview``."""
        return self._require().preview(change, label)

    def commit(self, preview: Preview) -> LedgerState:
        """Apply a previewed change. See ``Session.commit``."""
        return self._require().commit(preview)

    def apply(self, change: Change, label: str = "") -> Preview:
        """Preview and commit a change in one step. See ``Session.apply``."""
        return self._require().apply(change, label)

    def undo(self) -> Optional[Preview]:
        """Undo the last change; ``None`` when there is nothing to undo."""
        return self._require().undo()

    def redo(self) -> Optional[Preview]:
        """Redo the last undone change; ``None`` when there is nothing to redo."""
        return self._require().redo()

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
        return self._require().jump_to(position)

    def history(self) -> History:
        """The commits the open project remembers (empty with no project open). See ``Session.history``."""
        if self._session is None:
            return History((), 0, LedgerState())
        return self._session.history()

    def saved_position(self) -> Optional[int]:
        """Where in ``history()`` the project file stands, or ``None`` (no project, or no kept state is the saved one)."""
        if self._session is None or self._project is None:
            return None
        return self._session.history().saved_position(self._project.saved_state)

    @property
    def can_undo(self) -> bool:
        """Whether there is a change to undo."""
        return self._session is not None and self._session.can_undo

    @property
    def can_redo(self) -> bool:
        """Whether there is an undone change to redo."""
        return self._session is not None and self._session.can_redo

    @property
    def undo_label(self) -> Optional[str]:
        """What undo would revert, or ``None``."""
        return self._session.undo_label if self._session is not None else None

    @property
    def redo_label(self) -> Optional[str]:
        """What redo would reapply, or ``None``."""
        return self._session.redo_label if self._session is not None else None

    # ── Internals ────────────────────────────────────────────────────────────

    def _require(self) -> Session:
        """The open session; ``RuntimeError`` when no project is open."""
        if self._session is None:
            raise RuntimeError("no project is open")
        return self._session

    def _release(self) -> None:
        """Stop listening to and saving for the current project."""
        self._unsubscribe()
        if self._autosave is not None:
            self._autosave.stop()
        self._session = self._project = self._autosave = None
        self._unsubscribe = lambda: None
        self._refresh_dirty()

    def _activate(self, project: ProjectFile, state: LedgerState) -> None:
        """Make ``project`` (holding ``state``) the active one, replacing any current project."""
        self._release()
        session = Session(state)
        self._session = session
        self._project = project
        self._autosave = AutoSave(session, project, on_error=lambda error: self.saveFailed.emit(str(error)))
        if not self.autosave_enabled:
            self._autosave.pause()
        # Subscribed after AutoSave, so the save has happened by the time listeners are told.
        self._unsubscribe = session.subscribe(self._on_state)
        self._push_recent(project.path)
        self.projectChanged.emit(session)
        self._refresh_dirty()

    def _on_state(self, state: LedgerState) -> None:
        """Session listener: tell the pages, then update the unsaved flag."""
        self.stateChanged.emit(state)
        self._refresh_dirty()

    def _refresh_dirty(self) -> None:
        """Emit ``dirtyChanged`` when ``is_dirty`` is not what listeners were last told."""
        dirty = self.is_dirty
        if dirty != self._dirty:
            self._dirty = dirty
            self.dirtyChanged.emit(dirty)

    def _push_recent(self, path: Path) -> None:
        """Move ``path`` to the front of the persisted recent list."""
        entries = [str(path)] + [str(p) for p in self.recent_projects() if p != path]
        self._settings.setValue("recent_projects", entries[: self.MAX_RECENT])
