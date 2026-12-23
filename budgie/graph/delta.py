"""What a commit changed: the ``Delta`` (design 3.9).

A delta is exact and cheap: the commit computes it anyway. It is organised per node type and says which
records were added, which removed (as they were) and which changed (old and new), including everything a
cascade or an unlink did. Deltas compose with ``then``, so a history can fold several commits into one, and
``diff(before, after)`` (``budgie.graph.diff``) gives the same shape between any two graphs.
"""
from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from uuid import UUID

from budgie.graph.nodes import Node


@dataclass(frozen=True, slots=True)
class Change:
    """One record that was edited: what it was and what it is now (same id)."""

    old: Node
    new: Node

    def inverted(self) -> Change:
        """The change that undoes this one."""
        return Change(self.new, self.old)


def _freeze[V](entries: Mapping[UUID, V]) -> Mapping[UUID, V]:
    """A read-only view over a private copy."""
    return MappingProxyType(dict(entries))


@dataclass(frozen=True, slots=True)
class TypeDelta:
    """The changes to the records of one node type.

    Attributes
    ----------
    added : Mapping[UUID, Node]
        The records that now exist and did not.
    removed : Mapping[UUID, Node]
        The records that existed and no longer do, as they were.
    changed : Mapping[UUID, Change]
        The records that exist before and after with different content.
    """

    added: Mapping[UUID, Node]
    removed: Mapping[UUID, Node]
    changed: Mapping[UUID, Change]

    @classmethod
    def build(cls, added: Mapping[UUID, Node], removed: Mapping[UUID, Node],
              changed: Mapping[UUID, Change]) -> TypeDelta:
        """Make a ``TypeDelta`` from three mappings, copying them so the result cannot be altered."""
        return cls(_freeze(added), _freeze(removed), _freeze(changed))

    def __bool__(self) -> bool:
        return bool(self.added or self.removed or self.changed)

    def __len__(self) -> int:
        """The number of records touched."""
        return len(self.added) + len(self.removed) + len(self.changed)

    def inverted(self) -> TypeDelta:
        """The changes that undo these: what was added is removed, what was removed is added, each change is reversed."""
        return TypeDelta.build(self.removed, self.added, {id: c.inverted() for id, c in self.changed.items()})

    def pairs(self) -> Iterator[tuple[UUID, Node | None, Node | None]]:
        """Every touched record as ``(id, old or None, new or None)``."""
        for id, record in self.added.items():
            yield id, None, record
        for id, record in self.removed.items():
            yield id, record, None
        for id, change in self.changed.items():
            yield id, change.old, change.new

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, TypeDelta):
            return NotImplemented
        return (dict(self.added) == dict(other.added) and dict(self.removed) == dict(other.removed)
                and dict(self.changed) == dict(other.changed))

    __hash__ = None  # type: ignore[assignment]


_EMPTY_TYPE = TypeDelta.build({}, {}, {})


