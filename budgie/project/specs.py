"""Rule specs as JSON text, for the ``rules`` table of a project file.

Each kind of spec has a name (``"regex"``, ``"all_of"``, ...). The name is part of the stored form,
because ``AllOf`` and ``AnyOf`` have the same shape and could not be told apart without it. A new
kind of spec is one entry in ``_KINDS``; files that hold the older kinds keep loading unchanged.

The amount and date limits of a rule are stored apart, in their own column (``dumps_constraints``).
They are not specs, so a limit found where a spec belongs is refused as an unknown kind.
"""
from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from typing import Any, Callable

from budgie.ledger.records.rules import (
    AllOf, AmountConstraint, AnyOf, Constraint, DateConstraint, Direction, KeywordSpec, MatchField, Not, RegexSpec,
    RuleSpec,
)

#: kind -> (spec class, spec -> dict, dict -> spec). Children are encoded and decoded by the callers.
_KINDS: dict[str, tuple[type, Callable[[Any], dict[str, Any]], Callable[[dict[str, Any]], Any]]] = {
    "regex": (RegexSpec,
              lambda s: {"pattern": s.pattern, "field": s.field.value},
              lambda d: RegexSpec(d["pattern"], MatchField(d["field"]))),
    "keyword": (KeywordSpec,
                lambda s: {"keyword": s.keyword, "threshold": s.threshold},
                lambda d: KeywordSpec(d["keyword"], d["threshold"])),
    "all_of": (AllOf,
               lambda s: {"specs": [to_data(c) for c in s.specs]},
               lambda d: AllOf(tuple(from_data(c) for c in d["specs"]))),
    "any_of": (AnyOf,
               lambda s: {"specs": [to_data(c) for c in s.specs]},
               lambda d: AnyOf(tuple(from_data(c) for c in d["specs"]))),
    "not": (Not,
            lambda s: {"spec": to_data(s.spec)},
            lambda d: Not(from_data(d["spec"]))),
}


def to_data(spec: RuleSpec) -> dict[str, Any]:
    """A spec as plain data, tagged with its kind.

    Parameters
    ----------
    spec : RuleSpec
        Any spec, nested to any depth.

    Returns
    -------
    dict[str, Any]
        ``{"kind": ..., <fields>}``; children appear as nested dicts of the same form.

    Raises
    ------
    TypeError
        If the spec is of a kind this module does not know.
    """
    for kind, (cls, encode, _) in _KINDS.items():
        if type(spec) is cls:
            return {"kind": kind, **encode(spec)}
    raise TypeError(f"cannot store a rule spec of type {type(spec).__name__}")


def from_data(data: dict[str, Any]) -> RuleSpec:
    """Rebuild a spec from ``to_data`` output.

    Parameters
    ----------
    data : dict[str, Any]
        A tagged dict.

    Returns
    -------
    RuleSpec
        The spec, with its children.

    Raises
    ------
    ValueError
        If the kind is unknown or a field is missing or of the wrong type.
    """
    kind = data.get("kind")
    entry = _KINDS.get(kind) if isinstance(kind, str) else None
    if entry is None:
        raise ValueError(f"unknown rule kind {kind!r}")
    try:
        result: RuleSpec = entry[2](data)
    except (KeyError, TypeError) as error:
        raise ValueError(f"malformed {kind!r} rule: {error!r}") from error
    return result


def dumps(spec: RuleSpec) -> str:
    """A spec as compact JSON text (keys sorted, so equal specs give equal text)."""
    return json.dumps(to_data(spec), separators=(",", ":"), sort_keys=True, ensure_ascii=False)


def loads(text: str) -> RuleSpec:
    """Rebuild a spec from ``dumps`` output.

    Raises
    ------
    ValueError
        If the text is not JSON or does not describe a spec.
    """
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("a rule spec must be a JSON object")
    return from_data(data)


#: kind -> (limit class, limit -> dict, dict -> limit). Numbers are stored as text, never as floats.
_CONSTRAINTS: dict[str, tuple[type, Callable[[Any], dict[str, Any]], Callable[[dict[str, Any]], Any]]] = {
    "amount": (AmountConstraint,
               lambda c: {"minimum": str(c.minimum), "maximum": None if c.maximum is None else str(c.maximum),
                          "direction": c.direction.value},
               lambda d: AmountConstraint(Decimal(d["minimum"]),
                                          None if d["maximum"] is None else Decimal(d["maximum"]),
                                          Direction(d["direction"]))),
    "date": (DateConstraint,
             lambda c: {"weekdays": sorted(c.weekdays), "days_of_month": sorted(c.days_of_month),
                        "start": None if c.start is None else c.start.isoformat(),
                        "end": None if c.end is None else c.end.isoformat()},
             lambda d: DateConstraint(frozenset(d["weekdays"]), frozenset(d["days_of_month"]),
                                      None if d["start"] is None else date.fromisoformat(d["start"]),
                                      None if d["end"] is None else date.fromisoformat(d["end"]))),
}


def constraints_to_data(constraints: Sequence[Constraint]) -> list[dict[str, Any]]:
    """The limits of a rule as plain data: a list of objects tagged with their kind.

    Raises
    ------
    TypeError
        If a limit is of a kind this module does not know.
    """
    found: list[dict[str, Any]] = []
    for constraint in constraints:
        for kind, (cls, encode, _) in _CONSTRAINTS.items():
            if type(constraint) is cls:
                found.append({"kind": kind, **encode(constraint)})
                break
        else:
            raise TypeError(f"cannot store a rule limit of type {type(constraint).__name__}")
    return found


def constraints_from_data(data: Any) -> tuple[Constraint, ...]:
    """Rebuild the limits of a rule from ``constraints_to_data`` output.

    Raises
    ------
    ValueError
        If ``data`` is not a list, a kind is unknown, a field is missing or of the wrong type,
        or a limit is not valid (for example a largest amount below the smallest).
    """
    if not isinstance(data, list):
        raise ValueError("the limits of a rule must be a list")
    found: list[Constraint] = []
    for item in data:
        kind = item.get("kind") if isinstance(item, dict) else None
        entry = _CONSTRAINTS.get(kind) if isinstance(kind, str) else None
        if entry is None:
            raise ValueError(f"unknown rule limit {kind!r}")
        try:
            found.append(entry[2](item))
        except (KeyError, TypeError, ArithmeticError) as error:      # ArithmeticError: Decimal("abc")
            raise ValueError(f"malformed {kind!r} limit: {error!r}") from error
    return tuple(found)


def dumps_constraints(constraints: Sequence[Constraint]) -> str:
    """The limits of a rule as compact JSON text (keys sorted, so equal limits give equal text)."""
    return json.dumps(constraints_to_data(constraints), separators=(",", ":"), sort_keys=True, ensure_ascii=False)


def loads_constraints(text: str) -> tuple[Constraint, ...]:
    """Rebuild the limits of a rule from ``dumps_constraints`` output.

    Raises
    ------
    ValueError
        If the text is not JSON or does not describe a list of limits (see ``constraints_from_data``).
    """
    data = json.loads(text)
    if not isinstance(data, list):
        raise ValueError("the limits of a rule must be a JSON list")
    return constraints_from_data(data)
