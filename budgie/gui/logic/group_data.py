"""
budgie/gui/logic/group_data.py

Every number on the Groups page and on the dashboard note about hidden groups, without any Qt.
It reuses the dashboard's own arithmetic (``flow_totals``, ``periodize``), so a group's Income and
Expenses are worked out the same way as the dashboard's.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Optional

from budgie.analysis.aggregate import Period
from budgie.analysis.measures import FlowTotals, flow_totals
from budgie.gui.logic import dashboard_data as data
from budgie.analysis.entries import Entry
from budgie.ledger.grouping import hidden_transactions
from budgie.ledger.ids import GroupId, TransactionId
from budgie.ledger.records.groups import GroupRecord
from budgie.ledger.state import LedgerState


@dataclass(frozen=True)
class GroupLine:
    """One group in the list on the left of the Groups page.

    Attributes
    ----------
    group : GroupRecord
        The group.
    count : int
        Transactions in it.
    total : float
        The signed sum of their amounts (money out is negative).
    """

    group: GroupRecord
    count: int
    total: float


@dataclass(frozen=True)
class GroupSummary:
    """Everything the page shows about one group.

    Attributes
    ----------
    group : GroupRecord
        The group.
    rows : tuple[Entry, ...]
        Its transactions, newest first.
    totals : FlowTotals
        Signed sums and counts by category type (Income, Expense, Savings, Transfer), worked out like the
        dashboard's. Uncategorized transactions count as Income or Expense by their sign.
    first, last : date or None
        The dates of the oldest and the newest transaction (``None`` when the group is empty).
    months : list[tuple[str, tuple[float, float, float]]]
        ``(month, (income, expenses, savings))`` as magnitudes, oldest first, for the chart.
    """

    group: GroupRecord
    rows: tuple[Entry, ...]
    totals: FlowTotals
    first: Optional[date]
    last: Optional[date]
    months: list[tuple[str, tuple[float, float, float]]]

    @property
    def count(self) -> int:
        """Transactions in the group."""
        return len(self.rows)

    @property
    def total(self) -> float:
        """The signed sum of every amount in the group, whatever its type."""
        return sum(float(row.txn.amount) for row in self.rows)


def summarize(group: GroupRecord, rows: list[Entry], members: frozenset[TransactionId]) -> GroupSummary:
    """Work out what the page shows for a group.

    Parameters
    ----------
    group : GroupRecord
        The group.
    rows : list[Entry]
        Every transaction row of the project (``build_entries``); the members are picked out of it.
    members : frozenset[TransactionId]
        The ids of the transactions in the group (``budgie.ledger.grouping.members_of``).

    Returns
    -------
    GroupSummary
        Rows newest first, totals by category type, the date span and the monthly series.
    """
    mine = sorted((r for r in rows if r.txn.id in members), key=lambda r: (r.txn.date, str(r.txn.id)), reverse=True)
    dates = [r.txn.date.date() for r in mine]
    return GroupSummary(
        group, tuple(mine), flow_totals(mine),
        min(dates) if dates else None, max(dates) if dates else None,
        data.periodize(mine, Period.MONTH.value),
    )


def group_lines(state: LedgerState, rows: list[Entry]) -> list[GroupLine]:
    """The list of groups with their sizes, by name.

    Parameters
    ----------
    state : LedgerState
        The ledger.
    rows : list[Entry]
        Every transaction row of the project.

    Returns
    -------
    list[GroupLine]
        One per group, sorted by name (ignoring case).
    """
    count: dict[GroupId, int] = {}
    total: dict[GroupId, float] = {}
    amounts = {row.txn.id: float(row.txn.amount) for row in rows}
    for membership in state.memberships.values():
        if membership.transaction_id in amounts:
            count[membership.group_id] = count.get(membership.group_id, 0) + 1
            total[membership.group_id] = total.get(membership.group_id, 0.0) + amounts[membership.transaction_id]
    lines = [GroupLine(g, count.get(g.id, 0), total.get(g.id, 0.0)) for g in state.groups.values()]
    return sorted(lines, key=lambda line: line.group.name.lower())


def without_hidden(state: LedgerState, rows: list[Entry]) -> tuple[list[Entry], int]:
    """Take out the rows the dashboard leaves out of its totals.

    Parameters
    ----------
    state : LedgerState
        The ledger (it knows which groups are hidden).
    rows : list[Entry]
        The rows in scope.

    Returns
    -------
    tuple[list[Entry], int]
        The rows that count, and how many were left out.
    """
    hidden = hidden_transactions(state)
    if not hidden:
        return rows, 0
    kept = [row for row in rows if row.txn.id not in hidden]
    return kept, len(rows) - len(kept)
