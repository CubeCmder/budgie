"""``LedgerState``: the whole ledger as one immutable snapshot, a facade over a kernel ``Graph``.

The records live in a ``budgie.graph.Graph`` bound to ``budgie.ledger.schema.BUDGIE``; the state gives the rest of the
application the shape it has always had: the stores as attributes, three methods to change them (``with_``,
``without`` and ``edit``: each is one kernel commit, so every integrity check of the schema runs and a refused change raises
``LedgerRefused``, a ``ValueError``, with the state untouched), the reverse ``index`` and the ``ledger`` node API. Callers that want the kernel itself read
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
from budgie.ledger.ids import (
    AccountId, CategoryId, GoalId, GroupId, Id, LedgerId, MembershipId, PersonId, RuleId, TransactionId,
)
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

#: Any record of the ledger: what ``LedgerState.with_`` and ``edit(put=)`` accept.
type LedgerRecord = (PersonRecord | AccountRecord | TransactionRecord | CategoryRecord | Categorization | RuleRecord
                     | GroupRecord | MembershipRecord | GoalRecord)

#: The slot of the kernel's index that finds the categorization of a transaction.
_BY_TRANSACTION = (Categorization, "transaction_id")


class LedgerState:
    """One immutable version of the ledger.

    ``LedgerState()`` is an empty ledger. Every other state is made by ``with_``, ``without`` or ``edit`` of an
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
    # All mutations are pure: they return a NEW LedgerState and leave ``self`` untouched. There are three, ``with_``,
    # ``without`` and ``edit``; each is one commit of the graph, so it is bulk-first, idempotent (re-applying the same
    # change returns ``self``) and refused as a whole when a reference would dangle or the schema's rules fail. Use
    # ``budgie.ledger.diff.diff`` to preview exactly what a cascade will take.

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
            When the kernel refuses the commit because the change contradicts the ledger (see
            ``budgie.ledger.refusals``).
        LedgerMisused
            When the change is not a valid write at all (a record of no ledger type, an id both put and deleted).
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

    def with_(self, *records: LedgerRecord) -> LedgerState:
        """Insert or replace records of any type, as one commit.

        A record is matched by its ``id``: one that is not in the ledger is added, one that is, with other content,
        is replaced, one that is equal changes nothing. The order does not matter (a child may come before its
        parent). A categorization is written *with its transaction*: build it with ``for_transaction``.

        Parameters
        ----------
        *records : LedgerRecord
            Records of the ledger's types (``PersonRecord``, ``AccountRecord``, ``TransactionRecord``,
            ``CategoryRecord``, ``Categorization``, ``RuleRecord``, ``GroupRecord``, ``MembershipRecord``,
            ``GoalRecord``), any mix.

        Returns
        -------
        LedgerState
            ``self`` when nothing changes, else the new state; a store the change did not touch is the same object.

        Raises
        ------
        LedgerRefused
            When the end state breaks a rule of the ledger: a reference to nothing, a name taken (checked at the end,
            so a batch may swap names), a category level that does not follow its parent, and so on
            (``budgie.ledger.refusals`` words each). The state is left as it was.
        LedgerMisused
            When a record is not of a ledger type.
        """
        return self._apply(records)

    def without(self, *ids: LedgerId) -> LedgerState:
        """Delete records by id, as one commit.

        What a delete takes with it follows from the schema, not from this method:

        * **cascade:** a record that cannot exist without the deleted one goes too. A person takes its accounts, an
          account its transactions, a transaction its categorization and its memberships, a category its whole
          subtree, its categorizations (manual ones included) and its goals, a group its memberships and goals;
        * **unlink:** a record that only points at the deleted one stays and loses the link. A rule of a deleted
          category stays, detached (``category_id`` is ``None``); a categorization made by a deleted rule stays, with
          its link to the rule cleared (the text that says why it was made is kept);
        * a **categorization has an id of its own**. ``without(transaction.id)`` deletes the *transaction* (and
          with it everything above). To clear only the categorization of some transactions, pass
          ``state.categorizations.ids_of(transaction_ids)``.

        Parameters
        ----------
        *ids : LedgerId
            Ids that know their kind (``record.id``, ``Id.new(AccountRecord)``). An id of no record is ignored.

        Returns
        -------
        LedgerState
            ``self`` when nothing changes, else the new state.

        Raises
        ------
        TypeError
            When an argument is not an ``Id`` of a ledger record type (a plain ``UUID``, a record, an ``Id`` of
            something else): nothing here guesses what to delete.
        LedgerRefused
            When the delete is not allowed (a rule of the schema forbids what is left).
        """
        return self._apply(delete=_targets(ids))

    def edit(self, put: Iterable[LedgerRecord] = (), delete: Iterable[LedgerId] = ()) -> LedgerState:
        """Insert or replace some records and delete others, as **one** commit.

        This is the form of every change that needs both, or that used to be a chain of commits: the end state is
        checked once, so a name swap, a re-pointing or "replace this and delete that" is judged as a whole. Puts are
        applied first, then the deletes follow on that state, so a record re-pointed away from a deleted one is not
        taken with it. What a delete takes with it is told at ``without``.

        Parameters
        ----------
        put : Iterable[LedgerRecord]
            The records to insert or replace (see ``with_``).
        delete : Iterable[LedgerId]
            The ids to delete (see ``without``).

        Returns
        -------
        LedgerState
            ``self`` when nothing changes, else the new state.

        Raises
        ------
        TypeError
            When a ``delete`` argument is not an ``Id`` of a ledger record type.
        LedgerRefused
            When the end state breaks a rule of the ledger.
        LedgerMisused
            When a record is not of a ledger type, or the same id is both put and deleted.
        """
        return self._apply(put, _targets(delete))

    # ---- for the pages, until each moves onto the API (phase 6.4) ------------------------------------------------
    # The only calls of ``budgie/gui/`` to the older names. Nothing else may use them (``tests/test_layout.py``).

    def with_persons(self, persons: Iterable[PersonRecord]) -> LedgerState:
        """``with_`` for persons."""
        return self.with_(*persons)

    def with_accounts(self, accounts: Iterable[AccountRecord]) -> LedgerState:
        """``with_`` for accounts."""
        return self.with_(*accounts)

    def with_transactions(self, transactions: Iterable[TransactionRecord]) -> LedgerState:
        """``with_`` for transactions."""
        return self.with_(*transactions)

    def with_categories(self, categories: Iterable[CategoryRecord]) -> LedgerState:
        """``with_`` for categories."""
        return self.with_(*categories)

    def with_categorizations(self, categorizations: Mapping[TransactionId, Categorization]) -> LedgerState:
        """``with_`` of each categorization written for the transaction id it is keyed by."""
        return self.with_(*(c.for_transaction(t) for t, c in categorizations.items()))

    def with_rules(self, rules: Iterable[RuleRecord]) -> LedgerState:
        """``with_`` for rules."""
        return self.with_(*rules)

    def with_groups(self, groups: Iterable[GroupRecord]) -> LedgerState:
        """``with_`` for groups."""
        return self.with_(*groups)

    def without_persons(self, person_ids: Iterable[PersonId]) -> LedgerState:
        """``without`` for person ids."""
        return self.without(*(Id(i, PersonRecord) for i in person_ids))

    def without_accounts(self, account_ids: Iterable[AccountId]) -> LedgerState:
        """``without`` for account ids."""
        return self.without(*(Id(i, AccountRecord) for i in account_ids))

    def without_transactions(self, txn_ids: Iterable[TransactionId]) -> LedgerState:
        """``without`` for transaction ids: deletes the transactions."""
        return self.without(*(Id(i, TransactionRecord) for i in txn_ids))

    def without_categories(self, category_ids: Iterable[CategoryId]) -> LedgerState:
        """``without`` for category ids."""
        return self.without(*(Id(i, CategoryRecord) for i in category_ids))

    def without_categorizations(self, txn_ids: Iterable[TransactionId]) -> LedgerState:
        """``without`` of the categorizations of these *transaction* ids (the transactions stay)."""
        return self.without(*self.categorizations.ids_of(txn_ids))

    def without_rules(self, rule_ids: Iterable[RuleId]) -> LedgerState:
        """``without`` for rule ids."""
        return self.without(*(Id(i, RuleRecord) for i in rule_ids))

    def without_groups(self, group_ids: Iterable[GroupId]) -> LedgerState:
        """``without`` for group ids."""
        return self.without(*(Id(i, GroupRecord) for i in group_ids))


#: The node types of the ledger: what ``without`` accepts an id of.
_LEDGER_TYPES: frozenset[type] = frozenset(BUDGIE.types)


def _targets(ids: Iterable[Any]) -> list[tuple[type, Id[Any]]]:
    """``(node type, id)`` for each id to delete, refusing anything that does not say what it names.

    Parameters
    ----------
    ids : Iterable[Any]
        What the caller passed to ``without`` or ``edit(delete=)``.

    Returns
    -------
    list[tuple[type, Id[Any]]]
        The kernel's form of a delete.

    Raises
    ------
    TypeError
        When an item is not an ``Id`` whose kind is a ledger record type.
    """
    targets: list[tuple[type, Id[Any]]] = []
    for each in ids:
        if not isinstance(each, Id):
            raise TypeError(f"a delete takes ids that know their kind (a record's .id, or Id.new(Record)), "
                            f"not {type(each).__name__}: nothing here guesses what an id names")
        if each.kind not in _LEDGER_TYPES:
            raise TypeError(f"{each!r} is not the id of a record of the ledger")
        targets.append((each.kind, each))
    return targets
