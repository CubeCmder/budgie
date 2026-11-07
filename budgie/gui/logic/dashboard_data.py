"""
budgie/gui/logic/dashboard_data.py

What the dashboard plots, without any Qt. The figures come from ``budgie.analysis.measures``; this module gives them the
shape of the cards: labels, floats for painting, the limit on the periods and wedges that stay readable, and the
filter keys a click on a wedge sends to the Transactions page. Colours are the page's business.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from budgie.analysis.aggregate import Period
from budgie.analysis.entries import CategoryView, Entry
from budgie.analysis.measures import Slice, SliceKind, breakdown, drill, period_totals, top_categories
from budgie.ledger.ids import CategoryId
from budgie.ledger.records.categories import CategoryType

#: Period modes of the cash-flow chart: key and label.
PERIOD_MODES = [(Period.DAY.value, "Daily"), (Period.WEEK.value, "Weekly"), (Period.MONTH.value, "Monthly")]

#: Hard cap on rendered periods so a daily view over years stays legible; the most recent win.
MAX_PERIODS = 60

#: A slice smaller than this (in currency units) counts as zero and is not drawn.
_NEGLIGIBLE = 0.005


def period_label(key: date, mode: str) -> str:
    """Axis label for a period start date."""
    return key.strftime("%b %Y") if mode == Period.MONTH else key.strftime("%b %d")


def periodize(entries: list[Entry], mode: str) -> list[tuple[str, tuple[float, float, float]]]:
    """The cash-flow chart: income, expenses and savings per period.

    Parameters
    ----------
    entries : list[Entry]
        The entries in scope.
    mode : {"daily", "weekly", "monthly"}
        The period length.

    Returns
    -------
    list[tuple[str, tuple[float, float, float]]]
        ``(label, (income, expenses, savings))`` per period, oldest first, as magnitudes, with no gaps between
        the first and the last period. Capped at the most recent ``MAX_PERIODS``.
    """
    periods = period_totals(entries, Period(mode))
    return [(period_label(p.start, mode), (float(p.income), float(p.expenses), float(p.savings)))
            for p in periods][-MAX_PERIODS:]


def period_end(start: date, mode: str) -> date:
    """The last day of the period that starts on ``start``.

    Parameters
    ----------
    start : date
        The first day of a period (see ``Period.start``).
    mode : {"daily", "weekly", "monthly"}
        The period length.

    Returns
    -------
    date
        The same day for a day, six days later for a week, the last day of the month for a month.
    """
    kind = Period(mode)
    if kind is Period.WEEK:
        return start + timedelta(days=6)
    if kind is Period.MONTH:
        return (start.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    return start


def period_bounds(entries: list[Entry], mode: str) -> list[tuple[date, date]]:
    """The first and last day of each period of the cash-flow chart.

    Parameters
    ----------
    entries : list[Entry]
        The entries in scope.
    mode : {"daily", "weekly", "monthly"}
        The period length.

    Returns
    -------
    list[tuple[date, date]]
        One ``(first day, last day)`` for each bar group ``periodize`` gives, in the same order (so the index of a
        clicked group finds its dates).
    """
    periods = period_totals(entries, Period(mode))
    return [(p.start, period_end(p.start, mode)) for p in periods][-MAX_PERIODS:]


def line_name(kind: SliceKind, name: str) -> str:
    """The text of a wedge or a ranked line for a kind of slice and the name of its category."""
    if kind is SliceKind.UNCATEGORIZED:
        return "Uncategorized"
    if kind is SliceKind.TYPE:
        return f"{name} (type-level)"
    if kind is SliceKind.DIRECT:
        return "Directly assigned"
    return name or "Unknown"


def _name(slice_: Slice) -> str:
    """The text of a wedge or a ranked line."""
    return line_name(slice_.kind, slice_.name)


def top_expense_lines(entries: list[Entry], n: int, view: CategoryView) -> list[tuple[str, float, frozenset]]:
    """The ranked expense categories with the filter keys a click on one sends to the Transactions tab.

    Parameters
    ----------
    entries : list[Entry]
        The entries in scope.
    n : int
        The most lines to return.
    view : CategoryView
        Names the categories.

    Returns
    -------
    list[tuple[str, float, frozenset]]
        ``(name, magnitude, filter keys)`` for the ``n`` largest, largest first; see ``top_expense_categories``.
    """
    return [(_name(s), float(s.total.size), frozenset({s.key}))
            for s in top_categories(entries, CategoryType.Expense, n, view)]


def top_expense_categories(entries: list[Entry], n: int, view: CategoryView) -> list[tuple[str, float]]:
    """Rank expense magnitudes rolled up to category granularity.

    Parameters
    ----------
    entries : list[Entry]
        The entries in scope.
    n : int
        The most lines to return.
    view : CategoryView
        Names the categories.

    Returns
    -------
    list[tuple[str, float]]
        ``(category name, total magnitude)`` for the ``n`` largest, largest first. A subcategory counts toward its
        category; entries with no category are one ``"Uncategorized"`` line; type-level ones are
        ``"Expense (type-level)"``.
    """
    return [(name, value) for name, value, _ in top_expense_lines(entries, n, view)]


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


def root_slices(entries: list[Entry], root_type: CategoryType, view: CategoryView) -> list[SliceData]:
    """Per-category wedges of one cash-flow type (plus uncategorized and type-level ones).

    Parameters
    ----------
    entries : list[Entry]
        The entries in scope.
    root_type : CategoryType
        Which bucket to break down (Expense by default on the page).
    view : CategoryView
        Names the categories and tells which have subcategories.

    Returns
    -------
    list[SliceData]
        One per category with a net that is not negligible, in no particular order (the page sorts).
    """
    wedges = []
    for s in breakdown(entries, root_type, view):
        value = abs(float(s.total.amount))
        if value >= _NEGLIGIBLE:
            wedges.append(SliceData(s.key, _name(s), value, s.total.count, s.has_children, frozenset({s.key})))
    return wedges


def drilled_slices(entries: list[Entry], root_type: CategoryType, category_id: CategoryId,
                   view: CategoryView) -> list[SliceData]:
    """Subcategory wedges of one category.

    Parameters
    ----------
    entries, root_type, view
        As for ``root_slices``.
    category_id : CategoryId
        The category drilled into.

    Returns
    -------
    list[SliceData]
        One per subcategory with a net that is not negligible, plus ``"Directly assigned"`` for transactions
        filed under the category itself. Empty when no entry of this type is filed under the category. The filter
        keys of a wedge are its own: a subcategory, or ``("direct", category_id)`` for the transactions filed at
        the category itself.
    """
    group = next((g for g in view.groups() if g.id == category_id), None)
    if group is None:
        return []
    tone_index = {sub_id: i for i, (sub_id, _) in enumerate(group.subs)}
    wedges = []
    for s in drill(entries, root_type, category_id, view):
        value = abs(float(s.total.amount))
        if value < _NEGLIGIBLE:
            continue
        if s.kind is SliceKind.DIRECT:
            wedges.append(SliceData(s.key, _name(s), value, s.total.count, False, frozenset({("direct", category_id)})))
        else:
            wedges.append(SliceData(s.key, _name(s), value, s.total.count, False, frozenset({("sub", s.key[1])}),
                                    tone_index.get(s.key[1], 0), len(group.subs)))  # type: ignore[index]
    return wedges


def fold_small(slices: list[SliceData], limit: int) -> list[SliceData]:
    """Sort wedges largest first and fold the smallest into one ``"Other (n)"`` wedge.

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
    "MAX_PERIODS", "PERIOD_MODES", "SliceData", "drilled_slices", "fold_small", "period_label", "periodize",
    "root_slices", "top_expense_categories",
]
