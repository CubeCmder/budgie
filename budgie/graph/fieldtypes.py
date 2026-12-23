"""The closed model of field types (design 3.11).

A field annotation is turned into a small tree of the classes below. The set is closed: anything the tree
cannot express is refused, with an error that names the class and field. The persistence layer (phase 2)
encodes, decodes and describes in a manifest exactly these shapes and nothing else, so adding a shape is
a change of the encoding's format, never of one schema.

The tree refers to classes (a node type, an enum, a value type), not to stable names: the ``Schema`` maps
them to names. A value type's own fields are not part of the tree (value types may be recursive); read them
with ``describe_value``.

======================  ==============================================  ==================================
Annotation              Tree                                            Notes
======================  ==============================================  ==================================
``str int float bool``  ``ScalarType(kind)``                            kinds ``STR INT FLOAT BOOL``
``Decimal``             ``ScalarType(ScalarKind.DECIMAL)``                       finite only (the encoding checks)
``datetime``            ``ScalarType(ScalarKind.DATETIME)``                      timezone-aware, kept in UTC
``date``, ``UUID``      ``ScalarType(DATE)``, ``ScalarType(UUID)``
``None``                ``ScalarType(ScalarKind.NONE)``
``Ref[A]``              ``RefType((A,), ())``                           one target
``Ref[A] | Ref[B]``     ``RefType((A, B), ())``                         a union reference
``Ref[A] | SomeEnum``   ``RefType((A,), (SomeEnum,))``                  an enum member as a target
an ``Enum``             ``EnumType(cls)``
a frozen dataclass      ``ValueType(cls)``                              holds no references
``A | B`` (values)      ``ValueUnionType((A, B))``                      tagged by stable names when stored
``tuple[T, ...]``       ``TupleType(T)``                                items cannot be optional or collections
``frozenset[T]``        ``FrozenSetType(T)``
``X | None``            ``OptionalType(X)``
======================  ==============================================  ==================================
"""
from __future__ import annotations

import dataclasses
import types
import typing
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any, Final
from uuid import UUID

from budgie.graph.errors import SchemaError
from budgie.graph.refs import Ref

class ScalarKind(Enum):
    """The scalar kinds a field can hold. The values are the names the kernel's own messages use; the manifest has
    its own notation for them (``manifest.type_notation``)."""

    STR = "str"
    INT = "int"
    FLOAT = "float"
    BOOL = "bool"
    NONE = "none"
    DECIMAL = "decimal"
    DATETIME = "datetime"
    DATE = "date"
    UUID = "uuid"


#: Class attribute that marks a node type (set by ``graph.nodes.Node``), so a node class used as a plain
#: field type is refused with advice to write ``Ref[...]``.
NODE_MARKER: Final = "__graph_node__"

#: The scalar annotations and their kinds. ``bool`` is separate from ``int`` and ``datetime`` from
#: ``date`` because the lookup is by identity, never by subclass.
SCALARS: Final[dict[Any, ScalarKind]] = {
    str: ScalarKind.STR, int: ScalarKind.INT, float: ScalarKind.FLOAT, bool: ScalarKind.BOOL,
    type(None): ScalarKind.NONE, Decimal: ScalarKind.DECIMAL, datetime: ScalarKind.DATETIME,
    date: ScalarKind.DATE, UUID: ScalarKind.UUID,
}


class FieldType:
    """Base of the tree nodes. Instances are immutable and hashable."""

    __slots__ = ()

    def children(self) -> tuple[FieldType, ...]:
        """The directly nested field types (empty for a leaf)."""
        return ()


@dataclass(frozen=True, slots=True)
class ScalarType(FieldType):
    """A scalar: ``kind`` is one of ``SCALARS`` values."""

    kind: ScalarKind


@dataclass(frozen=True, slots=True)
class RefType(FieldType):
    """A reference to one or more node types and, optionally, members of enums.

    Attributes
    ----------
    nodes : tuple[type, ...]
        The node types the reference may point at, in the order written.
    enums : tuple[type[Enum], ...]
        Enums whose members may stand in for a node (``Ref[A] | SomeEnum``).
    """

    nodes: tuple[type, ...]
    enums: tuple[type[Enum], ...] = ()

    @property
    def is_union(self) -> bool:
        """True when the stored form must say what the target is (more than one possible kind)."""
        return len(self.nodes) + len(self.enums) > 1


@dataclass(frozen=True, slots=True)
class EnumType(FieldType):
    """A member of one enum, stored by member name."""

    enum: type[Enum]


