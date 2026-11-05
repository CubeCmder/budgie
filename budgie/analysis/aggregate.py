"""
budgie/analysis/aggregate.py

Adding up entries by any key: one function, ``group_by``, and the keys that are worth naming.

A key is a function from an entry to something hashable (a day, an account, a category bucket). Everything that
sums, counts or ranks in ``budgie.analysis.measures`` is ``group_by`` with a key; a new view of the ledger is a
new key, not a new loop. Money is ``Decimal`` throughout.
"""
from __future__ import annotations

from collections.abc import Callable, Hashable, Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from enum import Enum
from typing import Optional, TypeVar

from budgie.analysis.entries import CategoryKey, Entry
from budgie.ledger.ids import AccountId, GroupId, PersonId

K = TypeVar("K", bound=Hashable)


@dataclass(frozen=True)
class Total:
    """What a set of entries adds up to.

    Attributes
    ----------
    amount : Decimal
        The signed sum (money out is negative).
    size : Decimal
        The sum of the absolute amounts: how much money moved, whatever the direction.
    count : int
        The number of entries.
    """

    amount: Decimal = Decimal(0)
    size: Decimal = Decimal(0)
    count: int = 0


def group_by_each(entries: Iterable[Entry], keys: Callable[[Entry], Iterable[K]]) -> dict[K, Total]:
    """Add up entries under every key they have; an entry with several keys counts under each of them.

    Parameters
    ----------
    entries : Iterable[Entry]
        The entries to add up.
    keys : Callable[[Entry], Iterable[K]]
        Gives the keys of an entry, none or more (the groups an entry is in, for example).

    Returns
    -------
    dict[K, Total]
        One total for each key that at least one entry has, in the order the keys first appear.
    """
    amount: dict[K, Decimal] = {}
    size: dict[K, Decimal] = {}
    count: dict[K, int] = {}
    for entry in entries:
        value = entry.txn.amount
        for k in dict.fromkeys(keys(entry)):
            amount[k] = amount.get(k, Decimal(0)) + value
            size[k] = size.get(k, Decimal(0)) + abs(value)
            count[k] = count.get(k, 0) + 1
    return {k: Total(amount[k], size[k], count[k]) for k in count}


def group_by(entries: Iterable[Entry], key: Callable[[Entry], K]) -> dict[K, Total]:
    """Add up entries that share a key.

    Parameters
    ----------
    entries : Iterable[Entry]
        The entries to add up.
    key : Callable[[Entry], K]
        Gives the key of an entry. The key may be ``None``.

    Returns
    -------
    dict[K, Total]
        One total for each key that at least one entry has, in the order the keys first appear.
    """
    return group_by_each(entries, lambda entry: (key(entry),))


class Period(str, Enum):
    """A calendar period. Weeks start on Monday, quarters on the first of January, April, July and October."""
    DAY = "daily"
    WEEK = "weekly"
    MONTH = "monthly"
    QUARTER = "quarterly"
    YEAR = "yearly"

    def start(self, day: date) -> date:
        """The first day of the period that holds ``day``."""
        if self is Period.WEEK:
            return day - timedelta(days=day.weekday())
        if self is Period.MONTH:
            return day.replace(day=1)
        if self is Period.QUARTER:
            return date(day.year, 3 * ((day.month - 1) // 3) + 1, 1)
        if self is Period.YEAR:
            return date(day.year, 1, 1)
        return day

    def following(self, start: date) -> date:
        """The first day of the period after the one that starts on ``start``."""
        if self is Period.WEEK:
            return start + timedelta(days=7)
        if self is Period.DAY:
            return start + timedelta(days=1)
        months = {Period.MONTH: 1, Period.QUARTER: 3, Period.YEAR: 12}[self]
        # Months counted from year 0, so that the carry into the next year needs no special case
        carry, month = divmod(start.year * 12 + start.month - 1 + months, 12)
        return date(carry, month + 1, 1)


def by_period(period: Period) -> Callable[[Entry], date]:
    """The key that puts an entry in the period of its UTC day, as the first day of that period."""
    return lambda entry: period.start(entry.txn.date.date())


def by_category(entry: Entry) -> CategoryKey:
    """The key of an entry's category bucket; a subcategory counts as its category (``Entry.category_key``)."""
    return entry.category_key


def by_account(entry: Entry) -> AccountId:
    """The key of an entry's account."""
    return entry.account.id


def by_person(entry: Entry) -> Optional[PersonId]:
    """The key of the person who owns the entry's account; ``None`` when the account has no owner."""
    return entry.account.owner_id


def by_merchant(entry: Entry) -> str:
    """The key of the entry's merchant text (empty when the bank gave none)."""
    return entry.txn.merchant


def by_groups(entry: Entry) -> tuple[GroupId, ...]:
    """The keys of an entry that is in groups: the id of each group (use with ``group_by_each``)."""
    return tuple(group.id for group in entry.groups)


def by_weekday(entry: Entry) -> int:
    """The key of the weekday of the UTC day, 0 for Monday to 6 for Sunday."""
    return entry.txn.date.weekday()


__all__ = [
    "K", "Period", "Total", "by_account", "by_category", "by_groups", "by_merchant", "by_period", "by_person",
    "by_weekday", "group_by", "group_by_each",
]
