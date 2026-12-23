"""The container: one SQLite file that holds a graph (design 4.1).

The layout never changes and needs no DDL when a schema changes::

    nodes(type TEXT, id TEXT, fields TEXT, PRIMARY KEY (type, id))   -- fields: canonical JSON (encoding.py)
    graph_meta(key TEXT PRIMARY KEY, value TEXT)    -- format, version, manifest_hash, manifest, revision, dates
    graph_owners(owner TEXT PRIMARY KEY, version INTEGER)           -- the version of each owner's own tables

The file is marked with ``PRAGMA application_id`` (the application's) and ``PRAGMA user_version`` (the schema
version plus ``ContainerSpec.version_offset``). It uses SQLite's rollback journal, never WAL, so there are no side
files, and no connection stays open: each operation opens, does its work in one transaction and closes.

**Opening** checks the header (not a project, newer than this code, older and in need of migration, a manifest
hash that is not the code's), decodes every row through the dict level into records, and then builds the graph
with a single kernel commit, so *every* kernel check runs on loaded data (references, identity, uniqueness,
constraints, acyclicity, rules): one validator at every boundary (P2). A refused file names the bad records.

A file of an older supported version is **migrated** first when ``Container.open`` is given a ``MigrationPlan``
(``migrate.migrate_file``): a backup, then one transaction in place that runs the steps with every check, writes the
result, reads it back and records the version, the manifest, the revision and a report (design 6.3). Without a
plan an older file is refused.

**Saving** asks the graph for its changes since the last saved one (``Graph.changes_since``: the recorded deltas
when the commits between are alive, the inverse after an undo, the structural ``diff`` otherwise; always the same
answer) and writes only the changed rows, in one ``BEGIN IMMEDIATE`` transaction that first checks the revision (a
change made behind the program's back) and the version (a migration made by another copy of the program). It stays
correct across undo, redo and jumps, because the answer always equals the structural diff. ``save_as`` writes a whole new file to a temporary name and renames it into place.

**Owner tables** (design 9) let a named owner, such as the interface (``"ui"``), keep its own tables in the same
file. The kernel never reads them, they never change the revision, a migration never touches them and ``save_as``
copies them by name. The owner sees only its own tables: a SQLite authorizer refuses any other table, so an owner
cannot read or damage the ledger, and the ledger code cannot meet an owner's data by accident.
"""
from __future__ import annotations

import gc
import sqlite3
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from budgie.graph.encoding import FORMAT, DataProblem, KindOf, codec_of, from_json
from budgie.graph.errors import CommitRejected
from budgie.graph.graph import Graph
from budgie.graph.manifest import (
    Manifest, ManifestChange, build_manifest, diff_manifests, load_manifest, manifest_hash, manifest_text,
)
from budgie.graph.schema import Schema
from budgie.graph.violations import Violation, listed

if TYPE_CHECKING:
    from budgie.graph.migrate import MigrationPlan, MigrationReport

__all__ = [
    "Container", "ContainerError", "ContainerSpec", "Header", "LoadRefused", "ManifestMismatch", "NotAProject",
    "Owner", "OwnerError", "OwnerTransaction", "RevisionConflict", "SaveResult", "SavedAs", "VersionChanged",
    "VersionTooNew", "VersionTooOld", "backup_database", "backup_path", "connect", "read_data", "read_header",
]

_DDL: Final = (
    "CREATE TABLE nodes (type TEXT NOT NULL, id TEXT NOT NULL, fields TEXT NOT NULL, "
    "PRIMARY KEY (type, id)) WITHOUT ROWID",
    "CREATE TABLE graph_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    "CREATE TABLE graph_owners (owner TEXT PRIMARY KEY, version INTEGER NOT NULL)",
)


# ---- errors -------------------------------------------------------------------------------------------

class ContainerError(Exception):
    """A project file cannot be opened, saved or copied. The message says why and what is safe."""


class NotAProject(ContainerError):
    """The file is not a SQLite database of this application, or has no graph tables."""


class VersionTooNew(ContainerError):
    """The file was written by a newer program (a higher schema version or encoding format)."""


class VersionTooOld(ContainerError):
    """The file has an older schema version and must be migrated before it can be opened.

    Attributes
    ----------
    file_version : int
        The version in the file.
    code_version : int
        The version this program reads.
    """

    def __init__(self, message: str, file_version: int, code_version: int) -> None:
        super().__init__(message)
        self.file_version = file_version
        self.code_version = code_version


class ManifestMismatch(ContainerError):
    """The file claims this program's version, but its manifest hash is not this program's.

    Attributes
    ----------
    changes : tuple[ManifestChange, ...]
        What differs, when the file carries its manifest (empty otherwise).
    """

    def __init__(self, message: str, changes: tuple[ManifestChange, ...] = ()) -> None:
        super().__init__(message)
        self.changes = changes


class RevisionConflict(ContainerError):
    """The file was changed by something else since this program last read or wrote it; nothing was saved."""


