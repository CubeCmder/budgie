"""Transactions as an interchange subject: an account's rows, matched by bank id or by content."""
from __future__ import annotations

from collections.abc import Callable, Hashable, Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Optional
from uuid import uuid4

from budgie.ledger.ids import AccountId, TransactionId
from budgie.readers.parsed import ParsedTransaction
from budgie.ledger.records.account import SignConvention
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.state import LedgerState
from budgie.utils.timeutil import as_utc

# Fewest adjacent already-known rows that make a match a suspected duplicate rather than a coincidence.
DEFAULT_MIN_RUN = 3


@dataclass(frozen=True)
class TransactionSubject:
    """The transactions of one account.

    Attributes
    ----------
    account_id : AccountId
        The account that owns the records; it must exist in the state used.
    sign_convention : SignConvention, optional
        How these files write expenses. Taken from the account (its own setting, else its type's) when omitted.
    min_run : int or None
        See ``Subject.min_run``. Default ``DEFAULT_MIN_RUN``; ``None`` turns run detection off.
    """

    account_id: AccountId
    sign_convention: Optional[SignConvention] = None
    min_run: Optional[int] = DEFAULT_MIN_RUN

    noun = "transactions"

    def __post_init__(self) -> None:
        if self.min_run is not None and self.min_run < 1:
            raise ValueError(f"min_run must be at least 1, got {self.min_run}")

    def check(self, state: LedgerState) -> None:
        """Raise ``LookupError`` unless the account is in ``state``."""
        if self.account_id not in state.accounts:
            raise LookupError(f"account {self.account_id} is not in the ledger")

    def _convention(self, state: LedgerState) -> SignConvention:
        """The sign convention in force: the explicit one, else the account type's."""
        if self.sign_convention is not None:
            return self.sign_convention
        return state.accounts[self.account_id].effective_sign_convention

    def build(self, state: LedgerState, item: ParsedTransaction) -> TransactionRecord:
        """Make the record for one parsed row.

        Parameters
        ----------
        state : LedgerState
            Supplies the account's sign convention.
        item : ParsedTransaction
            A row as read; its amount is the raw value in the file.

        Returns
        -------
        TransactionRecord
            A record with a fresh id. Expenses are stored negative whatever the file's convention.
            The source line is not stored (the record has no field for it).
        """
        raw = item.amount
        # Negate rather than multiply: -Decimal("0") is 0, whereas 0 * -1 would give "-0".
        amount = -raw if self._convention(state) == SignConvention.PositiveIsExpense else raw
        new_id: TransactionId = uuid4()
        return TransactionRecord(
            id=new_id,
            account_id=self.account_id,
            date=as_utc(item.date),   # a date read from a file has no zone: stamp it UTC
            amount=amount,
            description=item.description.strip(),
            merchant=item.merchant.strip(),
            notes=item.notes.strip(),
            external_id=item.ext_id.strip() or None,
        )

    def build_all(self, state: LedgerState, items: Sequence[ParsedTransaction]) -> list[TransactionRecord]:
        """Make the records of a batch; transactions do not depend on each other."""
        return [self.build(state, item) for item in items]

    def content(self, record: TransactionRecord) -> Hashable:
        """What a transaction says apart from its id and account."""
        return (record.date, record.amount, record.description, record.merchant, record.notes)

    def identity(self, record: TransactionRecord) -> Optional[Hashable]:
        """The bank's id for the row, when the file has one."""
        return record.external_id

    def fingerprint(self, record: TransactionRecord) -> tuple[date, Decimal, str]:
        """Day, amount and description, ignoring case, spacing and time of day.

        Returns
        -------
        tuple[date, Decimal, str]
            The calendar day (bank files carry no time), the amount (``5.0`` equals ``5.00``) and
            the description with case and runs of whitespace ignored.
        """
        return (record.date.date(), record.amount, " ".join(record.description.split()).casefold())

    def existing(self, state: LedgerState) -> Iterable[tuple[Hashable, TransactionRecord]]:
        """The account's stored transactions, each with its id."""
        for transaction_id in state.index.txns_for_account(self.account_id):
            yield transaction_id, state.transactions[transaction_id]

    def apply(self, state: LedgerState, records: Sequence[TransactionRecord]) -> LedgerState:
        """Add the records to the ledger."""
        return state.with_transactions(records)

    def select(
        self, state: LedgerState, where: Optional[Callable[[TransactionRecord], bool]]
    ) -> list[TransactionRecord]:
        """The account's transactions oldest first, optionally filtered.

        Returns
        -------
        list[TransactionRecord]
            Ordered by date, then description, then amount, so exports are reproducible (the
            ledger itself keeps no order).
        """
        records = [record for _, record in self.existing(state) if where is None or where(record)]
        return sorted(records, key=lambda r: (r.date, r.description, r.amount))

    def to_item(self, state: LedgerState, record: TransactionRecord) -> ParsedTransaction:
        """The row a record is written as, undoing the sign convention applied by ``build``."""
        amount = -record.amount if self._convention(state) == SignConvention.PositiveIsExpense else record.amount
        return ParsedTransaction(
            date=record.date.replace(tzinfo=None), amount=amount, description=record.description, merchant=record.merchant,
            notes=record.notes, ext_id=record.external_id or "", raw_row=[],
        )
