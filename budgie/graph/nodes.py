"""Node types: the ``Node`` base, the ``@node`` decorator and the per-class declaration (``NodeDecl``).

A node class states domain facts only: its fields, its references (``Ref[T]``), ``identity=`` and ``unique=``,
and field constraints. It holds no persistence hints. The classes here read a class once into a
``NodeDecl`` / ``ValueDecl`` (cached) that the ``Schema`` validates and that the encoding and manifest of
phase 2 are built on.

Every record has an ``id``. A node with no ``identity=`` gets a random one when it is built. A node with
``identity=`` gets a *derived* one, which needs the namespaces of the schema: until
``Schema.complete(record)`` (or a commit) fills it in, ``record.id.assigned`` is false.
"""
from __future__ import annotations

import annotationlib
import dataclasses
import typing
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import Enum
from functools import cache
from typing import Any, ClassVar, dataclass_transform
from uuid import UUID

from budgie.graph import fieldtypes as ft
from budgie.graph.constraints import ClassConstraint, Constraint, FieldConstraint
from budgie.graph.errors import SchemaError
from budgie.graph.ids import Id
from budgie.graph.normalizers import Norm, Normalizer, get_normalizer
from budgie.graph.refs import ON_DELETE_KEY, OnDelete, ref

#: Metadata key under which ``field(check=...)`` records its constraints on a dataclass field.
CHECK_KEY = "graph.check"
#: The name of the id field every node has. It is not a declared field of the schema.
ID_FIELD = "id"


def field(
    *,
    check: FieldConstraint | Sequence[FieldConstraint] = (),
    default: Any = dataclasses.MISSING,
    default_factory: Any = dataclasses.MISSING,
) -> Any:
    """Declare a field with constraints from the closed vocabulary (``constraints``).

    Parameters
    ----------
    check : FieldConstraint | Sequence[FieldConstraint]
        One constraint or several, such as ``positive`` or ``ordered_before("max_amount")``. A class-level
        constraint (``exactly_one_of``) is refused here: it goes to the class keyword ``checks=``.
    default : Any
        The default value, as for ``dataclasses.field``; absent means the field is required.
    default_factory : Any
        A zero-argument factory for the default.

    Returns
    -------
    Any
        A dataclass field; typed ``Any`` so the annotation decides the type.
    """
    checks = (check,) if isinstance(check, Constraint) else tuple(check)
    for each in checks:
        if not isinstance(each, FieldConstraint):
            raise TypeError(f"field(check=...) takes constraints of the vocabulary that apply to one field, "
                            f"not {each!r}")
    return dataclasses.field(default=default, default_factory=default_factory, metadata={CHECK_KEY: checks})


# ---- the declaration of one class -------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class FieldDecl:
    """One declared field of a node or value type.

    Attributes
    ----------
    name : str
        The field name.
    type : ft.FieldType
        The tree of its type (see ``fieldtypes``).
    constraints : tuple[FieldConstraint, ...]
        The checks from ``field(check=...)``, in the order written.
    on_delete : OnDelete | None
        The override from ``ref(on_delete=...)``, or ``None`` when the policy is derived.
    has_default : bool
        Whether a default value or factory exists (the field may be left out when constructing).
    """

    name: str
    type: ft.FieldType
    constraints: tuple[FieldConstraint, ...]
    on_delete: OnDelete | None
    has_default: bool


@dataclass(frozen=True, slots=True)
class KeyPart:
    """One field of a unique key and the normalizer applied to it (``None`` for the plain value)."""

    field: str
    normalizer: Normalizer | None = None


