from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Optional, Iterator, Iterable, TYPE_CHECKING
from uuid import uuid4


from budgie.ledger.ids import AccountId, TransactionId
from budgie.ledger.graph.node import Node, LabeledChange, CreateChange
from budgie.ledger.graph.person_node import PersonNode
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.transaction import TransactionRecord

if TYPE_CHECKING:
    from budgie.ledger.graph.transaction_node import TransactionNode

DateRange = tuple[datetime, datetime]

class AccountNode(Node[AccountId, AccountRecord]):
    """A financial account and its transactions."""
    __slots__ = ()
    _store = "accounts"

    @property
    def name(self) -> str:
        return self.raw.name

    @property
    def type(self) -> AccountType:
        return self.raw.type

    @property
    def owner(self) -> Optional[PersonNode]:
        """Owning person, or ``None`` for a shared account."""
        owner_id = self.raw.owner_id
        return None if owner_id is None else self.ledger.persons[owner_id]

    def _primitives_in(
        self, date_range: Optional[DateRange], *, ordered: bool = True
    ) -> Iterator[TransactionRecord]:
        """Transaction records, optionally restricted to an inclusive range.

        Parameters
        ----------
        date_range : tuple[datetime, datetime], optional
            Inclusive ``(start, end)``; all transactions when omitted.
        ordered : bool, default True
            Chronological order (sorted once per state and cached). Pass ``False``
            for order-insensitive aggregates, which then skip the sort entirely.
        """
        if ordered:
            source: Iterable[TransactionRecord] = self.ledger.transactions.records_of_account(self._id)
        else:
            txns = self._state.transactions
            source = (txns[i] for i in self._state.index.txns_for_account(self._id))
        for txn in source:
            if date_range is None or date_range[0] <= txn.date <= date_range[1]:
                yield txn

    def transactions(self, date_range: Optional[DateRange] = None) -> Iterator["TransactionNode"]:
        """Lazily yield this account's transactions, oldest first.

        Parameters
        ----------
        date_range : tuple[datetime, datetime], optional
            Inclusive ``(start, end)``; all transactions when omitted.
        """
        txns = self.ledger.transactions
        return (txns[t.id] for t in self._primitives_in(date_range))

    def balance(self, date_range: Optional[DateRange] = None) -> Decimal:
        """Sum of transaction amounts, optionally within an inclusive date range."""
        return sum((t.amount for t in self._primitives_in(date_range, ordered=False)), Decimal(0))

    def count(self, date_range: Optional[DateRange] = None) -> int:
        """Number of transactions, optionally within an inclusive date range."""
        return sum(1 for _ in self._primitives_in(date_range, ordered=False))

    def rename(self, name: str) -> LabeledChange:
        """Build a change renaming this account."""
        return self._edit(f"Rename account to {name!r}", name=name)

    def delete(self) -> LabeledChange:
        """Build a change deleting this account and, by cascade, its transactions."""
        return self._delete(f"Delete account {self.name!r}")

    def add_transaction(
        self,
        date: datetime,
        amount: Decimal,
        description: str,
        *,
        merchant: str = "",
        notes: str = "",
        transfer_id: Optional[str] = None,
    ) -> CreateChange[TransactionId]:
        """Build a change adding one transaction to this account (``.new_id`` holds its id).

        ``date`` must be timezone-aware (see ``budgie.utils.timeutil.as_utc``); it is stored in UTC.
        """
        account_id, new_id = self._id, uuid4()
        txn = TransactionRecord(new_id, account_id, date, amount, description, merchant, notes, transfer_id)
        return CreateChange(
            lambda state: state.with_transactions([txn]),
            f"Add transaction {description!r}", (new_id,),
        )
