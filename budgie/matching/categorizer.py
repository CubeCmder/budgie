"""The categorization engine: rules in, a previewable change out.

``categorize`` reads a state, decides for each transaction what its rules say, and returns a
``CategorizationRun``. The run is a plain ``LedgerState -> LedgerState`` change with a label and a
report, so it goes through ``Session.preview`` and ``commit`` like every other change: the user sees
the diff first, and one undo reverses the whole run. Nothing is mutated while deciding.

How the rules decide
--------------------
1. Every enabled rule whose category exists is tried on the transaction. A rule whose category was
   deleted (a detached rule) is ignored.
2. Matches weaker than ``minimum_confidence`` are never considered. This comes before ranking,
   so a weak fuzzy hit on a subcategory can never hide a strong exact rule on a category above it,
   and it keeps a run fast: fuzzy comparison stops early below the minimum.
3. The rest are ranked best first by ``(precision, exactness, priority, confidence)``:
   a subcategory beats a category and a category beats a type; an exact rule beats a fuzzy one;
   then the user's priority; then the confidence. A last tie is settled by rule id, so a run is
   reproducible.
4. The best match is assigned if the ``OverridePolicy`` allows it to replace what the transaction
   has now.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional

from budgie.ledger.records.categorization import Categorization, CategorizationSource, OverridePolicy
from budgie.utils.errors import PlannedWork, StalePlanError
from budgie.ledger.ids import CategoryId, RuleId, TransactionId
from budgie.utils.progress import ProgressCallback, report as report_progress
from budgie.matching.matcher import (
    BATCH_MIN_CUTOFF, Check, KeywordScores, Matcher, Probe, compile_limits, compile_rule_text, describe_rule, errors,
    is_exact, is_text_only, keywords_of,
)
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord
from budgie.ledger.records.rules import RuleRecord
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.state import LedgerState

#: Lowest confidence an automatic assignment may have. One value for every caller.
DEFAULT_MINIMUM_CONFIDENCE = 85.0

#: Stored with a categorization made by the sign fallback, in place of a rule's text.
SIGN_FALLBACK_PATTERN = "sign-fallback"

#: How many transactions pass between two progress reports (a report per transaction would cost more than the work).
PROGRESS_EVERY = 500

# The names of the level-One categories the sign fallback files into.
_INCOME, _EXPENSE = "Income", "Expense"


@dataclass(frozen=True)
class Candidate:
    """One rule that matched a transaction, together with the category it would assign.

    Attributes
    ----------
    rule : RuleRecord
        The rule that matched.
    category : CategoryRecord
        The category the rule targets.
    level : CategoryLevel
        The level of that category (derived from the tree when the engine looked at the rules).
    confidence : float
        The confidence of the match, 0 to 100, already limited by the rule's own confidence.
    exact : bool
        Whether the rule is deterministic (no fuzzy keyword in it).
    """

    rule: RuleRecord
    category: CategoryRecord
    level: CategoryLevel
    confidence: float
    exact: bool

    @property
    def sort_key(self) -> tuple[int, int, int, float]:
        """Ranking key, larger is better: precision, exactness, priority, confidence."""
        return (int(self.level), int(self.exact), self.rule.priority, self.confidence)

    @property
    def source(self) -> CategorizationSource:
        """Exact rules count as regex assignments and fuzzy ones as keyword assignments."""
        return CategorizationSource.AUTO_REGEX if self.exact else CategorizationSource.AUTO_KEYWORD

    def categorization(self) -> Categorization:
        """The categorization this candidate would store."""
        return Categorization(
            target_id=self.category.id,
            source=self.source,
            confidence=self.confidence,
            matched_pattern=describe_rule(self.rule),
            matched_rule_id=self.rule.id,
        )


class Outcome(Enum):
    """What the run decided for one transaction."""
    APPLY = "apply"                        # assign the best candidate
    CLEAR = "clear"                        # nothing matches any more: remove a stale automatic assignment
    UNCHANGED = "unchanged"                # the transaction already has exactly this assignment
    NO_MATCH = "no_match"                  # no rule reached the minimum confidence and nothing is removed
    POLICY_SKIP = "policy_skip"            # the policy forbids replacing what the transaction has
    FALLBACK = "fallback"                  # filed under Income or Expense by the sign of the amount


@dataclass(frozen=True)
class Decision:
    """What the run decided for one transaction.

    Attributes
    ----------
    transaction_id : TransactionId
        The transaction.
    outcome : Outcome
        The decision.
    candidate : Candidate or None
        The best match, when there was one. For ``APPLY`` it is what is assigned.
    previous : Categorization or None
        What the transaction had before.
    assigned : Categorization or None
        What it has after: set for ``APPLY`` and ``FALLBACK``, ``None`` otherwise.
    """

    transaction_id: TransactionId
    outcome: Outcome
    candidate: Optional[Candidate] = None
    previous: Optional[Categorization] = None
    assigned: Optional[Categorization] = None


@dataclass(frozen=True)
class CategorizationReport:
    """Numbers and warnings about a run, for a preview dialog.

    Attributes
    ----------
    processed : int
        Transactions looked at.
    counts : dict[Outcome, int]
        How many transactions got each outcome.
    by_precision : dict[str, int]
        Assignments made by level: ``"type"``, ``"category"`` and ``"subcategory"``.
    by_source : dict[CategorizationSource, int]
        Assignments made by regex-like and keyword-like rules.
    rule_problems : tuple[str, ...]
        Rules that are not sound (a broken regex), as ``"Expense > Food: (  - invalid ..."``.
    notes : tuple[str, ...]
        Things to know, such as a missing Income root for the sign fallback.
    """

    processed: int
    counts: dict[Outcome, int] = field(default_factory=dict)
    by_precision: dict[str, int] = field(default_factory=dict)
    by_source: dict[CategorizationSource, int] = field(default_factory=dict)
    rule_problems: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()

    def count(self, outcome: Outcome) -> int:
        """How many transactions got ``outcome``."""
        return self.counts.get(outcome, 0)

    @property
    def changed(self) -> int:
        """Transactions whose categorization the run changes."""
        return self.count(Outcome.APPLY) + self.count(Outcome.CLEAR) + self.count(Outcome.FALLBACK)

    def __str__(self) -> str:
        lines = [f"{self.processed} processed, {self.changed} changed"]
        for outcome in Outcome:
            if self.count(outcome):
                lines.append(f"  {outcome.value}: {self.count(outcome)}")
        if self.rule_problems:
            lines.append(f"  {len(self.rule_problems)} rule problem(s)")
        return "\n".join(lines)


@dataclass(frozen=True)
class CategorizationRun:
    """A decided run, usable as a ``Session`` change.

    Calling it with the state it was computed for returns that state with the decisions applied.
    It refuses any other state, because the decisions were made by looking at this one.

    Attributes
    ----------
    base : LedgerState
        The state the run was computed against.
    decisions : tuple[Decision, ...]
        One per transaction in scope, oldest first.
    report : CategorizationReport
        The summary.
    label : str
        History label.
    """

    base: LedgerState
    decisions: tuple[Decision, ...]
    report: CategorizationReport
    label: str

    def __call__(self, state: LedgerState) -> LedgerState:
        """Apply the decisions.

        Parameters
        ----------
        state : LedgerState
            Must be ``base``.

        Returns
        -------
        LedgerState
            ``state`` with the new categorizations added and the stale ones removed; ``state``
            itself when nothing changes.

        Raises
        ------
        StalePlanError
            If ``state`` is not the state the run was computed for.
        """
        if state is not self.base:
            raise StalePlanError(PlannedWork.CATEGORIZATION)
        assign = [d.assigned.for_transaction(d.transaction_id) for d in self.decisions if d.assigned is not None]
        # A decision either assigns or clears a transaction, never both, so the two lists share no record. One
        # commit: the new categorizations and the stale ones leaving are checked and undone together.
        clear = state.categorizations.ids_of(d.transaction_id for d in self.decisions if d.outcome is Outcome.CLEAR)
        return state.edit(put=assign, delete=clear)


def _category_path(state: LedgerState, category: CategoryRecord) -> str:
    """``"Expense > Food > Groceries"`` for a category."""
    names = [category.name]
    while category.parent_id is not None and category.parent_id in state.categories:
        category = state.categories[category.parent_id]
        names.append(category.name)
    return " > ".join(reversed(names))


#: A rule ready to run: its compiled matcher, the rule, the category it targets and whether it is exact.
_Eligible = tuple[Matcher, RuleRecord, CategoryRecord, CategoryLevel, bool]


def _eligible(state: LedgerState, minimum: float, scores: Optional[KeywordScores] = None) -> list[_Eligible]:
    """The rules that can match: enabled, able to reach ``minimum``, with a category that exists.

    Parameters
    ----------
    state : LedgerState
        The ledger to read.
    minimum : float
        Weakest confidence of interest; rules are compiled for it, so fuzzy comparison stops early.
    scores : KeywordScores, optional
        Keyword scores computed ahead for the transactions of the run.

    Returns
    -------
    list[_Eligible]
        One entry per usable rule. Compiling happens once here, not once per transaction.
    """
    result = []
    for rule in state.rules.values():
        category = state.categories.get(rule.category_id) if rule.category_id is not None else None  # None: detached
        matcher = compile_rule_text(rule, minimum, scores) if category is not None else None
        if matcher is not None and category is not None:
            result.append((matcher, rule, category, state.level_of(category.id), is_exact(rule.spec)))
    return result


def _rank(candidate: Candidate) -> tuple[tuple[float, ...], str]:
    """Sort key putting the best candidate first, ties settled by rule id for reproducibility."""
    return (tuple(-part for part in candidate.sort_key), str(candidate.rule.id))


def _limits_of(eligible: list[_Eligible]) -> dict[RuleId, Check]:
    """The amount and date tests of the rules that have limits, by rule id; rules without limits are left out."""
    tests = ((rule.id, compile_limits(rule.constraints)) for _, rule, _, _, _ in eligible)
    return {rule_id: test for rule_id, test in tests if test is not None}


def _within_limits(found: list[Candidate], transaction: TransactionRecord, limits: dict[RuleId, Check]) -> list[Candidate]:
    """The candidates whose rule limits the transaction passes. The order is kept, because the rank ignores limits.

    Parameters
    ----------
    found : list[Candidate]
        The rules whose text matched, best first. Not changed: it may be shared by transactions with the same text.
    transaction : TransactionRecord
        The transaction to test.
    limits : dict[RuleId, Check]
        The tests of the rules that have limits (see ``_limits_of``).

    Returns
    -------
    list[Candidate]
        ``found`` itself when no rule has limits, otherwise a new list without the candidates that failed.
    """
    if not limits:
        return found
    return [c for c in found if c.rule.id not in limits or limits[c.rule.id](transaction)]


def _candidates(transaction: TransactionRecord, eligible: list[_Eligible]) -> list[Candidate]:
    """Every eligible rule whose text matches a transaction, best first. Limits are tested by ``_within_limits``."""
    probe = Probe.of(transaction)  # lower-case text is made once, not once per rule
    found = []
    for matcher, rule, category, level, exact in eligible:
        confidence = matcher(probe)
        if confidence is not None:
            found.append(Candidate(rule, category, level, confidence, exact))
    found.sort(key=_rank)
    return found


def explain(state: LedgerState, transaction_id: TransactionId) -> list[Candidate]:
    """Every rule that matches one transaction, best first, as the engine would rank them.

    Parameters
    ----------
    state : LedgerState
        The ledger to read.
    transaction_id : TransactionId
        The transaction to explain.

    Returns
    -------
    list[Candidate]
        Empty when no rule matches. The first entry is what ``categorize`` would assign, subject to
        the minimum confidence and the policy.

    Raises
    ------
    KeyError
        If the transaction does not exist.
    """
    transaction = state.transactions[transaction_id]
    eligible = _eligible(state, 0.0)
    return _within_limits(_candidates(transaction, eligible), transaction, _limits_of(eligible))


def categorize(
    state: LedgerState,
    transactions: Optional[Iterable[TransactionId]] = None,
    *,
    policy: OverridePolicy = OverridePolicy.SAFE,
    minimum_confidence: float = DEFAULT_MINIMUM_CONFIDENCE,
    type_fallback: bool = False,
    label: str = "",
    progress: Optional[ProgressCallback] = None,
) -> CategorizationRun:
    """Decide the categorization of transactions from the rules, without changing anything.

    Parameters
    ----------
    state : LedgerState
        The ledger to read.
    transactions : Iterable[TransactionId], optional
        The transactions in scope. Default: all of them.
    policy : OverridePolicy, optional
        Which existing categorizations may be replaced. Default ``OverridePolicy.SAFE``: replace
        automatic ones, never manual ones.
    minimum_confidence : float, optional
        Weakest confidence (0-100) an automatic assignment may have. Default 85.
    type_fallback : bool, optional
        After matching, file every transaction that is still uncategorized under the level-One
        category ``Income`` (amount 0 or more) or ``Expense`` (negative). Default false.
    label : str, optional
        History label. Default: ``"Categorize N transactions"``.
    progress : ProgressCallback, optional
        Called as ``progress(done, total)`` about every ``PROGRESS_EVERY`` transactions, first with
        ``done=0`` once the keyword scores are ready. It may raise ``Cancelled`` to stop the run.

    Returns
    -------
    CategorizationRun
        A change for ``Session.preview``; ``decisions`` and ``report`` say what it would do.

    Raises
    ------
    ValueError
        If ``minimum_confidence`` is outside 0-100, or ``transactions`` names unknown transactions.
    Cancelled
        If ``progress`` raised it. Nothing was changed: the function never writes to ``state``.
    """
    if not 0.0 <= minimum_confidence <= 100.0:
        raise ValueError(f"minimum_confidence must be between 0 and 100, got {minimum_confidence}")
    if transactions is None:
        scope = list(state.transactions.values())
    else:
        wanted = list(transactions)
        unknown = [str(t) for t in wanted if t not in state.transactions]
        if unknown:
            raise ValueError(f"unknown transactions: {sorted(unknown)}")
        scope = [state.transactions[t] for t in dict.fromkeys(wanted)]
    scope.sort(key=lambda t: (t.date, str(t.id)))  # a stable order: the HAMT has none

    eligible = _eligible(state, minimum_confidence, _keyword_scores(state, scope, minimum_confidence))
    decisions: list[Decision] = []
    limits = _limits_of(eligible)
    # Bank data repeats itself. While every rule looks only at the text, a description and merchant
    # seen before has the same text matches, so they are worked out once. The limits of a rule
    # (amount, date) are tested afterwards, on the matches of each transaction.
    by_text: Optional[dict[tuple[str, str], list[Candidate]]] = (
        {} if all(is_text_only(rule.spec) for _, rule, _, _, _ in eligible) else None
    )
    report_progress(progress, 0, len(scope))
    for position, transaction in enumerate(scope, start=1):
        if by_text is None:
            found = _candidates(transaction, eligible)
        else:
            text = (transaction.description, transaction.merchant)
            if text not in by_text:
                by_text[text] = _candidates(transaction, eligible)
            found = by_text[text]
        found = _within_limits(found, transaction, limits)
        existing = state.categorizations.get(transaction.id)
        decisions.append(_decide(transaction.id, found, existing, policy))
        if position % PROGRESS_EVERY == 0 or position == len(scope):
            report_progress(progress, position, len(scope))

    notes: list[str] = []
    if type_fallback:
        decisions, fallback_notes = _apply_fallback(state, scope, decisions)
        notes.extend(fallback_notes)

    problems = []
    for rule in state.rules.values():
        category = state.categories.get(rule.category_id) if rule.category_id is not None else None  # None: detached
        if rule.enabled and category is not None:
            for message in errors(rule.spec):
                problems.append(f"{_category_path(state, category)}: {describe_rule(rule)} - {message}")

    report = _report(decisions, state, tuple(sorted(problems)), tuple(notes))
    return CategorizationRun(state, tuple(decisions), report, label or f"Categorize {len(decisions)} transactions")


def _keyword_scores(
    state: LedgerState, scope: list[TransactionRecord], minimum: float
) -> Optional[KeywordScores]:
    """Score every keyword of the rules against every text of the run in one batch.

    Parameters
    ----------
    state : LedgerState
        The ledger to read.
    scope : list[TransactionRecord]
        The transactions of the run.
    minimum : float
        The minimum confidence of the run.

    Returns
    -------
    KeywordScores or None
        ``None`` when a batch does not pay: no keywords, no transactions, or a minimum so low that
        nearly every pair would be kept (see ``BATCH_MIN_CUTOFF``). Matching then compares pairs one by one.
    """
    if minimum < BATCH_MIN_CUTOFF:
        return None
    keywords = {keyword for rule in state.rules.values() for keyword in keywords_of(rule.spec)}
    if not keywords or not scope:
        return None
    texts = {text for t in scope for text in (t.description.lower(), t.merchant.lower())}
    return KeywordScores.build(texts, keywords, minimum)


def _decide(
    transaction_id: TransactionId,
    found: list[Candidate],
    existing: Optional[Categorization],
    policy: OverridePolicy,
) -> Decision:
    """Decide one transaction from the rules that matched it and what it has now.

    Parameters
    ----------
    transaction_id : TransactionId
        The transaction.
    found : list[Candidate]
        Every match that reached the minimum confidence, best first.
    existing : Categorization or None
        What the transaction has now.
    policy : OverridePolicy
        Which existing categorizations may be replaced.

    Returns
    -------
    Decision
        The decision.
    """
    # An automatic assignment that nothing supports any more is stale; the policy says whether to drop it.
    stale = existing is not None and existing.source.is_auto and policy.can_override(existing, 0.0)
    if not found:
        return Decision(transaction_id, Outcome.CLEAR if stale else Outcome.NO_MATCH, None, existing)
    best = found[0]

    wanted = best.categorization()
    if existing is not None and existing.target_id == wanted.target_id and existing.matched_rule_id == wanted.matched_rule_id:
        return Decision(transaction_id, Outcome.UNCHANGED, best, existing)
    if not policy.can_override(existing, best.confidence):
        return Decision(transaction_id, Outcome.POLICY_SKIP, best, existing)
    return Decision(transaction_id, Outcome.APPLY, best, existing, wanted)


def _apply_fallback(
    state: LedgerState, scope: list[TransactionRecord], decisions: list[Decision]
) -> tuple[list[Decision], list[str]]:
    """File the transactions that end up uncategorized under Income or Expense by the sign of the amount.

    Parameters
    ----------
    state : LedgerState
        The ledger being read.
    scope : list[TransactionRecord]
        The transactions in scope, in the order of ``decisions``.
    decisions : list[Decision]
        The decisions made from the rules.

    Returns
    -------
    tuple[list[Decision], list[str]]
        The decisions with the fallbacks added, and a note for each missing root.
    """
    roots: dict[str, CategoryId] = {}
    for category in state.categories.values():
        if category.parent_id is None and category.name in (_INCOME, _EXPENSE):
            roots[category.name] = category.id
    notes = [f"the sign fallback needs a level-One category named {name!r}, which does not exist"
             for name in (_INCOME, _EXPENSE) if name not in roots]

    result = []
    for transaction, decision in zip(scope, decisions):
        ends_uncategorized = (decision.outcome is Outcome.CLEAR) or (
            decision.previous is None and decision.assigned is None
        )
        name = _INCOME if transaction.amount >= 0 else _EXPENSE
        if ends_uncategorized and name in roots:
            fallback = Categorization(roots[name], CategorizationSource.AUTO_REGEX, 100.0, SIGN_FALLBACK_PATTERN)
            result.append(Decision(decision.transaction_id, Outcome.FALLBACK, decision.candidate, decision.previous, fallback))
        else:
            result.append(decision)
    return result, notes


def _report(
    decisions: list[Decision], state: LedgerState, problems: tuple[str, ...], notes: tuple[str, ...]
) -> CategorizationReport:
    """Count the decisions into a report."""
    counts: dict[Outcome, int] = {}
    by_precision: dict[str, int] = {}
    by_source: dict[CategorizationSource, int] = {}
    names = {CategoryLevel.One: "type", CategoryLevel.Two: "category", CategoryLevel.Three: "subcategory"}
    for decision in decisions:
        counts[decision.outcome] = counts.get(decision.outcome, 0) + 1
        if decision.outcome is Outcome.APPLY and decision.candidate is not None:
            level = names[decision.candidate.level]
            by_precision[level] = by_precision.get(level, 0) + 1
            by_source[decision.candidate.source] = by_source.get(decision.candidate.source, 0) + 1
    return CategorizationReport(len(decisions), counts, by_precision, by_source, problems, notes)
