"""What separates two ledger states, in the shape the history and the project file read.

The comparison itself is the kernel's ``Graph.changes_since`` (the deltas the commits recorded when they can be
composed, the structural ``diff`` otherwise; the answer is the same); this module only gives its answer the names the
ledger has always used: one ``MapDiff`` per
store, with the categorizations keyed by transaction id.
"""
from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Generic, TypeVar

from budgie.graph import Change, TypeDelta
from budgie.ledger.ids import (
    AccountId, AnyGoalId, CategoryGoalId, CategoryId, GroupGoalId, GroupId, MembershipId, PersonId, RuleId, TransactionId,
)
from budgie.ledger.records.account import AccountRecord
from budgie.ledger.records.categories import CategoryRecord
from budgie.ledger.records.categorization import Categorization
from budgie.ledger.records.goals import AnyGoal, CategoryGoalRecord, GroupGoalRecord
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


#: The one empty read-only mapping every part of a diff starts from. It cannot change, so sharing it is safe, and it
#: matters: the session keeps a diff for each step of its history, and a diff of nine stores has twenty-seven of them.
_EMPTY_MAPPING: Mapping[Any, Any] = MappingProxyType({})


def _empty() -> Mapping[Any, Any]:
    """Return the shared empty read-only mapping (dataclass default factory)."""
    return _EMPTY_MAPPING


@dataclass(frozen=True, slots=True)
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


#: The one empty ``MapDiff`` every untouched store of a diff shares (it cannot change).
_NO_CHANGES: MapDiff[Any, Any] = MapDiff()


def _no_changes() -> MapDiff[Any, Any]:
    """Return the shared empty ``MapDiff`` (dataclass default factory)."""
    return _NO_CHANGES


@dataclass(frozen=True, slots=True)
class StateDiff:
    """Differences between two ``LedgerState`` versions, one ``MapDiff`` per collection."""
    persons:         MapDiff[PersonId, PersonRecord]            = field(default_factory=_no_changes)
    accounts:        MapDiff[AccountId, AccountRecord]          = field(default_factory=_no_changes)
    transactions:    MapDiff[TransactionId, TransactionRecord]  = field(default_factory=_no_changes)
    categories:      MapDiff[CategoryId, CategoryRecord]        = field(default_factory=_no_changes)
    categorizations: MapDiff[TransactionId, Categorization]     = field(default_factory=_no_changes)
    rules:           MapDiff[RuleId, RuleRecord]                = field(default_factory=_no_changes)
    groups:          MapDiff[GroupId, GroupRecord]              = field(default_factory=_no_changes)
    memberships:     MapDiff[MembershipId, MembershipRecord]    = field(default_factory=_no_changes)
    category_goals:  MapDiff[CategoryGoalId, CategoryGoalRecord] = field(default_factory=_no_changes)
    group_goals:     MapDiff[GroupGoalId, GroupGoalRecord]       = field(default_factory=_no_changes)

    @property
    def goals(self) -> MapDiff[AnyGoalId, AnyGoal]:
        """The two stores of goals as one: what was added, removed and changed among the goals of either type.

        A change of the unit of a category goal is one goal changed; a change of the unit of a group goal is another
        goal (the unit is part of its identity), so it is one removed and one added. The ids of the two types never
        meet (each type derives its ids in a namespace of its own).

        Returns
        -------
        MapDiff[AnyGoalId, AnyGoal]
            The diff of the only store that changed, the shared empty diff when none did, else a merged copy.
        """
        by_category, by_group = self.category_goals, self.group_goals
        if not by_group:
            return by_category     # type: ignore[return-value]
        if not by_category:
            return by_group        # type: ignore[return-value]
        return MapDiff(
            {**by_category.added, **by_group.added},
            {**by_category.removed, **by_group.removed},
            {**by_category.changed, **by_group.changed},
        )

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
            "category_goals": self.category_goals,
            "group_goals": self.group_goals,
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


class _Pairs(Mapping[Any, tuple[Any, Any]]):
    """A read-only view of the changed records of a ``TypeDelta`` as ``{id: (old, new)}``, copying nothing.

    A diff and the delta it was made from hold the same facts: this view lets the diff point at the delta's own
    mappings instead of keeping a second copy (the session keeps a diff for every step of its history).

    Parameters
    ----------
    changed : Mapping[Any, Change]
        The ``changed`` mapping of a ``TypeDelta``.
    """

    __slots__ = ("_changed",)

    def __init__(self, changed: Mapping[Any, Change]) -> None:
        self._changed = changed

    def __getitem__(self, key: Any) -> tuple[Any, Any]:
        change = self._changed[key]
        return change.old, change.new

    def __iter__(self) -> Iterator[Any]:
        return iter(self._changed)

    def __len__(self) -> int:
        return len(self._changed)


def _map_diff(part: TypeDelta, by_transaction: bool = False) -> MapDiff[Any, Any]:
    """One store's part of the kernel's changes, as a ``MapDiff``.

    Parameters
    ----------
    part : TypeDelta
        The records of one type that were added, removed and changed.
    by_transaction : bool
        Key each entry by the transaction it belongs to instead of by its id (the categorizations, whose own id is
        derived from it). That re-keys, so it copies; every other store is a view of the delta's own mappings.

    Returns
    -------
    MapDiff[Any, Any]
        The shared empty diff when nothing differs; otherwise read-only mappings.
    """
    if not part:
        return _NO_CHANGES
    if by_transaction:
        return MapDiff(
            _view({r.transaction_id: r for r in part.added.values()}),  # type: ignore[attr-defined]
            _view({r.transaction_id: r for r in part.removed.values()}),  # type: ignore[attr-defined]
            _view({c.new.transaction_id: (c.old, c.new) for c in part.changed.values()}),  # type: ignore[attr-defined]
        )
    return MapDiff(
        part.added if part.added else _EMPTY_MAPPING,
        part.removed if part.removed else _EMPTY_MAPPING,
        _Pairs(part.changed) if part.changed else _EMPTY_MAPPING,
    )


def _view(made: dict[Any, Any]) -> Mapping[Any, Any]:
    """A read-only view of a dict just made, or the shared empty mapping when it is empty.

    Parameters
    ----------
    made : dict[Any, Any]
        A dict nobody else holds.

    Returns
    -------
    Mapping[Any, Any]
        ``made`` behind a ``MappingProxyType``, or ``_EMPTY_MAPPING`` (so that a side of a diff that holds nothing costs
        no memory).
    """
    return MappingProxyType(made) if made else _EMPTY_MAPPING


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
        explicitly, e.g. deleting an account also lists its transactions. The cost is that of
        ``Graph.changes_since``: the size of the change when ``before`` is a recent ancestor or descendant of
        ``after`` (an edit, an undo), one pass over each store that differs otherwise.
    """
    if before is after:
        return StateDiff()
    delta = after.graph.changes_since(before.graph)
    return StateDiff(
        persons=_map_diff(delta.of(PersonRecord)),
        accounts=_map_diff(delta.of(AccountRecord)),
        transactions=_map_diff(delta.of(TransactionRecord)),
        categories=_map_diff(delta.of(CategoryRecord)),
        categorizations=_map_diff(delta.of(Categorization), by_transaction=True),
        rules=_map_diff(delta.of(RuleRecord)),
        groups=_map_diff(delta.of(GroupRecord)),
        memberships=_map_diff(delta.of(MembershipRecord)),
        category_goals=_map_diff(delta.of(CategoryGoalRecord)),
        group_goals=_map_diff(delta.of(GroupGoalRecord)),
    )
