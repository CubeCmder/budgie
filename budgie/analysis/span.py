"""
budgie/analysis/span.py

A stretch of time with both ends fixed: the thing a dashboard compares and a goal is measured over.

``DateRange`` (``budgie.analysis.scope``) is a filter and may leave an end open; ``Period`` (``aggregate``) is a unit of
the calendar, used to cut time into buckets. A ``Span`` is neither: it is a closed range of days, and it knows the span
that comes *before* it, which is what "compared with last month" needs. When the span is one whole calendar unit
(March, the third quarter, 2026) it remembers it, and its neighbours are the neighbouring units: the span before March
is February, the whole of it, though February is shorter. A free range steps by its own length.

Everything here is pure: a span knows no widget, no ledger and no clock. The caller says what "today" is.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Optional

from budgie.analysis.aggregate import Period

#: The units a span can be recognised as, the widest first. A single day is left out: it is a span of one day either way.
_RECOGNISED = (Period.YEAR, Period.QUARTER, Period.MONTH, Period.WEEK)

_ONE_DAY = timedelta(days=1)


def _same_day_in_year(day: date, year: int) -> date:
    """``day`` moved to ``year``; the 29th of February becomes the 28th in a year without one."""
    try:
        return day.replace(year=year)
    except ValueError:
        return day.replace(year=year, day=28)


@dataclass(frozen=True)
class Span:
    """A closed range of days, ``first`` and ``last`` both included.

    Attributes
    ----------
    first, last : date
        The first and the last day. ``first`` is not after ``last``.
    unit : Optional[Period]
        The calendar unit that the span is exactly one of, or ``None`` for a free range. When it is given, ``first`` is
        the start of that unit and ``last`` the day before the start of the next one.
    """

    first: date
    last: date
    unit: Optional[Period] = None

    def __post_init__(self) -> None:
        if self.first > self.last:
            raise ValueError(f"A span cannot end ({self.last}) before it starts ({self.first})")
        if self.unit is not None and (self.unit.start(self.first) != self.first
                                      or self.unit.following(self.first) != self.last + _ONE_DAY):
            raise ValueError(f"{self.first} to {self.last} is not one whole {self.unit.name.lower()}")

    @classmethod
    def of(cls, unit: Period, day: date) -> Span:
        """The whole calendar unit that holds ``day``.

        Parameters
        ----------
        unit : Period
            Day, week, month, quarter or year.
        day : date
            Any day in the unit.

        Returns
        -------
        Span
            A span with ``unit`` set.
        """
        start = unit.start(day)
        return cls(start, unit.following(start) - _ONE_DAY, unit)

    @classmethod
    def between(cls, first: date, last: date) -> Span:
        """The span from ``first`` to ``last``, with its unit when the two days are exactly one whole week, month,
        quarter or year (so that stepping from a range typed in as March goes to February).

        Parameters
        ----------
        first, last : date
            The ends, both included.

        Returns
        -------
        Span
            With ``unit`` set when the range is one whole unit, otherwise ``None``.

        Raises
        ------
        ValueError
            When ``last`` is before ``first``.
        """
        for unit in _RECOGNISED:
            if unit.start(first) == first and unit.following(first) == last + _ONE_DAY:
                return cls(first, last, unit)
        return cls(first, last)

    @property
    def days(self) -> int:
        """The number of days, both ends counted."""
        return (self.last - self.first).days + 1

    def contains(self, day: date) -> bool:
        """Whether ``day`` is in the span."""
        return self.first <= day <= self.last

    def previous(self) -> Span:
        """The span right before this one: the unit before, or a free range's own length back."""
        if self.unit is not None:
            return Span.of(self.unit, self.first - _ONE_DAY)
        return Span.between(self.first - timedelta(days=self.days), self.first - _ONE_DAY)

    def following(self) -> Span:
        """The span right after this one (the unit after, or a free range's own length forward)."""
        if self.unit is not None:
            return Span.of(self.unit, self.last + _ONE_DAY)
        return Span.between(self.last + _ONE_DAY, self.last + timedelta(days=self.days))

    def same_time_last_year(self) -> Span:
        """The same days one year earlier (29 February becomes 28 February); a whole unit stays a whole unit."""
        return Span.between(_same_day_in_year(self.first, self.first.year - 1),
                            _same_day_in_year(self.last, self.last.year - 1))

    def elapsed_days(self, as_of: date) -> int:
        """How many days of the span are over on ``as_of``, ``as_of`` included.

        Parameters
        ----------
        as_of : date
            The day that counts as today.

        Returns
        -------
        int
            0 when ``as_of`` is before the span, ``days`` when it is on or after the last day.
        """
        return max(0, min(self.days, (as_of - self.first).days + 1))

    def cut(self, as_of: date) -> Optional[Span]:
        """The part of the span up to ``as_of`` (this span itself once it is over); ``None`` before it starts.

        A cut span is a free range, so its neighbours step by its length. For a comparison use ``previous_like``.
        """
        elapsed = self.elapsed_days(as_of)
        if elapsed == 0:
            return None
        if elapsed == self.days:
            return self
        return Span(self.first, self.first + timedelta(days=elapsed - 1))

    def previous_like(self, as_of: date) -> Optional[Span]:
        """The part of the previous span that matches what is over of this one on ``as_of``.

        The first 12 days of March are compared with the first 12 days of February, not with all of February. Once this
        span is over, it is the whole previous span. The cut is never longer than the previous span: the first 30 days
        of March are compared with all of February.

        Parameters
        ----------
        as_of : date
            The day that counts as today.

        Returns
        -------
        Optional[Span]
            The matching part of the previous span, or ``None`` when no day of this one has begun.
        """
        elapsed = self.elapsed_days(as_of)
        if elapsed == 0:
            return None
        before = self.previous()
        if elapsed == self.days or elapsed >= before.days:          # a span that is over is not cut, however short it is
            return before
        return Span(before.first, before.first + timedelta(days=elapsed - 1))

    def whole(self, unit: Period, open_first: bool = False, open_last: bool = False) -> list[Span]:
        """The whole units of ``unit`` that lie inside the span, in order.

        A unit that starts before the first day or ends after the last is not whole: a range from 15 December to 25
        January holds no whole month. A span that is one unit holds that unit. An end that is *open* does not cut: the
        range stops there only because there is nothing beyond (the data's first or last day), so the unit that
        holds that end counts although it sticks out.

        Parameters
        ----------
        unit : Period
            The unit to cut the span into.
        open_first : bool
            The first day is the start of the data, not a choice: the unit that holds it counts.
        open_last : bool
            The same for the last day.

        Returns
        -------
        list[Span]
            Each a span with ``unit`` set; empty when the span holds no whole unit.
        """
        found: list[Span] = []
        start = unit.start(self.first)
        while start <= self.last:
            following = unit.following(start)
            if (start >= self.first or open_first) and (following - _ONE_DAY <= self.last or open_last):
                found.append(Span.of(unit, start))
            start = following
        return found

    def units(self, unit: Period) -> Decimal:
        """How many of ``unit`` the span covers: whole units count one each, a part of a unit counts its share of days.

        Used to scale an amount that is given per unit (a monthly budget) to a span that is not one: a quarter holds
        3 months, 12 days of a 30-day month hold 0.4.

        Parameters
        ----------
        unit : Period
            The unit of the amount.

        Returns
        -------
        Decimal
            The count, exact for whole units.
        """
        total = Decimal(0)
        start = unit.start(self.first)
        while start <= self.last:
            end = unit.following(start)
            inside = (min(end - _ONE_DAY, self.last) - max(start, self.first)).days + 1
            total += Decimal(inside) / Decimal((end - start).days)
            start = end
        return total


__all__ = ["Span"]
