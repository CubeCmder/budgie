"""
budgie/gui/logic/category_ops.py

What the Categories page does to the ledger and asks of it, without any Qt: new categories, name
checks, rule matches with their hit counts, and building a rule from the composite dialog.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Optional
from uuid import uuid4

from budgie.analysis.entries import Entry
from budgie.matching.categorizer import DEFAULT_MINIMUM_CONFIDENCE
from budgie.ledger.ids import CategoryId, TransactionId
from budgie.matching.matcher import Probe, compile_rule, describe_rule, errors
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord, CategoryType
from budgie.ledger.records.rules import AllOf, AnyOf, KeywordSpec, Not, RegexSpec, RuleRecord, RuleSpec
from budgie.session.session import Change
from budgie.ledger.state import LedgerState

#: Label and tag style of each kind of rule. Regex and keyword keep their coloured tags; the
#: combinations share one neutral tag (the label carries the kind).
RULE_TAGS: dict[type, tuple[str, str]] = {
    RegexSpec: ("regex", "tag-regex"),
    KeywordSpec: ("keyword", "tag-keyword"),
    AllOf: ("all of", "tag-rule"),
    AnyOf: ("any of", "tag-rule"),
    Not: ("not", "tag-rule"),
}


def assigned_counts(rows: Sequence[Entry]) -> tuple[dict[CategoryId, int], dict[CategoryType, int], int]:
    """How many transactions each node of the category tree has.

    Parameters
    ----------
    rows : Sequence[Entry]
        Every transaction of the ledger with its category.

    Returns
    -------
    tuple[dict[CategoryId, int], dict[CategoryType, int], int]
        The count assigned directly to each category id, the count of each type (everything below it), and how many
        transactions have no category.
    """
    by_node: dict[CategoryId, int] = {}
    by_type: dict[CategoryType, int] = {ct: 0 for ct in CategoryType}
    uncat = 0
    for row in rows:
        if row.target is None:
            uncat += 1
            continue
        by_node[row.target.id] = by_node.get(row.target.id, 0) + 1
        if row.cat_type is not None:
            by_type[row.cat_type] += 1
    return by_node, by_type, uncat


def rules_of(state: LedgerState, category_id: CategoryId) -> list[RuleRecord]:
    """The rules that target a category, in a stable order (by kind, then text).

    Parameters
    ----------
    state : LedgerState
        The ledger.
    category_id : CategoryId
        The category.

    Returns
    -------
    list[RuleRecord]
        Its rules.
    """
    rules = [state.rules[i] for i in state.index.rules_for_category(category_id)]
    return sorted(rules, key=lambda r: (type(r.spec).__name__, describe_rule(r)))


def rule_tag(spec: RuleSpec) -> tuple[str, str]:
    """The ``(label, QSS role)`` of the tag that shows a rule's kind."""
    return RULE_TAGS[type(spec)]


def sibling_name_taken(state: LedgerState, parent_id: Optional[CategoryId], name: str,
                       keep: Optional[CategoryId] = None) -> bool:
    """Whether a category with this name already exists under the same parent (ignoring case).

    Parameters
    ----------
    state : LedgerState
        The ledger to look in.
    parent_id : CategoryId or None
        The parent, ``None`` for the level-One roots.
    name : str
        The name to test.
    keep : CategoryId, optional
        A category to leave out of the comparison (the one being renamed).
    """
    wanted = name.strip().lower()
    return any(
        c.parent_id == parent_id and c.id != keep and c.name.lower() == wanted
        for c in state.categories.values()
    )


def add_category(cat_type: CategoryType, name: str, new_id: CategoryId) -> Change:
    """A change that adds a level-Two category under a type, creating the type's root if needed.

    Parameters
    ----------
    cat_type : CategoryType
        The type (Income, Expense, ...) the category belongs to.
    name : str
        The category's name.
    new_id : CategoryId
        The id of the new category; chosen by the caller so it can select the category afterwards.

    Returns
    -------
    Change
        ``LedgerState -> LedgerState``. A new project has no type roots yet; the first category of a
        type makes its root.
    """
    def change(state: LedgerState) -> LedgerState:
        root = next((c for c in state.categories.values()
                     if c.level == CategoryLevel.One and c.name == cat_type.value), None)
        if root is None:
            root = CategoryRecord(uuid4(), cat_type.value, CategoryLevel.One)
            state = state.with_categories([root])
        return state.with_categories([CategoryRecord(new_id, name, CategoryLevel.Two, root.id)])
    return change


