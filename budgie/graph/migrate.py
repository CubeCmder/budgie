"""The migration engine and its safety mechanisms (design 6).

A *plan* (``MigrationPlan``) holds the committed **snapshot** (manifest) of every supported version and the
**steps** between them. A step (``Step``) is an ordered list of the operations of ``operations`` from version N-1
to N, plain data plus small pure functions over dicts; **a step module imports no schema or domain code** (it
imports only this module), and carries a frozen copy of any domain logic it needs.

``migrate_data`` runs a plan over a whole graph as data. ``migrate_file`` runs it over a project file, in place, in
one SQLite transaction after a backup (``Container.open(path, spec, migrations=plan)`` calls it).

Every mechanism of design 6.2 prevents a failure that no other mechanism catches. **In the test suite**
(``snapshots`` and the tests under ``tests/graph``):

T1  Snapshot check. Catches a schema change with no migration step (the manifest of the current classes is not
    the newest snapshot) and a step whose declared manifest transforms do not give the next snapshot, including
    for a type that holds no record in any test. Nothing else sees a transform that is wrong for a type with no
    data, or a class edited with no step.
T2  Generated migration tests (Hypothesis, from the manifest of each version alone). Catch a step that fails or
    corrupts on data a golden file does not hold, and a step that is not deterministic.
T3  Golden files. Catch a step that is valid but wrong in meaning (a value moved to the wrong field), which
    every structural check accepts.
T4  Locks. Catch an edit to a released step or snapshot, which changes what old files become and which no other
    test sees (the edited step and snapshot are still consistent with each other).

**While a file is migrated** (the same code runs in ``migrate_data``):

P1  Header check. Catches a file from a newer program, a file below the minimum version, and a file whose
    stored manifest hash is not the hash of the snapshot of its claimed version (a file that does not have the
    shape of its version), before the file is touched.
P2  One validator at every boundary (``datacheck.validate_data``). Catches corrupt or unexpected input (against
    snapshot N, strictly) and a step whose output does not fit the next version (against snapshot N+1,
    constraints, ids and references included). The error names the type, record and field.
P3  Accounting. Catches a record that vanishes, or appears, without a named operation (``drop_type``,
    ``delete_where``, a declared ``map_records``), checked after every operation. P2 cannot see it: a graph
    without the record is valid.
P4  Commit check. Catches what only the classes of the current version know: a record that its
    ``__post_init__`` refuses, a reference cycle, a rule of the schema (``Graph.load`` of the final data).
P5  Read-back. Catches an encoding or write error between memory and disk: the rows just written are read
    again and compared, as text and as decoded records, with what was meant to be written.
P6  Report. Catches a repair or a loss the user never hears of: the steps run, the records changed, the values
    dropped, the records removed with reasons and the ids derived again are stored in ``graph_meta`` and
    returned, so a table of an owner (the interface) can map or drop ids.

Failures raise ``MigrationError``, whose ``mechanism`` says which mechanism caught it (``"P1"`` to ``"P5"``,
``"refused"`` when an operation declines the data (a member that is still used, two ids that would meet),
``"crashed"`` when an operation raises). A file migration that fails leaves the file exactly as it was and
names the backup in the message.
"""
from __future__ import annotations

import copy
import hashlib
import sqlite3
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from budgie.graph.container import (
    ContainerError, ContainerSpec, Header, ManifestMismatch, VersionTooOld, _meta, _now, _set_meta,
    backup_database, backup_path, check_header, connect, read_header,
)
from budgie.graph.datacheck import Data, validate_data
from budgie.graph.encoding import (
    FORMAT, DataProblem, EncodingError, KindOf, canonical_json, codec_of, from_json,
)
from budgie.graph.errors import CommitRejected
from budgie.graph.graph import Graph
from budgie.graph.manifest import Manifest, diff_manifests, manifest_hash, validate_manifest
from budgie.graph.operations import (
    AddEnum, AddField, AddMember, AddType, AddValueField, AddValueType, Context, ConvertField, ConvertValueField,
    DeleteWhere, DropEnum, DropField, DropMember, DropType, DropValueField, DropValueType, MapRecords,
    Operation, RederiveIds, Refusal, RenameEnum, RenameField, RenameMember, RenameType, RenameValueField,
    RenameValueType, SetConstraint, Tally, apply_transforms, fingerprint_data,
)
from budgie.graph.schema import Schema

