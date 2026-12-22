"""The closed set of migration operations (design 6.1), each with its data change and its manifest transform.

A *step* is an ordered list of these operations, from version N-1 to N. An operation works on **generic data**
(``{type name: {id text: fields}}``, the dict level of ``encoding``), never on classes, and it transforms the
**manifest** as well as the data, the way Django's operations carry a ``state_forwards`` beside the database
change. The manifest *between* two operations is what the knock-on effects read: ``rederive_ids`` reads the
identity of a type that only version N has, "every field of this enum" includes a field added earlier in the
same step. T1 (``snapshots``) proves that the transforms of a step turn snapshot N-1 into snapshot N.

Each operation is a frozen dataclass of plain data and, for the few that take one, a small pure function over
dicts (``convert_field``, ``map_records``, ``delete_where``). Its parts are:

``describe()``
    One line for the report and for error messages.
``transform(manifest)``
    The manifest after the operation (a new ``dict``; the argument is never changed). Raises ``Refusal`` when
    the manifest cannot take the change (dropping a type that is still referenced).
``apply(context)``
    The change of the data, in place, and the facts that the engine checks and reports (``Tally``): what it
    changed, removed, lost, re-derived or moved. The engine's accounting (P3) does not trust the operation:
    it compares the ids that are left with the ids the declared facts predict.

Knock-on effects that the kernel applies for the author: a renamed field is renamed in the identity, unique
keys, indexes and constraints of its type; a renamed type is renamed in every union reference of the data; a
renamed enum member is renamed in every field of that enum and in union references to a member, and the ids
that have the member in their identity are derived again, and so are the ids of the records that point at them
(``rederive_ids`` is transitive: every reference to a changed id is rewritten, in single, union, optional and
collection fields, and every type whose identity includes such a reference is derived again).

Operations beyond the table of the design: ``AddValueType``, ``DropValueType``, ``AddEnum`` and ``DropEnum``
(a new field needs somewhere to put a new value type or enum), and ``RederiveIds`` may carry the new identity
or namespace of the type, because nothing else changes an identity.
"""
from __future__ import annotations

import copy
import dataclasses
import inspect
import textwrap
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, cast

from budgie.graph.datacheck import Data, derived_id
from budgie.graph.encoding import TAG, canonical_json
from budgie.graph.manifest import Manifest, ManifestError, scalar_kind, validate_manifest

__all__ = [
    "AddEnum", "AddField", "AddMember", "AddType", "AddValueField", "AddValueType", "Context", "ConvertField",
    "ConvertValueField", "DeleteWhere", "DropEnum", "DropField", "DropMember", "DropType", "DropValueField",
    "DropValueType", "MapRecords", "Operation", "Refusal", "RederiveIds", "RenameEnum", "RenameField",
    "RenameMember", "RenameType", "RenameValueField", "RenameValueType", "SetConstraint", "Tally",
    "apply_transforms", "fingerprint_data",
]


class Refusal(Exception):
    """An operation declines the manifest or the data it was given (the engine reports it as a named refusal)."""


@dataclass
class Tally:
    """What one operation did, as facts for the report and for the accounting of the engine (P3).

    Attributes
    ----------
    changed : dict[str, int]
        Records changed, by the stable name of their type.
    removed : list[tuple[str, str, str]]
        ``(type, id, reason)`` of each record the operation removed.
    added : list[tuple[str, str]]
        ``(type, id)`` of each record it created (only ``map_records`` may).
    values_lost : dict[str, int]
        ``"type.field"`` to the number of non-default values a ``drop_field`` threw away.
    rederived : dict[str, dict[str, str]]
        Per type, the id before and the id after, for each record whose id changed.
    moved_types : dict[str, str]
        A renamed type: its old name and its new one.
    free_types : set[str]
        Types whose set of ids the operation may change as it declares (``map_records``).
    """

    changed: dict[str, int] = field(default_factory=dict)
    removed: list[tuple[str, str, str]] = field(default_factory=list)
    added: list[tuple[str, str]] = field(default_factory=list)
    values_lost: dict[str, int] = field(default_factory=dict)
    rederived: dict[str, dict[str, str]] = field(default_factory=dict)
    moved_types: dict[str, str] = field(default_factory=dict)
    free_types: set[str] = field(default_factory=set)

    def count(self, type_name: str, number: int = 1) -> None:
        """Note that ``number`` records of a type changed."""
        if number:
            self.changed[type_name] = self.changed.get(type_name, 0) + number


@dataclass
class Context:
    """What an operation sees when it changes data.

    Attributes
    ----------
    data : Data
        The whole graph as data; the operation changes it in place.
    before, after : Manifest
        The manifest before the operation and the one its ``transform`` made.
    tally : Tally
        Where the operation notes what it did.
    """

    data: Data
    before: Manifest
    after: Manifest
    tally: Tally = field(default_factory=Tally)


# ---- manifest helpers ---------------------------------------------------------------------------------

#: The three kinds of named thing a manifest holds.
_PARTS: Final = ("nodes", "values", "enums")


def _owner(manifest: Manifest, name: str) -> dict[str, Any]:
    """The node type or value type called ``name`` (a node first), or a refusal."""
    for part in ("nodes", "values"):
        if name in manifest[part]:
            found: dict[str, Any] = manifest[part][name]
            return found
    raise Refusal(f"the manifest has no type called {name!r}")


def _node(manifest: Manifest, name: str) -> dict[str, Any]:
    if name not in manifest["nodes"]:
        raise Refusal(f"the manifest has no node type called {name!r}")
    found: dict[str, Any] = manifest["nodes"][name]
    return found


def _value(manifest: Manifest, name: str) -> dict[str, Any]:
    if name not in manifest["values"]:
        raise Refusal(f"the manifest has no value type called {name!r}")
    found: dict[str, Any] = manifest["values"][name]
    return found


