"""The encoding: one record becomes one deterministic text, and back (design 3.11).

Three levels, each the input of the next:

* **record** -- a node or value instance of the schema's classes.
* **data** -- a plain ``dict`` of JSON values (``str``, ``int``, ``float``, ``bool``, ``None``, ``list``,
  ``dict``): the record's fields by name, each in the encoding below. **This is the migration surface**: a
  migration step (part 2) reads and writes data and never imports a schema class. The record's id is not a
  field of the data; it travels beside it (the ``id`` column of the container).
* **text** -- the canonical JSON of the data: keys sorted, no spaces, ASCII only, no NaN. The same record always
  gives the same bytes, whatever the order of the fields in the class.

======================  ===============================================================================
Field type              Encoding (data level)
======================  ===============================================================================
``str int bool None``   the JSON scalar (``int`` is never a ``bool``)
``float``               a finite JSON number (an ``int`` is accepted and becomes a float)
``Decimal``             a string, exactly as stored (``"1.00"`` stays ``"1.00"``); finite only
``datetime``            an ISO 8601 string in UTC (``"2026-01-01T00:00:00+00:00"``); aware only
``date``                an ISO 8601 string (``"2026-01-01"``)
``UUID``, ``Ref[T]``    the canonical lower case UUID string
union reference         ``{"kind": <stable name>, "id": <uuid>}`` or ``{"enum": <stable name>,
                        "member": <member name>}``
an enum                 the member *name* (an alias is stored as its canonical member)
a value type            an object with every one of its fields
union of value types    the same object plus ``"type": <stable name>`` (a union member may not have a field
                        called ``type``)
``tuple[T, ...]``       an array
``frozenset[T]``        an array of the encoded items, sorted by their canonical text; no repeats
``X | None``            the encoding of ``X``, or ``null``
======================  ===============================================================================

Decoding is strict. A missing field, an unknown key, a value of the wrong type, a non-finite number, a naive
datetime, an unknown tag, member or kind: each raises ``EncodingError`` that names the type, the id and the
field path. Nothing is dropped silently. A value the class itself refuses (its ``__post_init__`` raises) is
reported the same way (``DataCode.REJECTED``). Duplicate keys in a JSON object are not detected (the last wins,
as in ``json``); the container writes canonical text, so only a hand-edited file has them.

The record-free check of data against a manifest is ``manifest.check_data``; the tests prove that it and this
decoder agree.
"""
from __future__ import annotations

import dataclasses
import inspect
import json
import math
import re
import weakref
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any, Final
from uuid import UUID

from budgie.graph import fieldtypes as ft
from budgie.graph.errors import SchemaError
from budgie.graph.ids import Id, id_from_int
from budgie.graph.fieldtypes import ScalarKind
from budgie.graph.violations import DataCode
from budgie.graph.nodes import Node, enum_member_names
from budgie.graph.schema import Schema

__all__ = [
    "Codec", "DataProblem", "EncodingError", "FORMAT", "KindOf", "TAG", "canonical_json", "check_scalar",
    "check_uuid_text", "codec_of", "decode_scalar", "describe_problem", "from_json", "join_path",
]

#: The version of this encoding and of the manifest notation (the ``format`` of a manifest and of a file). A new
#: field type, or a change of any line of the table above, is a new number.
FORMAT: Final = 1

#: Name of the tag that a union of value types adds to the object of its member.
TAG: Final = "type"

type KindOf = Callable[[UUID], type | None]
type _Enc = Callable[[Any, KindOf | None], Any]
type _Dec = Callable[[Any], Any]

