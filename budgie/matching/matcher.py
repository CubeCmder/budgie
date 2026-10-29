"""Evaluating rule specs against transactions: pure functions over the data in ``budgie.ledger.records.rules``.

A spec is compiled once into a small function (``compile_spec``), which is then run on many
transactions. That keeps a categorization run fast: the type of each spec is looked up once, and
the lower-case form of a transaction's text is made once, not once per rule. ``score`` and
``evaluate`` are the one-off forms of the same code, so there is a single definition of what a
match is.

For many transactions, ``KeywordScores`` computes every keyword score in one multi-threaded batch
(rapidfuzz ``cdist``), and compiled keyword matchers read from it. It uses the same scorer, so the
scores are identical to the one-at-a-time path, which remains the fallback for anything the batch
did not cover.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Optional, Union

import numpy as np
from rapidfuzz import fuzz, process

from budgie.ledger.records.rules import (
    AllOf, AmountConstraint, AnyOf, Constraint, Direction, KeywordSpec, MatchField, Not, RegexSpec, RuleBody,
    RuleRecord, RuleSpec,
)
from budgie.ledger.records.transaction import TransactionRecord


@dataclass(frozen=True, slots=True)
class Probe:
    """A transaction prepared for matching: its text in the forms rules ask for.

    Attributes
    ----------
    transaction : TransactionRecord
        The transaction itself, for rules that look at more than text.
    description, merchant : str
        The text as it is.
    description_lower, merchant_lower : str
        The same text in lower case, made once.
    """

    transaction: TransactionRecord
    description: str
    merchant: str
    description_lower: str
    merchant_lower: str

    @classmethod
    def of(cls, transaction: TransactionRecord) -> Probe:
        """Prepare one transaction."""
        return cls(transaction, transaction.description, transaction.merchant,
                   transaction.description.lower(), transaction.merchant.lower())


#: A compiled spec: the confidence (0-100) of a match, or ``None`` for no match.
Matcher = Callable[[Probe], Optional[float]]

#: Below this cutoff most text and keyword pairs score above it, so a table of the scores that reach
#: the cutoff would hold nearly every pair. The batch is only worth building above it.
BATCH_MIN_CUTOFF = 50.0

#: Texts compared per ``cdist`` call, which bounds the size of the matrix held in memory at once.
_CHUNK = 4096


class KeywordScores:
    """Fuzzy keyword scores for many texts at once.

    The scores that reach ``cutoff`` are kept; every other known pair scores below it. A pair of a
    text and a keyword that were not given to ``build`` is unknown, and ``lookup`` says so.

    Attributes
    ----------
    cutoff : float
        Scores below this were dropped.
    """

    __slots__ = ("cutoff", "_texts", "_keywords", "_hits")

    def __init__(
        self, cutoff: float, texts: frozenset[str], keywords: frozenset[str], hits: dict[tuple[str, str], float]
    ) -> None:
        self.cutoff = cutoff
        self._texts = texts
        self._keywords = keywords
        self._hits = hits

    @classmethod
    def build(cls, texts: Iterable[str], keywords: Iterable[str], cutoff: float) -> KeywordScores:
        """Score every text against every keyword in multi-threaded batches.

        Parameters
        ----------
        texts : Iterable[str]
            Lower-case texts; repeated ones are scored once and empty ones are skipped.
        keywords : Iterable[str]
            Lower-case keywords; repeated ones are scored once and empty ones are skipped.
        cutoff : float
            Scores below this are dropped. See ``BATCH_MIN_CUTOFF``.

        Returns
        -------
        KeywordScores
            The scores that reached ``cutoff``, computed with ``partial_ratio`` like a single comparison.
        """
        distinct_texts = sorted({text for text in texts if text})
        distinct_keywords = sorted({keyword for keyword in keywords if keyword})
        hits: dict[tuple[str, str], float] = {}
        if distinct_texts and distinct_keywords:
            for start in range(0, len(distinct_texts), _CHUNK):
                block = distinct_texts[start:start + _CHUNK]
                matrix = process.cdist(block, distinct_keywords, scorer=fuzz.partial_ratio,
                                       score_cutoff=cutoff, workers=-1, dtype=np.float64)
                for row, column in zip(*np.nonzero(matrix > 0)):
                    hits[(block[row], distinct_keywords[column])] = float(matrix[row, column])
        return cls(cutoff, frozenset(distinct_texts), frozenset(distinct_keywords), hits)

    def lookup(self, text: str, keyword: str) -> Optional[float]:
        """The score of a text against a keyword.

        Returns
        -------
        float or None
            The score when it reached the cutoff, 0 when it did not, and ``None`` when the pair
            was not part of the batch (the caller then compares them directly).
        """
        if text not in self._texts or keyword not in self._keywords:
            return None
        return self._hits.get((text, keyword), 0.0)


def keywords_of(spec: RuleSpec) -> Iterator[str]:
    """The lower-case keywords a spec compares, at any depth (for building a ``KeywordScores``).

    A keyword under ``Not`` is left out: it is judged without a cutoff, so the batch cannot serve it.
    """
    if isinstance(spec, KeywordSpec):
        yield spec.keyword.lower()
    elif isinstance(spec, (AllOf, AnyOf)):
        for child in spec.specs:
            yield from keywords_of(child)


@lru_cache(maxsize=4096)
def _compile(pattern: str) -> Optional[re.Pattern[str]]:
    """Compile a pattern once, case-insensitively; ``None`` when it is not a valid expression."""
    try:
        return re.compile(pattern, re.IGNORECASE)
    except re.error:
        return None


def _never(probe: Probe) -> Optional[float]:
    """A matcher that never matches (an invalid pattern, an empty keyword, no conditions)."""
    return None


def compile_spec(spec: RuleSpec, cutoff: float = 0.0, scores: Optional[KeywordScores] = None) -> Matcher:
    """Turn a spec into a function that scores a prepared transaction.

    Parameters
    ----------
    spec : RuleSpec
        The criterion.
    cutoff : float, optional
        A score below this counts as no match, and fuzzy comparison stops early, which is much
        faster when most keywords do not match. Default 0: report every match.
    scores : KeywordScores, optional
        Keyword scores computed ahead in one batch. Used only when built with the same ``cutoff``;
        a pair it does not know is compared directly, so the result never depends on its coverage.

    Returns
    -------
    Matcher
        ``None`` for no match or a score below ``cutoff``; otherwise a confidence from 0 to 100:
        100 for exact criteria, the fuzzy score for keywords, the weakest child for ``AllOf`` and
        the strongest for ``AnyOf``.
    """
    if isinstance(spec, RegexSpec):
        compiled = _compile(spec.pattern)
        if compiled is None:
            return _never
        search = compiled.search
        in_description = spec.field in (MatchField.ANY, MatchField.DESCRIPTION)
        in_merchant = spec.field in (MatchField.ANY, MatchField.MERCHANT)

        def regex(probe: Probe) -> Optional[float]:
            if in_description and probe.description and search(probe.description):
                return 100.0
            if in_merchant and probe.merchant and search(probe.merchant):
                return 100.0
            return None

        return regex

    if isinstance(spec, KeywordSpec):
        keyword = spec.keyword.lower()
        if not keyword:
            return _never
        floor = max(cutoff, spec.threshold)
        partial_ratio = fuzz.partial_ratio
        batch = scores if scores is not None and scores.cutoff == cutoff else None
        if batch is not None:
            lookup = batch.lookup

            def batched(probe: Probe) -> Optional[float]:
                best = lookup(probe.description_lower, keyword)
                if best is None:
                    best = partial_ratio(probe.description_lower, keyword, score_cutoff=floor)
                if probe.merchant_lower:
                    other = lookup(probe.merchant_lower, keyword)
                    if other is None:
                        other = partial_ratio(probe.merchant_lower, keyword, score_cutoff=floor)
                    best = max(best, other)
                return float(best) if best > 0 and best >= floor else None

            return batched

        def fuzzy(probe: Probe) -> Optional[float]:
            best = partial_ratio(probe.description_lower, keyword, score_cutoff=floor)
            if probe.merchant_lower:
                best = max(best, partial_ratio(probe.merchant_lower, keyword, score_cutoff=floor))
            return float(best) if best > 0 and best >= floor else None

        return fuzzy

    if isinstance(spec, AllOf):
        # The weakest child decides, so a cutoff that holds for the whole holds for each child.
        children = [compile_spec(child, cutoff, scores) for child in spec.specs]
        if not children:
            return _never

        def all_of(probe: Probe) -> Optional[float]:
            weakest = 100.0
            for child in children:
                found = child(probe)
                if found is None:
                    return None
                weakest = min(weakest, found)
            return weakest

        return all_of

    if isinstance(spec, AnyOf):
        options = [compile_spec(child, cutoff, scores) for child in spec.specs]

        def any_of(probe: Probe) -> Optional[float]:
            strongest: Optional[float] = None
            for option in options:
                found = option(probe)
                if found is not None and (strongest is None or found > strongest):
                    strongest = found
            return strongest

        return any_of

    # Not: the child is judged without a cutoff, because a weak match is still a match to be excluded.
    excluded = compile_spec(spec.spec)

    def negation(probe: Probe) -> Optional[float]:
        return 100.0 if excluded(probe) is None else None

    return negation


#: A compiled limit: whether a transaction passes it.
Check = Callable[[TransactionRecord], bool]


def compile_constraint(constraint: Constraint) -> Check:
    """Turn an amount or date limit into a function that tests a transaction.

    Parameters
    ----------
    constraint : Constraint
        The limit.

    Returns
    -------
    Check
        ``True`` when the transaction passes. An amount is compared without its sign (the direction
        reads the sign: an expense is below zero, income is zero or more); a date is the UTC day.
    """
    if isinstance(constraint, AmountConstraint):
        minimum, maximum, direction = constraint.minimum, constraint.maximum, constraint.direction

        def amount_passes(transaction: TransactionRecord) -> bool:
            amount = transaction.amount
            if direction is Direction.EXPENSE and amount >= 0:
                return False
            if direction is Direction.INCOME and amount < 0:
                return False
            size = abs(amount)
            return size >= minimum and (maximum is None or size <= maximum)

        return amount_passes

    weekdays, days_of_month, start, end = constraint.weekdays, constraint.days_of_month, constraint.start, constraint.end

    def date_passes(transaction: TransactionRecord) -> bool:
        day = transaction.date.date()
        if weekdays and day.weekday() not in weekdays:
            return False
        if days_of_month and day.day not in days_of_month:
            return False
        return (start is None or day >= start) and (end is None or day <= end)

    return date_passes


def compile_limits(constraints: Sequence[Constraint]) -> Optional[Check]:
    """Combine the limits of a rule into one function.

    Parameters
    ----------
    constraints : Sequence[Constraint]
        The limits of a rule.

    Returns
    -------
    Check or None
        ``None`` when there is no limit, so a caller can skip the test. Otherwise ``True`` for a
        transaction that passes every limit.
    """
    checks = [compile_constraint(constraint) for constraint in constraints]
    if not checks:
        return None

    def passes_all(transaction: TransactionRecord) -> bool:
        return all(check(transaction) for check in checks)

    return passes_all


def compile_rule_text(rule: RuleRecord, minimum: float = 0.0, scores: Optional[KeywordScores] = None) -> Optional[Matcher]:
    """Turn the text part of a rule into a function that gives the confidence it asserts for a prepared transaction.

    The limits of the rule are not tested here (see ``compile_limits``): the answer depends on the text only,
    so a caller may keep it for every transaction with the same description and merchant.

    Parameters
    ----------
    rule : RuleRecord
        The rule.
    minimum : float, optional
        A confidence below this counts as no match. Default 0: report every match.
    scores : KeywordScores, optional
        Keyword scores computed ahead (see ``compile_spec``); built for ``minimum``.

    Returns
    -------
    Matcher or None
        ``None`` when the rule can never reach ``minimum``: it is disabled, or its own confidence
        is lower. Otherwise the spec's score capped by the rule's confidence.
    """
    if not rule.enabled or rule.confidence < minimum:
        return None
    inner = compile_spec(rule.spec, minimum, scores)
    cap = rule.confidence

    def matcher(probe: Probe) -> Optional[float]:
        found = inner(probe)
        return None if found is None else min(found, cap)

    return matcher


def compile_rule(rule: RuleRecord, minimum: float = 0.0, scores: Optional[KeywordScores] = None) -> Optional[Matcher]:
    """Turn a whole rule, text and limits, into a function that gives the confidence it asserts for a prepared transaction.

    Parameters
    ----------
    rule : RuleRecord
        The rule.
    minimum : float, optional
        A confidence below this counts as no match. Default 0: report every match.
    scores : KeywordScores, optional
        Keyword scores computed ahead (see ``compile_spec``); built for ``minimum``.

    Returns
    -------
    Matcher or None
        ``None`` when the rule can never reach ``minimum`` (see ``compile_rule_text``). Otherwise the
        text's confidence for a transaction that also passes every limit, and ``None`` for one that does not.
    """
    text = compile_rule_text(rule, minimum, scores)
    limits = compile_limits(rule.constraints)
    if text is None or limits is None:
        return text

    def matcher(probe: Probe) -> Optional[float]:
        found = text(probe)
        return found if found is not None and limits(probe.transaction) else None

    return matcher


def score(spec: RuleSpec, txn: TransactionRecord, cutoff: float = 0.0) -> Optional[float]:
    """How well one transaction satisfies a spec (see ``compile_spec``).

    Parameters
    ----------
    spec : RuleSpec
        The criterion.
    txn : TransactionRecord
        The transaction under test.
    cutoff : float, optional
        A score below this is reported as no match. Default 0.

    Returns
    -------
    float or None
        ``None`` when the spec does not match or scores below ``cutoff``, otherwise 0 to 100.
    """
    return compile_spec(spec, cutoff)(Probe.of(txn))


def evaluate(rule: RuleRecord, txn: TransactionRecord, minimum: float = 0.0) -> Optional[float]:
    """The confidence a rule asserts for one transaction (see ``compile_rule``).

    Parameters
    ----------
    rule : RuleRecord
        The rule; a disabled rule never matches.
    txn : TransactionRecord
        The transaction under test.
    minimum : float, optional
        A confidence below this counts as no match. Default 0.

    Returns
    -------
    float or None
        ``None`` for no match, otherwise the spec's score capped by the rule's own confidence.
    """
    matcher = compile_rule(rule, minimum)
    return None if matcher is None else matcher(Probe.of(txn))


def is_exact(spec: RuleSpec) -> bool:
    """Whether a spec is deterministic. Exact rules outrank fuzzy ones of the same specificity.

    Parameters
    ----------
    spec : RuleSpec
        The criterion.

    Returns
    -------
    bool
        False for a keyword and for any combination that contains one, true otherwise.
    """
    if isinstance(spec, RegexSpec):
        return True
    if isinstance(spec, KeywordSpec):
        return False
    if isinstance(spec, Not):
        return is_exact(spec.spec)
    return all(is_exact(child) for child in spec.specs)


def is_text_only(spec: RuleSpec) -> bool:
    """Whether a spec looks only at a transaction's description and merchant.

    Parameters
    ----------
    spec : RuleSpec
        The criterion.

    Returns
    -------
    bool
        True when two transactions with the same description and merchant always get the same
        score, so a run may evaluate such a pair once. A kind this function does not know is
        assumed to look at more (an amount, a date, an account) and gives False.
    """
    if isinstance(spec, (RegexSpec, KeywordSpec)):
        return True
    if isinstance(spec, Not):
        return is_text_only(spec.spec)
    if isinstance(spec, (AllOf, AnyOf)):
        return all(is_text_only(child) for child in spec.specs)
    return False


def describe(spec: RuleSpec) -> str:
    """A short human form, stored with a categorization to say why it was made.

    Parameters
    ----------
    spec : RuleSpec
        The criterion.

    Returns
    -------
    str
        The pattern or keyword for a leaf; ``(a) AND (b)``, ``(a) OR (b)`` or ``NOT (a)`` otherwise.
    """
    if isinstance(spec, RegexSpec):
        return spec.pattern
    if isinstance(spec, KeywordSpec):
        return spec.keyword
    if isinstance(spec, AllOf):
        return " AND ".join(f"({describe(child)})" for child in spec.specs)
    if isinstance(spec, AnyOf):
        return " OR ".join(f"({describe(child)})" for child in spec.specs)
    return f"NOT ({describe(spec.spec)})"


_WEEKDAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def describe_constraint(constraint: Constraint) -> str:
    """A short human form of an amount or date limit.

    Parameters
    ----------
    constraint : Constraint
        The limit.

    Returns
    -------
    str
        For example ``expense from 20 to 100``, ``income of at least 500``, ``amount of exactly 788.42``
        or ``on Mon, Fri, on day 1, 15 of the month, from 2026-07-01``.
    """
    if isinstance(constraint, AmountConstraint):
        word = {Direction.ANY: "amount", Direction.EXPENSE: "expense", Direction.INCOME: "income"}[constraint.direction]
        low = format(constraint.minimum, "f")
        if constraint.maximum is None:
            return word if constraint.minimum == 0 else f"{word} of at least {low}"
        high = format(constraint.maximum, "f")
        if constraint.minimum == constraint.maximum:
            return f"{word} of exactly {low}"
        if constraint.minimum == 0:
            return f"{word} up to {high}"
        return f"{word} from {low} to {high}"
    parts = []
    if constraint.weekdays:
        parts.append("on " + ", ".join(_WEEKDAY_NAMES[day] for day in sorted(constraint.weekdays)))
    if constraint.days_of_month:
        parts.append("on day " + ", ".join(str(day) for day in sorted(constraint.days_of_month)) + " of the month")
    if constraint.start and constraint.end:
        parts.append(f"from {constraint.start} to {constraint.end}")
    elif constraint.start:
        parts.append(f"from {constraint.start}")
    elif constraint.end:
        parts.append(f"until {constraint.end}")
    return ", ".join(parts)


def describe_rule(rule: Union[RuleRecord, RuleBody]) -> str:
    """The spec of a rule and its limits in one short line: what the user sees, and what identifies the rule.

    Parameters
    ----------
    rule : RuleRecord or RuleBody
        The rule.

    Returns
    -------
    str
        ``describe(rule.spec)``, followed by ``WITH`` and the limits when there are any.
    """
    text = describe(rule.spec)
    if not rule.constraints:
        return text
    return f"({text}) WITH {', '.join(describe_constraint(c) for c in rule.constraints)}"


def errors(spec: RuleSpec) -> list[str]:
    """Configuration problems in a spec, at any depth.

    Parameters
    ----------
    spec : RuleSpec
        The criterion.

    Returns
    -------
    list[str]
        One message per invalid regular expression, per empty keyword and per empty combination.
        Empty when the spec is sound. A spec with problems is allowed to exist; it just never matches.
    """
    if isinstance(spec, RegexSpec):
        return [] if _compile(spec.pattern) is not None else [f"invalid regular expression {spec.pattern!r}"]
    if isinstance(spec, KeywordSpec):
        return [] if spec.keyword.strip() else ["empty keyword"]
    if isinstance(spec, Not):
        return errors(spec.spec)
    found = ["no conditions"] if not spec.specs else []
    for child in spec.specs:
        found.extend(errors(child))
    return found
