"""Working with goals: changes that set and remove them, and questions about the limit that applies to one.

Everything here is pure. A *change* is a function ``LedgerState -> LedgerState`` for ``Session.preview`` and ``commit``;
a *question* reads a state. A goal holds an amount, not a rule: how much of it is used up is for ``budgie.analysis``.

**The hierarchy.** A goal on a category also limits the goals set below it, so a budget for "Food" holds the goals of
"Groceries" and "Coffee" to at most its own amount, though they need not add up to it. The record keeps what the person
typed; the limit that *applies* is worked out here (``effective_amount``): the smallest amount among the goal itself and
the goals of the same unit on the categories above it. So lowering a parent never rewrites its children, and the editor
can say "capped to 500 by Food" while the child keeps the number the person gave. Goals of another unit do not limit
each other (a yearly budget leaves a monthly one alone); the parent's own bar still shows how its whole subtree does.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import replace
from decimal import Decimal
from typing import Optional
from uuid import uuid4

from budgie.ledger.ids import CategoryId, GoalId, GroupId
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


def goal_of(state: LedgerState, category_id: CategoryId, per: GoalUnit) -> Optional[GoalRecord]:
    """The goal of a category for one unit, or ``None``.

    Parameters
    ----------
    state : LedgerState
        The ledger.
    category_id : CategoryId
        The category.
    per : GoalUnit
        The unit of the amount.

    Returns
    -------
    Optional[GoalRecord]
        The goal; when two exist for the same category and unit (a file can hold two), the one with the lower id.
    """
    for goal in goals_on_category(state, category_id):
        if goal.per is per:
            return goal
    return None


def _ancestors(state: LedgerState, category_id: CategoryId) -> Iterator[CategoryId]:
    """The categories above ``category_id``, nearest first. (The levels of the tree rise by one at each step, so it has
    no loop and this ends at a root.)"""
    category = state.categories.get(category_id)
    while category is not None and category.parent_id is not None:
        yield category.parent_id
        category = state.categories.get(category.parent_id)


def limiting_goals(state: LedgerState, goal: GoalRecord) -> tuple[GoalRecord, ...]:
    """The goals that hold ``goal`` to their amount: the ones of the same unit on the categories above it.

    Parameters
    ----------
    state : LedgerState
        The ledger.
    goal : GoalRecord
        A goal; one on a group has nothing above it.

    Returns
    -------
    tuple[GoalRecord, ...]
        Nearest category first. Empty when nothing above holds a goal of the same unit.
    """
    if goal.category_id is None:
        return ()
    found: list[GoalRecord] = []
    for parent_id in _ancestors(state, goal.category_id):
        parent_goal = goal_of(state, parent_id, goal.per) if goal.per else None
        if parent_goal is not None:
            found.append(parent_goal)
    return tuple(found)


def effective_amount(state: LedgerState, goal: GoalRecord) -> Decimal:
    """The amount that applies to a goal: its own, or less when a goal above it is smaller.

    Parameters
    ----------
    state : LedgerState
        The ledger.
    goal : GoalRecord
        The goal.

    Returns
    -------
    Decimal
        The smallest of the goal's amount and those of ``limiting_goals``.
    """
    return min([goal.amount, *(g.amount for g in limiting_goals(state, goal))])


def capped_by(state: LedgerState, goal: GoalRecord) -> Optional[GoalRecord]:
    """The goal above that lowers this one's amount, if any.

    Parameters
    ----------
    state : LedgerState
        The ledger.
    goal : GoalRecord
        The goal.

    Returns
    -------
    Optional[GoalRecord]
        The limiting goal with the smallest amount (the nearest when several are equal), when it is smaller than the
        goal's own; ``None`` when the goal's own amount applies.
    """
    limits = limiting_goals(state, goal)
    if not limits:
        return None
    tightest = min(limits, key=lambda g: g.amount)           # min keeps the first, which is the nearest
    return tightest if tightest.amount < goal.amount else None


def set_category_goal(category_id: CategoryId, amount: Decimal, per: GoalUnit) -> Change:
    """A change that gives a category a goal for a unit: a new one, or the amount of the one it has.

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
        its id, so the amount is edited and no second goal is made.

    Raises
    ------
    ValueError
        When the change runs, if the category does not exist; at once, if the amount is not positive.
    """
    GoalRecord(uuid4(), amount, category_id=category_id, per=per)          # fail at once, not when the change runs

    def change(state: LedgerState) -> LedgerState:
        existing = goal_of(state, category_id, per)
        goal = replace(existing, amount=amount) if existing else GoalRecord(uuid4(), amount, category_id=category_id, per=per)
        return state.with_goals([goal])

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
    GoalRecord(uuid4(), amount, group_id=group_id, per=per)

    def change(state: LedgerState) -> LedgerState:
        existing = next((g for g in goals_on_group(state, group_id) if g.per is per), None)
        goal = replace(existing, amount=amount) if existing else GoalRecord(uuid4(), amount, group_id=group_id, per=per)
        return state.with_goals([goal])

    return change


def remove_goal(goal_id: GoalId) -> Change:
    """A change that deletes a goal (an id that is not there changes nothing)."""
    return lambda state: state.without_goals([goal_id])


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

__all__ = ["Change", "capped_by", "effective_amount", "goal_of", "goal_order", "goals_on_category", "goals_on_group", "limiting_goals",
           "remove_goal", "set_category_goal", "set_group_goal"]
