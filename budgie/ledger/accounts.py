"""Questions about the names of accounts.

An account name is unique for one owner: two people can each have a "Chequing", and so can the accounts that have no
owner. Because of that a name alone may not tell two accounts apart, so ``account_labels`` gives each account a label
that does. Everything here is pure: it reads a state and changes nothing.
"""
from __future__ import annotations

from typing import Optional

from budgie.ledger.ids import AccountId, PersonId
from budgie.ledger.state import LedgerState

#: What the owner of an account that has none is called in a label.
UNASSIGNED = "Unassigned"


def _same_name(left: str, right: str) -> bool:
    """Whether two names are the same ignoring case and the spaces around them."""
    return left.strip().casefold() == right.strip().casefold()


def account_name_taken(
    state: LedgerState, name: str, owner_id: Optional[PersonId], keep: Optional[AccountId] = None,
) -> bool:
    """Whether the owner already has an account with this name.

    Parameters
    ----------
    state : LedgerState
        The ledger.
    name : str
        The name to check; case and the spaces around it do not count.
    owner_id : PersonId or None
        The owner of the account. ``None`` stands for the accounts that have no owner.
    keep : AccountId, optional
        An account to leave out of the check: the one being edited.

    Returns
    -------
    bool
        ``True`` when another account of the same owner has the name. Accounts of other owners never count.
    """
    return any(
        account.owner_id == owner_id and account.id != keep and _same_name(account.name, name)
        for account in state.accounts.values()
    )


def account_labels(state: LedgerState) -> dict[AccountId, str]:
    """A label for every account that tells it apart from the others.

    Parameters
    ----------
    state : LedgerState
        The ledger.

    Returns
    -------
    dict[AccountId, str]
        The account's name when no other account has it, else ``"Name (Owner)"``, with ``"Unassigned"`` for an
        account that has no owner. Case and surrounding spaces do not make names differ.
    """
    count: dict[str, int] = {}
    for account in state.accounts.values():
        key = account.name.strip().casefold()
        count[key] = count.get(key, 0) + 1
    labels = {}
    for account in state.accounts.values():
        if count[account.name.strip().casefold()] == 1:
            labels[account.id] = account.name
            continue
        owner = state.persons.get(account.owner_id) if account.owner_id is not None else None
        labels[account.id] = f"{account.name} ({owner.name if owner is not None else UNASSIGNED})"
    return labels


__all__ = ["UNASSIGNED", "account_labels", "account_name_taken"]
