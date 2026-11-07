"""
budgie/gui/logic/filter_state.py

What the filter panel holds, and how it becomes a ``Scope``. No Qt: the Transactions and Dashboard pages share it,
and the panel only has to fill a ``FilterState``.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from typing import Optional

from budgie.ledger.ids import GroupId

from budgie.analysis.entries import Entry, Status
from budgie.analysis.scope import (
    AmountBetween, Criterion, DateRange, HasStatus, InAccounts, InCategories, InGroups, Scope, TextContains,
)
from budgie.analysis.span import Span


@dataclass
class FilterState:
    """Snapshot of every filter dimension. ``None`` means no filtering on that dimension.

    Attributes
    ----------
    search : str
        Text to find in the description or merchant, lower case. Empty for no search.
    date_from, date_to : date or None
        First and last UTC day, both included.
    accounts : set or None
        Account ids. The panel groups the accounts by person, so a person is a set of accounts.
    statuses : set or None
        Review classes (``Status`` values).
    amount : tuple[float, float] or None
        Lowest and highest signed amount, as the slider reports them.
    categories : set or None
        Category bucket keys (``Entry.filter_key``).
    groups : frozenset[GroupId] or None
        The groups that are shown (a transaction in one of them passes); ``None`` for every group.
    ungrouped : bool
        Whether the transactions that are in no group are shown.
    """

    search: str = ""
    date_from: Optional[date] = None
    date_to: Optional[date] = None
    accounts: Optional[set] = None
    statuses: Optional[set] = None
    amount: Optional[tuple[float, float]] = None
    categories: Optional[set] = None
    groups: Optional[frozenset[GroupId]] = None
    ungrouped: bool = True


def scope_of(state: FilterState) -> Scope:
    """The scope that a filter snapshot describes.

    Parameters
    ----------
    state : FilterState
        The snapshot of the panel.

    Returns
    -------
    Scope
        One criterion for each dimension that filters; the empty scope when none does.
    """
    criteria: list[Criterion] = []
    if state.search:
        criteria.append(TextContains(state.search))
    if state.date_from is not None or state.date_to is not None:
        criteria.append(DateRange(state.date_from, state.date_to))
    if state.accounts is not None:
        criteria.append(InAccounts(frozenset(state.accounts)))
    if state.statuses is not None:
        criteria.append(HasStatus(frozenset(Status(s) for s in state.statuses)))
    if state.amount is not None:
        # repr gives the shortest text that reads back as the same float, so 12.34 stays 12.34 (not 12.3399...).
        criteria.append(AmountBetween(Decimal(repr(state.amount[0])), Decimal(repr(state.amount[1]))))
    if state.categories is not None:
        criteria.append(InCategories(frozenset(state.categories)))
    if state.groups is not None or not state.ungrouped:
        criteria.append(InGroups(state.groups, state.ungrouped))
    return Scope(tuple(criteria))


def undated_scope(state: FilterState) -> Scope:
    """The scope of a filter with its dates left out: what a comparison of two spans cuts by span itself."""
    return scope_of(replace(state, date_from=None, date_to=None))


def data_span(entries: Iterable[Entry]) -> Optional[tuple[date, date]]:
    """The first and the last day (UTC) that the entries have; ``None`` when there are none."""
    days = [entry.txn.date.date() for entry in entries]
    return (min(days), max(days)) if days else None


def span_of(state: FilterState, data: Optional[tuple[date, date]]) -> Optional[Span]:
    """The closed range of days that the dates of a filter stand for; an open end is filled in from ``data``."""
    return DateRange(state.date_from, state.date_to).resolve(data)
