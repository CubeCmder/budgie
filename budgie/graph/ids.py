"""Typed identifiers: a UUID that also knows which kind of node it names."""
from __future__ import annotations

from typing import Any, Self
from uuid import UUID, SafeUUID, uuid4

_NIL = UUID(int=0)

# ``UUID`` forbids attribute writes (``__setattr__`` raises), and its ``__init__`` takes about half a microsecond of
# argument checks. A load builds one ``Id`` per record, so ``from_int`` writes the two slots through their member
# descriptors, which is what ``UUID.__init__`` does in the end (``object.__setattr__``). ``_FAST_SLOTS`` is false on a
# Python whose ``UUID`` is not made of two plain slots; ``from_int`` then uses ``UUID.__init__``.
_UUID_INT_SET: Any = getattr(UUID.__dict__.get("int"), "__set__", None)
_UUID_SAFE_SET: Any = getattr(UUID.__dict__.get("is_safe"), "__set__", None)
_FAST_SLOTS = _UUID_INT_SET is not None and _UUID_SAFE_SET is not None
_SAFE_UNKNOWN = SafeUUID.unknown
_new_object = object.__new__


class Id[T](UUID):
    """A UUID that carries its kind, the node type it identifies.

    Equality and hashing are exactly the ``UUID``'s, so an ``Id`` is a valid key in any map keyed by
    ``UUID`` and compares equal to the plain UUID with the same value. The kind is metadata: it is used for
    union references, error messages and stored union values, never for equality. The class is immutable.

    ``Id[Account]`` and ``Id[Person]`` are distinct types for mypy: ``T`` appears in the type of ``kind``,
    so the checker does not treat the parameter as free.

    Parameters
    ----------
    value : UUID | str
        The identifier, as a UUID or its canonical text.
    kind : type[T]
        The node type the identifier names.
    """

    __slots__ = ("_kind", "_hash")

    _kind: type[T]
    _hash: int

    def __init__(self, value: UUID | str, kind: type[T]) -> None:
        number = value.int if isinstance(value, UUID) else UUID(value).int
        super().__init__(int=number)
        # UUID blocks every attribute write, so the kind is set around that guard, once.
        object.__setattr__(self, "_kind", kind)
        object.__setattr__(self, "_hash", hash(number))

    @classmethod
    def new[K](cls, kind: type[K]) -> Id[K]:
        """Make a random identifier (``uuid4``) for a node of the given kind.

        Parameters
        ----------
        kind : type[K]
            The node type the identifier will name.

        Returns
        -------
        Id[K]
            A fresh identifier.
        """
        return Id(uuid4(), kind)

    @classmethod
    def from_int[K](cls, number: int, kind: type[K]) -> Id[K]:
        """Make an identifier straight from its 128-bit number (no intermediate ``UUID``).

        Parameters
        ----------
        number : int
            The identifier as an integer, ``0 <= number < 2**128``.
        kind : type[K]
            The node type the identifier names.

        Returns
        -------
        Id[K]
            The identifier; equal to ``Id(UUID(int=number), kind)``.
        """
        return id_from_int(number, kind)

    @classmethod
    def unassigned(cls, kind: type[T]) -> Id[T]:
        """The placeholder of a record whose id is not yet known (the nil UUID).

        Parameters
        ----------
        kind : type[T]
            The node type of the record.

        Returns
        -------
        Id[T]
            The nil UUID with that kind. ``assigned`` is false for it.
        """
        return Id(_NIL, kind)

    @property
    def kind(self) -> type[T]:
        """The node type this identifier names."""
        return self._kind

    @property
    def assigned(self) -> bool:
        """False for the placeholder of a record whose derived id has not been filled in yet."""
        return self.int != 0

    def __hash__(self) -> int:
        return self._hash

    def __repr__(self) -> str:
        return f"Id[{self._kind.__name__}]({self})"

    def __reduce__(self) -> tuple[Any, ...]:
        # UUID's own pickling rebuilds through __setstate__ and would lose the kind.
        return (_rebuild, (self.int, self._kind))

    def __copy__(self) -> Self:
        return self  # immutable

    def __deepcopy__(self, memo: dict[int, Any]) -> Self:
        return self  # immutable; the kind is a class and is never copied


def _rebuild(number: int, kind: type) -> Id[Any]:
    """Rebuild an ``Id`` after pickling (see ``Id.__reduce__``)."""
    return Id(UUID(int=number), kind)


_LIMIT = 1 << 128
_SET_KIND: Any = Id.__dict__["_kind"].__set__
_SET_HASH: Any = Id.__dict__["_hash"].__set__


def id_from_int(number: int, kind: type[Any], _new: Any = _new_object, _set_int: Any = _UUID_INT_SET,
                _set_safe: Any = _UUID_SAFE_SET, _unknown: Any = _SAFE_UNKNOWN, _set_kind: Any = _SET_KIND,
                _set_hash: Any = _SET_HASH, _limit: int = _LIMIT, _hash: Any = hash) -> Id[Any]:
    """Make an ``Id`` straight from its 128-bit number: ``Id.from_int`` without the method binding.

    The decoder calls this once for every record of a file, so the names it needs are default arguments (local
    variables, no global lookup). Do not pass the underscore arguments.

    Parameters
    ----------
    number : int
        The identifier as an integer, ``0 <= number < 2**128``.
    kind : type
        The node type the identifier names.

    Returns
    -------
    Id[Any]
        The identifier; equal to ``Id(UUID(int=number), kind)`` and with the same hash.
    """
    made: Id[Any] = _new(Id)
    if _FAST_SLOTS and 0 <= number < _limit:
        _set_int(made, number)
        _set_safe(made, _unknown)
    else:
        UUID.__init__(made, int=number)  # refuses a number out of range, with the usual message
    _set_kind(made, kind)
    _set_hash(made, _hash(number))
    return made
