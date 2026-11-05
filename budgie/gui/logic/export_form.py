"""
budgie/gui/logic/export_form.py

The Export page without any Qt: how the filter panel and the "include" boxes become an ``ExportSelection``, and the words
of the summary. The page filters with the same panel as the Ledger, so its choice is a ``FilterState``; ``scope_of`` turns
that into a ``Scope``, and the export derives the transactions, the accounts and the categories from it.
"""
from __future__ import annotations

from dataclasses import dataclass, replace

from budgie.analysis.scope import Scope
from budgie.gui.logic.filter_state import FilterState, scope_of
from budgie.gui.logic.saved_filter import Universe
from budgie.gui.logic.text import plural
from budgie.interchange.exporter import ExportCounts, ExportSelection


@dataclass(frozen=True)
class Include:
    """What comes with the part of the ledger that the filter picks (the "include" boxes of the page).

    Attributes
    ----------
    transactions : bool
        The transactions. Without them the export holds the accounts, categories and rules only.
    categorizations : bool
        The category of each transaction.
    rules : bool
        The rules of the categories.
    groups : bool
        The groups, with the members that are left.
    goals : bool
        The goals of the categories and groups that are exported.
    """

    transactions: bool = True
    categorizations: bool = True
    rules: bool = True
    groups: bool = True
    goals: bool = True


def export_scope(state: FilterState, universe: Universe) -> Scope:
    """The scope of a filter, without the limits that limit nothing.

    The panel always reports the first and last day and the lowest and highest amount of the data, also when the person
    left them alone. As limits they would keep nothing out, but they would make the export a copy of the ledger built
    transaction by transaction instead of the ledger itself.

    Parameters
    ----------
    state : FilterState
        What the panel holds.
    universe : Universe
        What the ledger holds now: the span of its dates and the range of its amounts.

    Returns
    -------
    Scope
        One criterion for each dimension that really narrows.
    """
    first, last = universe.dates if universe.dates else (None, None)
    low, high = universe.amounts if universe.amounts else (None, None)
    return scope_of(replace(
        state,
        date_from=None if state.date_from == first else state.date_from,
        date_to=None if state.date_to == last else state.date_to,
        amount=None if state.amount in (None, (low, high)) else state.amount,
    ))


def to_selection(state: FilterState, universe: Universe, include: Include) -> ExportSelection:
    """The selection that the panel and the boxes describe.

    Parameters
    ----------
    state : FilterState
        What the filter panel holds.
    universe : Universe
        What the ledger holds now (see ``export_scope``).
    include : Include
        The "include" boxes.

    Returns
    -------
    ExportSelection
        What to take.
    """
    return ExportSelection(
        scope=export_scope(state, universe),
        keep_transactions=include.transactions,
        keep_categorizations=include.categorizations,
        keep_rules=include.rules,
        keep_groups=include.groups,
        keep_goals=include.goals,
    )


def count_lines(counts: ExportCounts) -> list[str]:
    """The lines that say what the export holds, one for each kind that is not empty.

    Parameters
    ----------
    counts : ExportCounts
        What the export holds.

    Returns
    -------
    list[str]
        For example ``["2 persons", "3 accounts", "120 transactions"]``; an empty list when there is nothing.
    """
    kinds = (
        (counts.persons, "person", "persons"), (counts.accounts, "account", "accounts"),
        (counts.transactions, "transaction", "transactions"), (counts.categories, "category", "categories"),
        (counts.categorizations, "categorization", "categorizations"), (counts.rules, "rule", "rules"),
        (counts.groups, "group", "groups"), (counts.memberships, "group membership", "group memberships"),
        (counts.goals, "goal", "goals"),
    )
    return [plural(n, one, many) for n, one, many in kinds if n]


def default_file_name(project_name: str) -> str:
    """The name the save dialog starts with.

    Parameters
    ----------
    project_name : str
        The name of the open project (no folder, no suffix).

    Returns
    -------
    str
        For example ``"household - part"``, without a suffix.
    """
    return f"{project_name} - part"


__all__ = ["Include", "count_lines", "default_file_name", "export_scope", "to_selection"]
