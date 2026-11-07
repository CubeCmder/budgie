"""
budgie/gui/logic/movers_card.py

What the "Biggest movers" card says, without Qt: the two lists of categories (the ones that grew and the ones that
shrank against the matching part of the span before), the words of each row and whether a change is good news.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Optional

from budgie.analysis.compare import Mover, rose_and_fell
from budgie.analysis.entries import CategoryView, Entry
from budgie.analysis.span import Span
from budgie.gui.logic.dashboard_data import line_name
from budgie.gui.logic.money import fmt_money
from budgie.gui.logic.period_choice import DataSpan, compared_with
from budgie.gui.logic.stat_changes import Tone, can_compare, percent_text
from budgie.ledger.records.categories import CategoryType

#: The buckets the card can look at, with the words of the options menu.
FLOWS = ((CategoryType.Expense, "Expenses"), (CategoryType.Income, "Income"))

#: How many rows each list can show.
COUNTS = (3, 5, 8)

_HEADINGS = {CategoryType.Expense: ("Spending rose", "Spending fell"), CategoryType.Income: ("Income rose", "Income fell")}


@dataclass(frozen=True)
class MoverRow:
    """One category of a list.

    Attributes
    ----------
    name : str
        The category, as the other cards name it.
    fraction : float
        The size of its change as a share of the largest change on the card (both lists), from 0 to 1, for the bar.
    change : str
        The change in dollars with its sign (``"+$180"``).
    detail : str
        The figure now, the figure before and the change as a share (``"$420 vs $240 · +75%"``); ``"$40 · new"`` for a
        category that had nothing before.
    keys : frozenset[object]
        The filter keys that a click sends to the Transactions tab.
    tone : Tone
        Whether the change is good news.
    """

    name: str
    fraction: float
    change: str
    detail: str
    keys: frozenset[object]
    tone: Tone


@dataclass(frozen=True)
class MoverLists:
    """The content of the card.

    Attributes
    ----------
    against : str
        What the span is compared with, in words (``"February 2026"``).
    rose_heading, fell_heading : str
        The heading of each list (``"Spending rose"``).
    rose, fell : list[MoverRow]
        The categories that grew and the ones that shrank, the largest change first.
    """

    against: str
    rose_heading: str
    fell_heading: str
    rose: list[MoverRow]
    fell: list[MoverRow]


def _row(mover: Mover, biggest: Decimal, higher_is_better: bool) -> MoverRow:
    delta = mover.delta
    ratio = delta.ratio
    if ratio is None:
        detail = f"{fmt_money(delta.now)} · new"
    else:
        detail = f"{fmt_money(delta.now)} vs {fmt_money(delta.before)} · {percent_text(ratio)}"
    tone = Tone.GOOD if (delta.difference > 0) == higher_is_better else Tone.BAD
    return MoverRow(line_name(mover.kind, mover.name), float(abs(delta.difference) / biggest),
                    fmt_money(delta.difference, signed=True), detail, frozenset({mover.key}), tone)


def mover_lists(undated: Iterable[Entry], span: Optional[Span], data_span: DataSpan, as_of: date, flow: CategoryType,
                view: Optional[CategoryView], n: int) -> Optional[MoverLists]:
    """The two lists of the card for a bucket.

    Parameters
    ----------
    undated : Iterable[Entry]
        The entries that every filter but the dates lets through.
    span : Optional[Span]
        The range of the date filter.
    data_span : Optional[tuple[date, date]]
        The first and last day with data, or ``None``.
    as_of : date
        The day that counts as today; a period that is not over is compared up to this day.
    flow : CategoryType
        The bucket to look at (expenses or income).
    view : Optional[CategoryView]
        Names the categories; ``None`` while no project is open.
    n : int
        The most rows in each list.

    Returns
    -------
    Optional[MoverLists]
        ``None`` when the range cannot be compared (see ``stat_changes.can_compare``) or there is no project. More
        income and less spending are good news. A list may be empty: nothing grew or nothing shrank.
    """
    if view is None or span is None or not can_compare(span, data_span, as_of):
        return None
    against = compared_with(span.first, span.last, data_span, as_of)
    if against is None:
        return None
    rose, fell = rose_and_fell(undated, span, as_of, flow, view, n)
    biggest = max((abs(m.delta.difference) for m in [*rose, *fell]), default=Decimal(1))
    income = flow is CategoryType.Income
    rose_heading, fell_heading = _HEADINGS[flow]
    return MoverLists(against, rose_heading, fell_heading,
                      [_row(m, biggest, higher_is_better=income) for m in rose],
                      [_row(m, biggest, higher_is_better=income) for m in fell])


__all__ = ["COUNTS", "FLOWS", "MoverLists", "MoverRow", "mover_lists"]