class VersionChanged(ContainerError):
    """The file was migrated by another copy of the program since it was opened; nothing was saved."""


class LoadRefused(ContainerError):
    """The file holds data the kernel refuses; nothing was loaded.

    Attributes
    ----------
    problems : tuple[DataProblem, ...]
        The rows that could not be decoded, naming type, id and field (all of them).
    violations : tuple[Violation, ...]
        The checks the decoded records failed in the kernel commit, when every row decoded.
    """

    def __init__(self, path: Path, problems: Sequence[DataProblem] = (),
                 violations: Sequence[Violation] = ()) -> None:
        self.problems = tuple(problems)
        self.violations = tuple(violations)
        lines = [p.render() for p in self.problems] or [v.render() for v in self.violations]
        super().__init__(f"{path} holds data that is refused: {listed(lines)}")


class OwnerError(ContainerError):
    """An owner of tables used the file in a way it may not (a table that is not its own, an unknown version)."""


# ---- the specification and the header -----------------------------------------------------------------

class ContainerSpec:
    """What a container file is: whose it is, which schema and version it holds.

    Parameters
    ----------
    application_id : int
        The 32-bit number written to ``PRAGMA application_id``; a file with another number is not ours.
    schema : Schema
        The schema of the graphs the file holds.
    version : int
        The schema version number of this code, from 1. It is written to the file and checked on opening.
    version_offset : int
        Added to the version to make ``PRAGMA user_version``. Use it when an older program wrote the same
        application's files with its own numbering: an offset above that program's highest version makes it
        refuse the new files (it reads ``user_version``) instead of trying to upgrade them.

    Attributes
    ----------
    manifest : Manifest
        The manifest of the schema at ``version``.
    manifest_text : str
        Its deterministic text, which a file carries.
    manifest_hash : str
        Its hash (P1).
    """

    def __init__(self, application_id: int, schema: Schema, version: int, version_offset: int = 0) -> None:
        if not -(2 ** 31) <= application_id < 2 ** 31:
            raise ValueError("the application id is a signed 32-bit number")
        if version_offset < 0:
            raise ValueError("the version offset cannot be negative")
        self.application_id = application_id
        self.schema = schema
        self.version = version
        self.version_offset = version_offset
        self.manifest: Manifest = build_manifest(schema, version)
        self.manifest_text: str = manifest_text(self.manifest)
        self.manifest_hash: str = manifest_hash(self.manifest)

    @property
    def user_version(self) -> int:
        """The number this code writes to ``PRAGMA user_version``."""
        return self.version + self.version_offset


@dataclass(frozen=True, slots=True)
class Header:
    """What a file says about itself, read without decoding any record.

    Attributes
    ----------
    path : Path
        The file.
    version : int
        Its schema version (``user_version`` less the offset).
    format : int
        Its encoding format.
    manifest_hash : str
        The hash recorded when it was written.
    manifest : Manifest | None
        The manifest it carries, or ``None`` when it carries none.
    revision : int
        How many saves changed the ledger.
    created_at, saved_at : str
        ISO timestamps (UTC).
    """

    path: Path
    version: int
    format: int
    manifest_hash: str
    manifest: Manifest | None
    revision: int
    created_at: str
    saved_at: str


@dataclass(frozen=True, slots=True)
class SaveResult:
    """What a save wrote: rows added, replaced and removed."""

    inserted: int = 0
    updated: int = 0
    deleted: int = 0

    @property
    def written(self) -> int:
        """The rows touched in all."""
        return self.inserted + self.updated + self.deleted


def _now() -> str:
    return datetime.now(UTC).isoformat()


# ---- connections and files ----------------------------------------------------------------------------

@contextmanager
def connect(path: Path, *, create: bool = False) -> Iterator[sqlite3.Connection]:
    """Open a connection to a project file that is always closed again.

    Parameters
    ----------
    path : Path
        The database file.
    create : bool
        Allow the file not to exist yet (SQLite would otherwise make an empty one without a word, which is never
        what a save or a read of a file that has gone should do).

    Yields
    ------
    sqlite3.Connection
        In autocommit mode (transactions are explicit), with the rollback journal and full synchronisation, so
        a save is durable when it returns.

    Raises
    ------
    NotAProject
        When the file is missing (and ``create`` is false) or exists but is not a database.
    """
    if not create and not path.is_file():
        raise NotAProject(f"{path} does not exist")
    with closing(sqlite3.connect(path, timeout=5.0, isolation_level=None)) as connection:
        try:
            connection.execute("PRAGMA journal_mode=DELETE")
            connection.execute("PRAGMA synchronous=FULL")
        except sqlite3.DatabaseError as error:
            raise NotAProject(f"{path} is not a readable project file: {error}") from error
        yield connection


def backup_database(source: Path, destination: Path) -> None:
    """Copy a database with SQLite's backup API, which is safe even while another connection writes to it.

    Parameters
    ----------
    source : Path
        The database to copy.
    destination : Path
        Where to write the copy; it is created, or its content is replaced.
    """
    with closing(sqlite3.connect(source)) as origin, closing(sqlite3.connect(destination)) as target:
        origin.backup(target)


