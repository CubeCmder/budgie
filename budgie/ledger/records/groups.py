"""Groups: named sets of transactions the user wants to see together, such as "Condo".

A group is a view over the ledger. It changes nothing about its transactions (not their account, nor their
category); it only says which ones belong together. A transaction can be in many groups.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Optional
from uuid import uuid5

from budgie.ledger.ids import GroupId, MembershipId, TransactionId


@dataclass(frozen=True)
class GroupRecord:
    """A named set of transactions.

    Attributes
    ----------
    id : GroupId
        Identity.
    name : str
        What the user calls it. Not required to be unique, but the app refuses duplicates when it creates one.
    color : str or None
        A hex colour for the dot beside the name; ``None`` for the default.
    note : str
        Free text.
    hide_from_totals : bool
        When true the dashboard leaves the transactions of this group out of its totals (Income, Expenses,
        Net, the charts). Nothing else changes: the transactions stay in their accounts and categories, and the
        Transactions page still lists them.
    """

    id: GroupId
    name: str
    color: Optional[str] = None
    note: str = ""
    hide_from_totals: bool = False


class MembershipSource(str, Enum):
    """How a transaction came to be in a group."""

    MANUAL = "manual"   # the user picked it
    RULE = "rule"       # a rule put it there (reserved: groups do not have rules yet)


def membership_id(group_id: GroupId, transaction_id: TransactionId) -> MembershipId:
    """The identity of "this transaction is in this group".

    Derived from the pair, so the same pair always has the same id: a transaction cannot be in a group
    twice, and adding it again changes nothing.

    Parameters
    ----------
    group_id : GroupId
        The group.
    transaction_id : TransactionId
        The transaction.

    Returns
    -------
    MembershipId
        A UUID (version 5) of the pair.
    """
    return uuid5(group_id, str(transaction_id))


@dataclass(frozen=True)
class MembershipRecord:
    """One transaction in one group.

    Attributes
    ----------
    group_id : GroupId
        The group.
    transaction_id : TransactionId
        The transaction.
    source : MembershipSource
        Whether the user picked it or a rule did. A later rule run never removes a manual membership.
    """

    group_id: GroupId
    transaction_id: TransactionId
    source: MembershipSource = MembershipSource.MANUAL

    @property
    def id(self) -> MembershipId:
        """The identity of the pair (see ``membership_id``)."""
        return membership_id(self.group_id, self.transaction_id)
