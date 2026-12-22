"""The project file: a ledger state kept in a SQLite database, saved incrementally.

Why SQLite
----------
* **Incremental saves.** States are immutable and ``diff`` says exactly what differs from the last
  saved one, so a save writes only those rows: a handful of changes cost milliseconds, however big
  the ledger is.
* **Atomic.** A save is one SQL transaction. A crash or power cut leaves the previous version.
* **Versioned.** The schema version is in the file; older files are upgraded on open, after a backup.

The file is safe in a synced folder (OneDrive and the like) because no connection stays open and
SQLite's rollback journal (not WAL, which leaves side files) is used. A revision number detects a file
changed behind the program's back, which is how a sync conflict would show.

A project holds the ledger state only: not the undo history, not the index (it is rebuilt).
"""
from __future__ import annotations

import dataclasses
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from budgie.ledger.diff import StateDiff, diff
from budgie.ledger.records.categories import CategoryRecord
from budgie.ledger.records.rules import RuleRecord
from budgie.project import migrations
from budgie.project.tables import TABLES
from budgie.ledger.state import LedgerState

__all__ = ["ProjectError", "ProjectFile", "ProjectInfo", "SaveResult"]


class ProjectError(Exception):
    """A project file cannot be opened, upgraded or saved. The message says why and what is safe."""


@dataclass(frozen=True)
class SaveResult:
    """What a save wrote.

    Attributes
    ----------
    inserted, updated, deleted : int
        Rows added, replaced and removed.
    """

    inserted: int = 0
    updated: int = 0
    deleted: int = 0

    @property
    def written(self) -> int:
        """Total rows touched."""
        return self.inserted + self.updated + self.deleted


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
        Rows per store.
    created_at, saved_at : str
        ISO timestamps (UTC).
    """

    path: Path
    version: int
    revision: int
    counts: dict[str, int]
    created_at: str
    saved_at: str


def _now() -> str:
    """The current time as an ISO 8601 UTC string."""
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def _connect(path: Path) -> Iterator[sqlite3.Connection]:
    """Open a connection that is always closed again.

    Parameters
    ----------
    path : Path
        The database file.

    Yields
    ------
    sqlite3.Connection
        A connection in autocommit mode (transactions are explicit), with the rollback journal and
        full synchronisation, so a save is durable when it returns.

    Raises
    ------
    ProjectError
        If the file exists but is not a database.
    """
    with closing(sqlite3.connect(path, timeout=5.0, isolation_level=None)) as connection:
        try:
            connection.execute("PRAGMA journal_mode=DELETE")
            connection.execute("PRAGMA synchronous=FULL")
        except sqlite3.DatabaseError as error:     # e.g. a file that is not a database at all
            raise ProjectError(f"{path} is not a readable project file: {error}") from error
        yield connection


#: What the name of an interface setting starts with in the ``meta`` table, so one can never be taken for a value of
#: the file itself (the revision, the dates).
_VIEW_PREFIX = "view."


def _meta(connection: sqlite3.Connection, key: str) -> Optional[str]:
    """One value of the ``meta`` table, or ``None``."""
    row = connection.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return None if row is None else str(row[0])


def _set_meta(connection: sqlite3.Connection, key: str, value: str) -> None:
    """Set one value of the ``meta`` table."""
    connection.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, value))


def _check_header(connection: sqlite3.Connection, path: Path) -> int:
    """Check that a database is a Budgie project this code can read; return its version.

    Raises
    ------
    ProjectError
        If it is not a project, or was written by a newer version of the program.
    """
    try:
        application = connection.execute("PRAGMA application_id").fetchone()[0]
        version = int(connection.execute("PRAGMA user_version").fetchone()[0])
    except sqlite3.DatabaseError as error:
        raise ProjectError(f"{path} is not a readable project file: {error}") from error
    if application != migrations.APPLICATION_ID:
        raise ProjectError(f"{path} is not a Budgie project file")
    if version > migrations.SCHEMA_VERSION:
        raise ProjectError(
            f"{path} was made by a newer version of the program (file version {version}, this program "
            f"reads up to {migrations.SCHEMA_VERSION}); update the program to open it"
        )
    return version


def _backup(source: Path, destination: Path) -> None:
    """Copy a database with SQLite's backup API (safe even if it changes while copying)."""
    with closing(sqlite3.connect(source)) as origin, closing(sqlite3.connect(destination)) as target:
        origin.backup(target)


