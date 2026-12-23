"""``Key``: the opaque text that a view names a record by.

A view never holds an id of the domain. It holds the ``Key`` of a row that a snapshot gave it and hands it back to an intent
(``vm.select(key)``); only the viewmodel turns it into an id, here. A key is plain text, so a web client can put it in a
URL. Today it is the text of the record's UUID; a view must not rely on that, and a key is only meaningful to the viewmodel
that made it.
"""
from __future__ import annotations

from typing import NewType
from uuid import UUID

from budgie.ledger.ids import GroupId, Id, TransactionId
from budgie.ledger.records.groups import GroupRecord
from budgie.ledger.records.transaction import TransactionRecord

#: The name of a row, as a view holds it.
Key = NewType("Key", str)


def key_of(record_id: UUID) -> Key:
    """The key of a record.

    Parameters
    ----------
    record_id : UUID
        The id of any record of the ledger.

    Returns
    -------
    Key
        Plain text, the same for the same record.
    """
    return Key(str(record_id))


def group_id_of(key: Key) -> GroupId:
    """The id of the group a key names.

    Parameters
    ----------
    key : Key
        A key that ``key_of`` made from a group's id.

    Returns
    -------
    GroupId
        The id. It may name a group that has been deleted since: a command refuses that.

    Raises
    ------
    ValueError
        The text is not a key at all. That is a bug of the caller, not something a person did.
    """
    return Id(key, GroupRecord)


def transaction_id_of(key: Key) -> TransactionId:
    """The id of the transaction a key names (see ``group_id_of``).

    Parameters
    ----------
    key : Key
        A key that ``key_of`` made from a transaction's id.

    Returns
    -------
    TransactionId
        The id.

    Raises
    ------
    ValueError
        The text is not a key at all.
    """
    return Id(key, TransactionRecord)


__all__ = ["Key", "group_id_of", "key_of", "transaction_id_of"]
