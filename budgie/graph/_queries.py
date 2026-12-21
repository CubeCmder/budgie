"""The query primitives that walk or look up through the index (private; ``Graph`` exposes them).

Every function here costs in proportion to its answer, never to the size of the graph: a lookup by key is one
index probe, and a walk over a tree touches only the records it returns.
"""
from __future__ import annotations

from enum import Enum
from typing import TYPE_CHECKING, Any
from uuid import UUID

from budgie.graph.edges import Edge
from budgie.graph.nodes import Node

if TYPE_CHECKING:
    from budgie.graph.graph import Graph


def find_by_key(graph: Graph, node_type: type[Node], values: dict[str, Any]) -> Node | None:
    """The record of a type that holds a unique key, or ``None`` (one probe of the key index).

    Parameters
    ----------
    graph : Graph
        The graph to search.
    node_type : type[Node]
        A registered node type with at least one ``unique=`` key.
    values : dict[str, Any]
        One value for each field of one unique key, by name (a raw value: it is normalized here).

    Returns
    -------
    Node | None
        The record, or ``None`` when no record holds that key.

    Raises
    ------
    TypeError
        When the names are not exactly the fields of one unique key of the type.
    """
    graph.all(node_type)  # a clear KeyError for an unregistered type
    wanted = set(values)
    for position, key in enumerate(graph.schema.unique(node_type)):
        if set(key.fields) == wanted:
            bucket = graph.index.lookup_key(node_type, position, key.of_values(values))
            if not bucket:
                return None
            if len(bucket) > 1:  # a commit refuses this, so it means the index and the records disagree
                raise RuntimeError(f"{node_type.__qualname__}: unique key {key.fields} is held by {len(bucket)} records")
            return graph.get(node_type, next(iter(bucket)))
    keys = graph.schema.key_fields(node_type)
    shown = "; ".join(", ".join(each) for each in keys) if keys else "none"
    raise TypeError(f"find({node_type.__qualname__}, {', '.join(sorted(wanted))}): the names must be exactly "
                    f"the fields of one unique key (keys: {shown})")


def _self_edge(graph: Graph, via: Any) -> Edge:
    """The edge named by ``via``, which must be a field of a type that points at its own type."""
    edge = graph.schema.edge(via)
    if edge.source not in edge.targets:
        raise ValueError(f"{edge.source.__qualname__}.{edge.field} does not point at {edge.source.__qualname__}: "
                         f"ancestors and descendants follow an edge from a type to itself")
    return edge


def _id_of(item: UUID | Node) -> UUID:
    """The id of a record or an id as given."""
    return item.id if isinstance(item, Node) else item


def ancestors(graph: Graph, item: UUID | Node, via: Any) -> tuple[UUID, ...]:
    """The nodes above one along a self-referencing edge, nearest first.

    Parameters
    ----------
    graph : Graph
        The graph to read.
    item : UUID | Node
        A record, or the id of one, of the edge's source type (``KeyError`` when there is none).
    via : EdgeRef
        The edge, such as ``edge(Category, "parent")``.

    Returns
    -------
    tuple[UUID, ...]
        The ids of the nodes reached by following the edge from ``item``: the parent, its parent, and so on,
        each once. A step that lands on an enum member (the field may hold one) ends the walk without being
        listed; read it from the last record. For an edge that holds several references (a collection) the
        walk is breadth first, and the ids of one level are ordered by their number.
    """
    edge = _self_edge(graph, via)
    first = _id_of(item)
    found: list[UUID] = []
    seen = {first}
    level = [first]
    while level:
        nxt: list[UUID] = []
        for current in level:
            held = getattr(graph.get(edge.source, current), edge.field)
            for target in (held if edge.many and held is not None else (held,)):
                if isinstance(target, UUID) and target not in seen and graph.index.kind_of(target) is edge.source:
                    seen.add(target)
                    nxt.append(target)
        nxt.sort(key=lambda each: each.int)
        found.extend(nxt)
        level = nxt
    return tuple(found)


def descendants(graph: Graph, item: UUID | Node | Enum, via: Any) -> tuple[UUID, ...]:
    """Every node below one along a self-referencing edge, through the reverse index (no scan).

    Parameters
    ----------
    graph : Graph
        The graph to read.
    item : UUID | Node | Enum
        A record or an id of the edge's source type, or a member of an enum that the edge may hold (the
        categories under the Expense kind).
    via : EdgeRef
        The edge, such as ``edge(Category, "parent")``.

    Returns
    -------
    tuple[UUID, ...]
        The ids of the records that point at ``item`` through the edge, then those that point at them, and so
        on, each once, in breadth-first order; the ids of one level are ordered by their number. ``item`` is
        not in the result.
    """
    edge = _self_edge(graph, via)
    start: UUID | Enum
    if isinstance(item, Enum):
        if type(item) not in edge.enums:
            raise ValueError(f"{type(item).__qualname__} is not an enum that {edge.source.__qualname__}."
                             f"{edge.field} may hold")
        start = item
    else:
        start = _id_of(item)
        graph.get(edge.source, start)
    found: list[UUID] = []
    seen: set[UUID] = set()
    parents: list[UUID | Enum] = [start]
    while parents:
        below: set[UUID] = set()
        for parent in parents:
            below.update(graph.index.lookup(edge.source, edge.field, parent))
        below -= seen
        seen |= below
        level = sorted(below, key=lambda each: each.int)
        found.extend(level)
        parents = list(level)
    return tuple(found)
