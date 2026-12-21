"""Typed identifiers: a UUID that also knows which kind of node it names."""
from __future__ import annotations

from typing import Any, Self
from uuid import UUID, uuid4

_NIL = UUID(int=0)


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

    __slots__ = ("_kind",)

    _kind: type[T]

    def __init__(self, value: UUID | str, kind: type[T]) -> None:
        number = value.int if isinstance(value, UUID) else UUID(value).int
        super().__init__(int=number)
        # UUID blocks every attribute write, so the kind is set around that guard, once.
        object.__setattr__(self, "_kind", kind)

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
        made: Id[K] = object.__new__(Id)
        UUID.__init__(made, int=number)
        object.__setattr__(made, "_kind", kind)
        return made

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
