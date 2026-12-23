"""A refused commit of the kernel, said in the ledger's words: the translation of the kernel's primitives.

The kernel refuses a change with ``CommitRejected`` and a list of typed violations that speak of records, fields and
unique keys. The ledger knows what an owner is and what a category path is, so ``refusal`` turns each primitive into
a violation of ``budgie.ledger.violations`` and wraps them in ``LedgerRefused``, a ``ValueError`` and a ``Refused``.
No kernel violation leaves the ledger. The translation is one total ``match`` that ends in ``assert_never``: a
primitive that is added to ``KernelViolation`` and not translated here fails mypy.

Names and paths are captured here, at translation time, so a violation can be drawn after the state is gone.
"""
from __future__ import annotations

from collections.abc import Iterable
from enum import Enum
from typing import Final, Optional, assert_never, cast
from uuid import UUID

from budgie.graph import (
    CommitRejected, ConflictingWrites, ConstraintBroken, DeleteRestricted, DuplicateKey, Graph, IdentityMismatch,
    IdReused, KernelViolation, Node, ReferenceCycle, ReferenceDangling, ReferenceInvalid, ReferenceMissing,
    ReferenceWrongType, RuleBroken, TypeUnknown,
)
from budgie.ledger.records.account import AccountRecord
from budgie.ledger.records.categories import CategoryRecord
from budgie.ledger.records.categorization import Categorization
from budgie.ledger.records.goals import CategoryGoalRecord, GroupGoalRecord
from budgie.ledger.records.groups import GroupRecord, MembershipRecord
from budgie.ledger.records.person import PersonRecord
from budgie.ledger.records.rules import RuleRecord
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.schema import BUDGIE
from budgie.utils.errors import Violation
from budgie.ledger.violations import (
    AccountNameTaken, CategoryNameTaken, CategoryTooDeep, Dangling, DeleteBlocked, GoalInvalid, GroupNameTaken, KeyTaken, LedgerRefused,
    LedgerMisused, PersonNameTaken, RecordInvalid, RecordMissing, ReferenceLoop, RootNotAKind,
)

#: ``(record type, field)`` of a reference to what is said when it points nowhere (``RecordMissing``). The order is the
#: order the sentences are given when a write breaks several.
DANGLING: Final[tuple[tuple[type, str, Dangling], ...]] = (
    (AccountRecord, "owner_id", Dangling.ACCOUNT_OWNER),
    (TransactionRecord, "account_id", Dangling.TRANSACTION_ACCOUNT),
    (CategoryRecord, "parent_id", Dangling.CATEGORY_PARENT),
    (Categorization, "transaction_id", Dangling.CATEGORIZATION_TRANSACTION),
    (Categorization, "target_id", Dangling.CATEGORIZATION_TARGET),
    (Categorization, "matched_rule_id", Dangling.CATEGORIZATION_RULE),
    (MembershipRecord, "group_id", Dangling.MEMBERSHIP_GROUP),
    (MembershipRecord, "transaction_id", Dangling.MEMBERSHIP_TRANSACTION),
    (CategoryGoalRecord, "category_id", Dangling.GOAL_CATEGORY),
    (GroupGoalRecord, "group_id", Dangling.GOAL_GROUP),
    (RuleRecord, "category_id", Dangling.RULE_CATEGORY),
)

_DANGLING_OF: Final[dict[tuple[type, str], Dangling]] = {(cls, field): what for cls, field, what in DANGLING}


def refusal(error: CommitRejected, before: Graph, written: Iterable[Node] = ()) -> LedgerRefused:
    """The ``LedgerRefused`` a ``LedgerState`` method raises for a commit the kernel refused.

    Parameters
    ----------
    error : CommitRejected
        The refusal, with every violation found.
    before : Graph
        The graph the commit started from, to find the record that a clashing name belongs to, the owner or the
        parent it is under, and the names of the records held already.
    written : Iterable[Node], optional
        The records the commit wrote (``put``), which may clash with each other and hold the name that was refused.

    Returns
    -------
    LedgerRefused
        One violation of the ledger for each fact: the references that point at nothing are said together for one kind
        of reference (``RecordMissing``, in the order of ``DANGLING``, first), a clash of names once for each clash
        (``AccountNameTaken``, ``GroupNameTaken`` ...), the rest in the order the kernel reported them.

    Raises
    ------
    LedgerMisused
        When the commit was a mistake of the program and not something to refuse (see ``translate``).
    """
    kept: dict[UUID, Node] = {each.id: each for each in written}
    missing: dict[Dangling, set[UUID]] = {}
    others: list[Violation] = []
    for violation in error.violations:
        said = translate(cast(KernelViolation, violation), before, kept, missing)
        if said is not None:
            others.append(said)
    first = [RecordMissing(what, tuple(sorted(missing[what], key=str))) for _, _, what in DANGLING
             if what in missing]
    return LedgerRefused([*first, *others])


