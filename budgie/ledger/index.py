"""Reverse-relationship queries over a ledger: "which children point at this parent?".

The graph kernel keeps the index (every reference of every record, maintained by each commit), so this module holds
no index of its own: each query is one lookup of a referrer bucket, with the names the callers of ``LedgerState`` have
always used. A query returns child **ids** in no particular order; resolve them through the state's stores and sort
where order matters.

A categorization is stored under an id derived from its transaction, so the two queries that name categorizations
(``txns_for_category``, ``categorizations_for_rule``) translate those ids back to the transaction ids callers know.
"""
from __future__ import annotations

from collections.abc import Collection
from typing import Optional, cast

from budgie.graph import Graph, Id
from budgie.ledger.ids import AccountId, CategoryGoalId, CategoryId, GroupGoalId, GroupId, MembershipId, PersonId, RuleId, TransactionId
from budgie.ledger.records.account import AccountRecord
from budgie.ledger.records.categories import CategoryRecord
from budgie.ledger.records.categorization import Categorization
from budgie.ledger.records.goals import CategoryGoalRecord, GroupGoalRecord
from budgie.ledger.records.groups import MembershipRecord
from budgie.ledger.records.rules import RuleRecord
from budgie.ledger.records.transaction import TransactionRecord

__all__ = ["LedgerIndex"]


class LedgerIndex:
    """The reverse relations of one ledger state, as thin queries over the kernel's index.

    Parameters
    ----------
    graph : Graph
        The graph of the state; the index is read from it, so it is always the state's own.
    """

    __slots__ = ("_graph",)

    def __init__(self, graph: Graph) -> None:
        self._graph = graph

    def _referrers[T](self, node_type: type[T], field: str, value: object) -> Collection[Id[T]]:
        """The ids of the records of one type that hold ``value`` in an indexed field, typed by the record.

        Parameters
        ----------
        node_type : type[T]
            The record type (``AccountRecord`` ...).
        field : str
            An indexed field of that type.
        value : object
            The referenced id, ``None`` included.

        Returns
        -------
        Collection[Id[T]]
            The ids of the matching records, in no particular order.
        """
        # The kernel's index is untyped (it holds ids of every kind): what it returns for a record type are the ids of
        # records of that type, and every record's id is an ``Id`` of its own type (the base class settles it).
        return cast(Collection[Id[T]], self._graph.index.lookup(node_type, field, value))

    def accounts_for_person(self, person_id: Optional[PersonId]) -> Collection[AccountId]:
        """Ids of accounts owned by ``person_id`` (``None`` selects shared accounts)."""
        return self._referrers(AccountRecord, "owner_id", person_id)

    def txns_for_account(self, account_id: AccountId) -> Collection[TransactionId]:
        """Ids of the transactions of an account."""
        return self._referrers(TransactionRecord, "account_id", account_id)

    def sub_categories_of(self, category_id: Optional[CategoryId]) -> Collection[CategoryId]:
        """Ids of the direct children of a category (``None`` selects the level-One roots)."""
        return self._referrers(CategoryRecord, "parent_id", category_id)

    def txns_for_category(self, category_id: CategoryId) -> tuple[TransactionId, ...]:
        """Ids of transactions assigned *directly* to a category (descendants not included)."""
        found = self._referrers(Categorization, "target_id", category_id)
        store = self._graph.all(Categorization)
        return tuple(store[each].transaction_id for each in found)

    def rules_for_category(self, category_id: CategoryId) -> Collection[RuleId]:
        """Ids of the rules that target a category (a detached rule targets none)."""
        return self._referrers(RuleRecord, "category_id", category_id)

    def categorizations_for_rule(self, rule_id: RuleId) -> tuple[TransactionId, ...]:
        """Ids of the transactions whose categorization was made by a rule."""
        found = self._referrers(Categorization, "matched_rule_id", rule_id)
        store = self._graph.all(Categorization)
        return tuple(store[each].transaction_id for each in found)

    def memberships_for_group(self, group_id: GroupId) -> Collection[MembershipId]:
        """Ids of the memberships of a group (one per transaction in it)."""
        return self._referrers(MembershipRecord, "group_id", group_id)

    def memberships_for_txn(self, transaction_id: TransactionId) -> Collection[MembershipId]:
        """Ids of the memberships of a transaction (one per group it is in)."""
        return self._referrers(MembershipRecord, "transaction_id", transaction_id)

    def goals_for_category(self, category_id: CategoryId) -> Collection[CategoryGoalId]:
        """Id of the goal set on a category: none or one, since the id of a category goal derives from the category."""
        return self._referrers(CategoryGoalRecord, "category_id", category_id)

    def goals_for_group(self, group_id: GroupId) -> Collection[GroupGoalId]:
        """Ids of the goals set on a group: at most one for each unit, and one for a total."""
        return self._referrers(GroupGoalRecord, "group_id", group_id)

    def verify(self) -> None:
        """Assert the carried-forward index equals one rebuilt from the records (for tests).

        Raises
        ------
        AssertionError
            Naming each index of the kernel that drifted.
        """
        problems = self._graph.verify_index()
        assert not problems, "; ".join(problems)