__all__ = [
    "AddEnum", "AddField", "AddMember", "AddType", "AddValueField", "AddValueType", "ConvertField",
    "ConvertValueField", "DeleteWhere", "DropEnum", "DropField", "DropMember", "DropType", "DropValueField",
    "DropValueType", "MapRecords", "MigrationError", "MigrationPlan", "MigrationReport", "MigrationResult",
    "Operation", "OperationReport", "RederiveIds", "RemovedRecord", "RenameEnum", "RenameField", "RenameMember",
    "RenameType", "RenameValueField", "RenameValueType", "SetConstraint", "Step", "StepReport", "graph_from_data",
    "last_migration_report", "migrate_data", "migrate_file", "step_manifest",
]

#: The ``graph_meta`` key under which the report of the last migration is stored (P6).
REPORT_KEY = "migration_report"


# ---- errors -------------------------------------------------------------------------------------------

class MigrationError(ContainerError):
    """A migration was refused or failed. Nothing was changed; when a file was involved the message names the backup.

    Parameters
    ----------
    message : str
        What went wrong.
    mechanism : str
        Which mechanism caught it: ``"P1"`` to ``"P5"``, ``"refused"`` (an operation declined this data) or
        ``"crashed"`` (an operation raised).
    from_version, to_version : int | None
        The step in progress, when there was one.
    operation : str | None
        The operation in progress (its ``describe()``), when there was one.
    problems : Sequence[str]
        Every problem found, one sentence each (the message shows the first few).
    backup : Path | None
        The backup taken before a file migration began.
    """

    def __init__(self, message: str, mechanism: str, *, from_version: int | None = None,
                 to_version: int | None = None, operation: str | None = None,
                 problems: Sequence[str] = (), backup: Path | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.mechanism = mechanism
        self.from_version = from_version
        self.to_version = to_version
        self.operation = operation
        self.problems = tuple(problems)
        self.backup = backup

    def named_backup(self, backup: Path) -> MigrationError:
        """The same error with the backup named in the message (the file is unchanged, the backup is a copy)."""
        return MigrationError(
            f"{self.message}. The file was not changed; a backup of it is at {backup}", self.mechanism,
            from_version=self.from_version, to_version=self.to_version, operation=self.operation,
            problems=self.problems, backup=backup)


def _listed(problems: Sequence[str], shown: int = 5) -> str:
    """The first few problems as one text, with the count of the rest."""
    more = len(problems) - shown
    return "; ".join(problems[:shown]) + (f" (and {more} more)" if more > 0 else "")


# ---- steps and plans ----------------------------------------------------------------------------------

@dataclass(frozen=True)
class Step:
    """A migration step: the operations that lead from version ``version - 1`` to ``version``.

    Attributes
    ----------
    version : int
        The version the step produces.
    operations : tuple[Operation, ...]
        The operations, in order.
    description : str
        A sentence for the report.
    """

    version: int
    operations: tuple[Operation, ...]
    description: str = ""

    @property
    def from_version(self) -> int:
        """The version the step starts from."""
        return self.version - 1

    def fingerprint(self) -> str:
        """The checksum that the lock (T4) keeps: SHA-256 of the operations as plain data, functions by source."""
        text = canonical_json({"version": self.version, "operations": fingerprint_data(self.operations)})
        return hashlib.sha256(text.encode("ascii")).hexdigest()


def step_manifest(manifest: Manifest, step: Step) -> Manifest:
    """The manifest a step leads to, by the transforms of its operations (the manifest side of a step; T1).

    Parameters
    ----------
    manifest : Manifest
        The manifest of version ``step.from_version``; never changed.
    step : Step
        The step.

    Returns
    -------
    Manifest
        The result, with ``version`` set to ``step.version``.

    Raises
    ------
    Refusal
        When an operation cannot take the manifest.
    """
    out = apply_transforms(manifest, step.operations)
    return {**out, "version": step.version}


class MigrationPlan:
    """The supported versions: a snapshot of each and the steps between them.

    Parameters
    ----------
    steps : Sequence[Step]
        One step for each version above the minimum, in any order.
    snapshots : Mapping[int, Manifest]
        The committed manifest of every version from the minimum to the newest.
    minimum_version : int | None
        The oldest version that is migrated; the lowest snapshot by default.
    minimum_release : str
        Which release still opens older files (named in the refusal of a file below the minimum).

    Raises
    ------
    ValueError
        When a snapshot is malformed or has another version than its key, a version has no snapshot or no
        step, or a step is for a version that is out of range.
    """

    def __init__(self, steps: Sequence[Step], snapshots: Mapping[int, Manifest], *,
                 minimum_version: int | None = None, minimum_release: str = "") -> None:
        if not snapshots:
            raise ValueError("a plan needs at least one snapshot")
        self.snapshots: dict[int, Manifest] = dict(snapshots)
        self.minimum: int = min(self.snapshots) if minimum_version is None else minimum_version
        self.latest: int = max(self.snapshots)
        self.minimum_release = minimum_release
        for version, manifest in self.snapshots.items():
            validate_manifest(manifest)
            if manifest["version"] != version:
                raise ValueError(f"the snapshot of version {version} says it is version {manifest['version']}")
        wanted = list(range(self.minimum, self.latest + 1))
        if sorted(v for v in self.snapshots if v >= self.minimum) != wanted:
            raise ValueError(f"the snapshots must cover every version from {self.minimum} to {self.latest}")
        self.steps: dict[int, Step] = {}
        for each in steps:
            if each.version in self.steps:
                raise ValueError(f"two steps lead to version {each.version}")
            self.steps[each.version] = each
        if sorted(self.steps) != wanted[1:]:
            raise ValueError(f"there must be exactly one step for each version from {self.minimum + 1} to "
                             f"{self.latest}, found {sorted(self.steps)}")

    def snapshot(self, version: int) -> Manifest:
        """The manifest of a supported version."""
        return self.snapshots[version]

    def chain(self, start: int, end: int | None = None) -> tuple[Step, ...]:
        """The steps that lead from ``start`` to ``end`` (the newest version by default)."""
        stop = self.latest if end is None else end
        return tuple(self.steps[v] for v in range(start + 1, stop + 1))


# ---- the report (P6) ----------------------------------------------------------------------------------

@dataclass(frozen=True)
class RemovedRecord:
    """A record a migration removed: its type, its id (as it was when removed) and the reason."""

    type: str
    id: str
    reason: str


@dataclass(frozen=True)
class OperationReport:
    """What one operation did: its description, the records it changed by type, how many it removed, the values
    it lost by ``"type.field"`` and the ids it derived again by type (id before, id after)."""

    description: str
    changed: dict[str, int] = field(default_factory=dict)
    removed: int = 0
    values_lost: dict[str, int] = field(default_factory=dict)
    rederived: dict[str, dict[str, str]] = field(default_factory=dict)


@dataclass(frozen=True)
class StepReport:
    """What one step did: the counts of records by type before and after, each operation and every removal."""

    from_version: int
    to_version: int
    description: str
    counts_before: dict[str, int]
    counts_after: dict[str, int]
    operations: tuple[OperationReport, ...]
    removals: tuple[RemovedRecord, ...]


@dataclass(frozen=True)
class MigrationReport:
    """What a migration did, to show to the person and to hand to the owners of tables (P6).

    Attributes
    ----------
    from_version, to_version : int
        The versions the file went from and to.
    steps : tuple[StepReport, ...]
        One report for each step run.
    backup : str | None
        The backup of the file made before a file migration (``None`` for a migration of data in memory).
    """

    from_version: int
    to_version: int
    steps: tuple[StepReport, ...]
    backup: str | None = None

    def rederived_ids(self) -> dict[str, str]:
        """Every id that changed over the whole migration: the id the file had, and the id it has now.

        Returns
        -------
        dict[str, str]
            Old id text to new id text, the steps and operations composed in order (an id derived again twice
            appears once, from its first form to its last). Ids that did not change are not listed.
        """
        origin: dict[str, str] = {}  # current id -> the id the file had
        for step in self.steps:
            for operation in step.operations:
                for mapping in operation.rederived.values():
                    for old, new in mapping.items():
                        origin[new] = origin.pop(old, old)
        return {first: current for current, first in origin.items() if first != current}

    def removed(self) -> tuple[RemovedRecord, ...]:
        """Every record removed, in order, with the reason (the id is the one it had when it was removed)."""
        return tuple(r for step in self.steps for r in step.removals)

    def values_lost(self) -> dict[str, int]:
        """The values thrown away by ``drop_field`` operations, by ``"type.field"``, added up."""
        total: dict[str, int] = {}
        for step in self.steps:
            for operation in step.operations:
                for name, count in operation.values_lost.items():
                    total[name] = total.get(name, 0) + count
        return total

    @property
    def lost_anything(self) -> bool:
        """True when a record was removed or a value dropped (the interface shows the report then)."""
        return bool(self.removed() or self.values_lost())

    def to_data(self) -> dict[str, Any]:
        """The report as JSON-ready data (what ``graph_meta`` stores)."""
        return {
            "from_version": self.from_version, "to_version": self.to_version, "backup": self.backup,
            "steps": [{
                "from_version": s.from_version, "to_version": s.to_version, "description": s.description,
                "counts_before": s.counts_before, "counts_after": s.counts_after,
                "operations": [{"description": o.description, "changed": o.changed, "removed": o.removed,
                                "values_lost": o.values_lost, "rederived": o.rederived} for o in s.operations],
                "removals": [[r.type, r.id, r.reason] for r in s.removals],
            } for s in self.steps],
        }

    @classmethod
    def from_data(cls, data: Mapping[str, Any]) -> MigrationReport:
        """Read a report back from ``to_data``'s output."""
        steps = tuple(StepReport(
            s["from_version"], s["to_version"], s["description"], dict(s["counts_before"]),
            dict(s["counts_after"]),
            tuple(OperationReport(o["description"], dict(o["changed"]), o["removed"], dict(o["values_lost"]),
                                  {k: dict(v) for k, v in o["rederived"].items()}) for o in s["operations"]),
            tuple(RemovedRecord(*r) for r in s["removals"])) for s in data["steps"])
        return cls(data["from_version"], data["to_version"], steps, data["backup"])


@dataclass(frozen=True)
class MigrationResult:
    """The outcome of ``migrate_data``: the data of the newest version, the report and, when asked, the graph."""

    data: Data
    report: MigrationReport
    graph: Graph | None = None


# ---- running steps ------------------------------------------------------------------------------------

def _ids(data: Data) -> dict[str, set[str]]:
    """The ids of every type that has records."""
    return {name: set(records) for name, records in data.items() if records}


def _account(before: dict[str, set[str]], tally: Tally, data: Data, step: Step, operation: Operation) -> None:
    """P3: the ids that are left are exactly the ids that the operation's declared facts predict.

    Raises
    ------
    MigrationError
        ``"P3"``, naming the operation and the records that vanished or appeared with no operation to name.
    """
    expected = {name: set(ids) for name, ids in before.items()}
    for old, new in tally.moved_types.items():
        if old in expected:
            expected[new] = expected.pop(old)
    for name, mapping in tally.rederived.items():
        if name in expected:
            expected[name] = {mapping.get(each, each) for each in expected[name]}
    for name, id, _reason in tally.removed:
        expected.get(name, set()).discard(id)
    for name, id in tally.added:
        expected.setdefault(name, set()).add(id)
    expected = {name: ids for name, ids in expected.items() if ids}
    actual = _ids(data)
    if actual == expected:
        return
    problems = []
    for name in sorted(expected.keys() | actual.keys()):
        for id in sorted(expected.get(name, set()) - actual.get(name, set())):
            problems.append(f"{name} {id} disappeared and no operation declared it")
        for id in sorted(actual.get(name, set()) - expected.get(name, set())):
            problems.append(f"{name} {id} appeared and no operation declared it")
    raise MigrationError(
        f"step {step.from_version} -> {step.version}, {operation.describe()}: the records do not add up: "
        f"{_listed(problems)}", "P3", from_version=step.from_version, to_version=step.version,
        operation=operation.describe(), problems=problems)


def _problem_texts(problems: Iterable[DataProblem]) -> list[str]:
    return [p.message for p in problems]


def _validate(manifest: Manifest, data: Data, where: str, mechanism: str, step: Step | None) -> None:
    """P2: the data is valid for this snapshot, or ``MigrationError`` with every problem."""
    problems = _problem_texts(validate_data(manifest, data))
    if problems:
        raise MigrationError(f"{where} is not valid: {_listed(problems)}", mechanism,
                             from_version=None if step is None else step.from_version,
                             to_version=None if step is None else step.version, problems=problems)


def _run_step(plan: MigrationPlan, data: Data, step: Step) -> StepReport:
    """Run one step over the data in place, with P3 after each operation and P2 against the next snapshot."""
    manifest = plan.snapshot(step.from_version)
    counts_before = {name: len(records) for name, records in sorted(data.items()) if records}
    reports: list[OperationReport] = []
    removals: list[RemovedRecord] = []
    for operation in step.operations:
        label = f"step {step.from_version} -> {step.version}, {operation.describe()}"
        known = _ids(data)
        try:
            after = apply_transforms(manifest, [operation])
            context = Context(data, manifest, after)
            operation.apply(context)
        except Refusal as error:
            raise MigrationError(f"{label}: refused: {error}", "refused", from_version=step.from_version,
                                 to_version=step.version, operation=operation.describe(),
                                 problems=[str(error)]) from None
        except MigrationError:
            raise
        except Exception as error:  # a step that raises is a named failure, never a crash of the caller
            raise MigrationError(f"{label}: the operation raised {type(error).__name__}: {error}", "crashed",
                                 from_version=step.from_version, to_version=step.version,
                                 operation=operation.describe(), problems=[str(error)]) from error
        _account(known, context.tally, data, step, operation)
        tally = context.tally
        reports.append(OperationReport(operation.describe(), dict(tally.changed), len(tally.removed),
                                       dict(tally.values_lost),
                                       {k: dict(v) for k, v in tally.rederived.items()}))
        removals.extend(RemovedRecord(*each) for each in tally.removed)
        manifest = after
    for name in [n for n, records in data.items() if not records]:
        del data[name]  # a type with no record is the same as a type with no entry
    _validate(plan.snapshot(step.version), data, f"the data after step {step.from_version} -> {step.version}",
              "P2", step)
    counts_after = {name: len(records) for name, records in sorted(data.items()) if records}
    return StepReport(step.from_version, step.version, step.description, counts_before, counts_after,
                      tuple(reports), tuple(removals))


def graph_from_data(schema: Schema, data: Data) -> Graph:
    """P4: the graph of the current schema that holds exactly this data, built with every kernel check.

    Parameters
    ----------
    schema : Schema
        The current schema.
    data : dict[str, dict[str, dict[str, Any]]]
        The data of the current version.

    Returns
    -------
    Graph
        The loaded graph.

    Raises
    ------
    MigrationError
        ``"P4"`` when a record cannot be decoded (its own ``__post_init__`` refuses it, for example) or the
        records fail a check of the commit (references, identity, constraints, uniqueness, cycles, rules).
    """
    codec = codec_of(schema)
    records = []
    problems: list[str] = []
    for type_name in sorted(data):
        for id in sorted(data[type_name]):
            try:
                records.append(codec.decode_fields(type_name, id, data[type_name][id]))
            except EncodingError as error:
                problems.append(error.problem.message)
    if problems:
        raise MigrationError(f"the migrated data is refused by the current version: {_listed(problems)}", "P4",
                             problems=problems)
    try:
        return Graph.load(schema, records)
    except CommitRejected as error:
        texts = [v.message for v in error.violations]
        raise MigrationError(f"the migrated data fails the checks of the current version: {_listed(texts)}",
                             "P4", problems=texts) from error


def migrate_data(plan: MigrationPlan, data: Data, from_version: int, *, to_version: int | None = None,
                 schema: Schema | None = None, copy_data: bool = True) -> MigrationResult:
    """Run the steps of a plan over a whole graph given as data.

    Parameters
    ----------
    plan : MigrationPlan
        The supported versions and their steps.
    data : dict[str, dict[str, dict[str, Any]]]
        The graph of version ``from_version`` as data (``container.read_data``'s shape).
    from_version : int
        The version of the data.
    to_version : int | None
        Where to stop; the newest version by default.
    schema : Schema | None
        The current schema; when given (and ``to_version`` is the newest version), the result is loaded
        through ``Graph.load`` (P4) and returned in ``MigrationResult.graph``.
    copy_data : bool
        Copy ``data`` first, so the caller's data is never changed (the default). A caller that owns the data
        passes ``False`` to save the copy.

    Returns
    -------
    MigrationResult
        The data of the target version, the report and the graph.

    Raises
    ------
    MigrationError
        P2 when the input or the data after a step is not valid for its snapshot; P3 when records do not add
        up; P4 when the final data fails the current version; ``"refused"`` or ``"crashed"`` when an operation
        declines the data or raises. ``ValueError`` when ``from_version`` is not a supported version.
    """
    target = plan.latest if to_version is None else to_version
    if not plan.minimum <= from_version <= target <= plan.latest:
        raise ValueError(f"cannot migrate from version {from_version} to {target}: the plan supports "
                         f"{plan.minimum} to {plan.latest}")
    work = copy.deepcopy(data) if copy_data else data
    _validate(plan.snapshot(from_version), work, f"the data of version {from_version}", "P2", None)
    reports = tuple(_run_step(plan, work, step) for step in plan.chain(from_version, target))
    graph = graph_from_data(schema, work) if schema is not None and target == plan.latest else None
    return MigrationResult(work, MigrationReport(from_version, target, reports), graph)


# ---- migrating a file ---------------------------------------------------------------------------------

def _check_migratable(header: Header, spec: ContainerSpec, plan: MigrationPlan) -> bool:
    """P1: the file is one this plan can migrate. Returns False when the file needs no migration.

    Raises
    ------
    VersionTooNew
        The file is from a newer program.
    VersionTooOld
        The file is below the oldest supported version; the message names it (and the release that opens it).
    ManifestMismatch
        The hash in the file is not the hash of the snapshot of its version, or the program's own manifest is not
        the newest snapshot (a development build).
    ValueError
        The plan does not end at the program's version.
    """
    try:
        check_header(header, spec)
        return False
    except VersionTooOld:
        pass
    if plan.latest != spec.version:
        raise ValueError(f"the plan ends at version {plan.latest}, but this program is version {spec.version}")
    if header.version < plan.minimum:
        opens = f" Release {plan.minimum_release} still opens it." if plan.minimum_release else ""
        raise VersionTooOld(
            f"{header.path} is version {header.version}, older than the oldest version this program migrates "
            f"(version {plan.minimum}); it cannot be opened.{opens}", header.version, spec.version)
    snapshot = plan.snapshot(header.version)
    if manifest_hash(snapshot) != header.manifest_hash:
        changes: tuple[str, ...] = ()
        if header.manifest is not None:
            changes = tuple(c.describe() for c in diff_manifests(header.manifest, snapshot) if c.affects_data)
        raise ManifestMismatch(
            f"{header.path} says it is version {header.version}, but its data has another shape than version "
            f"{header.version} (its manifest hash is not that of the snapshot)"
            + (f": {_listed(changes, 3)}" if changes else "") + "; it is not migrated", changes)
    if manifest_hash(plan.snapshot(spec.version)) != spec.manifest_hash:
        raise ManifestMismatch(f"this program's own schema is not the committed snapshot of version "
                               f"{spec.version}; run the snapshot check and write the snapshot")
    return True


def _rows_to_data(rows: Iterable[tuple[str, str, str]]) -> Data:
    """The data of stored rows; a row whose text is not JSON is a P2 failure."""
    data: Data = {}
    bad: list[str] = []
    for type_name, id, text in rows:
        try:
            data.setdefault(type_name, {})[id] = from_json(text)
        except ValueError as error:
            bad.append(f"{type_name} {id}: the stored text is not JSON ({error})")
    if bad:
        raise MigrationError(f"the file holds rows that cannot be read: {_listed(bad)}", "P2", problems=bad)
    return data


def _insert_rows(connection: sqlite3.Connection, rows: list[tuple[str, str, str]]) -> None:
    """Replace the content of ``nodes`` by ``rows`` (a single place, so a test can break the write on purpose)."""
    connection.execute("DELETE FROM nodes")
    connection.executemany("INSERT INTO nodes (type, id, fields) VALUES (?, ?, ?)", rows)


def _read_back(connection: sqlite3.Connection, spec: ContainerSpec, graph: Graph,
               rows: list[tuple[str, str, str]]) -> None:
    """P5: the rows in the file are the rows meant, and they decode to the migrated graph.

    Raises
    ------
    MigrationError
        ``"P5"`` naming the rows that differ (text) or the records that decode to something else.
    """
    found = connection.execute("SELECT type, id, fields FROM nodes").fetchall()
    meant = {(t, i): text for t, i, text in rows}
    stored = {(t, i): text for t, i, text in found}
    problems = [f"{t} {i} was not written" for t, i in sorted(meant.keys() - stored.keys())]
    problems += [f"{t} {i} was written but was not meant" for t, i in sorted(stored.keys() - meant.keys())]
    problems += [f"{t} {i} reads back as other text" for (t, i) in sorted(meant.keys() & stored.keys())
                 if meant[(t, i)] != stored[(t, i)]]
    if not problems:
        records, bad = codec_of(spec.schema).decode_rows(found)
        problems = [p.message for p in bad]
        by_type: dict[type, dict[Any, Any]] = {}
        for record in records:
            by_type.setdefault(type(record), {})[record.id] = record
        for cls in spec.schema.types:
            if by_type.get(cls, {}) != dict(graph.all(cls)):
                problems.append(f"the {spec.schema.name_of(cls)} records read back differ from the migrated ones")
    if problems:
        raise MigrationError(f"what was written is not what was meant: {_listed(problems)}", "P5",
                             problems=problems)


def migrate_file(path: Path | str, spec: ContainerSpec, plan: MigrationPlan) -> MigrationReport | None:
    """Migrate a project file in place to the version of ``spec``: back up, then one transaction (design 6.3).

    The file is backed up with SQLite's backup API (``name.vN.bak``); then, in one ``BEGIN IMMEDIATE``
    transaction, every step runs in memory (P2 and P3 at each boundary), the result is loaded by the current
    schema (P4), written in place, read back (P5) and the version, manifest, hash, revision and report (P6) are
    written, and the transaction commits. On any error the transaction is rolled back: the file is exactly as it
    was, and the error names the backup. Owner tables are never touched. The revision rises by one.

    Parameters
    ----------
    path : Path | str
        The project file.
    spec : ContainerSpec
        What this program reads (its schema, version and manifest).
    plan : MigrationPlan
        The supported versions and steps; it must end at ``spec.version``.

    Returns
    -------
    MigrationReport | None
        The report (also stored in ``graph_meta``), or ``None`` when the file is already at ``spec.version``.

    Raises
    ------
    VersionTooNew, VersionTooOld, ManifestMismatch
        P1: the header cannot be migrated (before anything is touched); too old names the minimum version.
    MigrationError
        Any later failure, with its ``mechanism``; the message names the backup.
    """
    source = Path(path)
    header = read_header(source, spec.application_id, spec.version_offset)
    if not _check_migratable(header, spec, plan):
        return None
    backup = backup_path(source, header.version)
    try:
        backup_database(source, backup)
    except (sqlite3.Error, OSError) as error:
        raise MigrationError(f"{source} could not be backed up, so it was not migrated: {error}",
                             "P1") from error
    try:
        return _migrate_in_place(source, spec, plan, header, backup)
    except MigrationError as error:
        raise error.named_backup(backup) from error
    except Exception as error:
        raise MigrationError(f"the migration of {source} failed ({type(error).__name__}: {error}). The file was "
                             f"not changed; a backup of it is at {backup}", "crashed", backup=backup) from error


def _migrate_in_place(source: Path, spec: ContainerSpec, plan: MigrationPlan, header: Header,
                      backup: Path) -> MigrationReport:
    """The transaction of ``migrate_file``: everything or nothing."""
    with connect(source) as connection:
        connection.execute("BEGIN IMMEDIATE")
        try:
            user_version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            revision = int(_meta(connection, "revision") or 0)
            if user_version != header.version + spec.version_offset or revision != header.revision:
                raise MigrationError(f"{source} was changed by another copy of the program while it was being "
                                     f"prepared for migration", "P1")
            rows = connection.execute("SELECT type, id, fields FROM nodes").fetchall()
            result = migrate_data(plan, _rows_to_data(rows), header.version, schema=spec.schema, copy_data=False)
            graph = result.graph
            assert graph is not None  # the target is the newest version, so P4 ran
            codec = codec_of(spec.schema)
            kind_of: KindOf = graph.index.kind_of
            names = {cls: spec.schema.name_of(cls) for cls in spec.schema.types}
            written = [(names[cls], str(record.id), codec.encode(record, kind_of))
                       for cls in spec.schema.types for record in graph.all(cls).values()]
            _insert_rows(connection, written)
            _read_back(connection, spec, graph, written)
            report = MigrationReport(header.version, spec.version, result.report.steps, str(backup))
            for key, value in (("version", str(spec.version)), ("format", str(FORMAT)),
                               ("manifest_hash", spec.manifest_hash), ("manifest", spec.manifest_text),
                               ("revision", str(header.revision + 1)), ("saved_at", _now()),
                               (REPORT_KEY, canonical_json(report.to_data()))):
                _set_meta(connection, key, value)
            connection.execute(f"PRAGMA user_version = {spec.user_version}")
            connection.execute("COMMIT")
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
    return report


def last_migration_report(path: Path | str) -> MigrationReport | None:
    """The report of the last migration of a file, or ``None`` when it was never migrated.

    Parameters
    ----------
    path : Path | str
        The project file.

    Returns
    -------
    MigrationReport | None
        The stored report (P6), so an owner of tables can map or drop ids after the file was opened.
    """
    with connect(Path(path)) as connection:
        text = _meta(connection, REPORT_KEY)
    return None if text is None else MigrationReport.from_data(from_json(text))