class Delta:
    """What one commit (or a run of commits) did, per node type.

    Parameters
    ----------
    parts : Mapping[type, TypeDelta]
        The non-empty changes by node type. An empty ``TypeDelta`` is dropped, so ``bool(delta)`` is false
        exactly when nothing changed.
    """

    __slots__ = ("_parts",)

    def __init__(self, parts: Mapping[type, TypeDelta] | None = None) -> None:
        self._parts: Mapping[type, TypeDelta] = MappingProxyType(
            {cls: part for cls, part in (parts or {}).items() if part}
        )

    @property
    def parts(self) -> Mapping[type, TypeDelta]:
        """The non-empty changes by node type (read-only)."""
        return self._parts

    @property
    def types(self) -> tuple[type, ...]:
        """The node types that changed."""
        return tuple(self._parts)

    def of(self, node_type: type) -> TypeDelta:
        """The changes to one node type; an empty ``TypeDelta`` when it did not change."""
        return self._parts.get(node_type, _EMPTY_TYPE)

    def __bool__(self) -> bool:
        return bool(self._parts)

    def __len__(self) -> int:
        """The number of records touched, over all types."""
        return sum(len(part) for part in self._parts.values())

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Delta):
            return NotImplemented
        return dict(self._parts) == dict(other._parts)

    __hash__ = None  # type: ignore[assignment]

    def __repr__(self) -> str:
        inside = ", ".join(
            f"{cls.__qualname__}(+{len(p.added)} -{len(p.removed)} ~{len(p.changed)})"
            for cls, p in self._parts.items()
        )
        return f"Delta({inside})"

    def inverted(self) -> Delta:
        """The delta that undoes this one (an undo is the inverse of the commit it reverts)."""
        return Delta({cls: part.inverted() for cls, part in self._parts.items()})

    def then(self, later: Delta) -> Delta:
        """Compose two deltas: this one first, then ``later``, as one delta from the start to the end.

        A record added and then removed disappears from the result; one removed and then added again is a
        change (or nothing when it came back equal); one changed twice is one change from the first old to
        the last new.

        Parameters
        ----------
        later : Delta
            The delta of what happened next. It must start where this one ends.

        Returns
        -------
        Delta
            The net effect.

        Raises
        ------
        ValueError
            When ``later`` does not start where this delta ends (a record it says it replaced is not the
            record this delta left).
        """
        return Delta.compose((self, later))

    @classmethod
    def compose(cls, deltas: Iterable[Delta]) -> Delta:
        """Fold a run of deltas into one, from the start of the first to the end of the last (see ``then``).

        One pass over what the deltas hold: a large delta followed by hundreds of small ones costs the sum of their
        sizes. Folding with ``then`` one after the other would copy the growing total at every step.

        Parameters
        ----------
        deltas : Iterable[Delta]
            The deltas, oldest first. Each must start where the one before it ends.

        Returns
        -------
        Delta
            The net effect; an empty delta for no deltas.

        Raises
        ------
        ValueError
            When a delta does not start where the ones before it end (a record it says it replaced is not the
            record they left).
        """
        net: dict[type, dict[UUID, tuple[Node | None, Node | None]]] = {}
        for each in deltas:
            for node_type, part in each._parts.items():
                known = net.setdefault(node_type, {})
                for id, old, new in part.pairs():
                    if id not in known:
                        known[id] = (old, new)
                        continue
                    first, middle = known[id]
                    if middle is not old and middle != old:
                        raise ValueError(f"{node_type.__qualname__} {id}: the second delta does not start where "
                                         f"the first ends")
                    known[id] = (first, new)
        return delta_from_pairs(net)


def _from_pairs(pairs: Mapping[UUID, tuple[Node | None, Node | None]]) -> TypeDelta:
    """Sort ``(old, new)`` pairs into added, removed and changed; a pair with nothing to say is dropped."""
    added: dict[UUID, Node] = {}
    removed: dict[UUID, Node] = {}
    changed: dict[UUID, Change] = {}
    for id, (old, new) in pairs.items():
        if old is None and new is None:
            continue
        if old is None:
            assert new is not None
            added[id] = new
        elif new is None:
            removed[id] = old
        elif old is not new and old != new:
            changed[id] = Change(old, new)
    return TypeDelta.build(added, removed, changed)


def delta_from_pairs(pairs: Mapping[type, Mapping[UUID, tuple[Node | None, Node | None]]]) -> Delta:
    """Make a ``Delta`` from ``{type: {id: (old or None, new or None)}}``; equal pairs are dropped.

    Parameters
    ----------
    pairs : Mapping[type, Mapping[UUID, tuple[Node | None, Node | None]]]
        For every touched id its record before and after, ``None`` for absent.

    Returns
    -------
    Delta
        The sorted-out delta.
    """
    return Delta({cls: _from_pairs(per_type) for cls, per_type in pairs.items()})
