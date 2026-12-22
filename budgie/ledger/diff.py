"""What separates two ledger states, in the shape the history and the project file read.

The comparison itself is the kernel's structural ``diff`` of the two graphs (a store whose map is the same object in
both states costs nothing); this module only gives its answer the names the ledger has always used: one ``MapDiff`` per
store, with the categorizations keyed by transaction id.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Generic, TypeVar

from budgie.graph import TypeDelta
from budgie.graph import diff as graph_diff
from budgie.ledger.ids import AccountId, CategoryId, GoalId, GroupId, MembershipId, PersonId, RuleId, TransactionId
from budgie.ledger.records.account import AccountRecord
from budgie.ledger.records.categories import CategoryRecord
from budgie.ledger.records.categorization import Categorization
from budgie.ledger.records.goals import GoalRecord
from budgie.ledger.records.groups import GroupRecord, MembershipRecord
from budgie.ledger.records.person import PersonRecord
from budgie.ledger.records.rules import RuleRecord
from budgie.ledger.records.transaction import TransactionRecord

if TYPE_CHECKING:
    from budgie.ledger.state import LedgerState

K = TypeVar("K")  # entry key (an id type)
V = TypeVar("V")  # entry value (a record type)

__all__ = [
    "diff",
    "MapDiff",
    "StateDiff",
]


def _empty() -> Mapping[Any, Any]:
    """Return a fresh empty read-only mapping (dataclass default factory)."""
    return MappingProxyType({})


@dataclass(frozen=True)
class MapDiff(Generic[K, V]):
    """Differences between two versions of one store.

    Attributes
    ----------
    added : Mapping[K, V]
        Entries present only in the new version.
    removed : Mapping[K, V]
        Entries present only in the old version.
    changed : Mapping[K, tuple[V, V]]
        Entries in both versions whose value differs, as ``(old, new)``.
    """
    added:   Mapping[K, V]              = field(default_factory=_empty)
    removed: Mapping[K, V]              = field(default_factory=_empty)
    changed: Mapping[K, tuple[V, V]]    = field(default_factory=_empty)

    def __bool__(self) -> bool:
        """True when anything was added, removed or changed."""
        return bool(self.added or self.removed or self.changed)


@dataclass(frozen=True)
class StateDiff:
    """Differences between two ``LedgerState`` versions, one ``MapDiff`` per collection."""
    persons:         MapDiff[PersonId, PersonRecord]            = field(default_factory=MapDiff)
    accounts:        MapDiff[AccountId, AccountRecord]          = field(default_factory=MapDiff)
    transactions:    MapDiff[TransactionId, TransactionRecord]  = field(default_factory=MapDiff)
    categories:      MapDiff[CategoryId, CategoryRecord]        = field(default_factory=MapDiff)
    categorizations: MapDiff[TransactionId, Categorization]     = field(default_factory=MapDiff)
    rules:           MapDiff[RuleId, RuleRecord]                = field(default_factory=MapDiff)
    groups:          MapDiff[GroupId, GroupRecord]              = field(default_factory=MapDiff)
    memberships:     MapDiff[MembershipId, MembershipRecord]    = field(default_factory=MapDiff)
    goals:           MapDiff[GoalId, GoalRecord]                = field(default_factory=MapDiff)

    def __bool__(self) -> bool:
        """True when any collection differs."""
        return any(md for md in self._parts().values())

    def _parts(self) -> dict[str, MapDiff[Any, Any]]:
        """Return the per-collection diffs keyed by collection name."""
        return {
            "persons": self.persons,
            "accounts": self.accounts,
            "transactions": self.transactions,
            "categories": self.categories,
            "categorizations": self.categorizations,
            "rules": self.rules,
            "groups": self.groups,
            "memberships": self.memberships,
            "goals": self.goals,
        }

    def summary(self) -> str:
        """Describe the diff in one line, e.g. ``"transactions +3 -1 ~2; accounts -1"``.

        Returns
        -------
        str
            ``+`` added, ``-`` removed, ``~`` changed per non-empty collection;
            ``"no changes"`` when the diff is empty.
        """
        parts = []
        for name, md in self._parts().items():
            if md:
                counts = (("+", len(md.added)), ("-", len(md.removed)), ("~", len(md.changed)))
                parts.append(f"{name} " + " ".join(f"{sign}{n}" for sign, n in counts if n))
        return "; ".join(parts) or "no changes"


def _map_diff(part: TypeDelta, by_transaction: bool = False) -> MapDiff[Any, Any]:
    """One store's part of the kernel's diff, as a ``MapDiff``.

    Parameters
    ----------
    part : TypeDelta
        The records of one type that were added, removed and changed.
    by_transaction : bool
        Key each entry by the transaction it belongs to instead of by its id (the categorizations, whose own id is
        derived from it).

    Returns
    -------
    MapDiff[Any, Any]
        Empty when nothing differs; otherwise read-only mappings.
    """
    if not part:
        return MapDiff()
    if by_transaction:
        return MapDiff(
            MappingProxyType({r.transaction_id: r for r in part.added.values()}),  # type: ignore[attr-defined]
            MappingProxyType({r.transaction_id: r for r in part.removed.values()}),  # type: ignore[attr-defined]
            MappingProxyType({c.new.transaction_id: (c.old, c.new) for c in part.changed.values()}),  # type: ignore[attr-defined]
        )
    return MapDiff(
        MappingProxyType(dict(part.added)),
        MappingProxyType(dict(part.removed)),
        MappingProxyType({id: (c.old, c.new) for id, c in part.changed.items()}),
    )


def diff(before: LedgerState, after: LedgerState) -> StateDiff:
    """Compare two ledger states.

    Parameters
    ----------
    before : LedgerState
        The old state.
    after : LedgerState
        The new state, typically ``before`` with a mutation applied.

    Returns
    -------
    StateDiff
        Per-collection added, removed and changed entries. Cascades appear
        explicitly, e.g. deleting an account also lists its transactions. The cost is that of the kernel's
        structural diff: nothing for a collection whose map is the same object in both states, and one pass
        over the collection when it changed.
    """
    if before is after:
        return StateDiff()
    delta = graph_diff(before.graph, after.graph)
    return StateDiff(
        persons=_map_diff(delta.of(PersonRecord)),
        accounts=_map_diff(delta.of(AccountRecord)),
        transactions=_map_diff(delta.of(TransactionRecord)),
        categories=_map_diff(delta.of(CategoryRecord)),
        categorizations=_map_diff(delta.of(Categorization), by_transaction=True),
        rules=_map_diff(delta.of(RuleRecord)),
        groups=_map_diff(delta.of(GroupRecord)),
        memberships=_map_diff(delta.of(MembershipRecord)),
        goals=_map_diff(delta.of(GoalRecord)),
    )