def _backup_path(path: Path, version: int) -> Path:
    """A name for the backup made before upgrading from ``version``, not yet taken."""
    candidate = path.with_name(f"{path.name}.v{version}.bak")
    number = 1
    while candidate.exists():
        number += 1
        candidate = path.with_name(f"{path.name}.v{version}.{number}.bak")
    return candidate


def _read_state(connection: sqlite3.Connection, path: Path) -> LedgerState:
    """Rebuild the ledger state from the tables, checking every reference.

    The records of every table are loaded together (``LedgerState.load``, which runs every check of a commit once), so a
    file whose data breaks an invariant is refused instead of loaded half-wrong.

    Raises
    ------
    ProjectError
        If a row cannot be turned into a record, or the records contradict each other.
    """
    records: list[Any] = []
    for table in TABLES:
        for row in connection.execute(table.select):
            try:
                records.append(table.decode(tuple(row))[1])
            except (ValueError, KeyError, TypeError, ArithmeticError) as error:
                raise ProjectError(f"{path}: bad row in {table.name} (id {row[0]}): {error}") from error
    # SHIM, deleted by step 2 of phase 3 (the conversion tool repairs a legacy file once, outside the app): before the
    # kernel a rule kept pointing at a deleted category, and a file may hold such a rule. It is detached now.
    known = {record.id for record in records if isinstance(record, CategoryRecord)}
    records = [
        dataclasses.replace(record, category_id=None)
        if isinstance(record, RuleRecord) and record.category_id is not None and record.category_id not in known
        else record
        for record in records
    ]
    try:
        return LedgerState.load(records)
    except ValueError as error:
        raise ProjectError(f"{path} is inconsistent: {error}") from error