def backup_path(path: Path, version: int) -> Path:
    """A name for the backup taken before migrating from ``version``, one that does not exist yet.

    Parameters
    ----------
    path : Path
        The project file.
    version : int
        The version being left.

    Returns
    -------
    Path
        ``name.v3.bak``, or ``name.v3.2.bak`` and so on when that exists.
    """
    candidate = path.with_name(f"{path.name}.v{version}.bak")
    number = 1
    while candidate.exists():
        number += 1
        candidate = path.with_name(f"{path.name}.v{version}.{number}.bak")
    return candidate


def _meta(connection: sqlite3.Connection, key: str) -> str | None:
    row = connection.execute("SELECT value FROM graph_meta WHERE key = ?", (key,)).fetchone()
    return None if row is None else str(row[0])


def _set_meta(connection: sqlite3.Connection, key: str, value: str) -> None:
    connection.execute("INSERT OR REPLACE INTO graph_meta (key, value) VALUES (?, ?)", (key, value))


def read_header(path: Path | str, application_id: int, version_offset: int = 0) -> Header:
    """Read what a file says about itself, without a schema and without decoding any record.

    Parameters
    ----------
    path : Path | str
        The project file.
    application_id : int
        The application id the file must carry.
    version_offset : int
        The offset between ``user_version`` and the schema version (see ``ContainerSpec``).

    Returns
    -------
    Header
        The version, format, manifest hash and manifest, revision and dates.

    Raises
    ------
    NotAProject
        When the file is missing, is not a database, has another application id, lacks the graph tables, or its
        header contradicts itself (the version in two places, a manifest that does not match its hash).
    """
    source = Path(path)
    if not source.is_file():
        raise NotAProject(f"{source} does not exist")
    with connect(source) as connection:
        try:
            application = int(connection.execute("PRAGMA application_id").fetchone()[0])
            user_version = int(connection.execute("PRAGMA user_version").fetchone()[0])
        except sqlite3.DatabaseError as error:
            raise NotAProject(f"{source} is not a readable project file: {error}") from error
        if application != application_id:
            raise NotAProject(f"{source} is not a project file of this application")
        try:
            meta = dict(connection.execute("SELECT key, value FROM graph_meta").fetchall())
        except sqlite3.DatabaseError as error:
            raise NotAProject(f"{source} has no project header: {error}") from error
    version = user_version - version_offset
    try:
        stored_version = int(meta["version"])
        fmt = int(meta["format"])
        recorded = str(meta["manifest_hash"])
        revision = int(meta["revision"])
    except (KeyError, ValueError):
        raise NotAProject(f"{source} has a damaged project header") from None
    if stored_version != version:
        raise NotAProject(f"{source} has a damaged project header (version {version} in the file header, "
                          f"{stored_version} in its metadata)")
    manifest: Manifest | None = None
    if "manifest" in meta and fmt == FORMAT:
        try:
            manifest = load_manifest(meta["manifest"])
        except ValueError as error:
            raise NotAProject(f"{source} carries a manifest that cannot be read: {error}") from error
        if manifest_hash(manifest) != recorded or manifest["version"] != version:
            raise NotAProject(f"{source} has a damaged project header (its manifest does not match its hash)")
    return Header(source, version, fmt, recorded, manifest, revision, meta.get("created_at", ""),
                  meta.get("saved_at", ""))


def check_header(header: Header, spec: ContainerSpec) -> None:
    """Refuse a file this code cannot read as it is (P1).

    Parameters
    ----------
    header : Header
        What ``read_header`` gave.
    spec : ContainerSpec
        What this code reads.

    Raises
    ------
    VersionTooNew
        When the file's version or encoding format is above this code's.
    VersionTooOld
        When its version is below (it needs migration first).
    ManifestMismatch
        When the version is right but the hash is not this code's, saying what differs when the file carries its
        manifest.
    """
    if header.format > FORMAT or header.version > spec.version:
        raise VersionTooNew(
            f"{header.path} was made by a newer version of the program (file version {header.version}, "
            f"format {header.format}; this program reads up to version {spec.version}, format {FORMAT}); "
            f"update the program to open it")
    if header.version < spec.version:
        raise VersionTooOld(
            f"{header.path} is version {header.version} and this program reads version {spec.version}; "
            f"it must be migrated first", header.version, spec.version)
    if header.manifest_hash != spec.manifest_hash:
        changes: tuple[ManifestChange, ...] = ()
        if header.manifest is not None:
            changes = tuple(c for c in diff_manifests(header.manifest, spec.manifest) if c.affects_data)
        shown = listed([c.describe() for c in changes])
        raise ManifestMismatch(
            f"{header.path} says it is version {spec.version}, but its data has another shape than this "
            f"program's version {spec.version}" + (f": {shown}" if shown else "")
            + ". The file may come from a development build; it is not opened", changes)


