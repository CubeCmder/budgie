"""
budgie/gui/logic/presentation.py

How the pages word what ``budgie.analysis`` knows about a transaction: the source badge (the pill text moved to
``budgie.viewmodels.presentation``).
No Qt in it, so the wording can be tested.
"""
from __future__ import annotations

from budgie.analysis.entries import Entry
from budgie.viewmodels.presentation import pill_text      # moved: the viewmodels word an entry now; kept for the pages

__all__ = ["pill_text", "source_badge"]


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
