"""
budgie/gui/logic/budget_card.py

What the "Budget" card says, without Qt: one row for each budget (a cap on an expense category), how much of it is used
up, where the pace of the span stands, and the words and tone of each. A budget holds the budgets below it as the rows
that open under it; a budget for all expenses is a total and stands apart above the rest. A budget can also be counted by
the whole periods it holds ("9 of 10 months within budget"): a row of ticks, one for each period, in place of a bar.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date
from enum import Enum
from typing import Optional

from budgie.analysis.aggregate import Period
from budgie.analysis.entries import CategoryView, Entry
from budgie.analysis.goal_progress import (
    BudgetNode, GoalKind, GoalPeriods, GoalProgress, PeriodResult, Standing, budget_tree, unfollowed,
)
from budgie.analysis.span import Span
from budgie.gui.logic.money import fmt_money
from budgie.gui.logic.stat_changes import Tone
from budgie.ledger.ids import CategoryId
from budgie.ledger.records.categories import CategoryLevel
from budgie.ledger.state import LedgerState


class Order(Enum):
    """How the rows are ordered."""

    MOST_USED = "most used"
    CATEGORY = "category"


#: The orders the card offers, with the words of the options menu.
ORDERS = ((Order.MOST_USED, "Most used first"), (Order.CATEGORY, "By category"))



class Count(Enum):
    """How a budget shorter than the range looked at is counted (a calendar period only; a free range counts by periods)."""

    TOTAL = "total"
    PERIODS = "periods"


#: The ways to count that the card offers, with the words of the options menu.
COUNT_CHOICES = ((Count.TOTAL, "Total against the budget"), (Count.PERIODS, "Periods within the budget"))

#: A row of ticks with more periods than this is not drawn (a tick would be a hair thin); the figures still say it all.
MAX_TICKS = 60

_TONES = {Standing.ON_TRACK: Tone.GOOD, Standing.AT_RISK: Tone.WARN, Standing.OVER: Tone.BAD}
_NOUNS = {Period.WEEK: "week", Period.MONTH: "month", Period.QUARTER: "quarter", Period.YEAR: "year"}


@dataclass(frozen=True)
class Tick:
    """One period of a budget counted by periods.

    Attributes
    ----------
    met : bool
        The budget was kept in it.
    tip : str
        What the tick says when pointed at: the period (a week by its first and last day), the figures and where the goal
        stands, on three lines (``"March 2026"``, ``"$612 of $400"``, ``"Missed: $212 over"``).
    """

    met: bool
    tip: str


@dataclass(frozen=True)
class BudgetRow:
    """One budget.

    Attributes
    ----------
    name : str
        The category, named from the budget it is inside (``"Coffee"`` under Food, ``"Food › Coffee"`` under all
        expenses, which is a total and so no parent of its rows); a budget for all expenses is ``"All expenses"``.
    used : float
        What the filtered spending is, as a share of the allowance (1 is all of it, 1.2 is a fifth over).
    household : float
        The same for the whole household; never less than ``used``.
    pace : Optional[float]
        Where the spending would stand if it grew evenly over the span, as a share of the allowance: the marker on the
        bar. ``None`` when the span has not begun or is over, as there is no pace to show.
    left : str
        What is left of the allowance (``"$88 left"``), or by how much it is passed (``"$20 over"``).
    detail : str
        For a budget counted by periods only the count (``"9 of 10 months within budget"``), which the row keeps for its
        tooltip: the periods are in the ticks. Else the spending against the allowance (``"$212 of $300"``), then, where
        it applies, the period it counts when that is
        not the range looked at (``"2026 so far"``, ``"2026 to Feb 28"``), the pace that would pass the cap
        (``"on pace for $410"``), the budget above when it holds this one lower (``"held by Food"``) and the
        household's figure when the filters show less (``"household $380"``).
    keys : frozenset[object]
        The filter keys that a click sends to the Transactions tab.
    tone : Tone
        Green while on track, amber when the pace would pass the cap, coral once it is passed.
    id : CategoryId
        The category of the budget; the card keeps which rows are open by it.
    children : tuple[BudgetRow, ...]
        The budgets inside this one, in the order asked for.
    note : str
        What is wrong inside, for a row that is closed (``"Coffee over"``, ``"Coffee over +1"`` when one more is wrong,
        ``"Games at risk"``); empty when nothing below is at risk or over. It names the worst row below, and a row that
        is passed comes before one that is at risk.
    note_tone : Tone
        The tone of the row the note names.
    total : bool
        The budget is for all expenses: the card shows it apart from the rest, with no rows to open.
    ticks : tuple[Tick, ...] or None
        ``None`` for a budget measured as a total, which is drawn as a bar. A tuple for a budget counted by periods: the
        periods, oldest first (empty when there are too many to draw), drawn as ticks in place of the bar. Then ``used``,
        ``household`` and ``pace`` mean nothing.
    misses : int
        In how many periods a budget counted by periods was not kept.
    """

    name: str
    used: float
    household: float
    pace: Optional[float]
    left: str
    detail: str
    keys: frozenset[object]
    tone: Tone
    id: CategoryId
    children: tuple["BudgetRow", ...] = ()
    note: str = ""
    note_tone: Tone = Tone.NEUTRAL
    total: bool = False
    ticks: Optional[tuple[Tick, ...]] = None
    misses: int = 0


def _period_name(span: Span) -> str:
    """A calendar period in words: ``"2026"``, ``"Q1 2026"``, ``"March 2026"``, ``"week of Mar 2"``."""
    first = span.first
    if span.unit is Period.YEAR:
        return str(first.year)
    if span.unit is Period.QUARTER:
        return f"Q{(first.month - 1) // 3 + 1} {first.year}"
    if span.unit is Period.WEEK:
        return f"week of {first.strftime('%b')} {first.day}"
    return first.strftime("%B %Y")


def _tip(result: PeriodResult, kind: GoalKind) -> str:
    """What a tick says when pointed at.

    Parameters
    ----------
    result : PeriodResult
        The period, with what was counted and the allowance.
    kind : GoalKind
        Whether the goal is a cap (spend no more) or a target (reach at least).

    Returns
    -------
    str
        Three lines: the period (``"March 2026"``, ``"Mar 2 \u2013 Mar 8, 2026"`` for a week), the figures
        (``"$612 of $400"``) and where the goal stands (``"Kept: $88 left"``, ``"Missed: $212 over"``; for a target
        ``"Reached"``, ``"Missed: $90 short"``).
    """
    span = result.span
    if span.unit is Period.WEEK:
        name = f"{span.first.strftime('%b')} {span.first.day} \u2013 {span.last.strftime('%b')} {span.last.day}, {span.last.year}"
    else:
        name = _period_name(span)
    gap = result.counted - result.allowance
    if kind is GoalKind.CAP:
        status = f"Kept: {fmt_money(-gap)} left" if result.met else f"Missed: {fmt_money(gap)} over"
    else:
        status = "Reached" if result.met else f"Missed: {fmt_money(-gap)} short"
    return f"{name}\n{fmt_money(result.counted)} of {fmt_money(result.allowance)}\n{status}"


def _name(view: CategoryView, category_id: CategoryId, above: int = 1) -> str:
    """The category as the card names it: its path joined by ``›`` from ``above`` steps down; the type is "All expenses".

    Parameters
    ----------
    view : CategoryView
        The paths of the categories.
    category_id : CategoryId
        The category.
    above : int
        How many names of the path to leave off: the length of the path of the budget it is inside. 1 leaves off the
        type, which every budget is below.

    Returns
    -------
    str
        ``"Coffee"`` below Food, ``"Food › Coffee"`` below the type, ``"All expenses"`` for the type itself.
    """
    path = view.path(category_id)
    return " › ".join(path[above:]) if len(path) > above else "All expenses"       # only an expense takes a cap


def _window_label(progress: GoalProgress, span: Span, as_of: date) -> str:
    """The period a budget counts when it is not the range looked at: a yearly budget looked at from March.

    Parameters
    ----------
    progress : GoalProgress
        The budget, measured.
    span : Span
        The range looked at.
    as_of : date
        The day that counts as today.

    Returns
    -------
    str
        ``"2026"`` for a period that is over, ``"2026 so far"`` while it runs, ``"2026 to Feb 28"`` when the range looked at
        is in the past and the count stops there; empty when the budget counts the range itself.
    """
    window = progress.span
    if window is None or window == span:
        return ""
    name = _period_name(window)
    through = progress.through
    if through is None or through >= window.last:
        return name
    return f"{name} so far" if through >= as_of else f"{name} to {through.strftime('%b')} {through.day}"


def _keys(state: LedgerState, category_id: CategoryId) -> frozenset[object]:
    """The filter keys of the category and everything below it (the roll-up vocabulary of the filter)."""
    record = state.categories[category_id]
    level = state.level_of(category_id)
    if level is CategoryLevel.One:
        return frozenset({("type", record.name)})
    if level is CategoryLevel.Three:
        return frozenset({("sub", category_id)})
    return frozenset({("cat", category_id)})


def _weight(node: BudgetNode) -> float:
    """How much trouble a budget is in, to put it first: the share used, or for a count the share of periods missed."""
    if node.progress is not None:
        return float(node.progress.used)
    assert node.periods is not None
    count = len(node.periods.periods)
    return (count - node.periods.met) / count if count else 0.0


def _sorted(nodes: Iterable[BudgetNode], order: Order) -> list[BudgetNode]:
    """Budgets of one level in the order asked for; the tree gives them by the path of the category."""
    if order is Order.MOST_USED:
        return sorted(nodes, key=_weight, reverse=True)             # a stable sort: a tie keeps the path
    return list(nodes)


def _note(children: tuple[BudgetRow, ...]) -> tuple[str, Tone]:
    """What to say about the rows inside a budget that is closed: the worst one that is over or at risk.

    Parameters
    ----------
    children : tuple[BudgetRow, ...]
        The rows inside the budget. They hold no rows of their own: a category has three levels, so a budget has rows
        inside it only one level down (all expenses, which has more, is a total and stands apart).

    Returns
    -------
    tuple[str, Tone]
        ``("Coffee over +1", Tone.BAD)``: the name of the row that is passed (else the first one at risk), the word,
        and how many more are in trouble. When none is but some budgets counted by periods were missed in some,
        ``("Coffee missed 3", Tone.NEUTRAL)`` names the one with most misses. ``("", Tone.NEUTRAL)`` when none is.
    """
    trouble = [row for row in children if row.tone in (Tone.BAD, Tone.WARN)]
    if not trouble:
        lagging = [row for row in children if row.misses]          # budgets counted by periods that were missed in some
        if not lagging:
            return "", Tone.NEUTRAL
        most = max(lagging, key=lambda row: row.misses)             # the first of equals
        return f"{most.name} missed {most.misses}" + (f" +{len(lagging) - 1}" if len(lagging) > 1 else ""), Tone.NEUTRAL
    worst = next((row for row in trouble if row.tone is Tone.BAD), trouble[0])
    text = f"{worst.name} {'over' if worst.tone is Tone.BAD else 'at risk'}"
    if len(trouble) > 1:
        text += f" +{len(trouble) - 1}"
    return text, worst.tone


def _count_row(state: LedgerState, view: CategoryView, counted: GoalPeriods, above: int, category_id: CategoryId,
               children: tuple[BudgetRow, ...], note: str, note_tone: Tone) -> BudgetRow:
    """The row of a budget counted by periods: how many were kept, and a tick for each period that says its own figures."""
    assert counted.goal.per is not None                             # only a goal with a unit has periods
    periods, missed = counted.periods, [result for result in counted.periods if not result.met]
    noun = _NOUNS[Period(counted.goal.per.value)] + ("" if len(periods) == 1 else "s")
    detail = f"{counted.met} of {len(periods)} {noun} within budget"
    ticks = tuple(Tick(result.met, _tip(result, counted.kind)) for result in periods) if len(periods) <= MAX_TICKS else ()
    return BudgetRow(_name(view, category_id, above), 0.0, 0.0, None, f"{len(missed)} missed" if missed else "All met",
                     detail, _keys(state, category_id), Tone.NEUTRAL if missed else Tone.GOOD, category_id, children, note,
                     note_tone, ticks=ticks, misses=len(missed))


def _row(state: LedgerState, view: CategoryView, node: BudgetNode, above: int, order: Order, span: Span,
         as_of: date) -> BudgetRow:
    """The row of a budget with the rows inside it; ``above`` is the length of the path of the budget it is inside."""
    category_id = node.goal.category_id
    assert category_id is not None                                  # a budget is always on a category
    depth = len(view.path(category_id))
    children = tuple(_row(state, view, child, depth, order, span, as_of) for child in _sorted(node.children, order))
    note, note_tone = _note(children)
    if node.periods is not None:
        return _count_row(state, view, node.periods, above, category_id, children, note, note_tone)
    progress = node.progress
    assert progress is not None                                     # a node has one or the other
    allowance = progress.allowance
    elapsed = progress.elapsed
    pace = float(elapsed) if elapsed is not None and 0 < elapsed < 1 else None
    remaining = progress.remaining
    left = f"{fmt_money(remaining)} left" if remaining >= 0 else f"{fmt_money(-remaining)} over"
    detail = f"{fmt_money(progress.viewed)} of {fmt_money(allowance)}"
    if label := _window_label(progress, span, as_of):
        detail += f" · {label}"
    if progress.standing is Standing.AT_RISK and elapsed:
        detail += f" · on pace for {fmt_money(progress.viewed / elapsed)}"
    if progress.capped_by is not None:
        assert progress.capped_by.category_id is not None           # a goal above is on a category
        detail += f" · held by {_name(view, progress.capped_by.category_id)}"
    if progress.household != progress.viewed:
        detail += f" · household {fmt_money(progress.household)}"
    return BudgetRow(_name(view, category_id, above), float(progress.used), float(progress.household / allowance), pace,
                     left, detail, _keys(state, category_id), _TONES[progress.standing], category_id, children, note,
                     note_tone)


def budget_rows(state: Optional[LedgerState], everything: Iterable[Entry], viewed: Iterable[Entry], span: Optional[Span],
                as_of: date, order: Order = Order.MOST_USED, data_span: Optional[tuple[date, date]] = None,
                count: Count = Count.TOTAL) -> Optional[list[BudgetRow]]:
    """The rows of the card.

    Parameters
    ----------
    state : Optional[LedgerState]
        The ledger, which holds the goals; ``None`` while no project is open.
    everything : Iterable[Entry]
        Every entry of the ledger: the household.
    viewed : Iterable[Entry]
        The entries that every filter but the dates lets through.
    span : Optional[Span]
        The range of the date filter. A budget of a shorter or equal unit is turned into the dollars of this range; one of
        a longer unit is followed over its own period (see ``goal_window``). A free range, which is not one whole week,
        month, quarter or year, counts every budget by the whole periods it holds.
    as_of : date
        The day that counts as today; the part of the period that is over sets the pace.
    order : Order
        ``MOST_USED`` puts the budget with the largest share used first (the passed ones lead; a budget counted by
        periods stands where its share of missed periods puts it), ``CATEGORY`` orders by the path of the category. It
        orders the rows inside every budget too.
    data_span : tuple[date, date], optional
        The first and the last day of the data: a period counts only inside them.
    count : Count
        ``PERIODS`` counts the budgets of a unit shorter than a calendar period looked at by the periods they hold, too.

    Returns
    -------
    Optional[list[BudgetRow]]
        ``None`` when there is no project or no span to measure. An empty list when no budget is set or none has a period
        to count (``empty_message`` says which). A budget for all
        expenses comes first, as a total with no rows inside it (``total``); the budgets that it holds follow at the
        top level, so rows nest one level at most (a category and its subcategories).
    """
    if state is None or span is None:
        return None
    view = CategoryView(state)
    rows: list[BudgetRow] = []
    for node in _sorted(budget_tree(state, everything, viewed, span, as_of, data_span, count is Count.PERIODS), order):
        row = _row(state, view, node, 1, order, span, as_of)
        if state.level_of(row.id) is CategoryLevel.One:
            rows.append(replace(row, children=(), note="", note_tone=Tone.NEUTRAL, total=True))
            rows.extend(row.children)
        else:
            rows.append(row)
    return rows


def empty_message(rows: Optional[list[BudgetRow]], left_out: str = "") -> str:
    """What the card says in place of the rows, when there are none.

    Parameters
    ----------
    rows : Optional[list[BudgetRow]]
        What ``budget_rows`` gave.
    left_out : str
        What ``unfollowed_note`` gave: not empty when budgets are set but none has a period to count.

    Returns
    -------
    str
        A sentence that says why there is nothing and what to do. Empty when there are rows.
    """
    if rows is None:
        return "Nothing to measure yet: no project is open, or it has no transactions."
    if rows:
        return ""
    if left_out:
        return "No budget has a complete period with data in this range. Pick a longer range, or a week, month, quarter or year."
    return "No expense budget yet. Give an expense category a goal on the Categories page to follow it here."


def unfollowed_note(state: Optional[LedgerState], span: Optional[Span], as_of: date,
                    data_span: Optional[tuple[date, date]], count: Count = Count.TOTAL) -> str:
    """The line under the rows that names the budgets left out because no period of their unit counts in the range.

    Parameters
    ----------
    state : Optional[LedgerState]
        The ledger; ``None`` while no project is open.
    span, as_of, data_span, count
        As for ``budget_rows``.

    Returns
    -------
    str
        ``"Not shown, as this range holds no complete period of their unit with data: 1 yearly budget and 2 quarterly
        budgets."``; empty when every budget is followed.
    """
    if state is None or span is None:
        return ""
    goals = unfollowed(state, span, as_of, data_span, count is Count.PERIODS)
    counts: dict[str, int] = {}
    for goal in goals:
        assert goal.per is not None                                 # a goal that has periods to count has a unit
        counts[goal.per.value] = counts.get(goal.per.value, 0) + 1  # goals come from the shortest unit to the longest
    parts = [f"{n} {unit} budget{'' if n == 1 else 's'}" for unit, n in counts.items()]
    if not parts:
        return ""
    names = parts[0] if len(parts) == 1 else f"{', '.join(parts[:-1])} and {parts[-1]}"
    return f"Not shown, as this range holds no complete period of their unit with data: {names}."


__all__ = ["BudgetRow", "COUNT_CHOICES", "Count", "MAX_TICKS", "ORDERS", "Order", "Tick", "budget_rows", "empty_message",
           "unfollowed_note"]
