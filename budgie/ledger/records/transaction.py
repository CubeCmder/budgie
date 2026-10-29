from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Optional

from budgie.ledger.ids import AccountId, TransactionId
from budgie.utils.timeutil import UTC

@dataclass(frozen=True)
class TransactionRecord:
    """Objective, immutable record of a transaction. Owned by a single account.

    ``date`` is aware and always UTC (see ``budgie.utils.timeutil``)."""
    id:             TransactionId
    account_id:     AccountId
    date:           datetime
    amount:         Decimal
    description:    str
    merchant:       str                  = ""
    notes:          str                  = ""

    transfer_id:    Optional[str]        = None
    external_id:    Optional[str]        = None   # the bank's own id; unique per account when present

    def __post_init__(self) -> None:
        # Naive datetimes are refused rather than guessed at; see ``budgie.utils.timeutil.as_utc`` to make one.
        if self.date.tzinfo is None or self.date.utcoffset() is None:
            raise ValueError(f"a transaction date must be timezone-aware, got {self.date!r}; use budgie.utils.timeutil.as_utc")
        if self.date.utcoffset() != UTC.utcoffset(None):
            # One canonical zone, so equal moments compare equal and `.date()` means the same everywhere.
            object.__setattr__(self, "date", self.date.astimezone(UTC))
