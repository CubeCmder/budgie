from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field, replace
from functools import cached_property
from typing import TYPE_CHECKING, Any, Generic, NamedTuple, Optional, Protocol, TypeVar

from immutables import Map

from budgie.ledger.records.categorization import Categorization
from budgie.ledger.ids import AccountId, CategoryId, GoalId, GroupId, MembershipId, PersonId, RuleId, TransactionId
from budgie.ledger.index import Delta, StateIndex, Stores
from budgie.ledger.links import LINKS, OnDelete
from budgie.ledger.records.account import AccountRecord
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord
from budgie.ledger.records.goals import GoalRecord
from budgie.ledger.records.groups import GroupRecord, MembershipRecord
from budgie.ledger.records.person import PersonRecord
from budgie.ledger.records.rules import RuleRecord
from budgie.ledger.records.transaction import TransactionRecord

if TYPE_CHECKING:
    from budgie.ledger.graph.ledger import Ledger

K = TypeVar("K")  # a Map key (an id type)
V = TypeVar("V")  # a Map value (a record type)


class _HasId(Protocol):
    """Anything exposing an ``id``. Typed ``Any`` because the key type is fixed by the target Map."""

    @property
    def id(self) -> Any: ...


R = TypeVar("R", bound=_HasId)


class Edit(NamedTuple, Generic[K, V]):
    """Result of a Map helper: the new Map plus the deltas that produced it.

    Attributes
    ----------
    value : Map[K, V]
        The updated Map, or the original object when nothing changed.
    deltas : tuple[Delta[K, V], ...]
        ``(id, old_record | None, new_record | None)``, collapsed to one entry per id,
        consumed by ``StateIndex.apply``.
    """
    value: Map[K, V]
    deltas: tuple[Delta[K, V], ...]


def _upsert_pairs(m: Map[K, V], pairs: Iterable[tuple[K, V]]) -> Edit[K, V]:
    """Insert or replace ``(key, value)`` pairs in a Map, preserving identity when nothing changes.

    Parameters
    ----------
    m : Map[K, V]
        The map to start from. It is never modified. Stored values must never be ``None``.
    pairs : Iterable[tuple[K, V]]
        Entries to insert; an existing entry with the same key is replaced.

    Returns
    -------
    Edit[K, V]
        ``value`` is ``m`` itself if every pair was already present and equal (so
        ``diff`` can skip it instantly). ``deltas`` holds one collapsed
        ``(key, first_old, last_new)`` per changed key.
    """
    changes: dict[K, list[Optional[V]]] = {}  # key -> [value before the batch, latest value]
    with m.mutate() as mm:
        for k, v in pairs:
            old = mm.get(k)
            if old == v:
                continue
            mm[k] = v
            if k in changes:
                changes[k][1] = v
            else:
                changes[k] = [old, v]
        result = mm.finish()

    if not changes:
        return Edit(m, ())
    return Edit(result, tuple((k, old, new) for k, (old, new) in changes.items() if old != new))


def _upsert(m: Map[K, R], items: Iterable[R]) -> Edit[K, R]:
    """Insert or replace objects keyed by their ``id`` attribute.

    Parameters
    ----------
    m : Map[K, R]
        The map to start from. It is never modified.
    items : Iterable[R]
        Objects exposing an ``id``; an existing entry with the same id is replaced.

    Returns
    -------
    Edit[K, R]
        See ``_upsert_pairs``.
    """
    return _upsert_pairs(m, ((item.id, item) for item in items))


def _remove(m: Map[K, V], keys: Iterable[K]) -> Edit[K, V]:
    """Remove keys from a Map, ignoring absent ones.

    Parameters
    ----------
    m : Map[K, V]
        The map to start from. It is never modified. Stored values must never be ``None``.
    keys : Iterable[K]
        Keys to remove. Keys not present in ``m`` are skipped.

    Returns
    -------
    Edit[K, V]
        ``value`` is ``m`` itself if no key was present; ``deltas`` holds
        ``(key, old_record, None)`` per removed key.
    """
    removed: dict[K, V] = {}
    with m.mutate() as mm:
        for k in keys:
            old = mm.pop(k, None)
            if old is not None:
                removed[k] = old
        result = mm.finish()

    if not removed:
        return Edit(m, ())
    return Edit(result, tuple((k, old, None) for k, old in removed.items()))