def _enum(manifest: Manifest, name: str) -> dict[str, Any]:
    if name not in manifest["enums"]:
        raise Refusal(f"the manifest has no enum called {name!r}")
    found: dict[str, Any] = manifest["enums"][name]
    return found


def _entry(owner: dict[str, Any], name: str, where: str) -> dict[str, Any]:
    """The field entry called ``name`` of a node or value type, or a refusal."""
    for each in owner["fields"]:
        if each["name"] == name:
            found: dict[str, Any] = each
            return found
    raise Refusal(f"{where} has no field called {name!r}")


def _taken(manifest: Manifest, name: str) -> bool:
    """True when a node, value type or enum already has this name (the names share one space)."""
    return any(name in manifest[part] for part in _PARTS)


def _checked(manifest: Manifest) -> Manifest:
    """The manifest, once its structure is known to hold together; a failure is a refusal."""
    try:
        return validate_manifest(manifest)
    except ManifestError as error:
        raise Refusal(f"the manifest would be malformed: {error}") from None


def _map_note(note: Any, change: Callable[[Any], Any]) -> Any:
    """``change`` applied to a notation with collections looked through (it sees the item notations)."""
    if isinstance(note, dict) and note.get("type") in ("array", "set"):
        return {**note, "items": _map_note(note["items"], change)}
    return change(note)


def _map_notes(manifest: Manifest, change: Callable[[Any], Any]) -> None:
    """Replace every field notation of the manifest (nodes and values) by ``change`` of it, in place."""
    for part in ("nodes", "values"):
        for owner in manifest[part].values():
            for entry in owner["fields"]:
                entry["type"] = _map_note(entry["type"], change)


def _mentions(note: Any, kind: str, name: str) -> bool:
    """True when a notation names the node (``"node"``), value type (``"value"``) or enum (``"enum"``)."""
    if not isinstance(note, dict):
        return False
    what = note.get("type")
    if what in ("array", "set"):
        return _mentions(note["items"], kind, name)
    return ((kind == "node" and what == "ref" and name in note["to"])
            or (kind == "enum" and what == "enum" and note["name"] == name)
            or (kind == "enum" and what == "ref" and name in note["enums"])
            or (kind == "value" and what == "record" and note["name"] == name)
            or (kind == "value" and what == "union" and name in note["of"]))


def _uses(manifest: Manifest, kind: str, name: str) -> list[str]:
    """Where a node, value type or enum is used by a field notation: ``"part.owner.field"`` for each use."""
    return [f"{part}.{owner_name}.{entry['name']}"
            for part in ("nodes", "values") for owner_name, owner in sorted(manifest[part].items())
            for entry in owner["fields"] if _mentions(entry["type"], kind, name)]


def _rename_in_fields(owner: dict[str, Any], old: str, new: str) -> None:
    """Rename a field in what names it inside its own type: identity, keys, indexes and constraints."""
    if "identity" in owner:
        owner["identity"] = [new if each == old else each for each in owner["identity"]]
    for key in owner.get("unique", []):
        for part in key:
            if part["field"] == old:
                part["field"] = new
    if "indexes" in owner:
        owner["indexes"] = [new if each == old else each for each in owner["indexes"]]
    for check in owner.get("constraints", []):
        fields = check.get("params", {}).get("fields")
        if fields is not None:
            check["params"]["fields"] = [new if each == old else each for each in fields]
    for entry in owner["fields"]:
        for check in entry["constraints"]:
            if check.get("params", {}).get("other") == old:
                check["params"]["other"] = new


def _check_owner_independent(owner: dict[str, Any], name: str, what: str) -> None:
    """Refuse to take a field away while its own type still depends on it."""
    if name in owner.get("identity", []) or any(
            part["field"] == name for key in owner.get("unique", []) for part in key) \
            or name in owner.get("indexes", []):
        raise Refusal(f"{what} is part of the identity, a unique key or an index; change those first")
    for check in owner.get("constraints", []):
        if name in check.get("params", {}).get("fields", []):
            raise Refusal(f"{what} is named by the constraint {check['name']!r}; change that first")
    for entry in owner["fields"]:
        for check in entry["constraints"]:
            if check.get("params", {}).get("other") == name:
                raise Refusal(f"{what} is named by the constraint {check['name']!r} of {entry['name']!r}")


def _new_entry(name: str, notation: Any, optional: bool, constraints: Sequence[Mapping[str, Any]],
               default: Any) -> dict[str, Any]:
    """A field entry for a manifest, with its default (the default is a hint of the manifest, not part of its hash)."""
    return {"name": name, "type": copy.deepcopy(notation), "optional": optional,
            "constraints": [copy.deepcopy(dict(c)) for c in constraints], "has_default": True,
            "default": copy.deepcopy(default)}


def _default_of(entry: dict[str, Any]) -> tuple[bool, Any]:
    """``(known, value)``: the default of a field when the manifest records one."""
    if entry.get("has_default") and "default" in entry:
        return True, entry["default"]
    return False, None


# ---- the walker that follows a notation through data -------------------------------------------------

