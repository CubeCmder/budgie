"""Categorization rules as immutable data.

A rule says "a transaction like this belongs in that category". It has two parts. The *spec* is the
criterion, a small frozen tree of values (a regex, a keyword, or a combination of them). The
*record* is the spec together with its target category and the knobs the user turns (confidence,
priority, enabled). How a spec is evaluated lives in ``budgie.matching.matcher``; nothing here runs code.

A rule may also carry *limits* on the amount and the date of a transaction. They are a field of the
rule, beside the spec, never part of it: every rule has a spec that reads text, so no rule can be
made of limits alone.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum
from typing import Optional, Union

from budgie.graph import Node, Ref, node
from budgie.ledger.ids import CategoryId, RuleId
from budgie.ledger.records.categories import CategoryRecord
from budgie.ledger.violations import (
    AmountLimitInvalid, AmountProblem, ConfidenceOutOfRange, DateLimitInvalid, DateProblem, LedgerRefused,
)


class MatchField(str, Enum):
    """Which text of a transaction a text criterion looks at."""
    ANY = "any"
    DESCRIPTION = "description"
    MERCHANT = "merchant"


@dataclass(frozen=True)
class RegexSpec:
    """A case-insensitive regular expression, searched (not anchored) in the chosen text.

    Attributes
    ----------
    pattern : str
        The expression. An invalid one is allowed to exist (it never matches); ``budgie.matching.matcher.errors``
        reports it.
    field : MatchField
        Where to search. Default: description and merchant.
    """

    pattern: str
    field: MatchField = MatchField.ANY


@dataclass(frozen=True)
class KeywordSpec:
    """A fuzzy keyword: the match score (0-100) is the confidence of the match.

    Attributes
    ----------
    keyword : str
        The word or phrase to look for, compared without regard to case.
    threshold : float
        Lowest score that counts as a match; weaker scores abstain.
    """

    keyword: str
    threshold: float = 0.0


@dataclass(frozen=True)
class AllOf:
    """Matches when every child matches; the confidence is the weakest child's. No children never match."""

    specs: tuple[RuleSpec, ...]


@dataclass(frozen=True)
class AnyOf:
    """Matches when any child matches; the confidence is the strongest child's."""

    specs: tuple[RuleSpec, ...]


@dataclass(frozen=True)
class Not:
    """Matches when the child does not. Meant as an exclusion inside ``AllOf``."""

    spec: RuleSpec


RuleSpec = Union[RegexSpec, KeywordSpec, AllOf, AnyOf, Not]


class Direction(str, Enum):
    """Which way money moves, by the sign of the amount (expenses are stored negative)."""
    ANY = "any"
    EXPENSE = "expense"
    INCOME = "income"      # zero counts as income, like the sign fallback of the categorizer


@dataclass(frozen=True)
class AmountConstraint:
    """The size of a transaction, compared without its sign; the sign is the ``direction``.

    Attributes
    ----------
    minimum : Decimal
        Smallest size that passes, inclusive. Never negative.
    maximum : Decimal or None
        Largest size that passes, inclusive; ``None`` for no upper limit. Equal to ``minimum`` for an exact amount.
    direction : Direction
        Whether only expenses, only income, or both pass.

    Raises
    ------
    LedgerRefused
        (a ``ValueError``) If a limit is not a finite number, ``minimum`` is negative, ``maximum`` is below ``minimum``, or
        the constraint lets every amount through.
    """

    minimum: Decimal = Decimal(0)
    maximum: Optional[Decimal] = None
    direction: Direction = Direction.ANY

    def __post_init__(self) -> None:
        if not self.minimum.is_finite() or (self.maximum is not None and not self.maximum.is_finite()):
            raise LedgerRefused([AmountLimitInvalid(AmountProblem.NOT_A_NUMBER, self.minimum, self.maximum)])
        if self.minimum < 0:
            raise LedgerRefused([AmountLimitInvalid(AmountProblem.NEGATIVE_MINIMUM, self.minimum, self.maximum)])
        if self.maximum is not None and self.maximum < self.minimum:
            raise LedgerRefused([AmountLimitInvalid(AmountProblem.MAXIMUM_BELOW_MINIMUM, self.minimum, self.maximum)])
        if self.minimum == 0 and self.maximum is None and self.direction is Direction.ANY:
            raise LedgerRefused([AmountLimitInvalid(AmountProblem.LETS_EVERYTHING_THROUGH, self.minimum, self.maximum)])


