"""Rule specs as JSON text, for the ``rules`` table of a project file.

Each kind of spec has a name (``"regex"``, ``"all_of"``, ...). The name is part of the stored form,
because ``AllOf`` and ``AnyOf`` have the same shape and could not be told apart without it. A new
kind of spec is one entry in ``_KINDS``; files that hold the older kinds keep loading unchanged.
"""
from __future__ import annotations

import json
from typing import Any, Callable

from budgie.records.rules import AllOf, AnyOf, KeywordSpec, MatchField, Not, RegexSpec, RuleSpec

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
