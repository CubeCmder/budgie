"""Structural ``diff(before, after)``: what separates any two graphs of one schema (design 3.9).

``immutables.Map`` has no structural diff, so a type whose map differs costs O(n) for that type (about 100 ms for
one change in 200,000 records); a type whose map is the *same object* in both graphs costs nothing. That is
the right tool for saving (compare with the last saved graph; correct across undo, redo and jumps) and the
wrong one for history, which uses the delta of the commit.
"""
from __future__ import annotations

from uuid import UUID

from budgie.graph.delta import Change, Delta, TypeDelta
from budgie.graph.graph import Graph
from budgie.graph.nodes import Node


def diff(before: Graph, after: Graph) -> Delta:
    """The changes that turn one graph into another.

    Parameters
    ----------
    before : Graph
        The starting graph.
    after : Graph
        The end graph; it must be bound to the same schema.

    Returns
    -------
    Delta
        The same shape a commit's delta has: per type, the records added (present only in ``after``), removed
        (only in ``before``, as they were) and changed (in both, unequal). Records inside each part are
        ordered by id so the result is deterministic. Types whose maps are the same object are skipped.

    Raises
    ------
    ValueError
        When the graphs are bound to different schemas.
    """
    if before.schema is not after.schema:
        raise ValueError("diff compares two graphs of the same schema")
    parts: dict[type, TypeDelta] = {}
    for cls in before.schema.types:
        old, new = before.all(cls), after.all(cls)
        if old is new:
            continue
        added: dict[UUID, Node] = {}
        changed: dict[UUID, Change] = {}
        for id, record in new.items():
            stored = old.get(id)
            if stored is None:
                added[id] = record
            elif stored is not record and stored != record:
                changed[id] = Change(stored, record)
        removed = {id: record for id, record in old.items() if id not in new}
        parts[cls] = TypeDelta.build(
            dict(sorted(added.items(), key=_by_id)),
            dict(sorted(removed.items(), key=_by_id)),
            dict(sorted(changed.items(), key=_by_id)),
        )
    return Delta(parts)


def _by_id(item: tuple[UUID, object]) -> int:
    """Sort key: the id as a number."""
    return item[0].int
