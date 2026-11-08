"""
budgie/gui/logic/stat_changes.py

What the stat cards of the Overview say about how their figure moved, without Qt: for Income, Expenses and Net the
change against the matching part of the span before, and whether the change is good news. (Savings has none: its card adds
the entries up with their signs, and the comparison counts the money that moved either way, as the chart does; the two
would disagree.)
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum
from typing import Optional

from budgie.analysis.compare import Delta, compare
from budgie.analysis.entries import Entry
from budgie.analysis.span import Span
from budgie.gui.logic.money import fmt_money
from budgie.gui.logic.period_choice import DataSpan, compared_with


class Tone(Enum):
    """How a figure reads: more income is good, more expenses are not; a figure that needs a look is a warning."""
    GOOD = "good"
    BAD = "bad"
    NEUTRAL = "neutral"
    WARN = "warn"


@dataclass(frozen=True)
class StatChange:
    """How one figure moved.

    Attributes
    ----------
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

    before: str
    arrow: str
    change: str
    tone: Tone


@dataclass(frozen=True)
class StatChanges:
    """The change of every stat card.

    Attributes
    ----------
    against : str
        What the span is compared with, in words (``"February 2026"``, ``"the first 12 days of February 2026"``).
    rows : dict[str, StatChange]
        By the name of the stat card: ``"Income"``, ``"Expenses"``, ``"Net"``.
    """

    against: str
    rows: dict[str, StatChange]


def percent_text(ratio: Decimal) -> str:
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
    return amount if ratio is None else f"{amount} · {percent_text(ratio)}"


def _change(delta: Delta, higher_is_better: bool, signed: bool = False) -> StatChange:
    difference = delta.difference
    if difference == 0:
        tone, arrow = Tone.NEUTRAL, ""
    else:
        tone = Tone.GOOD if (difference > 0) == higher_is_better else Tone.BAD
        arrow = "▲" if difference > 0 else "▼"
    return StatChange(f"was {fmt_money(delta.before, signed=signed)}", arrow, change_text(delta), tone)


def can_compare(span: Optional[Span], data_span: DataSpan, as_of: date) -> bool:
    """Whether a range has a span before it to be compared with.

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
    bool
        ``False`` with no data, for a period that has not begun and for a period whose matching span before ends ahead
        of the first day of data (the whole data is one: nothing lies before it).
    """
    if span is None or data_span is None:
        return False
    before = span.previous_like(as_of)
    return before is not None and before.last >= data_span[0]


def stat_changes(undated: Iterable[Entry], span: Optional[Span], data_span: DataSpan,
                 as_of: date) -> Optional[StatChanges]:
    """How the figures of the stat cards moved against the matching part of the span before.

    Parameters
    ----------
    undated : Iterable[Entry]
        The entries that every filter but the dates lets through.
    span : Optional[Span]
        The range of the date filter.
    data_span : Optional[tuple[date, date]]
        The first and last day with data, or ``None``.
    as_of : date
        The day that counts as today; a period that is not over is compared up to this day.

    Returns
    -------
    Optional[StatChanges]
        ``None`` when the range cannot be compared (see ``can_compare``). A rise of income or net is good, a rise of
        expenses is bad.
    """
    if span is None or not can_compare(span, data_span, as_of):
        return None
    comparison = compare(undated, span, as_of)
    against = compared_with(span.first, span.last, data_span, as_of)
    if comparison is None or against is None:
        return None
    return StatChanges(against, {
        "Income": _change(comparison.income, higher_is_better=True),
        "Expenses": _change(comparison.expenses, higher_is_better=False),
        "Net": _change(comparison.net, higher_is_better=True, signed=True),
    })


__all__ = ["StatChange", "StatChanges", "Tone", "can_compare", "change_text", "percent_text", "stat_changes"]
