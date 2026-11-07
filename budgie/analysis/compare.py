"""
budgie/analysis/compare.py

This span against the one before it: the figures behind "compared with February" and "biggest movers" (``movers``, and
``rose_and_fell`` for the two lists of the Overview).

The entries passed in are the ones the person's filters let through, *before* any date is applied: this module cuts
them by span itself, because it needs two spans of the same entries. Like with like is the rule: on the 12th of March
the first 12 days of March are set against the first 12 days of February (``Span.previous_like``), not against all of
February. Money is the magnitude that ``measures.flow_amount`` gives, so an expense is a positive number here.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Optional

from budgie.analysis.aggregate import Total, group_by
from budgie.analysis.entries import CategoryView, Entry
from budgie.analysis.measures import Slice, SliceKind, breakdown, flow_amount
from budgie.analysis.scope import Scope
from budgie.analysis.span import Span
from budgie.ledger.records.categories import CategoryType


def within(entries: Iterable[Entry], span: Span) -> list[Entry]:
    """The entries whose UTC day is in ``span``, in their order."""
    return [entry for entry in entries if span.contains(entry.txn.date.date())]


@dataclass(frozen=True)
class Delta:
    """One figure now and the same figure before.

    Attributes
    ----------
    now, before : Decimal
        The figure in the span that is compared, and in the span it is compared with.
    """

    now: Decimal
    before: Decimal

    @property
    def difference(self) -> Decimal:
        """``now`` minus ``before``: positive when the figure grew."""
        return self.now - self.before

    @property
    def ratio(self) -> Optional[Decimal]:
        """The difference as a share of ``before`` (0.1 is ten percent more); ``None`` when ``before`` is zero."""
        return self.difference / self.before if self.before else None


@dataclass(frozen=True)
class Comparison:
    """A span against the one before it.

    Attributes
    ----------
    span : Span
        The span that was asked about, whole.
    counted : Span
        The days of it that are over on the day that counts as today (``span`` itself once it is over).
    before : Span
        The days of the previous span that match ``counted``.
    income, expenses, savings : Delta
        The magnitudes of the buckets (see ``measures.flow_amount``). Transfers are not counted.
    """

    span: Span
    counted: Span
    before: Span
    income: Delta
    expenses: Delta
    savings: Delta

    @property
    def net(self) -> Delta:
        """Income less expenses, for each of the two spans."""
        return Delta(self.income.now - self.expenses.now, self.income.before - self.expenses.before)


@dataclass(frozen=True)
class Mover:
    """One category and how much its figure moved.

    Attributes
    ----------
    key : object
        What identifies the category (``Slice.key``).
    kind : SliceKind
        What it stands for (a category, a type, the uncategorized).
    name : str
        The name of its category; empty for the uncategorized.
    delta : Delta
        Its magnitude now and before.
    scope : Scope
        The entries it counts, so a reader can show them.
    """

    key: object
    kind: SliceKind
    name: str
    delta: Delta
    scope: Scope


def _spans(span: Span, as_of: date) -> Optional[tuple[Span, Span]]:
    """The days of ``span`` that are over and the days of the span before that match them; ``None`` before it starts."""
    counted = span.cut(as_of)
    before = span.previous_like(as_of)
    if counted is None or before is None:
        return None
    return counted, before


def _bucket_amounts(entries: Iterable[Entry]) -> dict[CategoryType, Decimal]:
    """The magnitude of every cash-flow bucket of ``entries``, zero for a bucket with no entry."""
    totals = group_by(entries, lambda entry: entry.flow)
    return {flow: flow_amount(flow, totals.get(flow, Total())) for flow in CategoryType}


def compare(entries: Iterable[Entry], span: Span, as_of: date) -> Optional[Comparison]:
    """Set the cash flow of a span against the matching part of the one before it.

    Parameters
    ----------
    entries : Iterable[Entry]
        The entries that the filters let through, whatever their date.
    span : Span
        The span to study.
    as_of : date
        The day that counts as today. A span that has not ended is compared up to this day.

    Returns
    -------
    Optional[Comparison]
        The comparison, or ``None`` when no day of the span has begun yet.
    """
    spans = _spans(span, as_of)
    if spans is None:
        return None
    counted, before = spans
    pool = list(entries)
    now, then = _bucket_amounts(within(pool, counted)), _bucket_amounts(within(pool, before))

    def delta(flow: CategoryType) -> Delta:
        return Delta(now[flow], then[flow])

    return Comparison(span, counted, before, delta(CategoryType.Income), delta(CategoryType.Expense),
                      delta(CategoryType.Savings))


def _all_movers(entries: Iterable[Entry], span: Span, as_of: date, flow: CategoryType,
                view: CategoryView) -> list[Mover]:
    """Every category of a bucket whose figure changed against the span before, the largest change first."""
    spans = _spans(span, as_of)
    if spans is None:
        return []
    counted, before = spans
    pool = list(entries)
    now = {s.key: s for s in breakdown(within(pool, counted), flow, view)}
    then = {s.key: s for s in breakdown(within(pool, before), flow, view)}
    found = []
    for key in {**then, **now}:
        shown: Slice = now.get(key) or then[key]
        delta = Delta(flow_amount(flow, now[key].total) if key in now else Decimal(0),
                      flow_amount(flow, then[key].total) if key in then else Decimal(0))
        if delta.difference:
            found.append(Mover(key, shown.kind, shown.name, delta, shown.scope))
    found.sort(key=lambda m: (-abs(m.delta.difference), m.name.lower()))
    return found


def movers(entries: Iterable[Entry], span: Span, as_of: date, flow: CategoryType, view: CategoryView,
           n: int) -> list[Mover]:
    """The categories of a cash-flow bucket whose figure moved the most against the span before.

    Parameters
    ----------
    entries : Iterable[Entry]
        The entries that the filters let through, whatever their date.
    span : Span
        The span to study.
    as_of : date
        The day that counts as today.
    flow : CategoryType
        The bucket to look at (expenses, usually).
    view : CategoryView
        Names the categories.
    n : int
        The most movers to return.

    Returns
    -------
    list[Mover]
        The ``n`` with the largest change in either direction, largest first; equal changes by name. A category that
        has entries in only one of the two spans is there with zero for the other. Empty when no day of the span has
        begun.
    """
    return _all_movers(entries, span, as_of, flow, view)[:n]


def rose_and_fell(entries: Iterable[Entry], span: Span, as_of: date, flow: CategoryType, view: CategoryView,
                  n: int) -> tuple[list[Mover], list[Mover]]:
    """The categories of a bucket that grew the most and the ones that shrank the most against the span before.

    Parameters
    ----------
    entries : Iterable[Entry]
        The entries that the filters let through, whatever their date.
    span : Span
        The span to study.
    as_of : date
        The day that counts as today.
    flow : CategoryType
        The bucket to look at.
    view : CategoryView
        Names the categories.
    n : int
        The most movers to return in each list.

    Returns
    -------
    tuple[list[Mover], list[Mover]]
        ``(rose, fell)``: the ``n`` largest rises and the ``n`` largest falls, each largest first, equal changes by
        name. A category that did not change is in neither. Both are empty when no day of the span has begun.
    """
    found = _all_movers(entries, span, as_of, flow, view)
    return ([m for m in found if m.delta.difference > 0][:n], [m for m in found if m.delta.difference < 0][:n])


__all__ = ["Comparison", "Delta", "Mover", "compare", "movers", "rose_and_fell", "within"]
