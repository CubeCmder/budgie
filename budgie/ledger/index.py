"""Persistent reverse-relationship index for ``LedgerState``.

The index answers "which children point at this parent?" (transactions of an
account, accounts of a person, children of a category, transactions of a
category) without scanning the stores.

Design
------
* **Pure value.** Built from the stores and updated from *deltas*; it never
  imports or references ``LedgerState``.
* **Ids and membership only.** Buckets hold child ids, never records, so edits
  that do not change a foreign key (a rename, new notes) leave the index
  untouched. Ordering is derived by callers, because sort keys live in the
  records and can change independently of membership.
* **Persistent.** Every relation is ``Map[parent, Map[child, None]]`` (the inner
  Map is a persistent set), so a new state's index shares almost everything with
  its parent's and an update costs O(changes * log n), not O(n).
* **Lazy then incremental.** ``LedgerState`` builds it on first use and carries
  it forward by applying each mutation's deltas.

Typing
------
``Relation[P, C]`` is generic over the parent key ``P`` (which may include ``None``) and
the child id ``C``; ``RelationSpec[R, P]`` adds the child record type ``R``. Each relation
of ``StateIndex`` is declared with its concrete id types, so queries return, for example,
``Iterable[TransactionId]`` and a mix-up of id kinds is a type error.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import Enum
from typing import Any, Generic, Optional, TypeAlias, TypedDict, TypeVar

from immutables import Map

from budgie.ledger.records.categorization import Categorization
from budgie.ledger.ids import AccountId, CategoryId, GoalId, GroupId, MembershipId, PersonId, RuleId, TransactionId
from budgie.ledger.records.account import AccountRecord
from budgie.ledger.records.categories import CategoryRecord
from budgie.ledger.records.goals import GoalRecord
from budgie.ledger.records.groups import MembershipRecord
from budgie.ledger.records.rules import RuleRecord
from budgie.ledger.records.transaction import TransactionRecord

__all__ = [
    "StateIndex",
    "Relation",
    "RelationSpec",
    "Delta",
    "StoreDeltas",
    "Stores",
]

P = TypeVar("P")  # parent key of a relation; may be Optional (None = shared account / root category)
C = TypeVar("C")  # child id
R = TypeVar("R")  # child record


class _Missing(Enum):
    """Typed sentinel: an enum member can be narrowed with ``is``, unlike a bare ``object()``."""
    MISSING = 0


MISSING = _Missing.MISSING

#: One change to one record of a store: ``(record_id, old_record | None, new_record | None)``.
#: ``old`` is ``None`` for an insert and ``new`` is ``None`` for a removal. A batch must
#: hold at most one (collapsed) delta per id.
Delta: TypeAlias = tuple[C, Optional[R], Optional[R]]

#: Deltas of one mutation keyed by store name. Heterogeneous across stores, hence ``Any`` here.
StoreDeltas: TypeAlias = Mapping[str, Sequence[Delta[Any, Any]]]


class Stores(TypedDict):
    """The record Maps a ``StateIndex`` is derived from, keyed by store name."""
    accounts:        Mapping[AccountId, AccountRecord]
    transactions:    Mapping[TransactionId, TransactionRecord]
    categories:      Mapping[CategoryId, CategoryRecord]
    categorizations: Mapping[TransactionId, Categorization]
    rules:           Mapping[RuleId, RuleRecord]
    memberships:     Mapping[MembershipId, MembershipRecord]
    goals:           Mapping[GoalId, GoalRecord]


@dataclass(frozen=True)
class RelationSpec(Generic[R, P]):
    """How one reverse relation is derived from one store.

    Attributes
    ----------
    store : str
        Name of the ``LedgerState`` Map holding the child records.
    key : Callable[[R], P]
        Extracts the parent key from a child record.
    skip_none : bool
        When true, children whose parent key is ``None`` are not indexed (for
        optional links like ``transfer_id``). Leave false where ``None`` is a
        real bucket, e.g. shared accounts or root categories.
    """
    store: str
    key: Callable[[R], P]
    skip_none: bool = False

    def parent_of(self, record: Optional[R]) -> P | _Missing:
        """Return the bucket key for ``record``, or ``MISSING`` if it is not indexed.

        Parameters
        ----------
        record : R or None
            A child record, or ``None`` (the absent side of an insert/removal).

        Returns
        -------
        P or _Missing
            The parent key (possibly ``None``), or the ``MISSING`` sentinel.
        """
        if record is None:
            return MISSING
        parent = self.key(record)
        return MISSING if (parent is None and self.skip_none) else parent


ACCOUNTS_BY_OWNER: RelationSpec[AccountRecord, Optional[PersonId]] = RelationSpec("accounts", lambda a: a.owner_id)
TXNS_BY_ACCOUNT: RelationSpec[TransactionRecord, AccountId] = RelationSpec("transactions", lambda t: t.account_id)
CHILDREN_OF: RelationSpec[CategoryRecord, Optional[CategoryId]] = RelationSpec("categories", lambda c: c.parent_id)
TXNS_BY_CATEGORY: RelationSpec[Categorization, CategoryId] = RelationSpec("categorizations", lambda z: z.target_id)
RULES_BY_CATEGORY: RelationSpec[RuleRecord, CategoryId] = RelationSpec("rules", lambda r: r.category_id)
CATEGORIZATIONS_BY_RULE: RelationSpec[Categorization, Optional[RuleId]] = RelationSpec(
    "categorizations", lambda z: z.matched_rule_id, skip_none=True)

MEMBERS_BY_GROUP: RelationSpec[MembershipRecord, GroupId] = RelationSpec("memberships", lambda m: m.group_id)
MEMBERSHIPS_BY_TXN: RelationSpec[MembershipRecord, TransactionId] = RelationSpec("memberships", lambda m: m.transaction_id)
# A goal is on a category or on a group, never both: the other key is None and is not indexed.
GOALS_BY_CATEGORY: RelationSpec[GoalRecord, Optional[CategoryId]] = RelationSpec(
    "goals", lambda g: g.category_id, skip_none=True)
GOALS_BY_GROUP: RelationSpec[GoalRecord, Optional[GroupId]] = RelationSpec("goals", lambda g: g.group_id, skip_none=True)

#: Every relation, keyed by its ``StateIndex`` attribute name. Adding a relationship means
#: one spec above, one attribute on ``StateIndex`` and one entry here.
SPECS: Mapping[str, RelationSpec[Any, Any]] = {
    "accounts_by_owner": ACCOUNTS_BY_OWNER,
    "txns_by_account":   TXNS_BY_ACCOUNT,
    "children_of":       CHILDREN_OF,
    "txns_by_category":  TXNS_BY_CATEGORY,
    "rules_by_category": RULES_BY_CATEGORY,
    "categorizations_by_rule": CATEGORIZATIONS_BY_RULE,
    "members_by_group":  MEMBERS_BY_GROUP,
    "memberships_by_txn": MEMBERSHIPS_BY_TXN,
    "goals_by_category": GOALS_BY_CATEGORY,
    "goals_by_group":    GOALS_BY_GROUP,
}


class Relation(Generic[P, C]):
    """Persistent multimap ``parent key -> set of child ids``.

    Immutable: ``apply`` returns a new relation and shares unchanged buckets.
    """
    __slots__ = ("_buckets",)

    def __init__(self, buckets: Optional[Map[P, Map[C, None]]] = None) -> None:
        self._buckets: Map[P, Map[C, None]] = Map() if buckets is None else buckets

    @classmethod
    def build(cls, spec: RelationSpec[R, P], store: Mapping[C, R]) -> Relation[P, C]:
        """Build a relation from scratch in O(N), without sorting.

        Parameters
        ----------
        spec : RelationSpec[R, P]
            Which key to group by.
        store : Mapping[C, R]
            The child records keyed by id.

        Returns
        -------
        Relation[P, C]
            One bucket per distinct parent.
        """
        groups: dict[P, list[C]] = defaultdict(list)
        for child_id, record in store.items():
            parent = spec.parent_of(record)
            if parent is not MISSING:
                groups[parent].append(child_id)
        return cls(Map({p: Map(dict.fromkeys(ids)) for p, ids in groups.items()}))

    def children(self, parent: P) -> Iterable[C]:
        """Child ids of ``parent`` in arbitrary order (empty if none).

        Parameters
        ----------
        parent : P
            Parent key (``None`` selects the unowned/root bucket where that is a real bucket).

        Returns
        -------
        Iterable[C]
            A read-only view of the bucket's ids.
        """
        bucket = self._buckets.get(parent)
        return () if bucket is None else bucket.keys()

    def apply(self, spec: RelationSpec[R, P], deltas: Sequence[Delta[C, R]]) -> Relation[P, C]:
        """Return the relation updated by a batch of store deltas.

        Only deltas that change a child's parent do any work; renames and other
        non-key edits drop out immediately. All changes to one bucket are applied
        in a single ``mutate()`` so a bulk import costs O(batch), not O(batch^2).

        Parameters
        ----------
        spec : RelationSpec[R, P]
            The relation's spec.
        deltas : Sequence[Delta[C, R]]
            Collapsed deltas for ``spec.store`` (one per id).

        Returns
        -------
        Relation[P, C]
            ``self`` if nothing relevant changed.
        """
        removals: dict[P, list[C]] = defaultdict(list)
        additions: dict[P, list[C]] = defaultdict(list)
        for child_id, old, new in deltas:
            old_parent, new_parent = spec.parent_of(old), spec.parent_of(new)
            if old_parent == new_parent:
                continue
            if old_parent is not MISSING:
                removals[old_parent].append(child_id)
            if new_parent is not MISSING:
                additions[new_parent].append(child_id)

        if not removals and not additions:
            return self

        # The result is computed inside the `with` and returned after it: a `with` block
        # may swallow exceptions, so returning from inside confuses return-path analysis.
        with self._buckets.mutate() as buckets:
            for parent in removals.keys() | additions.keys():
                with buckets.get(parent, Map()).mutate() as bucket:
                    for child_id in removals.get(parent, ()):
                        bucket.pop(child_id, None)
                    for child_id in additions.get(parent, ()):
                        bucket[child_id] = None
                    updated = bucket.finish()
                if len(updated):
                    buckets[parent] = updated
                else:
                    buckets.pop(parent, None)  # never leave empty buckets behind
            result = buckets.finish()
        return Relation(result)

    def snapshot(self) -> dict[P, frozenset[C]]:
        """Plain-Python copy ``{parent: frozenset(children)}``, for equality checks and tests."""
        return {parent: frozenset(bucket.keys()) for parent, bucket in self._buckets.items()}


@dataclass(frozen=True, eq=False)
class StateIndex:
    """All reverse relations of one ledger state, built and maintained together.

    Query methods return child **ids** in arbitrary order; resolve them through the
    state's stores and sort where order matters.
    """
    accounts_by_owner: Relation[Optional[PersonId], AccountId]
    txns_by_account:   Relation[AccountId, TransactionId]
    children_of:       Relation[Optional[CategoryId], CategoryId]
    txns_by_category:  Relation[CategoryId, TransactionId]
    rules_by_category: Relation[CategoryId, RuleId]
    categorizations_by_rule: Relation[RuleId, TransactionId]
    members_by_group:  Relation[GroupId, MembershipId]
    memberships_by_txn: Relation[TransactionId, MembershipId]
    goals_by_category: Relation[CategoryId, GoalId]
    goals_by_group:    Relation[GroupId, GoalId]

    @classmethod
    def build(cls, stores: Stores) -> StateIndex:
        """Build every relation from scratch.

        Parameters
        ----------
        stores : Stores
            The record Maps to index.

        Returns
        -------
        StateIndex
            A fully built index.
        """
        return cls(**{name: Relation.build(spec, stores[spec.store]) for name, spec in SPECS.items()})  # type: ignore[literal-required]

    def apply(self, deltas: StoreDeltas) -> StateIndex:
        """Return the index updated by the deltas of one mutation.

        Parameters
        ----------
        deltas : StoreDeltas
            Collapsed deltas keyed by store name; stores without relations are ignored.

        Returns
        -------
        StateIndex
            ``self`` if no relation changed.
        """
        updated: dict[str, Relation[Any, Any]] = {}
        for name, spec in SPECS.items():
            current: Relation[Any, Any] = getattr(self, name)
            updated[name] = current.apply(spec, deltas[spec.store]) if spec.store in deltas else current

        if all(updated[name] is getattr(self, name) for name in SPECS):
            return self
        return StateIndex(**updated)

    # -- queries -------------------------------------------------------------

    def accounts_for_person(self, person_id: Optional[PersonId]) -> Iterable[AccountId]:
        """Ids of accounts owned by ``person_id`` (``None`` selects shared accounts)."""
        return self.accounts_by_owner.children(person_id)

    def txns_for_account(self, account_id: AccountId) -> Iterable[TransactionId]:
        """Ids of the transactions of an account."""
        return self.txns_by_account.children(account_id)

    def sub_categories_of(self, category_id: Optional[CategoryId]) -> Iterable[CategoryId]:
        """Ids of the direct children of a category (``None`` selects the level-One roots)."""
        return self.children_of.children(category_id)

    def txns_for_category(self, category_id: CategoryId) -> Iterable[TransactionId]:
        """Ids of transactions assigned *directly* to a category (descendants not included)."""
        return self.txns_by_category.children(category_id)

    def rules_for_category(self, category_id: CategoryId) -> Iterable[RuleId]:
        """Ids of the rules that target a category (also when the category no longer exists)."""
        return self.rules_by_category.children(category_id)

    def categorizations_for_rule(self, rule_id: RuleId) -> Iterable[TransactionId]:
        """Ids of the transactions whose categorization was made by a rule."""
        return self.categorizations_by_rule.children(rule_id)

    def memberships_for_group(self, group_id: GroupId) -> Iterable[MembershipId]:
        """Ids of the memberships of a group (one per transaction in it)."""
        return self.members_by_group.children(group_id)

    def memberships_for_txn(self, transaction_id: TransactionId) -> Iterable[MembershipId]:
        """Ids of the memberships of a transaction (one per group it is in)."""
        return self.memberships_by_txn.children(transaction_id)

    def goals_for_category(self, category_id: CategoryId) -> Iterable[GoalId]:
        """Ids of the goals set on a category."""
        return self.goals_by_category.children(category_id)

    def goals_for_group(self, group_id: GroupId) -> Iterable[GoalId]:
        """Ids of the goals set on a group."""
        return self.goals_by_group.children(group_id)

    # -- verification --------------------------------------------------------

    def snapshot(self) -> dict[str, dict[Any, frozenset[Any]]]:
        """Plain-Python copy of every relation, for equality checks and tests."""
        return {name: getattr(self, name).snapshot() for name in SPECS}

    def verify(self, stores: Stores) -> None:
        """Assert this index equals one rebuilt from scratch.

        Parameters
        ----------
        stores : Stores
            The record Maps this index is supposed to describe.

        Raises
        ------
        AssertionError
            Naming the first relation that drifted from the rebuilt truth.
        """
        mine, truth = self.snapshot(), StateIndex.build(stores).snapshot()
        for name in SPECS:
            assert mine[name] == truth[name], f"index relation {name!r} drifted from the stores"
