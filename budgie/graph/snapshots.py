"""Snapshots, the snapshot check (T1) and the lock of released steps (T4) (design 4.2, 6.2 and 6.5).

A **snapshot** is the generated manifest of one schema version, committed as ``v{N}.json`` in a folder (Budgie's
will be ``budgie/schema_versions``). ``write_snapshot`` is the tool that writes it; nobody edits one.

**T1** (``check_snapshots``) has two parts. (a) The manifest of the current classes must equal the newest
snapshot; when it does not, the result prints the differences and *suggests* operations (``suggest_operations``),
and never guesses a rename: a dropped and an added field of the same type are listed as a drop and an add, with a
note that a rename must be confirmed by hand. (b) For every step, the transforms of its operations applied to
snapshot N-1 must give snapshot N, so a step cannot declare one thing and do another. "Give" means: the same
hash projection, that is, everything that decides encoding and validity (§4.2). Differences that are not in the
hash (a default, an extra index, the value of an enum member, a delete-policy override) need no step; they are
listed as notes, and a snapshot that is not yet locked can simply be written again.

**T4** (``check_lock``) is the Flyway-style lock: ``write_lock`` records the SHA-256 of each released snapshot (of
its manifest text) and of each released step (``Step.fingerprint``: its operations as data, a function by its
source text). ``check_lock`` fails, with a message that says what to do, when one of them differs from what was
locked or has gone. A version that is not in the lock yet (a new one) passes.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from budgie.graph.encoding import canonical_json
from budgie.graph.manifest import (
    ChangeKind, Manifest, ManifestChange, build_manifest, diff_manifests, hash_projection, load_manifest, manifest_hash,
    manifest_text,
)
from budgie.graph.migrate import Step, step_manifest
from budgie.graph.operations import Refusal
from budgie.graph.schema import Schema

__all__ = [
    "SnapshotCheck", "check_lock", "check_snapshots", "load_snapshots", "lock_data", "snapshot_path",
    "suggest_operations", "write_lock", "write_snapshot",
]

_FILE = re.compile(r"v(\d+)\.json")


def snapshot_path(folder: Path | str, version: int) -> Path:
    """The file of a version's snapshot: ``v{version}.json`` in the folder."""
    return Path(folder) / f"v{version}.json"


def write_snapshot(folder: Path | str, schema: Schema, version: int) -> Path:
    """Write the generated manifest of a schema as the snapshot of a version (the tool of the developer workflow).

    Parameters
    ----------
    folder : Path | str
        The snapshots folder (it must exist).
    schema : Schema
        The schema of the version.
    version : int
        The version number the snapshot is for (from 1).

    Returns
    -------
    Path
        The file written. An existing file is replaced: whether it may be is the lock's (T4) to say.
    """
    target = snapshot_path(folder, version)
    target.write_text(manifest_text(build_manifest(schema, version)), encoding="ascii", newline="\n")
    return target


def load_snapshots(folder: Path | str) -> dict[int, Manifest]:
    """Every snapshot of a folder, by version.

    Parameters
    ----------
    folder : Path | str
        The snapshots folder.

    Returns
    -------
    dict[int, Manifest]
        The manifests, read from the files ``v{N}.json`` (other files are ignored).

    Raises
    ------
    ManifestError
        When a snapshot is malformed.
    """
    found: dict[int, Manifest] = {}
    for each in sorted(Path(folder).iterdir()):
        match = _FILE.fullmatch(each.name)
        if match:
            found[int(match.group(1))] = load_manifest(each.read_text(encoding="ascii"))
    return found


# ---- suggesting operations ----------------------------------------------------------------------------

def _paired(removed: dict[str, Any], added: dict[str, Any], key: Any) -> list[tuple[str, str]]:
    """Pairs ``(old, new)`` of a removed and an added entry that look the same (``key`` of both is equal)."""
    pairs = []
    for old, old_entry in sorted(removed.items()):
        for new, new_entry in sorted(added.items()):
            if key(old_entry) == key(new_entry):
                pairs.append((old, new))
    return pairs


