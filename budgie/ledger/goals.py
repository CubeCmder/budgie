"""Working with goals: changes that set and remove them, and questions about the limit that applies to one.

Everything here is pure. A *change* is a function ``LedgerState -> LedgerState`` for ``Session.preview`` and ``commit``;
a *question* reads a state. A goal holds an amount, not a rule: how much of it is used up is for ``budgie.analysis``.

**One goal for a category.** A category has at most one goal, an amount per week, month, quarter or year. Setting a goal
again edits that goal (the amount, or the unit), so it keeps its id. A file from outside may hold more than one; the
questions here still answer, the same way on every run, and the next edit leaves one.

**The hierarchy.** A goal on a category also limits the goals set below it, so a budget for "Food" holds the goals of
"Groceries" and "Coffee" to at most its own amount, though they need not add up to it. The record keeps what the person
typed; the goals that limit it are found here (``limiting_goals``), whatever their unit. How much each lets through
depends on the span looked at (a monthly goal above a weekly one is 4 or 5 weeks long, by the month), so the dollars
are worked out by ``budgie.analysis.goal_progress.allowance``. Lowering a parent never rewrites its children.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import replace
from decimal import Decimal
from typing import Optional

from budgie.ledger.ids import CategoryId, GoalId, GroupId, Id
from budgie.ledger.records.goals import GoalRecord, GoalUnit
from budgie.ledger.state import LedgerState

Change = Callable[[LedgerState], LedgerState]


def goals_on_category(state: LedgerState, category_id: CategoryId) -> tuple[GoalRecord, ...]:
    """The goals set directly on a category (none for an unknown one).

    Parameters
    ----------
    state : LedgerState
        The ledger.
    category_id : CategoryId
        The category.

    Returns
    -------
    tuple[GoalRecord, ...]
        Ordered by unit (week, month, quarter, year) and then by id, so the order is the same on every run.
    """
    found = (state.goals[gid] for gid in state.index.goals_for_category(category_id))
    return tuple(sorted(found, key=goal_order))


def goals_on_group(state: LedgerState, group_id: GroupId) -> tuple[GoalRecord, ...]:
    """The goals set on a group (none for an unknown one), ordered like ``goals_on_category``."""
    found = (state.goals[gid] for gid in state.index.goals_for_group(group_id))
    return tuple(sorted(found, key=goal_order))


def goal_of(state: LedgerState, category_id: CategoryId) -> Optional[GoalRecord]:
    """The goal of a category, or ``None``.

    Parameters
    ----------
    state : LedgerState
        The ledger.
    category_id : CategoryId
        The category.

    Returns
    -------
    Optional[GoalRecord]
        The goal; when a file holds more than one for the category, the first of ``goals_on_category`` (the shortest unit,
        then the lower id).
    """
    found = goals_on_category(state, category_id)
    return found[0] if found else None


def _ancestors(state: LedgerState, category_id: CategoryId) -> Iterator[CategoryId]:
    """The categories above ``category_id``, nearest first. (The levels of the tree rise by one at each step, so it has
    no loop and this ends at a root.)"""
    category = state.categories.get(category_id)
    while category is not None and category.parent_id is not None:
        yield category.parent_id
        category = state.categories.get(category.parent_id)


def limiting_goals(state: LedgerState, goal: GoalRecord) -> tuple[GoalRecord, ...]:
    """The goals that hold ``goal`` to their amount: the ones on the categories above it, whatever their unit.

    Parameters
    ----------
    state : LedgerState
        The ledger.
    goal : GoalRecord
        A goal; one on a group has nothing above it.

    Returns
    -------
    tuple[GoalRecord, ...]
        Nearest category first. Empty when no category above has a goal.
    """
    if goal.category_id is None:
        return ()
    found: list[GoalRecord] = []
    for parent_id in _ancestors(state, goal.category_id):
        parent_goal = goal_of(state, parent_id)
        if parent_goal is not None:
            found.append(parent_goal)
    return tuple(found)


def set_category_goal(category_id: CategoryId, amount: Decimal, per: GoalUnit) -> Change:
    """A change that gives a category its goal: a new one, or the amount and unit of the one it has.

    Parameters
    ----------
    category_id : CategoryId
        The category; it must exist when the change runs.
    amount : Decimal
        The size of the goal, positive.
    per : GoalUnit
        The unit of the amount.

    Returns
    -------
    Change
        ``LedgerState -> LedgerState``; the same state when the category already has this goal. A goal that exists keeps
        its id, so the amount or the unit is edited and no second goal is made; any other goal that a file gave the
        category is removed.

    Raises
    ------
    ValueError
        When the change runs, if the category does not exist; at once, if the amount is not positive.
    """
    GoalRecord(Id.new(GoalRecord), amount, category_id=category_id, per=per)          # fail at once, not when the change runs

    def change(state: LedgerState) -> LedgerState:
        mine = goals_on_category(state, category_id)
        goal = replace(mine[0], amount=amount, per=per) if mine else GoalRecord(Id.new(GoalRecord), amount, category_id=category_id, per=per)
        return state.edit(put=[goal], delete=[g.id for g in mine[1:]])  # one commit: the goal and the extras leaving

    return change


def set_group_goal(group_id: GroupId, amount: Decimal, per: Optional[GoalUnit] = None) -> Change:
    """A change that gives a group a goal for a unit (or a total, with no unit): a new one, or the amount of the one it has.

    Parameters
    ----------
    group_id : GroupId
        The group; it must exist when the change runs.
    amount : Decimal
        The size of the goal, positive.
    per : Optional[GoalUnit]
        The unit of the amount, or ``None`` for a total over the whole group.

    Returns
    -------
    Change
        ``LedgerState -> LedgerState``; the same state when the group already has this goal.

    Raises
    ------
    ValueError
        When the change runs, if the group does not exist; at once, if the amount is not positive.
    """
    GoalRecord(Id.new(GoalRecord), amount, group_id=group_id, per=per)

    def change(state: LedgerState) -> LedgerState:
        existing = next((g for g in goals_on_group(state, group_id) if g.per is per), None)
        goal = replace(existing, amount=amount) if existing else GoalRecord(Id.new(GoalRecord), amount, group_id=group_id, per=per)
        return state.with_(goal)

    return change


def remove_goal(goal_id: GoalId) -> Change:
    """A change that deletes a goal (an id that is not there changes nothing)."""
    return lambda state: state.without(goal_id)


_UNIT_ORDER = {GoalUnit.WEEK: 0, GoalUnit.MONTH: 1, GoalUnit.QUARTER: 2, GoalUnit.YEAR: 3}


def goal_order(goal: GoalRecord) -> tuple[int, str]:
    """The sort key of a goal: its unit from the shortest to the longest (a total, with no unit, first), then its id.

    Parameters
    ----------
    goal : GoalRecord
        The goal.

    Returns
    -------
    tuple[int, str]
        Equal for no two goals, so sorting by it gives the same order on every run.
    """
    return (_UNIT_ORDER[goal.per] if goal.per else -1, str(goal.id))

__all__ = ["Change", "goal_of", "goal_order", "goals_on_category", "goals_on_group", "limiting_goals",
           "remove_goal", "set_category_goal", "set_group_goal"]
