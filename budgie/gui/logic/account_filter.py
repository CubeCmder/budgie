"""
budgie/gui/logic/account_filter.py

The accounts of the filter panel grouped by the person who owns them, without any Qt: which groups there are, which
accounts are in them and whether a group is fully, partly or not checked.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import Enum
from typing import Optional

from budgie.ledger.accounts import UNASSIGNED
from budgie.ledger.ids import AccountId, PersonId
from budgie.ledger.records.account import AccountRecord
from budgie.ledger.records.person import PersonRecord


@dataclass(frozen=True)
class AccountLine:
    """One account in a group.

    Attributes
    ----------
    id : AccountId
        The account.
    name : str
        Its name.
    type_name : str
        The value of its ``AccountType`` (the colour of its dot follows it).
    count : int
        Transactions in it (0 when it has none).
    """

    id: AccountId
    name: str
    type_name: str
    count: int


@dataclass(frozen=True)
class OwnerGroup:
    """The accounts of one person, or of nobody.

    Attributes
    ----------
    owner_id : PersonId or None
        The person; ``None`` for the accounts that have no owner.
    name : str
        The person's name, or ``"Unassigned"``.
    color : str or None
        The person's colour; ``None`` for the group of unassigned accounts.
    accounts : tuple[AccountLine, ...]
        The accounts, by name.
    """

    owner_id: Optional[PersonId]
    name: str
    color: Optional[str]
    accounts: tuple[AccountLine, ...]

    @property
    def count(self) -> int:
        """Transactions in all the accounts of the group."""
        return sum(line.count for line in self.accounts)

    @property
    def account_ids(self) -> frozenset[AccountId]:
        """The ids of the accounts of the group."""
        return frozenset(line.id for line in self.accounts)


class Check(Enum):
    """How much of a group is checked."""
    NONE = "none"
    SOME = "some"
    ALL = "all"


def build_groups(
    persons: Iterable[PersonRecord],
    accounts: Iterable[AccountRecord],
    counts: dict[AccountId, int],
    keep_empty: bool = False,
) -> list[OwnerGroup]:
    """Group the accounts by their owner.

    Parameters
    ----------
    persons : Iterable[PersonRecord]
        Every person of the ledger.
    accounts : Iterable[AccountRecord]
        Every account of the ledger, also the ones with no transaction.
    counts : dict[AccountId, int]
        Transactions in each account; an account that is missing has none.
    keep_empty : bool, optional
        Keep a group none of whose accounts has a transaction. Default false: there is nothing in it to filter. An
        export wants them, because an account is worth copying without its transactions.

    Returns
    -------
    list[OwnerGroup]
        One group for each person by name (ignoring case), then one for the unassigned accounts. A group with no
        account is always left out.
    """
    by_owner: dict[Optional[PersonId], list[AccountLine]] = {}
    for account in accounts:
        line = AccountLine(account.id, account.name, account.type.value, counts.get(account.id, 0))
        by_owner.setdefault(account.owner_id, []).append(line)

    def group(owner_id: Optional[PersonId], name: str, color: Optional[str]) -> Optional[OwnerGroup]:
        lines = sorted(by_owner.get(owner_id, ()), key=lambda line: (line.name.lower(), str(line.id)))
        if not lines or not (keep_empty or any(line.count for line in lines)):
            return None
        return OwnerGroup(owner_id, name, color, tuple(lines))

    groups = [group(person.id, person.name, person.color)
              for person in sorted(persons, key=lambda person: person.name.lower())]
    groups.append(group(None, UNASSIGNED, None))
    return [g for g in groups if g is not None]


def check_state(group: OwnerGroup, unchecked: Iterable[AccountId]) -> Check:
    """How much of a group is checked.

    Parameters
    ----------
    group : OwnerGroup
        The group.
    unchecked : Iterable[AccountId]
        The accounts that are not checked (every other account is).

    Returns
    -------
    Check
        ``ALL`` when none of its accounts is unchecked, ``NONE`` when all are, else ``SOME``.
    """
    off = group.account_ids & frozenset(unchecked)
    if not off:
        return Check.ALL
    return Check.NONE if off == group.account_ids else Check.SOME


__all__ = ["AccountLine", "Check", "OwnerGroup", "UNASSIGNED", "build_groups", "check_state"]
