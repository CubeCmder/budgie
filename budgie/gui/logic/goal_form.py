"""
budgie/gui/logic/goal_form.py

What the goal editor of a category says and accepts, without any Qt: how an amount is typed and written, how a unit
reads ("a month"), what a goal is called for its kind (a limit or a target), and the line of the goal a category has,
with the note when a goal above in the tree holds it down.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import NamedTuple, Optional

from budgie.analysis.entries import CategoryView
from budgie.analysis.goal_progress import GoalKind, typical_cap
from budgie.ledger.goals import goal_of
from budgie.ledger.ids import CategoryId
from budgie.ledger.records.goals import CategoryGoalRecord, GoalUnit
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
    """The goal of a category as the editor shows it.

    Attributes
    ----------
    goal : CategoryGoalRecord
        The goal, with the amount the person typed.
    unit : str
        The unit after the amount (``"a month"``).
    held : Optional[str]
        What to say when a goal above in the tree holds this one down ("Held to $300 a month by Food"); ``None`` when
        the goal's own amount applies.
    """

    goal: CategoryGoalRecord
    unit: str
    held: Optional[str]


def held_note(goal: CategoryGoalRecord, limit: CategoryGoalRecord, amount: Decimal, name: str) -> str:
    """The note for a goal that a goal above holds down.

    Parameters
    ----------
    goal : CategoryGoalRecord
        The goal that is held down.
    limit : CategoryGoalRecord
        The goal above that holds it.
    amount : Decimal
        What ``limit`` lets through in the unit of ``goal`` (``analysis.goal_progress.typical_cap``).
    name : str
        The name of the category of ``limit``.

    Returns
    -------
    str
        ``"Held to $300 a month by Food"`` when the two have the same unit; else the figure in the unit of ``goal``,
        which is close and not exact, and the goal above as it was typed: ``"Held to about $69 a week by Food ($300 a month)"``.
    """
    assert goal.per is not None and limit.per is not None            # goals on categories always have a unit
    if limit.per is goal.per:
        return f"Held to {format_amount(limit.amount)} {unit_phrase(goal.per)} by {name}"
    return (f"Held to about {format_amount(amount.quantize(Decimal(1)))} {unit_phrase(goal.per)} by {name} "
            f"({format_amount(limit.amount)} {unit_phrase(limit.per)})")


def goal_line(state: LedgerState, view: CategoryView, category_id: CategoryId) -> Optional[GoalLine]:
    """The goal of a category.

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
    Optional[GoalLine]
        The goal set on the category itself; ``None`` when it has none.
    """
    goal = goal_of(state, category_id)
    if goal is None:
        return None
    assert goal.per is not None                     # a goal on a category always has a unit
    held = None
    cap = typical_cap(state, goal)
    if cap is not None and cap[0].category_id is not None:
        path = view.path(cap[0].category_id)
        held = held_note(goal, cap[0], cap[1], path[-1] if path else "?")
    return GoalLine(goal, unit_phrase(goal.per), held)


#: The units the editor offers, from the shortest to the longest.
UNITS = list(GoalUnit)

#: The unit the editor offers for a category that has no goal yet.
DEFAULT_UNIT = GoalUnit.MONTH


__all__ = [
    "DEFAULT_UNIT", "GoalLine", "KIND_WORDS", "KindWords", "UNITS", "edit_text", "format_amount", "goal_line", "held_note",
    "parse_amount", "unit_phrase",
]
