"""Typed ids for every entity kind: the kernel's ``Id`` of the record the id names.

``AccountId`` is ``Id[AccountRecord]``, ``PersonId`` is ``Id[PersonRecord]`` and so on. At run time an ``Id`` is a
``UUID`` that also knows its kind (equality and hashing are the UUID's, so a plain ``UUID`` of the same value is the
same key in any map). For a type checker they are different types, so passing an ``AccountId`` where a ``PersonId``
is expected, or looking a transaction up in the accounts Map, is an error instead of a silent bug.

Make one with ``Id.new(AccountRecord)`` (a fresh id) or, to say a value that is already known, ``Id(uuid, AccountRecord)``.
``Id`` and ``Ref`` are re-exported here, so the layers above ``ledger`` import them from this module and only ``ledger``
and ``project`` depend on ``budgie.graph`` itself.

The records import this module, so the record classes are imported for the type checker only (``TYPE_CHECKING``).
Each alias is a lazy ``type`` statement: nothing evaluates it at run time, so the cycle never closes. Read it with
``typing.get_type_hints`` or ``__value__`` only after ``budgie.ledger.records`` is loaded and with the record in the
namespace you evaluate it in; the kernel does neither (it skips the record's own ``id`` annotation).
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from budgie.graph import Id, Ref

if TYPE_CHECKING:
    from budgie.ledger.records.account import AccountRecord
    from budgie.ledger.records.categories import CategoryRecord
    from budgie.ledger.records.categorization import Categorization
    from budgie.ledger.records.goals import CategoryGoalRecord, GroupGoalRecord
    from budgie.ledger.records.groups import GroupRecord, MembershipRecord
    from budgie.ledger.records.person import PersonRecord
    from budgie.ledger.records.rules import RuleRecord
    from budgie.ledger.records.transaction import TransactionRecord

type PersonId = Id[PersonRecord]
type AccountId = Id[AccountRecord]
type TransactionId = Id[TransactionRecord]
type CategoryId = Id[CategoryRecord]
type RuleId = Id[RuleRecord]
type GroupId = Id[GroupRecord]
type MembershipId = Id[MembershipRecord]
type CategoryGoalId = Id[CategoryGoalRecord]
type GroupGoalId = Id[GroupGoalRecord]
#: The id of a goal of either type (``AnyGoal`` in ``budgie.ledger.records.goals``).
type AnyGoalId = CategoryGoalId | GroupGoalId
type CategorizationId = Id[Categorization]
#: The id of any record of the ledger: what ``LedgerState.without`` and ``edit(delete=)`` accept. A transaction's id and
#: its categorization's id are different ids (``Categorizations.ids_of`` finds the second from the first).
type LedgerId = (PersonId | AccountId | TransactionId | CategoryId | CategorizationId | RuleId | GroupId | MembershipId
                 | CategoryGoalId | GroupGoalId)

__all__ = ["Id", "Ref", "PersonId", "AccountId", "TransactionId", "CategoryId", "RuleId", "GroupId", "MembershipId",
           "CategoryGoalId", "GroupGoalId", "AnyGoalId", "CategorizationId", "LedgerId"]