@dataclass(frozen=True, eq=False)
class LedgerState:
    # eq=False: states compare and hash by identity. Deep value equality over every
    # transaction is O(N) and rarely wanted; diff the Maps explicitly instead.
    persons:          Map[PersonId,      PersonRecord]      = field(default_factory=Map)
    accounts:         Map[AccountId,     AccountRecord]     = field(default_factory=Map)
    transactions:     Map[TransactionId, TransactionRecord] = field(default_factory=Map)  # carries account_id
    categories:       Map[CategoryId,    CategoryRecord]    = field(default_factory=Map)
    categorizations:  Map[TransactionId, Categorization]    = field(default_factory=Map)  # category, source, confidence
    rules:            Map[RuleId,        RuleRecord]        = field(default_factory=Map)
    groups:           Map[GroupId,       GroupRecord]       = field(default_factory=Map)  # named sets of transactions
    memberships:      Map[MembershipId,  MembershipRecord]  = field(default_factory=Map)  # transaction in group
    goals:            Map[GoalId,        GoalRecord]        = field(default_factory=Map)  # amounts held to a category or group
    # Lazily built, then carried forward incrementally by _replace. init=False so that a
    # stray dataclasses.replace() can never smuggle a stale index into a new state.
    _index: Optional[StateIndex] = field(default=None, init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        for attr in ('persons', 'accounts', 'transactions', 'categories', 'categorizations', 'rules', 'groups',
                     'memberships', 'goals'):
            val = getattr(self, attr)
            if isinstance(val, Mapping) and not isinstance(val, Map):
                object.__setattr__(self, attr, Map(val))


    @cached_property
    def ledger(self) -> "Ledger":
        """The root of the node API over this state (one per state).

        Returns
        -------
        Ledger
            Entry point to the node API; see ``budgie.ledger.graph``.
        """
        from budgie.ledger.graph.ledger import Ledger  # local import: nodes depend on this module
        return Ledger(self)

    def has_person(self, person: PersonRecord) -> bool:
        return self.persons.get(person.id, None) == person

    def has_account(self, account: AccountRecord) -> bool:
        return self.accounts.get(account.id, None) == account

    def has_transaction(self, transaction: TransactionRecord) -> bool:
        return self.transactions.get(transaction.id, None) == transaction

    # --- Index ---
    def _stores(self) -> Stores:
        """The record Maps the index is derived from, keyed by store name."""
        return Stores(
            accounts=self.accounts,
            transactions=self.transactions,
            categories=self.categories,
            categorizations=self.categorizations,
            rules=self.rules,
            memberships=self.memberships,
            goals=self.goals,
        )

    @property
    def index(self) -> StateIndex:
        """Reverse-relationship index, built on first access and then maintained incrementally.

        Returns
        -------
        StateIndex
            Always consistent with this state's Maps. Queries return child ids.
        """
        idx = self._index
        if idx is None:
            idx = StateIndex.build(self._stores())
            # Benign race: two threads may both build, producing equal indexes.
            object.__setattr__(self, "_index", idx)
        return idx

    def verify_index(self) -> None:
        """Assert the carried-forward index equals one rebuilt from the Maps (for tests).

        Raises
        ------
        AssertionError
            If incremental maintenance has drifted. A no-op when the index was never built.
        """
        if self._index is not None:
            self._index.verify(self._stores())

    #########################
    #       MUTATIONS       #
    #########################
    # All mutations are pure: they return a NEW LedgerState and leave ``self`` untouched.
    # They are bulk-first (one Map.mutate() batch per call), idempotent (re-applying the
    # same change returns ``self``), and enforce referential integrity so an orphaned
    # reference can never be represented. Removals cascade downwards; use
    # ``budgie.ledger.diff.diff`` to preview exactly what a cascade will take.

    def _replace(self, **edits: Edit[Any, Any]) -> "LedgerState":
        """Return a copy with some Maps swapped, or ``self`` if none actually changed.

        Parameters
        ----------
        **edits : Edit[Any, Any]
            Replacement Maps (with their deltas) keyed by field name.

        Returns
        -------
        LedgerState
            ``self`` when every given Map is identical to the current one. Otherwise a new
            state whose index, if this state had built one, is the old index updated by
            the deltas (so it is never rebuilt).
        """
        changed = {name: e for name, e in edits.items() if e.value is not getattr(self, name)}
        if not changed:
            return self

        values: dict[str, Any] = {name: e.value for name, e in changed.items()}
        new = replace(self, **values)
        if self._index is not None:
            object.__setattr__(new, "_index", self._index.apply({name: e.deltas for name, e in changed.items()}))
        return new

    @staticmethod
    def _require(missing: AbstractSet[object], what: str) -> None:
        """Raise ``ValueError`` listing ids that failed an integrity check.

        Parameters
        ----------
        missing : AbstractSet[object]
            Offending ids; the check passes when empty.
        what : str
            Description of the violated reference, used in the message.
        """
        if missing:
            raise ValueError(f"{what}: {sorted(map(str, missing))}")

    def _enforce(self, store: str, records: Sequence[Any]) -> None:
        """Check that every enforced reference of the records being written resolves.

        Parameters
        ----------
        store : str
            Name of the store the records are written to.
        records : Sequence[Any]
            The records, each exposing an ``id`` (a same-key store is checked through ``_enforce_pairs``).

        Raises
        ------
        ValueError
            If a record names a parent that does not exist, in the state or in the same batch.
        """
        self._enforce_pairs(store, [(record.id, record) for record in records])

    def _enforce_pairs(self, store: str, pairs: Sequence[tuple[Any, Any]]) -> None:
        """Check the enforced links of ``(key, record)`` pairs about to be written to ``store``."""
        batch_keys = {key for key, _ in pairs}
        for link in LINKS:
            if link.child_store != store or not link.enforce:
                continue
            parents = getattr(self, link.parent)
            references = {link.reference(key, record) for key, record in pairs}
            references.discard(None)
            # A parent may be written in the same batch as its child (a category and its subcategory).
            self._require(
                {ref for ref in references if ref not in parents and not (link.parent == store and ref in batch_keys)},
                link.message,
            )

    def _children(self, link_index: int, parent_id: Any) -> list[Any]:
        """Keys of the children that point at ``parent_id`` through ``LINKS[link_index]``."""
        link = LINKS[link_index]
        if link.same_key:
            return [parent_id] if parent_id in getattr(self, link.child_store) else []
        return list(getattr(self.index, link.relation or "").children(parent_id))

    def _delete(self, store: str, keys: Iterable[Any]) -> "LedgerState":
        """Delete records and follow every link: cascade, clear or keep their children.

        Parameters
        ----------
        store : str
            Name of the store the records are deleted from.
        keys : Iterable[Any]
            Keys to delete; unknown ones are ignored.

        Returns
        -------
        LedgerState
            The updated state (``self`` if nothing changed).
        """
        doomed: dict[str, set[Any]] = defaultdict(set)
        cleared: dict[str, dict[Any, Any]] = defaultdict(dict)
        pending = [(store, key) for key in keys if key in getattr(self, store)]
        while pending:
            current, key = pending.pop()
            if key in doomed[current]:
                continue
            doomed[current].add(key)
            for position, link in enumerate(LINKS):
                if link.parent != current or link.on_delete is OnDelete.KEEP:
                    continue
                for child_key in self._children(position, key):
                    if link.on_delete is OnDelete.CASCADE:
                        pending.append((link.child_store, child_key))
                    elif link.clear is not None:
                        cleared[link.child_store][child_key] = link.clear(getattr(self, link.child_store)[child_key])

        edits: dict[str, Edit[Any, Any]] = {}
        for name in doomed.keys() | cleared.keys():
            removal = _remove(getattr(self, name), doomed[name])
            # A child that is itself being deleted needs no clearing.
            update = _upsert_pairs(removal.value, [(k, v) for k, v in cleared[name].items() if k not in doomed[name]])
            edits[name] = Edit(update.value, removal.deltas + update.deltas)
        return self._replace(**edits)

    def with_persons(self, persons: Iterable[PersonRecord]) -> "LedgerState":
        """Insert or replace persons.

        Parameters
        ----------
        persons : Iterable[PersonRecord]
            Persons to upsert, matched by ``id``.

        Returns
        -------
        LedgerState
            The updated state (``self`` if nothing changed).
        """
        return self._replace(persons=_upsert(self.persons, persons))

    def with_accounts(self, accounts: Iterable[AccountRecord]) -> "LedgerState":
        """Insert or replace accounts.

        Parameters
        ----------
        accounts : Iterable[AccountRecord]
            Accounts to upsert, matched by ``id``. Each ``owner_id`` must be
            ``None`` (shared account) or an existing person.

        Returns
        -------
        LedgerState
            The updated state (``self`` if nothing changed).

        Raises
        ------
        ValueError
            If an account references an unknown owner.
        """
        accounts = tuple(accounts)
        self._enforce("accounts", accounts)
        return self._replace(accounts=_upsert(self.accounts, accounts))

    def with_transactions(self, transactions: Iterable[TransactionRecord]) -> "LedgerState":
        """Insert or replace transactions (the bulk import path).

        Parameters
        ----------
        transactions : Iterable[TransactionRecord]
            Transactions to upsert, matched by ``id``. Each ``account_id`` must
            be an existing account.

        Returns
        -------
        LedgerState
            The updated state (``self`` if nothing changed).

        Raises
        ------
        ValueError
            If a transaction references an unknown account.
        """
        transactions = tuple(transactions)
        self._enforce("transactions", transactions)
        return self._replace(transactions=_upsert(self.transactions, transactions))

    def with_categories(self, categories: Iterable[CategoryRecord]) -> "LedgerState":
        """Insert or replace categories.

        Parameters
        ----------
        categories : Iterable[CategoryRecord]
            Categories to upsert, matched by ``id``. A parent may be in the
            same batch. Level One nodes have no parent; every other node's
            level must be exactly its parent's level plus one (which also
            makes cycles impossible).

        Returns
        -------
        LedgerState
            The updated state (``self`` if nothing changed).

        Raises
        ------
        ValueError
            If a parent is unknown or a level is inconsistent with its parent.

        Notes
        -----
        Sibling-name uniqueness and the type-root bootstrap are not enforced yet.
        """
        categories = tuple(categories)
        self._enforce("categories", categories)  # every parent exists, in the state or in this batch
        batch = {c.id: c for c in categories}

        bad_levels: set[CategoryId] = set()
        for cat in categories:
            if cat.parent_id is None:
                if cat.level != CategoryLevel.One:
                    bad_levels.add(cat.id)
                continue
            parent = batch.get(cat.parent_id) or self.categories[cat.parent_id]
            if cat.level != parent.level + 1:
                bad_levels.add(cat.id)

        self._require(bad_levels, "Categories have a level inconsistent with their parent")
        return self._replace(categories=_upsert(self.categories, categories))

    def with_categorizations(self, categorizations: Mapping[TransactionId, Categorization]) -> "LedgerState":
        """Insert or replace categorizations.

        Parameters
        ----------
        categorizations : Mapping[TransactionId, Categorization]
            Categorization per transaction id. Every id must be an existing
            transaction, and every ``target_id`` an existing category.

        Returns
        -------
        LedgerState
            The updated state (``self`` if nothing changed).

        Raises
        ------
        ValueError
            If a key is not an existing transaction or a target is unknown.
        """
        self._enforce_pairs("categorizations", list(categorizations.items()))
        return self._replace(categorizations=_upsert_pairs(self.categorizations, categorizations.items()))

    def with_rules(self, rules: Iterable[RuleRecord]) -> "LedgerState":
        """Insert or replace rules.

        Parameters
        ----------
        rules : Iterable[RuleRecord]
            Rules to upsert, matched by ``id``. The target category is not required to exist: a rule
            whose category was deleted stays, and writing it again with another ``category_id``
            re-targets it.

        Returns
        -------
        LedgerState
            The updated state (``self`` if nothing changed).
        """
        return self._replace(rules=_upsert(self.rules, rules))

    def with_groups(self, groups: Iterable[GroupRecord]) -> "LedgerState":
        """Insert or replace groups.

        Parameters
        ----------
        groups : Iterable[GroupRecord]
            Groups to upsert, matched by ``id``.

        Returns
        -------
        LedgerState
            The updated state (``self`` if nothing changed).
        """
        return self._replace(groups=_upsert(self.groups, groups))

    def with_goals(self, goals: Iterable[GoalRecord]) -> "LedgerState":
        """Insert or replace goals.

        Parameters
        ----------
        goals : Iterable[GoalRecord]
            Goals to upsert, matched by ``id``. Each is set on a category or a group, which must exist (or be written in
            the same batch).

        Returns
        -------
        LedgerState
            The updated state (``self`` if nothing changed).

        Raises
        ------
        ValueError
            If a goal names a category or a group that does not exist.
        """
        goals = tuple(goals)
        self._enforce("goals", goals)
        return self._replace(goals=_upsert(self.goals, goals))

    def without_goals(self, goal_ids: Iterable[GoalId]) -> "LedgerState":
        """Delete goals. Nothing else changes.

        Parameters
        ----------
        goal_ids : Iterable[GoalId]
            Goal ids to delete; unknown ids are ignored.

        Returns
        -------
        LedgerState
            The updated state (``self`` if nothing changed).
        """
        return self._delete("goals", goal_ids)

    def with_memberships(self, memberships: Iterable[MembershipRecord]) -> "LedgerState":
        """Put transactions into groups.

        Parameters
        ----------
        memberships : Iterable[MembershipRecord]
            One per (group, transaction) pair, matched by the pair; writing a pair again replaces it.

        Returns
        -------
        LedgerState
            The updated state (``self`` if nothing changed).

        Raises
        ------
        ValueError
            If a membership names a group or a transaction that does not exist.
        """
        memberships = tuple(memberships)
        self._enforce("memberships", memberships)
        return self._replace(memberships=_upsert(self.memberships, memberships))

    def without_memberships(self, membership_ids: Iterable[MembershipId]) -> "LedgerState":
        """Take transactions out of groups.

        Parameters
        ----------
        membership_ids : Iterable[MembershipId]
            Ids of the memberships to remove (``MembershipRecord.id``); unknown ids are ignored.

        Returns
        -------
        LedgerState
            The updated state (``self`` if nothing changed). The transactions and groups stay.
        """
        return self._delete("memberships", membership_ids)

    def without_groups(self, group_ids: Iterable[GroupId]) -> "LedgerState":
        """Delete groups and their memberships. The transactions stay as they are.

        Parameters
        ----------
        group_ids : Iterable[GroupId]
            Group ids to delete; unknown ids are ignored.

        Returns
        -------
        LedgerState
            The updated state (``self`` if nothing changed).
        """
        return self._delete("groups", group_ids)

    def without_rules(self, rule_ids: Iterable[RuleId]) -> "LedgerState":
        """Delete rules. Categorizations they made stay, with their link to the rule cleared.

        Parameters
        ----------
        rule_ids : Iterable[RuleId]
            Rule ids to delete; unknown ids are ignored.

        Returns
        -------
        LedgerState
            The updated state (``self`` if nothing changed). The text that says why a categorization
            was made (``matched_pattern``) is kept.
        """
        return self._delete("rules", rule_ids)

    def without_categorizations(self, txn_ids: Iterable[TransactionId]) -> "LedgerState":
        """Clear the categorization of the given transactions.

        Parameters
        ----------
        txn_ids : Iterable[TransactionId]
            TransactionRecord ids to uncategorize; ids without a categorization are ignored.

        Returns
        -------
        LedgerState
            The updated state (``self`` if nothing changed).
        """
        return self._delete("categorizations", txn_ids)

    def without_transactions(self, txn_ids: Iterable[TransactionId]) -> "LedgerState":
        """Delete transactions, cascading to their categorizations and their memberships in groups.

        Parameters
        ----------
        txn_ids : Iterable[TransactionId]
            TransactionRecord ids to delete; unknown ids are ignored.

        Returns
        -------
        LedgerState
            The updated state (``self`` if nothing changed).
        """
        return self._delete("transactions", txn_ids)

    def without_accounts(self, account_ids: Iterable[AccountId]) -> "LedgerState":
        """Delete accounts, cascading to their transactions and categorizations.

        Parameters
        ----------
        account_ids : Iterable[AccountId]
            AccountRecord ids to delete; unknown ids are ignored.

        Returns
        -------
        LedgerState
            The updated state (``self`` if nothing changed).
        """
        return self._delete("accounts", account_ids)

    def without_persons(self, person_ids: Iterable[PersonId]) -> "LedgerState":
        """Delete persons, cascading to their accounts and everything under them.

        Parameters
        ----------
        person_ids : Iterable[PersonId]
            PersonRecord ids to delete; unknown ids are ignored. Shared accounts
            (``owner_id=None``) are never affected.

        Returns
        -------
        LedgerState
            The updated state (``self`` if nothing changed).
        """
        return self._delete("persons", person_ids)

    def without_categories(self, category_ids: Iterable[CategoryId]) -> "LedgerState":
        """Delete categories, cascading to their whole subtrees and categorizations.

        Parameters
        ----------
        category_ids : Iterable[CategoryId]
            CategoryRecord ids to delete; unknown ids are ignored.

        Returns
        -------
        LedgerState
            The updated state (``self`` if nothing changed).

        Notes
        -----
        Every descendant is deleted too (an orphaned child is unrepresentable),
        and every categorization pointing at a deleted node is cleared,
        manual ones included. Rules that target a deleted node are kept (see ``budgie.ledger.links``); goals
        set on one go with it (a goal on nothing means nothing, and an undo brings it back).
        Preview the diff before committing.
        """
        return self._delete("categories", category_ids)

