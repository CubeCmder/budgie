"""
budgie/analysis/measures.py

The questions a dashboard asks of the ledger, answered from entries: cash flow, periods, categories, how well the
ledger is categorized. Every answer is data (``Decimal`` money, enums, ids). Names for display, rounding, colours
and the number of things worth drawing are the business of whoever shows the answer.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import Enum
from typing import Optional, cast

from budgie.analysis.aggregate import Period, Total, by_category, by_period, group_by
from budgie.analysis.entries import CategoryView, Entry, Origin
from budgie.analysis.scope import InCategories, InFlow, Scope, UnderCategory
from budgie.ledger.ids import CategoryId
from budgie.ledger.records.categories import CategoryLevel, CategoryType


@dataclass
class FlowTotals:
    """Sums and counts of entries for each cash-flow bucket (``Entry.flow``).

    ``sums`` are signed and ``sizes`` add the absolute amounts; what a bucket *counts for* on the dashboard (the figure of
    a stat card, of a bar of the cash flow chart, of a slice of the pie) is ``counted``, which follows ``flow_amount``.
    """

    sums: dict[CategoryType, Decimal] = field(default_factory=lambda: {t: Decimal(0) for t in CategoryType})
    sizes: dict[CategoryType, Decimal] = field(default_factory=lambda: {t: Decimal(0) for t in CategoryType})
    counts: dict[CategoryType, int] = field(default_factory=lambda: {t: 0 for t in CategoryType})

    def counted(self, flow: CategoryType) -> Decimal:
        """What a bucket counts for, as a magnitude (``flow_amount``): an expense is the money out net of refunds, income
        the money in net of reversals, savings the money that moved either way. Zero or more."""
        return flow_amount(flow, Total(self.sums[flow], self.sizes[flow], self.counts[flow]))

    @property
    def net(self) -> Decimal:
        """Cash flow net of income and expenses as they count (savings and transfers excluded): ``counted`` income less
        ``counted`` expenses, so it is always what the two figures beside it say."""
        return self.counted(CategoryType.Income) - self.counted(CategoryType.Expense)


def flow_totals(entries: list[Entry]) -> FlowTotals:
    """Add entries up by cash-flow bucket.

    Parameters
    ----------
    entries : list[Entry]
        The entries in scope.

    Returns
    -------
    FlowTotals
        A signed sum, a size and a count for every bucket, zero for the buckets no entry falls in.
    """
    totals = FlowTotals()
    for flow, total in group_by(entries, lambda entry: entry.flow).items():
        totals.sums[flow] = total.amount
        totals.sizes[flow] = total.size
        totals.counts[flow] = total.count
    return totals


@dataclass(frozen=True)
class PeriodTotals:
    """How much money moved in one period, as magnitudes.

    Attributes
    ----------
    start : date
        The first day of the period.
    income, expenses, savings : Decimal
        What each bucket counts for in the period (``flow_amount``): the same figure as the stat cards, so the bars of a
        range add up to them. A bar cannot be negative, so a period whose refunds exceed its spending counts as zero, not
        as less: with days or weeks, a refund that lands on a day with no spending makes the bars add up to that much more
        than the card, which nets across the whole range.
        Transfers are not counted.
    """

    start: date
    income: Decimal
    expenses: Decimal
    savings: Decimal


def period_totals(entries: list[Entry], period: Period) -> list[PeriodTotals]:
    """What income, expenses and savings counted for in every period from the first entry to the last (``flow_amount``).

    Parameters
    ----------
    entries : list[Entry]
        The entries in scope.
    period : Period
        The length of a period.

    Returns
    -------
    list[PeriodTotals]
        Oldest first. A period between the first and the last that has no entry is there with zeros, so
        the series has no gaps. Empty when there are no entries.
    """
    start_of = by_period(period)
    sizes = group_by(entries, lambda entry: (start_of(entry), entry.flow))
    if not sizes:
        return []
    zero = Total()
    starts = {start for start, _ in sizes}
    result = []
    start, last = min(starts), max(starts)
    while start <= last:
        result.append(PeriodTotals(
            start,
            flow_amount(CategoryType.Income, sizes.get((start, CategoryType.Income), zero)),
            flow_amount(CategoryType.Expense, sizes.get((start, CategoryType.Expense), zero)),
            flow_amount(CategoryType.Savings, sizes.get((start, CategoryType.Savings), zero))))
        start = period.following(start)
    return result


class SliceKind(Enum):
    """What a slice of a category breakdown stands for."""
    UNCATEGORIZED = "uncategorized"
    TYPE = "type"                    # filed at the type itself
    CATEGORY = "category"            # a category, with everything below it
    SUBCATEGORY = "subcategory"
    DIRECT = "direct"                # filed at a category itself, not at one of its subcategories


@dataclass(frozen=True)
class Slice:
    """One part of a breakdown of a cash-flow bucket.

    Attributes
    ----------
    key : object
        What identifies the slice: an ``Entry.category_key``, ``("sub", id, name)`` or ``("direct", id)``.
    kind : SliceKind
        What it stands for.
    name : str
        The name of its category or type; empty for uncategorized and direct slices.
    total : Total
        What its entries add up to.
    has_children : bool
        Whether the category has subcategories to break it down further.
    scope : Scope
        The entries it counts, so a reader can show them.
    """

    key: object
    kind: SliceKind
    name: str
    total: Total
    has_children: bool
    scope: Scope


def breakdown(entries: list[Entry], flow: CategoryType, view: CategoryView) -> list[Slice]:
    """Break one cash-flow bucket down by category.

    Parameters
    ----------
    entries : list[Entry]
        The entries in scope.
    flow : CategoryType
        The bucket to break down.
    view : CategoryView
        Names the categories and tells which have subcategories.

    Returns
    -------
    list[Slice]
        One slice for each category, each type filed at directly and for the uncategorized entries, in the order
        they first appear. A subcategory counts toward its category.
    """
    has_children = {group.id for group in view.groups() if group.subs}
    slices = []
    for key, total in group_by((e for e in entries if e.flow == flow), by_category).items():
        scope = Scope((InFlow(flow), UnderCategory(key)))
        if key == "uncat":
            slices.append(Slice(key, SliceKind.UNCATEGORIZED, "", total, False, scope))
        elif key[0] == "type":
            slices.append(Slice(key, SliceKind.TYPE, str(key[1]), total, False, scope))
        else:
            category_id = cast(CategoryId, key[1])
            path = view.path(category_id)
            slices.append(Slice(key, SliceKind.CATEGORY, path[-1] if path else "", total, category_id in has_children, scope))
    return slices


def drill_key(category_id: CategoryId) -> Callable[[Entry], Optional[tuple[object, ...]]]:
    """The key that sorts the entries of one category into its subcategories (the breakdown of ``drill``).

    Parameters
    ----------
    category_id : CategoryId
        The category that is opened.

    Returns
    -------
    Callable[[Entry], Optional[tuple[object, ...]]]
        Gives ``("sub", id, name)`` for an entry filed under a subcategory of the category, ``("direct", category_id)``
        for one filed at the category itself, and ``None`` for every other entry.
    """
    def key_of(entry: Entry) -> Optional[tuple[object, ...]]:
        target = entry.target
        if target is None:
            return None
        if target.level == CategoryLevel.Three and target.parent_id == category_id:
            return ("sub", target.id, target.name)
        if target.level == CategoryLevel.Two and target.id == category_id:
            return ("direct", category_id)
        return None

    return key_of


def drill(entries: list[Entry], flow: CategoryType, category_id: CategoryId, view: CategoryView) -> list[Slice]:
    """Break one category of a cash-flow bucket down by subcategory.

    Parameters
    ----------
    entries : list[Entry]
        The entries in scope.
    flow : CategoryType
        The bucket the category is in.
    category_id : CategoryId
        The category to open.
    view : CategoryView
        Tells which subcategories the category has.

    Returns
    -------
    list[Slice]
        One slice for each subcategory that has entries, and one for the entries filed at the category itself.
        Empty when the category is unknown.
    """
    if not any(group.id == category_id for group in view.groups()):
        return []
    key_of = drill_key(category_id)
    slices = []
    for key, total in group_by((e for e in entries if e.flow == flow and key_of(e) is not None), key_of).items():
        assert key is not None
        if key[0] == "direct":
            slices.append(Slice(key, SliceKind.DIRECT, "", total, False,
                                Scope((InFlow(flow), InCategories(frozenset({("cat", category_id)}))))))
        else:
            slices.append(Slice(key, SliceKind.SUBCATEGORY, str(key[2]), total, False,
                                Scope((InFlow(flow), InCategories(frozenset({("sub", key[1])}))))))
    return slices


def top_categories(entries: list[Entry], flow: CategoryType, n: int, view: CategoryView) -> list[Slice]:
    """The categories of a cash-flow bucket that moved the most money.

    Parameters
    ----------
    entries : list[Entry]
        The entries in scope.
    flow : CategoryType
        The bucket to rank.
    n : int
        The most slices to return.
    view : CategoryView
        Names the categories.

    Returns
    -------
    list[Slice]
        The ``n`` slices of ``breakdown`` with the largest ``total.size``, largest first. Money that goes both ways
        in one category adds up: the ranking shows how much moved, not the net.
    """
    return sorted(breakdown(entries, flow, view), key=lambda s: s.total.size, reverse=True)[:n]


def flow_amount(flow: CategoryType, total: Total) -> Decimal:
    """How much a cash-flow bucket counts for, as a magnitude: the figure to compare with a budget or with last month.

    An expense is the money out, net of refunds, so a refund lowers it. Income is the money in, net of the same.
    Savings are counted by the money that moved either way, as the dashboard's chart does, because a saving is written
    as money out of one account or as money into another. Neither net can fall below zero.

    Parameters
    ----------
    flow : CategoryType
        The bucket the total belongs to.
    total : Total
        What its entries add up to.

    Returns
    -------
    Decimal
        Zero or more.
    """
    if flow is CategoryType.Expense:
        return max(Decimal(0), -total.amount)
    if flow is CategoryType.Income:
        return max(Decimal(0), total.amount)
    return total.size


@dataclass(frozen=True)
class Health:
    """How the entries in scope were categorized.

    Attributes
    ----------
    counts : dict[Origin, int]
        Entries by who filed them (the rules, a person or an import, nobody).
    unmatched : list[tuple[str, int]]
        The most common descriptions among the entries nobody filed, with their counts.
    """

    counts: dict[Origin, int]
    unmatched: list[tuple[str, int]]


def health(entries: list[Entry], top: int = 4) -> Health:
    """Count entries by who filed them and list the commonest descriptions nobody matched.

    Parameters
    ----------
    entries : list[Entry]
        The entries in scope.
    top : int
        How many unmatched descriptions to list.

    Returns
    -------
    Health
        The counts and the ``top`` commonest unmatched descriptions (trimmed), commonest first.
    """
    counts = {origin: 0 for origin in Origin}
    unmatched: Counter[str] = Counter()
    for entry in entries:
        counts[entry.origin] += 1
        if entry.origin is Origin.NONE:
            unmatched[entry.txn.description.strip()] += 1
    return Health(counts, unmatched.most_common(top))


def categorized_share(entries: list[Entry]) -> tuple[int, float]:
    """``(number of entries, percent of them that are filed under a category)``."""
    total = len(entries)
    filed = sum(1 for entry in entries if entry.is_categorized)
    return total, (100 * filed / total) if total else 0.0


__all__ = [
    "FlowTotals", "Health", "PeriodTotals", "Slice", "SliceKind", "breakdown", "categorized_share", "drill",
    "flow_amount", "flow_totals", "health", "period_totals", "top_categories",
]
