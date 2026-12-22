"""Groups: named sets of transactions the user wants to see together, such as "Condo".

A group is a view over the ledger. It changes nothing about its transactions (not their account, nor their
category); it only says which ones belong together. A transaction can be in many groups.
"""
from __future__ import annotations

from enum import Enum
from typing import Optional

from budgie.graph import Node, node
from budgie.ledger.ids import GroupId, MembershipId, TransactionId
from budgie.ledger.records.refs import Ref
from budgie.ledger.records.transaction import TransactionRecord


@node
class GroupRecord(Node):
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
    """

    id: GroupId  # type: ignore[assignment]  # Node types its id Id[Any]; a caller passes a plain UUID
    name: str
    color: Optional[str] = None
    note: str = ""


class MembershipSource(str, Enum):
    """How a transaction came to be in a group."""

    MANUAL = "manual"   # the user picked it
    RULE = "rule"       # a rule put it there (reserved: groups do not have rules yet)


def membership_id(group_id: GroupId, transaction_id: TransactionId) -> MembershipId:
    """The identity of "this transaction is in this group".

    Derived from the pair by the kernel (``identity=`` of ``MembershipRecord``), so the same pair always has the same
    id: a transaction cannot be in a group twice, and adding it again changes nothing.

    Parameters
    ----------
    group_id : GroupId
        The group.
    transaction_id : TransactionId
        The transaction.

    Returns
    -------
    MembershipId
        The id the kernel gives the membership of that pair (a UUID).
    """
    return MembershipRecord(group_id, transaction_id).id


@node
class MembershipRecord(Node, identity=("group_id", "transaction_id")):
    """One transaction in one group.

    The id is derived from the pair by the kernel, and set when the record is built, so ``id`` can be read before the
    record is stored.

    Attributes
    ----------
    group_id : GroupId
        The group.
    transaction_id : TransactionId
        The transaction.
    source : MembershipSource
        Whether the user picked it or a rule did. A later rule run never removes a manual membership.
    """

    group_id: Ref[GroupRecord]
    transaction_id: Ref[TransactionRecord]
    source: MembershipSource = MembershipSource.MANUAL

    def __post_init__(self) -> None:
        Node.__post_init__(self)   # settles the id (zero-argument super() does not work in a slotted dataclass)
        if not self.id.assigned:   # a record that arrives with its id (a file) is left for the kernel to check
            from budgie.ledger.schema import BUDGIE  # local: the schema imports this module
            object.__setattr__(self, "id", BUDGIE.derive_id(self))
