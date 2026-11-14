"""
budgie/gui/logic/set_summary.py

The line that says which set of transactions a page studies and what it adds up to, without any Qt.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from budgie.analysis import measures
from budgie.analysis.entries import Entry
from budgie.gui.logic.text import plural
from budgie.ledger.records.categories import CategoryType


@dataclass(frozen=True)
class SetSummary:
    """The transactions that pass the filter, added up.

    Attributes
    ----------
    shown : int
        Transactions that pass the filter.
    total : int
        Transactions of the ledger.
    income, expenses, savings : Decimal
        What each cash-flow bucket counts for (``FlowTotals.counted``), as magnitudes: the figures of the stat cards.
    net : Decimal
        Income less expenses; savings and transfers are left out, as on the Dashboard.
    """

    shown: int
    total: int
    income: Decimal
    expenses: Decimal
    savings: Decimal
    net: Decimal

    @property
    def filtered(self) -> bool:
        """Whether the filter leaves some transactions out."""
        return self.shown != self.total


def summarize_set(shown: list[Entry], total: int) -> SetSummary:
    """Add up the transactions that pass the filter.

    Parameters
    ----------
    shown : list[Entry]
        The entries that pass the filter.
    total : int
        How many entries the ledger has.

    Returns
    -------
    SetSummary
        The count and the sums of the set.
    """
    totals = measures.flow_totals(shown)
    return SetSummary(len(shown), total, totals.counted(CategoryType.Income), totals.counted(CategoryType.Expense),
                      totals.counted(CategoryType.Savings), totals.net)


def money(value: Decimal, signed: bool = False) -> str:
    """A whole-dollar amount; ``signed`` puts +/− before a value that is not zero."""
    sign = ""
    if signed and round(value, 2) != 0:
        sign = "+" if value > 0 else "−"
    return f"{sign}${abs(value):,.0f}"


def set_text(summary: SetSummary) -> str:
    """The words of the line.

    Parameters
    ----------
    summary : SetSummary
        What the filter lets through.

    Returns
    -------
    str
        For example ``"142 of 1,204 transactions · Income $9,400 · Expenses $7,120 · Net +$2,280"``. The expenses are
        shown without a sign, as on the Dashboard. Savings show only when there are some.
    """
    count = f"{summary.shown:,} of {summary.total:,}" if summary.filtered else f"{summary.shown:,}"
    parts = [plural(summary.shown, "transaction", text=count),
             f"Income {money(summary.income)}", f"Expenses {money(summary.expenses)}"]
    if summary.savings:
        parts.append(f"Savings {money(summary.savings)}")
    parts.append(f"Net {money(summary.net, signed=True)}")
    return " · ".join(parts)


__all__ = ["SetSummary", "money", "set_text", "summarize_set"]
