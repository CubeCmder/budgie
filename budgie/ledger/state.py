"""``LedgerState``: the whole ledger as one immutable snapshot, a facade over a kernel ``Graph``.

The records live in a ``budgie.graph.Graph`` bound to ``budgie.ledger.schema.BUDGIE``; the state gives the rest of the
application the shape it has always had: the stores as attributes, one ``with_*`` / ``without_*`` method for each change
(each is one kernel commit, so every integrity check of the schema runs and a refused change raises ``LedgerRefused``, a ``ValueError``,
with the state untouched), the reverse ``index`` and the ``ledger`` node API. Callers that want the kernel itself read
``state.graph``.

Invariants that callers rely on:

* a change that alters nothing returns the **same state** (``is``), and a store that a change did not touch is the
  **same ``Map`` object** in the new state, so ``before.persons is after.persons`` says "nobody touched persons";
* states compare and hash by **identity**: "is it saved?" is ``state is saved_state``;
* a refused change raises ``LedgerRefused`` (a ``ValueError``) and ``self`` is as it was.
"""
from __future__ import annotations

import dataclasses
from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING, Any, NoReturn, Optional

from immutables import Map

from budgie.graph import CommitRejected, Graph, Node
from budgie.ledger.categorization_map import Categorizations
from budgie.ledger.ids import AccountId, CategoryId, GoalId, GroupId, MembershipId, PersonId, RuleId, TransactionId
from budgie.ledger.index import LedgerIndex
from budgie.ledger.records.account import AccountRecord
from budgie.ledger.records.categories import CategoryRecord
from budgie.ledger.records.categorization import Categorization
from budgie.ledger.records.goals import GoalRecord
from budgie.ledger.records.groups import GroupRecord, MembershipRecord
from budgie.ledger.records.person import PersonRecord
from budgie.ledger.records.rules import RuleRecord
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.refusals import refusal
from budgie.ledger.schema import BUDGIE

if TYPE_CHECKING:
    from budgie.ledger.graph.ledger import Ledger

#: The slot of the kernel's index that finds the categorization of a transaction.
_BY_TRANSACTION = (Categorization, "transaction_id")


