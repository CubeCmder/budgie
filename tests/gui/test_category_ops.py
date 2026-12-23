"""What the Categories page asks of the ledger: rule hits and composite rules."""
from datetime import datetime
from decimal import Decimal
from unittest import TestCase
from uuid import uuid4

from budgie.gui.logic.category_ops import (
    Condition, rule_matches, rule_tag, spec_from_conditions,
)
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord
from budgie.ledger.records.rules import AllOf, AnyOf, KeywordSpec, Not, RegexSpec, RuleRecord
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.state import LedgerState
from budgie.utils.timeutil import as_utc

ACCOUNT = AccountRecord(uuid4(), "Main", AccountType.CHECKING)
EXPENSE = CategoryRecord(uuid4(), "Expense", CategoryLevel.One)
FOOD = CategoryRecord(uuid4(), "Food", CategoryLevel.Two, EXPENSE.id)
COFFEE = CategoryRecord(uuid4(), "Coffee", CategoryLevel.Three, FOOD.id)


def txn(description, day=1, merchant=""):
    return TransactionRecord(uuid4(), ACCOUNT.id, as_utc(datetime(2026, 1, day)), Decimal("-5"), description, merchant)


def rule(spec, category=COFFEE, **kw):
    return RuleRecord(uuid4(), category.id, spec, **kw)


def ledger(*transactions):
    state = LedgerState().with_(ACCOUNT).with_(EXPENSE, FOOD, COFFEE)
    return state.with_(*transactions)


class TestRuleMatches(TestCase):
    def test_hits_count_per_rule_and_matched_transactions_are_newest_first(self):
        a, b, c = txn("JOE COFFEE", 1), txn("COFFEE SHOP", 5), txn("GROCER", 3)
        state = ledger(a, b, c)
        result = rule_matches(state, [rule(RegexSpec("coffee")), rule(RegexSpec("grocer"))])
        self.assertEqual((2, 1), result.hits)
        self.assertEqual([b.id, c.id, a.id], list(result.transactions))   # by date, newest first

    def test_a_transaction_matched_by_two_rules_is_listed_once(self):
        a = txn("COFFEE")
        result = rule_matches(ledger(a), [rule(RegexSpec("coff")), rule(RegexSpec("fee"))])
        self.assertEqual(((1, 1), (a.id,)), (result.hits, result.transactions))

    def test_an_invalid_regex_reports_none_and_matches_nothing(self):
        result = rule_matches(ledger(txn("COFFEE")), [rule(RegexSpec("(unclosed")), rule(RegexSpec("COFFEE"))])
        self.assertEqual((None, 1), result.hits)

    def test_a_disabled_rule_has_no_hits(self):
        result = rule_matches(ledger(txn("COFFEE")), [rule(RegexSpec("COFFEE"), enabled=False)])
        self.assertEqual((0,), result.hits)
        self.assertEqual((), result.transactions)

    def test_a_fuzzy_keyword_must_reach_the_confidence_gate(self):
        near, far = txn("STARBUCKS COFFEE"), txn("PAYROLL DEPOSIT")
        result = rule_matches(ledger(near, far), [rule(KeywordSpec("starbucks"))])
        self.assertEqual((1,), result.hits)
        self.assertEqual((near.id,), result.transactions)

    def test_the_rules_own_confidence_can_keep_it_below_the_gate(self):
        result = rule_matches(ledger(txn("COFFEE")), [rule(RegexSpec("COFFEE"), confidence=50.0)])
        self.assertEqual((0,), result.hits)
        self.assertEqual((1,), rule_matches(ledger(txn("COFFEE")), [rule(RegexSpec("COFFEE"), confidence=50.0)], 40.0).hits)

    def test_no_rules_match_nothing(self):
        result = rule_matches(ledger(txn("COFFEE")), [])
        self.assertEqual(((), ()), (result.hits, result.transactions))


class TestCompositeRules(TestCase):
    def test_one_condition_collapses_to_itself(self):
        self.assertEqual(RegexSpec("A"), spec_from_conditions("all", [Condition("regex", "A")]))
        self.assertEqual(KeywordSpec("a"), spec_from_conditions("any", [Condition("keyword", " a ")]))

    def test_one_negated_condition_is_a_plain_exclusion(self):
        self.assertEqual(Not(RegexSpec("PAYMENT")), spec_from_conditions("all", [Condition("regex", "PAYMENT", True)]))

    def test_several_conditions_combine_by_mode(self):
        both = [Condition("keyword", "starbucks"), Condition("regex", "PAYMENT", True)]
        self.assertEqual(AllOf((KeywordSpec("starbucks"), Not(RegexSpec("PAYMENT")))), spec_from_conditions("all", both))
        self.assertEqual(AnyOf((KeywordSpec("starbucks"), Not(RegexSpec("PAYMENT")))), spec_from_conditions("any", both))

    def test_blank_conditions_are_ignored(self):
        spec = spec_from_conditions("all", [Condition("regex", "  "), Condition("regex", "A"), Condition("keyword", "")])
        self.assertEqual(RegexSpec("A"), spec)

    def test_nothing_to_build_is_refused(self):
        with self.assertRaises(ValueError) as context:
            spec_from_conditions("all", [Condition("regex", " ")])
        self.assertIn("at least one", str(context.exception))
        with self.assertRaises(ValueError):
            spec_from_conditions("all", [])

    def test_an_invalid_regex_is_refused_with_its_text(self):
        with self.assertRaises(ValueError) as context:
            spec_from_conditions("all", [Condition("regex", "(oops")])
        self.assertIn("(oops", str(context.exception))

    def test_a_keyword_is_never_checked_as_a_regex(self):
        self.assertEqual(KeywordSpec("(oops"), spec_from_conditions("all", [Condition("keyword", "(oops")]))


class TestTags(TestCase):
    def test_every_kind_of_rule_has_a_tag(self):
        specs = [RegexSpec("a"), KeywordSpec("a"), AllOf((RegexSpec("a"),)), AnyOf((RegexSpec("a"),)), Not(RegexSpec("a"))]
        self.assertEqual(
            [("regex", "tag-regex"), ("keyword", "tag-keyword"), ("all of", "tag-rule"), ("any of", "tag-rule"), ("not", "tag-rule")],
            [rule_tag(s) for s in specs])
