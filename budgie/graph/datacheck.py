"""Checking and reading data from a manifest alone: the one validator of the migration engine (design 6.2, P2).

Everything here works on the *data level* of ``encoding`` (``{type name: {id text: fields}}``) and on a manifest
loaded from a snapshot, with none of the Python classes of that version. ``validate_data`` is the one validator
that runs at every boundary of a migration: against snapshot N when a file is read, and against snapshot N+1 after
each step. It runs, for every record:

* the *shape* (``manifest.check_data``: a missing or unknown field, a value of the wrong type, an unknown tag or
  member);
* the *vocabulary constraints* of the manifest (``positive``, ``range``, ``ordered_before``, ``exactly_one_of``
  ...), which ``check_data`` leaves out, on the values of node fields and of the value types inside them;
* the *derived id* of a type with ``identity``: the id must be the one that the identity fields give;
* the *references*: every id points at a record of a kind the field may hold;
* the *unique keys* (with the named normalizers) and the uniqueness of ids over all types.

It does not look for reference cycles nor run a schema's own rules or a class's ``__post_init__``; those need the
classes of the version and are the final commit check's (P4, ``Graph.load`` of the current schema).

``derived_id`` is the same derivation as ``identity.derive_id_reference``, written over data and a manifest (the
tests compare the two on every record of a graph). The migration operations use it to derive ids again.
"""
from __future__ import annotations

import json
from collections.abc import Mapping
from types import SimpleNamespace
from typing import Any, Final
from uuid import UUID, uuid5

from budgie.graph.constraints import ClassConstraint, FieldConstraint, constraint_from_data
from budgie.graph.encoding import (
    TAG, DataProblem, canonical_json, decode_scalar, describe_problem, join_path,
)
from budgie.graph.manifest import Manifest, check_data, scalar_kind
from budgie.graph.normalizers import NORMALIZERS

__all__ = ["Data", "derived_id", "validate_data"]

#: A whole graph as data: type name, then the id text, then the record's fields.
type Data = dict[str, dict[str, dict[str, Any]]]

#: Where a problem that belongs to no field is reported.
_RECORD: Final = ""


# ---- derived ids over data ----------------------------------------------------------------------------

def _identity_element(manifest: Manifest, entry: dict[str, Any], value: Any) -> Any:
    """One element of the canonical identity array, from a field's data value (see ``identity``)."""
    if value is None:
        return None
    note = entry["type"]
    if scalar_kind(note) == "str":
        return value
    what = note["type"] if isinstance(note, dict) else ""
    if what == "enum":
        return [manifest["enums"][note["name"]]["namespace"], value]
    if what == "ref":
        if len(note["to"]) + len(note["enums"]) == 1:
            return [manifest["nodes"][note["to"][0]]["namespace"], value]
        if "kind" in value:
            return [manifest["nodes"][value["kind"]]["namespace"], value["id"]]
        return [manifest["enums"][value["enum"]]["namespace"], value["member"]]
    raise ValueError(f"field {entry['name']!r} cannot be part of an identity (only references, enums and text can)")


def derived_id(manifest: Manifest, type_name: str, fields: Mapping[str, Any]) -> str:
    """The id a record of a type with ``identity`` must have, computed from its data.

    Parameters
    ----------
    manifest : Manifest
        A manifest that has the type, the namespaces of the types and enums its identity names, and the
        identity.
    type_name : str
        The stable name of a node type whose ``identity`` is not empty.
    fields : Mapping[str, Any]
        The record's data (at least its identity fields; each must be valid for its notation).

    Returns
    -------
    str
        ``uuid5(namespace of the type, canonical identity)`` as canonical text, the same as the kernel's
        ``derive_id_reference`` gives for the record.

    Raises
    ------
    ValueError
        When the type has no identity, or an identity field is of a notation an identity cannot hold, or the
        text is not valid Unicode.
    KeyError
        When a field or a namespace the identity needs is missing (the data is not valid for the manifest).
    """
    node = manifest["nodes"][type_name]
    if not node["identity"]:
        raise ValueError(f"{type_name} has no identity; its id is random")
    entries = {e["name"]: e for e in node["fields"]}
    elements = [_identity_element(manifest, entries[name], fields[name]) for name in node["identity"]]
    text = json.dumps(elements, separators=(",", ":"), ensure_ascii=False)
    try:
        text.encode("utf-8")
    except UnicodeEncodeError as error:
        raise ValueError(f"{type_name}: identity text is not valid Unicode") from error
    return str(uuid5(UUID(node["namespace"]), text))