def read_data(path: Path | str) -> dict[str, dict[str, Any]]:
    """Every stored row as plain data, with no schema and no checks (for the migration engine).

    Parameters
    ----------
    path : Path | str
        A project file (its header is the caller's to have checked).

    Returns
    -------
    dict[str, dict[str, Any]]
        The type's stable name, then the id text, then the record's data: the dict level of ``encoding``.
    """
    with connect(Path(path)) as connection:
        out: dict[str, dict[str, Any]] = {}
        for type_name, id, text in connection.execute("SELECT type, id, fields FROM nodes"):
            out.setdefault(type_name, {})[id] = from_json(text)
        return out


# ---- writing ------------------------------------------------------------------------------------------

def _rows(graph: Graph) -> Iterator[tuple[str, str, str]]:
    """``(type, id, fields)`` for every record of a graph."""
    schema = graph.schema
    codec = codec_of(schema)
    kind_of: KindOf = graph.index.kind_of
    for cls in schema.types:
        name = schema.name_of(cls)
        for record in graph.all(cls).values():
            yield name, str(record.id), codec.encode(record, kind_of)


def _write_new(target: Path, spec: ContainerSpec, graph: Graph) -> None:
    """Write a complete project file at ``target`` (which must not exist), all or nothing."""
    with connect(target, create=True) as connection:
        connection.execute(f"PRAGMA application_id = {spec.application_id}")
        connection.execute(f"PRAGMA user_version = {spec.user_version}")
        connection.execute("BEGIN IMMEDIATE")
        try:
            for statement in _DDL:
                connection.execute(statement)
            stamp = _now()
            for key, value in (("format", str(FORMAT)), ("version", str(spec.version)),
                               ("manifest_hash", spec.manifest_hash), ("manifest", spec.manifest_text),
                               ("revision", "0"), ("created_at", stamp), ("saved_at", stamp)):
                _set_meta(connection, key, value)
            connection.executemany("INSERT INTO nodes (type, id, fields) VALUES (?, ?, ?)", _rows(graph))
            connection.execute("COMMIT")
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise


def _copy_owners(target: Path, source: Path) -> tuple[str, ...]:
    """Copy the owner tables of ``source`` into the new file ``target``, in one transaction of their own.

    Returns
    -------
    tuple[str, ...]
        The tables copied; empty when ``source`` cannot be read now (the new file then has none, and is
        otherwise complete).
    """
    with connect(target) as connection:
        try:
            connection.execute("ATTACH DATABASE ? AS source", (str(source),))
            connection.execute("BEGIN IMMEDIATE")
            try:
                copied = _copy_owner_tables(connection)
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
        except sqlite3.Error:
            return ()
        return copied


def _copy_owner_tables(connection: sqlite3.Connection) -> tuple[str, ...]:
    """Copy, by name, every table of every owner from the attached ``source`` into ``main``.

    Includes the indexes of those tables and the owners' versions. Runs inside the caller's
    transaction.
    """
    owners = [str(row[0]) for row in connection.execute("SELECT owner FROM source.graph_owners ORDER BY owner")]
    copied: list[str] = []
    for owner in owners:
        prefix = f"{owner}_"
        tables = [(str(n), str(s)) for n, s in connection.execute(
            "SELECT name, sql FROM source.sqlite_master WHERE type = 'table' ORDER BY name") if n.startswith(prefix)]
        for name, sql in tables:
            connection.execute(sql)
        for name, _ in tables:
            connection.execute(f'INSERT INTO main."{name}" SELECT * FROM source."{name}"')
            copied.append(name)
        for name, _ in tables:
            # Indexes after the data (cheaper). Triggers are not copied: an owner cannot make one, and a body
            # that reached the ledger's tables would run against the new file with no authorizer.
            for (sql,) in connection.execute(
                    "SELECT sql FROM source.sqlite_master WHERE type = 'index' AND tbl_name = ? "
                    "AND sql IS NOT NULL ORDER BY name", (name,)).fetchall():
                connection.execute(sql)
        connection.execute("INSERT OR REPLACE INTO graph_owners SELECT owner, version FROM source.graph_owners "
                           "WHERE owner = ?", (owner,))
    return tuple(copied)


@dataclass(frozen=True, slots=True)
class SavedAs:
    """The result of ``Container.save_as``.

    Attributes
    ----------
    container : Container
        The container of the new file (the old one is unchanged and still usable).
    owner_tables : tuple[str, ...]
        The owner tables copied into the new file, by their full names.
    """

    container: Container
    owner_tables: tuple[str, ...] = field(default=())