@dataclass(frozen=True)
class DateConstraint:
    """The calendar day of a transaction (its UTC date). Every part that is set must hold; an empty part allows all.

    Attributes
    ----------
    weekdays : frozenset[int]
        Days of the week that pass, 0 for Monday to 6 for Sunday (``date.weekday``).
    days_of_month : frozenset[int]
        Days of the month that pass, 1 to 31. A day a month does not have (31 in April) never passes there.
    start, end : date or None
        First and last day that pass, inclusive; ``None`` for no limit on that side.

    Raises
    ------
    LedgerRefused
        (a ``ValueError``) If a weekday or day of the month is out of range, ``end`` is before ``start``, or nothing is set.
    """

    weekdays: frozenset[int] = frozenset()
    days_of_month: frozenset[int] = frozenset()
    start: Optional[date] = None
    end: Optional[date] = None

    def __post_init__(self) -> None:
        if not self.weekdays <= frozenset(range(7)):
            raise LedgerRefused([self._invalid(DateProblem.WEEKDAY_OUT_OF_RANGE)])
        if not self.days_of_month <= frozenset(range(1, 32)):
            raise LedgerRefused([self._invalid(DateProblem.DAY_OF_MONTH_OUT_OF_RANGE)])
        if self.start is not None and self.end is not None and self.end < self.start:
            raise LedgerRefused([self._invalid(DateProblem.END_BEFORE_START)])
        if not (self.weekdays or self.days_of_month or self.start or self.end):
            raise LedgerRefused([self._invalid(DateProblem.LETS_EVERYTHING_THROUGH)])

    def _invalid(self, problem: DateProblem) -> DateLimitInvalid:
        """The violation of this limit, with what it was given."""
        return DateLimitInvalid(problem, tuple(sorted(self.weekdays)), tuple(sorted(self.days_of_month)),
                                self.start, self.end)


#: A condition on something other than text. A rule holds these beside its spec; all of them must pass.
Constraint = Union[AmountConstraint, DateConstraint]


def _check_confidence(confidence: float) -> None:
    """Raise ``LedgerRefused`` (a ``ValueError``) unless ``confidence`` is a percentage."""
    if not 0.0 <= confidence <= 100.0:
        raise LedgerRefused([ConfidenceOutOfRange(confidence)])


@dataclass(frozen=True)
class RuleBody:
    """A rule without an identity or a target: what a file says about a rule before it is placed.

    Attributes
    ----------
    spec : RuleSpec
        The criterion.
    confidence : float
        Upper limit, 0 to 100, on the confidence a match reports.
    priority : int
        Tie-break between rules of equal specificity; higher wins.
    enabled : bool
        A disabled rule is kept but never used.
    constraints : tuple[Constraint, ...]
        Amount and date limits that must all pass, beside a match of the spec. Empty: no limit.
    """

    spec: RuleSpec
    confidence: float = 100.0
    priority: int = 0
    enabled: bool = True
    constraints: tuple[Constraint, ...] = ()

    def __post_init__(self) -> None:
        _check_confidence(self.confidence)

    def to_record(self, rule_id: RuleId, category_id: CategoryId) -> RuleRecord:
        """The rule record with this content, given an identity and a target."""
        return RuleRecord(rule_id, category_id, self.spec, self.confidence, self.priority, self.enabled, self.constraints)


@node
class RuleRecord(Node):
    """One rule of the ledger.

    Attributes
    ----------
    id : RuleId
        Identity of the rule.
    category_id : CategoryId or None
        The category a match assigns, which must exist. When that category is deleted the rule stays, detached
        (``None``), and can be pointed at another category later. The engine ignores a detached rule.
    spec : RuleSpec
        The criterion.
    confidence : float
        Upper limit, 0 to 100, on the confidence a match reports.
    priority : int
        Tie-break between rules of equal specificity; higher wins.
    enabled : bool
        A disabled rule is kept but never used.
    constraints : tuple[Constraint, ...]
        Amount and date limits that must all pass, beside a match of the spec. Empty: no limit.
    """

    id: RuleId
    category_id: Optional[Ref[CategoryRecord]]
    spec: RuleSpec
    confidence: float = 100.0
    priority: int = 0
    enabled: bool = True
    constraints: tuple[Constraint, ...] = ()

    def __post_init__(self) -> None:
        Node.__post_init__(self)   # settles the id (zero-argument super() does not work in a slotted dataclass)
        _check_confidence(self.confidence)

    @property
    def body(self) -> RuleBody:
        """The content of the rule, without its identity or target."""
        return RuleBody(self.spec, self.confidence, self.priority, self.enabled, self.constraints)