class _Rewriter:
    """Follows every field notation through the data and lets a subclass change what it meets.

    A subclass names what interests it (``values``, ``enum_interest``, ``ref_interest``) so the walk skips the
    fields that cannot hold it, and overrides ``enum``, ``ref`` or ``record``. A set is sorted again, and a
    repeated item collapsed, after its items changed (a set is stored sorted by the text of its items).
    """

    def __init__(self, manifest: Manifest, tally: Tally) -> None:
        self.manifest = manifest
        self.tally = tally
        self.type_name = ""
        self.id = ""
        self.field = ""
        self.touched = False
        self._wanted: set[str] | None = None
        self._interest: frozenset[str] = frozenset()

    # ---- what a subclass says ---------------------------------------------------------------------

    def values_of_interest(self) -> set[str]:
        """Value types whose objects the subclass wants to see."""
        return set()

    def enum_interest(self, name: str) -> bool:
        """True when a field of this enum matters."""
        return False

    def ref_interest(self, note: dict[str, Any]) -> bool:
        """True when a reference field of this notation matters."""
        return False

    def enum(self, name: str, value: str) -> str:
        """The new value of an enum field (a member name)."""
        return value

    def ref(self, note: dict[str, Any], value: Any) -> Any:
        """The new value of a reference field (an id text, or an object for a union reference)."""
        return value

    def record(self, name: str, obj: dict[str, Any]) -> None:
        """Change a value object in place (called for the value types of interest, after its fields)."""

    # ---- reach ------------------------------------------------------------------------------------

    def _reaches(self, note: Any, wanted: set[str]) -> bool:
        if not isinstance(note, dict):
            return False
        what = note.get("type")
        if what == "enum":
            return self.enum_interest(note["name"])
        if what == "ref":
            return self.ref_interest(note)
        if what == "record":
            return note["name"] in wanted
        if what == "union":
            return any(each in wanted for each in note["of"])
        if what in ("array", "set"):
            return self._reaches(note["items"], wanted)
        return False

    def reaches(self, note: Any) -> bool:
        """True when a value of this notation can hold something of interest (also through value types)."""
        if self._wanted is None:
            wanted = set(self.values_of_interest())
            self._interest = frozenset(wanted)
            grown = True
            while grown:
                grown = False
                for name, value in self.manifest["values"].items():
                    if name not in wanted and any(self._reaches(e["type"], wanted) for e in value["fields"]):
                        wanted.add(name)
                        grown = True
            self._wanted = wanted
        return self._reaches(note, self._wanted)

    # ---- the walk ---------------------------------------------------------------------------------

    def visit(self, note: Any, value: Any) -> Any:
        """The value after the change, for a value of this notation."""
        if value is None or not isinstance(note, dict):
            return value
        what = note.get("type")
        if what == "enum":
            new = self.enum(note["name"], value) if self.enum_interest(note["name"]) else value
            self.touched |= new != value
            return new
        if what == "ref":
            if not self.ref_interest(note):
                return value
            new = self.ref(note, value)
            self.touched |= new != value
            return new
        if what == "record":
            self.object(note["name"], value)
            return value
        if what == "union":
            self.object(value[TAG], value)
            return value
        if what in ("array", "set"):
            items = [self.visit(note["items"], item) for item in value]
            if what == "set":
                items = sorted({canonical_json(i): i for i in items}.values(), key=canonical_json)
                self.touched |= len(items) != len(value)
            return items
        return value

    def object(self, name: str, obj: dict[str, Any]) -> None:
        """Walk the fields of one value object, then give it to ``record``."""
        for entry in self.manifest["values"][name]["fields"]:
            if entry["name"] in obj and self.reaches(entry["type"]):
                obj[entry["name"]] = self.visit(entry["type"], obj[entry["name"]])
        if name in self._interest:
            self.record(name, obj)

    def run(self, data: Data) -> None:
        """Walk every record of every node type; count the records that changed in the tally."""
        for type_name in sorted(self.manifest["nodes"]):
            fields = [e for e in self.manifest["nodes"][type_name]["fields"] if self.reaches(e["type"])]
            if not fields:
                continue
            self.type_name = type_name
            count = 0
            for id, record in data.get(type_name, {}).items():
                self.id = id
                self.touched = False
                for entry in fields:
                    self.field = entry["name"]
                    record[entry["name"]] = self.visit(entry["type"], record[entry["name"]])
                count += self.touched
            self.tally.count(type_name, count)


class _Collect(_Rewriter):
    """A walker for the value-type operations: calls ``each(obj)`` on every object of one value type."""

    def __init__(self, manifest: Manifest, tally: Tally, value_type: str, each: Callable[[dict[str, Any]], bool]) -> None:
        super().__init__(manifest, tally)
        self.value_type = value_type
        self.each = each

    def values_of_interest(self) -> set[str]:
        return {self.value_type}

    def record(self, name: str, obj: dict[str, Any]) -> None:
        if name == self.value_type:
            self.touched |= self.each(obj)


class _EnumWalk(_Rewriter):
    """Changes the members of one enum wherever they are stored: enum fields and union references."""

    def __init__(self, manifest: Manifest, tally: Tally, enum: str, change: Callable[[str, str], str]) -> None:
        super().__init__(manifest, tally)
        self.target = enum
        self.change = change

    def enum_interest(self, name: str) -> bool:
        return name == self.target

    def ref_interest(self, note: dict[str, Any]) -> bool:
        return self.target in note["enums"]

    def enum(self, name: str, value: str) -> str:
        return self.change(value, f"{self.type_name} {self.id}.{self.field}")

    def ref(self, note: dict[str, Any], value: Any) -> Any:
        if isinstance(value, dict) and value.get("enum") == self.target:
            return {"enum": self.target, "member": self.change(
                value["member"], f"{self.type_name} {self.id}.{self.field}")}
        return value


class _RefWalk(_Rewriter):
    """Rewrites the ids that point at one node type, or the kind names of union references to it."""

    def __init__(self, manifest: Manifest, tally: Tally, target: str, change_id: Callable[[str], str],
                 change_kind: Callable[[str], str] | None = None) -> None:
        super().__init__(manifest, tally)
        self.target = target
        self.change_id = change_id
        self.change_kind = change_kind

    def ref_interest(self, note: dict[str, Any]) -> bool:
        return self.target in note["to"]

    def ref(self, note: dict[str, Any], value: Any) -> Any:
        if len(note["to"]) + len(note["enums"]) == 1:
            return self.change_id(value)
        if isinstance(value, dict) and value.get("kind") == self.target:
            kind = self.change_kind(self.target) if self.change_kind else self.target
            return {"kind": kind, "id": self.change_id(value["id"])}
        return value


# ---- derived ids ---------------------------------------------------------------------------------------