class Container:
    """An open project file: its path, the last graph saved or loaded, and the revision it had then.

    Make one with ``Container.create`` or ``Container.open``; nothing stays open between calls.

    Parameters
    ----------
    path : Path
        The file.
    spec : ContainerSpec
        What it holds.
    saved : Graph
        The graph the file holds, as far as this object knows.
    revision : int
        The revision the file had when this object last read or wrote it.
    migration : MigrationReport | None
        The report of the migration that ``Container.open`` ran to open the file, when it ran one.
    """

    def __init__(self, path: Path, spec: ContainerSpec, saved: Graph, revision: int,
                 migration: MigrationReport | None = None) -> None:
        self._path = path
        self._spec = spec
        self._saved = saved
        self._revision = revision
        self._migration = migration

    # ---- properties -------------------------------------------------------------------------------

    @property
    def path(self) -> Path:
        """The project file."""
        return self._path

    @property
    def spec(self) -> ContainerSpec:
        """What the file holds."""
        return self._spec

    @property
    def revision(self) -> int:
        """How many saves have changed the ledger (owner tables never count)."""
        return self._revision

    @property
    def migration(self) -> MigrationReport | None:
        """What the migration that opened this file did (P6), or ``None`` when the file needed none."""
        return self._migration

    @property
    def saved_graph(self) -> Graph:
        """The last graph saved or loaded."""
        return self._saved

    def is_dirty(self, graph: Graph) -> bool:
        """True unless ``graph`` is the very graph last saved (an identity test, free of cost)."""
        return graph is not self._saved

    # ---- creating and opening ---------------------------------------------------------------------

    @classmethod
    def create(cls, path: Path | str, spec: ContainerSpec, graph: Graph | None = None, *,
               overwrite: bool = False) -> Container:
        """Start a new project file; it appears whole or not at all.

        Parameters
        ----------
        path : Path | str
            Where to create it.
        spec : ContainerSpec
            What it will hold.
        graph : Graph | None
            The content; the empty graph of the schema by default.
        overwrite : bool
            Replace an existing file (never the default).

        Returns
        -------
        Container
            The container, with ``graph`` as its saved graph and revision 0.

        Raises
        ------
        ContainerError
            When the file exists and ``overwrite`` is false, or the folder does not exist.
        EncodingError
            When a record cannot be encoded; nothing is written.
        ValueError
            When ``graph`` belongs to another schema.
        """
        target = Path(path)
        content = _graph_for(spec, graph)
        _check_target(target, overwrite)
        temporary = target.with_name(target.name + ".new")
        temporary.unlink(missing_ok=True)
        try:
            _write_new(temporary, spec, content)
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)
        return cls(target, spec, content, 0)

    @classmethod
    def open(cls, path: Path | str, spec: ContainerSpec, migrations: MigrationPlan | None = None
             ) -> tuple[Container, Graph]:
        """Open a project: check the header, decode every row, and build the graph with every kernel check.

        A file of an older supported version is migrated first when a plan is given (``migrate.migrate_file``:
        a backup, then one transaction; see design 6.3), and the report is ``container.migration``.

        Parameters
        ----------
        path : Path | str
            The project file.
        spec : ContainerSpec
            What this code reads.
        migrations : MigrationPlan | None
            The supported older versions and their steps; without it a file of an older version is refused.

        Returns
        -------
        tuple[Container, Graph]
            The container and the graph it holds (also ``container.saved_graph``).

        Raises
        ------
        NotAProject
            When it is not a project file of this application.
        VersionTooNew, VersionTooOld, ManifestMismatch
            When the header says this code cannot read it as it is (see ``check_header``); with a plan, a file
            below the plan's minimum version is refused with a message that names the minimum.
        MigrationError
            When the migration failed (the file is unchanged and the message names the backup).
        ContainerError
            When SQLite's own check finds the file damaged.
        LoadRefused
            When a row cannot be decoded, or the records fail a kernel check. Every bad row is listed with its
            type, id and field, and nothing is loaded.
        """
        source = Path(path)
        header = read_header(source, spec.application_id, spec.version_offset)
        report: MigrationReport | None = None
        if migrations is not None and header.version < spec.version:
            from budgie.graph.migrate import migrate_file  # here, not at the top: migrate imports this module
            report = migrate_file(source, spec, migrations)
            header = read_header(source, spec.application_id, spec.version_offset)
        check_header(header, spec)
        with connect(source) as connection:
            # Damage outside the rows (an index, an owner's tables, a free page) would not show in reading them, and the
            # next save would build on it. It costs a few milliseconds for a file of 10 MB.
            if connection.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ContainerError(f"{source} is damaged (database check failed)")
            rows = connection.execute("SELECT type, id, fields FROM nodes").fetchall()
        with _collection_paused():
            records, problems = codec_of(spec.schema).decode_rows(rows)
            if problems:
                raise LoadRefused(source, problems=sorted(problems, key=lambda p: (p.type_name, p.id, p.field)))
            try:
                graph = Graph.load(spec.schema, records)
            except CommitRejected as error:
                raise LoadRefused(source, violations=error.violations) from error
        return cls(source, spec, graph, header.revision, report), graph

    @staticmethod
    def info(path: Path | str, spec: ContainerSpec) -> Header:
        """What a file says about itself (version, revision, dates), without loading it.

        Parameters
        ----------
        path : Path | str
            The project file.
        spec : ContainerSpec
            What this code reads (only its application id and offset are used).

        Returns
        -------
        Header
            The header; it is not checked against this code's version.
        """
        return read_header(path, spec.application_id, spec.version_offset)

    # ---- saving -----------------------------------------------------------------------------------

    def save(self, graph: Graph) -> SaveResult:
        """Write the changes since the last save, in one transaction.

        Parameters
        ----------
        graph : Graph
            The graph to keep (of this container's schema).

        Returns
        -------
        SaveResult
            Rows inserted, replaced and removed. When ``graph`` is the graph already saved, or has the same
            records, the file is not opened and the revision does not change.

        Raises
        ------
        RevisionConflict
            When the file was changed by something else since it was last read or written here.
        VersionChanged
            When another copy of the program migrated the file since it was opened.
        EncodingError
            When a changed record cannot be encoded (nothing is written).
        ContainerError
            When SQLite fails; the previous version stays intact.
        """
        content = _graph_for(self._spec, graph)
        if content is self._saved:
            return SaveResult()
        changes = content.changes_since(self._saved)
        if not changes:
            self._saved = content
            return SaveResult()
        schema = self._spec.schema
        codec = codec_of(schema)
        kind_of: KindOf = content.index.kind_of
        inserts: list[tuple[str, str, str]] = []
        updates: list[tuple[str, str, str]] = []
        deletes: list[tuple[str, str]] = []
        for cls, part in changes.parts.items():
            name = schema.name_of(cls)
            inserts.extend((name, str(id), codec.encode(record, kind_of)) for id, record in part.added.items())
            updates.extend((codec.encode(change.new, kind_of), name, str(id)) for id, change in part.changed.items())
            deletes.extend((name, str(id)) for id in part.removed)
        try:
            with connect(self._path) as connection:
                connection.execute("BEGIN IMMEDIATE")
                try:
                    self._check_unchanged(connection)
                    connection.executemany("INSERT INTO nodes (type, id, fields) VALUES (?, ?, ?)", inserts)
                    connection.executemany("UPDATE nodes SET fields = ? WHERE type = ? AND id = ?", updates)
                    connection.executemany("DELETE FROM nodes WHERE type = ? AND id = ?", deletes)
                    _set_meta(connection, "revision", str(self._revision + 1))
                    _set_meta(connection, "saved_at", _now())
                    connection.execute("COMMIT")
                except BaseException:
                    if connection.in_transaction:
                        connection.execute("ROLLBACK")
                    raise
        except sqlite3.DatabaseError as error:
            raise ContainerError(f"could not save {self._path}: {error}") from error
        self._saved = content
        self._revision += 1
        return SaveResult(len(inserts), len(updates), len(deletes))

    def _check_unchanged(self, connection: sqlite3.Connection) -> None:
        """Inside the write transaction: the version and revision are what this object last saw."""
        user_version = int(connection.execute("PRAGMA user_version").fetchone()[0])
        if user_version != self._spec.user_version:
            raise VersionChanged(f"{self._path} was migrated by another copy of the program since it was opened "
                                 f"(version {user_version - self._spec.version_offset}, expected "
                                 f"{self._spec.version}); nothing was saved")
        found = int(_meta(connection, "revision") or 0)
        if found != self._revision:
            raise RevisionConflict(f"{self._path} was changed by something else since it was opened "
                                   f"(revision {found}, expected {self._revision}); nothing was saved")

    def save_as(self, path: Path | str, graph: Graph, *, overwrite: bool = False) -> SavedAs:
        """Write ``graph`` to a new file, with this file's owner tables, and continue with that one.

        The new file is written whole to a temporary name and renamed into place, so it is the way out when this
        file changed behind the program's back or is gone. The owner tables are copied by name from this file
        when it can still be read; when it cannot, the new file starts without them.

        Parameters
        ----------
        path : Path | str
            The new file; it cannot be this file.
        graph : Graph
            What to put in it.
        overwrite : bool
            Replace an existing file.

        Returns
        -------
        SavedAs
            The container of the new file and the owner tables copied. This container is left as it was.

        Raises
        ------
        ContainerError
            When the file exists and ``overwrite`` is false, the folder does not exist, or the target is this
            file.
        """
        target = Path(path)
        content = _graph_for(self._spec, graph)
        if target.resolve() == self._path.resolve():
            raise ContainerError("save_as needs another file; use save to write this one")
        _check_target(target, overwrite)
        temporary = target.with_name(target.name + ".new")
        temporary.unlink(missing_ok=True)
        source = self._path if self._path.is_file() else None
        try:
            _write_new(temporary, self._spec, content)
            copied = () if source is None else _copy_owners(temporary, source)
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)
        return SavedAs(Container(target, self._spec, content, 0), copied)

    def backup(self, destination: Path | str) -> Path:
        """Copy the file as it is on disk (without unsaved changes), with SQLite's backup API.

        Parameters
        ----------
        destination : Path | str
            Where to write the copy; an existing file is replaced.

        Returns
        -------
        Path
            The copy.
        """
        target = Path(destination)
        target.unlink(missing_ok=True)
        backup_database(self._path, target)
        return target

    def owner(self, name: str) -> Owner:
        """The owner of tables with this name in this file (see ``Owner``)."""
        return Owner(self._path, name)


