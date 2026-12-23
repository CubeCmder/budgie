"""The questions a form asks of the ledger that the ledger's own modules do not answer: is this name free, and what
would a delete take with it?

Both read a state and change nothing. Figures and filters are not here: they stay in ``budgie.analysis``.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Optional
from uuid import UUID

from budgie.app.violations import RecordKind
from budgie.ledger.accounts import account_name_taken
from budgie.ledger.diff import MapDiff, StateDiff, diff
from budgie.ledger.ids import AccountId, CategoryId, GroupId, LedgerId, PersonId
from budgie.ledger.records.categories import CategoryRecord, name_key
from budgie.ledger.records.groups import GroupRecord
from budgie.ledger.records.person import PersonRecord
from budgie.ledger.state import LedgerState


def account_name_free(state: LedgerState, name: str, owner_id: Optional[PersonId],
                      keep: Optional[AccountId] = None) -> bool:
    """Whether no other account of this owner has the name (case and the spaces around it do not count).

    Parameters
    ----------
    state : LedgerState
        The ledger.
    name : str
        The name to test.
    owner_id : PersonId or None
        The owner; ``None`` for the accounts that have none.
    keep : AccountId, optional
        An account that does not count: the one being edited.
    """
    return not account_name_taken(state, name, owner_id, keep)


def category_name_free(state: LedgerState, parent_id: Optional[CategoryId], name: str,
                       keep: Optional[CategoryId] = None) -> bool:
    """Whether no other category below this parent has the name (case and the spaces around it do not count).

    Parameters
    ----------
    state : LedgerState
        The ledger.
    parent_id : CategoryId or None
        The parent; ``None`` for the level-One roots.
    name : str
        The name to test.
    keep : CategoryId, optional
        A category that does not count: the one being renamed.
    """
    held = state.graph.find(CategoryRecord, parent_id=parent_id, name=name)       # the kernel's unique key: one probe
    return held is None or held.id == keep


def group_named(state: LedgerState, name: str, keep: Optional[GroupId] = None) -> Optional[GroupRecord]:
    """The group that has this name (case and the spaces around it do not count), or ``None`` when the name is free.

    Parameters
    ----------
    state : LedgerState
        The ledger.
    name : str
        The name to look for.
    keep : GroupId, optional
        A group that does not count: the one being edited.
    """
    return _named(state.groups.values(), name, keep)


def person_named(state: LedgerState, name: str, keep: Optional[PersonId] = None) -> Optional[PersonRecord]:
    """The person who has this name (case and the spaces around it do not count), or ``None`` when the name is free.

    Parameters
    ----------
    state : LedgerState
        The ledger.
    name : str
        The name to look for.
    keep : PersonId, optional
        A person that does not count: the one being renamed.
    """
    return _named(state.persons.values(), name, keep)


def _named[R: (GroupRecord, PersonRecord)](records: Iterable[R], name: str, keep: Optional[UUID]) -> Optional[R]:
    """The record of that name, the first by name and id when a ledger holds several (nothing in the ledger forbids it)."""
    key = name_key(name)
    held = (each for each in records if each.id != keep and name_key(each.name) == key)
    return min(held, key=lambda each: (each.name, each.id.int), default=None)


@dataclass(frozen=True)
class DeleteImpact:
    """What a delete takes with it, as counts for each kind of record.

    Attributes
    ----------
    removed : dict[RecordKind, int]
        The records that go, the ones asked for included (a deleted account is one ``ACCOUNT``), cascades too (its
        transactions, their categorizations and memberships).
    unlinked : dict[RecordKind, int]
        The records that stay and lose a link (the rules of a deleted category, the categorizations made by a deleted
        rule). A kind with none is left out of both.
    """

    removed: dict[RecordKind, int]
    unlinked: dict[RecordKind, int]


def impact_of(difference: StateDiff) -> DeleteImpact:
    """Count what a diff removed and what it changed, for each kind of record.

    Parameters
    ----------
    difference : StateDiff
        The diff of a delete (``Preview.diff`` of ``Workspace.preview(command)``).

    Returns
    -------
    DeleteImpact
        What went and what lost a link.
    """
    parts: dict[RecordKind, MapDiff[Any, Any]] = {
        RecordKind.PERSON: difference.persons, RecordKind.ACCOUNT: difference.accounts,
        RecordKind.TRANSACTION: difference.transactions, RecordKind.CATEGORY: difference.categories,
        RecordKind.CATEGORIZATION: difference.categorizations, RecordKind.RULE: difference.rules,
        RecordKind.GROUP: difference.groups, RecordKind.MEMBERSHIP: difference.memberships,
        RecordKind.GOAL: difference.goals,
    }
    return DeleteImpact({kind: len(part.removed) for kind, part in parts.items() if part.removed},
                        {kind: len(part.changed) for kind, part in parts.items() if part.changed})


def delete_impact(state: LedgerState, ids: Iterable[LedgerId]) -> DeleteImpact:
    """What deleting records would take with it, without deleting anything.

    Parameters
    ----------
    state : LedgerState
        The ledger.
    ids : Iterable[LedgerId]
        The records to delete (``record.id``).

    Returns
    -------
    DeleteImpact
        Counts for each kind. The cost is that of the delete, not of the ledger.
    """
    return impact_of(diff(state, state.without(*ids)))


__all__ = ["DeleteImpact", "account_name_free", "category_name_free", "delete_impact", "group_named", "impact_of",
           "person_named"]
