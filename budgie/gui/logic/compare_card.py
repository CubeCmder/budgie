"""
budgie/gui/logic/compare_card.py

What the "Compared with before" card says, without Qt: a row for each figure (income, expenses, net) with the change
against the matching part of the span before, whether the change is good news, and the message for when there is
nothing to compare with.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum
from typing import Optional

from budgie.analysis.compare import Comparison, Delta
from budgie.analysis.span import Span
from budgie.gui.logic.money import fmt_money
from budgie.gui.logic.period_choice import Choice, DataSpan, choice_of


class Tone(Enum):
    """How a change reads: more income is good, more expenses are not."""
    GOOD = "good"
    BAD = "bad"
    NEUTRAL = "neutral"


@dataclass(frozen=True)
class CompareRow:
    """One figure of the card.

    Attributes
    ----------
    name : str
        ``"Income"``, ``"Expenses"`` or ``"Net"``.
    now : str
        The figure for the span, in dollars.
    before : str
        The figure for the span before, with its lead (``"was $4,000"``).
    arrow : str
        ``"▲"`` when the figure grew, ``"▼"`` when it fell, empty when it did not change.
    change : str
        The change in dollars and as a share of the figure before (``"+$200 · +5.0%"``); no share when the figure before
        was zero; ``"no change"`` when nothing moved.
    tone : Tone
        Whether the change is good news.
    """

    name: str
    now: str
    before: str
    arrow: str
    change: str
    tone: Tone


def _percent(ratio: Decimal) -> str:
    """A share with its sign: one decimal under ten percent, none above (``+5.2%``, ``-12%``)."""
    pct = ratio * 100
    shown = f"{abs(pct):.1f}" if abs(pct) < 10 else f"{abs(pct):.0f}"
    return f"{'+' if pct > 0 else '-'}{shown}%"


def change_text(delta: Delta) -> str:
    """The change of a figure in words.

    Parameters
    ----------
    delta : Delta
        The figure now and before.

    Returns
    -------
    str
        ``"+$200 · +5.0%"``; only the amount when the figure before was zero; ``"no change"`` when it is the same.
    """
    if delta.difference == 0:
        return "no change"
    amount = fmt_money(delta.difference, signed=True)
    ratio = delta.ratio
    return amount if ratio is None else f"{amount} · {_percent(ratio)}"


def _row(name: str, delta: Delta, higher_is_better: bool, signed: bool = False) -> CompareRow:
    difference = delta.difference
    if difference == 0:
        tone, arrow = Tone.NEUTRAL, ""
    else:
        tone = Tone.GOOD if (difference > 0) == higher_is_better else Tone.BAD
        arrow = "▲" if difference > 0 else "▼"
    return CompareRow(name, fmt_money(delta.now, signed=signed), f"was {fmt_money(delta.before, signed=signed)}", arrow,
                      change_text(delta), tone)


def compare_rows(comparison: Comparison) -> list[CompareRow]:
    """The rows of the card: income, expenses and net.

    Parameters
    ----------
    comparison : Comparison
        A span against the one before it (``analysis.compare.compare``).

    Returns
    -------
    list[CompareRow]
        Three rows, in that order. A rise of income or of net is good, a rise of expenses is bad.
    """
    return [
        _row("Income", comparison.income, higher_is_better=True),
        _row("Expenses", comparison.expenses, higher_is_better=False),
        _row("Net", comparison.net, higher_is_better=True, signed=True),
    ]


def _long_day(day: date) -> str:
    """``January 2, 2026`` (no zero padding, so no platform-specific format code)."""
    return f"{day.strftime('%B')} {day.day}, {day.year}"


def nothing_to_compare(span: Optional[Span], data_span: DataSpan, as_of: date) -> Optional[str]:
    """Why a range cannot be compared, or ``None`` when it can.

    Parameters
    ----------
    span : Optional[Span]
        The range of the filter; ``None`` when the ledger has no data to fill it in.
    data_span : Optional[tuple[date, date]]
        The first and last day with data, or ``None``.
    as_of : date
        The day that counts as today.

    Returns
    -------
    Optional[str]
        A sentence for the card to show in place of the figures; ``None`` when there are figures to show.
    """
    if span is None or data_span is None:
        return "There are no transactions to compare."
    if choice_of(span.first, span.last, data_span) is Choice.ALL:
        return "Pick a week, month, quarter or year to compare it with the one before."
    before = span.previous_like(as_of)
    if before is None:
        return "This period has not started yet."
    if before.last < data_span[0]:
        return f"The ledger starts on {_long_day(data_span[0])}, so nothing lies before this period."
    return None


__all__ = ["CompareRow", "Tone", "change_text", "compare_rows", "nothing_to_compare"]
