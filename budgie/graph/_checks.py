"""The checks a commit runs on the end state of a transaction (private to the kernel).

Every function reads the *final* graph and the records the commit added or changed, and appends
``Violation``s to a list. Nothing here changes a graph. Only touched records are checked: what a commit did not
touch was valid before and cannot become invalid by itself (a delete never leaves a dangling reference, because
the closure cascades, unlinks or refuses it).
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from enum import Enum
from operator import attrgetter
from typing import TYPE_CHECKING, Any
from uuid import UUID

from budgie.graph._plans import Plans
from budgie.graph.edges import Edge
from budgie.graph.ids import Id
from budgie.graph.nodes import Node
from budgie.graph.violations import (
    DuplicateKey, ReferenceCycle, ReferenceDangling, ReferenceInvalid, ReferenceMissing,
    ReferenceWrongType, Violation,
)

if TYPE_CHECKING:
    from budgie.graph.graph import Graph


def reference_values(edge: Edge, record: Node) -> Iterator[Any]:
    """The values a reference field holds: one for a single reference, one per item for a collection."""
    value = getattr(record, edge.field)
    if edge.many and value is not None:
        yield from value
    else:
        yield value


def check_references(graph: Graph, records: Iterable[Node], plans: Plans, found: list[Violation]) -> None:
    """Every reference of the records resolves, to the right kind, or is an allowed enum member.

    Parameters
    ----------
    graph : Graph
        The end state.
    records : Iterable[Node]
        The records to check, as they are in ``graph``.
    plans : Plans
        The plans of the schema.
    found : list[Violation]
        Where violations are appended (``ReferenceMissing``, ``ReferenceInvalid``, ``ReferenceDangling`` and
        ``ReferenceWrongType``).
    """
    kind_of = graph.index.kind_of
    by_type: dict[type, list[Node]] = {}
    for record in records:
        by_type.setdefault(type(record), []).append(record)
    for cls, held in by_type.items():
        for edge in plans.by_type[cls].edges:
            if edge.many:
                for record in held:
                    for value in _items(edge, record):
                        _check_reference(kind_of, cls, record, edge, value, found)
                continue
            # A single reference, one column at a time: the common case (an ``Id`` of the right kind that exists, or
            # an optional ``None``) is settled by a test or two; everything else is judged by ``_check_reference``,
            # the one place that words each violation.
            targets = edge.targets
            optional = edge.optional
            for record, value in zip(held, map(attrgetter(edge.field), held)):
                kind = type(value)
                if kind is Id:
                    actual = kind_of(value)
                    if actual is value.kind and actual in targets:
                        continue
                elif kind is UUID:
                    # A plain UUID (a caller that passes one, or a decoder) names no kind: the target's own kind is
                    # the only thing to test, as in ``_check_reference``.
                    if kind_of(value) in targets:
                        continue
                elif value is None and optional:
                    continue
                _check_reference(kind_of, cls, record, edge, value, found)


def _items(edge: Edge, record: Node) -> Iterator[Any]:
    """The values to check in a reference field: the items of a collection (``None`` when it is unset), or the one value."""
    value = getattr(record, edge.field)
    if edge.many and value is not None:
        return iter(value)  # type: ignore[no-any-return]
    return iter((value,))


def _check_reference(kind_of: Callable[[UUID], type | None], cls: type, record: Node, edge: Edge, value: Any,
                     found: list[Violation]) -> None:
    """Check one value of a reference field of a record; append a violation when it is wrong."""
    if value is None:
        if not edge.optional:
            found.append(ReferenceMissing(cls, record.id, edge.field))
    elif isinstance(value, Enum):
        if type(value) not in edge.enums:
            found.append(ReferenceInvalid(cls, record.id, edge.field, value))
    elif isinstance(value, UUID):
        actual = kind_of(value)
        if actual is None:
            found.append(ReferenceDangling(cls, record.id, edge.field, value))
        elif actual not in edge.targets or (isinstance(value, Id) and value.kind is not actual):
            found.append(ReferenceWrongType(cls, record.id, edge.field, value, actual))
    else:
        found.append(ReferenceInvalid(cls, record.id, edge.field, value))


def check_constraints(graph: Graph, records: Iterable[Node], plans: Plans, found: list[Violation]) -> None:
    """Field and class constraints of the declared vocabulary (skipped for a type that has none)."""
    for record in records:
        if plans.by_type[type(record)].needs_check:
            found.extend(graph.schema.check(record))


def check_unique(graph: Graph, records: Sequence[Node], plans: Plans, found: list[Violation],
                 written: Mapping[UUID, Node]) -> None:
    """No unique key is held by more than one record of the end state.

    Only the keys of the touched records are looked at, through the key index. A key held by more than one record
    is reported **once**, with every holder, however many of them the commit wrote. ``None`` is a value like any
    other. Nothing is computed for a key held once (the whole success path), and the order of the writes is worked
    out only when a clash is found.

    Parameters
    ----------
    graph : Graph
        The end state.
    records : Sequence[Node]
        The records the commit added or changed, as they are in ``graph``.
    plans : Plans
        The plans of the schema.
    found : list[Violation]
        Where ``DuplicateKey`` violations are appended.
    written : Mapping[UUID, Node]
        The records of the commit by id, in the order they were written (the order of a ``DuplicateKey``'s
        ``written``).
    """
    reported: set[tuple[type, int, Any]] = set()
    touched: set[UUID] | None = None
    rank: dict[UUID, int] | None = None
    for record in records:
        cls = type(record)
        for position, key in enumerate(plans.by_type[cls].keys):
            value = key.of(record)
            bucket = graph.index.lookup_key(cls, position, value)
            if len(bucket) < 2:
                continue
            clash = (cls, position, value)
            if clash in reported:
                continue
            reported.add(clash)
            if touched is None or rank is None:  # first clash: pay for the order of the writes, once
                touched = {each.id for each in records}
                rank = {id: place for place, id in enumerate(written)}
            holders = list(bucket)
            mine = sorted((each for each in holders if each in touched), key=lambda i: (rank.get(i, len(rank)), i.int))
            there = sorted((each for each in holders if each not in touched), key=lambda i: i.int)
            found.append(DuplicateKey(cls, mine[0], key.fields, value, tuple(mine), tuple(there)))


def check_cycles(graph: Graph, records: Iterable[Node], plans: Plans, found: list[Violation]) -> None:
    """No cycle of the edges that the schema says can close one is reachable from a touched record.

    The base graph was acyclic, so a cycle in the end state passes through a touched record. One depth-first
    search from all the touched records at once (three colours: unseen, on the path, finished) finds them, and
    a record finished once is never searched again, so writing a tree of ``n`` records costs O(n) and one
    edit costs the depth of the record. Only the cyclic edges are followed, so the search stays inside the
    types of the component. Each back edge found is one cycle, reported at the record that holds the reference closing it (a cycle
    that several touched records lie on is found once, because the search never re-enters a finished record).
    """
    state: dict[UUID, bool] = {}  # id -> True while on the current path, False once finished
    for record in records:
        if not plans.by_type[type(record)].cycle_edges or record.id in state:
            continue
        state[record.id] = True
        path: list[tuple[UUID, list[tuple[UUID, str]], int]] = [(record.id, _successors(graph, plans, record.id), 0)]
        while path:
            current, successors, position = path.pop()
            if position == len(successors):
                state[current] = False
                continue
            path.append((current, successors, position + 1))
            nxt, field = successors[position]
            seen = state.get(nxt)
            if seen is None:
                state[nxt] = True
                path.append((nxt, _successors(graph, plans, nxt), 0))
            elif seen:  # an edge back to a record on the path: a cycle
                members = [each[0] for each in path]
                members = members[members.index(nxt):]
                cls = graph.index.ids[current]
                found.append(ReferenceCycle(cls, current, field, tuple(members)))


def _successors(graph: Graph, plans: Plans, node_id: UUID) -> list[tuple[UUID, str]]:
    """The ids a record points at along the cyclic edges of its type, with the field that holds each."""
    cls = graph.index.kind_of(node_id)
    if cls is None:
        return []
    record: Node = graph.get(cls, node_id)
    return [(value, edge.field) for edge in plans.by_type[cls].cycle_edges
            for value in reference_values(edge, record) if isinstance(value, UUID)]