def _identity_targets(manifest: Manifest, type_name: str) -> set[str]:
    """The node types that the identity fields of a type point at."""
    node = manifest["nodes"][type_name]
    found: set[str] = set()
    for entry in node["fields"]:
        if entry["name"] in node["identity"] and isinstance(entry["type"], dict) and entry["type"]["type"] == "ref":
            found.update(entry["type"]["to"])
    return found


def _rederive(context: Context, seeds: Iterable[str]) -> None:
    """Derive the ids of the seed types again, and of every type that points at a changed id in its identity.

    A reference to a changed id is rewritten everywhere before the types that depend on it are derived, and a
    type is derived only when none of the types it depends on is still waiting, so every id is derived from
    final ids. Two records that come to the same id refuse the step (nothing is merged silently).
    """
    manifest = context.after
    nodes = manifest["nodes"]
    pending = {name for name in seeds if name in nodes and nodes[name]["identity"]}
    while pending:
        ready = sorted(name for name in pending if not (_identity_targets(manifest, name) & (pending - {name})))
        if not ready:
            raise Refusal(f"the identities of {', '.join(sorted(pending))} depend on each other")
        name = ready[0]
        pending.discard(name)
        records = context.data.get(name, {})
        fresh: dict[str, dict[str, Any]] = {}
        sources: dict[str, str] = {}
        mapping: dict[str, str] = {}
        for old, fields in records.items():
            try:
                new = derived_id(manifest, name, fields)
            except (ValueError, KeyError) as error:
                raise Refusal(f"cannot derive the id of {name} {old}: {error}") from None
            if new in fresh:
                other = sources[new]
                raise Refusal(f"{name} {old} and {name} {other} would have the same id {new} (the identity of "
                              f"one of them is the same as the other's); repair or remove one first")
            fresh[new] = fields
            sources[new] = old
            if new != old:
                mapping[old] = new
        if not mapping:
            continue
        context.data[name] = fresh
        # The tally keeps the id the record had when the operation began, so a type derived twice still reads
        # "before -> after" for the whole operation.
        merged = context.tally.rederived.setdefault(name, {})
        origin = {current: first for first, current in merged.items()}
        for old, new in mapping.items():
            merged[origin.get(old, old)] = new
        context.tally.count(name, len(mapping))
        _RefWalk(manifest, context.tally, name, lambda text: mapping.get(text, text)).run(context.data)
        pending.update(other for other, node in nodes.items()
                       if node["identity"] and name in _identity_targets(manifest, other))


def _identity_users(manifest: Manifest, enum: str) -> list[str]:
    """The node types with an identity that can hold a member of the enum."""
    users = []
    for name, node in manifest["nodes"].items():
        for entry in node["fields"]:
            note = entry["type"]
            if entry["name"] in node["identity"] and isinstance(note, dict) and (
                    note["type"] == "enum" and note["name"] == enum or note["type"] == "ref" and enum in note["enums"]):
                users.append(name)
                break
    return sorted(users)


# ---- the operation classes ----------------------------------------------------------------------------

class Operation(ABC):
    """One step of a migration: a change of the data with its change of the manifest (see the module docstring)."""

    @abstractmethod
    def describe(self) -> str:
        """One line that says what the operation does, for the report and for error messages."""

    @abstractmethod
    def transform(self, manifest: Manifest) -> Manifest:
        """The manifest after the operation.

        Parameters
        ----------
        manifest : Manifest
            The manifest before it; never changed.

        Returns
        -------
        Manifest
            A new manifest (the caller validates its structure).

        Raises
        ------
        Refusal
            When the manifest cannot take the change.
        """

    @abstractmethod
    def apply(self, context: Context) -> None:
        """Change the data in place and note the facts in ``context.tally``.

        Parameters
        ----------
        context : Context
            The data, the manifests before and after, and the tally.

        Raises
        ------
        Refusal
            When this data cannot take the change (a member still in use, two ids that would meet).
        """

    def fingerprint_data(self) -> dict[str, Any]:
        """The operation as plain data for the lock (T4): its class and fields; a function by its source."""
        return {"operation": type(self).__name__,
                **{f.name: _plain(getattr(self, f.name)) for f in dataclasses.fields(cast(Any, self))}}


def _plain(value: Any) -> Any:
    """Data for a fingerprint: a function becomes its source text, a tuple a list, a mapping a sorted dict.

    A function is locked by its source, so a step's functions must be defined at the top of a module: a value a
    closure captured is not in its source and an edit of it would not be seen.
    """
    if callable(value) and not isinstance(value, type):
        try:
            return {"source": textwrap.dedent(inspect.getsource(value)).strip()}
        except (OSError, TypeError):
            return {"function": getattr(value, "__qualname__", repr(value))}
    if isinstance(value, Mapping):
        return {str(k): _plain(v) for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))}
    if isinstance(value, list | tuple | set | frozenset):
        items = [_plain(each) for each in value]
        return sorted(items, key=canonical_json) if isinstance(value, set | frozenset) else items
    if value is None or isinstance(value, str | int | float | bool):
        return value
    return repr(value)


def fingerprint_data(operations: Iterable[Operation]) -> list[dict[str, Any]]:
    """The plain data of a list of operations, which the lock hashes (T4)."""
    return [each.fingerprint_data() for each in operations]


def apply_transforms(manifest: Manifest, operations: Iterable[Operation]) -> Manifest:
    """The manifest after a list of operations (the manifest side of a step, T1).

    Parameters
    ----------
    manifest : Manifest
        The manifest at the start; never changed.
    operations : Iterable[Operation]
        The operations, in order; each sees the manifest the one before made.

    Returns
    -------
    Manifest
        The manifest at the end (its ``version`` is the caller's to set).

    Raises
    ------
    Refusal
        When an operation cannot take the manifest, or its result is malformed.
    """
    current = manifest
    for each in operations:
        current = _checked(each.transform(current))
    return current


# -- node types and fields --

