"""The delete question (design 3.4): what a delete would take, unlink and be blocked by.

``Graph.plan_delete`` computes a ``DeletePlan`` without changing anything, so the GUI can ask the person
before it commits; a commit uses the same closure, so the plan and the effect cannot differ.
"""
from __future__ import annotations

from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING
from uuid import UUID

from budgie.graph.edges import Edge
from budgie.graph.refs import OnDelete
from budgie.graph.violations import Violation

if TYPE_CHECKING:
    from budgie.graph.graph import Graph


@dataclass(frozen=True, slots=True)
class Removal:
    """One record a delete takes.

    Attributes
    ----------
    node_type : type
        Its node type.
    id : UUID
        Its id.
    explicit : bool
        It was asked for (a root of the delete); otherwise a cascade took it.
    silent : bool
        The question does not list it: every edge that took it is part of its identity (a part of the
        target, like the categorization of a transaction). Never true for an explicit root.
    """

    node_type: type
    id: UUID
    explicit: bool
    silent: bool


@dataclass(frozen=True, slots=True)
class Unlink:
    """A reference that a delete clears (``None``, or the id removed from a collection).

    Attributes
    ----------
    node_type : type
        The type of the record that keeps living.
    id : UUID
        Its id.
    field : str
        The field that is cleared.
    target : UUID
        The deleted record the field pointed at.
    """

    node_type: type
    id: UUID
    field: str
    target: UUID


@dataclass(frozen=True, slots=True)
class Blocker:
    """A record that forbids the delete (a ``RESTRICT`` reference to something that would go).

    Attributes
    ----------
    node_type : type
        The type of the record that holds the reference.
    id : UUID
        Its id.
    field : str
        The restricting field.
    target : UUID
        The record that would be deleted.
    """

    node_type: type
    id: UUID
    field: str
    target: UUID

    def violation(self) -> Violation:
        """This blocker as a ``Violation`` (``kind="restrict"``)."""
        return Violation("restrict", self.node_type, self.id, self.field, self.target,
                         f"{self.node_type.__qualname__} {self.id} holds {self.target} in {self.field!r}, "
                         f"which forbids deleting it")


@dataclass(frozen=True, slots=True)
class DeletePlan:
    """The full effect of deleting some records, computed and not applied.

    Attributes
    ----------
    deleted : tuple[Removal, ...]
        Every record that goes, the roots that exist first, then the cascade in breadth-first order (ids
        sorted within a level, so the plan is deterministic).
    unlinked : tuple[Unlink, ...]
        The references that are cleared in records that stay.
    blocked : tuple[Blocker, ...]
        The references that forbid the delete; when there are any, a commit refuses it.
    """

    deleted: tuple[Removal, ...]
    unlinked: tuple[Unlink, ...]
    blocked: tuple[Blocker, ...]

    @property
    def allowed(self) -> bool:
        """True when nothing blocks the delete."""
        return not self.blocked

    @property
    def listed(self) -> tuple[Removal, ...]:
        """What the delete question should list: the deleted records that are not silent."""
        return tuple(each for each in self.deleted if not each.silent)

    @property
    def silent(self) -> tuple[Removal, ...]:
        """The deleted records that are a part of their target and need no question."""
        return tuple(each for each in self.deleted if each.silent)

    @property
    def ids(self) -> frozenset[UUID]:
        """The ids of every deleted record."""
        return frozenset(each.id for each in self.deleted)

    def violations(self) -> tuple[Violation, ...]:
        """The blockers as violations."""
        return tuple(each.violation() for each in self.blocked)


def plan_deletes(graph: Graph, roots: Iterable[UUID]) -> DeletePlan:
    """Work out the closure of deleting some records of a graph.

    The cascade is followed transitively. A record that is both cascaded and unlinked is deleted (cascade
    wins). A ``RESTRICT`` reference blocks only when its holder stays.

    Parameters
    ----------
    graph : Graph
        The graph to read; it is not changed.
    roots : Iterable[UUID]
        The ids to delete. An id the graph does not hold is ignored (deleting nothing is a no-op).

    Returns
    -------
    DeletePlan
        The plan.
    """
    kind_of = graph.index.kind_of
    explicit: dict[UUID, type] = {}
    for each in sorted(set(roots), key=lambda i: i.int):
        kind = kind_of(each)
        if kind is not None:
            explicit[each] = kind
    kinds: dict[UUID, type] = dict(explicit)
    reasons: dict[UUID, list[Edge]] = {}
    order: list[UUID] = list(explicit)
    unlinks: list[tuple[type, UUID, Edge, UUID]] = []
    restricts: list[tuple[type, UUID, Edge, UUID]] = []
    queue: deque[UUID] = deque(explicit)
    while queue:
        target = queue.popleft()
        for edge in graph.schema.edges_into(kinds[target]):
            for holder in sorted(graph.index.lookup(edge.source, edge.field, target), key=lambda i: i.int):
                if edge.policy is OnDelete.CASCADE:
                    reasons.setdefault(holder, []).append(edge)
                    if holder not in kinds:
                        kinds[holder] = edge.source
                        order.append(holder)
                        queue.append(holder)
                elif edge.policy is OnDelete.UNLINK:
                    unlinks.append((edge.source, holder, edge, target))
                else:
                    restricts.append((edge.source, holder, edge, target))
    deleted = tuple(
        Removal(kinds[each], each, each in explicit,
                each not in explicit and all(edge.silent for edge in reasons[each]))
        for each in order
    )
    return DeletePlan(
        deleted,
        tuple(Unlink(cls, holder, edge.field, target) for cls, holder, edge, target in unlinks
              if holder not in kinds),
        tuple(Blocker(cls, holder, edge.field, target) for cls, holder, edge, target in restricts
              if holder not in kinds),
    )
