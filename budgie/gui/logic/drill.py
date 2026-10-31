"""
budgie/gui/logic/drill.py

A drill: a click on a card of the Overview that shows the transactions behind the card. It is a scope that is added to
the filter for as long as the user looks at it. It is no part of the filter, so the filter, the other tab and the kept
filters stay as they were. No Qt.
"""
from __future__ import annotations

import calendar
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date
from typing import Hashable, Optional

from budgie.analysis.scope import Criterion, DateRange, InCategories


@dataclass(frozen=True)
class Drill:
    """What the user clicked.

    Attributes
    ----------
    categories : frozenset or None
        Category keys in the roll-up vocabulary of the other pages (``("cat", id)`` is the category and everything
        below it); ``None`` for a drill that is about dates.
    first, last : date or None
        The days of a clicked period, both included.
    """

    categories: Optional[frozenset[Hashable]] = None
    first: Optional[date] = None
    last: Optional[date] = None


def drill_criteria(drill: Drill, expand: Callable[[Iterable[Hashable]], frozenset[Hashable]]) -> list[Criterion]:
    """The conditions that a drill adds to the filter.

    Parameters
    ----------
    drill : Drill
        What the user clicked.
    expand : callable
        Turns roll-up category keys into the leaf keys that entries carry (``category_filter.expand_keys`` over the
        tree of the panel).

    Returns
    -------
    list[Criterion]
        One condition for the categories and one for the days, as the drill has them.
    """
    criteria: list[Criterion] = []
    if drill.categories is not None:
        criteria.append(InCategories(expand(drill.categories)))
    if drill.first is not None or drill.last is not None:
        criteria.append(DateRange(drill.first, drill.last))
    return criteria


def period_text(first: date, last: date) -> str:
    """Words for a run of days: "Jan 2026" for a whole month, one day, or "2026-01-05 – 2026-01-11".

    Parameters
    ----------
    first, last : date
        The first and the last day, both included.

    Returns
    -------
    str
        The text.
    """
    if first == last:
        return first.isoformat()
    if first.day == 1 and last == first.replace(day=calendar.monthrange(first.year, first.month)[1]):
        return f"{calendar.month_abbr[first.month]} {first.year}"
    return f"{first.isoformat()} – {last.isoformat()}"


__all__ = ["Drill", "drill_criteria", "period_text"]