def refuse_invalid(record: Node) -> None:
    """Refuse a record that breaks a check of its own fields, now, without a state to commit it to.

    A command that is built before it runs (so that a page learns of a bad value when the person edits, not later) asks
    the kernel's own check of the record, which a commit makes again; the sentences are the same.

    Parameters
    ----------
    record : Node
        A record of a ledger type, built.

    Raises
    ------
    LedgerRefused
        (a ``ValueError``) Saying each check that the record fails, as a commit of it would.
    """
    problems = BUDGIE.check(record)
    if problems:
        kept: dict[UUID, Node] = {record.id: record}
        said = [translate(each, Graph.empty(BUDGIE), kept, {}) for each in problems]
        raise LedgerRefused([each for each in said if each is not None])


def translate(violation: KernelViolation, before: Graph, kept: dict[UUID, Node],
              missing: dict[Dangling, set[UUID]]) -> Optional[Violation]:
    """One kernel primitive in the ledger's words.

    Parameters
    ----------
    violation : KernelViolation
        What the kernel reported.
    before : Graph
        The graph the commit started from.
    kept : dict[UUID, Node]
        The records of the commit, by id, in the order they were written.
    missing : dict[Dangling, set[UUID]]
        Where the targets of references that point at nothing are gathered, to be said together; the function adds to
        it and returns ``None`` for such a violation.

    Returns
    -------
    Violation or None
        The violation of the ledger; ``None`` when ``violation`` was added to ``missing``.

    Raises
    ------
    LedgerMisused
        For a mistake of the caller (``is_misuse``): a bug of the program, which must not look like a refusal.
    TypeError
        For a rule of the schema that is not one of the ledger's (there is none).
    """
    match violation:
        case ReferenceDangling() | ReferenceWrongType():
            what = _DANGLING_OF.get((violation.node_type, violation.field))
            if what is None:
                return RecordInvalid(violation.node_type.__qualname__, violation.id, violation.field,
                                     _unreadable(violation))
            missing.setdefault(what, set()).add(violation.target)
            return None
        case DuplicateKey():
            return _key_taken(violation, before, kept)
        case CategoryTooDeep() | RootNotAKind():
            return violation
        case RuleBroken():
            raise TypeError(f"a rule of the schema yielded {violation!r}, which the ledger does not translate")
        case ConstraintBroken():
            goal = _record(violation.id, violation.node_type, before, kept)
            if isinstance(goal, CategoryGoalRecord | GroupGoalRecord) and violation.field == "amount":
                return GoalInvalid(goal.amount)  # the one check of a goal, in the sentence a person reads
            return RecordInvalid(violation.node_type.__qualname__, violation.id, violation.field, violation.detail)
        case ReferenceMissing():
            return RecordInvalid(violation.node_type.__qualname__, violation.id, violation.field,
                                 "is required and holds None")
        case ReferenceInvalid():
            return RecordInvalid(violation.node_type.__qualname__, violation.id, violation.field,
                                 _unreadable(violation))
        case ReferenceCycle():
            return ReferenceLoop(violation.node_type.__qualname__, violation.id, violation.field,
                                 len(violation.members))
        case DeleteRestricted():
            return DeleteBlocked(violation.node_type.__qualname__, violation.id, violation.field, violation.target)
        case IdentityMismatch() | IdReused() | ConflictingWrites() | TypeUnknown():
            raise LedgerMisused(violation.render())
        case _:
            assert_never(violation)


