"""
budgie/gui/logic/saved_filter.py

How a filter is kept as text, and how it is read back. No Qt.

A kept filter says what the user *took away*, not what the user left in: the accounts, statuses, categories and groups
that are unchecked, and the dates and amounts only when the user narrowed them. Read back against the ledger as it is
then, a new account, group or category is in the filter, a date that was the end of the data follows the new end, and
an id that no longer exists is dropped. A filter kept in January therefore does not hide what arrives in February.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from typing import Any, Optional
from uuid import UUID

from budgie.gui.logic.filter_state import FilterState

#: The version of the text; a file with another version is read as no filter.
FORMAT = 1


@dataclass(frozen=True)
class Universe:
    """Everything a filter can pick from, as the ledger is now.

    Attributes
    ----------
    accounts : frozenset
        Every account id.
    statuses : frozenset
        Every review class the panel offers (``Status`` values).
    categories : frozenset
        Every leaf key of the category tree (``Entry.filter_key`` values).
    groups : frozenset
        Every group id.
    dates : tuple[date, date] or None
        First and last day of the data; ``None`` when there are no transactions.
    amounts : tuple[float, float] or None
        Lowest and highest amount of the data; ``None`` when there are no transactions.
    """

    accounts: frozenset
    statuses: frozenset
    categories: frozenset
    groups: frozenset
    dates: Optional[tuple[date, date]] = None
    amounts: Optional[tuple[float, float]] = None


def _key_out(key: Any) -> Any:
    """A category key as JSON: ``"uncat"``, or a list ``[kind, id or name]``."""
    if isinstance(key, tuple):
        return [key[0], str(key[1])]
    return key


def _key_in(raw: Any) -> Any:
    """The category key that ``_key_out`` made; a ``cat`` or ``sub`` key gets its UUID back."""
    if isinstance(raw, list):
        kind, value = raw
        return (kind, value if kind == "type" else UUID(value))
    return raw


def _off(chosen: Optional[set], everything: frozenset) -> list:
    """What is not chosen. ``None`` (no filtering on the dimension) takes away nothing."""
    return [] if chosen is None else [item for item in everything if item not in chosen]


def encode(state: FilterState, universe: Universe) -> str:
    """The text that keeps a filter.

    Parameters
    ----------
    state : FilterState
        What the panel holds.
    universe : Universe
        What the ledger holds now; a date or an amount at the end of its span is kept as "no limit".

    Returns
    -------
    str
        JSON. The lists are sorted, so the same filter always gives the same text.
    """
    first, last = universe.dates if universe.dates else (None, None)
    low, high = universe.amounts if universe.amounts else (None, None)
    amount = state.amount
    data = {
        "format": FORMAT,
        "search": state.search,
        "date_from": None if state.date_from in (None, first) else state.date_from.isoformat(),
        "date_to": None if state.date_to in (None, last) else state.date_to.isoformat(),
        "amount_min": None if amount is None or amount[0] == low else amount[0],
        "amount_max": None if amount is None or amount[1] == high else amount[1],
        "accounts_off": sorted(str(a) for a in _off(state.accounts, universe.accounts)),
        "statuses_off": sorted(str(s) for s in _off(state.statuses, universe.statuses)),
        "categories_off": sorted((_key_out(k) for k in _off(state.categories, universe.categories)), key=json.dumps),
        "groups_off": sorted(str(g) for g in _off(None if state.groups is None else set(state.groups), universe.groups)),
        "ungrouped": state.ungrouped,
    }
    return json.dumps(data, sort_keys=True)


def decode(text: str, universe: Universe) -> Optional[FilterState]:
    """The filter that a text keeps, against the ledger as it is now.

    Parameters
    ----------
    text : str
        What ``encode`` made.
    universe : Universe
        What the ledger holds now. Ids in the text that are not in it are dropped.

    Returns
    -------
    FilterState or None
        The filter, or ``None`` when the text is not a filter this program can read.
    """
    try:
        data = json.loads(text)
        if data.get("format") != FORMAT:
            return None
        accounts_off = {UUID(a) for a in data["accounts_off"]}
        groups_off = {UUID(g) for g in data["groups_off"]}
        categories_off = {_key_in(k) for k in data["categories_off"]}
        statuses_off = set(data["statuses_off"])
        first, last = universe.dates if universe.dates else (None, None)
        low, high = universe.amounts if universe.amounts else (None, None)
        date_from = date.fromisoformat(data["date_from"]) if data["date_from"] else first
        date_to = date.fromisoformat(data["date_to"]) if data["date_to"] else last
        amount_min, amount_max = data["amount_min"], data["amount_max"]
        amount = None if low is None else (low if amount_min is None else float(amount_min),
                                           high if amount_max is None else float(amount_max))
        return FilterState(
            search=str(data["search"]),
            date_from=date_from,
            date_to=date_to,
            accounts=None if not accounts_off & universe.accounts else set(universe.accounts - accounts_off),
            statuses=None if not statuses_off & universe.statuses else set(universe.statuses - statuses_off),
            amount=amount,
            categories=None if not categories_off & universe.categories else set(universe.categories - categories_off),
            groups=None if not groups_off & universe.groups else frozenset(universe.groups - groups_off),
            ungrouped=bool(data["ungrouped"]),
        )
    except (ValueError, KeyError, TypeError, AttributeError):
        return None


__all__ = ["FORMAT", "Universe", "decode", "encode"]