@dataclass(frozen=True, slots=True)
class ValueType(FieldType):
    """A registered value type: a frozen dataclass that holds no references."""

    cls: type


@dataclass(frozen=True, slots=True)
class ValueUnionType(FieldType):
    """One of several value types, stored with a tag that holds the stable name."""

    members: tuple[type, ...]


@dataclass(frozen=True, slots=True)
class TupleType(FieldType):
    """``tuple[T, ...]``: an ordered, variable-length sequence."""

    item: FieldType

    def children(self) -> tuple[FieldType, ...]:
        return (self.item,)


@dataclass(frozen=True, slots=True)
class FrozenSetType(FieldType):
    """``frozenset[T]``: an unordered set."""

    item: FieldType

    def children(self) -> tuple[FieldType, ...]:
        return (self.item,)


@dataclass(frozen=True, slots=True)
class OptionalType(FieldType):
    """``X | None``: ``inner`` is never itself optional."""

    inner: FieldType

    def children(self) -> tuple[FieldType, ...]:
        return (self.inner,)


def unwrap_optional(ftype: FieldType) -> tuple[FieldType, bool]:
    """Split ``X | None`` into ``(X, True)``; any other type gives ``(ftype, False)``."""
    if isinstance(ftype, OptionalType):
        return ftype.inner, True
    return ftype, False


def walk(ftype: FieldType) -> typing.Iterator[FieldType]:
    """Yield a field type and every type nested in it, outermost first.

    The fields of a value type are not entered; use ``describe_value`` for those.
    """
    yield ftype
    for child in ftype.children():
        yield from walk(child)


def enums_in(ftype: FieldType) -> tuple[type[Enum], ...]:
    """Every enum a field type uses, as a value or as a reference target, without repeats."""
    found: dict[type[Enum], None] = {}
    for part in walk(ftype):
        if isinstance(part, EnumType):
            found[part.enum] = None
        elif isinstance(part, RefType):
            found.update(dict.fromkeys(part.enums))
    return tuple(found)


def nodes_in(ftype: FieldType) -> tuple[type, ...]:
    """Every node type a field type points at, without repeats."""
    found: dict[type, None] = {}
    for part in walk(ftype):
        if isinstance(part, RefType):
            found.update(dict.fromkeys(part.nodes))
    return tuple(found)


def values_in(ftype: FieldType) -> tuple[type, ...]:
    """Every value type a field type holds directly, without repeats."""
    found: dict[type, None] = {}
    for part in walk(ftype):
        if isinstance(part, ValueType):
            found[part.cls] = None
        elif isinstance(part, ValueUnionType):
            found.update(dict.fromkeys(part.members))
    return tuple(found)


def contains_ref(ftype: FieldType) -> bool:
    """True when the type holds a reference anywhere in it."""
    return any(isinstance(part, RefType) for part in walk(ftype))


def _flatten(hint: Any) -> list[Any]:
    """Expand a union and the type aliases (``type X = ...``) inside it into the list of its members.

    ``Ref[...]`` is kept whole: it is itself an alias, but it is the notation of a reference.
    """
    if hint is None:
        return [type(None)]
    if isinstance(hint, typing.TypeAliasType):
        return _flatten(hint.__value__)
    origin = typing.get_origin(hint)
    if origin is typing.Union or origin is types.UnionType:
        out: list[Any] = []
        for arg in typing.get_args(hint):
            out.extend(_flatten(arg))
        return out
    return [hint]


def _is_ref(hint: Any) -> bool:
    """True for ``Ref[T]`` written with an argument."""
    return typing.get_origin(hint) is Ref


def _is_value_class(hint: Any) -> bool:
    """True for a class that can be a value type (a dataclass); frozenness is checked by the caller."""
    return isinstance(hint, type) and dataclasses.is_dataclass(hint)


def parse_type(hint: Any, where: str, *, allow_refs: bool = True) -> FieldType:
    """Turn a resolved annotation into a field type.

    Parameters
    ----------
    hint : Any
        The annotation, with forward references already resolved (``typing.get_type_hints``).
    where : str
        ``"Class.field"``, put at the start of every error.
    allow_refs : bool
        False inside a value type: values hold no references.

    Returns
    -------
    FieldType
        The root of the tree.

    Raises
    ------
    SchemaError
        When the annotation is outside the closed set, with the reason.
    """
    members = _flatten(hint)
    optional = type(None) in members
    members = [m for m in members if m is not type(None)]
    if not members:
        return ScalarType(ScalarKind.NONE)
    inner = _parse_members(members, where, allow_refs)
    return OptionalType(inner) if optional else inner


