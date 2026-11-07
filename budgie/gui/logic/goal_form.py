"""
budgie/gui/logic/goal_form.py

What the goal editor of a category says and accepts, without any Qt: how an amount is typed and written, how a unit
reads ("a month"), what a goal is called for its kind (a limit or a target), and the lines of the goals a category has,
with the note when a goal above in the tree holds one of them down.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import NamedTuple, Optional

from budgie.analysis.entries import CategoryView
from budgie.analysis.goal_progress import GoalKind
from budgie.ledger.goals import capped_by, goals_on_category
from budgie.ledger.ids import CategoryId
from budgie.ledger.records.goals import GoalRecord, GoalUnit
from budgie.ledger.state import LedgerState

#: A dollar sign, digits with or without thousands commas, and at most two decimals.
_AMOUNT = re.compile(r"^\$?\s*(\d{1,3}(,\d{3})+|\d+)?(\.\d{1,2})?$")


class KindWords(NamedTuple):
    """The words for a kind of goal.

    Attributes
    ----------
    hint : str
        The note at the right of the section head.
    lead : str
        What stands before the amount ("Up to" 500 a month).
    action : str
        What the button that sets a new goal says.
    """

    hint: str
    lead: str
    action: str


KIND_WORDS = {
    GoalKind.CAP: KindWords("a limit", "Up to", "Set limit"),
    GoalKind.TARGET: KindWords("a target", "At least", "Set target"),
}

_UNIT_PHRASE = {GoalUnit.WEEK: "a week", GoalUnit.MONTH: "a month", GoalUnit.QUARTER: "a quarter", GoalUnit.YEAR: "a year"}


def parse_amount(text: str) -> Optional[Decimal]:
    """Read the amount of a goal as a person types it.

    Parameters
    ----------
    text : str
        For example ``"500"``, ``"$1,200.50"`` or ``" 80 "``.

    Returns
    -------
    Optional[Decimal]
        The amount, or ``None`` when the text is not a positive amount with at most two decimals.
    """
    cleaned = text.strip()
    if not _AMOUNT.match(cleaned):
        return None
    amount = Decimal(cleaned.replace("$", "").replace(",", "").strip() or "0")
    return amount if amount > 0 else None


def format_amount(amount: Decimal) -> str:
    """Write an amount in dollars: no cents for a whole number, two decimals otherwise (``$500``, ``$12.50``)."""
    return f"${amount:,.0f}" if amount == amount.to_integral_value() else f"${amount:,.2f}"


def edit_text(amount: Decimal) -> str:
    """The amount as the box of the editor shows it, to be read back by ``parse_amount`` (no dollar sign, no commas)."""
    return f"{amount:.0f}" if amount == amount.to_integral_value() else f"{amount:.2f}"


def unit_phrase(unit: GoalUnit) -> str:
    """How a unit reads after an amount: ``"a month"``."""
    return _UNIT_PHRASE[unit]


@dataclass(frozen=True)
class GoalLine:
    """One goal of a category as the editor shows it.

    Attributes
    ----------
    goal : GoalRecord
        The goal, with the amount the person typed.
    unit : str
        The unit after the amount (``"a month"``).
    held : Optional[str]
        What to say when a goal above in the tree holds this one down ("Held to $300 a month by Food"); ``None`` when
        the goal's own amount applies.
    """

    goal: GoalRecord
    unit: str
    held: Optional[str]


def goal_lines(state: LedgerState, view: CategoryView, category_id: CategoryId) -> list[GoalLine]:
    """The goals of a category, from the shortest unit to the longest.

    Parameters
    ----------
    state : LedgerState
        The ledger.
    view : CategoryView
        Names the categories, for the note about the goal that holds one down.
    category_id : CategoryId
        The category.

    Returns
    -------
    list[GoalLine]
        One line for each goal set on the category itself.
    """
    lines = []
    for goal in goals_on_category(state, category_id):
        assert goal.per is not None                     # a goal on a category always has a unit
        limit = capped_by(state, goal)
        held = None
        if limit is not None and limit.category_id is not None:
            path = view.path(limit.category_id)
            held = f"Held to {format_amount(limit.amount)} {unit_phrase(goal.per)} by {path[-1] if path else '?'}"
        lines.append(GoalLine(goal, unit_phrase(goal.per), held))
    return lines


def free_units(state: LedgerState, category_id: CategoryId) -> list[GoalUnit]:
    """The units a category has no goal for yet, from the shortest to the longest (a category has one goal for each unit)."""
    taken = {goal.per for goal in goals_on_category(state, category_id)}
    return [unit for unit in GoalUnit if unit not in taken]


def default_unit(free: list[GoalUnit]) -> Optional[GoalUnit]:
    """The unit the editor offers first: a month when it is free, else the first that is."""
    if GoalUnit.MONTH in free:
        return GoalUnit.MONTH
    return free[0] if free else None


__all__ = [
    "GoalLine", "KIND_WORDS", "KindWords", "default_unit", "edit_text", "format_amount", "free_units", "goal_lines",
    "parse_amount", "unit_phrase",
]