class ProjectFile:
    """A project on disk, tied to the last state saved to or loaded from it.

    Make one with ``create`` or ``open``. ``save`` writes only what changed since then.
    """

    def __init__(self, path: Path, saved: LedgerState, revision: int) -> None:
        self._path = path
        self._saved = saved
        self._revision = revision

    @property
    def path(self) -> Path:
        """The project file."""
        return self._path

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
            The new project, with ``state`` as its saved state.

        Raises
        ------
        ProjectError
            If the file exists and ``overwrite`` is false, or the folder does not exist.
        """
        target = Path(path)
        if target.exists() and not overwrite:
            raise ProjectError(f"{target} already exists")
        if not target.parent.is_dir():
            raise ProjectError(f"the folder {target.parent} does not exist")
        temporary = target.with_name(target.name + ".new")
        temporary.unlink(missing_ok=True)
        content = state if state is not None else LedgerState()
        try:
            with _connect(temporary) as connection:
                connection.execute(f"PRAGMA application_id = {migrations.APPLICATION_ID}")
                connection.execute(f"PRAGMA user_version = {migrations.SCHEMA_VERSION}")
                connection.execute("BEGIN IMMEDIATE")
                migrations.create_schema(connection)
                stamp = _now()
                _set_meta(connection, "created_at", stamp)
                _set_meta(connection, "saved_at", stamp)
                _set_meta(connection, "revision", "0")
                _write(connection, diff(LedgerState(), content))
                connection.execute("COMMIT")
            temporary.replace(target)    # the project appears whole or not at all
        finally:
            temporary.unlink(missing_ok=True)
        return cls(target, content, 0)

    @classmethod
    def open(cls, path: Path | str) -> tuple[ProjectFile, LedgerState]:
        """Open a project, upgrading it first if it is from an older version.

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
            If the file is missing, not a project, from a newer program, damaged, inconsistent, or
            an upgrade fails (the file is then unchanged and the backup is named in the message).
        """
        source = Path(path)
        if not source.is_file():
            raise ProjectError(f"{source} does not exist")
        with _connect(source) as connection:
            version = _check_header(connection, source)
        if version < migrations.SCHEMA_VERSION:
            cls._upgrade(source, version)
        with _connect(source) as connection:
            try:
                if connection.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                    raise ProjectError(f"{source} is damaged (database check failed)")
                state = _read_state(connection, source)
                revision = int(_meta(connection, "revision") or 0)
            except sqlite3.DatabaseError as error:
                raise ProjectError(f"{source} cannot be read: {error}") from error
        return cls(source, state, revision), state

    @staticmethod
    def _upgrade(path: Path, version: int) -> None:
        """Bring a project from ``version`` to the current one, with a backup and all-or-nothing."""
        backup = _backup_path(path, version)
        _backup(path, backup)
        with _connect(path) as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                migrations.upgrade(connection, version)
                connection.execute(f"PRAGMA user_version = {migrations.SCHEMA_VERSION}")
                connection.execute("COMMIT")
            except Exception as error:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise ProjectError(
                    f"{path} could not be upgraded from version {version}: {error}. "
                    f"The file is unchanged; a copy is in {backup}"
                ) from error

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
            If the file is missing or not a project this program can read. A file from an older
            version is described as it is, not upgraded.
        """
        source = Path(path)
        if not source.is_file():
            raise ProjectError(f"{source} does not exist")
        with _connect(source) as connection:
            version = _check_header(connection, source)
            counts = {}
            for table in TABLES:
                try:
                    counts[table.store] = int(connection.execute(f"SELECT COUNT(*) FROM {table.name}").fetchone()[0])
                except sqlite3.OperationalError:
                    counts[table.store] = 0   # a table an older version did not have yet
            return ProjectInfo(source, version, int(_meta(connection, "revision") or 0), counts,
                               _meta(connection, "created_at") or "", _meta(connection, "saved_at") or "")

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
            opened, when ``state`` is the state already saved.

        Raises
        ------
        ProjectError
            If the file was changed by something else since this project last read or wrote it
            (nothing is written), or the write fails (the previous version stays intact).
        """
        if state is self._saved:
            return SaveResult()
        changes = diff(self._saved, state)
        try:
            with _connect(self._path) as connection:
                connection.execute("BEGIN IMMEDIATE")
                try:
                    found = int(_meta(connection, "revision") or 0)
                    if found != self._revision:
                        raise ProjectError(
                            f"{self._path} was changed by something else since it was opened "
                            f"(revision {found}, expected {self._revision}); nothing was saved"
                        )
                    result = _write(connection, changes)
                    _set_meta(connection, "revision", str(self._revision + 1))
                    _set_meta(connection, "saved_at", _now())
                    connection.execute("COMMIT")
                except BaseException:
                    if connection.in_transaction:
                        connection.execute("ROLLBACK")
                    raise
        except sqlite3.DatabaseError as error:
            raise ProjectError(f"could not save {self._path}: {error}") from error
        self._saved = state
        self._revision += 1
        return result

    def save_as(self, path: Path | str, state: LedgerState, *, overwrite: bool = False) -> ProjectFile:
        """Write ``state`` to a new file and continue working with that one.

        Parameters
        ----------
        path : Path or str
            The new file.
        state : LedgerState
            What to put in it.
        overwrite : bool, optional
            Replace an existing file. Default false.

        Returns
        -------
        ProjectFile
            The project for the new file; this one is left as it was.
        """
        other = ProjectFile.create(path, state, overwrite=overwrite)
        for name, body in self.saved_filters().items():
            other.save_filter(name, body)
        last = self.last_filter()
        if last is not None:
            other.set_last_filter(last)
        for name, body in self.view_settings().items():
            other.set_view_setting(name, body)
        return other

    # --- views of the ledger (not part of it: no undo, no revision) ---

    @contextmanager
    def _views(self) -> Iterator[sqlite3.Connection]:
        """A connection for the parts of the file that are no ledger; a database error becomes a ``ProjectError``."""
        try:
            with _connect(self._path) as connection:
                yield connection
        except sqlite3.Error as error:
            raise ProjectError(f"could not use {self._path}: {error}") from error

    def saved_filters(self) -> dict[str, str]:
        """The filters the user named.

        Returns
        -------
        dict[str, str]
            Name to the text that was stored with it, in the order they were first saved.
        """
        with self._views() as connection:
            return {str(n): str(b) for n, b in connection.execute("SELECT name, body FROM saved_filters ORDER BY rowid")}

    def save_filter(self, name: str, body: str) -> None:
        """Keep a filter under a name, replacing the one with that name.

        Parameters
        ----------
        name : str
            The name the user gave.
        body : str
            What to keep, as text.
        """
        with self._views() as connection:
            exists = connection.execute("SELECT 1 FROM saved_filters WHERE name = ?", (name,)).fetchone()
            if exists:     # an update keeps the place of the filter in the list
                connection.execute("UPDATE saved_filters SET body = ? WHERE name = ?", (body, name))
            else:
                connection.execute("INSERT INTO saved_filters (name, body) VALUES (?, ?)", (name, body))

    def delete_filter(self, name: str) -> None:
        """Forget a named filter (nothing happens when there is none with that name)."""
        with self._views() as connection:
            connection.execute("DELETE FROM saved_filters WHERE name = ?", (name,))

    def last_filter(self) -> Optional[str]:
        """The filter the user had when the project was last closed, as text, or ``None``."""
        with self._views() as connection:
            return _meta(connection, "last_filter")

    def set_last_filter(self, body: Optional[str]) -> None:
        """Keep the filter in use, or forget it (``None``)."""
        with self._views() as connection:
            if body is None:
                connection.execute("DELETE FROM meta WHERE key = 'last_filter'")
            else:
                _set_meta(connection, "last_filter", body)

    def view_settings(self) -> dict[str, str]:
        """Everything the interface keeps in this project (see ``view_setting``).

        Returns
        -------
        dict[str, str]
            Name to text, for every setting that is kept.
        """
        with self._views() as connection:
            rows = connection.execute("SELECT key, value FROM meta WHERE substr(key, 1, ?) = ?",
                                      (len(_VIEW_PREFIX), _VIEW_PREFIX))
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
        with self._views() as connection:
            return _meta(connection, _VIEW_PREFIX + name)

    def set_view_setting(self, name: str, body: Optional[str]) -> None:
        """Keep a text of the interface under a name, or forget it.

        Parameters
        ----------
        name : str
            The name of the setting.
        body : Optional[str]
            The text to keep; ``None`` removes the setting from the file.
        """
        with self._views() as connection:
            if body is None:
                connection.execute("DELETE FROM meta WHERE key = ?", (_VIEW_PREFIX + name,))
            else:
                _set_meta(connection, _VIEW_PREFIX + name, body)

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
        target = Path(destination)
        target.unlink(missing_ok=True)
        _backup(self._path, target)
        return target


def _write(connection: sqlite3.Connection, changes: StateDiff) -> SaveResult:
    """Write a diff into an open transaction.

    Parameters
    ----------
    connection : sqlite3.Connection
        A connection inside a transaction.
    changes : StateDiff
        What to write.

    Returns
    -------
    SaveResult
        Rows written, by kind.
    """
    inserted = updated = deleted = 0
    for table in TABLES:
        part = getattr(changes, table.store)
        if not part:
            continue
        rows = [table.encode(key, record) for key, record in part.added.items()]
        rows += [table.encode(key, new) for key, (_, new) in part.changed.items()]
        connection.executemany(table.upsert, rows)
        connection.executemany(table.delete, [(str(key),) for key in part.removed])
        inserted, updated, deleted = inserted + len(part.added), updated + len(part.changed), deleted + len(part.removed)
    return SaveResult(inserted, updated, deleted)
