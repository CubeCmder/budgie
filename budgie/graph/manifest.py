"""The manifest: the full structure of a schema, as plain data (design 4.2).

A manifest is derived from a ``Schema`` and never written by hand. It is a ``dict`` of JSON values (the
``Manifest`` alias), so it can be written to a file, committed as a snapshot, loaded again and read **without
any of the Python classes**: part 2 checks and migrates old versions from manifests alone.

Layout (names are the stable names of the schema)::

    {
      "format": 1,                       # the version of the encoding and of this notation
      "version": 3,                      # the schema version number
      "nodes": {"account": {
          "namespace": "<uuid>",
          "identity": ["owner", "name"],                    # empty: random ids
          "unique": [[{"field": "owner", "normalizer": null},
                      {"field": "name", "normalizer": "casefold_strip.v1"}]],
          "indexes": ["external_id"],                       # extra value indexes; references and key fields
          "constraints": [{"name": "exactly_one_of", "version": 1, "params": {"fields": ["a", "b"]}}],
          "fields": [{"name": "amount", "type": {"type": "string", "logicalType": "decimal"},
                      "optional": false, "constraints": [{"name": "positive", ...}],
                      "has_default": true, "default": "1", "on_delete": "cascade"}]}},
      "values": {"regex_spec": {"fields": [...]}},
      "enums": {"account_type": {"namespace": "<uuid>", "members": [{"name": "CARD", "value": "card"}]}}
    }

The notation of a field type follows Avro's: scalars by name (``"string"``, ``"int"``, ``"float"``,
``"boolean"``, ``"null"``); logical types as ``{"type": "string", "logicalType": "decimal" | "timestamp" |
"date" | "uuid"}``; ``{"type": "array" | "set", "items": T}``; ``{"type": "enum", "name": N}``;
``{"type": "record", "name": V}`` for a value type; ``{"type": "union", "of": [V, ...]}`` for a union of value
types (tagged on disk); and the kernel's own ``{"type": "ref", "to": [node, ...], "enums": [enum, ...]}``.
Optionality is the field's ``optional`` flag, never part of the type. Names inside ``to``, ``enums`` and ``of``
are sorted, because their order means nothing.

**The hash** (``manifest_hash``) covers only what decides encoding and validity: the format, types, fields,
their types and optionality, constraints, identity, namespaces, unique keys with their normalizer versions, and
the enum member *names*. It leaves out the schema version number, extra indexes, defaults, delete-policy
overrides, enum values, and the order of fields, members, constraints and unique keys, so changing those needs no
new file version (review finding J). The text (``manifest_text``) keeps declaration order for readers.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from typing import Any, Final, cast

from budgie.graph import fieldtypes as ft
from budgie.graph.encoding import (
    FORMAT, TAG, DataProblem, EncodingError, canonical_json, check_scalar, check_uuid_text, codec_of,
    describe_problem, join_path,
)
from budgie.graph.nodes import FieldDecl, enum_member_names
from budgie.graph.schema import Schema
from budgie.graph.violations import DataCode

__all__ = [
    "ChangeKind", "Manifest", "ManifestChange", "ManifestError", "build_manifest", "check_data", "diff_manifests",
    "hash_projection", "load_manifest", "manifest_hash", "manifest_text", "scalar_kind", "validate_manifest",
]

type Manifest = dict[str, Any]


class ManifestError(ValueError):
    """A manifest is malformed, or is of a format this code does not know. The message says where."""


# ---- building -----------------------------------------------------------------------------------------

_SCALAR_NOTATION: Final[dict[ft.ScalarKind, Any]] = {
    ft.ScalarKind.STR: "string", ft.ScalarKind.INT: "int", ft.ScalarKind.FLOAT: "float",
    ft.ScalarKind.BOOL: "boolean", ft.ScalarKind.NONE: "null",
    ft.ScalarKind.DECIMAL: {"type": "string", "logicalType": "decimal"},
    ft.ScalarKind.DATETIME: {"type": "string", "logicalType": "timestamp"},
    ft.ScalarKind.DATE: {"type": "string", "logicalType": "date"},
    ft.ScalarKind.UUID: {"type": "string", "logicalType": "uuid"},
}

#: The scalar kind of each plain notation (``"string"``) and of each logical type (``"decimal"``).
_PLAIN_KIND: Final[dict[str, ft.ScalarKind]] = {n: k for k, n in _SCALAR_NOTATION.items() if isinstance(n, str)}
_LOGICAL_KIND: Final[dict[str, ft.ScalarKind]] = {n["logicalType"]: k for k, n in _SCALAR_NOTATION.items()
                                        if isinstance(n, dict)}

#: The inverse of ``_SCALAR_NOTATION``: the scalar kind of a notation, keyed by the notation's JSON text.
_NOTATION_KIND: Final[dict[str, ft.ScalarKind]] = {canonical_json(note): kind for kind, note in _SCALAR_NOTATION.items()}


def scalar_kind(note: Any) -> ft.ScalarKind | None:
    """The scalar kind a notation stands for.

    Parameters
    ----------
    note : Any
        A field type notation of a manifest (a string or a ``dict``).

    Returns
    -------
    ScalarKind | None
        The kind; ``None`` for any other notation (an enum, a reference, a record, a union or a collection).
    """
    # The check of a record asks this for every value, so the common shapes skip the JSON text: a plain scalar is
    # a string, a logical one an object with a ``logicalType``.
    if isinstance(note, str):
        return _PLAIN_KIND.get(note)
    if isinstance(note, dict) and "logicalType" in note:
        return _LOGICAL_KIND.get(note["logicalType"])
    return None


def type_notation(ftype: ft.FieldType, schema: Schema) -> Any:
    """The notation of one field type (never optional: optionality is the field's flag).

    Parameters
    ----------
    ftype : FieldType
        A node of the type tree. ``OptionalType`` is unwrapped by the caller.
    schema : Schema
        The schema that holds the stable names.

    Returns
    -------
    Any
        A string or a ``dict`` of JSON values (see the module docstring).
    """
    if isinstance(ftype, ft.ScalarType):
        return _SCALAR_NOTATION[ftype.kind]
    if isinstance(ftype, ft.RefType):
        return {"type": "ref", "to": sorted(schema.name_of(c) for c in ftype.nodes),
                "enums": sorted(schema.name_of(c) for c in ftype.enums)}
    if isinstance(ftype, ft.EnumType):
        return {"type": "enum", "name": schema.name_of(ftype.enum)}
    if isinstance(ftype, ft.ValueType):
        return {"type": "record", "name": schema.name_of(ftype.cls)}
    if isinstance(ftype, ft.ValueUnionType):
        return {"type": "union", "of": sorted(schema.name_of(c) for c in ftype.members)}
    if isinstance(ftype, ft.TupleType):
        return {"type": "array", "items": type_notation(ftype.item, schema)}
    if isinstance(ftype, ft.FrozenSetType):
        return {"type": "set", "items": type_notation(ftype.item, schema)}
    raise TypeError(f"not a field type: {ftype!r}")  # pragma: no cover - the tree is closed


def _field_entry(decl: FieldDecl, owner: type, schema: Schema) -> dict[str, Any]:
    """The manifest entry of one declared field."""
    base, optional = ft.unwrap_optional(decl.type)
    entry: dict[str, Any] = {
        "name": decl.name, "type": type_notation(base, schema), "optional": optional,
        "constraints": [c.to_data() for c in decl.constraints], "has_default": decl.has_default,
    }
    if decl.has_default:
        # The default is for readers and for migration steps; it is not in the hash. A default the encoding
        # cannot express (a placeholder object) is left out, and "has_default" still says there is one.
        found = next(f for f in dataclasses.fields(owner) if f.name == decl.name)
        factory: Callable[[], Any] | None = (
            None if found.default_factory is dataclasses.MISSING else found.default_factory)
        value = found.default if factory is None else factory()
        try:
            entry["default"] = codec_of(schema).encode_value(decl.type, value)
        except EncodingError:
            pass
    if decl.on_delete is not None:
        entry["on_delete"] = decl.on_delete.value
    return entry


def _enum_value(value: Any) -> tuple[bool, Any]:
    """An enum member's value as manifest data, when it is a plain JSON scalar."""
    if isinstance(value, bool | int | str):
        return True, value
    return False, None


def build_manifest(schema: Schema, version: int) -> Manifest:
    """The manifest of a schema.

    Parameters
    ----------
    schema : Schema
        A validated schema.
    version : int
        The schema version number to record (the number the file will carry); at least 1.

    Returns
    -------
    Manifest
        A ``dict`` of JSON values (see the module docstring). The same schema always gives an equal manifest.

    Raises
    ------
    ValueError
        When ``version`` is below 1.
    """
    if version < 1:
        raise ValueError(f"a schema version starts at 1, not {version}")
    nodes: dict[str, Any] = {}
    for name, cls in schema.nodes.items():
        decl = schema.decl(cls)
        covered = {edge.field for edge in schema.edges_of(cls)} | {f for key in decl.unique for f in key.fields}
        nodes[name] = {
            "namespace": str(schema.namespace_of(cls)),
            "identity": list(decl.identity),
            "unique": [[{"field": part.field, "normalizer": part.normalizer.key if part.normalizer else None}
                        for part in key.parts] for key in decl.unique],
            "indexes": [each for each in schema.indexed_fields(cls) if each not in covered],
            "constraints": [c.to_data() for c in decl.checks],
            "fields": [_field_entry(f, cls, schema) for f in decl.fields],
        }
    values = {name: {"fields": [_field_entry(f, cls, schema) for f in schema.value_decl(cls).fields]}
              for name, cls in schema.values.items()}
    enums: dict[str, Any] = {}
    for name, enum in schema.enums.items():
        members = []
        for member in enum_member_names(enum):
            member_entry: dict[str, Any] = {"name": member}
            has, plain = _enum_value(enum[member].value)
            if has:
                member_entry["value"] = plain
            members.append(member_entry)
        enums[name] = {"namespace": str(schema.namespace_of(enum)), "members": members}
    return {"format": FORMAT, "version": version, "nodes": nodes, "values": values, "enums": enums}


# ---- text and hash ------------------------------------------------------------------------------------

#: Keys written first in every object, so the text reads top-down; every other key follows alphabetically.
_FIRST: Final = ("name", "namespace", "type")
#: The same for the top of the manifest (a field may be called ``enums``, so these apply there only).
_TOP: Final = ("format", "version", "nodes", "values", "enums")


def _ordered(data: Any, first: tuple[str, ...] = _TOP) -> Any:
    """The same data with every object's keys in the reading order of the text."""
    if isinstance(data, dict):
        keys = sorted(data, key=lambda k: (first.index(k) if k in first else len(first), k))
        return {k: _ordered(data[k], _FIRST) for k in keys}
    if isinstance(data, list):
        return [_ordered(each, _FIRST) for each in data]
    return data


def manifest_text(manifest: Manifest) -> str:
    """The deterministic text of a manifest, for a snapshot file.

    Parameters
    ----------
    manifest : Manifest
        A manifest.

    Returns
    -------
    str
        JSON, two-space indent, keys in a fixed order (names of types sorted, fields in declaration order),
        ASCII only, ending in a newline. Equal manifests give equal text, and ``load_manifest`` reads it back.
    """
    return _layout(_ordered(manifest), 0) + "\n"


#: The widest line the text puts a whole object or list on; wider ones are broken up, one entry a line.
_WIDTH: Final = 110


def _layout(data: Any, indent: int) -> str:
    """The text of ordered data: short objects and lists on one line, long ones one entry per line.

    The rule depends only on the data, so the text is deterministic, and a change of one field touches one
    line of a snapshot.
    """
    flat = json.dumps(data, ensure_ascii=True, allow_nan=False, separators=(", ", ": "))
    if not isinstance(data, dict | list) or not data or indent + len(flat) <= _WIDTH:
        return flat
    pad = " " * (indent + 2)
    if isinstance(data, dict):
        body = [f"{pad}{json.dumps(key)}: {_layout(value, indent + 2)}" for key, value in data.items()]
        return "{\n" + ",\n".join(body) + "\n" + " " * indent + "}"
    return "[\n" + ",\n".join(pad + _layout(each, indent + 2) for each in data) + "\n" + " " * indent + "]"


def _sorted_texts(items: list[Any]) -> list[Any]:
    """Items in an order that does not depend on how they were written."""
    return sorted(items, key=canonical_json)


def _hash_field(entry: dict[str, Any]) -> dict[str, Any]:
    """The part of a field entry that decides encoding and validity."""
    return {"name": entry["name"], "type": entry["type"], "optional": entry["optional"],
            "constraints": _sorted_texts(entry["constraints"])}


def _hash_fields(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted((_hash_field(e) for e in entries), key=lambda e: e["name"])


def hash_projection(manifest: Manifest) -> dict[str, Any]:
    """What the hash covers (see the module docstring), in an order that does not depend on declaration order.

    Parameters
    ----------
    manifest : Manifest
        A manifest.

    Returns
    -------
    dict[str, Any]
        JSON-ready data.
    """
    nodes = {
        name: {
            "namespace": node["namespace"], "identity": node["identity"],
            "unique": _sorted_texts([sorted(key, key=lambda part: part["field"]) for key in node["unique"]]),
            "constraints": _sorted_texts(node["constraints"]), "fields": _hash_fields(node["fields"]),
        }
        for name, node in manifest["nodes"].items()
    }
    values = {name: {"fields": _hash_fields(value["fields"])} for name, value in manifest["values"].items()}
    enums = {name: {"namespace": enum["namespace"], "members": sorted(m["name"] for m in enum["members"])}
             for name, enum in manifest["enums"].items()}
    return {"format": manifest["format"], "nodes": nodes, "values": values, "enums": enums}


def manifest_hash(manifest: Manifest) -> str:
    """The hash a file records (P1): it changes exactly when the encoding or the validity of data changes.

    Parameters
    ----------
    manifest : Manifest
        A manifest, built or loaded.

    Returns
    -------
    str
        64 lower case hex digits (SHA-256 of the canonical JSON of ``hash_projection``).
    """
    return hashlib.sha256(canonical_json(hash_projection(manifest)).encode("ascii")).hexdigest()


# ---- reading ------------------------------------------------------------------------------------------

def _need(condition: bool, where: str, what: str) -> None:
    if not condition:
        raise ManifestError(f"manifest {where}: {what}")


def _check_notation(note: Any, where: str, manifest: Manifest) -> None:
    """Check a type notation and that every name in it is declared in the manifest."""
    if isinstance(note, str):
        _need(canonical_json(note) in _NOTATION_KIND, where, f"unknown type {note!r}")
        return
    _need(isinstance(note, dict) and isinstance(note.get("type"), str), where, "a type is a name or an object "
          "with a \"type\"")
    kind = note["type"]
    if canonical_json(note) in _NOTATION_KIND:
        return
    if kind == "ref":
        for key, registry in (("to", "nodes"), ("enums", "enums")):
            names = note.get(key)
            _need(isinstance(names, list), where, f"a ref needs a list {key!r}")
            for name in names:
                _need(name in manifest[registry], where, f"{key} names {name!r}, which is not declared")
        _need(bool(note["to"]), where, "a ref must name at least one node type")
    elif kind == "union":
        names = note.get("of")
        _need(isinstance(names, list) and len(names) > 1, where, "a union needs a list 'of' of two or more")
        for name in names:
            _need(name in manifest["values"], where, f"the union names {name!r}, which is not a value type")
    elif kind == "enum":
        _need(note.get("name") in manifest["enums"], where, f"unknown enum {note.get('name')!r}")
    elif kind == "record":
        _need(note.get("name") in manifest["values"], where, f"unknown value type {note.get('name')!r}")
    elif kind in ("array", "set"):
        _check_notation(note.get("items"), where + "[]", manifest)
    else:
        raise ManifestError(f"manifest {where}: unknown type {kind!r}")


def _check_constraints(entries: Any, where: str) -> None:
    _need(isinstance(entries, list), where, "constraints must be a list")
    for each in entries:
        _need(isinstance(each, dict) and isinstance(each.get("name"), str) and isinstance(each.get("version"), int)
              and isinstance(each.get("params"), dict), where, "a constraint is {name, version, params}")


def _check_fields(entries: Any, where: str, manifest: Manifest) -> list[str]:
    _need(isinstance(entries, list), where, "fields must be a list")
    names: list[str] = []
    for position, entry in enumerate(entries):
        here = f"{where}.fields[{position}]"
        _need(isinstance(entry, dict) and isinstance(entry.get("name"), str), here, "a field needs a name")
        here = f"{where}.{entry['name']}"
        _need(entry["name"] not in names, here, "the field is declared twice")
        names.append(entry["name"])
        _need(isinstance(entry.get("optional"), bool), here, "'optional' must be true or false")
        _need(isinstance(entry.get("has_default"), bool), here, "'has_default' must be true or false")
        _check_constraints(entry.get("constraints"), here)
        _check_notation(entry.get("type"), here, manifest)
    return names


def validate_manifest(manifest: Any) -> Manifest:
    """Check the shape of a manifest and that its names resolve; return it.

    Only structure is checked: that the constraints named are in this code's vocabulary is not, because an
    old manifest may name a version that code no longer has.

    Parameters
    ----------
    manifest : Any
        The loaded data.

    Returns
    -------
    Manifest
        The same object, once it is known to be well formed.

    Raises
    ------
    ManifestError
        With the path of the first problem, or when the ``format`` is not one this code reads.
    """
    _need(isinstance(manifest, dict), "", "must be an object")
    fmt = manifest.get("format")
    _need(isinstance(fmt, int) and not isinstance(fmt, bool), "format", "must be a whole number")
    if fmt != FORMAT:
        raise ManifestError(f"manifest format {fmt} is not the format this program reads ({FORMAT})"
                            + (": it was written by a newer program" if fmt > FORMAT else ""))
    version = manifest.get("version")
    _need(isinstance(version, int) and not isinstance(version, bool) and version >= 1, "version",
          "must be a whole number from 1")
    for part in ("nodes", "values", "enums"):
        _need(isinstance(manifest.get(part), dict), part, "must be an object")
    for name, enum in manifest["enums"].items():
        where = f"enums.{name}"
        _need(isinstance(enum, dict) and isinstance(enum.get("namespace"), str), where, "needs a namespace")
        _need(isinstance(enum.get("members"), list) and all(
            isinstance(m, dict) and isinstance(m.get("name"), str) for m in enum["members"]),
            where, "members must be a list of {name}")
    for name, value in manifest["values"].items():
        _need(isinstance(value, dict), f"values.{name}", "must be an object")
        _check_fields(value.get("fields"), f"values.{name}", manifest)
    for name, node in manifest["nodes"].items():
        where = f"nodes.{name}"
        _need(isinstance(node, dict) and isinstance(node.get("namespace"), str), where, "needs a namespace")
        names = _check_fields(node.get("fields"), where, manifest)
        _need(isinstance(node.get("identity"), list) and set(node["identity"]) <= set(names), where,
              "identity must list declared fields")
        _need(isinstance(node.get("unique"), list), where, "unique must be a list")
        for key in node["unique"]:
            _need(isinstance(key, list) and all(isinstance(p, dict) and p.get("field") in names for p in key),
                  where, "a unique key must list declared fields")
        _need(isinstance(node.get("indexes"), list) and set(node["indexes"]) <= set(names), where,
              "indexes must list declared fields")
        _check_constraints(node.get("constraints"), where)
    return cast(Manifest, manifest)


def load_manifest(text: str) -> Manifest:
    """Read a manifest from its text (a snapshot file, or the copy stored in a project file).

    Parameters
    ----------
    text : str
        JSON text, as written by ``manifest_text``.

    Returns
    -------
    Manifest
        The plain structure. It needs none of the schema's classes.

    Raises
    ------
    ManifestError
        When the text is not JSON, is malformed, or has a format this code does not read.
    """
    try:
        loaded = json.loads(text)
    except ValueError as error:
        raise ManifestError(f"the manifest is not valid JSON: {error}") from None
    return validate_manifest(loaded)


# ---- comparing ----------------------------------------------------------------------------------------

class ChangeKind(Enum):
    """How two manifests differ at one path. The values are the words ``ManifestChange.describe`` prints."""

    ADDED = "added"
    REMOVED = "removed"
    CHANGED = "changed"


@dataclass(frozen=True, slots=True)
class ManifestChange:
    """One difference between two manifests.

    Attributes
    ----------
    kind : ChangeKind
        ``ADDED`` (only in the new one), ``REMOVED`` (only in the old one) or ``CHANGED``.
    path : tuple[str, ...]
        Where, from the top: ``("nodes", "account", "fields", "name", "optional")``. Fields and enum members
        are named, not numbered, so a reordering is not a difference.
    old, new : Any
        The old and the new value (``None`` where there is none): a whole entry for an added or removed one.
    affects_data : bool
        True when the difference changes the hash, that is, the encoding or validity of stored data; False for
        a difference in defaults, extra indexes, delete-policy overrides, enum values or the version number.
    """

    kind: ChangeKind
    path: tuple[str, ...]
    old: Any
    new: Any
    affects_data: bool

    @property
    def place(self) -> str:
        """Where the difference is, without the values: ``"nodes.account.fields.name"``."""
        return ".".join(self.path)

    def describe(self) -> str:
        """One line for a person."""
        where = self.place
        if self.kind is ChangeKind.CHANGED:
            return f"{where}: {canonical_json(self.old)} -> {canonical_json(self.new)}"
        return f"{self.kind.value} {where}: {canonical_json(self.old if self.kind is ChangeKind.REMOVED else self.new)}"


#: Keys whose differences leave the hash alone (see the module docstring).
_SOFT_KEYS: Final = frozenset({"default", "has_default", "indexes", "on_delete", "value", "version"})


def _keyed(manifest: Manifest) -> dict[str, Any]:
    """The manifest with fields and members keyed by name and order-free lists sorted, so a diff sees meaning."""
    def field(entry: dict[str, Any]) -> dict[str, Any]:
        return {**entry, "constraints": _sorted_texts(entry["constraints"])}

    out: dict[str, Any] = {"format": manifest["format"], "version": manifest["version"], "nodes": {},
                           "values": {}, "enums": {}}
    for name, node in manifest["nodes"].items():
        out["nodes"][name] = {
            **node, "fields": {e["name"]: field(e) for e in node["fields"]},
            "unique": _sorted_texts([sorted(k, key=lambda p: p["field"]) for k in node["unique"]]),
            "constraints": _sorted_texts(node["constraints"]), "indexes": sorted(node["indexes"]),
        }
    for name, value in manifest["values"].items():
        out["values"][name] = {"fields": {e["name"]: field(e) for e in value["fields"]}}
    for name, enum in manifest["enums"].items():
        out["enums"][name] = {**enum, "members": {m["name"]: m for m in enum["members"]}}
    return out


def _walk(old: Any, new: Any, path: tuple[str, ...], out: list[ManifestChange]) -> None:
    """Append the differences between two values, descending into objects."""
    if isinstance(old, dict) and isinstance(new, dict):
        for key in sorted(old.keys() | new.keys()):
            there = (*path, str(key))
            if key not in new:
                out.append(ManifestChange(ChangeKind.REMOVED, there, old[key], None, _hard(there)))
            elif key not in old:
                out.append(ManifestChange(ChangeKind.ADDED, there, None, new[key], _hard(there)))
            else:
                _walk(old[key], new[key], there, out)
    elif old != new:
        out.append(ManifestChange(ChangeKind.CHANGED, path, old, new, _hard(path)))


def _hard(path: tuple[str, ...]) -> bool:
    """True when a change at ``path`` is part of what the hash covers."""
    return not (set(path) & _SOFT_KEYS)


def diff_manifests(old: Manifest, new: Manifest) -> tuple[ManifestChange, ...]:
    """List what differs between two manifests, as data (T1 and the header refusal build on it).

    Parameters
    ----------
    old : Manifest
        The earlier manifest.
    new : Manifest
        The later one.

    Returns
    -------
    tuple[ManifestChange, ...]
        Every difference, in path order; empty when the manifests have the same meaning (a pure reordering of
        fields, members, constraints or unique keys is the same meaning; compare ``manifest_text`` to see that
        too). A node, value type, enum, field or member that only one has is one ``added`` or ``removed``
        entry for the whole thing; each lower difference of one that both have is its own entry.
    """
    found: list[ManifestChange] = []
    _walk(_keyed(old), _keyed(new), (), found)
    return tuple(found)


# ---- checking data without the classes ----------------------------------------------------------------

def _members_of(manifest: Manifest, enum: str) -> set[str]:
    return {m["name"] for m in manifest["enums"][enum]["members"]}


class _Checker:
    """Checks data against the manifest's notation, collecting every problem (the decoder stops at the first)."""

    def __init__(self, manifest: Manifest, type_name: str, id: str) -> None:
        self.manifest = manifest
        self.type_name = type_name
        self.id = id
        self.problems: list[DataProblem] = []

    def add(self, code: DataCode, path: str, detail: str) -> None:
        self.problems.append(describe_problem(code, self.type_name, self.id, path, detail))

    def fields(self, entries: list[dict[str, Any]], data: Any, path: str, tag: str | None) -> None:
        """An object with exactly these fields (and the tag, when given)."""
        if not isinstance(data, dict):
            self.add(DataCode.WRONG_TYPE, path, f"expected an object, found {type(data).__name__}")
            return
        names = [e["name"] for e in entries]
        keys = set(names) | ({tag} if tag else set())
        missing = [n for n in names if n not in data]
        extra = sorted(str(k) for k in data.keys() - keys)
        for name in missing:
            self.add(DataCode.MISSING_FIELD, join_path(path, name), f"the field {name!r} is missing")
        for name in extra:
            self.add(DataCode.UNKNOWN_FIELD, join_path(path, name), f"the data has the unknown key {name!r}")
        if missing or extra:
            return
        for entry in entries:
            self.value(entry, data[entry["name"]], join_path(path, entry["name"]))

    def value(self, entry: dict[str, Any], value: Any, path: str) -> None:
        if value is None and entry["optional"]:
            return
        self.notation(entry["type"], value, path)

    def scalar(self, found: tuple[DataCode, str] | None, path: str) -> None:
        if found is not None:
            self.add(found[0], path, found[1])

    def notation(self, note: Any, value: Any, path: str) -> None:
        manifest = self.manifest
        kind = scalar_kind(note)
        if kind is not None:
            self.scalar(check_scalar(kind, value), path)
            return
        what = note["type"]
        if what == "enum":
            if not isinstance(value, str):
                self.add(DataCode.WRONG_TYPE, path, f"expected a member name, found {type(value).__name__}")
            elif value not in _members_of(manifest, note["name"]):
                self.add(DataCode.UNKNOWN_MEMBER, path, f"{value!r} is not a member of {note['name']}")
        elif what == "ref":
            self.ref(note, value, path)
        elif what == "record":
            self.fields(manifest["values"][note["name"]]["fields"], value, path, None)
        elif what == "union":
            self.union(note, value, path)
        else:  # "array" or "set"
            if not isinstance(value, list):
                self.add(DataCode.WRONG_TYPE, path, f"expected an array, found {type(value).__name__}")
                return
            before = len(self.problems)
            for position, item in enumerate(value):
                self.notation(note["items"], item, f"{path}[{position}]")
            if what == "set" and len(self.problems) == before:
                # The decoder refuses a repeated item once every item is sound; here "the same" means the same text.
                if len({canonical_json(item) for item in value}) != len(value):
                    self.add(DataCode.DUPLICATE_ITEM, path, "a set holds the same item twice")

    def ref(self, note: dict[str, Any], value: Any, path: str) -> None:
        if len(note["to"]) + len(note["enums"]) == 1:
            self.scalar(check_uuid_text(value), path)
            return
        if not isinstance(value, dict):
            self.add(DataCode.WRONG_TYPE, path, "expected an object with kind and id, or enum and member")
        elif value.keys() == {"kind", "id"}:
            if not (isinstance(value["kind"], str) and value["kind"] in note["to"]):
                self.add(DataCode.UNKNOWN_KIND, join_path(path, "kind"), f"{value['kind']!r} is not a kind this "
                                                                  f"reference may hold")
            else:
                self.scalar(check_uuid_text(value["id"]), join_path(path, "id"))
        elif value.keys() == {"enum", "member"}:
            if not (isinstance(value["enum"], str) and value["enum"] in note["enums"]):
                self.add(DataCode.UNKNOWN_KIND, join_path(path, "enum"), f"{value['enum']!r} is not an enum this "
                                                                  f"reference may hold")
            elif not (isinstance(value["member"], str) and value["member"] in _members_of(self.manifest,
                                                                                         value["enum"])):
                self.add(DataCode.UNKNOWN_MEMBER, join_path(path, "member"),
                         f"{value['member']!r} is not a member of {value['enum']}")
        else:
            self.add(DataCode.WRONG_TYPE, path, "a union reference has the keys kind and id, or enum and member")

    def union(self, note: dict[str, Any], value: Any, path: str) -> None:
        if not isinstance(value, dict):
            self.add(DataCode.WRONG_TYPE, path, f"expected an object with a type tag, found {type(value).__name__}")
        elif TAG not in value:
            self.add(DataCode.MISSING_FIELD, join_path(path, TAG), f"the {TAG!r} tag is missing")
        elif not (isinstance(value[TAG], str) and value[TAG] in note["of"]):
            self.add(DataCode.UNKNOWN_TAG, join_path(path, TAG), f"{value[TAG]!r} is not one of {', '.join(note['of'])}")
        else:
            self.fields(self.manifest["values"][value[TAG]]["fields"], value, path, TAG)


def check_data(manifest: Manifest, type_name: str, id: str, data: Any) -> tuple[DataProblem, ...]:
    """Check one record's data against a manifest, with no Python classes (P2 for old versions).

    It checks structure and types exactly as ``Codec.decode_fields`` does (the tests prove they agree on every
    kind of problem), but collects every problem instead of stopping at the first. It does not run the
    constraints of the vocabulary, nor the record's own ``__post_init__``; those are the commit's, and the
    migration engine's, to run.

    One difference: a ``set`` whose items are equal only as values (``"1.0"`` and ``"1.00"``) is accepted here
    and refused by the decoder, which sees the numbers.

    Parameters
    ----------
    manifest : Manifest
        A loaded or built manifest.
    type_name : str
        The stable name of the node type.
    id : str
        The record's id (a canonical UUID string).
    data : Any
        The data of the record's fields.

    Returns
    -------
    tuple[DataProblem, ...]
        Every problem, in field order (missing fields, then unknown keys, then the values of the fields); empty
        when the data is well formed.
    """
    checker = _Checker(manifest, type_name, id)
    node = manifest["nodes"].get(type_name)
    if node is None:
        checker.add(DataCode.UNKNOWN_TYPE, "", f"{type_name!r} is not a node type of this manifest")
        return tuple(checker.problems)
    found = check_uuid_text(id)
    if found is not None:
        checker.add(DataCode.BAD_ID, "", found[1])
        return tuple(checker.problems)
    checker.fields(node["fields"], data, "", None)
    return tuple(checker.problems)