@contextmanager
def _collection_paused() -> Iterator[None]:
    """Pause the cyclic garbage collector while a file is loaded.

    Loading allocates tens of thousands of long-lived objects at once and none of them is garbage, so the
    collector would only scan them again and again (about a tenth of the time of a load). It is switched back on
    afterwards, if it was on.
    """
    was_enabled = gc.isenabled()
    gc.disable()
    try:
        yield
    finally:
        if was_enabled:
            gc.enable()


def _graph_for(spec: ContainerSpec, graph: Graph | None) -> Graph:
    """The graph to write: the empty one by default; refuse a graph of another schema."""
    if graph is None:
        return Graph.empty(spec.schema)
    if graph.schema is not spec.schema:
        raise ValueError("the graph belongs to another schema than the container's")
    return graph


def _check_target(target: Path, overwrite: bool) -> None:
    if target.exists() and not overwrite:
        raise ContainerError(f"{target} already exists")
    if not target.parent.is_dir():
        raise ContainerError(f"the folder {target.parent} does not exist")


# ---- owner tables -------------------------------------------------------------------------------------

_RESERVED_OWNERS: Final = frozenset({"graph", "nodes", "sqlite"})


def _authorizer(prefix: str, refused: list[str]) -> Callable[[int, str | None, str | None, str | None, str | None], int]:
    """A SQLite authorizer that lets a statement touch only tables that start with ``prefix``.

    It allows reading and writing the owner's tables, creating and dropping its tables and indexes, and the plain
    parts of any statement (a ``SELECT``, a function, a transaction); it refuses ``PRAGMA``, ``ATTACH``,
    ``DETACH``, and triggers and views (their bodies could reach tables the authorizer never sees), and every
    table that is not the owner's; each refusal is appended to ``refused``
    (SQLite's own error text differs from one kind of statement to the next). The catalogue (``sqlite_master``) may be read and
    written by the statements that create and drop tables; SQLite refuses a direct write to it.
    """
    plain = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_TRANSACTION, sqlite3.SQLITE_SAVEPOINT,
             sqlite3.SQLITE_RECURSIVE}
    by_table = {sqlite3.SQLITE_READ, sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_DELETE,
                sqlite3.SQLITE_CREATE_TABLE, sqlite3.SQLITE_DROP_TABLE, sqlite3.SQLITE_REINDEX}
    by_second = {sqlite3.SQLITE_CREATE_INDEX, sqlite3.SQLITE_DROP_INDEX, sqlite3.SQLITE_ALTER_TABLE}
    catalogue = {"sqlite_master", "sqlite_schema"}

    def decide(action: int, arg1: str | None, arg2: str | None, database: str | None, source: str | None) -> int:
        if action in plain:
            return sqlite3.SQLITE_OK
        refuse = sqlite3.SQLITE_DENY
        if action in by_table:
            name = arg1 or ""
            if name in catalogue:
                return sqlite3.SQLITE_OK
        elif action in by_second:
            name = arg2 or ""
        else:
            refused.append(f"action {action}")
            return refuse
        if name.startswith(prefix) and database in (None, "main"):
            return sqlite3.SQLITE_OK
        refused.append(name)
        return refuse

    return decide


