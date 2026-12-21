"""Per-type plans: what the graph needs to know about a node type, worked out once per schema (private).

Reading a declaration (``schema.decl``, ``edges_of``, ``indexed_fields`` ...) at every record of a 20,000-record
commit would repeat the same lookups; a plan holds them in one small object.
"""
from __future__ import annotations

import weakref
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from budgie.graph import fieldtypes as ft
from budgie.graph.edges import Edge
from budgie.graph.nodes import Node, UniqueKey

if TYPE_CHECKING:
    from budgie.graph.schema import Schema

#: Slot of an index: ``(node type, field name)`` for a value index, ``(node type, "#<i>")`` for the ``i``-th
#: unique key. A field name never contains ``#``.
type Slot = tuple[type, str]


def key_slot(cls: type, position: int) -> Slot:
    """The slot of the ``position``-th unique key of a type."""
    return (cls, f"#{position}")


@dataclass(frozen=True, slots=True)
class FieldSpec:
    """One indexed field.

    Attributes
    ----------
    name : str
        The field name.
    many : bool
        The field is a collection: each item is indexed on its own.
    """

    name: str
    many: bool


@dataclass(frozen=True, slots=True)
class TypePlan:
    """What the graph needs of one node type.

    Attributes
    ----------
    cls : type[Node]
        The type.
    edges : tuple[Edge, ...]
        Its reference fields.
    cycle_edges : tuple[Edge, ...]
        The edges whose writes need a run-time cycle search.
    indexed : tuple[FieldSpec, ...]
        The fields indexed by value.
    keys : tuple[UniqueKey, ...]
        The unique keys, at the position that names their slot.
    has_identity : bool
        The id is derived from fields.
    needs_check : bool
        Some constraint may apply to a record of this type (a field or class constraint, or a value type that
        could carry one); when false the constraint check is skipped.
    """

    cls: type[Node]
    edges: tuple[Edge, ...]
    cycle_edges: tuple[Edge, ...]
    indexed: tuple[FieldSpec, ...]
    keys: tuple[UniqueKey, ...]
    has_identity: bool
    needs_check: bool


class Plans:
    """The plans of every node type of a schema."""

    __slots__ = ("by_type", "slots")

    def __init__(self, schema: Schema) -> None:
        self.by_type: dict[type, TypePlan] = {}
        for cls in schema.types:
            decl = schema.decl(cls)
            many = {
                each.name: isinstance(ft.unwrap_optional(each.type)[0], ft.TupleType | ft.FrozenSetType)
                for each in decl.fields
            }
            edges = schema.edges_of(cls)
            needs_check = bool(decl.checks) or any(
                each.constraints or any(isinstance(part, ft.ValueType | ft.ValueUnionType)
                                        for part in ft.walk(each.type))
                for each in decl.fields
            )
            self.by_type[cls] = TypePlan(
                cls, edges, tuple(edge for edge in edges if schema.needs_cycle_check(edge)),
                tuple(FieldSpec(name, many[name]) for name in schema.indexed_fields(cls)),
                decl.unique, bool(decl.identity), needs_check,
            )
        #: Every slot of the index, so an empty graph can start with one empty map for each.
        self.slots: tuple[Slot, ...] = tuple(
            slot
            for cls, plan in self.by_type.items()
            for slot in (*((cls, spec.name) for spec in plan.indexed),
                         *(key_slot(cls, i) for i in range(len(plan.keys))))
        )


_CACHE: weakref.WeakKeyDictionary[Schema, Plans] = weakref.WeakKeyDictionary()


def plans_of(schema: Schema) -> Plans:
    """The plans of a schema, built on first use and kept as long as the schema lives."""
    found = _CACHE.get(schema)
    if found is None:
        found = _CACHE[schema] = Plans(schema)
    return found


def field_values(spec: FieldSpec, record: Any) -> tuple[Any, ...]:
    """The index values of one field of a record: one for a scalar, one per item for a collection.

    Parameters
    ----------
    spec : FieldSpec
        The field.
    record : Any
        A record of the type that declares it.

    Returns
    -------
    tuple[Any, ...]
        The values to index. ``None`` is a value of its own (also for an unset collection); an empty
        collection has none.
    """
    value = getattr(record, spec.name)
    if spec.many and value is not None:
        return tuple(value)
    return (value,)
