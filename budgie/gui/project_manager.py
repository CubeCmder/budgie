"""
budgie/gui/project_manager.py

Owns the open project (a ``Session`` of the ledger, saved to one ``.budgie`` file) and the persisted
list of recent projects.

Pages and sidebar widgets subscribe to the signals instead of having the project threaded through
their constructors:

* ``projectChanged`` - a project was opened, created or closed (rebuild everything).
* ``stateChanged``   - the ledger changed (commit, undo, redo): redraw what depends on the data.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from PyQt5.QtCore import QObject, QSettings, pyqtSignal

from budgie.project import AutoSave, ProjectError, ProjectFile
from budgie.session import Change, Preview, Session
from budgie.state import LedgerState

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
        Emitted with a message when an automatic save fails. The change stays in memory.
    """

    projectChanged = pyqtSignal(object)
    stateChanged = pyqtSignal(object)
    saveFailed = pyqtSignal(str)

    MAX_RECENT: int = 6

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._session: Optional[Session] = None
        self._project: Optional[ProjectFile] = None
        self._autosave: Optional[AutoSave] = None
        self._unsubscribe = lambda: None
        self._settings = QSettings("Budgie", "Budgie")
        self.last_error: str = ""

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

    def recent_projects(self) -> list[Path]:
        """Recently opened project files, most recent first.

        Returns
        -------
        list[Path]
            Paths whose files still exist on disk, capped at ``MAX_RECENT``.
        """
        raw = self._settings.value("recent_projects", [], type=list)
        seen: list[Path] = []
        for entry in raw:
            path = Path(entry)
            if path.exists() and path not in seen:
                seen.append(path)
        return seen[: self.MAX_RECENT]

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

    def _activate(self, project: ProjectFile, state: LedgerState) -> None:
        """Make ``project`` (holding ``state``) the active one, replacing any current project."""
        self._release()
        session = Session(state)
        self._session = session
        self._project = project
        self._autosave = AutoSave(session, project, on_error=lambda error: self.saveFailed.emit(str(error)))
        self._unsubscribe = session.subscribe(self.stateChanged.emit)
        self._push_recent(project.path)
        self.projectChanged.emit(session)

    def _push_recent(self, path: Path) -> None:
        """Move ``path`` to the front of the persisted recent list."""
        entries = [str(path)] + [str(p) for p in self.recent_projects() if p != path]
        self._settings.setValue("recent_projects", entries[: self.MAX_RECENT])
