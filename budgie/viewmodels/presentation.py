"""
budgie/viewmodels/presentation.py

How what ``budgie.analysis`` knows about a transaction is worded, for every front end.
"""
from __future__ import annotations

from budgie.analysis.entries import Entry


def pill_text(entry: Entry) -> str:
    """The text of the card's category pill: the path without the type (the bubble carries it).

    Parameters
    ----------
    entry : Entry
        The transaction.

    Returns
    -------
    str
        ``"Food › Groceries"``, ``"Food"``, ``"Expense"`` for a type, or ``"Uncategorized"``.
    """
    if entry.target is None:
        return "Uncategorized"
    parts = entry.path[1:] if len(entry.path) > 1 else entry.path
    return " › ".join(parts)


__all__ = ["pill_text"]
