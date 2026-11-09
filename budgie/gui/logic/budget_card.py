"""
budgie/gui/logic/budget_card.py

What the "Budget" card says, without Qt: one row for each budget (a cap on an expense category), how much of it is used
up, where the pace of the span stands, and the words and tone of each. A budget holds the budgets below it as the rows
that open under it; a budget for all expenses is a total and stands apart above the rest.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date
from enum import Enum
from typing import Optional

from budgie.analysis.aggregate import Period
from budgie.analysis.entries import CategoryView, Entry
from budgie.analysis.goal_progress import BudgetNode, GoalProgress, Standing, budget_tree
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
        The spending against the allowance (``"$212 of $300"``), then, where it applies, the period it counts when that is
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
    first = window.first
    if window.unit is Period.YEAR:
        name = str(first.year)
    elif window.unit is Period.QUARTER:
        name = f"Q{(first.month - 1) // 3 + 1} {first.year}"
    else:
        name = first.strftime("%B %Y")
    through = progress.through
    if through is None or through >= window.last:
        return name
    return f"{name} so far" if through >= as_of else f"{name} to {through.strftime('%b')} {through.day}"


def _keys(state: LedgerState, category_id: CategoryId) -> frozenset[object]:
    """The filter keys of the category and everything below it (the roll-up vocabulary of the filter)."""
    record = state.categories[category_id]
    if record.level is CategoryLevel.One:
        return frozenset({("type", record.name)})
    if record.level is CategoryLevel.Three:
        return frozenset({("sub", category_id)})
    return frozenset({("cat", category_id)})


def _sorted(nodes: Iterable[BudgetNode], order: Order) -> list[BudgetNode]:
    """Budgets of one level in the order asked for; the tree gives them by the path of the category."""
    if order is Order.MOST_USED:
        return sorted(nodes, key=lambda node: node.progress.used, reverse=True)    # a stable sort: a tie keeps the path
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
        and how many more are in trouble. ``("", Tone.NEUTRAL)`` when none is.
    """
    trouble = [row for row in children if row.tone in (Tone.BAD, Tone.WARN)]
    if not trouble:
        return "", Tone.NEUTRAL
    worst = next((row for row in trouble if row.tone is Tone.BAD), trouble[0])
    text = f"{worst.name} {'over' if worst.tone is Tone.BAD else 'at risk'}"
    if len(trouble) > 1:
        text += f" +{len(trouble) - 1}"
    return text, worst.tone


def _row(state: LedgerState, view: CategoryView, node: BudgetNode, above: int, order: Order, span: Span,
         as_of: date) -> BudgetRow:
    """The row of a budget with the rows inside it; ``above`` is the length of the path of the budget it is inside."""
    progress = node.progress
    category_id = progress.goal.category_id
    assert category_id is not None                                  # a budget is always on a category
    depth = len(view.path(category_id))
    children = tuple(_row(state, view, child, depth, order, span, as_of) for child in _sorted(node.children, order))
    note, note_tone = _note(children)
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
        The range of the date filter. A budget of a shorter or equal unit is turned into the dollars of this range; one of
        a longer unit is followed over its own period (see ``goal_window``). A free range, which is not one whole week,
        month, quarter or year, follows none.
    as_of : date
        The day that counts as today; the part of the period that is over sets the pace.
    order : Order
        ``MOST_USED`` puts the budget with the largest share used first (the passed ones lead), ``CATEGORY`` orders by
        the path of the category. It orders the rows inside every budget too.

    Returns
    -------
    Optional[list[BudgetRow]]
        ``None`` when there is no project or no span to measure. An empty list when no budget is set or the range is
        free (``empty_message`` says which). A budget for all
        expenses comes first, as a total with no rows inside it (``total``); the budgets that it holds follow at the
        top level, so rows nest one level at most (a category and its subcategories).
    """
    if state is None or span is None:
        return None
    view = CategoryView(state)
    rows: list[BudgetRow] = []
    for node in _sorted(budget_tree(state, everything, viewed, span, as_of), order):
        row = _row(state, view, node, 1, order, span, as_of)
        if state.categories[row.id].level is CategoryLevel.One:
            rows.append(replace(row, children=(), note="", note_tone=Tone.NEUTRAL, total=True))
            rows.extend(row.children)
        else:
            rows.append(row)
    return rows


def empty_message(state: Optional[LedgerState], span: Optional[Span], rows: Optional[list[BudgetRow]]) -> str:
    """What the card says in place of the rows, when there are none.

    Parameters
    ----------
    state : Optional[LedgerState]
        The ledger; ``None`` while no project is open.
    span : Optional[Span]
        The range of the date filter.
    rows : Optional[list[BudgetRow]]
        What ``budget_rows`` gave.

    Returns
    -------
    str
        A sentence that says why there is nothing and what to do. Empty when there are rows.
    """
    if rows is None:
        return "Nothing to measure yet: no project is open, or it has no transactions."
    if rows:
        return ""
    if span is not None and span.unit is None:
        return "Budgets are followed over a week, a month, a quarter or a year. Pick one of those in the date selector."
    return "No expense budget yet. Give an expense category a goal on the Categories page to follow it here."


__all__ = ["BudgetRow", "ORDERS", "Order", "budget_rows", "empty_message"]
