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

Two paths make the same id. ``canonical_identity`` and ``derive_id_reference`` are the *reference*: plain, fully
checked, and the source of every error message. ``compile_deriver`` builds, once per node type when the schema
is made, a *fast* function that writes the same text with string concatenation (no ``json.dumps``, no
per-record schema lookups) and hashes it the way ``uuid5`` does. The fast path handles only the well-formed
case; for anything else (a wrong value, a lone surrogate) it hands the record to the reference, which raises
the usual error. A test compares both on many random records.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from enum import Enum
from hashlib import sha1
from json.encoder import encode_basestring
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


def derive_id_reference(schema: Schema, record: Node) -> Id[Any]:
    """The id a record must have, by the plain path: ``uuid5(namespace of its type, canonical identity)``.

    This is the specification that ``compile_deriver`` must match bit for bit; the kernel uses the fast path.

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


# The bits that ``uuid.UUID(bytes=..., version=5)`` sets: the RFC 4122 variant (top two bits of byte 8) and
# version 5 (top four bits of byte 6). Everything else of the digest is kept.
_KEEP_VARIANT_VERSION = ~((0xC000 << 48) | (0xF000 << 64))
_VARIANT_RFC_4122 = 0x8000 << 48
_VERSION_5 = 5 << 76


# ---- the fast path ------------------------------------------------------------------------------------

#: An encoder of one identity value to its element of the canonical array, or ``None`` when the value is
#: not the well-formed case (the caller then uses the reference path, which says what is wrong).
type _Encoder = Callable[[Any], str | None]


def _string_encoder(value: Any) -> str | None:
    """A string element. ``encode_basestring`` is what ``json.dumps(ensure_ascii=False)`` itself calls for text."""
    if value is None:
        return "null"
    return encode_basestring(value) if isinstance(value, str) else None


def _enum_encoder(schema: Schema, base: ft.EnumType) -> _Encoder:
    """The element of an enum field: ``["namespace","MEMBER"]``, with the text of each member made once."""
    head = f'["{schema.namespace_of(base.enum)}",'
    members = {member: head + encode_basestring(member.name) + "]" for member in base.enum}

    def encode(value: Any) -> str | None:
        if value is None:
            return "null"
        return members.get(value) if isinstance(value, base.enum) else None

    return encode


def _reference_encoder(schema: Schema, base: ft.RefType) -> _Encoder:
    """The element of a reference field: ``["namespace","uuid"]`` or ``["namespace of the enum","MEMBER"]``."""
    node_heads = {kind: f'["{schema.namespace_of(kind)}","' for kind in base.nodes}
    enum_heads = {enum: f'["{schema.namespace_of(enum)}",' for enum in base.enums}
    # A plain UUID is accepted when the field has exactly one possible target: the field says the kind.
    plain_head = node_heads[base.nodes[0]] if len(base.nodes) == 1 and not base.enums else None

    def encode(value: Any) -> str | None:
        if value is None:
            return "null"
        if isinstance(value, Id):  # the usual case: the id says what it refers to
            head = node_heads.get(value.kind)
            if head is None:
                return None
            h = f"{value.int:032x}"  # ``uuid_text`` written out: this runs once per record of a load
            return f'{head}{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}"]'
        if isinstance(value, UUID):
            return None if plain_head is None else f'{plain_head}{uuid_text(value.int)}"]'
        if isinstance(value, Enum):
            head = enum_heads.get(type(value))
            return None if head is None else head + encode_basestring(value.name) + "]"
        return None

    return encode


def uuid_text(number: int) -> str:
    """The canonical text of a UUID number: what ``str(UUID(int=number))`` gives, one call shorter.

    Parameters
    ----------
    number : int
        The identifier as an integer, ``0 <= number < 2**128``.

    Returns
    -------
    str
        Lower case, hyphenated (8-4-4-4-12).
    """
    h = f"{number:032x}"
    return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}"


def compile_deriver(schema: Schema, cls: type[Node]) -> Callable[[Node], Id[Any]]:
    """Build the fast function that derives the id of a record of one node type.

    Parameters
    ----------
    schema : Schema
        The schema that holds the namespaces; the type's identity fields and their types are read from it.
    cls : type[Node]
        A registered node type that declares ``identity=``.

    Returns
    -------
    Callable[[Node], Id[Any]]
        A function from a record of ``cls`` to the same ``Id`` that ``derive_id_reference`` gives, raising
        the same ``ValueError`` for a record that is not well formed.
    """
    number_of = compile_number_deriver(schema, cls)

    def derive(record: Node) -> Id[Any]:
        return Id.from_int(number_of(record), cls)

    return derive


def compile_number_deriver(schema: Schema, cls: type[Node]) -> Callable[[Node], int]:
    """Build the fast function that derives the id of a record as a number, without making an ``Id``.

    Checking the id of a record that was read from a file only needs to compare numbers, and an ``Id`` made to be
    compared and thrown away is most of the cost of the check. ``compile_deriver`` is this function plus the ``Id``.

    Parameters
    ----------
    schema : Schema
        The schema that holds the namespaces; the type's identity fields and their types are read from it.
    cls : type[Node]
        A registered node type that declares ``identity=``.

    Returns
    -------
    Callable[[Node], int]
        A function from a record of ``cls`` to the 128-bit number of the id ``derive_id_reference`` gives,
        raising the same ``ValueError`` for a record that is not well formed.
    """
    decl = schema.decl(cls)
    names = decl.identity
    encoders: list[_Encoder] = []
    for name in names:
        base, _ = ft.unwrap_optional(decl.field(name).type)
        if isinstance(base, ft.RefType):
            encoders.append(_reference_encoder(schema, base))
        elif isinstance(base, ft.EnumType):
            encoders.append(_enum_encoder(schema, base))
        else:
            encoders.append(_string_encoder)
    pairs = tuple(zip(names, encoders))
    namespace = schema.namespace_of(cls).bytes  # what uuid5 puts in front of the name

    if len(pairs) == 1:
        (only_name, only_encode), = pairs

        def derive_one(record: Node) -> int:
            # One identity field (a link node): no list and no join.
            text = only_encode(getattr(record, only_name))
            if text is None:
                return derive_id_reference(schema, record).int
            try:
                data = f"[{text}]".encode("utf-8")
            except UnicodeEncodeError:  # a lone surrogate: the reference raises the clear error
                return derive_id_reference(schema, record).int
            number = int.from_bytes(sha1(namespace + data).digest()[:16])
            return (number & _KEEP_VARIANT_VERSION) | _VARIANT_RFC_4122 | _VERSION_5

        return derive_one

    def derive(record: Node) -> int:
        texts: list[str] = []
        for name, encode in pairs:
            text = encode(getattr(record, name))
            if text is None:
                return derive_id_reference(schema, record).int
            texts.append(text)
        try:
            data = ",".join(texts).join("[]").encode("utf-8")
        except UnicodeEncodeError:  # a lone surrogate: the reference raises the clear error
            return derive_id_reference(schema, record).int
        # uuid5 is exactly this: SHA-1 of namespace and name, 16 bytes, version 5.
        number = int.from_bytes(sha1(namespace + data).digest()[:16])
        return (number & _KEEP_VARIANT_VERSION) | _VARIANT_RFC_4122 | _VERSION_5

    return derive