def suggest_operations(old: Manifest, new: Manifest) -> tuple[str, ...]:
    """The operations that would take manifest ``old`` to ``new``, as text for the developer.

    Only differences that decide encoding or validity are suggested. A rename is never assumed: a removed and an
    added field (member, type) that look alike are suggested as a drop and an add, plus a line that says "a
    rename? confirm by hand".

    Parameters
    ----------
    old, new : Manifest
        The manifest before and the one wanted.

    Returns
    -------
    tuple[str, ...]
        One line each, in path order; empty when nothing needs a step.
    """
    changes = [c for c in diff_manifests(old, new) if c.affects_data]
    lines: list[str] = []
    removed_fields: dict[tuple[str, str], dict[str, Any]] = {}
    added_fields: dict[tuple[str, str], dict[str, Any]] = {}
    removed_members: dict[tuple[str, str], Any] = {}
    added_members: dict[tuple[str, str], Any] = {}
    removed_types: dict[tuple[str, str], Any] = {}
    added_types: dict[tuple[str, str], Any] = {}

    def field_key(entry: dict[str, Any]) -> str:
        return canonical_json([entry["type"], entry["optional"]])

    for change in changes:
        path = change.path
        what = ".".join(path)
        if len(path) == 2 and path[0] in ("nodes", "values", "enums"):
            part, name = path
            call = {"nodes": "type", "values": "value_type", "enums": "enum"}[part]
            if change.kind is ChangeKind.ADDED:
                lines.append(f"{what} added: add_{call}({name!r}, ...)")
                added_types[(part, name)] = change.new
            else:
                lines.append(f"{what} removed: drop_{call}({name!r})")
                removed_types[(part, name)] = change.old
        elif len(path) == 4 and path[0] in ("nodes", "values") and path[2] == "fields":
            owner, name = path[1], path[3]
            prefix = "" if path[0] == "nodes" else "value_"
            if change.kind is ChangeKind.ADDED:
                lines.append(f"{what} added: add_{prefix}field({owner!r}, {name!r}, notation, default)")
                added_fields[(owner, name)] = change.new
            else:
                lines.append(f"{what} removed: drop_{prefix}field({owner!r}, {name!r})")
                removed_fields[(owner, name)] = change.old
        elif len(path) == 5 and path[0] in ("nodes", "values") and path[2] == "fields":
            owner, name, attribute = path[1], path[3], path[4]
            prefix = "" if path[0] == "nodes" else "value_"
            if attribute == "constraints":
                lines.append(f"{what} changed: set_constraint({owner!r}, {name!r}, ...), and repair the data that "
                             f"breaks it first")
            else:
                lines.append(f"{what} changed ({change.describe().split(': ', 1)[1]}): "
                             f"convert_{prefix}field({owner!r}, {name!r}, fn, ...)")
        elif len(path) == 4 and path[0] == "enums" and path[2] == "members":
            enum, member = path[1], path[3]
            if change.kind is ChangeKind.ADDED:
                lines.append(f"{what} added: add_member({enum!r}, {member!r})")
                added_members[(enum, member)] = change.new
            else:
                lines.append(f"{what} removed: drop_member({enum!r}, {member!r}, replacement)")
                removed_members[(enum, member)] = change.old
        elif len(path) == 3 and path[0] == "nodes" and path[2] in ("identity", "namespace"):
            lines.append(f"{what} changed: rederive_ids({path[1]!r}, ...) (the ids are derived again)")
        elif len(path) == 3 and path[0] == "nodes" and path[2] in ("unique", "constraints"):
            lines.append(f"{what} changed: map_records(...) or set_constraint(...), repairing the data first")
        else:
            lines.append(f"{what}: {change.describe()} (no single operation; use map_records with a declared "
                         f"manifest change)")
    # A rename is never assumed; these lines only point out that the drop and the add above may be one.
    for owner in sorted({o for o, _ in removed_fields} | {o for o, _ in added_fields}):
        gone = {n: e for (o, n), e in removed_fields.items() if o == owner}
        came = {n: e for (o, n), e in added_fields.items() if o == owner}
        for a, b in _paired(gone, came, field_key):
            lines.append(f"possible rename in {owner}: {a!r} -> {b!r} (same type): rename_field({owner!r}, {a!r}, "
                         f"{b!r}) instead of the drop and the add above. A rename must be confirmed by hand")
    for enum in sorted({e for e, _ in removed_members} | {e for e, _ in added_members}):
        gone = {n: e for (o, n), e in removed_members.items() if o == enum}
        came = {n: e for (o, n), e in added_members.items() if o == enum}
        for a in sorted(gone):
            for b in sorted(came):
                lines.append(f"possible rename in {enum}: member {a!r} -> {b!r}: rename_member({enum!r}, {a!r}, "
                             f"{b!r}) instead of the drop and the add above. A rename must be confirmed by hand")
    for part in ("nodes", "values", "enums"):
        gone = {n: e for (p, n), e in removed_types.items() if p == part}
        came = {n: e for (p, n), e in added_types.items() if p == part}
        for a, b in _paired(gone, came, lambda entry: canonical_json(
                entry.get("fields", entry.get("members")) if isinstance(entry, dict) else entry)):
            lines.append(f"possible rename of a {part[:-1]}: {a!r} -> {b!r} (same fields): a rename must be "
                         f"confirmed by hand")
    return tuple(lines)