@dataclass(frozen=True)
class AddType(Operation):
    """A new, empty node type; ``definition`` is its manifest entry (namespace, identity, unique, indexes, ...)."""

    name: str
    definition: Mapping[str, Any]

    def describe(self) -> str:
        return f"add the type {self.name}"

    def transform(self, manifest: Manifest) -> Manifest:
        if _taken(manifest, self.name):
            raise Refusal(f"the name {self.name!r} is already used")
        out = copy.deepcopy(manifest)
        out["nodes"][self.name] = copy.deepcopy(dict(self.definition))
        return out

    def apply(self, context: Context) -> None:
        context.data.setdefault(self.name, {})


@dataclass(frozen=True)
class DropType(Operation):
    """Remove a node type and every record of it (counted in the report); refused while a field refers to it."""

    name: str
    reason: str = "the type was dropped"

    def describe(self) -> str:
        return f"drop the type {self.name}"

    def transform(self, manifest: Manifest) -> Manifest:
        _node(manifest, self.name)
        users = [u for u in _uses(manifest, "node", self.name) if u.split(".")[1] != self.name]
        if users:
            raise Refusal(f"cannot drop {self.name}: {', '.join(users)} still refer to it")
        out = copy.deepcopy(manifest)
        del out["nodes"][self.name]
        return out

    def apply(self, context: Context) -> None:
        for id in context.data.pop(self.name, {}):
            context.tally.removed.append((self.name, id, self.reason))


@dataclass(frozen=True)
class AddField(Operation):
    """A new field on a node type; every record gets ``default`` (data level, as it is stored)."""

    node: str
    name: str
    notation: Any
    default: Any
    optional: bool = False
    constraints: tuple[Mapping[str, Any], ...] = ()

    def describe(self) -> str:
        return f"add the field {self.node}.{self.name}"

    def transform(self, manifest: Manifest) -> Manifest:
        out = copy.deepcopy(manifest)
        owner = _node(out, self.node)
        if any(e["name"] == self.name for e in owner["fields"]):
            raise Refusal(f"{self.node} already has a field {self.name!r}")
        owner["fields"].append(_new_entry(self.name, self.notation, self.optional, self.constraints, self.default))
        return out

    def apply(self, context: Context) -> None:
        records = context.data.get(self.node, {})
        for fields in records.values():
            fields[self.name] = copy.deepcopy(self.default)
        context.tally.count(self.node, len(records))


@dataclass(frozen=True)
class DropField(Operation):
    """Remove a field from a node type; the values that differ from its default are counted as lost."""

    node: str
    name: str

    def describe(self) -> str:
        return f"drop the field {self.node}.{self.name}"

    def transform(self, manifest: Manifest) -> Manifest:
        out = copy.deepcopy(manifest)
        owner = _node(out, self.node)
        _entry(owner, self.name, self.node)
        _check_owner_independent(owner, self.name, f"{self.node}.{self.name}")
        owner["fields"] = [e for e in owner["fields"] if e["name"] != self.name]
        return out

    def apply(self, context: Context) -> None:
        known, default = _default_of(_entry(_node(context.before, self.node), self.name, self.node))
        lost = 0
        records = context.data.get(self.node, {})
        for fields in records.values():
            value = fields.pop(self.name)
            lost += not (known and value == default)
        context.tally.count(self.node, len(records))
        if lost:
            context.tally.values_lost[f"{self.node}.{self.name}"] = lost


@dataclass(frozen=True)
class RenameField(Operation):
    """Rename a field of a node type; the identity, keys, indexes and constraints of the type follow."""

    node: str
    old: str
    new: str

    def describe(self) -> str:
        return f"rename the field {self.node}.{self.old} to {self.new}"

    def transform(self, manifest: Manifest) -> Manifest:
        out = copy.deepcopy(manifest)
        owner = _node(out, self.node)
        entry = _entry(owner, self.old, self.node)
        if any(e["name"] == self.new for e in owner["fields"]):
            raise Refusal(f"{self.node} already has a field {self.new!r}")
        entry["name"] = self.new
        _rename_in_fields(owner, self.old, self.new)
        return out

    def apply(self, context: Context) -> None:
        records = context.data.get(self.node, {})
        for fields in records.values():
            fields[self.new] = fields.pop(self.old)
        context.tally.count(self.node, len(records))


@dataclass(frozen=True)
class ConvertField(Operation):
    """Convert each value of a node field with a pure function; ``notation`` and ``optional`` say how the field changes."""

    node: str
    name: str
    fn: Callable[[Any], Any]
    notation: Any = None
    optional: bool | None = None

    def describe(self) -> str:
        return f"convert the field {self.node}.{self.name}"

    def transform(self, manifest: Manifest) -> Manifest:
        out = copy.deepcopy(manifest)
        entry = _entry(_node(out, self.node), self.name, self.node)
        if self.notation is not None:
            entry["type"] = copy.deepcopy(self.notation)
        if self.optional is not None:
            entry["optional"] = self.optional
        return out

    def apply(self, context: Context) -> None:
        records = context.data.get(self.node, {})
        for fields in records.values():
            fields[self.name] = self.fn(fields[self.name])
        context.tally.count(self.node, len(records))


@dataclass(frozen=True)
class SetConstraint(Operation):
    """Put a constraint on a field (``field`` is ``None`` for a class constraint of a node) or take it away.

    ``constraint`` is its manifest form (``{"name", "version", "params"}``); ``None`` removes the constraint
    called ``name``. A constraint with the same name is replaced. Records that break it refuse the file
    unless an earlier operation of the step repaired them.
    """

    owner: str
    field: str | None
    name: str
    constraint: Mapping[str, Any] | None = None

    def describe(self) -> str:
        where = self.owner if self.field is None else f"{self.owner}.{self.field}"
        return f"{'set' if self.constraint else 'remove'} the constraint {self.name} on {where}"

    def transform(self, manifest: Manifest) -> Manifest:
        out = copy.deepcopy(manifest)
        owner = _owner(out, self.owner)
        holder = owner if self.field is None else _entry(owner, self.field, self.owner)
        if self.field is None and "constraints" not in holder:
            raise Refusal(f"{self.owner} is a value type; its constraints belong to its fields")
        kept = [c for c in holder["constraints"] if c["name"] != self.name]
        holder["constraints"] = kept + ([copy.deepcopy(dict(self.constraint))] if self.constraint else [])
        return out

    def apply(self, context: Context) -> None:
        """A constraint changes what is valid, not the data; the engine's validator checks the result."""


