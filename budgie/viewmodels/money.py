"""
budgie/viewmodels/money.py

How a whole-dollar amount is written on the cards and charts, without any Qt.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Union


def fmt_money(value: Union[float, Decimal], signed: bool = False) -> str:
    """Format a dollar amount; ``signed`` prefixes +/− on non-zero values.

    Parameters
    ----------
    value : float or Decimal
        The amount.
    signed : bool
        Whether to put ``+`` or ``-`` before a value that is not zero.

    Returns
    -------
    str
        For example ``"$1,234"`` or ``"-$30"``; cents are rounded away.
    """
    prefix = ""
    if signed and round(value, 2) != 0:
        prefix = "+" if value > 0 else "-"
    return f"{prefix}${abs(value):,.0f}"


def fmt_cents(value: Union[float, Decimal]) -> str:
    """Format the amount of one transaction: sign, dollar sign and cents, unlike the rounded headline figures.

    Parameters
    ----------
    value : float or Decimal
        The amount; zero and positive amounts get ``+``.

    Returns
    -------
    str
        For example ``"-$2.50"`` or ``"+$1,000.00"``.
    """
    return f"{'-' if value < 0 else '+'}${abs(value):,.2f}"


def fmt_money_short(value: float) -> str:
    """Abbreviated dollar amount for chart axes ($950, $1.2k, $3.4M)."""
    v = abs(value)
    if v >= 1_000_000:
        return f"${v / 1_000_000:.1f}M"
    if v >= 1_000:
        return f"${v / 1_000:.1f}k"
    return f"${v:,.0f}"


__all__ = ["fmt_cents", "fmt_money", "fmt_money_short"]
