from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Optional

from budgie.graph import Node, node
from budgie.ledger.ids import TransactionId
from budgie.ledger.records.account import AccountRecord
from budgie.ledger.records.refs import Ref
from budgie.utils.timeutil import UTC

_UTC_OFFSET = UTC.utcoffset(None)   # zero: the offset of the one canonical zone


@node
class TransactionRecord(Node):
    """Objective, immutable record of a transaction. Owned by a single account.

    ``date`` is aware and always UTC (see ``budgie.utils.timeutil``)."""
    id:             TransactionId  # type: ignore[assignment]  # Node types its id Id[Any]; a caller passes a UUID
    account_id:     Ref[AccountRecord]
    date:           datetime
    amount:         Decimal
    description:    str
    merchant:       str                  = ""
    notes:          str                  = ""

    transfer_id:    Optional[str]        = None
    external_id:    Optional[str]        = None   # the bank's own id; unique per account when present

    def __post_init__(self) -> None:
        Node.__post_init__(self)   # settles the id (zero-argument super() does not work in a slotted dataclass)
        # Naive datetimes are refused rather than guessed at; see ``budgie.utils.timeutil.as_utc`` to make one.
        offset = self.date.utcoffset()    # ``None`` when the datetime has no zone (or a zone that gives no offset)
        if offset is None:
            raise ValueError(f"a transaction date must be timezone-aware, got {self.date!r}; use budgie.utils.timeutil.as_utc")
        if offset != _UTC_OFFSET:
            # One canonical zone, so equal moments compare equal and `.date()` means the same everywhere.
            object.__setattr__(self, "date", self.date.astimezone(UTC))