# ---- T1 -----------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class SnapshotCheck:
    """The result of T1.

    Attributes
    ----------
    problems : tuple[str, ...]
        What fails the check, one sentence each; empty when it passes.
    suggestions : tuple[str, ...]
        Operations that would repair a failing (a) part, from ``suggest_operations``.
    notes : tuple[str, ...]
        Differences that need no step (defaults, indexes ...); they never fail the check.
    """

    problems: tuple[str, ...]
    suggestions: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        """True when the check passes."""
        return not self.problems

    def report(self) -> str:
        """The check as text for a person: the problems, then the suggestions, then the notes."""
        parts = list(self.problems)
        if self.suggestions:
            parts.append("Suggested operations (a rename is never guessed):")
            parts.extend(f"  {line}" for line in self.suggestions)
        parts.extend(f"note: {line}" for line in self.notes)
        return "\n".join(parts)


def _hard_lines(old: Manifest, new: Manifest, limit: int = 8) -> list[str]:
    """The differences between two manifests that decide encoding or validity, as lines (at most ``limit``)."""
    lines = [c.describe() for c in diff_manifests(old, new) if c.affects_data]
    return lines[:limit] + ([f"... and {len(lines) - limit} more"] if len(lines) > limit else [])


def _soft(changes: Sequence[ManifestChange]) -> list[str]:
    return [c.describe() for c in changes if not c.affects_data and c.path != ("version",)]


