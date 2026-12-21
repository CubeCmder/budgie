"""What a commit changed: the ``Delta`` (design 3.9).

A delta is exact and cheap: the commit computes it anyway. It is organised per node type and says which
records were added, which removed (as they were) and which changed (old and new), including everything a
cascade or an unlink did. Deltas compose with ``then``, so a history can fold several commits into one, and
``diff(before, after)`` (``budgie.graph.diff``) gives the same shape between any two graphs.
"""
from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from uuid import UUID

from budgie.graph.nodes import Node


@dataclass(frozen=True, slots=True)
class Change:
    """One record that was edited: what it was and what it is now (same id)."""

    old: Node
    new: Node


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
        parts: dict[type, TypeDelta] = {}
        for cls in (*self._parts, *(c for c in later._parts if c not in self._parts)):
            net: dict[UUID, tuple[Node | None, Node | None]] = {
                id: (old, new) for id, old, new in self.of(cls).pairs()
            }
            for id, old, new in later.of(cls).pairs():
                if id in net:
                    first_old, middle = net[id]
                    if middle != old:
                        raise ValueError(f"{cls.__qualname__} {id}: the second delta does not start where "
                                         f"the first ends")
                    net[id] = (first_old, new)
                else:
                    net[id] = (old, new)
            parts[cls] = _from_pairs(net)
        return Delta(parts)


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
