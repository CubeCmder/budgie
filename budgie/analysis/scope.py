"""
budgie/analysis/scope.py

Which transactions are in play: a ``Scope`` is a set of criteria that an entry must all meet.

A criterion is a small frozen value with a ``matches(entry)`` method. A new way of narrowing the ledger is one new
class; nothing that takes a ``Scope`` changes. The scope knows nothing of widgets: a page, a report or a rule builds
it from whatever it has.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Optional, Protocol

from budgie.analysis.entries import CategoryKey, Entry, Status
from budgie.analysis.span import Span
from budgie.ledger.ids import AccountId, GroupId, PersonId
from budgie.ledger.records.categories import CategoryType


class Criterion(Protocol):
    """One condition on an entry."""

    def matches(self, entry: Entry) -> bool:
        """Whether the entry meets the condition."""
        ...


@dataclass(frozen=True)
class TextContains:
    """The description or the merchant contains the text, without regard to case. Empty text lets all through."""

    text: str

    def matches(self, entry: Entry) -> bool:
        return self.text.lower() in f"{entry.txn.description} {entry.txn.merchant}".lower()


@dataclass(frozen=True)
class DateRange:
    """The UTC day of the transaction lies between two days, both included. ``None`` leaves that side open."""

    first: Optional[date] = None
    last: Optional[date] = None

    def matches(self, entry: Entry) -> bool:
        day = entry.txn.date.date()
        return (self.first is None or day >= self.first) and (self.last is None or day <= self.last)

    def resolve(self, data_span: Optional[tuple[date, date]]) -> Optional[Span]:
        """The closed span that the range stands for: an open end is filled in from the span of the data.

        Parameters
        ----------
        data_span : Optional[tuple[date, date]]
            The first and the last day that the ledger has data for, or ``None`` when it has none.

        Returns
        -------
        Optional[Span]
            ``None`` when an end is open and there is no data to fill it, or when the range ends before it starts.
        """
        first = self.first if self.first is not None else (data_span[0] if data_span else None)
        last = self.last if self.last is not None else (data_span[1] if data_span else None)
        if first is None or last is None or first > last:
            return None
        return Span.between(first, last)


@dataclass(frozen=True)
class OwnedBy:
    """The account belongs to one of these persons. ``None`` in the set stands for an account with no owner."""

    persons: frozenset[Optional[PersonId]]

    def matches(self, entry: Entry) -> bool:
        return entry.account.owner_id in self.persons


@dataclass(frozen=True)
class InAccounts:
    """The transaction is in one of these accounts."""

    accounts: frozenset[AccountId]

    def matches(self, entry: Entry) -> bool:
        return entry.account.id in self.accounts


@dataclass(frozen=True)
class AmountBetween:
    """The signed amount lies between two values, both included (expenses are negative)."""

    low: Decimal
    high: Decimal

    def matches(self, entry: Entry) -> bool:
        return self.low <= entry.txn.amount <= self.high


@dataclass(frozen=True)
class HasStatus:
    """The transaction has at least one of these review classes."""

    statuses: frozenset[Status]

    def matches(self, entry: Entry) -> bool:
        return bool(entry.statuses & self.statuses)


@dataclass(frozen=True)
class InCategories:
    """The transaction is filed in one of these buckets (``Entry.filter_key``): uncategorized, a type, a category or a subcategory."""

    keys: frozenset[CategoryKey]

    def matches(self, entry: Entry) -> bool:
        return entry.filter_key in self.keys


@dataclass(frozen=True)
class InGroup:
    """The transaction is in this group."""

    group_id: GroupId

    def matches(self, entry: Entry) -> bool:
        return any(group.id == self.group_id for group in entry.groups)


@dataclass(frozen=True)
class InGroups:
    """The union of some groups: the transaction is in at least one of them, or in none and ``ungrouped`` is set.

    A transaction in several chosen groups still counts once, because the scope selects entries, not memberships.

    Attributes
    ----------
    group_ids : frozenset[GroupId] or None
        The groups that are shown; ``None`` for every group.
    ungrouped : bool
        Whether the transactions that are in no group are shown.
    """

    group_ids: Optional[frozenset[GroupId]]
    ungrouped: bool = True

    def matches(self, entry: Entry) -> bool:
        if not entry.groups:
            return self.ungrouped
        return self.group_ids is None or any(group.id in self.group_ids for group in entry.groups)


@dataclass(frozen=True)
class UnderCategory:
    """The transaction is filed in a bucket or below it (``Entry.category_key``): a subcategory counts as its category."""

    key: CategoryKey

    def matches(self, entry: Entry) -> bool:
        return entry.category_key == self.key


@dataclass(frozen=True)
class InFlow:
    """The transaction's cash-flow bucket (``Entry.flow``) is this type."""

    flow: CategoryType

    def matches(self, entry: Entry) -> bool:
        return entry.flow == self.flow


@dataclass(frozen=True)
class Scope:
    """Criteria that an entry must all meet. The empty scope lets every entry through.

    Attributes
    ----------
    criteria : tuple[Criterion, ...]
        The conditions, all of which must hold.
    """

    criteria: tuple[Criterion, ...] = ()

    def matches(self, entry: Entry) -> bool:
        """Whether the entry meets every criterion."""
        return all(criterion.matches(entry) for criterion in self.criteria)

    def select(self, entries: Iterable[Entry]) -> list[Entry]:
        """The entries that meet every criterion, in their order."""
        return [entry for entry in entries if self.matches(entry)]

    def named_accounts(self) -> Optional[frozenset[AccountId]]:
        """The accounts that the scope limits the transactions to.

        Returns
        -------
        frozenset[AccountId] or None
            The accounts that every ``InAccounts`` criterion allows (the accounts they share when there are several), or
            ``None`` when no criterion names accounts and so every account is in.
        """
        named = [criterion.accounts for criterion in self.criteria if isinstance(criterion, InAccounts)]
        return frozenset.intersection(*named) if named else None

    def and_(self, *criteria: Criterion) -> Scope:
        """A scope with more criteria added."""
        return Scope((*self.criteria, *criteria))


__all__ = [
    "AmountBetween", "Criterion", "DateRange", "HasStatus", "InAccounts", "InCategories", "InFlow", "InGroup", "InGroups",
    "OwnedBy", "Scope", "TextContains", "UnderCategory",
]