@dataclass(frozen=True, slots=True)
class UniqueKey:
    """A set of fields whose combined (normalized) values must not repeat among the nodes of a type."""

    parts: tuple[KeyPart, ...]

    @property
    def fields(self) -> tuple[str, ...]:
        """The names of the fields in the key, in order."""
        return tuple(part.field for part in self.parts)

    def of_values(self, values: Mapping[str, Any]) -> tuple[Any, ...]:
        """The key for given field values (what ``of`` would give for a record that holds them).

        Parameters
        ----------
        values : Mapping[str, Any]
            One value for each field of the key, by field name; ``None`` stays ``None``.

        Returns
        -------
        tuple[Any, ...]
            One entry per part, each through its normalizer, so ``"CHEQUING "`` finds ``"chequing"``.
        """
        return tuple(
            part.normalizer.apply(values[part.field])
            if part.normalizer and values[part.field] is not None else values[part.field]
            for part in self.parts
        )

    def of(self, record: object) -> tuple[Any, ...]:
        """The key of a record: the values of its fields, each through its normalizer.

        Parameters
        ----------
        record : object
            A record of the type that declared the key.

        Returns
        -------
        tuple[Any, ...]
            One entry per part. ``None`` stays ``None`` (an unset owner is a value of its own).
        """
        out: list[Any] = []
        for part in self.parts:
            value = getattr(record, part.field)
            out.append(part.normalizer.apply(value) if part.normalizer and value is not None else value)
        return tuple(out)


@dataclass(frozen=True, slots=True)
class NodeDecl:
    """Everything a node class declares, resolved and checked on its own (not against a schema).

    Attributes
    ----------
    cls : type[Node]
        The class.
    fields : tuple[FieldDecl, ...]
        The declared fields in declaration order, without ``id``.
    identity : tuple[str, ...]
        Names of the identity fields; empty means a random id.
    unique : tuple[UniqueKey, ...]
        The unique keys.
    checks : tuple[ClassConstraint, ...]
        Class-level constraints.
    """

    cls: type[Node]
    fields: tuple[FieldDecl, ...]
    identity: tuple[str, ...]
    unique: tuple[UniqueKey, ...]
    checks: tuple[ClassConstraint, ...]

    def field(self, name: str) -> FieldDecl:
        """The declaration of one field; ``KeyError`` when the class has none by that name."""
        for each in self.fields:
            if each.name == name:
                return each
        raise KeyError(f"{self.cls.__qualname__} has no field {name!r}")


@dataclass(frozen=True, slots=True)
class ValueDecl:
    """Everything a value type (a frozen dataclass that holds no references) declares."""

    cls: type
    fields: tuple[FieldDecl, ...]


# ---- the base class and decorator ---------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class _NodeArgs:
    """The class keywords of one node class, as written."""

    identity: tuple[str, ...]
    unique: tuple[tuple[str | Norm, ...], ...]
    checks: tuple[ClassConstraint, ...]