def _unreadable(violation: ReferenceDangling | ReferenceWrongType | ReferenceInvalid) -> str:
    """The phrase that says what a reference field holds that it cannot (a reference that no table of ``DANGLING`` names)."""
    match violation:
        case ReferenceDangling():
            return f"points at {violation.target}, which does not exist"
        case ReferenceWrongType():
            return f"points at {violation.target}, a {violation.target_type.__qualname__}, which this field cannot hold"
        case ReferenceInvalid():
            value = violation.value
            if isinstance(value, Enum):
                return f"cannot hold the member {value!r}: {type(value).__qualname__} is not allowed here"
            return f"holds {value!r}, which is not an id"
        case _:
            assert_never(violation)


def _key_taken(violation: DuplicateKey, before: Graph, kept: dict[UUID, Node]) -> Violation:
    """A clash of a unique key: by the names of an owner or a parent when it is a name, else by the key itself.

    Parameters
    ----------
    violation : DuplicateKey
        The clash, with every holder.
    before : Graph
        The graph the commit started from.
    kept : dict[UUID, Node]
        The records of the commit by id.

    Returns
    -------
    Violation
        ``AccountNameTaken``, ``CategoryNameTaken``, ``PersonNameTaken`` or ``GroupNameTaken``; ``KeyTaken`` for any other
        key.
    """
    cls = violation.node_type
    holders = [_record(each, cls, before, kept) for each in violation.holders]
    found = [each for each in holders if each is not None]
    if cls is AccountRecord and len(found) >= 2 and all(isinstance(each, AccountRecord) for each in found):
        held, asked = cast(AccountRecord, found[0]), cast(AccountRecord, found[1])
        return AccountNameTaken(_owner_name(asked.owner_id, before, kept), held.name, asked.name, violation.holders)
    if cls is CategoryRecord and len(found) >= 2 and all(isinstance(each, CategoryRecord) for each in found):
        held_c, asked_c = cast(CategoryRecord, found[0]), cast(CategoryRecord, found[1])
        parent = None if asked_c.parent_id is None else _path(asked_c.parent_id, before, kept)
        return CategoryNameTaken(parent, held_c.name, asked_c.name, _below_level_two(held_c, before, kept),
                                 violation.holders)
    if len(found) >= 2 and isinstance(found[0], PersonRecord) and isinstance(found[1], PersonRecord):
        return PersonNameTaken(found[0].name, found[1].name, violation.holders)
    if len(found) >= 2 and isinstance(found[0], GroupRecord) and isinstance(found[1], GroupRecord):
        return GroupNameTaken(found[0].name, found[1].name, violation.holders)
    return KeyTaken(cls.__qualname__, violation.id, violation.fields, repr(violation.key), violation.holders)


def _record(id: UUID, cls: type, before: Graph, kept: dict[UUID, Node]) -> Optional[Node]:
    """The record of a holder: the one the commit wrote, else the one the graph already had."""
    found = kept.get(id)
    return found if found is not None else before.all(cls).get(id)


def _owner_name(owner_id: Optional[UUID], before: Graph, kept: dict[UUID, Node]) -> Optional[str]:
    """The name of an owner, ``None`` for no owner, and the id as text for an owner that is nowhere to be found."""
    if owner_id is None:
        return None
    owner = kept.get(owner_id) or before.all(PersonRecord).get(owner_id)
    return owner.name if isinstance(owner, PersonRecord) else str(owner_id)


def _below_level_two(category: CategoryRecord, before: Graph, kept: dict[UUID, Node]) -> bool:
    """Whether a category is a subcategory: its parent has a parent too (the level is derived, so it is read from the records)."""
    if category.parent_id is None:
        return False
    parent = _record(category.parent_id, CategoryRecord, before, kept)
    return isinstance(parent, CategoryRecord) and parent.parent_id is not None


def _path(category_id: UUID, before: Graph, kept: dict[UUID, Node]) -> str:
    """The names of a category and its ancestors, ``"Expense > Food"``."""
    names: list[str] = []
    seen: set[UUID] = set()
    current: Optional[UUID] = category_id
    while current is not None and current not in seen:
        seen.add(current)
        found = kept.get(current) or before.all(CategoryRecord).get(current)
        if not isinstance(found, CategoryRecord):
            break
        names.append(found.name)
        current = found.parent_id
    return " > ".join(reversed(names))


__all__ = ["DANGLING", "refuse_invalid", "refusal", "translate"]
