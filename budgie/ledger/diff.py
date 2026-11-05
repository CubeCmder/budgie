from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Generic, TypeVar

from immutables import Map

if TYPE_CHECKING:
    from budgie.ledger.records.categorization import Categorization
    from budgie.ledger.ids import (
        AccountId, CategoryId, GoalId, GroupId, MembershipId, PersonId, RuleId, TransactionId,
    )
    from budgie.ledger.records.account import AccountRecord
    from budgie.ledger.records.categories import CategoryRecord
    from budgie.ledger.records.goals import GoalRecord
    from budgie.ledger.records.groups import GroupRecord, MembershipRecord
    from budgie.ledger.records.person import PersonRecord
    from budgie.ledger.records.rules import RuleRecord
    from budgie.ledger.records.transaction import TransactionRecord
    from budgie.ledger.state import LedgerState

K = TypeVar("K")  # entry key (an id type)
V = TypeVar("V")  # entry value (a record type)


class _Missing(Enum):
    """Typed sentinel: an enum member can be narrowed with ``is``, unlike a bare ``object()``."""
    MISSING = 0


MISSING = _Missing.MISSING

__all__ = [
    "diff",
    "StateDiff"
]


def _empty() -> Mapping[Any, Any]:
    """Return a fresh empty read-only mapping (dataclass default factory)."""
    return MappingProxyType({})


@dataclass(frozen=True)
class MapDiff(Generic[K, V]):
    """Differences between two versions of one ``Map``.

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


def diff_maps(before: Map[K, V], after: Map[K, V]) -> MapDiff[K, V]:
    """Compare two Maps by key.

    Parameters
    ----------
    before : Map[K, V]
        The old version.
    after : Map[K, V]
        The new version.

    Returns
    -------
    MapDiff[K, V]
        Added, removed and changed entries. Returns immediately when
        ``before is after`` (the common case for untouched collections);
        otherwise cost is O(len(before) + len(after)).
    """
    if before is after:
        return MapDiff()

    added: dict[K, V] = {}
    changed: dict[K, tuple[V, V]] = {}
    for key, new in after.items():
        old = before.get(key, MISSING)
        if old is MISSING:
            added[key] = new
        elif old is not new and old != new:
            changed[key] = (old, new)
    removed = {key: old for key, old in before.items() if key not in after}

    return MapDiff(MappingProxyType(added), MappingProxyType(removed), MappingProxyType(changed))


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
        explicitly, e.g. deleting an account also lists its transactions.
    """
    return StateDiff(
        persons=diff_maps(before.persons, after.persons),
        accounts=diff_maps(before.accounts, after.accounts),
        transactions=diff_maps(before.transactions, after.transactions),
        categories=diff_maps(before.categories, after.categories),
        categorizations=diff_maps(before.categorizations, after.categorizations),
        rules=diff_maps(before.rules, after.rules),
        groups=diff_maps(before.groups, after.groups),
        memberships=diff_maps(before.memberships, after.memberships),
        goals=diff_maps(before.goals, after.goals),
    )