@dataclass(frozen=True, slots=True)
class Node:
    """Base of every node type.

    Subclass it, decorate the subclass with ``@node`` and give the class keywords ``identity=(...)``,
    ``unique=[...]`` and ``checks=[...]`` when needed. A node cannot subclass another node: the model is
    flat, shared behaviour goes in functions.

    If a subclass defines ``__post_init__`` it must call ``Node.__post_init__(self)`` first (the id is
    settled there). Zero-argument ``super()`` does not work in a slotted dataclass.

    ``id`` is keyword-only by default. A class may instead restate it as its **first** field, required and
    positional (``id: UUID`` before the other fields), so that ``Account(account_id, "Chequing")`` builds; this
    is how a model that always took its id first keeps its constructors when it moves onto the kernel.

    Attributes
    ----------
    id : Id[Any]
        The record's id. Random when the type has no identity; the unassigned placeholder (see
        ``Id.assigned``) until ``Schema.complete`` fills it in when the type has one. It may be given
        explicitly (decoding, tests); a plain UUID is given the type's kind.
    """

    id: Id[Any] = dataclasses.field(default=Id.unassigned(object), kw_only=True)

    __graph_node__: ClassVar[bool] = True
    __node_args__: ClassVar[_NodeArgs | None] = None

    def __init_subclass__(
        cls,
        *,
        identity: Sequence[str] | None = None,
        unique: Sequence[Sequence[str | Norm]] | None = None,
        checks: Sequence[ClassConstraint] | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init_subclass__(**kwargs)
        for base in cls.__bases__:
            if base is not Node and issubclass(base, Node):
                raise TypeError(f"{cls.__qualname__}: a node type cannot subclass another node type "
                                f"({base.__qualname__}); the model is flat")
        given = identity is not None or unique is not None or checks is not None
        if "__node_args__" in cls.__dict__ and not given:
            # @node(slots=True) rebuilds the class without its keywords; the first pass already stored them.
            return
        cls.__node_args__ = _NodeArgs(
            _names(identity, cls, "identity"),
            tuple(_unique_key(entry, cls) for entry in (unique or ())),
            _class_checks(checks, cls),
        )

    def __post_init__(self) -> None:
        kind = type(self)
        args = kind.__node_args__
        if args is None:
            raise TypeError(f"{kind.__qualname__} is not decorated with @node")
        current: Any = self.id
        if type(current) is Id and current.int and current.kind is kind:
            return  # settled already: an assigned id of this kind (decoding and ``replace`` hand records one)
        if isinstance(current, UUID) and not isinstance(current, Id):
            current = Id(current, kind)  # a plain UUID (decoding, tests) is given the type's kind
        elif not isinstance(current, Id):
            raise TypeError(f"id must be an Id or a UUID, not {current!r}")
        if current.assigned:
            if current.kind is not kind:
                raise TypeError(f"{kind.__qualname__} given an id of kind {current.kind.__qualname__}")
            object.__setattr__(self, ID_FIELD, current)
        else:
            # A random id now, or the placeholder of the right kind until the schema derives the id.
            object.__setattr__(self, ID_FIELD, Id.unassigned(kind) if args.identity else Id.new(kind))


@dataclass_transform(frozen_default=True, field_specifiers=(field, ref))
def node[C: type[Node]](cls: C) -> C:
    """Make a ``Node`` subclass a frozen, slotted dataclass that may be built with positional arguments.

    Parameters
    ----------
    cls : type[Node]
        The class to decorate.

    Returns
    -------
    type[Node]
        The dataclass (a new class, because of the slots).
    """
    if not (isinstance(cls, type) and issubclass(cls, Node)):
        raise TypeError("@node decorates a subclass of Node")
    own = annotationlib.get_annotations(cls, format=annotationlib.Format.FORWARDREF)
    if ID_FIELD in own:
        # A class may restate ``id`` as its first, required, positional field, so that ``Account(account_id, name)``
        # builds as it always did. Anything else with that name would hide the record's identifier.
        if next(iter(own)) != ID_FIELD or ID_FIELD in cls.__dict__:
            raise TypeError(f"{cls.__qualname__}: 'id' is reserved for the record's identifier; a class may declare "
                            f"it only as its first field, without a default")
    return dataclasses.dataclass(frozen=True, slots=True)(cls)  # type: ignore[return-value]


def _names(value: Sequence[str] | None, cls: type, keyword: str) -> tuple[str, ...]:
    """Check a class keyword that is a list of field names."""
    if value is None:
        return ()
    if isinstance(value, str) or not all(isinstance(each, str) for each in value):
        raise TypeError(f"{cls.__qualname__}: {keyword}= takes a tuple of field names")
    return tuple(value)


def _unique_key(entry: Sequence[str | Norm], cls: type) -> tuple[str | Norm, ...]:
    """Check one key of ``unique=``: a tuple of field names and ``norm(...)`` parts."""
    if isinstance(entry, str) or not entry or not all(isinstance(part, str | Norm) for part in entry):
        raise TypeError(f"{cls.__qualname__}: each unique= key is a tuple of field names and norm(field, name) "
                        f"parts (a function is not accepted: normalizers are a closed registry)")
    return tuple(entry)


def _class_checks(value: Sequence[ClassConstraint] | None, cls: type) -> tuple[ClassConstraint, ...]:
    """Check the class keyword ``checks=``."""
    out = tuple(value or ())
    if not all(isinstance(each, ClassConstraint) for each in out):
        raise TypeError(f"{cls.__qualname__}: checks= takes class-level constraints such as exactly_one_of(...)")
    return out


# ---- reading a class ----------------------------------------------------------------------------------

def _declared_fields(cls: type, *, allow_refs: bool, skip_id: bool) -> tuple[FieldDecl, ...]:
    """Resolve the annotations of a dataclass into ``FieldDecl``s, naming the class and field on any error."""
    # "in cls.__dict__": a subclass that skipped @node still inherits its base's dataclass fields.
    if "__dataclass_fields__" not in cls.__dict__:
        raise SchemaError(f"{cls.__qualname__} is not a dataclass (did you forget @node?)")
    try:
        hints = typing.get_type_hints(cls)
    except NameError as error:
        raise SchemaError(f"{cls.__qualname__}: cannot resolve an annotation ({error}); define the "
                          f"names it uses at module level") from error
    out: list[FieldDecl] = []
    for each in dataclasses.fields(cls):
        if skip_id and each.name == ID_FIELD:
            continue  # the record's own id is not a declared field
        where = f"{cls.__qualname__}.{each.name}"
        ftype = ft.parse_type(hints[each.name], where, allow_refs=allow_refs)
        constraints: tuple[FieldConstraint, ...] = each.metadata.get(CHECK_KEY, ())
        for constraint in constraints:
            _check_applies(constraint, ftype, where)
        on_delete: OnDelete | None = each.metadata.get(ON_DELETE_KEY)
        if on_delete is not None and not ft.contains_ref(ftype):
            raise SchemaError(f"{where}: ref(on_delete=...) on a field that holds no reference")
        has_default = each.default is not dataclasses.MISSING or each.default_factory is not dataclasses.MISSING
        out.append(FieldDecl(each.name, ftype, constraints, on_delete, has_default))
    return tuple(out)


def _check_applies(constraint: FieldConstraint, ftype: ft.FieldType, where: str) -> None:
    """Refuse a constraint on a field type it is not defined for."""
    base, _ = ft.unwrap_optional(ftype)
    if not (isinstance(base, ft.ScalarType) and base.kind in constraint.applies_to):
        raise SchemaError(f"{where}: {constraint.name} applies to {', '.join(sorted(each.value for each in constraint.applies_to))} "
                          f"fields, not to {_describe(ftype)}")


def _describe(ftype: ft.FieldType) -> str:
    """A short phrase for an error message."""
    base, optional = ft.unwrap_optional(ftype)
    text = base.kind.value if isinstance(base, ft.ScalarType) else type(base).__name__.removesuffix("Type").lower()
    return f"{text} or None" if optional else text


def _check_siblings(cls: type, fields: tuple[FieldDecl, ...]) -> None:
    """Check that the sibling fields a constraint reads exist and are of a comparable kind."""
    by_name = {each.name: each for each in fields}
    for each in fields:
        for constraint in each.constraints:
            for sibling in constraint.siblings():
                other = by_name.get(sibling)
                where = f"{cls.__qualname__}.{each.name}"
                if other is None:
                    raise SchemaError(f"{where}: {constraint.name}({sibling!r}) names a field the class lacks")
                mine, _ = ft.unwrap_optional(each.type)
                theirs, _ = ft.unwrap_optional(other.type)
                if mine != theirs:
                    raise SchemaError(f"{where}: {constraint.name}({sibling!r}) compares fields of "
                                      f"different types ({_describe(each.type)} and {_describe(other.type)})")


@cache
def describe_value(cls: type) -> ValueDecl:
    """Read a value type (a frozen dataclass that holds no references).

    Parameters
    ----------
    cls : type
        The value class.

    Returns
    -------
    ValueDecl
        Its fields with their type trees and constraints.

    Raises
    ------
    SchemaError
        When it is not a frozen dataclass or a field is outside the closed set of field types.
    """
    ft._require_frozen(cls, cls.__qualname__)
    fields = _declared_fields(cls, allow_refs=False, skip_id=False)
    _check_siblings(cls, fields)
    return ValueDecl(cls, fields)


def _identity_allowed(ftype: ft.FieldType) -> bool:
    """Identity fields are references, enums or text (each possibly None), so no canonicalizer is needed."""
    base, _ = ft.unwrap_optional(ftype)
    return isinstance(base, ft.RefType | ft.EnumType) or (isinstance(base, ft.ScalarType) and base.kind is ft.ScalarKind.STR)


_NODE_DECLS: dict[type, NodeDecl] = {}


def describe_node(cls: type[Node]) -> NodeDecl:
    """Read a node class: fields, identity, unique keys and constraints, each checked on its own.

    Parameters
    ----------
    cls : type[Node]
        A class decorated with ``@node``.

    Returns
    -------
    NodeDecl
        The declaration. It is cached per class.

    Raises
    ------
    SchemaError
        With the class and field, when anything is outside the closed model: an unknown field type, a
        constraint on the wrong type, an identity field that is not a reference, enum or ``str``, a unique
        key on a missing field or an unknown normalizer.
    """
    cached = _NODE_DECLS.get(cls)
    if cached is None:
        cached = _NODE_DECLS[cls] = _describe_node(cls)
    return cached


def _describe_node(cls: type[Node]) -> NodeDecl:
    """Uncached body of ``describe_node``."""
    if not (isinstance(cls, type) and issubclass(cls, Node)) or cls.__node_args__ is None:
        raise SchemaError(f"{getattr(cls, '__qualname__', cls)} is not a node type")
    args = cls.__node_args__
    fields = _declared_fields(cls, allow_refs=True, skip_id=True)
    _check_siblings(cls, fields)
    by_name = {each.name: each for each in fields}
    name = cls.__qualname__

    if len(set(args.identity)) != len(args.identity):
        raise SchemaError(f"{name}: identity names a field twice")
    for ident in args.identity:
        found = by_name.get(ident)
        if found is None:
            raise SchemaError(f"{name}: identity names {ident!r}, which is not a field")
        if not _identity_allowed(found.type):
            raise SchemaError(f"{name}.{ident}: an identity field must be a reference, an enum or a str "
                              f"(it is {_describe(found.type)}); numbers, dates and values have no canonical "
                              f"text")

    unique: list[UniqueKey] = []
    for key in args.unique:
        parts: list[KeyPart] = []
        for part in key:
            field_name, normalizer = (part.field, part.normalizer) if isinstance(part, Norm) else (part, None)
            found = by_name.get(field_name)
            if found is None:
                raise SchemaError(f"{name}: unique key names {field_name!r}, which is not a field")
            resolved = get_normalizer(normalizer) if normalizer is not None else None
            if resolved is not None:
                base, _ = ft.unwrap_optional(found.type)
                if not (isinstance(base, ft.ScalarType) and base.kind is ft.ScalarKind.STR):
                    raise SchemaError(f"{name}.{field_name}: a normalizer applies to str fields, not to "
                                      f"{_describe(found.type)}")
            parts.append(KeyPart(field_name, resolved))
        if len({p.field for p in parts}) != len(parts):
            raise SchemaError(f"{name}: a unique key names a field twice")
        unique.append(UniqueKey(tuple(parts)))

    for check in args.checks:
        for named in check.fields():
            if named not in by_name:
                raise SchemaError(f"{name}: {check.name} names {named!r}, which is not a field")
    return NodeDecl(cls, fields, args.identity, tuple(unique), args.checks)


def enum_member_names(enum: type[Enum]) -> tuple[str, ...]:
    """The canonical member names of an enum in declaration order (an alias is not listed again)."""
    return tuple(name for name, member in enum.__members__.items() if member.name == name)
