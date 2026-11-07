"""
budgie/gui/logic/period_choice.py

The date chips of the filter panel, without Qt: which chip a range of days is, what a chip picks, where the steppers go
and how a span reads. The two date boxes stay the truth; the chips only name what they hold and move them in one click.
"""
from __future__ import annotations

from datetime import date
from enum import Enum
from typing import Optional

from budgie.analysis.aggregate import Period
from budgie.analysis.span import Span


class Choice(Enum):
    """A chip. The first four are calendar units, ``ALL`` is the span of the data, ``CUSTOM`` is a range typed in."""

    WEEK = "Week"
    MONTH = "Month"
    QUARTER = "Quarter"
    YEAR = "Year"
    ALL = "All"
    CUSTOM = "Custom"

    @property
    def unit(self) -> Optional[Period]:
        """The calendar unit of a unit chip; ``None`` for ``ALL`` and ``CUSTOM``."""
        return _UNITS.get(self)


_UNITS = {Choice.WEEK: Period.WEEK, Choice.MONTH: Period.MONTH, Choice.QUARTER: Period.QUARTER, Choice.YEAR: Period.YEAR}

DataSpan = Optional[tuple[date, date]]


def choice_of(first: date, last: date, data_span: DataSpan) -> Choice:
    """The chip that names a range of days.

    Parameters
    ----------
    first, last : date
        The two ends, both included.
    data_span : Optional[tuple[date, date]]
        The first and last day with data, or ``None`` when there is none.

    Returns
    -------
    Choice
        The unit when the days are exactly one whole week, month, quarter or year; ``ALL`` when they are the span of the
        data; otherwise ``CUSTOM``. A whole unit wins over ``ALL`` when both are true.
    """
    if first > last:
        return Choice.CUSTOM
    unit = Span.between(first, last).unit
    for choice, chip_unit in _UNITS.items():
        if unit is chip_unit:
            return choice
    return Choice.ALL if data_span is not None and (first, last) == data_span else Choice.CUSTOM


def pick(choice: Choice, first: date, last: date, data_span: DataSpan) -> Optional[tuple[date, date]]:
    """The days that a chip picks.

    A unit chip picks the whole unit that holds the end of the current range (the end of the data when the range runs
    past it), so a click on "Month" while looking at the whole ledger shows the latest month.

    Parameters
    ----------
    choice : Choice
        The chip that was clicked.
    first, last : date
        The range now in the panel.
    data_span : Optional[tuple[date, date]]
        The first and last day with data, or ``None``.

    Returns
    -------
    Optional[tuple[date, date]]
        The new first and last day; ``None`` when the chip changes nothing (``CUSTOM``, or ``ALL`` without data).
    """
    unit = choice.unit
    if unit is not None:
        anchor = min(last, data_span[1]) if data_span else last
        span = Span.of(unit, anchor)
        return span.first, span.last
    if choice is Choice.ALL and data_span is not None:
        return data_span
    return None


def step(first: date, last: date, direction: int, data_span: DataSpan) -> Optional[tuple[date, date]]:
    """The range one step before (``-1``) or after (``+1``) the current one.

    Parameters
    ----------
    first, last : date
        The range now in the panel.
    direction : int
        ``-1`` for the span before, ``+1`` for the span after.
    data_span : Optional[tuple[date, date]]
        The first and last day with data, or ``None``.

    Returns
    -------
    Optional[tuple[date, date]]
        The neighbouring span's days (see ``Span.previous``); ``None`` when no data lies that way, so a step never walks
        into the empty past or future.
    """
    if first > last or data_span is None:
        return None
    if direction < 0 and first <= data_span[0]:
        return None
    if direction > 0 and last >= data_span[1]:
        return None
    span = Span.between(first, last)
    neighbour = span.previous() if direction < 0 else span.following()
    return neighbour.first, neighbour.last


def _day(day: date) -> str:
    """``Mar 2`` (no zero padding, so no platform-specific format code)."""
    return f"{day.strftime('%b')} {day.day}"


def label(first: date, last: date, choice: Choice) -> str:
    """How a range reads between the two step buttons.

    Parameters
    ----------
    first, last : date
        The two ends, both included.
    choice : Choice
        The chip that names the range (see ``choice_of``).

    Returns
    -------
    str
        ``March 2026``, ``Q1 2026``, ``2026``, ``Mar 2 – 8, 2026`` (a week or a free range), ``All data``.
    """
    if choice is Choice.ALL:
        return "All data"
    if choice is Choice.MONTH:
        return f"{first.strftime('%B')} {first.year}"
    if choice is Choice.QUARTER:
        return f"Q{(first.month - 1) // 3 + 1} {first.year}"
    if choice is Choice.YEAR:
        return str(first.year)
    if first > last:
        return "No days"
    if first.year != last.year:
        return f"{_day(first)}, {first.year} – {_day(last)}, {last.year}"
    if first.month != last.month:
        return f"{_day(first)} – {_day(last)}, {last.year}"
    if first.day == last.day:
        return f"{_day(first)}, {first.year}"
    return f"{_day(first)} – {last.day}, {last.year}"


def _named(span: Span, week_lead: bool = True) -> str:
    """A span as a phrase: ``February 2026``, ``Q1 2026``, ``2026``, ``the week of Feb 23 – Mar 1, 2026``, or the dates.

    ``week_lead`` is whether a week starts with "the week of" (it reads better without it after "the first 4 days of").
    """
    text = label(span.first, span.last, choice_of(span.first, span.last, None))
    return f"the week of {text}" if span.unit is Period.WEEK and week_lead else text


def compared_with(first: date, last: date, data_span: DataSpan, as_of: date) -> Optional[str]:
    """What a range is compared with, in words: the part of the span before it that matches (``Span.previous_like``).

    Parameters
    ----------
    first, last : date
        The two ends of the range, both included.
    data_span : Optional[tuple[date, date]]
        The first and last day with data, or ``None``; it tells the whole data from a period.
    as_of : date
        The day that counts as today. A period that is not over is compared up to this day, like with like.

    Returns
    -------
    Optional[str]
        ``"February 2026"`` for a month that is over; ``"the first 12 days of February 2026"`` for a month that is
        12 days old; the dates for a range typed in. ``None`` for the whole data (nothing lies before it), for an empty
        range and for a range that has not begun.
    """
    if first > last or choice_of(first, last, data_span) is Choice.ALL:
        return None
    span = Span.between(first, last)
    before = span.previous_like(as_of)
    if before is None:
        return None
    whole = span.previous()
    if before == whole or span.unit is None:
        return _named(Span.between(before.first, before.last))
    days = before.days
    return f"the first {'day' if days == 1 else f'{days} days'} of {_named(whole, week_lead=False)}"


__all__ = ["Choice", "DataSpan", "choice_of", "compared_with", "label", "pick", "step"]