# -- value types and their fields --

@dataclass(frozen=True)
class AddValueType(Operation):
    """A new value type with the given field entries (manifest form)."""

    name: str
    fields: tuple[Mapping[str, Any], ...]

    def describe(self) -> str:
        return f"add the value type {self.name}"

    def transform(self, manifest: Manifest) -> Manifest:
        if _taken(manifest, self.name):
            raise Refusal(f"the name {self.name!r} is already used")
        out = copy.deepcopy(manifest)
        out["values"][self.name] = {"fields": [copy.deepcopy(dict(f)) for f in self.fields]}
        return out

    def apply(self, context: Context) -> None:
        """No data holds a value type that did not exist."""


@dataclass(frozen=True)
class DropValueType(Operation):
    """Remove a value type that no field uses any more."""

    name: str

    def describe(self) -> str:
        return f"drop the value type {self.name}"

    def transform(self, manifest: Manifest) -> Manifest:
        _value(manifest, self.name)
        users = [u for u in _uses(manifest, "value", self.name) if u.split(".")[1] != self.name]
        if users:
            raise Refusal(f"cannot drop {self.name}: {', '.join(users)} still use it")
        out = copy.deepcopy(manifest)
        del out["values"][self.name]
        return out

    def apply(self, context: Context) -> None:
        """Nothing uses it, so no data holds it."""


@dataclass(frozen=True)
class AddValueField(Operation):
    """A new field on a value type; every object of the type, wherever it is, gets ``default``."""

    value_type: str
    name: str
    notation: Any
    default: Any
    optional: bool = False
    constraints: tuple[Mapping[str, Any], ...] = ()

    def describe(self) -> str:
        return f"add the field {self.value_type}.{self.name} to every {self.value_type}"

    def transform(self, manifest: Manifest) -> Manifest:
        out = copy.deepcopy(manifest)
        owner = _value(out, self.value_type)
        if any(e["name"] == self.name for e in owner["fields"]):
            raise Refusal(f"{self.value_type} already has a field {self.name!r}")
        owner["fields"].append(_new_entry(self.name, self.notation, self.optional, self.constraints, self.default))
        return out

    def apply(self, context: Context) -> None:
        def add(obj: dict[str, Any]) -> bool:
            obj[self.name] = copy.deepcopy(self.default)
            return True

        _Collect(context.before, context.tally, self.value_type, add).run(context.data)


@dataclass(frozen=True)
class DropValueField(Operation):
    """Remove a field from a value type, in every object of it; values that differ from the default are counted."""

    value_type: str
    name: str

    def describe(self) -> str:
        return f"drop the field {self.value_type}.{self.name}"

    def transform(self, manifest: Manifest) -> Manifest:
        out = copy.deepcopy(manifest)
        owner = _value(out, self.value_type)
        _entry(owner, self.name, self.value_type)
        _check_owner_independent(owner, self.name, f"{self.value_type}.{self.name}")
        owner["fields"] = [e for e in owner["fields"] if e["name"] != self.name]
        return out

    def apply(self, context: Context) -> None:
        known, default = _default_of(_entry(_value(context.before, self.value_type), self.name, self.value_type))
        lost = 0

        def drop(obj: dict[str, Any]) -> bool:
            nonlocal lost
            value = obj.pop(self.name)
            lost += not (known and value == default)
            return True

        _Collect(context.before, context.tally, self.value_type, drop).run(context.data)
        if lost:
            context.tally.values_lost[f"{self.value_type}.{self.name}"] = lost


@dataclass(frozen=True)
class RenameValueField(Operation):
    """Rename a field of a value type, in every object of it."""

    value_type: str
    old: str
    new: str

    def describe(self) -> str:
        return f"rename the field {self.value_type}.{self.old} to {self.new}"

    def transform(self, manifest: Manifest) -> Manifest:
        out = copy.deepcopy(manifest)
        owner = _value(out, self.value_type)
        entry = _entry(owner, self.old, self.value_type)
        if any(e["name"] == self.new for e in owner["fields"]):
            raise Refusal(f"{self.value_type} already has a field {self.new!r}")
        entry["name"] = self.new
        _rename_in_fields(owner, self.old, self.new)
        return out

    def apply(self, context: Context) -> None:
        def rename(obj: dict[str, Any]) -> bool:
            obj[self.new] = obj.pop(self.old)
            return True

        _Collect(context.before, context.tally, self.value_type, rename).run(context.data)


@dataclass(frozen=True)
class ConvertValueField(Operation):
    """Convert one field of a value type with a pure function, in every object of it."""

    value_type: str
    name: str
    fn: Callable[[Any], Any]
    notation: Any = None
    optional: bool | None = None

    def describe(self) -> str:
        return f"convert the field {self.value_type}.{self.name}"

    def transform(self, manifest: Manifest) -> Manifest:
        out = copy.deepcopy(manifest)
        entry = _entry(_value(out, self.value_type), self.name, self.value_type)
        if self.notation is not None:
            entry["type"] = copy.deepcopy(self.notation)
        if self.optional is not None:
            entry["optional"] = self.optional
        return out

    def apply(self, context: Context) -> None:
        def convert(obj: dict[str, Any]) -> bool:
            obj[self.name] = self.fn(obj[self.name])
            return True

        _Collect(context.before, context.tally, self.value_type, convert).run(context.data)


