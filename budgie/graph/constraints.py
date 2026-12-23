"""The closed vocabulary of single-record checks (design 3.12).

A constraint is a frozen value with a stable ``name`` and a ``version``, so a manifest can record exactly
which checks a type carries and a migration can tighten one on purpose. There is no way to pass a
function: the vocabulary below is all there is, and anything else belongs in ``__post_init__`` (outside
the manifest, so rare).

Field constraints are passed to ``field(check=...)``; ``exactly_one_of`` is a class-level constraint
passed to the class keyword ``checks=[...]``. The module defines ``range``, which shadows the builtin
inside it, so nothing here uses the builtin.
"""
from __future__ import annotations

import math
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, ClassVar, Final

from budgie.graph.fieldtypes import ScalarKind

#: Scalar kinds (see ``fieldtypes.ScalarType``) on which the numeric constraints are defined.
NUMBER_KINDS: Final = frozenset({ScalarKind.INT, ScalarKind.FLOAT, ScalarKind.DECIMAL})
#: Scalar kinds that have a total order, for ``ordered_before``.
ORDERED_KINDS: Final = frozenset({
    ScalarKind.INT, ScalarKind.FLOAT, ScalarKind.DECIMAL, ScalarKind.DATETIME, ScalarKind.DATE, ScalarKind.STR,
})


def _finite(value: Any) -> bool:
    """False for NaN and infinities (of ``float`` or ``Decimal``): they have no place in a stored number and
    comparing a Decimal NaN raises. Anything that is not a number counts as finite."""
    if isinstance(value, Decimal):
        return value.is_finite()
    if isinstance(value, float):
        return math.isfinite(value)
    return True


_NOT_FINITE = "must be a finite number"


class Constraint(ABC):
    """Base of every constraint: a stable name and version, and its parameters as data."""

    __slots__ = ()

    name: ClassVar[str]
    version: ClassVar[int]

    @abstractmethod
    def params(self) -> dict[str, Any]:
        """The parameters of this instance as JSON-ready data (empty when it has none)."""

    def to_data(self) -> dict[str, Any]:
        """The manifest form: ``{"name", "version", "params"}``."""
        return {"name": self.name, "version": self.version, "params": self.params()}


class FieldConstraint(Constraint):
    """A check on one field of a record (or of a value inside a record)."""

    __slots__ = ()

    #: Scalar kinds the constraint may be put on (the field may also be ``X | None``).
    applies_to: ClassVar[frozenset[ScalarKind]]

    def siblings(self) -> tuple[str, ...]:
        """The other fields of the same class that this check reads."""
        return ()

    @abstractmethod
    def failure(self, value: Any, owner: object) -> str | None:
        """Check one value.

        Parameters
        ----------
        value : Any
            The field's value; never ``None`` (an unset optional field passes every constraint).
        owner : object
            The record or value that holds the field, for constraints that read a sibling.

        Returns
        -------
        str | None
            ``None`` when the value passes; otherwise a sentence that says what is wrong.
        """


class ClassConstraint(Constraint):
    """A check that reads several fields of one record."""

    __slots__ = ()

    @abstractmethod
    def fields(self) -> tuple[str, ...]:
        """The fields the check reads (they must exist on the class)."""

    @abstractmethod
    def failure(self, owner: object) -> str | None:
        """Check one record; ``None`` when it passes, else a sentence."""


@dataclass(frozen=True, slots=True)
class _Positive(FieldConstraint):
    name: ClassVar[str] = "positive"
    version: ClassVar[int] = 1
    applies_to: ClassVar[frozenset[ScalarKind]] = NUMBER_KINDS

    def params(self) -> dict[str, Any]:
        return {}

    def failure(self, value: Any, owner: object) -> str | None:
        if not _finite(value):
            return _NOT_FINITE
        return None if value > 0 else f"must be positive, not {value}"


@dataclass(frozen=True, slots=True)
class _NonNegative(FieldConstraint):
    name: ClassVar[str] = "non_negative"
    version: ClassVar[int] = 1
    applies_to: ClassVar[frozenset[ScalarKind]] = NUMBER_KINDS

    def params(self) -> dict[str, Any]:
        return {}

    def failure(self, value: Any, owner: object) -> str | None:
        if not _finite(value):
            return _NOT_FINITE
        return None if value >= 0 else f"must not be negative, not {value}"


@dataclass(frozen=True, slots=True)
class _NonBlank(FieldConstraint):
    name: ClassVar[str] = "non_blank"
    version: ClassVar[int] = 1
    applies_to: ClassVar[frozenset[ScalarKind]] = frozenset({ScalarKind.STR})

    def params(self) -> dict[str, Any]:
        return {}

    def failure(self, value: Any, owner: object) -> str | None:
        return None if value.strip() else "must contain text other than spaces"