class LedgerState:
    """One immutable version of the ledger.

    ``LedgerState()`` is an empty ledger. Every other state is made by a ``with_*`` or ``without_*`` method of an
    earlier one; the constructor's ``graph`` is for the kernel-aware code that already holds one (loading a file).

    Attributes
    ----------
    persons, accounts, transactions, categories, rules, groups, memberships, goals : Map
        The stores: each is the kernel's own persistent map of that type, keyed by the record's id.
    categorizations : Categorizations
        A read-only mapping from a transaction id to its ``Categorization``. A transaction is uncategorized exactly
        when it is not in it.

    Parameters
    ----------
    graph : Graph, optional
        The kernel graph to wrap; it must be bound to ``budgie.ledger.schema.BUDGIE``. Default: an empty one.
    """

    __slots__ = ("__weakref__", "_graph", "_index", "_ledger", "persons", "accounts", "transactions", "categories",
                 "categorizations", "rules", "groups", "memberships", "goals")

    _graph: Graph
    _index: Optional[LedgerIndex]
    _ledger: Optional[Ledger]
    persons: Map[PersonId, PersonRecord]
    accounts: Map[AccountId, AccountRecord]
    transactions: Map[TransactionId, TransactionRecord]
    categories: Map[CategoryId, CategoryRecord]
    categorizations: Categorizations
    rules: Map[RuleId, RuleRecord]
    groups: Map[GroupId, GroupRecord]
    memberships: Map[MembershipId, MembershipRecord]
    goals: Map[GoalId, GoalRecord]

    def __init__(self, graph: Optional[Graph] = None) -> None:
        self._set(graph if graph is not None else Graph.empty(BUDGIE), None)

    def _set(self, graph: Graph, previous: Optional[LedgerState]) -> None:
        """Fill in the stores of a new state (``object.__setattr__``: the state is frozen).

        Parameters
        ----------
        graph : Graph
            The graph the state wraps.
        previous : LedgerState or None
            The state this one follows. The categorization mapping is taken over from it while the store is the same
            map, so an untouched store is the same object in both states.
        """
        put = object.__setattr__
        put(self, "_graph", graph)
        put(self, "_index", None)
        put(self, "_ledger", None)
        put(self, "persons", graph.all(PersonRecord))
        put(self, "accounts", graph.all(AccountRecord))
        put(self, "transactions", graph.all(TransactionRecord))
        put(self, "categories", graph.all(CategoryRecord))
        records = graph.all(Categorization)
        kept = previous.categorizations if previous is not None else None
        put(self, "categorizations",
            kept if kept is not None and kept.records is records
            else Categorizations(records, graph.index.slots[_BY_TRANSACTION]))
        put(self, "rules", graph.all(RuleRecord))
        put(self, "groups", graph.all(GroupRecord))
        put(self, "memberships", graph.all(MembershipRecord))
        put(self, "goals", graph.all(GoalRecord))

    def __setattr__(self, name: str, value: Any) -> NoReturn:
        raise dataclasses.FrozenInstanceError(f"cannot assign to field {name!r}: a LedgerState is immutable")

    def __delattr__(self, name: str) -> NoReturn:
        raise dataclasses.FrozenInstanceError(f"cannot delete field {name!r}: a LedgerState is immutable")

    def __repr__(self) -> str:
        return f"LedgerState({self._graph!r})"

    # States compare and hash by identity (the default): deep value equality over every transaction is O(N) and rarely
    # wanted; diff the states explicitly (``budgie.ledger.diff.diff``).

    @classmethod
    def load(cls, records: Iterable[Node]) -> LedgerState:
        """The state that holds exactly these records, made fast (the path for reading a file).

        It runs every check of a commit, once, over all the records together, so the order does not matter.

        Parameters
        ----------
        records : Iterable[Node]
            Every record of the ledger, of any type, in any order. A ``Categorization`` must name its
            transaction.

        Returns
        -------
        LedgerState
            The state.

        Raises
        ------
        LedgerRefused
            (a ``ValueError``) With the same sentences as the ``with_*`` methods, if the records contradict each other.
        """
        records = list(records)
        try:
            return cls(Graph.load(BUDGIE, records))
        except CommitRejected as error:
            raise refusal(error, Graph.empty(BUDGIE), records) from None

    @property
    def graph(self) -> Graph:
        """The kernel graph this state wraps, for code that reads the kernel directly."""
        return self._graph

    @property
    def ledger(self) -> Ledger:
        """The root of the node API over this state (one per state).

        Returns
        -------
        Ledger
            Entry point to the node API; see ``budgie.ledger.graph``.
        """
        found = self._ledger
        if found is None:
            from budgie.ledger.graph.ledger import Ledger  # local import: nodes depend on this module
            found = Ledger(self)
            object.__setattr__(self, "_ledger", found)
        return found

    def has_person(self, person: PersonRecord) -> bool:
        return self.persons.get(person.id, None) == person

    def has_account(self, account: AccountRecord) -> bool:
        return self.accounts.get(account.id, None) == account

    def has_transaction(self, transaction: TransactionRecord) -> bool:
        return self.transactions.get(transaction.id, None) == transaction

    # --- Index ---

    @property
    def index(self) -> LedgerIndex:
        """Reverse-relationship queries (which children point at this parent), read from the kernel's index.

        Returns
        -------
        LedgerIndex
            Always consistent with this state. Queries return child ids.
        """
        found = self._index
        if found is None:
            found = LedgerIndex(self._graph)
            object.__setattr__(self, "_index", found)
        return found

    def verify_index(self) -> None:
        """Assert the carried-forward index equals one rebuilt from the records (for tests).

        Raises
        ------
        AssertionError
            If incremental maintenance has drifted.
        """
        self.index.verify()

    #########################
    #       MUTATIONS       #
    #########################
    # All mutations are pure: they return a NEW LedgerState and leave ``self`` untouched. Each is one commit of the
    # graph, so it is bulk-first, idempotent (re-applying the same change returns ``self``) and refused as a whole when
    # a reference would dangle or the schema's rules fail. Removals cascade along the delete policies of the
    # schema; use ``budgie.ledger.diff.diff`` to preview exactly what a cascade will take.

    def _apply(self, put: Iterable[Node] = (), delete: Iterable[tuple[type, Any]] = ()) -> LedgerState:
        """Commit records to the graph and wrap the result.

        Parameters
        ----------
        put : Iterable[Node]
            Records to add or replace.
        delete : Iterable[tuple[type, UUID]]
            ``(node type, id)`` of the records to delete.

        Returns
        -------
        LedgerState
            ``self`` when nothing changed, else the new state.

        Raises
        ------
        LedgerRefused
            (a ``ValueError``) When the kernel refuses the commit (see ``budgie.ledger.refusals``).
        """
        put = list(put)
        try:
            graph, _ = self._graph.commit(put, delete)
        except CommitRejected as error:
            raise refusal(error, self._graph, put) from None
        if graph is self._graph:
            return self
        made = object.__new__(LedgerState)
        made._set(graph, self)
        return made

    def _removing(self, cls: type, ids: Iterable[Any]) -> LedgerState:
        """Delete the records of one type whose ids are given (an id of no record of that type is ignored)."""
        return self._apply(delete=[(cls, each) for each in ids])

    def with_persons(self, persons: Iterable[PersonRecord]) -> LedgerState:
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
        return self._apply(persons)

    def with_accounts(self, accounts: Iterable[AccountRecord]) -> LedgerState:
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
            If an account references an unknown owner, or the owner (or, for a shared account, the shared accounts)
            already has an account of that name, ignoring case and the spaces around it. A batch may swap names.
        """
        return self._apply(accounts)

    def with_transactions(self, transactions: Iterable[TransactionRecord]) -> LedgerState:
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
        return self._apply(transactions)

    def with_categories(self, categories: Iterable[CategoryRecord]) -> LedgerState:
        """Insert or replace categories.

        Parameters
        ----------
        categories : Iterable[CategoryRecord]
            Categories to upsert, matched by ``id``. A parent may be in the
            same batch. Level One nodes have no parent and are named after one of the four kinds
            (``CategoryType``), no two after the same; every other node's
            level must be exactly its parent's level plus one (which also
            makes cycles impossible).

        Returns
        -------
        LedgerState
            The updated state (``self`` if nothing changed).

        Raises
        ------
        ValueError
            If a parent is unknown, a level is inconsistent with its parent, a level-One category is not
            named after one of the four kinds, or a name is already held below the same parent (the roots are one
            group: no two of one kind). Names compare without case and the spaces around them, and the sentence names
            the parent by its path (``budgie.ledger.refusals``).
        """
        return self._apply(categories)

    def with_categorizations(self, categorizations: Mapping[TransactionId, Categorization]) -> LedgerState:
        """Insert or replace categorizations.

        Parameters
        ----------
        categorizations : Mapping[TransactionId, Categorization]
            Categorization per transaction id. Every id must be an existing
            transaction, and every ``target_id`` an existing category (and ``matched_rule_id``, when set, an
            existing rule). A record built without a transaction (``Categorization(target_id)``) is given the id
            it is written under.

        Returns
        -------
        LedgerState
            The updated state (``self`` if nothing changed).

        Raises
        ------
        ValueError
            If a key is not an existing transaction or a target is unknown.
        """
        placed = []
        for transaction_id, categorization in categorizations.items():
            if categorization.transaction_id.int != transaction_id.int:
                categorization = categorization.for_transaction(transaction_id)
            placed.append(categorization)
        return self._apply(placed)

    def with_rules(self, rules: Iterable[RuleRecord]) -> LedgerState:
        """Insert or replace rules.

        Parameters
        ----------
        rules : Iterable[RuleRecord]
            Rules to upsert, matched by ``id``. The target category must exist, or be ``None`` for a detached
            rule: when its category is deleted the rule stays, detached, and writing it again with another
            ``category_id`` re-targets it.

        Returns
        -------
        LedgerState
            The updated state (``self`` if nothing changed).

        Raises
        ------
        ValueError
            If a rule names a category that does not exist.
        """
        return self._apply(rules)

    def with_groups(self, groups: Iterable[GroupRecord]) -> LedgerState:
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
        return self._apply(groups)

    def with_goals(self, goals: Iterable[GoalRecord]) -> LedgerState:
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
        return self._apply(goals)

    def without_goals(self, goal_ids: Iterable[GoalId]) -> LedgerState:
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
        return self._removing(GoalRecord, goal_ids)

    def with_memberships(self, memberships: Iterable[MembershipRecord]) -> LedgerState:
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
        return self._apply(memberships)

    def without_memberships(self, membership_ids: Iterable[MembershipId]) -> LedgerState:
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
        return self._removing(MembershipRecord, membership_ids)

    def without_groups(self, group_ids: Iterable[GroupId]) -> LedgerState:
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
        return self._removing(GroupRecord, group_ids)

    def without_rules(self, rule_ids: Iterable[RuleId]) -> LedgerState:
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
        return self._removing(RuleRecord, rule_ids)

    def without_categorizations(self, txn_ids: Iterable[TransactionId]) -> LedgerState:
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
        found = (self.categorizations.get(each) for each in txn_ids)
        return self._apply(delete=[(Categorization, each.id) for each in found if each is not None])

    def without_transactions(self, txn_ids: Iterable[TransactionId]) -> LedgerState:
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
        return self._removing(TransactionRecord, txn_ids)

    def without_accounts(self, account_ids: Iterable[AccountId]) -> LedgerState:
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
        return self._removing(AccountRecord, account_ids)

    def without_persons(self, person_ids: Iterable[PersonId]) -> LedgerState:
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
        return self._removing(PersonRecord, person_ids)

    def without_categories(self, category_ids: Iterable[CategoryId]) -> LedgerState:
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
        and every categorization pointing at a deleted node is deleted, manual ones included. Rules that
        target a deleted node stay, detached (``category_id`` becomes ``None``); goals set on one go with it (a goal
        on nothing means nothing, and an undo brings it back). Preview the diff before committing.
        """
        return self._removing(CategoryRecord, category_ids)

