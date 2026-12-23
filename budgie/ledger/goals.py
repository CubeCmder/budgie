"""Working with goals: changes that set and remove them, and questions about the limit that applies to one.

Everything here is pure. A *change* is a function ``LedgerState -> LedgerState`` for ``Session.preview`` and ``commit``;
a *question* reads a state. A goal holds an amount, not a rule: how much of it is used up is for ``budgie.analysis``.

**One goal for a category.** A category has at most one goal, an amount per week, month, quarter or year, and that is
true by construction: the id of a ``CategoryGoalRecord`` derives from its category, so a second goal for it is the same
record with other contents. Setting a goal again edits that goal (the amount, or the unit), and it keeps its id.

**One goal for a group and a unit.** A group may have a goal for each unit and one with no unit, a total. The id of a
``GroupGoalRecord`` derives from the group and the unit, so the goal of a unit is edited the same way; another unit is
another goal.

**The hierarchy.** A goal on a category also limits the goals set below it, so a budget for "Food" holds the goals of
"Groceries" and "Coffee" to at most its own amount, though they need not add up to it. The record keeps what the person
typed; the goals that limit it are found here (``limiting_goals``), whatever their unit. How much each lets through
depends on the span looked at (a monthly goal above a weekly one is 4 or 5 weeks long, by the month), so the dollars
are worked out by ``budgie.analysis.goal_progress.allowance``. Lowering a parent never rewrites its children. A goal
on a group has nothing above it.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator
from decimal import Decimal
from typing import Final, Optional

from budgie.ledger.ids import AnyGoalId, CategoryId, GroupId
from budgie.ledger.records.goals import CategoryGoalRecord, GoalUnit, GroupGoalRecord
from budgie.ledger.refusals import refuse_invalid
from budgie.ledger.state import LedgerState

Change = Callable[[LedgerState], LedgerState]

#: Where each unit stands from the shortest to the longest; a total (no unit) stands before them all.
_UNIT_RANK: Final[dict[Optional[GoalUnit], int]] = {
    None: 0, GoalUnit.WEEK: 1, GoalUnit.MONTH: 2, GoalUnit.QUARTER: 3, GoalUnit.YEAR: 4,
}


def unit_rank(per: Optional[GoalUnit]) -> int:
    """Where a unit stands from the shortest to the longest, for ordering goals.

    Parameters
    ----------
    per : Optional[GoalUnit]
        A unit, or ``None`` for a total.

    Returns
    -------
    int
        0 for a total, then 1 (week) to 4 (year).
    """
    return _UNIT_RANK[per]


def goal_of(state: LedgerState, category_id: CategoryId) -> Optional[CategoryGoalRecord]:
    """The goal of a category, or ``None`` (one lookup of the category's goal in the kernel's index).

    Parameters
    ----------
    state : LedgerState
        The ledger.
    category_id : CategoryId
        The category.

    Returns
    -------
    Optional[CategoryGoalRecord]
        The goal; a category has at most one.
    """
    for goal_id in state.index.goals_for_category(category_id):
        return state.category_goals[goal_id]
    return None


def goals_on_group(state: LedgerState, group_id: GroupId) -> tuple[GroupGoalRecord, ...]:
    """The goals set on a group (none for an unknown one).

    Parameters
    ----------
    state : LedgerState
        The ledger.
    group_id : GroupId
        The group.

    Returns
    -------
    tuple[GroupGoalRecord, ...]
        A total first, then by unit from the shortest to the longest (week, month, quarter, year). No two have the
        same unit, so the order is the same on every run.
    """
    found = (state.group_goals[goal_id] for goal_id in state.index.goals_for_group(group_id))
    return tuple(sorted(found, key=lambda goal: unit_rank(goal.per)))


def group_goal_of(state: LedgerState, group_id: GroupId, per: Optional[GoalUnit]) -> Optional[GroupGoalRecord]:
    """The goal of a group for a unit (``None`` asks for the total), or ``None`` when it has none.

    Parameters
    ----------
    state : LedgerState
        The ledger.
    group_id : GroupId
        The group.
    per : Optional[GoalUnit]
        The unit, or ``None`` for the total.

    Returns
    -------
    Optional[GroupGoalRecord]
        The goal; a group has at most one for each unit.
    """
    return next((goal for goal in goals_on_group(state, group_id) if goal.per is per), None)


def _ancestors(state: LedgerState, category_id: CategoryId) -> Iterator[CategoryId]:
    """The categories above ``category_id``, nearest first. (The levels of the tree rise by one at each step, so it has
    no loop and this ends at a root.)"""
    category = state.categories.get(category_id)
    while category is not None and category.parent_id is not None:
        yield category.parent_id
        category = state.categories.get(category.parent_id)


def limiting_goals(state: LedgerState, goal: CategoryGoalRecord) -> tuple[CategoryGoalRecord, ...]:
    """The goals that hold ``goal`` to their amount: the ones on the categories above it, whatever their unit.

    Parameters
    ----------
    state : LedgerState
        The ledger.
    goal : CategoryGoalRecord
        A goal on a category (a goal on a group has nothing above it).

    Returns
    -------
    tuple[CategoryGoalRecord, ...]
        Nearest category first. Empty when no category above has a goal.
    """
    found: list[CategoryGoalRecord] = []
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
        The size of the goal, positive and finite.
    per : GoalUnit
        The unit of the amount.

    Returns
    -------
    Change
        ``LedgerState -> LedgerState``; the same state when the category already has this goal. The goal that exists
        keeps its id (it derives from the category), so the amount or the unit is edited and no second goal is made.

    Raises
    ------
    ValueError
        (``LedgerRefused``) At once, if the amount is not a positive number; when the change runs, if the category does
        not exist.
    """
    goal = CategoryGoalRecord(category_id, amount, per)
    refuse_invalid(goal)                      # fail at once, not when the change runs
    return lambda state: state.with_(goal)


def set_group_goal(group_id: GroupId, amount: Decimal, per: Optional[GoalUnit] = None) -> Change:
    """A change that gives a group a goal for a unit (or a total, with no unit): a new one, or the amount of the one it has.

    Parameters
    ----------
    group_id : GroupId
        The group; it must exist when the change runs.
    amount : Decimal
        The size of the goal, positive and finite.
    per : Optional[GoalUnit]
        The unit of the amount, or ``None`` for a total over the whole group.

    Returns
    -------
    Change
        ``LedgerState -> LedgerState``; the same state when the group already has this goal. A goal of the same group
        and unit keeps its id (it derives from the two), so its amount is edited; another unit is another goal.

    Raises
    ------
    ValueError
        (``LedgerRefused``) At once, if the amount is not a positive number; when the change runs, if the group does
        not exist.
    """
    goal = GroupGoalRecord(group_id, amount, per)
    refuse_invalid(goal)
    return lambda state: state.with_(goal)


def remove_goal(goal_id: AnyGoalId) -> Change:
    """A change that deletes a goal (an id that is not there changes nothing)."""
    return lambda state: state.without(goal_id)


__all__ = ["Change", "goal_of", "goals_on_group", "group_goal_of", "limiting_goals", "remove_goal", "set_category_goal", "set_group_goal",
           "unit_rank"]
