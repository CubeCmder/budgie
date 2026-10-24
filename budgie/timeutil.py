"""Time conventions of the ledger.

Every point in time the ledger stores is timezone-aware and in UTC. A bank statement gives a
calendar date with no zone; it is stored as midnight UTC of that date, and no local conversion is
ever applied to it, so ``stamp.date()`` always gives back the day the statement printed.
"""
from __future__ import annotations

from datetime import datetime, timezone

UTC = timezone.utc


def as_utc(value: datetime) -> datetime:
    """The same moment in UTC; a datetime without a zone is read as a UTC calendar stamp.

    Parameters
    ----------
    value : datetime
        An aware datetime in any zone, or a naive one (a date read from a file).

    Returns
    -------
    datetime
        Aware, with ``tzinfo`` UTC. A naive value keeps its fields and gains the zone; an aware
        value is converted, so its fields may change.
    """
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)