@dataclass(frozen=True)
class RenameValueType(Operation):
    """Rename a value type; the tags of union values change wherever the type appears."""

    old: str
    new: str

    def describe(self) -> str:
        return f"rename the value type {self.old} to {self.new}"

    def transform(self, manifest: Manifest) -> Manifest:
        _value(manifest, self.old)
        if _taken(manifest, self.new):
            raise Refusal(f"the name {self.new!r} is already used")
        out = copy.deepcopy(manifest)
        out["values"] = {(self.new if k == self.old else k): v for k, v in out["values"].items()}

        def rename(note: Any) -> Any:
            if isinstance(note, dict) and note.get("type") == "record" and note["name"] == self.old:
                return {**note, "name": self.new}
            if isinstance(note, dict) and note.get("type") == "union" and self.old in note["of"]:
                return {**note, "of": sorted(self.new if each == self.old else each for each in note["of"])}
            return note

        _map_notes(out, rename)
        return out

    def apply(self, context: Context) -> None:
        old, new = self.old, self.new

        class Retag(_Rewriter):
            def values_of_interest(self) -> set[str]:
                return {old}

            def record(self, name: str, obj: dict[str, Any]) -> None:
                if obj.get(TAG) == old:
                    obj[TAG] = new
                    self.touched = True

        Retag(context.before, context.tally).run(context.data)


# -- enums --

@dataclass(frozen=True)
class AddEnum(Operation):
    """A new enum: its namespace and its member names (or ``(name, value)`` pairs)."""

    name: str
    namespace: str
    members: tuple[Any, ...]

    def describe(self) -> str:
        return f"add the enum {self.name}"

    def transform(self, manifest: Manifest) -> Manifest:
        if _taken(manifest, self.name):
            raise Refusal(f"the name {self.name!r} is already used")
        out = copy.deepcopy(manifest)
        listed = [{"name": m} if isinstance(m, str) else {"name": m[0], "value": m[1]} for m in self.members]
        out["enums"][self.name] = {"namespace": self.namespace, "members": listed}
        return out

    def apply(self, context: Context) -> None:
        """No data holds an enum that did not exist."""


@dataclass(frozen=True)
class DropEnum(Operation):
    """Remove an enum that no field uses any more."""

    name: str

    def describe(self) -> str:
        return f"drop the enum {self.name}"

    def transform(self, manifest: Manifest) -> Manifest:
        _enum(manifest, self.name)
        users = _uses(manifest, "enum", self.name)
        if users:
            raise Refusal(f"cannot drop {self.name}: {', '.join(users)} still use it")
        out = copy.deepcopy(manifest)
        del out["enums"][self.name]
        return out

    def apply(self, context: Context) -> None:
        """Nothing uses it, so no data holds it."""


@dataclass(frozen=True)
class AddMember(Operation):
    """A new member of an enum; no data changes."""

    enum: str
    name: str
    value: Any = None

    def describe(self) -> str:
        return f"add the member {self.name} to {self.enum}"

    def transform(self, manifest: Manifest) -> Manifest:
        out = copy.deepcopy(manifest)
        members = _enum(out, self.enum)["members"]
        if any(m["name"] == self.name for m in members):
            raise Refusal(f"{self.enum} already has a member {self.name!r}")
        members.append({"name": self.name} if self.value is None else {"name": self.name, "value": self.value})
        return out

    def apply(self, context: Context) -> None:
        """No data uses a member that did not exist."""


@dataclass(frozen=True)
class RenameMember(Operation):
    """Rename an enum member everywhere it is stored; the ids that have it in their identity are derived again."""

    enum: str
    old: str
    new: str

    def describe(self) -> str:
        return f"rename the member {self.old} of {self.enum} to {self.new}"

    def transform(self, manifest: Manifest) -> Manifest:
        out = copy.deepcopy(manifest)
        members = _enum(out, self.enum)["members"]
        if any(m["name"] == self.new for m in members):
            raise Refusal(f"{self.enum} already has a member {self.new!r}")
        found = [m for m in members if m["name"] == self.old]
        if not found:
            raise Refusal(f"{self.enum} has no member {self.old!r}")
        found[0]["name"] = self.new
        return out

    def apply(self, context: Context) -> None:
        _EnumWalk(context.before, context.tally, self.enum,
                  lambda member, where: self.new if member == self.old else member).run(context.data)
        _rederive(context, _identity_users(context.after, self.enum))


@dataclass(frozen=True)
class DropMember(Operation):
    """Remove an enum member; each use becomes ``replacement``, or the file is refused when it is used and
    there is none. The ids that have the member in their identity are derived again."""

    enum: str
    name: str
    replacement: str | None = None

    def describe(self) -> str:
        return f"drop the member {self.name} of {self.enum}" + (
            f" (uses become {self.replacement})" if self.replacement else "")

    def transform(self, manifest: Manifest) -> Manifest:
        out = copy.deepcopy(manifest)
        members = _enum(out, self.enum)["members"]
        names = [m["name"] for m in members]
        if self.name not in names:
            raise Refusal(f"{self.enum} has no member {self.name!r}")
        if self.replacement is not None and (self.replacement not in names or self.replacement == self.name):
            raise Refusal(f"the replacement {self.replacement!r} must be another member of {self.enum}")
        _enum(out, self.enum)["members"] = [m for m in members if m["name"] != self.name]
        return out

    def apply(self, context: Context) -> None:
        def replace(member: str, where: str) -> str:
            if member != self.name:
                return member
            if self.replacement is None:
                raise Refusal(f"{where} uses the member {self.name} of {self.enum}, which is dropped, and "
                              f"no replacement is given")
            return self.replacement

        _EnumWalk(context.before, context.tally, self.enum, replace).run(context.data)
        _rederive(context, _identity_users(context.after, self.enum))


