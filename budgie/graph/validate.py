"""Checking one record against the constraints its type declares (design 3.12)."""
from __future__ import annotations

import dataclasses
from collections.abc import Iterable
from typing import Any

from budgie.graph import fieldtypes as ft
from budgie.graph.nodes import FieldDecl, Node, describe_node, describe_value
from budgie.graph.violations import Violation


def check_record(record: Node) -> tuple[Violation, ...]:
    """Check a record against its field constraints and class constraints.

    Constraints are also checked on the fields of value types held anywhere inside the record (in a
    value, a tuple, a frozenset or a union of values). Only the declared vocabulary is checked: a check
    written in ``__post_init__`` is not seen here.

    Parameters
    ----------
    record : Node
        Any record of a node class decorated with ``@node``.

    Returns
    -------
    tuple[Violation, ...]
        One violation (``kind="constraint"``) per failed check, ordered by field path then constraint name so
        the result does not depend on set iteration order; empty when the record is valid. ``target`` is the
        constraint's stable name and ``field`` the path of the field (``"constraints[0].lo"``), or ``None``
        for a class constraint.
    """
    decl = describe_node(type(record))
    found: list[Violation] = []
    _fields(decl.fields, record, "", record, found)
    for check in decl.checks:
        message = check.failure(record)
        if message is not None:
            found.append(Violation("constraint", type(record), record.id, None, check.name,
                                   f"{type(record).__qualname__}: {message}"))
    return tuple(sorted(found, key=lambda v: (v.field or "", str(v.target), v.message)))


def _fields(fields: Iterable[FieldDecl], owner: object, prefix: str, root: Node, found: list[Violation]) -> None:
    """Check the fields of ``owner`` (a record or a value inside one) and descend into its values."""
    for each in fields:
        value = getattr(owner, each.name)
        if value is None:
            continue
        path = f"{prefix}{each.name}"
        for constraint in each.constraints:
            message = constraint.failure(value, owner)
            if message is not None:
                found.append(Violation("constraint", type(root), root.id, path, constraint.name,
                                       f"{type(root).__qualname__}.{path} {message}"))
        _descend(each.type, value, path, root, found)


def _descend(ftype: ft.FieldType, value: Any, path: str, root: Node, found: list[Violation]) -> None:
    """Find the value types inside ``value`` and check their fields."""
    base, _ = ft.unwrap_optional(ftype)
    if isinstance(base, ft.ValueType | ft.ValueUnionType):
        if dataclasses.is_dataclass(value) and not isinstance(value, type):
            _fields(describe_value(type(value)).fields, value, f"{path}.", root, found)
    elif isinstance(base, ft.TupleType):
        for position, item in enumerate(value):
            _descend(base.item, item, f"{path}[{position}]", root, found)
    elif isinstance(base, ft.FrozenSetType):
        for item in value:
            # A set has no positions; the path names the set, and the final sort keeps the order stable.
            _descend(base.item, item, f"{path}[*]", root, found)
