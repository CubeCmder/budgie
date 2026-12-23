"""``Workspace``: the one open project, without Qt.

It does what the desktop's ``ProjectManager`` does and nothing of a screen: it owns at most one open project (a
``Session`` of the ledger, the ``ProjectFile`` it is saved to and the ``AutoSave`` between them), applies commands,
undoes and redoes them, and tells its listeners what happened.

**Failure.** Everything a person can do wrong or an environment can refuse is a ``Refused`` with typed violations (an
existing file, a missing folder, a file the system will not open, "no project is open", a stale preview, a ledger rule).
Nothing returns ``False`` and keeps a text. A failed open leaves the open project exactly as it was.

**Events.** ``subscribe`` registers a listener; see ``budgie.app.events``. The order is the desktop's: a save has
happened before listeners hear of the state, and ``DirtyChanged`` is told once for each flip.
A save that nobody asked for (the one after a change) that fails is told as ``SaveFailed``; a save that a caller asked for
raises ``Refused`` to that caller and is *not* also told as an event, so one failure is never shown twice.

**A listener that raises.** Every listener is told whatever the others do. A listener's exception cannot undo or refuse
the change that caused the event: the change is made, saved and in the history. The exceptions are gathered, and when the
operation (``run``, ``undo``, ``open``...) is over it raises ``ListenersFailed`` carrying all of them. That is not a
``Refused``: it is a bug of a listener, and it must look like one, so an interface tells "your change was made, but
something went wrong afterwards" and logs the traceback.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Optional

from budgie.app.events import (
    AutosaveChanged, DirtyChanged, Event, FiltersChanged, ProjectClosed, ProjectOpened, SaveFailed, StateChanged,
)
from budgie.app.settings import MachineSettings, ProjectSettings
from budgie.app.violations import FileUnusable, NoProjectOpen
from budgie.ledger.state import LedgerState
from budgie.project import AutoSave, ProjectFile
from budgie.session.history import History
from budgie.session.session import Change, Preview, Session
from budgie.utils.errors import Refused, Violation

#: The extension of a project file; ``Workspace.create`` adds it to a path that has none.
PROJECT_SUFFIX: Final = ".budgie"

#: How many recent projects are kept.
MAX_RECENT: Final = 6

type Listener = Callable[[Event], None]


class ListenersFailed(Exception):
    """One or more listeners raised while they were told of something that had already happened.

    The operation took effect; this only says that part of the world did not hear of it properly.

    Attributes
    ----------
    errors : tuple[Exception, ...]
        What the listeners raised, in the order they were told.
    """

    def __init__(self, errors: tuple[Exception, ...]) -> None:
        self.errors = errors
        noun = "listener" if len(errors) == 1 else "listeners"
        super().__init__(f"{len(errors)} {noun} failed after the change was made: "
                         + "; ".join(f"{type(each).__name__}: {each}" for each in errors))


@dataclass(frozen=True)
class OpenedProject:
    """A project file that was read and is ready to be made the active one (``Workspace.activate``).

    Attributes
    ----------
    project : ProjectFile
        The file.
    state : LedgerState
        The ledger it holds.
    """

    project: ProjectFile
    state: LedgerState


def violations_of(error: Exception, path: Path) -> tuple[Violation, ...]:
    """The violations that say why a file operation failed.

    Parameters
    ----------
    error : Exception
        A ``Refused`` (its own violations are returned), or anything else a file operation raised.
    path : Path
        The file, for the violation of an error that is not a refusal.

    Returns
    -------
    tuple[Violation, ...]
        At least one.
    """
    if isinstance(error, Refused):
        return error.violations
    return (FileUnusable(path, str(error)),)


class Workspace:
    """At most one open project, its session, its file and its autosave, with undo, redo and events.

    Not thread-safe, as ``Session`` is not: the only part that may run on another thread is the static ``read``.

    Parameters
    ----------
    machine : MachineSettings
        Where the autosave flag and the recent projects are kept.
    """

    def __init__(self, machine: MachineSettings) -> None:
        self._machine = machine
        self._session: Optional[Session] = None
        self._project: Optional[ProjectFile] = None
        self._autosave: Optional[AutoSave] = None
        self._settings: Optional[ProjectSettings] = None
        self._unsubscribe_session: Callable[[], None] = _nothing
        self._listeners: list[Listener] = []
        self._dirty = False
        self._asked = False          # a save that a caller asked for is running: its failure is raised, not told
        self._depth = 0              # how many public operations are running (a listener may start another)
        self._failures: list[Exception] = []

    # -- listeners -------------------------------------------------------------------------------------------------

    def subscribe(self, listener: Listener) -> Callable[[], None]:
        """Register a listener for every event of this workspace.

        Parameters
        ----------
        listener : Callable[[Event], None]
            Called with each event, in the order they happen.

        Returns
        -------
        Callable[[], None]
            Call it to unsubscribe (calling it twice is harmless).
        """
        self._listeners.append(listener)

        def unsubscribe() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return unsubscribe

    def _publish(self, event: Event) -> None:
        """Tell every listener, whatever the others do; what they raise is gathered for ``_operation``."""
        for listener in tuple(self._listeners):
            try:
                listener(event)
            except Exception as error:      # a listener's bug must not stop the others or undo the change
                self._failures.append(error)

    @contextmanager
    def _operation(self) -> Iterator[None]:
        """Wrap a public operation: when it ends and listeners failed, raise ``ListenersFailed`` (see the module note)."""
        self._depth += 1
        try:
            yield
        except BaseException:
            self._depth -= 1
            if self._depth == 0:
                self._failures.clear()       # the operation's own error is the one to show
            raise
        self._depth -= 1
        if self._depth == 0 and self._failures:
            errors = tuple(self._failures)
            self._failures.clear()
            raise ListenersFailed(errors) from errors[0]

    # -- what is open ----------------------------------------------------------------------------------------------

    @property
    def state(self) -> Optional[LedgerState]:
        """The current ledger, or ``None`` when no project is open."""
        return self._session.state if self._session is not None else None

    @property
    def path(self) -> Optional[Path]:
        """The open project file, or ``None``."""
        return self._project.path if self._project is not None else None

    @property
    def name(self) -> Optional[str]:
        """The name of the open project (the file's stem), or ``None``."""
        return self.path.stem if self.path is not None else None

    @property
    def is_open(self) -> bool:
        """Whether a project is open."""
        return self._session is not None

    @property
    def settings(self) -> ProjectSettings:
        """The settings kept in the open project's file.

        Raises
        ------
        Refused
            ``NoProjectOpen``.
        """
        if self._settings is None:
            raise Refused([NoProjectOpen()])
        return self._settings

    @property
    def session(self) -> Optional[Session]:
        """The open session, or ``None``. For an adapter that still hands the ``Session`` itself to older code (the
        desktop's ``ProjectManager``); new code uses the methods of the workspace and never holds the session."""
        return self._session

    def _require(self) -> Session:
        """The open session, or ``Refused`` with ``NoProjectOpen``."""
        if self._session is None:
            raise Refused([NoProjectOpen()])
        return self._session

    # -- opening and closing ---------------------------------------------------------------------------------------

    @staticmethod
    def read(path: str | Path) -> OpenedProject:
        """Read a project file. Touches no workspace, so it may run on any thread.

        Parameters
        ----------
        path : str or Path
            A project file; one from an older version is upgraded, with a backup.

        Returns
        -------
        OpenedProject
            Pass it to ``activate`` on the owner's thread.

        Raises
        ------
        Refused
            The file is missing, not a project, from another version, damaged (``ProjectError``), or the system will not
            open it (``FileUnusable``).
        """
        source = Path(path)
        try:
            project, state = ProjectFile.open(source)
        except OSError as error:
            raise Refused([FileUnusable(source, str(error))]) from error
        return OpenedProject(project, state)

    def activate(self, opened: OpenedProject) -> None:
        """Make a project that was read the active one, replacing the open one (which is closed, saved as it stands).

        Parameters
        ----------
        opened : OpenedProject
            What ``read`` or ``create`` made.

        Raises
        ------
        ListenersFailed
            A listener raised; the project is open all the same.
        """
        with self._operation():
            self._release()
            session = Session(opened.state)
            self._session = session
            self._project = opened.project
            self._autosave = AutoSave(session, opened.project, on_error=self._on_autosave_error)
            self._settings = ProjectSettings(opened.project, self._on_filters_changed)
            if not self._machine.autosave:
                self._autosave.pause()
            # Subscribed after AutoSave, so the save has happened by the time listeners are told.
            self._unsubscribe_session = session.subscribe(self._on_state)
            self._push_recent(opened.project.path)
            self._publish(ProjectOpened(opened.project.path))
            self._refresh_dirty()

    def open(self, path: str | Path) -> None:
        """Read a project file and make it the active one. A failure leaves the open project as it was.

        Raises
        ------
        Refused
            See ``read``.
        ListenersFailed
            See ``activate``.
        """
        self.activate(self.read(path))

    def create(self, path: str | Path) -> None:
        """Create an empty project file and open it.

        Parameters
        ----------
        path : str or Path
            Where to create it; ``PROJECT_SUFFIX`` is added to a name that has no extension.

        Raises
        ------
        Refused
            The file exists, the folder is missing (``ProjectError``), or the system refused (``FileUnusable``). The open
            project, if any, stays.
        """
        target = Path(path)
        if not target.suffix:
            target = target.with_suffix(PROJECT_SUFFIX)
        try:
            project = ProjectFile.create(target)
        except OSError as error:
            raise Refused([FileUnusable(target, str(error))]) from error
        self.activate(OpenedProject(project, project.saved_state))

    def close(self) -> None:
        """Close the open project (nothing happens when none is open). Nothing is lost: every change was saved, or
        ``is_dirty`` said it was not."""
        if self._session is None:
            return
        with self._operation():
            self._release()
            self._publish(ProjectClosed())

    def _release(self) -> None:
        """Stop listening to and saving for the current project."""
        self._unsubscribe_session()
        if self._autosave is not None:
            self._autosave.stop()
        self._session = self._project = self._autosave = self._settings = None
        self._unsubscribe_session = _nothing
        self._refresh_dirty()

    # -- saving ----------------------------------------------------------------------------------------------------

    @property
    def autosave_enabled(self) -> bool:
        """Whether every change is saved as it is made (a machine setting)."""
        return self._machine.autosave

    @property
    def is_dirty(self) -> bool:
        """Whether the open project has changes that are not saved (``False`` when none is open)."""
        return self._autosave is not None and self._autosave.is_dirty

    def set_autosave(self, enabled: bool) -> None:
        """Turn autosave on or off, for this project now and for every project from now on.

        Turning it on saves what was changed while it was off.

        Raises
        ------
        Refused
            Turning it on had to save and the save failed. The setting is on all the same (the next change tries again)
            and ``AutosaveChanged`` was told.
        """
        with self._operation():
            self._machine.autosave = enabled
            failure: Optional[Refused] = None
            if self._autosave is not None:
                if enabled:
                    failure = self._save_asked(self._autosave.resume)
                else:
                    self._autosave.pause()
            self._publish(AutosaveChanged(enabled))
            self._refresh_dirty()
            if failure is not None:
                raise failure

    def save(self) -> None:
        """Save the open project now, whatever the autosave setting (nothing happens when it is already saved).

        Raises
        ------
        Refused
            ``NoProjectOpen``, or why the save failed (the change stays in memory; ``is_dirty`` stays true). An error that
            is neither a refusal nor the system's is a bug, and is raised as it is.
        """
        with self._operation():
            self._require()
            assert self._autosave is not None
            failure = self._save_asked(self._autosave.save_now)
            self._refresh_dirty()
            if failure is not None:
                raise failure

    def _save_asked(self, save: Callable[[], bool]) -> Optional[Refused]:
        """Run a save that a caller asked for; its failure is returned to be raised, never told as an event."""
        assert self._autosave is not None and self._project is not None
        self._asked = True
        try:
            saved = save()
        finally:
            self._asked = False
        if saved:
            return None
        error = self._autosave.last_error
        assert error is not None
        if not isinstance(error, Refused | OSError):
            raise error                 # a bug of the program: it must not be told as a file that cannot be used
        return Refused(violations_of(error, self._project.path))

    def _on_autosave_error(self, error: Exception) -> None:
        """``AutoSave`` callback: tell ``SaveFailed`` for a save nobody asked for."""
        if self._asked or self._project is None:
            return
        self._publish(SaveFailed(violations_of(error, self._project.path)))

    def _on_state(self, state: LedgerState) -> None:
        """Session listener: tell the listeners, then update the unsaved flag."""
        self._publish(StateChanged(state))
        self._refresh_dirty()

    def _refresh_dirty(self) -> None:
        """Tell ``DirtyChanged`` when ``is_dirty`` is not what the listeners were last told."""
        dirty = self.is_dirty
        if dirty != self._dirty:
            self._dirty = dirty
            self._publish(DirtyChanged(dirty))

    def _on_filters_changed(self) -> None:
        """A named filter was kept or forgotten."""
        self._publish(FiltersChanged())

    # -- recent projects -------------------------------------------------------------------------------------------

    def recent_projects(self, include_missing: bool = False) -> list[Path]:
        """Recently opened project files, most recent first.

        Parameters
        ----------
        include_missing : bool
            ``False`` leaves out the files that are gone from the disk; ``True`` keeps them, so a list can show them
            as missing.

        Returns
        -------
        list[Path]
            No path twice, at most ``MAX_RECENT``.
        """
        seen: list[Path] = []
        for path in self._machine.recent_projects:
            if (include_missing or path.exists()) and path not in seen:
                seen.append(path)
        return seen[:MAX_RECENT]

    def forget_recent(self, path: str | Path) -> None:
        """Take a project off the recent list. The file is not touched."""
        gone = Path(path)
        self._machine.recent_projects = tuple(p for p in self.recent_projects(include_missing=True) if p != gone)

    def _push_recent(self, path: Path) -> None:
        """Move ``path`` to the front of the recent list."""
        self._machine.recent_projects = (path, *(p for p in self.recent_projects() if p != path))[:MAX_RECENT]

    # -- changes ---------------------------------------------------------------------------------------------------

    def preview(self, change: Change, label: str = "") -> Preview:
        """Compute a change without applying it (see ``Session.preview``).

        Parameters
        ----------
        change : Change
            A ``Command``, or any function from a state to a state (its ``label`` and ``report`` are read).
        label : str
            The label of the history; it wins over the change's own. Empty: the change's own label, if it has one.

        Returns
        -------
        Preview
            The label, the states before and after, what differs and the change's report.

        Raises
        ------
        Refused
            ``NoProjectOpen``, or the reason the change is refused.
        """
        return self._require().preview(change, label)

    def commit(self, preview: Preview) -> LedgerState:
        """Apply a previewed change (see ``Session.commit``).

        Raises
        ------
        Refused
            ``NoProjectOpen``, or the ledger moved since the preview (``StaleStateError``).
        ListenersFailed
            A listener raised; the change is made.
        """
        with self._operation():
            return self._require().commit(preview)

    def run(self, change: Change, label: str = "") -> Preview:
        """Preview and commit a change: one step of the history, saved when autosave is on.

        Parameters
        ----------
        change : Change
            See ``preview``.
        label : str
            See ``preview``.

        Returns
        -------
        Preview
            What was committed.

        Raises
        ------
        Refused
            ``NoProjectOpen``, or the reason the change is refused; the ledger is as it was.
        ListenersFailed
            A listener raised; the change is made.
        """
        with self._operation():
            return self._require().apply(change, label)

    def undo(self) -> Optional[Preview]:
        """Undo the last change; ``None`` when there is nothing to undo.

        Raises
        ------
        Refused
            ``NoProjectOpen``.
        ListenersFailed
            A listener raised; the undo is done.
        """
        with self._operation():
            return self._require().undo()

    def redo(self) -> Optional[Preview]:
        """Redo the last undone change; ``None`` when there is nothing to redo (raises as ``undo``)."""
        with self._operation():
            return self._require().redo()

    def jump_to(self, position: int) -> int:
        """Go to the state after ``position`` commits, in one step with one event.

        Parameters
        ----------
        position : int
            0 is the state before the oldest kept commit; ``len(history().entries)`` the latest.

        Returns
        -------
        int
            Commits undone (negative) or redone (positive); 0 when already there.

        Raises
        ------
        Refused
            ``NoProjectOpen``.
        IndexError
            ``position`` is outside the history (a mistake of the caller, not a refusal).
        ListenersFailed
            A listener raised; the jump is done.
        """
        with self._operation():
            return self._require().jump_to(position)

    def history(self) -> History:
        """The commits the project remembers (an empty history when no project is open)."""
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


def _nothing() -> None:
    """An unsubscribe that does nothing (a workspace with no project)."""


__all__ = ["ListenersFailed", "MAX_RECENT", "OpenedProject", "PROJECT_SUFFIX", "Workspace", "violations_of"]
