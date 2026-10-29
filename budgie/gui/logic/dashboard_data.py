"""
budgie/gui/logic/dashboard_data.py

The numbers behind the dashboard, without any Qt: cash-flow buckets and totals, periods for the bar
chart, the ranked expense categories, the categorization-health counts and the slices of the
category-breakdown pie. Colours are the page's business; this module only decides what is plotted.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Optional

from budgie.analysis.entries import CategoryView, Entry
from budgie.ledger.ids import CategoryId
from budgie.ledger.records.categories import CategoryLevel, CategoryType

#: Period modes of the cash-flow chart: key and label.
PERIOD_MODES = [("daily", "Daily"), ("weekly", "Weekly"), ("monthly", "Monthly")]

#: Hard cap on rendered periods so a daily view over years stays legible; the most recent win.
MAX_PERIODS = 60

#: A slice smaller than this (in currency units) counts as zero and is not drawn.
_NEGLIGIBLE = 0.005


def flow_bucket(row: Entry) -> CategoryType:
    """The cash-flow bucket of a transaction.

    Categorized transactions use the type of their category; uncategorized ones use the engine's
    sign rule (zero or more is Income, less is Expense).
    """
    if row.cat_type is not None:
        return row.cat_type
    return CategoryType.Income if row.txn.amount >= 0 else CategoryType.Expense


@dataclass
class FlowTotals:
    """Signed sums and transaction counts per cash-flow bucket."""

    sums: dict[CategoryType, float] = field(default_factory=lambda: {t: 0.0 for t in CategoryType})
    counts: dict[CategoryType, int] = field(default_factory=lambda: {t: 0 for t in CategoryType})

    @property
    def net(self) -> float:
        """Cash flow net of income and expenses (savings and transfers excluded)."""
        return self.sums[CategoryType.Income] + self.sums[CategoryType.Expense]


def flow_totals(rows: list[Entry]) -> FlowTotals:
    """Aggregate rows into per-bucket signed sums and counts."""
    totals = FlowTotals()
    for row in rows:
        bucket = flow_bucket(row)
        totals.sums[bucket] += float(row.txn.amount)
        totals.counts[bucket] += 1
    return totals


# ── Periodization ──────────────────────────────────────────────────────────────

def period_key(when: datetime, mode: str) -> date:
    """Normalize a datetime to its period start date for ``mode`` (weeks start on Monday)."""
    d = when.date()
    if mode == "weekly":
        return d - timedelta(days=d.weekday())
    if mode == "monthly":
        return d.replace(day=1)
    return d


def next_period(key: date, mode: str) -> date:
    """The period start immediately following ``key``."""
    if mode == "weekly":
        return key + timedelta(days=7)
    if mode == "monthly":
        year, month = divmod(key.month, 12)
        return date(key.year + year, month + 1, 1)
    return key + timedelta(days=1)


def period_label(key: date, mode: str) -> str:
    """Axis label for a period start date."""
    return key.strftime("%b %Y") if mode == "monthly" else key.strftime("%b %d")


def periodize(rows: list[Entry], mode: str) -> list[tuple[str, tuple[float, float, float]]]:
    """Bucket rows into contiguous periods of (income, expenses, savings).

    Parameters
    ----------
    rows : list[Entry]
        Filtered transaction rows.
    mode : {"daily", "weekly", "monthly"}
        The period length.

    Returns
    -------
    list[tuple[str, tuple[float, float, float]]]
        ``(label, (income, expenses, savings))`` per period, oldest first, as magnitudes. Periods
        between the first and last transaction that have none are included with zeros, so the time
        axis stays continuous. Capped at the most recent ``MAX_PERIODS``. Transfers are not plotted.
    """
    if not rows:
        return []
    sums: dict[date, list[float]] = {}
    for row in rows:
        entry = sums.setdefault(period_key(row.txn.date, mode), [0.0, 0.0, 0.0])
        bucket = flow_bucket(row)
        if bucket == CategoryType.Income:
            entry[0] += abs(float(row.txn.amount))
        elif bucket == CategoryType.Expense:
            entry[1] += abs(float(row.txn.amount))
        elif bucket == CategoryType.Savings:
            entry[2] += abs(float(row.txn.amount))

    periods: list[tuple[str, tuple[float, float, float]]] = []
    key = min(sums)
    last = max(sums)
    while key <= last:
        income, expenses, savings = sums.get(key, [0.0, 0.0, 0.0])
        periods.append((period_label(key, mode), (income, expenses, savings)))
        key = next_period(key, mode)
    return periods[-MAX_PERIODS:]


# ── Lists and meters ───────────────────────────────────────────────────────────

def top_expense_categories(rows: list[Entry], n: int) -> list[tuple[str, float]]:
    """Rank expense magnitudes rolled up to category granularity.

    Returns
    -------
    list[tuple[str, float]]
        ``(category name, total magnitude)`` for the ``n`` largest, largest first. A subcategory
        counts toward its category; transactions with no category are one ``"Uncategorized"`` entry;
        type-level ones are ``"Expense (type-level)"``.
    """
    sums: dict[str, float] = {}
    for row in rows:
        if flow_bucket(row) != CategoryType.Expense:
            continue
        target = row.target
        if target is None:
            name = "Uncategorized"
        elif target.level == CategoryLevel.Three:
            name = row.path[-2] if len(row.path) >= 2 else target.name
        elif target.level == CategoryLevel.Two:
            name = target.name
        else:
            name = f"{target.name} (type-level)"
        sums[name] = sums.get(name, 0.0) + abs(float(row.txn.amount))
    return sorted(sums.items(), key=lambda kv: kv[1], reverse=True)[:n]


@dataclass(frozen=True)
class Health:
    """How the transactions in scope were categorized.

    Attributes
    ----------
    counts : dict[str, int]
        Transactions per source class: ``"auto"``, ``"manual"`` (hand-made and imported) and ``"uncat"``.
    unmatched : list[tuple[str, int]]
        The most common descriptions among the uncategorized, with their counts.
    """

    counts: dict[str, int]
    unmatched: list[tuple[str, int]]


def health(rows: list[Entry], top: int = 4) -> Health:
    """Count rows by how they were categorized and list the commonest unmatched descriptions."""
    counts = {"auto": 0, "manual": 0, "uncat": 0}
    unmatched: Counter[str] = Counter()
    for row in rows:
        if row.categorization is None:
            counts["uncat"] += 1
            unmatched[row.txn.description.strip()] += 1
        elif row.categorization.source.is_manual:
            counts["manual"] += 1
        else:
            counts["auto"] += 1
    return Health(counts, unmatched.most_common(top))


def categorized_share(rows: list[Entry]) -> tuple[int, float]:
    """``(number of rows, percent of them that are categorized)``."""
    total = len(rows)
    categorized = sum(1 for r in rows if r.is_categorized)
    return total, (100 * categorized / total) if total else 0.0


# ── Category breakdown pie ─────────────────────────────────────────────────────

@dataclass(frozen=True)
class SliceData:
    """One wedge of the breakdown pie, before colours.

    Attributes
    ----------
    key : object
        Identity: ``"uncat"``, ``("cat", id)``, ``("type", name)``, ``("sub", id, name)``,
        ``("direct", id)`` or ``"other"``.
    label : str
        Legend text.
    value : float
        Magnitude plotted.
    count : int
        Transactions behind the wedge.
    drillable : bool
        Whether a click drills into the category's subcategories (else it opens the Transactions page).
    filter_keys : frozenset
        Transactions-page category-filter keys for the wedge.
    tone_index, tone_count : int
        For subcategory wedges, the position among the siblings and their number (the page spreads a
        colour's lightness across them).
    """

    key: object
    label: str
    value: float
    count: int
    drillable: bool
    filter_keys: frozenset
    tone_index: int = 0
    tone_count: int = 1


def root_slices(rows: list[Entry], root_type: CategoryType, view: CategoryView) -> list[SliceData]:
    """Per-category slices of one cash-flow type (plus uncategorized and type-level buckets).

    Parameters
    ----------
    rows : list[Entry]
        Filtered rows.
    root_type : CategoryType
        Which bucket to break down (Expense by default on the page).
    view : CategoryView
        Resolves category names and their subcategories.

    Returns
    -------
    list[SliceData]
        One per category with a non-zero net, in no particular order (the page sorts).
    """
    sums: dict[object, list] = {}
    names: dict[CategoryId, str] = {}
    for row in (r for r in rows if flow_bucket(r) == root_type):
        key = row.category_key
        if row.target is not None and isinstance(key, tuple) and key[0] == "cat":
            names[key[1]] = view.path(key[1])[-1] if view.path(key[1]) else "Unknown"
        entry = sums.setdefault(key, [Decimal(0), 0])
        entry[0] += row.txn.amount
        entry[1] += 1

    has_subs = {g.id for g in view.groups() if g.subs}
    slices: list[SliceData] = []
    for key, (signed, count) in sums.items():
        value = abs(float(signed))
        if value < _NEGLIGIBLE:         # "non-zero categories" per the spec
            continue
        if key == "uncat":
            slices.append(SliceData(key, "Uncategorized", value, count, False, frozenset({key})))
        elif key[0] == "type":
            slices.append(SliceData(key, f"{key[1]} (type-level)", value, count, False, frozenset({key})))
        else:
            slices.append(SliceData(key, names.get(key[1], "Unknown"), value, count, key[1] in has_subs, frozenset({key})))
    return slices


def drilled_slices(rows: list[Entry], root_type: CategoryType, category_id: CategoryId,
                   view: CategoryView) -> list[SliceData]:
    """Subcategory slices of one category.

    Parameters
    ----------
    rows, root_type, view
        As for ``root_slices``.
    category_id : CategoryId
        The category drilled into.

    Returns
    -------
    list[SliceData]
        One per subcategory with a non-zero net, plus ``"Directly assigned"`` for transactions filed
        under the category itself. Empty when no row of this type is filed under the category.
    """
    group = next((g for g in view.groups() if g.id == category_id), None)
    if group is None:
        return []
    tone_index = {sub_id: i for i, (sub_id, _) in enumerate(group.subs)}
    n = len(group.subs)
    view_keys = frozenset({("cat", category_id)})

    sums: dict[object, list] = {}
    for row in (r for r in rows if flow_bucket(r) == root_type):
        target = row.target
        if target is None:
            continue
        if target.level == CategoryLevel.Three and target.parent_id == category_id:
            key: object = ("sub", target.id, target.name)
        elif target.level == CategoryLevel.Two and target.id == category_id:
            key = ("direct", category_id)
        else:
            continue
        entry = sums.setdefault(key, [Decimal(0), 0])
        entry[0] += row.txn.amount
        entry[1] += 1

    slices: list[SliceData] = []
    for key, (signed, count) in sums.items():
        value = abs(float(signed))
        if value < _NEGLIGIBLE:
            continue
        if key[0] == "direct":
            slices.append(SliceData(key, "Directly assigned", value, count, False, view_keys))
        else:
            slices.append(SliceData(key, key[2], value, count, False, view_keys, tone_index.get(key[1], 0), n))
    return slices


def fold_small(slices: list[SliceData], limit: int) -> list[SliceData]:
    """Sort slices largest first and fold the smallest into one ``"Other (n)"`` wedge.

    Parameters
    ----------
    slices : list[SliceData]
        The wedges.
    limit : int
        The most wedges to keep, the folded one included.

    Returns
    -------
    list[SliceData]
        Largest first; when there are more than ``limit``, the ``limit - 1`` largest and one
        ``"other"`` wedge holding the rest (their values, counts and filter keys added up).
    """
    ordered = sorted(slices, key=lambda s: s.value, reverse=True)
    if len(ordered) <= limit:
        return ordered
    keep, rest = ordered[: limit - 1], ordered[limit - 1:]
    other = SliceData(
        "other", f"Other ({len(rest)})", sum(s.value for s in rest), sum(s.count for s in rest), False,
        frozenset().union(*(s.filter_keys for s in rest)),
    )
    return keep + [other]


__all__ = [
    "FlowTotals", "Health", "MAX_PERIODS", "PERIOD_MODES", "SliceData", "categorized_share", "drilled_slices",
    "flow_bucket", "flow_totals", "fold_small", "health", "next_period", "period_key", "period_label",
    "periodize", "root_slices", "top_expense_categories",
]
