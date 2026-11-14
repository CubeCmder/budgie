"""
budgie/analysis/streams.py

How the categories of one cash-flow bucket move through time: for every period from the first entry to the last, how
much each category counted for. The figures are the ones of ``measures.breakdown`` (``flow_amount`` for a category in a
period), so a stream and a slice of the pie agree. Money is ``Decimal``; names, colours and drawing are for whoever
shows the answer.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Optional

from budgie.analysis.aggregate import Period, Total, by_category, by_period, group_by
from budgie.analysis.entries import Entry
from budgie.analysis.measures import drill_key, flow_amount
from budgie.ledger.ids import CategoryId
from budgie.ledger.records.categories import CategoryType


@dataclass(frozen=True)
class Stream:
    """One category through time.

    Attributes
    ----------
    key : object
        The category bucket (``Entry.category_key``): ``"uncat"``, ``("cat", id)`` or ``("type", name)``, a subcategory
        counting toward its category; for the streams of one opened category (see ``category_streams``) it is
        ``("sub", id, name)`` or ``("direct", category_id)``, as in ``measures.drill``.
    amounts : tuple[Decimal, ...]
        What the category counted for in each period of the ``Streams`` it belongs to, oldest first, as magnitudes
        (zero or more); a period with no entry of the category is zero.
    total : Total
        What every entry of the category adds up to over all periods.
    """

    key: object
    amounts: tuple[Decimal, ...]
    total: Total

    @property
    def size(self) -> Decimal:
        """The sum of ``amounts``: how much the category counted for over all periods."""
        return sum(self.amounts, Decimal(0))


@dataclass(frozen=True)
class Streams:
    """The categories of one bucket, period by period.

    Attributes
    ----------
    flow : CategoryType
        The bucket.
    period : Period
        The length of a period.
    starts : tuple[date, ...]
        The first day of each period, oldest first and with no gap from the first to the last.
    streams : tuple[Stream, ...]
        One stream for each category that counted for something in at least one period, largest first (ties in the
        order the categories first appear). Every stream has one amount for each of ``starts``.
    """

    flow: CategoryType
    period: Period
    starts: tuple[date, ...]
    streams: tuple[Stream, ...]


def category_streams(entries: list[Entry], flow: CategoryType, period: Period,
                     category_id: Optional[CategoryId] = None) -> Streams:
    """Break one cash-flow bucket down by category and by period.

    Parameters
    ----------
    entries : list[Entry]
        The entries in scope; the ones of another bucket are left out.
    flow : CategoryType
        The bucket to follow (an expense, income or savings).
    period : Period
        The length of a period.
    category_id : Optional[CategoryId]
        ``None`` for one stream for each category. A category to open it: one stream for each of its subcategories and
        one for what is filed at the category itself (the slices of ``measures.drill``); entries of other categories are
        left out.

    Returns
    -------
    Streams
        The periods run from the first entry of the bucket to the last, and a period without any is a column of
        zeros. A category whose every period counts for nothing (an expense refunded in full) has no stream. With no
        entry in the bucket there are no periods and no streams.
    """
    key_of: Callable[[Entry], object] = by_category if category_id is None else drill_key(category_id)
    chosen = [entry for entry in entries if entry.flow == flow and key_of(entry) is not None]
    cells = group_by(chosen, lambda entry: (by_period(period)(entry), key_of(entry)))
    if not cells:
        return Streams(flow, period, (), ())

    starts: list[date] = []
    start, last = min(day for day, _ in cells), max(day for day, _ in cells)
    while start <= last:
        starts.append(start)
        start = period.following(start)
    column = {day: i for i, day in enumerate(starts)}

    amounts: dict[object, list[Decimal]] = {}
    for (day, key), total in cells.items():
        row = amounts.setdefault(key, [Decimal(0)] * len(starts))
        row[column[day]] = flow_amount(flow, total)
    totals = group_by(chosen, key_of)

    streams = [Stream(key, tuple(row), totals[key]) for key, row in amounts.items() if any(row)]
    streams.sort(key=lambda stream: stream.size, reverse=True)       # a stable sort: ties keep their order
    return Streams(flow, period, tuple(starts), tuple(streams))


__all__ = ["Stream", "Streams", "category_streams"]
