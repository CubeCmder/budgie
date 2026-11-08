"""
budgie/gui/logic/budget_card.py

What the "Budget" card says, without Qt: one row for each budget (a cap on an expense category that no goal above holds
down), how much of it is used up, where the pace of the span stands, and the words and tone of each.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from enum import Enum
from typing import Optional

from budgie.analysis.entries import CategoryView, Entry
from budgie.analysis.goal_progress import GoalProgress, Standing, budget_progress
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

_TONES = {Standing.ON_TRACK: Tone.GOOD, Standing.AT_RISK: Tone.WARN, Standing.OVER: Tone.BAD}


@dataclass(frozen=True)
class BudgetRow:
    """One budget.

    Attributes
    ----------
    name : str
        The category (``"Food"``, ``"Food › Coffee"``, ``"All expenses"``).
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
        The spending against the allowance (``"$212 of $300"``), then, where it applies, the pace that would pass the
        cap (``"on pace for $410"``) and the household's figure when the filters show less (``"household $380"``).
    keys : frozenset[object]
        The filter keys that a click sends to the Transactions tab.
    tone : Tone
        Green while on track, amber when the pace would pass the cap, coral once it is passed.
    """

    name: str
    used: float
    household: float
    pace: Optional[float]
    left: str
    detail: str
    keys: frozenset[object]
    tone: Tone


def _name(view: CategoryView, category_id: CategoryId) -> str:
    """The category as the card names it: the path below its type, joined by ``›``; the type itself is "All expenses"."""
    path = view.path(category_id)
    return " › ".join(path[1:]) if len(path) > 1 else "All expenses"       # only an expense takes a cap


def _keys(state: LedgerState, category_id: CategoryId) -> frozenset[object]:
    """The filter keys of the category and everything below it (the roll-up vocabulary of the filter)."""
    record = state.categories[category_id]
    if record.level is CategoryLevel.One:
        return frozenset({("type", record.name)})
    if record.level is CategoryLevel.Three:
        return frozenset({("sub", category_id)})
    return frozenset({("cat", category_id)})


def _row(state: LedgerState, view: CategoryView, progress: GoalProgress) -> BudgetRow:
    category_id = progress.goal.category_id
    assert category_id is not None                                  # a budget is always on a category
    allowance = progress.allowance
    elapsed = progress.elapsed
    pace = float(elapsed) if elapsed is not None and 0 < elapsed < 1 else None
    remaining = progress.remaining
    left = f"{fmt_money(remaining)} left" if remaining >= 0 else f"{fmt_money(-remaining)} over"
    detail = f"{fmt_money(progress.viewed)} of {fmt_money(allowance)}"
    if progress.standing is Standing.AT_RISK and elapsed:
        detail += f" · on pace for {fmt_money(progress.viewed / elapsed)}"
    if progress.household != progress.viewed:
        detail += f" · household {fmt_money(progress.household)}"
    return BudgetRow(_name(view, category_id), float(progress.used), float(progress.household / allowance), pace,
                     left, detail, _keys(state, category_id), _TONES[progress.standing])


def budget_rows(state: Optional[LedgerState], everything: Iterable[Entry], viewed: Iterable[Entry], span: Optional[Span],
                as_of: date, order: Order = Order.MOST_USED) -> Optional[list[BudgetRow]]:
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
        The range of the date filter; every goal is turned into the dollars of this span.
    as_of : date
        The day that counts as today; the part of the span that is over sets the pace.
    order : Order
        ``MOST_USED`` puts the budget with the largest share used first (the passed ones lead), ``CATEGORY`` orders by
        the path of the category.

    Returns
    -------
    Optional[list[BudgetRow]]
        ``None`` when there is no project or no span to measure. An empty list when no budget is set.
    """
    if state is None or span is None:
        return None
    view = CategoryView(state)
    found = budget_progress(state, everything, viewed, span, as_of)
    if order is Order.MOST_USED:
        found = sorted(found, key=lambda p: p.used, reverse=True)           # a stable sort: a tie keeps the path order
    return [_row(state, view, p) for p in found]


__all__ = ["BudgetRow", "ORDERS", "Order", "budget_rows"]
