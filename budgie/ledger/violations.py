"""The ledger's own violations: what is wrong in the words of the ledger (design 3.13).

The kernel says what is wrong in the graph's terms ("two records hold one unique key"); the ledger knows what an owner
is, so it says "Ana already has an account called 'Chequing'". ``budgie.ledger.refusals`` turns the kernel's
primitives into these. Each class holds every fact its sentence needs, ``render()`` reads only those fields (so a
violation can be drawn after the state is gone), and ``code`` is a member of ``LedgerCode``.

This module imports nothing of the records, so a record may raise one of these from its ``__post_init__``.
``LedgerRefused`` is a ``ValueError`` as well as a ``Refused``: a caller that has always caught ``ValueError`` still
does, and the kernel's decoder, which turns a constructor's ``ValueError`` into a data problem, still sees one.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import ClassVar, Final
from uuid import UUID

from budgie.graph import RuleBroken
from budgie.graph.violations import HOLDERS_SHOWN
from budgie.utils.errors import Refused


class LedgerCode(Enum):
    """Which violation of the ledger it is. The values are stable names."""

    ACCOUNT_NAME_TAKEN = "account_name_taken"
    CATEGORY_NAME_TAKEN = "category_name_taken"
    PERSON_NAME_TAKEN = "person_name_taken"
    GROUP_NAME_TAKEN = "group_name_taken"
    RECORD_MISSING = "record_missing"
    LEVEL_INCONSISTENT = "level_inconsistent"
    ROOT_NOT_A_KIND = "root_not_a_kind"
    CATEGORY_TOO_DEEP = "category_too_deep"
    RECORD_INVALID = "record_invalid"
    KEY_TAKEN = "key_taken"
    REFERENCE_LOOP = "reference_loop"
    DELETE_BLOCKED = "delete_blocked"
    GOAL_INVALID = "goal_invalid"
    AMOUNT_LIMIT_INVALID = "amount_limit_invalid"
    DATE_LIMIT_INVALID = "date_limit_invalid"
    CONFIDENCE_OUT_OF_RANGE = "confidence_out_of_range"
    TIMESTAMP_NOT_AWARE = "timestamp_not_aware"


class Dangling(Enum):
    """The references that can point at nothing; each value is the sentence that says it (``RecordMissing``)."""

    ACCOUNT_OWNER = "Accounts reference unknown owners"
    TRANSACTION_ACCOUNT = "Transactions reference unknown accounts"
    CATEGORY_PARENT = "Categories reference unknown parents"
    CATEGORIZATION_TRANSACTION = "Categorizations reference unknown transactions"
    CATEGORIZATION_TARGET = "Categorizations reference unknown categories"
    CATEGORIZATION_RULE = "Categorizations reference unknown rules"
    MEMBERSHIP_GROUP = "Memberships reference unknown groups"
    MEMBERSHIP_TRANSACTION = "Memberships reference unknown transactions"
    GOAL_CATEGORY = "Goals reference unknown categories"
    GOAL_GROUP = "Goals reference unknown groups"
    RULE_CATEGORY = "Rules reference unknown categories"


class GoalProblem(Enum):
    """What can be wrong with a goal on its own."""

    AMOUNT_NOT_POSITIVE = "amount_not_positive"
    TARGET_NOT_ONE = "target_not_one"
    UNIT_MISSING = "unit_missing"


class AmountProblem(Enum):
    """What can be wrong with an amount limit of a rule."""

    NOT_A_NUMBER = "not_a_number"
    NEGATIVE_MINIMUM = "negative_minimum"
    MAXIMUM_BELOW_MINIMUM = "maximum_below_minimum"
    LETS_EVERYTHING_THROUGH = "lets_everything_through"


class DateProblem(Enum):
    """What can be wrong with a date limit of a rule."""

    WEEKDAY_OUT_OF_RANGE = "weekday_out_of_range"
    DAY_OF_MONTH_OUT_OF_RANGE = "day_of_month_out_of_range"
    END_BEFORE_START = "end_before_start"
    LETS_EVERYTHING_THROUGH = "lets_everything_through"


def said(held: str, asked: str) -> str:
    """The name that is held, with the name asked for when it is spelt differently.

    Parameters
    ----------
    held : str
        The name that is already there.
    asked : str
        The name that was asked for.

    Returns
    -------
    str
        ``'Chequing'``, or ``'Chequing' ('chequing ' is the same name: case and the spaces around a name do not count)``.
    """
    if held == asked:
        return repr(held)
    return f"{held!r} ({asked!r} is the same name: case and the spaces around a name do not count)"


@dataclass(frozen=True, slots=True)
class AccountNameTaken:
    """An owner already has an account of that name (without regard to case and the spaces around it).

    Attributes
    ----------
    owner : str or None
        The name of the owner, or ``None`` for a shared account (no owner).
    held : str
        The name that is already held.
    asked : str
        The name that was asked for, which may differ from ``held`` only by case and surrounding spaces.
    holders : tuple[UUID, ...]
        Every account that holds the name, the ones that were already there first, then the ones written.
    """

    owner: str | None
    held: str
    asked: str
    holders: tuple[UUID, ...]
    code: ClassVar[Enum] = LedgerCode.ACCOUNT_NAME_TAKEN

    def render(self) -> str:
        where = "There is already a shared" if self.owner is None else f"{self.owner} already has an"
        return f"{where} account called {said(self.held, self.asked)}"


@dataclass(frozen=True, slots=True)
class CategoryNameTaken:
    """A parent already has a category of that name (a level-One category of that kind, when there is no parent).

    Attributes
    ----------
    parent : str or None
        The path of the parent (``"Expense > Food"``), or ``None`` for a level-One category.
    held : str
        The name that is already held.
    asked : str
        The name that was asked for.
    subcategory : bool
        Whether the category that holds the name is a subcategory (below level Two) and not a category.
    holders : tuple[UUID, ...]
        Every category that holds the name, the ones that were already there first, then the ones written.
    """

    parent: str | None
    held: str
    asked: str
    subcategory: bool
    holders: tuple[UUID, ...]
    code: ClassVar[Enum] = LedgerCode.CATEGORY_NAME_TAKEN

    def render(self) -> str:
        if self.parent is None:
            return f"There is already a level-One category called {said(self.held, self.asked)}"
        noun = "subcategory" if self.subcategory else "category"
        return f"{self.parent!r} already has a {noun} called {said(self.held, self.asked)}"


@dataclass(frozen=True, slots=True)
class PersonNameTaken:
    """Another person already has the name (without regard to case and the spaces around it).

    Attributes
    ----------
    held : str
        The name that is already held.
    asked : str
        The name that was asked for.
    holders : tuple[UUID, ...]
        Every person who holds the name, the ones that were already there first, then the ones written.
    """

    held: str
    asked: str
    holders: tuple[UUID, ...]
    code: ClassVar[Enum] = LedgerCode.PERSON_NAME_TAKEN

    def render(self) -> str:
        return f"There is already a person called {said(self.held, self.asked)}"


@dataclass(frozen=True, slots=True)
class GroupNameTaken:
    """Another group already has the name (without regard to case and the spaces around it).

    Attributes
    ----------
    held : str
        The name that is already held.
    asked : str
        The name that was asked for.
    holders : tuple[UUID, ...]
        Every group that holds the name, the ones that were already there first, then the ones written.
    """

    held: str
    asked: str
    holders: tuple[UUID, ...]
    code: ClassVar[Enum] = LedgerCode.GROUP_NAME_TAKEN

    def render(self) -> str:
        return f"There is already a group called {said(self.held, self.asked)}"


@dataclass(frozen=True, slots=True)
class RecordMissing:
    """References that point at records that do not exist (or at records of another kind).

    Attributes
    ----------
    what : Dangling
        Which reference.
    ids : tuple[UUID, ...]
        The ids that are not there, sorted by their text.
    """

    what: Dangling
    ids: tuple[UUID, ...]
    code: ClassVar[Enum] = LedgerCode.RECORD_MISSING

    def render(self) -> str:
        return f"{self.what.value}: {[str(each) for each in self.ids]}"


@dataclass(frozen=True, slots=True)
class LevelInconsistent(RuleBroken):
    """A category whose level is not the one its parent gives (One for a root, else the parent's plus one).

    Attributes
    ----------
    level : int
        The level it has.
    """

    level: int
    code: ClassVar[Enum] = LedgerCode.LEVEL_INCONSISTENT

    def render(self) -> str:
        return f"Categories have a level inconsistent with their parent: [{str(self.id)!r}]"


def root_kind_sentence(name: str, kinds: tuple[str, ...]) -> str:
    """The sentence that says a level-One category must be one of the kinds.

    Parameters
    ----------
    name : str
        The name that was given.
    kinds : tuple[str, ...]
        The names that are allowed.

    Returns
    -------
    str
        ``"a level-One category is one of Income, Savings, Expense, Transfer, not 'Food'"``.
    """
    return f"a level-One category is one of {', '.join(kinds)}, not {name!r}"


@dataclass(frozen=True, slots=True)
class RootNotAKind(RuleBroken):
    """A level-One category that is not named after one of the four kinds.

    Attributes
    ----------
    name : str
        The name that was given.
    kinds : tuple[str, ...]
        The four names that are allowed.
    """

    name: str
    kinds: tuple[str, ...]
    code: ClassVar[Enum] = LedgerCode.ROOT_NOT_A_KIND

    def render(self) -> str:
        return root_kind_sentence(self.name, self.kinds)


@dataclass(frozen=True, slots=True)
class CategoryTooDeep:
    """A category was asked to have a child, and it is at the deepest level.

    Attributes
    ----------
    path : str
        Its path (``"Expense > Food > Coffee"``).
    level : str
        The name of its level.
    """

    path: str
    level: str
    code: ClassVar[Enum] = LedgerCode.CATEGORY_TOO_DEEP

    def render(self) -> str:
        return f"Cannot add a child below {self.path!r}: level {self.level} is the deepest level."


@dataclass(frozen=True, slots=True)
class RecordInvalid:
    """A record holds a value its type cannot hold (a constraint of the vocabulary, a reference that is not an id).

    Attributes
    ----------
    record : str
        The name of the record's type.
    id : UUID
        The record.
    field : str or None
        The field at fault, or ``None`` when the whole record is.
    detail : str
        What is wrong, as a phrase that goes after the type and the field.
    """

    record: str
    id: UUID
    field: str | None
    detail: str
    code: ClassVar[Enum] = LedgerCode.RECORD_INVALID

    def render(self) -> str:
        if self.field is None:
            return f"{self.record}: {self.detail}"
        return f"{self.record}.{self.field} {self.detail}"


@dataclass(frozen=True, slots=True)
class KeyTaken:
    """Two records hold a unique key that the ledger gives no friendlier name (an account or a category has its own).

    Attributes
    ----------
    record : str
        The name of the records' type.
    id : UUID
        The record written first among the holders.
    fields : tuple[str, ...]
        The fields of the key.
    key : str
        The key, as text.
    holders : tuple[UUID, ...]
        Every holder, the ones that were already there first.
    """

    record: str
    id: UUID
    fields: tuple[str, ...]
    key: str
    holders: tuple[UUID, ...]
    code: ClassVar[Enum] = LedgerCode.KEY_TAKEN

    def render(self) -> str:
        others = [each for each in self.holders if each != self.id]
        shown = ", ".join(str(each) for each in others[:HOLDERS_SHOWN])
        more = " and more" if len(others) > HOLDERS_SHOWN else ""
        return f"{self.record} {self.id}: {', '.join(self.fields)} = {self.key} is already held by {shown}{more}"


@dataclass(frozen=True, slots=True)
class ReferenceLoop:
    """Records that refer to each other in a circle (a category that would be its own ancestor).

    Attributes
    ----------
    record : str
        The name of the type of the record whose reference closes the circle.
    id : UUID
        That record.
    field : str
        The field that closes it.
    size : int
        How many records are in the circle.
    """

    record: str
    id: UUID
    field: str
    size: int
    code: ClassVar[Enum] = LedgerCode.REFERENCE_LOOP

    def render(self) -> str:
        return f"{self.record} {self.id}: {self.field!r} closes a cycle through {self.size} record(s)"


@dataclass(frozen=True, slots=True)
class DeleteBlocked:
    """A record that is kept forbids a delete.

    Attributes
    ----------
    record : str
        The name of the type of the record that forbids it.
    id : UUID
        That record.
    field : str
        Its field that holds the target.
    target : UUID
        What would have been deleted.
    """

    record: str
    id: UUID
    field: str
    target: UUID
    code: ClassVar[Enum] = LedgerCode.DELETE_BLOCKED

    def render(self) -> str:
        return f"{self.record} {self.id} holds {self.target} in {self.field!r}, which forbids deleting it"


@dataclass(frozen=True, slots=True)
class GoalInvalid:
    """A goal that cannot be (a record's own check).

    Attributes
    ----------
    problem : GoalProblem
        What is wrong.
    amount : Decimal
        The amount it was given.
    """

    problem: GoalProblem
    amount: Decimal
    code: ClassVar[Enum] = LedgerCode.GOAL_INVALID

    def render(self) -> str:
        if self.problem is GoalProblem.AMOUNT_NOT_POSITIVE:
            return f"a goal needs a positive amount, got {self.amount}"
        if self.problem is GoalProblem.TARGET_NOT_ONE:
            return "a goal is set on a category or on a group, and on exactly one of them"
        return "a goal on a category needs a unit of time (per week, month, quarter or year)"


@dataclass(frozen=True, slots=True)
class AmountLimitInvalid:
    """An amount limit of a rule that cannot be.

    Attributes
    ----------
    problem : AmountProblem
        What is wrong.
    minimum : Decimal
        The smallest amount it was given.
    maximum : Decimal or None
        The largest amount it was given.
    """

    problem: AmountProblem
    minimum: Decimal
    maximum: Decimal | None
    code: ClassVar[Enum] = LedgerCode.AMOUNT_LIMIT_INVALID

    def render(self) -> str:
        if self.problem is AmountProblem.NOT_A_NUMBER:
            return "an amount limit must be a number"
        if self.problem is AmountProblem.NEGATIVE_MINIMUM:
            return "the smallest amount cannot be negative; the direction picks expenses or income"
        if self.problem is AmountProblem.MAXIMUM_BELOW_MINIMUM:
            return f"the largest amount ({self.maximum}) is below the smallest ({self.minimum})"
        return "this amount limit lets every amount through"


@dataclass(frozen=True, slots=True)
class DateLimitInvalid:
    """A date limit of a rule that cannot be.

    Attributes
    ----------
    problem : DateProblem
        What is wrong.
    weekdays : tuple[int, ...]
        The weekdays it was given, sorted.
    days_of_month : tuple[int, ...]
        The days of the month it was given, sorted.
    start, end : date or None
        The first and last day it was given.
    """

    problem: DateProblem
    weekdays: tuple[int, ...]
    days_of_month: tuple[int, ...]
    start: date | None
    end: date | None
    code: ClassVar[Enum] = LedgerCode.DATE_LIMIT_INVALID

    def render(self) -> str:
        if self.problem is DateProblem.WEEKDAY_OUT_OF_RANGE:
            return f"weekdays must be 0 (Monday) to 6 (Sunday), got {list(self.weekdays)}"
        if self.problem is DateProblem.DAY_OF_MONTH_OUT_OF_RANGE:
            return f"days of the month must be 1 to 31, got {list(self.days_of_month)}"
        if self.problem is DateProblem.END_BEFORE_START:
            return f"the last day ({self.end}) is before the first day ({self.start})"
        return "this date limit lets every day through"


@dataclass(frozen=True, slots=True)
class ConfidenceOutOfRange:
    """A confidence that is not a percentage.

    Attributes
    ----------
    confidence : float
        What was given.
    """

    confidence: float
    code: ClassVar[Enum] = LedgerCode.CONFIDENCE_OUT_OF_RANGE

    def render(self) -> str:
        return f"confidence must be between 0 and 100, got {self.confidence}"


@dataclass(frozen=True, slots=True)
class TimestampNotAware:
    """A transaction date with no time zone.

    Attributes
    ----------
    moment : datetime
        What was given.
    """

    moment: datetime
    code: ClassVar[Enum] = LedgerCode.TIMESTAMP_NOT_AWARE

    def render(self) -> str:
        return (f"a transaction date must be timezone-aware, got {self.moment!r}; "
                f"use budgie.utils.timeutil.as_utc")


class LedgerRefused(Refused, ValueError):
    """The ledger refused a change, or a record it was asked to hold.

    A ``ValueError`` too, so what caught that before still does.

    Parameters
    ----------
    violations : Sequence[Violation]
        What is wrong (at least one), each a violation of this module.
    """


class LedgerMisused(ValueError):
    """The ledger was handed a record that cannot be placed at all: one id for two records, a type it does not know.

    It is **not** a ``Refused``: a person can do nothing about it and did not cause it. It is a bug of the program, so it must
    look like one at the top of the application.
    """


#: Every violation of this module, for a test that proves each one follows the protocol.
ALL: Final[tuple[type, ...]] = (
    AccountNameTaken, CategoryNameTaken, PersonNameTaken, GroupNameTaken, RecordMissing, LevelInconsistent, RootNotAKind, CategoryTooDeep,
    RecordInvalid, KeyTaken, ReferenceLoop, DeleteBlocked, GoalInvalid, AmountLimitInvalid,
    DateLimitInvalid, ConfidenceOutOfRange, TimestampNotAware,
)

__all__ = [
    "ALL", "AccountNameTaken", "AmountLimitInvalid", "AmountProblem", "CategoryNameTaken", "CategoryTooDeep",
    "ConfidenceOutOfRange", "Dangling", "DateLimitInvalid", "DateProblem", "DeleteBlocked", "GoalInvalid",
    "GoalProblem", "GroupNameTaken", "KeyTaken", "LedgerCode", "LedgerRefused", "LedgerMisused", "LevelInconsistent", "PersonNameTaken", "RecordInvalid",
    "RecordMissing", "ReferenceLoop", "RootNotAKind", "TimestampNotAware", "root_kind_sentence", "said",
]