@dataclass(frozen=True, slots=True)
class Range(FieldConstraint):
    """``lo <= value <= hi``; either bound may be ``None`` for an open end."""

    name: ClassVar[str] = "range"
    version: ClassVar[int] = 1
    applies_to: ClassVar[frozenset[ScalarKind]] = NUMBER_KINDS

    lo: int | float | Decimal | None
    hi: int | float | Decimal | None

    def __post_init__(self) -> None:
        for bound in (self.lo, self.hi):
            if bound is not None and (isinstance(bound, bool) or not isinstance(bound, int | float | Decimal)):
                raise TypeError(f"range bounds must be numbers or None, not {bound!r}")
            if isinstance(bound, float) and math.isnan(bound):
                raise ValueError("range bounds cannot be NaN")
        if self.lo is not None and self.hi is not None and self.lo > self.hi:
            raise ValueError(f"range({self.lo}, {self.hi}) is empty")

    def params(self) -> dict[str, Any]:
        # A Decimal bound is written as text so no precision is lost in the manifest.
        return {"lo": _bound_data(self.lo), "hi": _bound_data(self.hi)}

    def failure(self, value: Any, owner: object) -> str | None:
        if not _finite(value):
            return _NOT_FINITE
        if (self.lo is not None and not value >= self.lo) or (self.hi is not None and not value <= self.hi):
            return f"must be within [{self.lo}, {self.hi}], not {value}"
        return None


@dataclass(frozen=True, slots=True)
class OrderedBefore(FieldConstraint):
    """This field is at most the named sibling field, when both are set."""

    name: ClassVar[str] = "ordered_before"
    version: ClassVar[int] = 1
    applies_to: ClassVar[frozenset[ScalarKind]] = ORDERED_KINDS

    other: str

    def params(self) -> dict[str, Any]:
        return {"other": self.other}

    def siblings(self) -> tuple[str, ...]:
        return (self.other,)

    def failure(self, value: Any, owner: object) -> str | None:
        other = getattr(owner, self.other)
        if other is None:
            return None
        if not (_finite(value) and _finite(other)):
            return _NOT_FINITE
        if value <= other:
            return None
        return f"must not be after {self.other} ({value} > {other})"


@dataclass(frozen=True, slots=True)
class ExactlyOneOf(ClassConstraint):
    """One and only one of the named fields is set (not ``None``)."""

    name: ClassVar[str] = "exactly_one_of"
    version: ClassVar[int] = 1

    names: tuple[str, ...]

    def __post_init__(self) -> None:
        if len(self.names) < 2 or len(set(self.names)) != len(self.names):
            raise ValueError("exactly_one_of needs at least two distinct field names")

    def params(self) -> dict[str, Any]:
        return {"fields": list(self.names)}

    def fields(self) -> tuple[str, ...]:
        return self.names

    def failure(self, owner: object) -> str | None:
        count = sum(getattr(owner, name) is not None for name in self.names)
        if count == 1:
            return None
        return f"exactly one of {', '.join(self.names)} must be set, {count} are"


def _bound_data(bound: int | float | Decimal | None) -> Any:
    """A range bound as manifest data: a Decimal as text, anything else as it is."""
    return str(bound) if isinstance(bound, Decimal) else bound


positive: Final = _Positive()
non_negative: Final = _NonNegative()
non_blank: Final = _NonBlank()


def range(lo: int | float | Decimal | None, hi: int | float | Decimal | None) -> Range:  # noqa: A001
    """The constraint ``lo <= value <= hi`` (a bound may be ``None``).

    Parameters
    ----------
    lo, hi : int | float | Decimal | None
        Inclusive bounds; ``None`` leaves that end open.

    Returns
    -------
    Range
        The constraint, for ``field(check=...)``.
    """
    return Range(lo, hi)


def ordered_before(other: str) -> OrderedBefore:
    """The constraint "this field is at most ``other``, when both are set".

    Parameters
    ----------
    other : str
        The name of a sibling field of the same class with the same kind of value.

    Returns
    -------
    OrderedBefore
        The constraint, for ``field(check=...)``.
    """
    return OrderedBefore(other)


def exactly_one_of(*names: str) -> ExactlyOneOf:
    """The class-level constraint "one and only one of these fields is set".

    Parameters
    ----------
    *names : str
        Two or more field names of the class.

    Returns
    -------
    ExactlyOneOf
        The constraint, for the class keyword ``checks=[...]``.
    """
    return ExactlyOneOf(tuple(names))


def _build_range(params: dict[str, Any]) -> Constraint:
    """Rebuild a ``Range`` from manifest parameters (a string bound is a Decimal)."""
    return Range(_bound_from_data(params["lo"]), _bound_from_data(params["hi"]))


#: How to rebuild each constraint of the vocabulary from its manifest parameters, by stable name.
VOCABULARY: Final[dict[str, Callable[[dict[str, Any]], Constraint]]] = {
    "positive": lambda params: positive,
    "non_negative": lambda params: non_negative,
    "non_blank": lambda params: non_blank,
    "range": _build_range,
    "ordered_before": lambda params: OrderedBefore(params["other"]),
    "exactly_one_of": lambda params: ExactlyOneOf(tuple(params["fields"])),
}


def constraint_from_data(data: dict[str, Any]) -> Constraint:
    """Rebuild a constraint from its manifest form (the inverse of ``Constraint.to_data``).

    Parameters
    ----------
    data : dict[str, Any]
        ``{"name": str, "version": int, "params": dict}`` as written by ``to_data``.

    Returns
    -------
    Constraint
        The constraint.

    Raises
    ------
    ValueError
        When the name is not in the vocabulary or the version is not the one this code implements.
    """
    build = VOCABULARY.get(data["name"])
    if build is None:
        raise ValueError(f"unknown constraint {data['name']!r}")
    built = build(data.get("params", {}))
    if built.version != data["version"]:
        raise ValueError(f"constraint {data['name']!r} is at version {built.version}, not {data['version']}")
    return built


def _bound_from_data(bound: Any) -> int | float | Decimal | None:
    """Read a range bound from manifest data; a string is a Decimal."""
    return Decimal(bound) if isinstance(bound, str) else bound
