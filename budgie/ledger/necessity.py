"""Working with the label of a category, essential or discretionary: the change that sets it and the questions about it.

Everything here is pure. A *change* is a function ``LedgerState -> LedgerState`` for ``Session.preview`` and ``commit``; a
*question* reads a state.

**Where the label lives.** On the category record (``CategoryRecord.necessity``), on any level: a category, a
subcategory, or a type at the root. A category without a label of its own follows the nearest one above it that has one,
and a branch with no label anywhere is discretionary. So a label on "Food" covers "Groceries" and "Coffee", and a label on
"Coffee" overrides it for "Coffee" alone. Money filed at a category itself takes that category's label.

The label is about what a person spends, so a budget reads it for expenses. It is kept on every category all the same, so
that a category that changes its type, or an income budget that wants a meaning for it, needs no new field.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import Optional

from budgie.ledger.ids import CategoryId
from budgie.ledger.records.categories import Necessity
from budgie.ledger.state import LedgerState

Change = Callable[[LedgerState], LedgerState]

#: What a category counts as when neither it nor any category above it has a label.
DEFAULT = Necessity.DISCRETIONARY


def own_necessity(state: LedgerState, category_id: CategoryId) -> Optional[Necessity]:
    """The label put on a category itself.

    Parameters
    ----------
    state : LedgerState
        The ledger.
    category_id : CategoryId
        The category.

    Returns
    -------
    Optional[Necessity]
        The label, or ``None`` when the category has none of its own (or does not exist).
    """
    category = state.categories.get(category_id)
    return None if category is None else category.necessity


def necessity_of(state: LedgerState, category_id: CategoryId) -> Necessity:
    """The label that applies to a category: its own, else the nearest one above it, else the default.

    Parameters
    ----------
    state : LedgerState
        The ledger.
    category_id : CategoryId
        The category; one that does not exist is discretionary.

    Returns
    -------
    Necessity
        Never ``None``. Money filed at the category itself counts under this label.
    """
    category = state.categories.get(category_id)
    while category is not None:
        if category.necessity is not None:
            return category.necessity
        category = None if category.parent_id is None else state.categories.get(category.parent_id)
    return DEFAULT


def set_necessity(category_id: CategoryId, necessity: Optional[Necessity]) -> Change:
    """A change that puts a label on a category, or takes its own label off.

    Parameters
    ----------
    category_id : CategoryId
        The category; it must exist when the change runs.
    necessity : Optional[Necessity]
        The label, or ``None`` to leave the category with none of its own, so that it follows the category above.

    Returns
    -------
    Change
        ``LedgerState -> LedgerState``; the same state when the category already has this label of its own. Nothing else
        is touched: the categories below keep their own labels, and those without one follow the new label.

    Raises
    ------
    KeyError
        When the change runs, if the category does not exist.
    """
    def change(state: LedgerState) -> LedgerState:
        category = state.categories[category_id]
        if category.necessity == necessity:
            return state
        return state.with_categories([replace(category, necessity=necessity)])

    return change


def children_labelled_apart(state: LedgerState, category_id: CategoryId) -> tuple[CategoryId, ...]:
    """The categories directly below one whose label differs from the one that applies to it.

    Parameters
    ----------
    state : LedgerState
        The ledger.
    category_id : CategoryId
        The category.

    Returns
    -------
    tuple[CategoryId, ...]
        Its children whose label (``necessity_of``) is not the category's own, in id order so that the answer is the same on
        every run. Empty for a category whose children all follow it; this is the "split" a budget has to show under both
        labels.
    """
    here = necessity_of(state, category_id)
    return tuple(sorted((c.id for c in state.categories.values()
                         if c.parent_id == category_id and necessity_of(state, c.id) != here), key=str))


__all__ = ["DEFAULT", "children_labelled_apart", "necessity_of", "own_necessity", "set_necessity"]