class OwnerTransaction:
    """Statements run inside one transaction of an owner (see ``Owner.transaction``)."""

    def __init__(self, connection: sqlite3.Connection, refused: list[str]) -> None:
        self._connection = connection
        self._refused = refused

    def execute(self, sql: str, params: Sequence[Any] = ()) -> int:
        """Run one statement.

        Parameters
        ----------
        sql : str
            A statement on the owner's own tables.
        params : Sequence[Any]
            The values of its ``?`` placeholders.

        Returns
        -------
        int
            The number of rows changed (``-1`` for a statement that changes none).
        """
        return self._run(lambda: self._connection.execute(sql, params).rowcount)

    def executemany(self, sql: str, rows: Iterable[Sequence[Any]]) -> int:
        """Run one statement once for each row of parameters; returns the rows changed in all."""
        return self._run(lambda: self._connection.executemany(sql, rows).rowcount)

    def query(self, sql: str, params: Sequence[Any] = ()) -> list[tuple[Any, ...]]:
        """Run a ``SELECT`` and return all its rows as tuples."""
        return self._run(lambda: [tuple(row) for row in self._connection.execute(sql, params).fetchall()])

    def _run[T](self, action: Callable[[], T]) -> T:
        try:
            return action()
        except sqlite3.DatabaseError as error:
            if self._refused:  # the authorizer said no (SQLite words the error differently for each statement)
                raise OwnerError(f"an owner may use only its own tables, not {self._refused[-1]!r}") from error
            raise ContainerError(str(error)) from error