# ---- the validator ------------------------------------------------------------------------------------

class _FieldPlan:
    """What the validator needs to know about one declared field, worked out once per manifest."""

    __slots__ = ("name", "note", "kind", "constraints", "checked")

    def __init__(self, entry: dict[str, Any], failures: list[str]) -> None:
        self.name: str = entry["name"]
        self.note: Any = entry["type"]
        self.kind: str | None = scalar_kind(self.note)
        built: list[FieldConstraint] = []
        for data in entry["constraints"]:
            try:
                made = constraint_from_data(data)
            except (ValueError, KeyError) as error:
                failures.append(f"field {self.name!r}: {error}")
                continue
            if isinstance(made, FieldConstraint):
                built.append(made)
        self.constraints: tuple[FieldConstraint, ...] = tuple(built)
        #: A field the validator must look into: a scalar with constraints, or anything that holds records.
        self.checked: bool = bool(built) or self.kind is None


class _TypePlan:
    """The plan of one node or value type: its fields, class constraints, identity and unique keys."""

    __slots__ = ("name", "fields", "class_checks", "identity", "unique", "needs_owner")

    def __init__(self, name: str, entry: dict[str, Any], failures: list[str]) -> None:
        self.name = name
        self.fields = tuple(_FieldPlan(e, failures) for e in entry["fields"])
        checks: list[ClassConstraint] = []
        for data in entry.get("constraints", []):
            try:
                made = constraint_from_data(data)
            except (ValueError, KeyError) as error:
                failures.append(f"class {name}: {error}")
                continue
            if isinstance(made, ClassConstraint):
                checks.append(made)
        self.class_checks = tuple(checks)
        self.identity: tuple[str, ...] = tuple(entry.get("identity", ()))
        self.unique: tuple[tuple[tuple[str, Any], ...], ...] = tuple(
            tuple((part["field"], NORMALIZERS[part["normalizer"]].apply if part["normalizer"] else None)
                  for part in key)
            for key in entry.get("unique", ()))
        self.needs_owner = bool(checks) or any(f.constraints for f in self.fields)


class _Validator:
    """One run of ``validate_data``: collects every problem of the data."""

    def __init__(self, manifest: Manifest, data: Data) -> None:
        self.manifest = manifest
        self.data = data
        self.problems: list[DataProblem] = []
        self.failures: list[str] = []
        self.nodes = {name: _TypePlan(name, entry, self.failures) for name, entry in manifest["nodes"].items()}
        self.values = {name: _TypePlan(name, entry, self.failures) for name, entry in manifest["values"].items()}
        #: ``(type, id, path, target type, target id)`` of every reference met, resolved at the end.
        self.refs: list[tuple[str, str, str, str, str]] = []
        self.type_name = ""
        self.id = ""

    def add(self, kind: str, path: str, detail: str) -> None:
        self.problems.append(describe_problem(kind, self.type_name, self.id, path, detail))

    # ---- one record -------------------------------------------------------------------------------

    def record(self, type_name: str, id: str, fields: dict[str, Any]) -> bool:
        """Check one record; return True when its shape is sound (the later checks need a sound shape)."""
        found = check_data(self.manifest, type_name, id, fields)
        if found:
            self.problems.extend(found)
            return False
        self.type_name, self.id = type_name, id
        plan = self.nodes[type_name]
        self.object(plan, fields, _RECORD)
        if plan.identity:
            try:
                expected = derived_id(self.manifest, type_name, fields)
            except ValueError as error:
                self.add("identity", _RECORD, str(error))
            else:
                if expected != id:
                    self.add("identity", _RECORD, f"the id of a record with an identity must be {expected}")
        return True

    def object(self, plan: _TypePlan, obj: dict[str, Any], path: str) -> None:
        """Check the constraints of one record or value object, and look inside its fields."""
        owner: SimpleNamespace | None = None
        if plan.needs_owner:
            owner = SimpleNamespace(**{f.name: self.python(f, obj[f.name]) for f in plan.fields})
        for field in plan.fields:
            if not field.checked:
                continue
            value = obj[field.name]
            if value is None:
                continue
            where = join_path(path, field.name)
            for constraint in field.constraints:
                message = constraint.failure(self.python(field, value), owner)
                if message is not None:
                    self.add("constraint", where, f"{constraint.name}: {message}")
            if field.kind is None:
                self.descend(field.note, value, where)
        if owner is not None:
            for check in plan.class_checks:
                message = check.failure(owner)
                if message is not None:
                    self.add("constraint", path, f"{check.name}: {message}")

    @staticmethod
    def python(field: _FieldPlan, value: Any) -> Any:
        """A field's value as the constraint wants it: decoded for a scalar, as it is for the rest."""
        if value is None or field.kind is None:
            return value
        return decode_scalar(field.kind, value)

    def descend(self, note: Any, value: Any, path: str) -> None:
        """Look inside a value that is not a plain scalar: records, unions, collections and references."""
        what = note["type"]
        if what == "record":
            self.object(self.values[note["name"]], value, path)
        elif what == "union":
            self.object(self.values[value[TAG]], value, path)
        elif what == "ref":
            self.reference(note, value, path)
        elif what in ("array", "set"):
            items = note["items"]
            if scalar_kind(items) is None and items["type"] != "enum":
                for position, item in enumerate(value):
                    self.descend(items, item, f"{path}[{position}]")

    def reference(self, note: dict[str, Any], value: Any, path: str) -> None:
        """Note the node a reference names, to be resolved when every record is known."""
        if len(note["to"]) + len(note["enums"]) == 1:
            self.refs.append((self.type_name, self.id, path, note["to"][0], value))
        elif "kind" in value:
            self.refs.append((self.type_name, self.id, path, value["kind"], value["id"]))


