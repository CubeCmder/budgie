"""Working with groups: changes that put transactions in and out of them, and questions about membership.

Everything here is pure. A *change* is a function ``LedgerState -> LedgerState`` for ``Session.preview`` and
``commit``; a *question* reads a state and returns ids or records. A group is a view: nothing here touches a
transaction, an account or a category.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import replace

from budgie.ledger.ids import GroupId, TransactionId
from budgie.ledger.records.groups import GroupRecord, MembershipRecord, MembershipSource, membership_id
from budgie.ledger.state import LedgerState

Change = Callable[[LedgerState], LedgerState]


def add_to_group(
    group_id: GroupId, transaction_ids: Iterable[TransactionId], source: MembershipSource = MembershipSource.MANUAL,
) -> Change:
    """A change that puts transactions into a group.

    Parameters
    ----------
    group_id : GroupId
        The group; it must exist when the change runs.
    transaction_ids : Iterable[TransactionId]
        The transactions to add; each must exist. Ones already in the group stay as they are (a manual
        membership is never replaced by a rule's).
    source : MembershipSource
        Whether the user picked them or a rule did.

    Returns
    -------
    Change
        ``LedgerState -> LedgerState``; the same state when everything was in the group already.

    Raises
    ------
    ValueError
        When the change runs, if the group or a transaction does not exist.
    """
    wanted = tuple(dict.fromkeys(transaction_ids))

    def change(state: LedgerState) -> LedgerState:
        return state.with_(*_fresh(state, group_id, wanted, source))

    return change


def _fresh(state: LedgerState, group_id: GroupId, transaction_ids: Iterable[TransactionId],
           source: MembershipSource) -> list[MembershipRecord]:
    """The memberships to write for these transactions: those already in the group keep the one they have."""
    return [MembershipRecord(group_id, each, source) for each in transaction_ids
            if membership_id(group_id, each) not in state.memberships]


def remove_from_group(group_id: GroupId, transaction_ids: Iterable[TransactionId]) -> Change:
    """A change that takes transactions out of a group.

    Parameters
    ----------
    group_id : GroupId
        The group.
    transaction_ids : Iterable[TransactionId]
        The transactions to take out; ones that are not in the group are ignored.

    Returns
    -------
    Change
        ``LedgerState -> LedgerState``; the transactions and the group stay.
    """
    doomed = [membership_id(group_id, tid) for tid in transaction_ids]
    return lambda state: state.without(*doomed)


def create_group_with(group: GroupRecord, transaction_ids: Iterable[TransactionId] = ()) -> Change:
    """A change that makes a group and fills it in one step (one undo removes both).

    Parameters
    ----------
    group : GroupRecord
        The new group.
    transaction_ids : Iterable[TransactionId]
        The transactions to put in it.

    Returns
    -------
    Change
        ``LedgerState -> LedgerState``.
    """
    wanted = tuple(dict.fromkeys(transaction_ids))

    def change(state: LedgerState) -> LedgerState:
        # One commit: the group and its members.
        return state.with_(group, *_fresh(state, group.id, wanted, MembershipSource.MANUAL))

    return change


def rename_group(group: GroupRecord, name: str) -> Change:
    """A change that renames a group (``group`` is the record as the page last saw it)."""
    return lambda state: state.with_(replace(group, name=name))


def members_of(state: LedgerState, group_id: GroupId) -> frozenset[TransactionId]:
    """The ids of the transactions in a group (empty for an unknown group)."""
    return frozenset(state.memberships[mid].transaction_id for mid in state.index.memberships_for_group(group_id))


def groups_of(state: LedgerState, transaction_id: TransactionId) -> tuple[GroupRecord, ...]:
    """The groups a transaction is in, by name."""
    groups = (state.groups[state.memberships[mid].group_id] for mid in state.index.memberships_for_txn(transaction_id))
    return tuple(sorted(groups, key=lambda g: g.name.lower()))
