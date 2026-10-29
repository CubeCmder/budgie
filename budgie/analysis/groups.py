"""
budgie/analysis/groups.py

What a group of transactions adds up to: the list of groups with their sizes, and everything about one group. It
reuses the arithmetic of the dashboard (``flow_totals``, ``period_totals``), so a group's income and expenses are
worked out the same way as anywhere else. Which entries are in a group is ``Entry.groups``, so no membership list
is passed around.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Optional

from budgie.analysis.aggregate import Period, by_groups, group_by_each
from budgie.analysis.entries import Entry
from budgie.analysis.measures import FlowTotals, PeriodTotals, flow_totals, period_totals
from budgie.analysis.scope import InGroup, Scope
from budgie.ledger.records.groups import GroupRecord


@dataclass(frozen=True)
class GroupLine:
    """One group in a list of groups.

    Attributes
    ----------
    group : GroupRecord
        The group.
    count : int
        Transactions in it.
    total : Decimal
        The signed sum of their amounts (money out is negative).
    """

    group: GroupRecord
    count: int
    total: Decimal


@dataclass(frozen=True)
class GroupSummary:
    """Everything about one group.

    Attributes
    ----------
    group : GroupRecord
        The group.
    entries : tuple[Entry, ...]
        Its transactions, newest first.
    totals : FlowTotals
        Signed sums and counts by category type (Income, Expense, Savings, Transfer), worked out like the
        dashboard's. Uncategorized transactions count as Income or Expense by their sign.
    first, last : date or None
        The dates of the oldest and the newest transaction (``None`` when the group is empty).
    months : list[PeriodTotals]
        Income, expenses and savings for each month from the first to the last, as magnitudes.
    """

    group: GroupRecord
    entries: tuple[Entry, ...]
    totals: FlowTotals
    first: Optional[date]
    last: Optional[date]
    months: list[PeriodTotals]

    @property
    def count(self) -> int:
        """Transactions in the group."""
        return len(self.entries)

    @property
    def total(self) -> Decimal:
        """The signed sum of every amount in the group, whatever its type."""
        return sum((entry.txn.amount for entry in self.entries), Decimal(0))


def summarize(group: GroupRecord, entries: Iterable[Entry]) -> GroupSummary:
    """Work out what there is to say about a group.

    Parameters
    ----------
    group : GroupRecord
        The group.
    entries : Iterable[Entry]
        Every entry of the ledger; the members of the group are picked out of it.

    Returns
    -------
    GroupSummary
        The members newest first, totals by category type, the date span and the monthly series.
    """
    mine = sorted(Scope((InGroup(group.id),)).select(entries), key=lambda e: (e.txn.date, str(e.txn.id)), reverse=True)
    dates = [e.txn.date.date() for e in mine]
    return GroupSummary(
        group, tuple(mine), flow_totals(mine), min(dates) if dates else None, max(dates) if dates else None,
        period_totals(mine, Period.MONTH),
    )


def group_lines(groups: Iterable[GroupRecord], entries: Iterable[Entry]) -> list[GroupLine]:
    """The groups with their sizes.

    Parameters
    ----------
    groups : Iterable[GroupRecord]
        Every group of the ledger (``state.groups.values()``); a group with no transaction is listed too.
    entries : Iterable[Entry]
        Every entry of the ledger.

    Returns
    -------
    list[GroupLine]
        One per group, sorted by name (ignoring case).
    """
    totals = group_by_each(entries, by_groups)
    lines = []
    for group in groups:
        total = totals.get(group.id)
        lines.append(GroupLine(group, total.count if total else 0, total.amount if total else Decimal(0)))
    return sorted(lines, key=lambda line: line.group.name.lower())


__all__ = ["GroupLine", "GroupSummary", "group_lines", "summarize"]
