"""
budgie/analysis/goal_progress.py

How much of a goal is used up over a span, and whether it is on course.

A goal (``budgie.ledger.records.goals.GoalRecord``) is an amount. This module works out what is counted against it.

* **Cap or target.** The type of the category decides: an expense is capped, income and savings are targets, a transfer
  has no goal. A goal on a group is a cap on the group's expenses.
* **Two figures.** The household figure counts every entry. The viewed figure counts the entries that the person's
  filters let through (one person, one account), so the person can see whether they alone pass a goal. The amount
  of the goal is the household's in both cases. The standing is judged on the viewed figure.
* **The allowance.** A goal is a rate: an amount per week, month, quarter or year. A span turns it into dollars with
  ``Span.units`` (a quarter holds three months of a monthly goal, 12 days of March hold 12/31 of it). A goal above in the
  tree holds the goal to *its* dollars for the same span, so goals of different units compare in one currency, the span
  (a weekly $70 under a monthly $300 gets $280 in February, 4 weeks, and is held to $300 in March, 4.43 weeks). That
  is ``allowance``. Where no span is looked at (the editor of a category) ``typical_cap`` compares by the average length
  of a unit instead, and says "about".
* **The pace.** The share of the span that is over on the day that counts as today. A cap is at risk when the spending so
  far, carried over the whole span, would pass it. A target is at risk when it would fall short. A yearly goal is never
  at risk: one payment (the insurance) would "project" four times the cap.
* **The window.** A goal is followed over a calendar period, never a free range. Looking at a whole week, month, quarter or
  year, a goal of a shorter or equal unit is scaled to what is looked at, and a goal of a longer unit is followed over
  its own period (``goal_window``): in March a yearly goal reads "so far in 2026", counted to the end of March, or to
  today when March is not over. Nothing is ever scaled down to a part of a unit.

The entries passed in are cut by span here, so the caller gives them whatever their date. Nothing here knows a widget.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum
from typing import Optional

from budgie.analysis.aggregate import Period, Total, group_by
from budgie.analysis.compare import within
from budgie.analysis.entries import CategoryView, Entry
from budgie.analysis.measures import flow_amount
from budgie.analysis.span import Span
from budgie.ledger.goals import goal_order, limiting_goals
from budgie.ledger.ids import CategoryId, GoalId
from budgie.ledger.records.categories import CategoryLevel, CategoryType
from budgie.ledger.records.goals import GoalRecord, GoalUnit
from budgie.ledger.state import LedgerState

#: A projection from a few days of data is noise: one rent payment on the first day would "project" a year of rent. Below
#: this share of the span the standing is only ever ``ON_TRACK`` (or already over, or already reached).
MIN_ELAPSED = Decimal("0.25")


#: The days in a unit, on average over the years. Only for comparing goals of different units where no span is looked at.
_TYPICAL_DAYS = {GoalUnit.WEEK: Decimal(7), GoalUnit.MONTH: Decimal("30.4375"), GoalUnit.QUARTER: Decimal("91.3125"),
                 GoalUnit.YEAR: Decimal("365.25")}


#: How long a unit is, to say which is the longer. A day is the shortest.
_LENGTH = {Period.DAY: 0, Period.WEEK: 1, Period.MONTH: 2, Period.QUARTER: 3, Period.YEAR: 4}


class GoalKind(Enum):
    """What a goal asks for."""
    CAP = "cap"          # spend no more than the amount
    TARGET = "target"    # reach at least the amount


class Standing(Enum):
    """Where a goal stands."""
    ON_TRACK = "on track"
    AT_RISK = "at risk"      # a cap that the pace would pass, or a target that the pace would miss
    OVER = "over"            # a cap that is passed
    REACHED = "reached"      # a target that is met
    MISSED = "missed"        # a target not met when the span is over


@dataclass(frozen=True)
class GoalProgress:
    """A goal measured over a span.

    Attributes
    ----------
    goal : GoalRecord
        The goal.
    kind : GoalKind
        Whether it is a cap or a target.
    span : Span or None
        The span it was measured over; ``None`` for a goal with no unit (a total on a group), which counts every date.
    allowance : Decimal
        The dollars for this span (see ``allowance``): the goal scaled to the span, or less when a goal above lets less through.
    capped_by : GoalRecord or None
        The goal above that lowers the amount, when there is one.
    viewed : Decimal
        What the entries that pass the filters add up to (see ``measures.flow_amount``).
    household : Decimal
        What all the entries add up to. Never less than ``viewed``.
    elapsed : Decimal or None
        The share of the span that is over, from 0 to 1; ``None`` when there is no span.
    standing : Standing
        Judged on ``viewed``.
    through : date or None
        The last day that is counted, when the figures stop before the end of the span (a yearly goal looked at from a
        past month counts up to the end of that month); ``None`` when the whole span counts.
    """

    goal: GoalRecord
    kind: GoalKind
    span: Optional[Span]
    allowance: Decimal
    capped_by: Optional[GoalRecord]
    viewed: Decimal
    household: Decimal
    elapsed: Optional[Decimal]
    standing: Standing
    through: Optional[date] = None

    @property
    def remaining(self) -> Decimal:
        """What is left of the allowance for the viewed figure; negative once a cap is passed."""
        return self.allowance - self.viewed

    @property
    def used(self) -> Decimal:
        """The viewed figure as a share of the allowance (1 is all of it, 1.2 is a fifth over)."""
        return self.viewed / self.allowance

    @property
    def pace(self) -> Optional[Decimal]:
        """Where the viewed figure would stand if it grew evenly over the span: the marker on a bar. ``None`` with no span."""
        return None if self.elapsed is None else self.allowance * self.elapsed


def kind_of(cat_type: Optional[CategoryType]) -> Optional[GoalKind]:
    """Whether a goal on a category of this type is a cap or a target; ``None`` when the type takes no goal."""
    if cat_type is CategoryType.Expense:
        return GoalKind.CAP
    if cat_type in (CategoryType.Income, CategoryType.Savings):
        return GoalKind.TARGET
    return None


@dataclass(frozen=True)
class Allowance:
    """What a goal lets through over a span.

    Attributes
    ----------
    amount : Decimal
        The dollars for the span: the goal's own, or less when a goal above it lets less through.
    capped_by : GoalRecord or None
        The goal above that lowers the amount; ``None`` when the goal's own amount applies.
    """

    amount: Decimal
    capped_by: Optional[GoalRecord]


def _scaled(goal: GoalRecord, span: Span) -> Decimal:
    """The goal in dollars for a span; a goal with no unit (a total on a group) is the same for every span."""
    return goal.amount if goal.per is None else goal.amount * span.units(Period(goal.per.value))


def allowance(state: LedgerState, goal: GoalRecord, span: Span) -> Allowance:
    """What a goal lets through over a span, with the goals above it in the tree taken into account.

    Parameters
    ----------
    state : LedgerState
        The ledger, which holds the tree.
    goal : GoalRecord
        The goal.
    span : Span
        The span looked at. A goal with no unit ignores it.

    Returns
    -------
    Allowance
        The smaller of the goal's own dollars for the span and those of every goal above it, whatever their unit; the
        goal above that is smallest (the nearest on a tie) when it is below the goal's own.
    """
    own = _scaled(goal, span)
    limits = [(_scaled(limit, span), limit) for limit in limiting_goals(state, goal)]
    if not limits:
        return Allowance(own, None)
    tightest_amount, tightest = min(limits, key=lambda pair: pair[0])           # min keeps the first, the nearest
    return Allowance(tightest_amount, tightest) if tightest_amount < own else Allowance(own, None)


def typical_cap(state: LedgerState, goal: GoalRecord) -> Optional[tuple[GoalRecord, Decimal]]:
    """The goal above that holds a goal down, judged on the average length of a unit, for a note with no span.

    Parameters
    ----------
    state : LedgerState
        The ledger.
    goal : GoalRecord
        A goal on a category.

    Returns
    -------
    Optional[tuple[GoalRecord, Decimal]]
        The goal above that lets the least through, and what it lets through in the unit of ``goal``; ``None`` when
        the goal has no unit or no goal above is lower. A month is taken as 30.4375 days, so a monthly goal and a
        weekly one meet at 4.35 weeks: the figure is only close to what a given span lets through.
    """
    if goal.per is None:
        return None
    best: Optional[tuple[GoalRecord, Decimal]] = None
    for limit in limiting_goals(state, goal):
        assert limit.per is not None                  # a goal on a category always has a unit
        amount = limit.amount * _TYPICAL_DAYS[goal.per] / _TYPICAL_DAYS[limit.per]
        if best is None or amount < best[1]:
            best = (limit, amount)
    return best if best is not None and best[1] < goal.amount else None


def _subtree(state: LedgerState, category_id: CategoryId) -> frozenset[CategoryId]:
    """The category and every category below it."""
    children: dict[CategoryId, list[CategoryId]] = {}
    for record in state.categories.values():
        if record.parent_id is not None:
            children.setdefault(record.parent_id, []).append(record.id)
    found = {category_id}
    waiting = [category_id]
    while waiting:
        for child in children.get(waiting.pop(), ()):
            if child not in found:
                found.add(child)
                waiting.append(child)
    return frozenset(found)


def _standing(kind: GoalKind, allowance: Decimal, counted: Decimal, elapsed: Optional[Decimal],
              projectable: bool = True) -> Standing:
    """The standing of a figure against an allowance.

    ``elapsed`` is ``None`` when there is no span to judge a pace by; ``projectable`` is false for a goal whose spending
    comes in lumps (a yearly one), which is judged on what is counted and never on the pace.
    """
    over = counted > allowance
    if kind is GoalKind.CAP and over:
        return Standing.OVER
    if kind is GoalKind.TARGET and counted >= allowance:
        return Standing.REACHED
    if elapsed is None:
        return Standing.ON_TRACK
    if elapsed >= 1:
        return Standing.MISSED if kind is GoalKind.TARGET else Standing.ON_TRACK
    if projectable and elapsed >= MIN_ELAPSED:
        projected = counted / elapsed
        if (kind is GoalKind.CAP and projected > allowance) or (kind is GoalKind.TARGET and projected < allowance):
            return Standing.AT_RISK
    return Standing.ON_TRACK


def goal_window(goal: GoalRecord, span: Span) -> Optional[Span]:
    """The span a goal is followed over when ``span`` is looked at.

    Parameters
    ----------
    goal : GoalRecord
        The goal.
    span : Span
        What is looked at.

    Returns
    -------
    Optional[Span]
        ``span`` itself for a goal of a shorter or equal unit (scaled up to it) and for a goal with no unit. The calendar
        period of the goal's own unit that holds the last day of ``span`` for a goal of a longer unit (a yearly goal
        looked at from March is followed over the year; a week that ends in April holds the April of a monthly goal).
        ``None`` when ``span`` is a free range and not one whole calendar unit: a goal cannot be followed there.
    """
    if goal.per is None:
        return span
    if span.unit is None:
        return None
    unit = Period(goal.per.value)
    return span if _LENGTH[unit] <= _LENGTH[span.unit] else Span.of(unit, span.last)


def goal_progress(state: LedgerState, goal: GoalRecord, everything: Iterable[Entry], viewed: Iterable[Entry],
                  span: Span, as_of: date, view: Optional[CategoryView] = None,
                  through: Optional[date] = None) -> Optional[GoalProgress]:
    """Measure one goal over a span.

    Parameters
    ----------
    state : LedgerState
        The ledger the goal is in (it holds the tree that limits the goal).
    goal : GoalRecord
        The goal.
    everything : Iterable[Entry]
        Every entry of the ledger, whatever its date: the household.
    viewed : Iterable[Entry]
        The entries that the filters let through, whatever their date. Those that are not in ``everything`` are left out.
    span : Span
        The span to measure over. A goal with no unit ignores it.
    as_of : date
        The day that counts as today.
    view : CategoryView, optional
        The paths and types of the categories; made from ``state`` when left out.
    through : date, optional
        The last day to count; the entries after it are left out. Left out, the whole span counts.

    Returns
    -------
    Optional[GoalProgress]
        The progress, or ``None`` when the goal takes none: its category is gone, or is a transfer or has no type.
        A goal on a level-One category counts the whole bucket by cash flow, so the expenses that are not filed
        count toward a budget for all expenses, as they do in the dashboard.
    """
    view = view or CategoryView(state)
    if goal.category_id is not None:
        category = state.categories.get(goal.category_id)
        kind = kind_of(view.type_of(goal.category_id)) if category is not None else None
        if category is None or kind is None:
            return None
        flow = view.type_of(goal.category_id)
        assert flow is not None
        if category.level is CategoryLevel.One:
            def matches(entry: Entry) -> bool:
                return entry.flow is flow
        else:
            subtree = _subtree(state, goal.category_id)

            def matches(entry: Entry) -> bool:
                return entry.target is not None and entry.target.id in subtree
    else:
        kind, flow = GoalKind.CAP, CategoryType.Expense      # a group's goal caps what the group costs
        group_id = goal.group_id

        def matches(entry: Entry) -> bool:
            return entry.flow is CategoryType.Expense and any(g.id == group_id for g in entry.groups)

    counted_to = span if through is None else span.cut(through)     # None: the days counted have not begun

    def figure(entries: Iterable[Entry]) -> Decimal:
        picked = [entry for entry in entries if matches(entry)]
        if goal.per is not None:
            picked = within(picked, counted_to) if counted_to is not None else []
        totals = group_by(picked, lambda entry: flow)
        return flow_amount(flow, totals.get(flow, Total()))

    allowed = allowance(state, goal, span)
    amount = allowed.amount
    elapsed: Optional[Decimal] = None
    counted_span: Optional[Span] = None
    if goal.per is not None:
        counted_span = span
        elapsed = Decimal(span.elapsed_days(as_of)) / Decimal(span.days)
    pool = list(everything)
    known = {entry.id for entry in pool}
    household = figure(pool)
    mine = figure(entry for entry in viewed if entry.id in known)      # so it can never pass the household's
    return GoalProgress(goal, kind, counted_span, amount, allowed.capped_by, mine, household, elapsed,
                        _standing(kind, amount, mine, elapsed, goal.per is not GoalUnit.YEAR), through)


def goals_progress(state: LedgerState, everything: Iterable[Entry], viewed: Iterable[Entry], span: Span,
                   as_of: date) -> list[GoalProgress]:
    """Measure every goal of the ledger that takes a measure (see ``goal_progress``).

    Returns
    -------
    list[GoalProgress]
        Goals on categories first, by the path of the category and then by unit (``goal_order``); goals on groups
        after, by the name of the group.
    """
    pool, seen = list(everything), list(viewed)
    view = CategoryView(state)
    found = [p for goal in state.goals.values() if (p := goal_progress(state, goal, pool, seen, span, as_of, view))]

    def order(p: GoalProgress) -> tuple[int, str, tuple[int, str]]:
        goal = p.goal
        if goal.category_id is not None:
            return 0, " > ".join(view.path(goal.category_id)).lower(), goal_order(goal)
        group = state.groups.get(goal.group_id) if goal.group_id is not None else None
        return 1, group.name.lower() if group else "", goal_order(goal)

    return sorted(found, key=order)


@dataclass(frozen=True)
class BudgetNode:
    """A budget and the budgets inside it.

    Attributes
    ----------
    progress : GoalProgress
        The cap, measured over the span.
    children : tuple[BudgetNode, ...]
        The caps whose nearest goal above is this one, by the path of their category. A cap may skip a level: a goal on
        Coffee with none on Food hangs directly under a goal on all expenses.
    """

    progress: GoalProgress
    children: tuple["BudgetNode", ...] = ()


def budget_tree(state: LedgerState, everything: Iterable[Entry], viewed: Iterable[Entry], span: Span,
                as_of: date) -> list[BudgetNode]:
    """Measure the caps of the ledger as a tree, each below the nearest goal that holds it down.

    A budget for Food holds Groceries and Coffee to at most its amount, so their goals are budgets inside it; a goal on
    a category with no goal above it starts a tree. Targets (income, savings) and goals on groups are not budgets.
    Every goal is measured as ``goal_progress`` measures it, so the allowance of a goal below is scaled to its window and
    already lowered by the goals above. The window is ``goal_window``: the span for a goal of a shorter or equal unit, the
    goal's own calendar period for a longer one, counted only up to the end of the span (or today).

    Parameters
    ----------
    state : LedgerState
        The ledger.
    everything, viewed : Iterable[Entry]
        The household and the entries that the filters let through, whatever their date (see ``goal_progress``).
    span : Span
        What is looked at.
    as_of : date
        The day that counts as today.

    Returns
    -------
    list[BudgetNode]
        The goals with no goal above, by the path of their category (``goals_progress`` order), each with the goals
        below it in the same order. Empty when ``span`` is a free range, as no goal is followed there.
    """
    pool, seen = list(everything), list(viewed)
    view = CategoryView(state)
    measured: dict[GoalId, GoalProgress] = {}
    for goal in state.goals.values():
        window = goal_window(goal, span) if goal.category_id is not None else None
        if window is None:
            continue
        if window == span:
            p = goal_progress(state, goal, pool, seen, span, as_of, view)
        else:                                                  # a longer goal stands where the span ends, or today
            through = min(as_of, span.last)
            p = goal_progress(state, goal, pool, seen, window, through, view, through)
        if p and p.kind is GoalKind.CAP:
            measured[goal.id] = p

    below: dict[Optional[GoalId], list[GoalProgress]] = {}
    for p in measured.values():
        parent = next((above.id for above in limiting_goals(state, p.goal) if above.id in measured), None)
        below.setdefault(parent, []).append(p)

    def order(p: GoalProgress) -> tuple[str, tuple[int, str]]:
        assert p.goal.category_id is not None                   # chosen above
        return " > ".join(view.path(p.goal.category_id)).lower(), goal_order(p.goal)

    def build(parent: Optional[GoalId]) -> list[BudgetNode]:
        return [BudgetNode(p, tuple(build(p.goal.id))) for p in sorted(below.get(parent, ()), key=order)]

    return build(None)


__all__ = ["Allowance", "BudgetNode", "GoalKind", "GoalProgress", "MIN_ELAPSED", "Standing", "allowance",
           "budget_tree", "goal_progress", "goal_window", "goals_progress", "kind_of", "typical_cap"]
