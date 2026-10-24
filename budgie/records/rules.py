"""Categorization rules as immutable data.

A rule says "a transaction like this belongs in that category". It has two parts. The *spec* is the
criterion, a small frozen tree of values (a regex, a keyword, or a combination of them). The
*record* is the spec together with its target category and the knobs the user turns (confidence,
priority, enabled). How a spec is evaluated lives in ``budgie.matching``; nothing here runs code.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Union

from budgie.ids import CategoryId, RuleId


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
        The expression. An invalid one is allowed to exist (it never matches); ``budgie.matching.errors``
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


def _check_confidence(confidence: float) -> None:
    """Raise ``ValueError`` unless ``confidence`` is a percentage."""
    if not 0.0 <= confidence <= 100.0:
        raise ValueError(f"confidence must be between 0 and 100, got {confidence}")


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
    """

    spec: RuleSpec
    confidence: float = 100.0
    priority: int = 0
    enabled: bool = True

    def __post_init__(self) -> None:
        _check_confidence(self.confidence)

    def to_record(self, rule_id: RuleId, category_id: CategoryId) -> RuleRecord:
        """The rule record with this content, given an identity and a target."""
        return RuleRecord(rule_id, category_id, self.spec, self.confidence, self.priority, self.enabled)


@dataclass(frozen=True)
class RuleRecord:
    """One rule of the ledger.

    Attributes
    ----------
    id : RuleId
        Identity of the rule.
    category_id : CategoryId
        The category a match assigns. The state does not require it to exist: when its category
        is deleted the rule stays, detached, and can be pointed at another category later. The
        engine ignores a detached rule.
    spec : RuleSpec
        The criterion.
    confidence : float
        Upper limit, 0 to 100, on the confidence a match reports.
    priority : int
        Tie-break between rules of equal specificity; higher wins.
    enabled : bool
        A disabled rule is kept but never used.
    """

    id: RuleId
    category_id: CategoryId
    spec: RuleSpec
    confidence: float = 100.0
    priority: int = 0
    enabled: bool = True

    def __post_init__(self) -> None:
        _check_confidence(self.confidence)

    @property
    def body(self) -> RuleBody:
        """The content of the rule, without its identity or target."""
        return RuleBody(self.spec, self.confidence, self.priority, self.enabled)
