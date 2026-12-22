"""``LedgerState.categorizations``: the categorizations of a ledger, read by transaction id.

The kernel keeps a categorization under an id derived from its transaction (``identity=("transaction_id",)``), and
indexes it by that transaction. Everything that reads the ledger asks "how is *this transaction* categorized?", so this
read-only mapping answers by transaction id, with the lookups of a ``Map``: ``get``, ``[]``, ``in``, ``len``, iteration
and ``items`` / ``keys`` / ``values``.

The mapping holds only the store's own map and the one slot of the index it needs, never the graph, so a state that
keeps it does not keep every other store of an older graph alive. ``LedgerState`` hands the same object to the next
state while the store is untouched.
"""
from __future__ import annotations

from collections.abc import ItemsView, Iterator, Mapping, ValuesView
from typing import Any, Optional, overload
from uuid import UUID

from immutables import Map

from budgie.ledger.ids import TransactionId
from budgie.ledger.records.categorization import Categorization


class _Items(ItemsView[TransactionId, Categorization]):
    """``items()`` that reads each record once instead of looking its key up again."""

    def __init__(self, owner: Categorizations) -> None:
        super().__init__(owner)
        self._owner = owner

    def __iter__(self) -> Iterator[tuple[TransactionId, Categorization]]:
        for record in self._owner.records.values():
            yield record.transaction_id, record


class _Values(ValuesView[Categorization]):
    """``values()`` that reads each record once instead of looking its key up again."""

    def __init__(self, owner: Categorizations) -> None:
        super().__init__(owner)
        self._owner = owner

    def __iter__(self) -> Iterator[Categorization]:
        return iter(self._owner.records.values())


class Categorizations(Mapping[TransactionId, Categorization]):
    """A read-only ``Mapping[transaction id, Categorization]`` over the kernel's categorization store.

    Parameters
    ----------
    records : Map[UUID, Categorization]
        The store: every categorization by its derived id.
    by_transaction : Mapping[Any, Any]
        The index slot ``(Categorization, "transaction_id")``: a transaction id to the bucket of the ids of the
        categorizations that name it (one at most).
    """

    __slots__ = ("records", "_by_transaction")

    def __init__(self, records: Map[UUID, Categorization], by_transaction: Mapping[Any, Any]) -> None:
        self.records = records
        self._by_transaction = by_transaction

    def __getitem__(self, key: TransactionId) -> Categorization:
        bucket = self._by_transaction.get(key)
        if bucket is None:
            raise KeyError(key)
        for found in bucket:  # a bucket holds the one categorization of the transaction
            return self.records[found]
        raise KeyError(key)

    @overload
    def get(self, key: TransactionId, /) -> Optional[Categorization]: ...
    @overload
    def get[D](self, key: TransactionId, default: D, /) -> Categorization | D: ...
    def get[D](self, key: TransactionId, default: Optional[D] = None, /) -> Categorization | D | None:
        """The categorization of a transaction, or ``default`` (``None``) when it has none.

        Parameters
        ----------
        key : TransactionId
            The transaction.
        default : D, optional
            What to return for an uncategorized transaction.

        Returns
        -------
        Categorization | D | None
            The stored record.
        """
        bucket = self._by_transaction.get(key)
        if bucket is None:
            return default
        for found in bucket:
            return self.records[found]
        return default

    def __contains__(self, key: object) -> bool:
        return key in self._by_transaction

    def __len__(self) -> int:
        return len(self.records)

    def __iter__(self) -> Iterator[TransactionId]:
        for record in self.records.values():
            yield record.transaction_id

    def items(self) -> ItemsView[TransactionId, Categorization]:
        """The ``(transaction id, categorization)`` pairs, in no particular order."""
        return _Items(self)

    def values(self) -> ValuesView[Categorization]:
        """The categorizations, in no particular order."""
        return _Values(self)

    def __repr__(self) -> str:
        return f"Categorizations({len(self.records)} transactions)"


__all__ = ["Categorizations"]
