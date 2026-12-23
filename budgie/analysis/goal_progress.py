"""
budgie/analysis/goal_progress.py

How much of a goal is used up over a span, and whether it is on course.

A goal (``budgie.ledger.records.goals``: a ``CategoryGoalRecord`` or a ``GroupGoalRecord``) is an amount. This module works out what is counted against it.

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
* **The periods.** Over a free range (and, when asked, over a calendar period that is longer than the goal's unit) a goal is
  not scaled: ``goal_periods`` counts the whole periods of its own unit that lie in the range, are over and hold a day of
  the data, and says for each whether the goal was kept, so "9 of 10 months within budget". A range is never cut into a
  part of a unit, except where the data itself begins or ends (a first month that starts on its second day counts).
* **The window.** A goal is followed over a calendar period, never a free range. Looking at a whole week, month, quarter or
  year, a goal of a shorter or equal unit is scaled to what is looked at, and a goal of a longer unit is followed over
  its own period (``goal_window``): in March a yearly goal reads "so far in 2026", counted to the end of March, or to
  today when March is not over. Nothing is ever scaled down to a part of a unit.

The entries passed in are cut by span here, so the caller gives them whatever their date. Nothing here knows a widget.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum
from typing import Optional, Union

from budgie.analysis.aggregate import Period, Total, by_period, group_by
from budgie.analysis.compare import within
from budgie.analysis.entries import CategoryView, Entry
from budgie.analysis.measures import flow_amount
from budgie.analysis.span import Span
from budgie.ledger.goals import limiting_goals, unit_rank
from budgie.ledger.ids import CategoryGoalId, CategoryId
from budgie.ledger.records.categories import CategoryType
from budgie.ledger.records.goals import AnyGoal, CategoryGoalRecord, GoalUnit, GroupGoalRecord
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
    goal : AnyGoal
        The goal.
    kind : GoalKind
        Whether it is a cap or a target.
    span : Span or None
        The span it was measured over; ``None`` for a goal with no unit (a total on a group), which counts every date.
    allowance : Decimal
        The dollars for this span (see ``allowance``): the goal scaled to the span, or less when a goal above lets less through.
    capped_by : CategoryGoalRecord or None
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

    goal: AnyGoal
    kind: GoalKind
    span: Optional[Span]
    allowance: Decimal
    capped_by: Optional[CategoryGoalRecord]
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
    capped_by : CategoryGoalRecord or None
        The goal above that lowers the amount; ``None`` when the goal's own amount applies.
    """

    amount: Decimal
    capped_by: Optional[CategoryGoalRecord]


def _scaled(goal: AnyGoal, span: Span) -> Decimal:
    """The goal in dollars for a span; a goal with no unit (a total on a group) is the same for every span."""
    return goal.amount if goal.per is None else goal.amount * span.units(Period(goal.per.value))


def allowance(state: LedgerState, goal: AnyGoal, span: Span) -> Allowance:
    """What a goal lets through over a span, with the goals above it in the tree taken into account.

    Parameters
    ----------
    state : LedgerState
        The ledger, which holds the tree.
    goal : AnyGoal
        The goal. One on a group has no goal above it.
    span : Span
        The span looked at. A goal with no unit ignores it.

    Returns
    -------
    Allowance
        The smaller of the goal's own dollars for the span and those of every goal above it, whatever their unit; the
        goal above that is smallest (the nearest on a tie) when it is below the goal's own.
    """
    own = _scaled(goal, span)
    above = limiting_goals(state, goal) if isinstance(goal, CategoryGoalRecord) else ()
    limits = [(_scaled(limit, span), limit) for limit in above]
    if not limits:
        return Allowance(own, None)
    tightest_amount, tightest = min(limits, key=lambda pair: pair[0])           # min keeps the first, the nearest
    return Allowance(tightest_amount, tightest) if tightest_amount < own else Allowance(own, None)


def typical_cap(state: LedgerState, goal: CategoryGoalRecord) -> Optional[tuple[CategoryGoalRecord, Decimal]]:
    """The goal above that holds a goal down, judged on the average length of a unit, for a note with no span.

    Parameters
    ----------
    state : LedgerState
        The ledger.
    goal : CategoryGoalRecord
        A goal on a category.

    Returns
    -------
    Optional[tuple[CategoryGoalRecord, Decimal]]
        The goal above that lets the least through, and what it lets through in the unit of ``goal``; ``None`` when
        no goal above is lower. A month is taken as 30.4375 days, so a monthly goal and a
        weekly one meet at 4.35 weeks: the figure is only close to what a given span lets through.
    """
    best: Optional[tuple[CategoryGoalRecord, Decimal]] = None
    for limit in limiting_goals(state, goal):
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


