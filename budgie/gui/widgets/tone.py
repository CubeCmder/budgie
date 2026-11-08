"""
budgie/gui/widgets/tone.py

The colour of a figure: green for good news, coral for bad news, amber for what needs a look, muted for no change.
"""
from __future__ import annotations

from budgie.gui.app import BudgieApp
from budgie.gui.logic.stat_changes import Tone


def tone_color(tone: Tone) -> str:
    """The colour of a change or of a figure that is measured against a limit.

    Parameters
    ----------
    tone : Tone
        Whether it is good news, bad news, a warning or neither.

    Returns
    -------
    str
        A colour of the palette (``"#rrggbb"``).
    """
    p = BudgieApp.instance().palette
    return {Tone.GOOD: p.income, Tone.BAD: p.expense, Tone.NEUTRAL: p.text_muted, Tone.WARN: p.amber}[tone]


__all__ = ["tone_color"]