@dataclass(frozen=True)
class RuleMatches:
    """What a set of rules matches in the ledger.

    Attributes
    ----------
    transactions : tuple[TransactionId, ...]
        Transactions matched by at least one rule, newest first.
    hits : tuple[Optional[int], ...]
        For each rule, how many transactions it matches; ``None`` for a rule with a problem (an
        invalid regex), which never matches.
    """

    transactions: tuple[TransactionId, ...]
    hits: tuple[Optional[int], ...]


def rule_matches(state: LedgerState, rules: Sequence[RuleRecord],
                 minimum: float = DEFAULT_MINIMUM_CONFIDENCE) -> RuleMatches:
    """Evaluate rules against every transaction, the way the categorizer would.

    A rule hits only at or above ``minimum`` (the engine's confidence gate): fuzzy keywords score
    almost everything above zero, so ungated counts would read as "every transaction".

    Parameters
    ----------
    state : LedgerState
        The ledger to read.
    rules : Sequence[RuleRecord]
        The rules to evaluate; a disabled rule hits nothing.
    minimum : float, optional
        The confidence gate, 0 to 100.

    Returns
    -------
    RuleMatches
        The matched transactions (newest first) and the hits of each rule, in the order given.
    """
    # compile_rule gates by ``minimum`` itself and gives a rule with a problem a matcher that never matches.
    matchers = [compile_rule(rule, minimum) for rule in rules]
    hits: list[Optional[int]] = [None if errors(rule.spec) else 0 for rule in rules]
    matched = []
    for txn in state.transactions.values():
        probe = Probe.of(txn)
        hit = False
        for i, matcher in enumerate(matchers):
            if matcher is None:
                continue
            if matcher(probe) is not None:
                hits[i] = (hits[i] or 0) + 1
                hit = True
        if hit:
            matched.append(txn)
    matched.sort(key=lambda t: t.date, reverse=True)
    return RuleMatches(tuple(t.id for t in matched), tuple(hits))


@dataclass(frozen=True)
class Condition:
    """One line of the composite rule dialog.

    Attributes
    ----------
    kind : str
        ``"regex"`` or ``"keyword"``.
    text : str
        The expression; blank lines are ignored.
    negate : bool
        Whether the condition is an exclusion (``NOT``).
    """

    kind: str
    text: str
    negate: bool = False


def parse_days_of_month(text: str) -> frozenset[int]:
    """Read the days of the month a user typed.

    Parameters
    ----------
    text : str
        Days separated by commas or spaces; ``a-b`` is a range. For example ``"1, 15"`` or ``"1-5 28"``.
        Blank means no day.

    Returns
    -------
    frozenset[int]
        The days, each 1 to 31.

    Raises
    ------
    ValueError
        With a message fit for the user, if a part is not a day of the month.
    """
    days: set[int] = set()
    for part in text.replace(",", " ").split():
        low, dash, high = part.partition("-")
        try:
            first, last = int(low), int(high) if dash else int(low)
        except ValueError:
            raise ValueError(f"'{part}' is not a day of the month. Write days like 1, 15 or 1-5.") from None
        if not (1 <= first <= last <= 31):
            raise ValueError(f"'{part}' is not a day of the month (1 to 31, a range from low to high).")
        days.update(range(first, last + 1))
    return frozenset(days)


def spec_from_conditions(mode: str, conditions: Sequence[Condition]) -> RuleSpec:
    """Build the criterion a composite dialog describes.

    Parameters
    ----------
    mode : {"all", "any"}
        Whether every condition must hold or any one.
    conditions : Sequence[Condition]
        The lines of the dialog. Blank ones are ignored.

    Returns
    -------
    RuleSpec
        A single condition collapses to itself (which may be a plain ``Not`` exclusion); several
        become ``AllOf`` or ``AnyOf``.

    Raises
    ------
    ValueError
        With a message fit for the user, if there is no condition or a regular expression is invalid.
    """
    children: list[RuleSpec] = []
    for condition in conditions:
        text = condition.text.strip()
        if not text:
            continue
        child: RuleSpec = RegexSpec(text) if condition.kind == "regex" else KeywordSpec(text)
        problems = errors(child)
        if problems:
            raise ValueError(f"Invalid regex: {text}\n{problems[0]}")
        children.append(Not(child) if condition.negate else child)
    if not children:
        raise ValueError("Add at least one condition with an expression.")
    if len(children) == 1:
        return children[0]
    return AllOf(tuple(children)) if mode == "all" else AnyOf(tuple(children))


__all__ = ["Condition", "RULE_TAGS", "RuleMatches", "add_category", "parse_days_of_month", "rule_matches",
           "rule_tag", "sibling_name_taken", "spec_from_conditions"]