def _unique_values(plan: _TypePlan, fields: dict[str, Any]) -> list[str]:
    """The text of each unique key of a record: its parts, normalized, in a form that compares as the key does."""
    out: list[str] = []
    for key in plan.unique:
        parts = []
        for name, normalize in key:
            value = fields[name]
            parts.append(normalize(value) if normalize is not None and isinstance(value, str) else value)
        out.append(canonical_json(parts))
    return out


def validate_data(manifest: Manifest, data: Data) -> tuple[DataProblem, ...]:
    """Check a whole graph's data against a manifest, with none of the classes (P2).

    Parameters
    ----------
    manifest : Manifest
        A loaded or built manifest: the version the data is supposed to be in.
    data : dict[str, dict[str, dict[str, Any]]]
        The graph as data: the stable name of a type, the id text, the record's fields.

    Returns
    -------
    tuple[DataProblem, ...]
        Every problem found, record by record in the order of (type name, id), then the problems that need the
        whole graph (a dangling or mis-typed reference, a repeated unique key, an id used in two types). Empty
        when the data is valid. The ``kind`` of a problem is one of those of ``DataProblem`` or ``"constraint"``,
        ``"identity"``, ``"dangling"``, ``"wrong_kind"``, ``"unique"``, ``"id_collision"`` or
        ``"unknown_constraint"`` (the manifest names a constraint this code does not have).
    """
    run = _Validator(manifest, data)
    for failure in run.failures:
        run.problems.append(describe_problem("unknown_constraint", "?", "", "", failure))
    owners: dict[str, str] = {}
    seen_keys: dict[tuple[str, int, str], str] = {}
    for type_name in sorted(data):
        records = data[type_name]
        if type_name not in run.nodes:
            run.problems.extend(check_data(manifest, type_name, next(iter(records), ""), {}))
            continue
        plan = run.nodes[type_name]
        for id in sorted(records):
            fields = records[id]
            if not run.record(type_name, id, fields):
                continue
            earlier = owners.setdefault(id, type_name)
            if earlier != type_name:
                run.type_name, run.id = type_name, id
                run.add("id_collision", _RECORD, f"the id is also used by a {earlier}")
            for position, text in enumerate(_unique_values(plan, fields)):
                held = seen_keys.setdefault((type_name, position, text), id)
                if held != id:
                    run.type_name, run.id = type_name, id
                    names = ", ".join(name for name, _ in plan.unique[position])
                    run.add("unique", names, f"the same {names} as {held}")
    for type_name, id, path, target, target_id in run.refs:
        if target_id in data.get(target, ()):
            continue
        run.type_name, run.id = type_name, id
        actual = owners.get(target_id)
        if actual is None:
            run.add("dangling", path, f"points at {target_id}, which does not exist")
        else:
            run.add("wrong_kind", path, f"points at {target_id}, a {actual}, where a {target} is expected")
    return tuple(run.problems)