@dataclass(frozen=True)
class RenameEnum(Operation):
    """Rename an enum (its stable name; the namespace does not change, so no id does)."""

    old: str
    new: str

    def describe(self) -> str:
        return f"rename the enum {self.old} to {self.new}"

    def transform(self, manifest: Manifest) -> Manifest:
        _enum(manifest, self.old)
        if _taken(manifest, self.new):
            raise Refusal(f"the name {self.new!r} is already used")
        out = copy.deepcopy(manifest)
        out["enums"] = {(self.new if k == self.old else k): v for k, v in out["enums"].items()}

        def rename(note: Any) -> Any:
            if isinstance(note, dict) and note.get("type") == "enum" and note["name"] == self.old:
                return {**note, "name": self.new}
            if isinstance(note, dict) and note.get("type") == "ref" and self.old in note["enums"]:
                return {**note, "enums": sorted(self.new if each == self.old else each for each in note["enums"])}
            return note

        _map_notes(out, rename)
        return out

    def apply(self, context: Context) -> None:
        old, new = self.old, self.new

        class Rename(_Rewriter):
            def ref_interest(self, note: dict[str, Any]) -> bool:
                return old in note["enums"]

            def ref(self, note: dict[str, Any], value: Any) -> Any:
                if isinstance(value, dict) and value.get("enum") == old:
                    return {"enum": new, "member": value["member"]}
                return value

        Rename(context.before, context.tally).run(context.data)


# -- node types: names and ids --

@dataclass(frozen=True)
class RenameType(Operation):
    """Rename a node type; union references that hold its kind name are rewritten (its namespace, so its ids, stay)."""

    old: str
    new: str

    def describe(self) -> str:
        return f"rename the type {self.old} to {self.new}"

    def transform(self, manifest: Manifest) -> Manifest:
        _node(manifest, self.old)
        if _taken(manifest, self.new):
            raise Refusal(f"the name {self.new!r} is already used")
        out = copy.deepcopy(manifest)
        out["nodes"] = {(self.new if k == self.old else k): v for k, v in out["nodes"].items()}

        def rename(note: Any) -> Any:
            if isinstance(note, dict) and note.get("type") == "ref" and self.old in note["to"]:
                return {**note, "to": sorted(self.new if each == self.old else each for each in note["to"])}
            return note

        _map_notes(out, rename)
        return out

    def apply(self, context: Context) -> None:
        # Rewrite the kind names first: the walk reads the old type names of the manifest before the operation.
        _RefWalk(context.before, context.tally, self.old, lambda text: text, lambda kind: self.new).run(context.data)
        if self.old in context.data:
            context.data[self.new] = context.data.pop(self.old)
        context.tally.moved_types[self.old] = self.new


@dataclass(frozen=True)
class RederiveIds(Operation):
    """Derive the ids of a type again from its identity fields, and everything that follows from them.

    ``identity`` and ``namespace`` give the new identity (field names) or namespace of the type, when this is
    the step that changes them; the ids are then derived from those. Every reference to a changed id is
    rewritten, and every type whose identity includes such a reference is derived again, transitively.
    """

    node: str
    identity: tuple[str, ...] | None = None
    namespace: str | None = None

    def describe(self) -> str:
        return f"derive the ids of {self.node} again"

    def transform(self, manifest: Manifest) -> Manifest:
        out = copy.deepcopy(manifest)
        owner = _node(out, self.node)
        if self.identity is not None:
            owner["identity"] = list(self.identity)
        if self.namespace is not None:
            owner["namespace"] = self.namespace
        if not owner["identity"]:
            raise Refusal(f"{self.node} has no identity, so its ids are not derived")
        return out

    def apply(self, context: Context) -> None:
        _rederive(context, [self.node])


# -- records --

@dataclass(frozen=True)
class MapRecords(Operation):
    """A custom change of the whole graph as data: ``fn(data)`` changes it in place (or returns a new one).

    ``manifest_change`` is the declared change of the manifest (a pure function from manifest to manifest;
    ``None`` for none). ``changes`` lists the types whose set of records may differ afterwards (records
    created or removed are counted in the report with ``reason``); any other type must keep exactly its ids,
    or the engine's accounting refuses the step. The output is checked against the manifest after it.
    """

    fn: Callable[[Data], Data | None]
    manifest_change: Callable[[Manifest], Manifest] | None = None
    changes: tuple[str, ...] = ()
    reason: str = "removed by a custom step"

    def describe(self) -> str:
        return f"custom change of the records ({getattr(self.fn, '__name__', 'function')})"

    def transform(self, manifest: Manifest) -> Manifest:
        out = copy.deepcopy(manifest)
        return out if self.manifest_change is None else self.manifest_change(out)

    def apply(self, context: Context) -> None:
        before = {name: set(context.data.get(name, ())) for name in self.changes}
        result = self.fn(context.data)
        if result is not None and result is not context.data:
            context.data.clear()
            context.data.update(result)
        for name in self.changes:
            now = set(context.data.get(name, ()))
            context.tally.removed.extend((name, id, self.reason) for id in sorted(before[name] - now))
            context.tally.added.extend((name, id) for id in sorted(now - before[name]))
        context.tally.free_types.update(self.changes)


@dataclass(frozen=True)
class DeleteWhere(Operation):
    """Remove the records of a type for which ``predicate(fields)`` is true: the only way a record may disappear
    besides ``drop_type``; each is counted in the report with ``reason``."""

    node: str
    predicate: Callable[[dict[str, Any]], bool]
    reason: str

    def describe(self) -> str:
        return f"delete records of {self.node} ({self.reason})"

    def transform(self, manifest: Manifest) -> Manifest:
        _node(manifest, self.node)
        return copy.deepcopy(manifest)

    def apply(self, context: Context) -> None:
        records = context.data.get(self.node, {})
        for id in [i for i, fields in records.items() if self.predicate(fields)]:
            del records[id]
            context.tally.removed.append((self.node, id, self.reason))