def check_snapshots(steps: Sequence[Step], snapshots: Mapping[int, Manifest], schema: Schema,
                    version: int) -> SnapshotCheck:
    """T1: the current schema is the newest snapshot, and every step leads from its snapshot to the next.

    Parameters
    ----------
    steps : Sequence[Step]
        The steps of the plan (each produces its ``version``).
    snapshots : Mapping[int, Manifest]
        The committed snapshots by version.
    schema : Schema
        The current schema.
    version : int
        The version number of the current schema.

    Returns
    -------
    SnapshotCheck
        Problems (empty when it passes), suggested operations for the (a) part and notes.
    """
    problems: list[str] = []
    suggestions: tuple[str, ...] = ()
    notes: list[str] = []
    current = build_manifest(schema, version)
    newest = snapshots.get(version)
    if newest is None:
        earlier = [v for v in snapshots if v < version]
        problems.append(f"the current schema is version {version} and there is no snapshot of it; write one with "
                        f"write_snapshot (and a step from version {version - 1})")
        if earlier:
            base = snapshots[max(earlier)]
            problems.extend(f"  {line}" for line in _hard_lines(base, current))
            suggestions = suggest_operations(base, current)
    elif manifest_hash(newest) != manifest_hash(current):
        problems.append(f"the classes no longer match the snapshot of version {version}; a schema change needs a "
                        f"migration step (a new version) and a new snapshot:")
        problems.extend(f"  {line}" for line in _hard_lines(newest, current))
        suggestions = suggest_operations(newest, current)
    elif manifest_text(newest) != manifest_text(current):
        notes.extend(f"the snapshot of version {version} differs from the classes in what the hash does not "
                     f"cover: {line} (write the snapshot again if it is not locked yet)"
                     for line in _soft(diff_manifests(newest, current)))
    for number in sorted(snapshots):
        if number > min(snapshots):
            step = next((s for s in steps if s.version == number), None)
            if step is None:
                problems.append(f"there is no step to version {number}")
                continue
            try:
                made = step_manifest(snapshots[number - 1], step)
            except Refusal as error:
                problems.append(f"the step to version {number} cannot be applied to snapshot {number - 1}: {error}")
                continue
            if hash_projection(made) != hash_projection(snapshots[number]):
                problems.append(f"the step to version {number} does not lead from snapshot {number - 1} to "
                                f"snapshot {number}; its transforms give a different manifest:")
                problems.extend(f"  {line}" for line in _hard_lines(made, snapshots[number]))
    return SnapshotCheck(tuple(problems), suggestions, tuple(notes))


# ---- T4 -----------------------------------------------------------------------------------------------

def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def lock_data(snapshots: Mapping[int, Manifest], steps: Sequence[Step]) -> dict[str, dict[str, str]]:
    """The checksums of the given snapshots and steps, as the lock file holds them.

    Parameters
    ----------
    snapshots : Mapping[int, Manifest]
        The snapshots to lock, by version.
    steps : Sequence[Step]
        The steps to lock.

    Returns
    -------
    dict[str, dict[str, str]]
        ``{"snapshots": {"1": sha256 of the manifest text}, "steps": {"2": step fingerprint}}``.
    """
    return {"snapshots": {str(v): _sha(manifest_text(m)) for v, m in sorted(snapshots.items())},
            "steps": {str(s.version): s.fingerprint() for s in sorted(steps, key=lambda s: s.version)}}


def write_lock(path: Path | str, snapshots: Mapping[int, Manifest], steps: Sequence[Step]) -> None:
    """Approve the lock: record the checksums of every snapshot and step given (a deliberate act of a release).

    Parameters
    ----------
    path : Path | str
        The lock file.
    snapshots : Mapping[int, Manifest]
        The snapshots now released.
    steps : Sequence[Step]
        The steps now released.
    """
    Path(path).write_text(json.dumps(lock_data(snapshots, steps), indent=2, sort_keys=True) + "\n",
                          encoding="ascii", newline="\n")


def check_lock(path: Path | str, snapshots: Mapping[int, Manifest], steps: Sequence[Step]) -> tuple[str, ...]:
    """T4: no locked snapshot or step has been edited or removed.

    Parameters
    ----------
    path : Path | str
        The lock file written by ``write_lock``.
    snapshots : Mapping[int, Manifest]
        The snapshots now in the repository.
    steps : Sequence[Step]
        The steps now in the repository.

    Returns
    -------
    tuple[str, ...]
        One sentence for each locked item that differs or is missing; empty when the lock holds. Versions that
        are not in the lock (new ones) are not checked.
    """
    locked = json.loads(Path(path).read_text(encoding="ascii"))
    now = lock_data(snapshots, steps)
    problems: list[str] = []
    advice = ("A released snapshot or step must never change, because it decides what old files become. If the "
              "change is deliberate, approve it with write_lock.")
    for kind, label in (("snapshots", "snapshot"), ("steps", "step")):
        for version, checksum in sorted(locked[kind].items(), key=lambda item: int(item[0])):
            found = now[kind].get(version)
            if found is None:
                problems.append(f"the locked {label} of version {version} is missing. {advice}")
            elif found != checksum:
                problems.append(f"the locked {label} of version {version} was edited after it was locked. {advice}")
    return tuple(problems)