_UUID_TEXT = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_DECIMAL_TEXT = re.compile(r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
_NON_FINITE = re.compile(r"[+-]?(?:nan|snan|inf|infinity)", re.IGNORECASE)

_DUMPS = json.JSONEncoder(sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode


def _no_constant(name: str) -> Any:
    """``json`` hook that refuses the non-standard tokens ``NaN``, ``Infinity`` and ``-Infinity``."""
    raise ValueError(f"{name} is not valid JSON")


_LOADS = json.JSONDecoder(parse_constant=_no_constant).decode


def canonical_json(data: Any) -> str:
    """The canonical text of JSON-ready data.

    Parameters
    ----------
    data : Any
        ``str``, ``int``, ``float`` (finite), ``bool``, ``None``, ``list`` and ``dict`` with ``str`` keys, nested.

    Returns
    -------
    str
        Keys sorted, separators ``,`` and ``:`` with no spaces, every non-ASCII character escaped. Equal data
        gives equal text, and the text parses back to equal data.

    Raises
    ------
    ValueError
        On NaN or an infinity.
    TypeError
        On a value JSON cannot hold.
    """
    return _DUMPS(data)


def from_json(text: str) -> Any:
    """Parse JSON text into data (the inverse of ``canonical_json``).

    Parameters
    ----------
    text : str
        JSON text. ``NaN`` and ``Infinity`` tokens are refused.

    Returns
    -------
    Any
        The data: ``dict``, ``list``, ``str``, ``int``, ``float``, ``bool`` or ``None``.

    Raises
    ------
    ValueError
        When the text is not valid JSON (``json.JSONDecodeError`` is a ``ValueError``).
    """
    return _LOADS(text)


# ---- errors -----------------------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class DataProblem:
    """One reason a record or its data is refused, as data.

    Attributes
    ----------
    code : DataCode
        Why the data is refused.
    type_name : str
        The stable name of the node type (``"?"`` when it is not known).
    id : str
        The record's id as text (``""`` when there is none).
    field : str
        The path of the field inside the record (``"amount"``, ``"spec.parts[0].pattern"``); empty when the
        problem concerns the record as a whole.
    detail : str
        What is wrong, as a phrase that goes after the type, id and field.
    """

    code: DataCode
    type_name: str
    id: str
    field: str
    detail: str

    def render(self) -> str:
        """One sentence, made from the problem's own fields: the type, id and field, then what is wrong."""
        where = f"{self.type_name} {self.id}" if self.id else self.type_name
        return f"{where}{'.' + self.field if self.field else ''}: {self.detail}"

    def __str__(self) -> str:
        return self.render()


def describe_problem(code: DataCode, type_name: str, id: str, field: str, detail: str) -> DataProblem:
    """Build a ``DataProblem`` whose message names the type, id and field in front of the detail."""
    where = f"{type_name} {id}" if id else type_name
    return DataProblem(code, type_name, id, field, detail)


class EncodingError(ValueError):
    """A record cannot be encoded or decoded. It carries the problem as data and in its message.

    Parameters
    ----------
    problem : DataProblem
        What is wrong and where.

    Attributes
    ----------
    problem : DataProblem
        The same problem, for a program that wants the type, id and field without parsing the message.
    """

    def __init__(self, problem: DataProblem) -> None:
        super().__init__(problem.render())
        self.problem = problem


class _Bad(Exception):
    """Internal: a problem found inside one value; the path grows as it travels up to the record."""

    def __init__(self, code: DataCode, message: str, path: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.detail = message
        self.path = path


def join_path(head: str, tail: str) -> str:
    """Put a path in front of another: ``("a", "b")`` is ``"a.b"``, ``("a", "[0]")`` is ``"a[0]"``."""
    if not tail:
        return head
    if not head:
        return tail
    return head + tail if tail[0] == "[" else f"{head}.{tail}"


def _show(value: Any) -> str:
    """A value for a message, cut short."""
    text = repr(value)
    return text if len(text) <= 40 else text[:37] + "..."


def _wrong(expected: str, value: Any) -> _Bad:
    return _Bad(DataCode.WRONG_TYPE, f"expected {expected}, found {type(value).__name__} {_show(value)}")


def parse_uuid_text(text: Any) -> int:
    """The number of a canonical UUID string (lower case, hyphenated).

    Parameters
    ----------
    text : Any
        The candidate.

    Returns
    -------
    int
        The 128-bit number.

    Raises
    ------
    _Bad
        ``wrong_type`` when it is not a string, ``bad_value`` when it is not canonical.
    """
    if not isinstance(text, str):
        raise _wrong("a UUID string", text)
    if _UUID_TEXT.fullmatch(text) is None:
        raise _Bad(DataCode.BAD_VALUE, f"{_show(text)} is not a canonical UUID (lower case, hyphenated)")
    return int(text.replace("-", ""), 16)


# ---- scalar codecs ----------------------------------------------------------------------------------

def _enc_str(v: Any, k: KindOf | None) -> Any:
    if isinstance(v, str):
        return v
    raise _wrong("str", v)


def _dec_str(v: Any) -> Any:
    if isinstance(v, str):
        return v
    raise _wrong("a string", v)


def _enc_int(v: Any, k: KindOf | None) -> Any:
    if isinstance(v, int) and not isinstance(v, bool):
        return int(v)
    raise _wrong("int", v)


def _dec_int(v: Any) -> Any:
    if isinstance(v, int) and not isinstance(v, bool):
        return v
    raise _wrong("an integer", v)


def _enc_bool(v: Any, k: KindOf | None) -> Any:
    if isinstance(v, bool):
        return v
    raise _wrong("bool", v)


def _dec_bool(v: Any) -> Any:
    if isinstance(v, bool):
        return v
    raise _wrong("true or false", v)


def _float(v: Any, expected: str) -> float:
    """A finite float from a float or an int (never a bool)."""
    if isinstance(v, bool) or not isinstance(v, int | float):
        raise _wrong(expected, v)
    try:
        number = float(v)
    except OverflowError:
        raise _Bad(DataCode.NON_FINITE, f"{_show(v)} is too large for a float") from None
    if not math.isfinite(number):
        raise _Bad(DataCode.NON_FINITE, f"{v} is not a finite number")
    return number


def _enc_float(v: Any, k: KindOf | None) -> Any:
    return _float(v, "float")


def _dec_float(v: Any) -> Any:
    return _float(v, "a number")


def _enc_none(v: Any, k: KindOf | None) -> Any:
    if v is None:
        return None
    raise _wrong("None", v)


def _dec_none(v: Any) -> Any:
    if v is None:
        return None
    raise _wrong("null", v)


def _enc_decimal(v: Any, k: KindOf | None) -> Any:
    if not isinstance(v, Decimal):
        raise _wrong("Decimal", v)
    if not v.is_finite():
        raise _Bad(DataCode.NON_FINITE, f"{v} is not a finite Decimal")
    return str(v)  # exactly as stored: Decimal("1.00") stays "1.00"


def _dec_decimal(v: Any) -> Any:
    if not isinstance(v, str):
        raise _wrong("a decimal string", v)
    if _DECIMAL_TEXT.fullmatch(v) is None:
        if _NON_FINITE.fullmatch(v):
            raise _Bad(DataCode.NON_FINITE, f"{_show(v)} is not a finite decimal")
        raise _Bad(DataCode.BAD_VALUE, f"{_show(v)} is not a decimal number")
    return Decimal(v)


def _enc_datetime(v: Any, k: KindOf | None) -> Any:
    if not isinstance(v, datetime):
        raise _wrong("datetime", v)
    if v.tzinfo is None or v.utcoffset() is None:
        raise _Bad(DataCode.NAIVE_DATETIME, f"{v.isoformat()} has no time zone; datetimes must be aware")
    return v.astimezone(UTC).isoformat()


def _dec_datetime(v: Any) -> Any:
    if not isinstance(v, str):
        raise _wrong("an ISO 8601 datetime string", v)
    try:
        made = datetime.fromisoformat(v)
    except ValueError:
        raise _Bad(DataCode.BAD_VALUE, f"{_show(v)} is not an ISO 8601 datetime") from None
    if made.tzinfo is None or made.utcoffset() is None:
        raise _Bad(DataCode.NAIVE_DATETIME, f"{_show(v)} has no time zone; datetimes must be aware")
    return made if made.tzinfo is UTC else made.astimezone(UTC)


def _enc_date(v: Any, k: KindOf | None) -> Any:
    if not isinstance(v, date) or isinstance(v, datetime):
        raise _wrong("date", v)
    return v.isoformat()


def _dec_date(v: Any) -> Any:
    if not isinstance(v, str):
        raise _wrong("an ISO 8601 date string", v)
    try:
        made = date.fromisoformat(v)
    except ValueError:
        raise _Bad(DataCode.BAD_VALUE, f"{_show(v)} is not an ISO 8601 date") from None
    if made.isoformat() != v:
        raise _Bad(DataCode.BAD_VALUE, f"{_show(v)} is not written as YYYY-MM-DD")
    return made


def _enc_uuid(v: Any, k: KindOf | None) -> Any:
    if isinstance(v, UUID):
        return str(v)
    raise _wrong("UUID", v)


def _dec_uuid(v: Any) -> Any:
    return UUID(int=parse_uuid_text(v))


_UUID_FULL = _UUID_TEXT.fullmatch
_KIND_ID: Final = frozenset({"kind", "id"})
_ENUM_MEMBER: Final = frozenset({"enum", "member"})


def _intern(kind: type, text: Any, memo: dict[str, Id[Any]]) -> Id[Any]:
    """The ``Id`` of a canonical UUID text, made and kept in the memo of its kind (``_Bad`` when it is not canonical)."""
    if type(text) is not str or _UUID_FULL(text) is None:
        parse_uuid_text(text)  # raises the precise ``_Bad``
    # ``parse_uuid_text`` written out (the text is canonical here): one call fewer for each id of a file.
    return memo.setdefault(text, id_from_int(int(text.replace("-", ""), 16), kind))


def _quick_float(v: Any) -> float:
    """A finite float of the plain case; ``ValueError`` (which the generated decoder turns into the strict path)
    for an int, a bool, a string, ``inf`` or ``nan``."""
    if type(v) is float and math.isfinite(v):
        return v
    raise ValueError("not the plain case")


_DECIMAL_FULL = _DECIMAL_TEXT.fullmatch
_FROM_ISO = datetime.fromisoformat


def _quick_decimal(v: Any) -> Decimal:
    """A decimal of the plain case (a string of the decimal form); ``ValueError`` otherwise."""
    if type(v) is str and _DECIMAL_FULL(v) is not None:
        return Decimal(v)
    raise ValueError("not the plain case")


def _quick_datetime(v: Any) -> datetime:
    """A UTC datetime of the plain case (text that ``fromisoformat`` reads with a ``+00:00`` zone); ``ValueError``
    for anything else, including a zone other than UTC and a naive datetime (the strict path converts or refuses)."""
    made = _FROM_ISO(v)  # TypeError for a non-string
    if made.tzinfo is UTC:
        return made
    raise ValueError("not the plain case")


#: Decoders of the plain case, used by the generated row decoders; each raises when the value is anything else,
#: and the strict decoder then judges it.
_FAST_SCALARS: Final[dict[ScalarKind, Callable[[Any], Any]]] = {
    ScalarKind.FLOAT: _quick_float, ScalarKind.DECIMAL: _quick_decimal, ScalarKind.DATETIME: _quick_datetime,
}

_SCALARS: Final[dict[ScalarKind, tuple[_Enc, _Dec]]] = {
    ScalarKind.STR: (_enc_str, _dec_str), ScalarKind.INT: (_enc_int, _dec_int),
    ScalarKind.FLOAT: (_enc_float, _dec_float), ScalarKind.BOOL: (_enc_bool, _dec_bool),
    ScalarKind.NONE: (_enc_none, _dec_none), ScalarKind.DECIMAL: (_enc_decimal, _dec_decimal),
    ScalarKind.DATETIME: (_enc_datetime, _dec_datetime), ScalarKind.DATE: (_enc_date, _dec_date),
    ScalarKind.UUID: (_enc_uuid, _dec_uuid),
}


def check_scalar(kind: ScalarKind, value: Any) -> tuple[DataCode, str] | None:
    """Check a data value against a scalar kind, with the same rules and messages as the decoder.

    Parameters
    ----------
    kind : ScalarKind
        A scalar kind of ``fieldtypes.ScalarType``.
    value : Any
        The data value (a JSON value).

    Returns
    -------
    tuple[DataCode, str] | None
        ``None`` when the value is valid; otherwise ``(problem code, detail)`` (see ``DataProblem.code``).
    """
    try:
        _SCALARS[kind][1](value)
    except _Bad as bad:
        return bad.code, bad.detail
    return None


def decode_scalar(kind: ScalarKind, value: Any) -> Any:
    """The Python value of a data value of a scalar kind (the migration engine runs constraints on it).

    Parameters
    ----------
    kind : ScalarKind
        A scalar kind of ``fieldtypes.ScalarType``.
    value : Any
        The data value (a JSON value).

    Returns
    -------
    Any
        ``Decimal`` for ``"decimal"``, an aware UTC ``datetime``, a ``date``, a ``UUID``; the value itself for
        the JSON scalars.

    Raises
    ------
    ValueError
        With the decoder's own sentence, when the value is not valid for the kind.
    """
    try:
        return _SCALARS[kind][1](value)
    except _Bad as bad:
        raise ValueError(bad.detail) from None


def check_uuid_text(value: Any) -> tuple[DataCode, str] | None:
    """Check that a data value is a canonical UUID string; same result shape as ``check_scalar``."""
    try:
        parse_uuid_text(value)
    except _Bad as bad:
        return bad.code, bad.detail
    return None


# ---- the codec of one schema ------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class _FieldCodec:
    """How one field of a node or value type is encoded and decoded."""

    name: str
    enc: _Enc
    dec: _Dec


@dataclass(frozen=True, slots=True)
class _TypeCodec:
    """The compiled codec of one node or value type."""

    cls: type
    name: str
    fields: tuple[_FieldCodec, ...]
    keys: frozenset[str]
    #: ``(name, decoder)`` pairs and whether the fields can be passed by position (no keyword-only field).
    pairs: tuple[tuple[str, _Dec], ...] = ()
    positional: bool = True


def _type_codec(cls: type, name: str, fields: tuple[_FieldCodec, ...]) -> _TypeCodec:
    """Assemble the compiled codec of one type, noting whether its fields can be passed by position."""
    declared = [f for f in dataclasses.fields(cls) if f.init and f.name != "id"]
    # A node class that declares ``id`` itself takes it as its first positional argument, so the decoder cannot pass
    # the other values by position and then ``id=``: it builds by keyword.
    own_id = next((f for f in dataclasses.fields(cls) if f.name == "id"), None)
    id_by_keyword = own_id is None or own_id.kw_only is True
    positional = ([f.name for f in declared] == [f.name for f in fields] and not any(f.kw_only for f in declared)
                  and id_by_keyword)
    return _TypeCodec(cls, name, fields, frozenset(f.name for f in fields),
                      tuple((f.name, f.dec) for f in fields), positional)


class Codec:
    """The encoder and decoder of one schema, compiled once (no reflection per record).

    Build it with ``codec_of(schema)``, which keeps one per schema.

    Parameters
    ----------
    schema : Schema
        The schema whose types are encoded.

    Raises
    ------
    SchemaError
        When a member of a union of value types has a field called ``type`` (the tag would clash with it).
    """

    def __init__(self, schema: Schema) -> None:
        self.schema = schema
        self._nodes: dict[type, _TypeCodec] = {}
        self._values: dict[type, _TypeCodec] = {}
        self._by_name: dict[str, _TypeCodec] = {}
        # While ``decode_rows`` runs, the ids that references hold are remembered by their text (an account is
        # referred to by thousands of transactions); ``_memoing[0]`` says whether, and the dicts are emptied after.
        # The memo is one for each kind, shared by every reference to that kind and by the ids of its own records, so a
        # record and the references to it hold the very same ``Id`` object (a map lookup then ends at the identity test).
        self._memoing: list[bool] = [False]
        self._memos: list[dict[str, Id[Any]]] = []
        self._memo_by_kind: dict[type, dict[str, Id[Any]]] = {}
        self._fasts: dict[type, Callable[[str, Any], Node | None] | None] = {}
        self._check_tags()
        # Value types may be recursive (a spec holds specs), so the compiled functions look a value type's codec
        # up in ``self._values`` when they run, not when they are built.
        for cls in schema.values.values():
            fields = schema.value_decl(cls).fields
            self._values[cls] = _type_codec(
                cls, schema.name_of(cls), tuple(_FieldCodec(f.name, *self._compile(f.type)) for f in fields))
        for cls in schema.types:
            fields = schema.fields(cls)
            made = _type_codec(
                cls, schema.name_of(cls), tuple(_FieldCodec(f.name, *self._compile(f.type)) for f in fields))
            self._nodes[cls] = made
            self._by_name[made.name] = made

    def _check_tags(self) -> None:
        """Refuse a union member with a field named like the tag, which the tag would overwrite."""
        schema = self.schema
        owners = [d.fields for d in map(schema.value_decl, schema.values.values())]
        owners += [schema.fields(cls) for cls in schema.types]
        for fields in owners:
            for each in fields:
                for part in ft.walk(each.type):
                    if isinstance(part, ft.ValueUnionType):
                        for member in part.members:
                            if any(f.name == TAG for f in schema.value_decl(member).fields):
                                raise SchemaError(f"{member.__qualname__} is in a union of value types, so its "
                                                  f"objects carry a {TAG!r} tag; it cannot have a field of "
                                                  f"that name")

    # ---- compiling the field types ----------------------------------------------------------------

    def _compile(self, ftype: ft.FieldType) -> tuple[_Enc, _Dec]:
        """The encoder and decoder of one node of the type tree."""
        if isinstance(ftype, ft.ScalarType):
            return _SCALARS[ftype.kind]
        if isinstance(ftype, ft.OptionalType):
            inner_enc, inner_dec = self._compile(ftype.inner)
            return (lambda v, k: None if v is None else inner_enc(v, k),
                    lambda v: None if v is None else inner_dec(v))
        if isinstance(ftype, ft.EnumType):
            return self._enum(ftype.enum)
        if isinstance(ftype, ft.RefType):
            return self._ref(ftype)
        if isinstance(ftype, ft.ValueType):
            return self._value(ftype.cls)
        if isinstance(ftype, ft.ValueUnionType):
            return self._value_union(ftype)
        if isinstance(ftype, ft.TupleType):
            return self._tuple(ftype)
        if isinstance(ftype, ft.FrozenSetType):
            return self._frozenset(ftype)
        raise TypeError(f"not a field type: {ftype!r}")  # pragma: no cover - the tree is closed

    def _memo_of(self, kind: type) -> dict[str, Id[Any]]:
        """The memo of ids by text for one kind; ``decode_rows`` empties them all when it ends."""
        memo = self._memo_by_kind.get(kind)
        if memo is None:
            memo = self._memo_by_kind[kind] = {}
            self._memos.append(memo)
        return memo

    def _make_id(self, kind: type, text: Any, memo: dict[str, Id[Any]]) -> Id[Any]:
        """The ``Id`` of a canonical UUID text, remembered while ``decode_rows`` runs."""
        if self._memoing[0] and type(text) is str:
            found = memo.get(text)
            if found is None:
                found = memo[text] = Id.from_int(parse_uuid_text(text), kind)
            return found
        return Id.from_int(parse_uuid_text(text), kind)

    def _enum(self, enum: type[Enum]) -> tuple[_Enc, _Dec]:
        members = {name: enum[name] for name in enum_member_names(enum)}
        label = self.schema.name_of(enum)

        def enc(v: Any, k: KindOf | None) -> Any:
            if type(v) is not enum:
                raise _wrong(f"a member of {label}", v)
            return v.name

        def dec(v: Any) -> Any:
            if not isinstance(v, str):
                raise _wrong("a member name", v)
            found = members.get(v)
            if found is None:
                raise _Bad(DataCode.UNKNOWN_MEMBER, f"{_show(v)} is not a member of {label}")
            return found

        return enc, dec

    def _ref(self, ftype: ft.RefType) -> tuple[_Enc, _Dec]:
        schema = self.schema
        if not ftype.is_union:
            (target,) = ftype.nodes

            def enc_one(v: Any, k: KindOf | None) -> Any:
                if isinstance(v, UUID):
                    return str(v)
                raise _wrong("an id", v)

            memo = self._memo_of(target)

            def dec_one(v: Any) -> Any:
                return self._make_id(target, v, memo)

            return enc_one, dec_one
        kinds = {schema.name_of(cls): cls for cls in ftype.nodes}
        enums = {schema.name_of(cls): {name: cls[name] for name in enum_member_names(cls)} for cls in ftype.enums}
        allowed = {cls: schema.name_of(cls) for cls in ftype.nodes}
        memos = {cls: self._memo_of(cls) for cls in ftype.nodes}
        enum_names = {cls: schema.name_of(cls) for cls in ftype.enums}

        def enc(v: Any, k: KindOf | None) -> Any:
            if isinstance(v, Enum):
                name = enum_names.get(type(v))
                if name is None:
                    raise _wrong("a member of an enum this reference may hold", v)
                return {"enum": name, "member": v.name}
            if not isinstance(v, UUID):
                raise _wrong("an id or an enum member", v)
            kind = v.kind if isinstance(v, Id) else (k(v) if k is not None else None)
            if kind is None:
                raise _Bad(DataCode.WRONG_TYPE, f"{v} does not say what it refers to (a plain UUID in a union "
                                         f"reference needs the graph to find its kind)")
            name = allowed.get(kind)
            if name is None:
                raise _Bad(DataCode.UNKNOWN_KIND, f"{v} refers to a {getattr(kind, '__qualname__', kind)}, which this "
                                           f"field cannot hold")
            return {"kind": name, "id": str(v)}

        def dec(v: Any) -> Any:
            if not isinstance(v, dict):
                raise _wrong("an object with kind and id, or enum and member", v)
            if v.keys() == {"kind", "id"}:
                found = kinds.get(v["kind"]) if isinstance(v["kind"], str) else None
                if found is None:
                    raise _Bad(DataCode.UNKNOWN_KIND, f"{_show(v['kind'])} is not a kind this reference may hold",
                               "kind")
                try:
                    return self._make_id(found, v["id"], memos[found])
                except _Bad as bad:
                    bad.path = join_path("id", bad.path)
                    raise
            if v.keys() == {"enum", "member"}:
                table = enums.get(v["enum"]) if isinstance(v["enum"], str) else None
                if table is None:
                    raise _Bad(DataCode.UNKNOWN_KIND, f"{_show(v['enum'])} is not an enum this reference may hold",
                               "enum")
                member = table.get(v["member"]) if isinstance(v["member"], str) else None
                if member is None:
                    raise _Bad(DataCode.UNKNOWN_MEMBER, f"{_show(v['member'])} is not a member of {v['enum']}",
                               "member")
                return member
            raise _Bad(DataCode.WRONG_TYPE, f"a union reference has the keys kind and id, or enum and member, not "
                                     f"{sorted(map(str, v))}")

        return enc, dec

    def _value(self, cls: type) -> tuple[_Enc, _Dec]:
        values = self._values

        def enc(v: Any, k: KindOf | None) -> Any:
            if type(v) is not cls:
                raise _wrong(cls.__qualname__, v)
            return self._encode_value_fields(values[cls], v, k)

        def dec(v: Any) -> Any:
            return self._decode_value_fields(values[cls], v, None)

        return enc, dec

    def _value_union(self, ftype: ft.ValueUnionType) -> tuple[_Enc, _Dec]:
        values = self._values
        by_class = {cls: self.schema.name_of(cls) for cls in ftype.members}
        by_name = {name: cls for cls, name in by_class.items()}

        def enc(v: Any, k: KindOf | None) -> Any:
            name = by_class.get(type(v))
            if name is None:
                raise _wrong("one of " + ", ".join(sorted(by_name)), v)
            return self._encode_value_fields(values[type(v)], v, k, name)

        def dec(v: Any) -> Any:
            if not isinstance(v, dict):
                raise _wrong("an object with a type tag", v)
            if TAG not in v:
                raise _Bad(DataCode.MISSING_FIELD, f"the {TAG!r} tag is missing", TAG)
            tag = v[TAG]
            cls = by_name.get(tag) if isinstance(tag, str) else None
            if cls is None:
                raise _Bad(DataCode.UNKNOWN_TAG, f"{_show(tag)} is not one of {', '.join(sorted(by_name))}", TAG)
            return self._decode_value_fields(values[cls], v, TAG)

        return enc, dec

    def _tuple(self, ftype: ft.TupleType) -> tuple[_Enc, _Dec]:
        item_enc, item_dec = self._compile(ftype.item)

        def enc(v: Any, k: KindOf | None) -> Any:
            if not isinstance(v, tuple):
                raise _wrong("tuple", v)
            out = []
            for position, item in enumerate(v):
                try:
                    out.append(item_enc(item, k))
                except _Bad as bad:
                    bad.path = join_path(f"[{position}]", bad.path)
                    raise
            return out

        def dec(v: Any) -> Any:
            if not isinstance(v, list):
                raise _wrong("an array", v)
            out = []
            for position, item in enumerate(v):
                try:
                    out.append(item_dec(item))
                except _Bad as bad:
                    bad.path = join_path(f"[{position}]", bad.path)
                    raise
            return tuple(out)

        return enc, dec

    def _frozenset(self, ftype: ft.FrozenSetType) -> tuple[_Enc, _Dec]:
        item_enc, item_dec = self._compile(ftype.item)

        def enc(v: Any, k: KindOf | None) -> Any:
            if not isinstance(v, frozenset):
                raise _wrong("frozenset", v)
            encoded = []
            for item in v:
                try:
                    encoded.append(item_enc(item, k))
                except _Bad as bad:
                    bad.path = join_path("[*]", bad.path)  # a set has no positions
                    raise
            # Sorted by canonical text, so the order never depends on hashing.
            return sorted(encoded, key=_DUMPS)

        def dec(v: Any) -> Any:
            if not isinstance(v, list):
                raise _wrong("an array", v)
            out = []
            for position, item in enumerate(v):
                try:
                    out.append(item_dec(item))
                except _Bad as bad:
                    bad.path = join_path(f"[{position}]", bad.path)
                    raise
            made = frozenset(out)
            if len(made) != len(out):
                raise _Bad(DataCode.DUPLICATE_ITEM, "a set holds the same item twice")
            return made

        return enc, dec

    # ---- value types ------------------------------------------------------------------------------

    def _encode_value_fields(self, codec: _TypeCodec, value: Any, kind_of: KindOf | None,
                             tag: str | None = None) -> dict[str, Any]:
        out: dict[str, Any] = {} if tag is None else {TAG: tag}
        for each in codec.fields:
            try:
                out[each.name] = each.enc(getattr(value, each.name), kind_of)
            except _Bad as bad:
                bad.path = join_path(each.name, bad.path)
                raise
        return out

    def _decode_value_fields(self, codec: _TypeCodec, data: Any, tag: str | None) -> Any:
        if not isinstance(data, dict):
            raise _wrong("an object", data)
        _check_keys(codec, data, tag)
        values: dict[str, Any] = {}
        for each in codec.fields:
            try:
                values[each.name] = each.dec(data[each.name])
            except _Bad as bad:
                bad.path = join_path(each.name, bad.path)
                raise
        try:
            return codec.cls(**values)
        except Exception as error:  # the class's own checks (``__post_init__``) refused the values
            raise _Bad(DataCode.REJECTED, f"{codec.cls.__qualname__} refuses these values: {error}") from error

    # ---- the public operations --------------------------------------------------------------------

    def encode_fields(self, record: Node, kind_of: KindOf | None = None) -> dict[str, Any]:
        """The data of a record: its fields by name, each encoded (the record's id is not included).

        Parameters
        ----------
        record : Node
            A record of a type of this schema.
        kind_of : Callable[[UUID], type | None] | None
            What an id refers to, for a plain ``UUID`` held in a union reference (an ``Id`` knows its own kind).
            The container passes ``graph.index.kind_of``.

        Returns
        -------
        dict[str, Any]
            One entry per declared field, in declaration order, with JSON-ready values.

        Raises
        ------
        EncodingError
            When the type is not registered or a field holds something the encoding refuses (wrong type,
            non-finite number, naive datetime...), naming the type, the id and the field.
        """
        codec = self._nodes.get(type(record))
        if codec is None:
            raise EncodingError(describe_problem(
                DataCode.UNKNOWN_TYPE, getattr(type(record), "__qualname__", "?"), str(getattr(record, "id", "")), "",
                "this type is not registered in the schema"))
        out: dict[str, Any] = {}
        for each in codec.fields:
            try:
                out[each.name] = each.enc(getattr(record, each.name), kind_of)
            except _Bad as bad:
                raise EncodingError(describe_problem(bad.code, codec.name, str(record.id),
                                                     join_path(each.name, bad.path), bad.detail)) from None
        return out

    def decode_fields(self, type_name: str, id: str, data: Any) -> Node:
        """Build a record from its data (the inverse of ``encode_fields``), refusing anything unexpected.

        Parameters
        ----------
        type_name : str
            The stable name of the node type.
        id : str
            The record's id: a canonical UUID string.
        data : Any
            The data: a ``dict`` with exactly the declared fields.

        Returns
        -------
        Node
            The record, with the given id (an ``Id`` of the type's kind). Its own ``__post_init__`` has run.

        Raises
        ------
        EncodingError
            When the type is unknown, the id is malformed, a field is missing or unknown, a value has the wrong
            type or is not allowed, or the class refuses the values; naming type, id and field path.
        """
        codec = self._by_name.get(type_name)
        if codec is None:
            raise EncodingError(describe_problem(DataCode.UNKNOWN_TYPE, type_name, id, "",
                                                 f"{type_name!r} is not a node type of this schema"))
        try:
            number = parse_uuid_text(id)
        except _Bad as bad:
            raise EncodingError(describe_problem(DataCode.BAD_ID, type_name, id, "", bad.detail)) from None
        try:
            if not isinstance(data, dict):
                raise _wrong("an object of fields", data)
            _check_keys(codec, data, None)
            try:
                values = [dec(data[name]) for name, dec in codec.pairs]
            except _Bad:
                # The rare path: decode again field by field to say which one it was.
                for each in codec.fields:
                    try:
                        each.dec(data[each.name])
                    except _Bad as bad:
                        bad.path = join_path(each.name, bad.path)
                        raise
                raise
        except _Bad as bad:
            raise EncodingError(describe_problem(bad.code, type_name, id, bad.path, bad.detail)) from None
        try:
            made: Id[Any] = Id.from_int(number, codec.cls)
            if codec.positional:
                return codec.cls(*values, id=made)  # type: ignore[no-any-return]
            return codec.cls(**dict(zip((f.name for f in codec.fields), values, strict=True)), id=made)  # type: ignore[no-any-return]
        except Exception as error:  # the class's own checks (``__post_init__``) refused the values
            raise EncodingError(describe_problem(DataCode.REJECTED, type_name, id, "",
                                                 f"the record refuses these values: {error}")) from error

    def decode_rows(self, rows: Iterable[tuple[str, str, str]]) -> tuple[list[Node], list[DataProblem]]:
        """Decode many stored rows at once (the loading path), collecting every problem instead of stopping.

        The rows of one type are parsed with one ``json`` call; a row that breaks that (it is not JSON, or is
        several values) is found by parsing the rows of the type one by one. Each row is then decoded by a function
        generated for its type (``_fast_decoder``), which handles only the well-formed case; any other row goes through
        ``decode_fields``, so the records and the problems are the ones ``decode_fields`` alone would give.

        Parameters
        ----------
        rows : Iterable[tuple[str, str, str]]
            ``(type stable name, id text, fields text)`` as the container stores them.

        Returns
        -------
        tuple[list[Node], list[DataProblem]]
            The records of the rows that decoded (in no particular order) and a problem for each row that did not.
        """
        grouped: dict[str, list[tuple[str, str]]] = {}
        for type_name, id, text in rows:
            grouped.setdefault(type_name, []).append((id, text))
        records: list[Node] = []
        problems: list[DataProblem] = []
        self._memoing[0] = True
        try:
            for type_name, entries in grouped.items():
                parsed = self._parse_all(type_name, entries, problems)
                known = self._by_name.get(type_name)
                fast = self._fast_decoder(known) if known is not None else None
                for (id, _), data in parsed:
                    # The fast decoder answers ``None`` for anything that is not the plain, well-formed case; the
                    # strict path then decodes the row and says exactly what is wrong with it.
                    made = fast(id, data) if fast is not None else None
                    if made is not None:
                        records.append(made)
                        continue
                    try:
                        records.append(self.decode_fields(type_name, id, data))
                    except EncodingError as error:
                        problems.append(error.problem)
        finally:
            self._memoing[0] = False
            for memo in self._memos:
                memo.clear()
        return records, problems

    def _fast_decoder(self, tc: _TypeCodec) -> Callable[[str, Any], Node | None] | None:
        """The generated decoder of one node type (made on first use), or ``None`` when there is none.

        The generated function takes the id text and the parsed data of a row and returns the record, or ``None``
        when anything is not the plain, well-formed case (a wrong value, a missing or unknown key, a record the class
        refuses, the nil id): the caller then runs ``decode_fields``, which raises the precise error. So the function
        never has to say what is wrong, and it cannot accept what the strict path refuses: a field that needs any
        real checking (a decimal, a date, an enum, a collection...) is decoded by the very decoder the strict path
        uses; only the ``str``, ``int`` and ``bool`` checks and the memoised references are written out. The record
        is built by writing the slots directly and then, when its class has a ``__post_init__`` of its own, calling it
        (the base one only settles the id, which is right here); a class the slots cannot be written for is built by
        its constructor.

        Parameters
        ----------
        tc : _TypeCodec
            The compiled codec of a node type of the schema.

        Returns
        -------
        Callable[[str, Any], Node | None] | None
            ``fast(id_text, data)``; ``None`` for a type that cannot be generated for (never today).
        """
        if tc.cls in self._fasts:
            return self._fasts[tc.cls]
        cls = tc.cls
        decls = {each.name: each for each in self.schema.fields(cls)}
        schema_name = self.schema.name_of
        namespace: dict[str, Any] = {
            "INTERN": _intern, "KEYS": tc.keys, "cls": cls, "OWN": self._memo_of(cls), "_Bad": _Bad, "NEW": object.__new__,
        }
        body: list[str] = []
        for position, each in enumerate(tc.fields):
            base, optional = ft.unwrap_optional(decls[each.name].type)
            key = repr(each.name)
            namespace[f"D{position}"] = each.dec
            scalar = {ft.ScalarKind.STR: "str", ft.ScalarKind.INT: "int", ft.ScalarKind.BOOL: "bool"}.get(base.kind) if isinstance(base, ft.ScalarType) else None
            if scalar is not None:
                guard = f"type(v{position}) is not {scalar}"
                if optional:
                    guard = f"v{position} is not None and {guard}"
                body.append(f"        v{position} = data[{key}]\n        if {guard}: return None")
            elif isinstance(base, ft.RefType) and not base.is_union and not base.enums:
                memo = self._memo_of(base.nodes[0])
                namespace[f"M{position}"] = memo
                namespace[f"K{position}"] = base.nodes[0]
                look = f"M{position}.get(r{position}) or INTERN(K{position}, r{position}, M{position})"
                body.append(f"        r{position} = data[{key}]\n        v{position} = "
                            + (f"None if r{position} is None else ({look})" if optional else f"({look})"))
            elif isinstance(base, ft.RefType):
                kinds = {schema_name(cls): cls for cls in base.nodes}
                namespace[f"UC{position}"] = kinds
                namespace[f"UM{position}"] = {name: self._memo_of(cls) for name, cls in kinds.items()}
                namespace[f"UE{position}"] = {schema_name(cls): {name: cls[name] for name in enum_member_names(cls)}
                                              for cls in base.enums}
                namespace[f"UK{position}"] = _KIND_ID
                namespace[f"UX{position}"] = _ENUM_MEMBER
                lines = [f"        r{position} = data[{key}]"]
                if optional:
                    lines += [f"        if r{position} is None:", f"            v{position} = None",
                              f"        elif r{position}.keys() == UK{position}:"]
                else:
                    lines += [f"        if r{position}.keys() == UK{position}:"]
                lines += [
                    f"            n{position} = r{position}['kind']; t{position} = r{position}['id']",
                    f"            m{position} = UM{position}[n{position}]",
                    f"            v{position} = m{position}.get(t{position}) or INTERN(UC{position}[n{position}], "
                    f"t{position}, m{position})",
                    f"        elif r{position}.keys() == UX{position}:",
                    f"            v{position} = UE{position}[r{position}['enum']][r{position}['member']]",
                    "        else:",
                    "            return None",
                ]
                body.append("\n".join(lines))
            elif isinstance(base, ft.EnumType):
                namespace[f"E{position}"] = {name: base.enum[name] for name in enum_member_names(base.enum)}
                body.append(f"        r{position} = data[{key}]\n        v{position} = "
                            + (f"None if r{position} is None else E{position}[r{position}]" if optional
                               else f"E{position}[r{position}]"))  # a miss is a KeyError: the strict path words it
            elif isinstance(base, ft.ScalarType) and base.kind in _FAST_SCALARS:
                namespace[f"F{position}"] = _FAST_SCALARS[base.kind]
                body.append(f"        r{position} = data[{key}]\n        v{position} = "
                            + (f"None if r{position} is None else F{position}(r{position})" if optional
                               else f"F{position}(r{position})"))
            else:
                body.append(f"        v{position} = D{position}(data[{key}])")
        count = len(tc.fields)
        slots: dict[str, Any] = {name: getattr(cls, name, None) for name in [*decls, "id"]}
        own_checks = cls.__post_init__ is not Node.__post_init__  # type: ignore[attr-defined]
        # The slots can be written directly when every field is an ``__init__`` argument of a plain slot and the class
        # has no init-only variable (its ``__post_init__`` would take it): then the constructor does nothing but set
        # each field and call ``__post_init__``, which is what the generated function does too.
        direct = (all(type(slot).__name__ == "member_descriptor" for slot in slots.values())
                  and all(f.init for f in dataclasses.fields(cls))
                  and len(inspect.signature(cls.__post_init__).parameters) == 1)  # type: ignore[attr-defined]
        if direct:
            build = ["        made = NEW(cls)"]
            for position, each in enumerate(tc.fields):
                namespace[f"S{position}"] = slots[each.name].__set__
                build.append(f"        S{position}(made, v{position})")
            namespace["SID"] = slots["id"].__set__
            build.append("        SID(made, own)")
            if own_checks:
                # The class's own checks, run on the finished record exactly as the constructor would run them. A
                # refusal is an exception, which makes the function answer ``None``: the strict path then raises it.
                build.append("        made.__post_init__()")
            build.append("        return made")
        elif tc.positional:
            args = "".join(f"v{position}, " for position in range(count))
            build = [f"        return cls({args}id=own)"]
        else:
            args = ", ".join(f"{each.name}=v{position}" for position, each in enumerate(tc.fields))
            build = [f"        return cls({args}{', ' if args else ''}id=own)"]
        source = "\n".join([
            "def fast(text, data):",
            "    try:",
            "        if type(data) is not dict or data.keys() != KEYS: return None",
            "        own = OWN.get(text)",
            "        if own is None:",
            "            own = INTERN(cls, text, OWN)",
            "        if not own.int: return None",
            *body, *build,
            "    except Exception:",
            "        return None",
        ])
        exec(source, namespace)  # noqa: S102 - the source is made from the schema's own field names, nothing else
        made: Callable[[str, Any], Node | None] = namespace["fast"]
        self._fasts[cls] = made
        return made

    @staticmethod
    def _parse_all(type_name: str, entries: list[tuple[str, str]],
                   problems: list[DataProblem]) -> list[tuple[tuple[str, str], Any]]:
        """Parse the texts of one type, in one call when they are all sound, else one by one."""
        try:
            parsed = _LOADS("[" + ",".join([text for _, text in entries]) + "]")
            if len(parsed) == len(entries):
                return list(zip(entries, parsed, strict=True))
        except ValueError:
            pass
        out: list[tuple[tuple[str, str], Any]] = []
        for entry in entries:
            try:
                out.append((entry, _LOADS(entry[1])))
            except ValueError as error:
                problems.append(describe_problem(DataCode.NOT_AN_OBJECT, type_name, entry[0], "",
                                                 f"the stored fields are not valid JSON ({error})"))
        return out

    def encode(self, record: Node, kind_of: KindOf | None = None) -> str:
        """The canonical text of a record's data (what the container stores in the ``fields`` column).

        Parameters
        ----------
        record : Node
            A record of a type of this schema.
        kind_of : Callable[[UUID], type | None] | None
            As for ``encode_fields``.

        Returns
        -------
        str
            The same record always gives the same text.
        """
        return _DUMPS(self.encode_fields(record, kind_of))

    def decode(self, type_name: str, id: str, text: str) -> Node:
        """Build a record from stored text (the inverse of ``encode``).

        Parameters
        ----------
        type_name : str
            The stable name of the node type.
        id : str
            The record's id as text.
        text : str
            The stored JSON.

        Returns
        -------
        Node
            The record.

        Raises
        ------
        EncodingError
            As for ``decode_fields``, and ``DataCode.NOT_AN_OBJECT`` when the text is not JSON at all.
        """
        try:
            data = _LOADS(text)
        except ValueError as error:
            raise EncodingError(describe_problem(DataCode.NOT_AN_OBJECT, type_name, id, "",
                                                 f"the stored fields are not valid JSON ({error})")) from None
        return self.decode_fields(type_name, id, data)

    def encode_value(self, ftype: ft.FieldType, value: Any, kind_of: KindOf | None = None) -> Any:
        """Encode one value of a field type (used for the defaults in a manifest).

        Parameters
        ----------
        ftype : FieldType
            The type tree of the field.
        value : Any
            The value.
        kind_of : Callable[[UUID], type | None] | None
            As for ``encode_fields``.

        Returns
        -------
        Any
            JSON-ready data.

        Raises
        ------
        EncodingError
            When the value does not fit the type (``type_name`` is ``"?"``).
        """
        try:
            return self._compile(ftype)[0](value, kind_of)
        except _Bad as bad:
            raise EncodingError(describe_problem(bad.code, "?", "", bad.path, bad.detail)) from None


def _check_keys(codec: _TypeCodec, data: dict[str, Any], tag: str | None) -> None:
    """Refuse a missing field or an unknown key (a union tag is allowed where ``tag`` names it)."""
    expected = codec.keys if tag is None else codec.keys | {tag}
    if data.keys() == expected:
        return
    for each in codec.fields:
        if each.name not in data:
            raise _Bad(DataCode.MISSING_FIELD, f"the field {each.name!r} is missing", each.name)
    extra = sorted(str(key) for key in data.keys() - expected)
    raise _Bad(DataCode.UNKNOWN_FIELD, f"the data has the unknown key {extra[0]!r}", extra[0])


_CODECS: weakref.WeakKeyDictionary[Schema, Codec] = weakref.WeakKeyDictionary()


def codec_of(schema: Schema) -> Codec:
    """The codec of a schema, built on first use and kept as long as the schema lives.

    Parameters
    ----------
    schema : Schema
        The schema.

    Returns
    -------
    Codec
        The compiled codec (one per schema).
    """
    found = _CODECS.get(schema)
    if found is None:
        found = _CODECS[schema] = Codec(schema)
    return found