class Owner:
    """A named owner of tables in a project file (design 9): the interface's settings, for instance.

    Its tables are named ``<owner>_<table>``; the kernel never reads them, a migration never touches them, a
    write to them does not change the revision, ``Container.save_as`` copies them, and an export does not. An
    owner can use only its own tables (a SQLite authorizer enforces it). Each call opens its own connection and
    runs in one transaction: ``BEGIN IMMEDIATE`` for a write, as the ledger's saves do, and a plain one for
    ``query``, which takes no write lock and so works on a file that may only be read.

    Parameters
    ----------
    path : Path
        The project file.
    name : str
        The owner's name: lower case letters and digits, starting with a letter (so ``ui_`` tells the tables of
        ``ui`` from those of ``uix``); not ``graph``, ``nodes`` or ``sqlite``.
    """

    def __init__(self, path: Path, name: str) -> None:
        if not name or not name[0].isalpha() or not all(c.islower() or c.isdigit() for c in name) or not name.isascii():
            raise OwnerError(f"{name!r} is not an owner name: use lower case letters and digits, starting with a letter")
        if name in _RESERVED_OWNERS:
            raise OwnerError(f"{name!r} is reserved")
        self._path = path
        self.name = name
        self._prefix = f"{name}_"

    def table(self, table: str) -> str:
        """The full name of one of this owner's tables: ``Owner("ui").table("settings")`` is ``"ui_settings"``.

        Raises
        ------
        OwnerError
            When ``table`` is not lower case letters, digits and underscores, starting with a letter.
        """
        if not table or not table[0].isalpha() or not table.isascii() or not all(
                c.islower() or c.isdigit() or c == "_" for c in table):
            raise OwnerError(f"{table!r} is not a table name: use lower case letters, digits and underscores")
        return self._prefix + table

    @contextmanager
    def transaction(self, *, read_only: bool = False) -> Iterator[OwnerTransaction]:
        """Run several statements in one transaction: committed when the block ends, undone when it raises.

        Parameters
        ----------
        read_only : bool
            True for statements that only read: no write lock is asked for. Default false.

        Yields
        ------
        OwnerTransaction
            Where to run the statements.

        Raises
        ------
        OwnerError
            When a statement touches a table that is not this owner's.
        """
        with connect(self._path) as connection:
            connection.execute("BEGIN" if read_only else "BEGIN IMMEDIATE")
            refused: list[str] = []
            connection.set_authorizer(_authorizer(self._prefix, refused))
            try:
                yield OwnerTransaction(connection, refused)
            except BaseException:
                connection.set_authorizer(None)
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
            connection.set_authorizer(None)
            connection.execute("COMMIT")

    def execute(self, sql: str, params: Sequence[Any] = ()) -> int:
        """Run one statement in its own transaction (see ``OwnerTransaction.execute``)."""
        with self.transaction() as tx:
            return tx.execute(sql, params)

    def query(self, sql: str, params: Sequence[Any] = ()) -> list[tuple[Any, ...]]:
        """Run a ``SELECT`` and return its rows (see ``OwnerTransaction.query``). Nothing is written or locked."""
        with self.transaction(read_only=True) as tx:
            return tx.query(sql, params)

    def version(self) -> int | None:
        """The version of this owner's tables recorded in the file, or ``None`` when it never declared any."""
        with connect(self._path) as connection:
            row = connection.execute("SELECT version FROM graph_owners WHERE owner = ?", (self.name,)).fetchone()
        return None if row is None else int(row[0])

    def set_version(self, version: int) -> None:
        """Record the version of this owner's tables (after it has migrated them itself)."""
        with connect(self._path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("INSERT OR REPLACE INTO graph_owners (owner, version) VALUES (?, ?)",
                               (self.name, version))
            connection.execute("COMMIT")

    def ensure_tables(self, version: int, tables: Mapping[str, str]) -> int | None:
        """Create the owner's missing tables and say which version of them the file held.

        The owner migrates its own tables: when this returns a version below ``version``, it changes the tables
        in ``transaction()`` and then calls ``set_version``. The kernel never does either.

        Parameters
        ----------
        version : int
            The version of its tables that this code of the owner understands.
        tables : Mapping[str, str]
            Table name (without the owner's prefix) to the text after its name in ``CREATE TABLE``: the columns
            in parentheses, as in ``{"settings": "(key TEXT PRIMARY KEY, body TEXT NOT NULL)"}``.

        Returns
        -------
        int | None
            The version stored before the call: ``None`` for a file that had none (it is now ``version``), and
            below ``version`` when the owner has a migration to run.

        Raises
        ------
        OwnerError
            When the file's version of these tables is newer than ``version``.
        """
        stored = self.version()
        if stored is not None and stored > version:
            raise OwnerError(f"the {self.name!r} tables in {self._path} are version {stored}; this program reads "
                             f"up to version {version}")
        with self.transaction() as tx:
            for name, columns in tables.items():
                tx.execute(f"CREATE TABLE IF NOT EXISTS {self.table(name)} {columns}")
        if stored is None:
            self.set_version(version)
        return stored