def _parse_members(members: list[Any], where: str, allow_refs: bool) -> FieldType:
    """Parse the non-None members of a (possibly one-member) union."""
    if len(members) == 1:
        collection = _parse_collection(members[0], where, allow_refs)
        if collection is not None:
            return collection
    for member in members:
        if getattr(member, NODE_MARKER, False):
            raise SchemaError(f"{where}: a node type is held by reference; write Ref[{_name(member)}]")
    refs = [m for m in members if _is_ref(m)]
    enums = [m for m in members if isinstance(m, type) and issubclass(m, Enum)]
    values = [m for m in members if m not in refs and m not in enums and _is_value_class(m)]
    scalars = [m for m in members if m not in refs and m not in enums and m not in values]
    if refs:
        if not allow_refs:
            raise SchemaError(f"{where}: a value type holds no references; make it a node, or keep the "
                              f"reference in the node that owns the value")
        if scalars or values:
            raise SchemaError(f"{where}: a reference can be combined only with other references, an enum "
                              f"and None, not with {_names(scalars + values)}")
        targets = tuple(_ref_target(m, where) for m in refs)
        if len(set(targets)) != len(targets):
            raise SchemaError(f"{where}: the same type is referenced twice in one union")
        return RefType(targets, tuple(enums))
    if enums:
        if scalars or values or len(enums) > 1:
            raise SchemaError(f"{where}: an enum cannot be combined with {_names(scalars + values + enums[1:])}"
                              f" unless the union also holds a Ref[...]")
        return EnumType(enums[0])
    if values:
        if scalars:
            raise SchemaError(f"{where}: value types cannot be combined with {_names(scalars)}")
        for cls in values:
            _require_frozen(cls, where)
        return ValueType(values[0]) if len(values) == 1 else ValueUnionType(tuple(values))
    if len(scalars) != 1:
        raise SchemaError(f"{where}: a union of {_names(scalars)} is not a field type; unions are allowed "
                          f"only of references, of value types, or with None")
    kind = SCALARS.get(scalars[0])
    if kind is None:
        raise SchemaError(f"{where}: {_name(scalars[0])} is not a field type (use str, int, float, bool, "
                          f"Decimal, datetime, date, UUID, Ref[...], an Enum, a frozen dataclass, "
                          f"tuple[T, ...], frozenset[T] or X | None)")
    return ScalarType(kind)


def _parse_collection(hint: Any, where: str, allow_refs: bool) -> FieldType | None:
    """Parse ``tuple[T, ...]`` or ``frozenset[T]``; ``None`` when the hint is not a collection."""
    base = typing.get_origin(hint) or hint
    if base not in (tuple, frozenset, list, set, dict):
        return None
    args = typing.get_args(hint)
    if base is tuple:
        if len(args) != 2 or args[1] is not Ellipsis:
            raise SchemaError(f"{where}: only tuple[T, ...] is a field type, not {hint}")
    elif base is frozenset:
        if len(args) != 1:
            raise SchemaError(f"{where}: write frozenset[T] with its item type")
    else:
        raise SchemaError(f"{where}: {hint} is not a field type; use tuple[T, ...] or frozenset[T] "
                          f"(a stored collection must be immutable)")
    item = parse_type(args[0], f"{where}[]", allow_refs=allow_refs)
    if isinstance(item, OptionalType):
        raise SchemaError(f"{where}: the items of a collection cannot be optional")
    if isinstance(item, TupleType | FrozenSetType):
        raise SchemaError(f"{where}: a collection of collections is not a field type")
    return TupleType(item) if base is tuple else FrozenSetType(item)


def _ref_target(hint: Any, where: str) -> type:
    """The class inside ``Ref[T]``."""
    (target,) = typing.get_args(hint)
    if not isinstance(target, type):
        raise SchemaError(f"{where}: Ref[...] must name a node class, not {target!r}")
    return target


def _require_frozen(cls: type, where: str) -> None:
    """Refuse a value type that is not a frozen dataclass."""
    params = getattr(cls, "__dataclass_params__", None)
    if params is None or not params.frozen:
        raise SchemaError(f"{where}: value type {cls.__qualname__} must be a frozen dataclass")


def _name(thing: Any) -> str:
    """A short name for an error message."""
    return getattr(thing, "__qualname__", None) or repr(thing)


def _names(things: list[Any]) -> str:
    """Several names for an error message."""
    return ", ".join(_name(t) for t in things)
