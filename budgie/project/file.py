"""The project file: a ledger state kept in a kernel container (SQLite), saved incrementally.

``ProjectFile`` is a thin wrapper over ``budgie.graph.container.Container``. The container does the work (whole-or-nothing
creation, the header and manifest checks, every kernel check on load, incremental saves in one transaction, the check
against changes made behind the program's back, ``save_as``); this module gives it the ledger's face: it takes and
returns ``LedgerState``, turns every expected failure into a ``ProjectError`` with a message a person can act on, and
keeps the interface's own data (named filters, the last filter, the arrangement of pages) in the tables of the owner
``ui`` (``budgie.project.format``), outside the ledger.

The file is safe in a synced folder (OneDrive and the like) because no connection stays open and SQLite's rollback
journal (not WAL, which leaves side files) is used. A revision number detects a file changed behind the program's
back, which is how a sync conflict would show. A project holds the ledger only: not the undo history, not the index.

The format is a **draft** (see ``budgie.project.format``): a file of the builds before the kernel is refused with the
way to convert it, and so is a draft written by another build.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from budgie.graph.container import (
    Container, ContainerError, ManifestMismatch, NotAProject, Owner, RevisionConflict, SaveResult, VersionChanged,
    VersionTooNew, VersionTooOld, check_header, connect,
)
from budgie.ledger.schema import BUDGIE
from budgie.ledger.state import LedgerState
from budgie.project.violations import (
    CannotBeRead, ChangedOutside, DraftFromAnotherBuild, FileRefused, InterfaceDataFailed, InterfaceTablesTooNew,
    NotAProjectFile, OldFormat, UnsupportedVersion,
)
from budgie.utils.errors import Refused
from budgie.project.format import (
    APPLICATION_ID, LEGACY_APPLICATION_ID, SPEC, STORES, UI_OWNER, UI_TABLES, UI_VERSION,
)

__all__ = ["ProjectError", "ProjectFile", "ProjectInfo", "SaveResult"]


class ProjectError(Refused):
    """A project file cannot be opened, saved or copied. The message says why and what is safe.

    The violations (``budgie.project.violations``) say which of these it is.
    """


@dataclass(frozen=True)
class ProjectInfo:
    """What can be said about a project file without loading it.

    Attributes
    ----------
    path : Path
        The file.
    version : int
        Its schema version.
    revision : int
        How many saves it has had.
    counts : dict[str, int]
        Rows per store, keyed by the name of the store of ``LedgerState`` (``"persons"``, ``"transactions"``, ...).
    created_at, saved_at : str
        ISO timestamps (UTC).
    """

    path: Path
    version: int
    revision: int
    counts: dict[str, int]
    created_at: str
    saved_at: str


#: What the name of an interface setting starts with in ``ui_settings``, so one can never be taken for the last filter,
#: which has a key of its own.
_VIEW_PREFIX = "view."
_LAST_FILTER = "last_filter"


def _check_application(path: Path) -> None:
    """Refuse a file that is not a project of this format, before anything of it is read.

    A file of the format before the kernel gets its own message: it carries the old application id, which the kernel
    would only call "not a project of this application". Nothing is written: the file is opened to read two header
    numbers and closed again.

    Parameters
    ----------
    path : Path
        The file to look at.

    Raises
    ------
    ProjectError
        When the file is missing or not a database, is a file of the older format (the message names the conversion
        tool and says the file is untouched), or has another application id.
    """
    try:
        with connect(path) as connection:
            application = int(connection.execute("PRAGMA application_id").fetchone()[0])
    except NotAProject as error:
        raise ProjectError([NotAProjectFile(path, str(error))]) from error
    except sqlite3.DatabaseError as error:
        raise ProjectError([NotAProjectFile(path, f"{path} is not a readable project file: {error}")]) from error
    if application == LEGACY_APPLICATION_ID:
        raise ProjectError([OldFormat(path)])
    if application != APPLICATION_ID:
        raise ProjectError([NotAProjectFile(path)])


def _refusal(error: ContainerError, path: Path) -> ProjectError:
    """The ``ProjectError`` for a failure of the container.

    Parameters
    ----------
    error : ContainerError
        What the container raised.
    path : Path
        The file it was used on.

    Returns
    -------
    ProjectError
        Its message; for a draft written by another build (a manifest that is not this code's) a message that says what to
        do first and names, briefly, what differs.
    """
    if isinstance(error, ManifestMismatch):
        return ProjectError([DraftFromAnotherBuild(path, tuple(change.place for change in error.changes))])
    if isinstance(error, NotAProject):
        return ProjectError([NotAProjectFile(path, str(error))])
    if isinstance(error, VersionTooNew | VersionTooOld):
        return ProjectError([UnsupportedVersion(str(error))])
    if isinstance(error, RevisionConflict | VersionChanged):
        return ProjectError([ChangedOutside(str(error))])
    return ProjectError([FileRefused(str(error))])


class ProjectFile:
    """A project on disk, tied to the last state saved to or loaded from it.

    Make one with ``create`` or ``open``. ``save`` writes only what changed since then.

    Parameters
    ----------
    container : Container
        The open container of the file (its saved graph is the one of ``saved``).
    saved : LedgerState
        The state the file holds, as far as this object knows.
    """

    def __init__(self, container: Container, saved: LedgerState) -> None:
        self._container = container
        self._saved = saved
        self._ui_found = False      # the tables of ``ui`` are known to be in the file
        self._ui_ready = False      # ... and have been checked for writing

    @property
    def path(self) -> Path:
        """The project file."""
        return self._container.path

    @property
    def saved_state(self) -> LedgerState:
        """The state as of the last save (or load)."""
        return self._saved

    def is_dirty(self, state: LedgerState) -> bool:
        """Whether ``state`` has changes that are not saved.

        Parameters
        ----------
        state : LedgerState
            The current state.

        Returns
        -------
        bool
            True unless ``state`` is the very state last saved. States are immutable, so this is an
            identity check and costs nothing.
        """
        return state is not self._saved

    # --- creating and opening ---

    @classmethod
    def create(cls, path: Path | str, state: Optional[LedgerState] = None, *, overwrite: bool = False) -> ProjectFile:
        """Start a new project file.

        Parameters
        ----------
        path : Path or str
            Where to create it.
        state : LedgerState, optional
            What to put in it. Default: an empty ledger.
        overwrite : bool, optional
            Replace an existing file. Default false: an existing file is an error.

        Returns
        -------
        ProjectFile
            The new project, with ``state`` as its saved state. The file appears whole or not at all, and an older file
            under the same name stays as it was when the write fails.

        Raises
        ------
        ProjectError
            If the file exists and ``overwrite`` is false, or the folder does not exist.
        """
        content = state if state is not None else LedgerState()
        try:
            container = Container.create(path, SPEC, content.graph, overwrite=overwrite)
        except ContainerError as error:
            raise _refusal(error, Path(path)) from error
        return cls(container, content)

    @classmethod
    def open(cls, path: Path | str) -> tuple[ProjectFile, LedgerState]:
        """Open a project, checking everything in it.

        Parameters
        ----------
        path : Path or str
            The project file.

        Returns
        -------
        tuple[ProjectFile, LedgerState]
            The project and the state it holds.

        Raises
        ------
        ProjectError
            If the file is missing, not a project, a file of the old format (it is not touched; the message names the
            conversion tool), from a newer program, a draft from another build, damaged, or holds records that
            contradict each other (the message names the records). Nothing is loaded in any of these cases.
        """
        source = Path(path)
        _check_application(source)
        try:
            container, graph = Container.open(source, SPEC)
        except ContainerError as error:
            raise _refusal(error, source) from error
        except sqlite3.DatabaseError as error:       # a page that cannot be read: the file is damaged
            raise ProjectError([CannotBeRead(source, str(error))]) from error
        state = LedgerState(graph)
        return cls(container, state), state

    @staticmethod
    def info(path: Path | str) -> ProjectInfo:
        """Describe a project without loading its ledger (for an "open recent" list).

        Parameters
        ----------
        path : Path or str
            The project file.

        Returns
        -------
        ProjectInfo
            Version, revision, row counts and timestamps.

        Raises
        ------
        ProjectError
            If the file is missing or not a project this program can read (the same refusals as ``open`` that need
            only the header).
        """
        source = Path(path)
        _check_application(source)
        try:
            header = Container.info(source, SPEC)
            check_header(header, SPEC)
            with connect(source) as connection:
                found = dict(connection.execute("SELECT type, COUNT(*) FROM nodes GROUP BY type").fetchall())
        except ContainerError as error:
            raise _refusal(error, source) from error
        except sqlite3.DatabaseError as error:
            raise ProjectError([CannotBeRead(source, str(error))]) from error
        counts = {store: int(found.get(BUDGIE.name_of(kind), 0)) for kind, store in STORES.items()}
        return ProjectInfo(source, header.version, header.revision, counts, header.created_at, header.saved_at)

    # --- saving ---

    def save(self, state: LedgerState) -> SaveResult:
        """Write the changes since the last save.

        Parameters
        ----------
        state : LedgerState
            The state to keep.

        Returns
        -------
        SaveResult
            Rows inserted, replaced and deleted. Nothing is written, and the file is not even
            opened, when ``state`` is the state already saved or holds the same records.

        Raises
        ------
        ProjectError
            If the file was changed by something else since this project last read or wrote it
            (nothing is written), or the write fails (the previous version stays intact).
        """
        if state is self._saved:
            return SaveResult()
        try:
            result = self._container.save(state.graph)
        except ContainerError as error:
            raise _refusal(error, self.path) from error
        self._saved = state
        return result

    def save_as(self, path: Path | str, state: LedgerState, *, overwrite: bool = False) -> ProjectFile:
        """Write ``state`` to a new file and continue working with that one.

        The new file is written from ``state`` in memory, whole or not at all, so this is also the way out when this
        file was changed behind the program's back. The interface's data (named filters, the last filter, the
        arrangement of pages) goes along.

        Parameters
        ----------
        path : Path or str
            The new file; not this one.
        state : LedgerState
            What to put in it.
        overwrite : bool, optional
            Replace an existing file. Default false.

        Returns
        -------
        ProjectFile
            The project for the new file; this one is left as it was.

        Raises
        ------
        ProjectError
            If the new file exists and ``overwrite`` is false, its folder does not exist, or it is this file.
        """
        try:
            made = self._container.save_as(path, state.graph, overwrite=overwrite)
        except ContainerError as error:
            raise _refusal(error, self.path) from error
        return ProjectFile(made.container, state)

    # --- the interface's data (not part of the ledger: no undo, no revision) ---

    def _has_ui(self) -> bool:
        """Whether the file has the tables of ``ui``, found out without writing.

        Reading a setting must not change the file: it may be one that can only be read, or one that a sync service
        watches. A file without the tables (an export) simply has no settings yet.

        Raises
        ------
        ProjectError
            If the file holds tables of a newer version of the interface.
        """
        if not self._ui_found:
            try:
                stored = self._container.owner(UI_OWNER).version()
            except (ContainerError, sqlite3.DatabaseError) as error:
                raise ProjectError([InterfaceDataFailed(self.path, str(error))]) from error
            if stored is None:
                return False
            if stored > UI_VERSION:
                raise ProjectError([InterfaceTablesTooNew(UI_OWNER, self.path, stored, UI_VERSION)])
            self._ui_found = True       # tables are never taken away again, so one look is enough
        return True

    def _ui(self) -> Owner:
        """The owner ``ui`` of this file, its tables made on first use. For writing; a read asks ``_has_ui`` first.

        Returns
        -------
        Owner
            Where the interface's tables are. A file made by an export has none until now; they are made empty.

        Raises
        ------
        ProjectError
            If the file holds tables of a newer version of the interface.
        """
        owner = self._container.owner(UI_OWNER)
        if not self._ui_ready:
            try:
                owner.ensure_tables(UI_VERSION, UI_TABLES)   # a version below UI_VERSION would be migrated here
            except ContainerError as error:
                raise _refusal(error, self.path) from error
            self._ui_ready = True
        return owner

    def _read(self, sql: str, *parameters: object) -> list[tuple[object, ...]]:
        """Rows of a ``SELECT`` on the tables of ``ui``, none when the file has no such tables.

        Nothing is written. A failure becomes a ``ProjectError``.
        """
        if not self._has_ui():
            return []
        try:
            return self._container.owner(UI_OWNER).query(sql, parameters)
        except ContainerError as error:
            raise ProjectError([InterfaceDataFailed(self.path, str(error))]) from error

    def _write(self, sql: str, *parameters: object) -> int:
        """Run one statement on the tables of ``ui`` in a transaction; returns the rows it changed."""
        try:
            return self._ui().execute(sql, parameters)
        except ContainerError as error:
            raise ProjectError([InterfaceDataFailed(self.path, str(error))]) from error

    def saved_filters(self) -> dict[str, str]:
        """The filters the user named.

        Returns
        -------
        dict[str, str]
            Name to the text that was stored with it, in the order they were first saved.
        """
        table = self._container.owner(UI_OWNER).table("saved_filters")
        return {str(n): str(b) for n, b in self._read(f"SELECT name, body FROM {table} ORDER BY rowid")}

    def save_filter(self, name: str, body: str) -> None:
        """Keep a filter under a name, replacing the one with that name.

        Parameters
        ----------
        name : str
            The name the user gave.
        body : str
            What to keep, as text.
        """
        table = self._ui().table("saved_filters")
        try:
            with self._ui().transaction() as tx:
                # An update keeps the place of the filter in the list; only a new name is added at the end.
                if tx.execute(f"UPDATE {table} SET body = ? WHERE name = ?", (body, name)) < 1:
                    tx.execute(f"INSERT INTO {table} (name, body) VALUES (?, ?)", (name, body))
        except ContainerError as error:
            raise ProjectError([InterfaceDataFailed(self.path, str(error))]) from error

    def delete_filter(self, name: str) -> None:
        """Forget a named filter (nothing happens when there is none with that name)."""
        self._write(f"DELETE FROM {self._ui().table('saved_filters')} WHERE name = ?", name)

    def last_filter(self) -> Optional[str]:
        """The filter the user had when the project was last closed, as text, or ``None``."""
        return self._setting(_LAST_FILTER)

    def set_last_filter(self, body: Optional[str]) -> None:
        """Keep the filter in use, or forget it (``None``)."""
        self._set_setting(_LAST_FILTER, body)

    def view_settings(self) -> dict[str, str]:
        """Everything the interface keeps in this project (see ``view_setting``).

        Returns
        -------
        dict[str, str]
            Name to text, for every setting that is kept.
        """
        table = self._container.owner(UI_OWNER).table("settings")
        rows = self._read(f"SELECT key, value FROM {table} WHERE substr(key, 1, ?) = ?", len(_VIEW_PREFIX), _VIEW_PREFIX)
        return {str(key)[len(_VIEW_PREFIX):]: str(value) for key, value in rows}

    def view_setting(self, name: str) -> Optional[str]:
        """A text that the interface keeps with the project, such as how a page is arranged.

        The file stores it and does not read it: what a name means and what its text holds is the interface's
        business. A setting is no part of the ledger (no undo step, no revision) and no export copies it.

        Parameters
        ----------
        name : str
            The name the interface gave the setting.

        Returns
        -------
        Optional[str]
            The text kept under that name, or ``None``.
        """
        return self._setting(_VIEW_PREFIX + name)

    def set_view_setting(self, name: str, body: Optional[str]) -> None:
        """Keep a text of the interface under a name, or forget it.

        Parameters
        ----------
        name : str
            The name of the setting.
        body : Optional[str]
            The text to keep; ``None`` removes the setting from the file.
        """
        self._set_setting(_VIEW_PREFIX + name, body)

    def _setting(self, key: str) -> Optional[str]:
        """The text under ``key`` in ``ui_settings``, or ``None``."""
        table = self._container.owner(UI_OWNER).table("settings")
        rows = self._read(f"SELECT value FROM {table} WHERE key = ?", key)
        return str(rows[0][0]) if rows else None

    def _set_setting(self, key: str, body: Optional[str]) -> None:
        """Keep ``body`` under ``key`` in ``ui_settings``, or remove the key when ``body`` is ``None``."""
        table = self._ui().table("settings")
        if body is None:
            self._write(f"DELETE FROM {table} WHERE key = ?", key)
        else:
            self._write(f"INSERT OR REPLACE INTO {table} (key, value) VALUES (?, ?)", key, body)

    def backup(self, destination: Path | str) -> Path:
        """Copy the project file as it is on disk (not including unsaved changes).

        Parameters
        ----------
        destination : Path or str
            Where to write the copy; an existing file is replaced.

        Returns
        -------
        Path
            The copy.
        """
        return self._container.backup(destination)
