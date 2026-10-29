"""
budgie/gui/logic/presentation.py

How the pages word what ``budgie.analysis`` knows about a transaction: the pill text and the source badge.
No Qt in it, so the wording can be tested.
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


def source_badge(entry: Entry) -> tuple[str, str]:
    """``(QSS role, label)`` of the card's source badge.

    Parameters
    ----------
    entry : Entry
        The transaction.

    Returns
    -------
    tuple[str, str]
        ``("badge-review", "REVIEW")`` when it is not filed, ``("badge-manual", "MANUAL")`` for a hand-made or
        imported categorization and ``("badge-auto", "AUTO")`` otherwise.
    """
    if entry.target is None or entry.categorization is None:
        return "badge-review", "REVIEW"
    if entry.categorization.source.is_manual:
        return "badge-manual", "MANUAL"
    return "badge-auto", "AUTO"
