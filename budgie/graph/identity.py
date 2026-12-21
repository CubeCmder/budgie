"""Derived identity (design 3.2): the id of a node whose type declares ``identity=(...)``.

The id is ``uuid5(namespace of the type, canonical)``. The canonical form is a JSON array with one element per
identity field in declaration order, so two tuples can never run together (``("ab", "c")`` and
``("a", "bc")`` differ). An element is:

* a reference: ``[namespace of the target type, uuid]``;
* an enum member: ``[namespace of the enum, member name]``;
* a string: its exact text;
* ``None``: ``null``.

Namespaces, not names, stand for types and enums, so renaming a class or an enum changes no id. Renaming an
enum *member* that is in an identity does, and a migration derives the ids again.
"""
from __future__ import annotations

import json
from enum import Enum
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid5

from budgie.graph import fieldtypes as ft
from budgie.graph.ids import Id
from budgie.graph.nodes import Node, describe_node

if TYPE_CHECKING:
    from budgie.graph.schema import Schema


def canonical_identity(schema: Schema, record: Node) -> str:
    """The canonical text that a record's derived id is made from.

    Parameters
    ----------
    schema : Schema
        The schema that holds the namespaces.
    record : Node
        A record of a registered type that declares ``identity=``.

    Returns
    -------
    str
        A compact JSON array, one element per identity field in declaration order.

    Raises
    ------
    ValueError
        When the type has no identity, a reference does not say what it points at, or a value is not
        what the field declares.
    """
    decl = schema.decl(type(record))
    if not decl.identity:
        raise ValueError(f"{type(record).__qualname__} has no identity=; its id is random")
    elements = [_element(schema, record, decl.field(name).type, name) for name in decl.identity]
    try:
        text = json.dumps(elements, separators=(",", ":"), ensure_ascii=False)
        text.encode("utf-8")  # a lone surrogate would fail later, inside uuid5, with a worse message
    except UnicodeEncodeError as error:
        raise ValueError(f"{type(record).__qualname__}: identity text is not valid Unicode") from error
    return text


def derive_id(schema: Schema, record: Node) -> Id[Any]:
    """The id a record must have: ``uuid5(namespace of its type, canonical identity)``.

    Parameters
    ----------
    schema : Schema
        The schema that holds the namespaces.
    record : Node
        A record of a registered type that declares ``identity=``.

    Returns
    -------
    Id[Any]
        The id, of the record's kind. It does not depend on ``record.id``.
    """
    kind = type(record)
    return Id(uuid5(schema.namespace_of(kind), canonical_identity(schema, record)), kind)


def _element(schema: Schema, record: Node, ftype: ft.FieldType, name: str) -> Any:
    """One element of the canonical array, for one identity field."""
    where = f"{type(record).__qualname__}.{name}"
    value = getattr(record, name)
    base, _ = ft.unwrap_optional(ftype)
    if value is None:
        return None
    if isinstance(base, ft.RefType):
        return _reference(schema, base, value, where)
    if isinstance(base, ft.EnumType):
        if not isinstance(value, base.enum):
            raise ValueError(f"{where}: expected a member of {base.enum.__qualname__}, got {value!r}")
        return [str(schema.namespace_of(base.enum)), value.name]
    # The describe step guarantees the only other allowed type is str.
    if not isinstance(value, str):
        raise ValueError(f"{where}: expected str, got {value!r}")
    return value


def _reference(schema: Schema, base: ft.RefType, value: Any, where: str) -> list[str]:
    """A reference (an id or an enum member) as ``[namespace, uuid-or-member-name]``."""
    if isinstance(value, Enum):
        if type(value) not in base.enums:
            raise ValueError(f"{where}: {value!r} is not one of the enums this field may hold")
        return [str(schema.namespace_of(type(value))), value.name]
    if not isinstance(value, UUID):
        raise ValueError(f"{where}: expected an Id, got {value!r}")
    if isinstance(value, Id):
        if value.kind not in base.nodes:
            raise ValueError(f"{where}: {value!r} points at a kind this field cannot hold")
        target = value.kind
    elif len(base.nodes) == 1 and not base.enums:
        target = base.nodes[0]  # a plain UUID in a single-target field: the field says the kind
    else:
        raise ValueError(f"{where}: a union reference needs an Id that carries its kind, got a plain UUID")
    return [str(schema.namespace_of(target)), str(UUID(int=value.int))]