def goal_window(goal: AnyGoal, span: Span) -> Optional[Span]:
    """The span a goal is followed over when ``span`` is looked at.

    Parameters
    ----------
    goal : AnyGoal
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


def _matcher(state: LedgerState, goal: AnyGoal, view: CategoryView
             ) -> Optional[tuple[GoalKind, CategoryType, Callable[[Entry], bool]]]:
    """What a goal counts: whether it is a cap or a target, the cash-flow bucket it is measured in, and which entries count.

    Returns
    -------
    Optional[tuple[GoalKind, CategoryType, Callable[[Entry], bool]]]
        ``None`` when the goal takes no measure: its category is gone, or is a transfer or has no type. A goal on a
        level-One category counts the whole bucket by cash flow, so the expenses that are not filed count toward a budget
        for all expenses, as they do in the dashboard; a goal on a group caps what the group costs.
    """
    if isinstance(goal, GroupGoalRecord):
        group_id = goal.group_id

        def in_group(entry: Entry) -> bool:
            return entry.flow is CategoryType.Expense and any(g.id == group_id for g in entry.groups)

        return GoalKind.CAP, CategoryType.Expense, in_group
    category = state.categories.get(goal.category_id)
    kind = kind_of(view.type_of(goal.category_id)) if category is not None else None
    if category is None or kind is None:
        return None
    flow = view.type_of(goal.category_id)
    assert flow is not None
    if category.parent_id is None:
        return kind, flow, lambda entry: entry.flow is flow
    subtree = _subtree(state, goal.category_id)
    return kind, flow, lambda entry: entry.target is not None and entry.target.id in subtree


def goal_progress(state: LedgerState, goal: AnyGoal, everything: Iterable[Entry], viewed: Iterable[Entry],
                  span: Span, as_of: date, view: Optional[CategoryView] = None,
                  through: Optional[date] = None) -> Optional[GoalProgress]:
    """Measure one goal over a span.

    Parameters
    ----------
    state : LedgerState
        The ledger the goal is in (it holds the tree that limits the goal).
    goal : AnyGoal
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
    found = _matcher(state, goal, view)
    if found is None:
        return None
    kind, flow, matches = found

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
        Goals on categories first, by the path of the category and then by unit (``unit_rank``); goals on groups
        after, by the name of the group.
    """
    pool, seen = list(everything), list(viewed)
    view = CategoryView(state)
    goals: list[AnyGoal] = [*state.category_goals.values(), *state.group_goals.values()]
    found = [p for goal in goals if (p := goal_progress(state, goal, pool, seen, span, as_of, view))]

    def order(p: GoalProgress) -> tuple[int, str, int]:
        goal = p.goal
        if isinstance(goal, CategoryGoalRecord):
            return 0, " > ".join(view.path(goal.category_id)).lower(), unit_rank(goal.per)
        group = state.groups.get(goal.group_id)
        return 1, group.name.lower() if group else "", unit_rank(goal.per)

    return sorted(found, key=order)


@dataclass(frozen=True)
class PeriodResult:
    """One whole period of a goal's unit and whether the goal was kept in it.

    Attributes
    ----------
    span : Span
        The period (one calendar unit).
    allowance : Decimal
        The dollars of the goal for the period (see ``allowance``).
    counted : Decimal
        What the filtered entries add up to in the period.
    met : bool
        A cap is met when ``counted`` is not above the allowance, a target when it reaches it.
    """

    span: Span
    allowance: Decimal
    counted: Decimal
    met: bool


@dataclass(frozen=True)
class GoalPeriods:
    """A goal counted by the whole periods of its own unit that a range holds, not scaled to the range.

    Attributes
    ----------
    goal : AnyGoal
        The goal.
    kind : GoalKind
        Whether it is a cap or a target.
    periods : tuple[PeriodResult, ...]
        The periods that count, oldest first: whole, over, and holding a day of the data.
    """

    goal: AnyGoal
    kind: GoalKind
    periods: tuple[PeriodResult, ...]

    @property
    def met(self) -> int:
        """In how many periods the goal was kept."""
        return sum(1 for result in self.periods if result.met)


def _periods_of(goal: AnyGoal, span: Span, as_of: date, data_span: Optional[tuple[date, date]]) -> list[Span]:
    """The periods of the goal's unit that count in ``span``: whole, over by ``as_of`` and holding a day of the data.

    A range that stops where the data does (the "All" chip) does not cut a period at that end: the first month of the
    data counts although the data starts on its second day. A range the person chose is never stretched.
    """
    if goal.per is None or data_span is None:
        return []
    first, last = data_span
    return [period for period in span.whole(Period(goal.per.value), span.first == first, span.last == last)
            if period.last < as_of and period.first <= last and first <= period.last]


def goal_periods(state: LedgerState, goal: AnyGoal, viewed: Iterable[Entry], span: Span, as_of: date,
                 data_span: Optional[tuple[date, date]], view: Optional[CategoryView] = None) -> Optional[GoalPeriods]:
    """Count the whole periods in which a goal was kept.

    A period counts only when it lies inside ``span``, is over (its last day is before ``as_of``) and holds a day of the
    data, so a month before the first import or after the last transaction is never "kept". A period that the data only
    begins or ends in counts: the figures are of what the data holds.

    Parameters
    ----------
    state : LedgerState
        The ledger the goal is in.
    goal : AnyGoal
        The goal.
    viewed : Iterable[Entry]
        The entries that the filters let through, whatever their date.
    span : Span
        The range looked at, a calendar period or a free range.
    as_of : date
        The day that counts as today.
    data_span : tuple[date, date], optional
        The first and the last day of the data; ``None`` when there is none.
    view : CategoryView, optional
        The paths and types of the categories; made from ``state`` when left out.

    Returns
    -------
    Optional[GoalPeriods]
        ``None`` when the goal takes no measure or has no unit; otherwise the periods, which may be none.
    """
    view = view or CategoryView(state)
    found = _matcher(state, goal, view)
    if found is None or goal.per is None:
        return None
    kind, flow, matches = found
    unit = Period(goal.per.value)
    totals = group_by([entry for entry in viewed if matches(entry)], by_period(unit))
    results = []
    for period in _periods_of(goal, span, as_of, data_span):
        counted = flow_amount(flow, totals.get(period.first, Total()))
        allowed = allowance(state, goal, period).amount
        met = counted <= allowed if kind is GoalKind.CAP else counted >= allowed
        results.append(PeriodResult(period, allowed, counted, met))
    return GoalPeriods(goal, kind, tuple(results))


@dataclass(frozen=True)
class BudgetNode:
    """A budget and the budgets inside it.

    Attributes
    ----------
    progress : GoalProgress or None
        The cap, measured over a period as a total; ``None`` for a budget counted by periods.
    children : tuple[BudgetNode, ...]
        The caps whose nearest goal above is this one, by the path of their category. A cap may skip a level: a goal on
        Coffee with none on Food hangs directly under a goal on all expenses.
    periods : GoalPeriods or None
        The cap counted by whole periods; ``None`` for a budget measured as a total. One of the two is set.
    """

    progress: Optional[GoalProgress]
    children: tuple["BudgetNode", ...] = ()
    periods: Optional[GoalPeriods] = None

    @property
    def goal(self) -> CategoryGoalRecord:
        """The goal of the budget: a cap on a category (the tree holds no other)."""
        measured = self.progress or self.periods
        assert measured is not None
        assert isinstance(measured.goal, CategoryGoalRecord)
        return measured.goal


def _by_periods(goal: AnyGoal, span: Span, by_periods: bool) -> bool:
    """Whether a goal is counted by the periods it holds, and not as a total over a window.

    A free range holds no calendar period to follow a total over, so every goal is counted by periods there. In a
    calendar period only a goal of a shorter unit can be, and only when asked.
    """
    if goal.per is None:
        return False
    if span.unit is None:
        return True
    return by_periods and _LENGTH[Period(goal.per.value)] < _LENGTH[span.unit]


def budget_tree(state: LedgerState, everything: Iterable[Entry], viewed: Iterable[Entry], span: Span, as_of: date,
                data_span: Optional[tuple[date, date]] = None, by_periods: bool = False) -> list[BudgetNode]:
    """Measure the caps of the ledger as a tree, each below the nearest goal that holds it down.

    A budget for Food holds Groceries and Coffee to at most its amount, so their goals are budgets inside it; a goal on
    a category with no goal above it starts a tree. Targets (income, savings) and goals on groups are not budgets.
    A goal is measured as a total as ``goal_progress`` measures it, so the allowance of a goal below is scaled to its
    window and already lowered by the goals above. The window is ``goal_window``: the span for a goal of a shorter or
    equal unit, the goal's own calendar period for a longer one, counted only up to the end of the span (or today). A goal
    counted by periods (see ``goal_periods``) is a node with ``periods`` and no ``progress``; a goal that has no period to
    count is left out (``unfollowed`` lists them).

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
    data_span : tuple[date, date], optional
        The first and the last day of the data, for the periods that count.
    by_periods : bool
        Count the goals of a unit shorter than the span by periods too, and not as a total scaled up to the span. A free
        range counts every goal by periods whatever this says.

    Returns
    -------
    list[BudgetNode]
        The goals with no goal above, by the path of their category (``goals_progress`` order), each with the goals
        below it in the same order.
    """
    pool, seen = list(everything), list(viewed)
    view = CategoryView(state)
    measured: dict[CategoryGoalId, Union[GoalProgress, GoalPeriods]] = {}
    for goal in state.category_goals.values():
        found: Union[GoalProgress, GoalPeriods, None]
        if _by_periods(goal, span, by_periods):
            found = goal_periods(state, goal, seen, span, as_of, data_span, view)
            if found is not None and not found.periods:
                continue
        elif (window := goal_window(goal, span)) is None:
            continue
        elif window == span:
            found = goal_progress(state, goal, pool, seen, span, as_of, view)
        else:                                                  # a longer goal stands where the span ends, or today
            through = min(as_of, span.last)
            found = goal_progress(state, goal, pool, seen, window, through, view, through)
        if found and found.kind is GoalKind.CAP:
            measured[goal.id] = found

    below: dict[Optional[CategoryGoalId], list[Union[GoalProgress, GoalPeriods]]] = {}
    for p in measured.values():
        assert isinstance(p.goal, CategoryGoalRecord)           # only the category goals were measured above
        parent = next((above.id for above in limiting_goals(state, p.goal) if above.id in measured), None)
        below.setdefault(parent, []).append(p)

    def order(p: Union[GoalProgress, GoalPeriods]) -> str:
        assert isinstance(p.goal, CategoryGoalRecord)           # chosen above
        return " > ".join(view.path(p.goal.category_id)).lower()   # a category has one goal: the path decides

    def build(parent: Optional[CategoryGoalId]) -> list[BudgetNode]:
        nodes = []
        for p in sorted(below.get(parent, ()), key=order):
            inside = tuple(build(p.goal.id))
            nodes.append(BudgetNode(p, inside) if isinstance(p, GoalProgress) else BudgetNode(None, inside, p))
        return nodes

    return build(None)


def unfollowed(state: LedgerState, span: Span, as_of: date, data_span: Optional[tuple[date, date]],
               by_periods: bool = False) -> list[CategoryGoalRecord]:
    """The caps that ``budget_tree`` leaves out because no period of their unit counts in the range.

    Parameters
    ----------
    state : LedgerState
        The ledger.
    span, as_of, data_span, by_periods
        As for ``budget_tree``.

    Returns
    -------
    list[CategoryGoalRecord]
        The goals on expense categories counted by periods that have none, from the shortest unit to the longest, then by
        the path of their category.
    """
    view = CategoryView(state)
    left = [goal for goal in state.category_goals.values()
            if goal.category_id in state.categories
            and kind_of(view.type_of(goal.category_id)) is GoalKind.CAP and _by_periods(goal, span, by_periods)
            and not _periods_of(goal, span, as_of, data_span)]

    def order(goal: CategoryGoalRecord) -> tuple[int, str]:
        return unit_rank(goal.per), " > ".join(view.path(goal.category_id)).lower()

    return sorted(left, key=order)


__all__ = ["Allowance", "BudgetNode", "GoalKind", "GoalPeriods", "GoalProgress", "MIN_ELAPSED", "PeriodResult", "Standing",
           "allowance", "budget_tree", "goal_periods", "goal_progress", "goal_window", "goals_progress", "kind_of",
           "typical_cap", "unfollowed"]


