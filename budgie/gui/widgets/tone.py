"""
budgie/gui/widgets/tone.py

The colour of a change: green for good news, coral for bad news, muted for no change.
"""
from __future__ import annotations

from budgie.gui.app import BudgieApp
from budgie.gui.logic.stat_changes import Tone


def tone_color(tone: Tone) -> str:
    """The text colour of a change.

    Parameters
    ----------
    tone : Tone
        Whether the change is good news.

    Returns
    -------
    str
        A colour of the palette (``"#rrggbb"``).
    """
    p = BudgieApp.instance().palette
    return {Tone.GOOD: p.income, Tone.BAD: p.expense, Tone.NEUTRAL: p.text_muted}[tone]


__all__ = ["tone_color"]
