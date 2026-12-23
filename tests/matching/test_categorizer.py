"""The categorization engine, its override policy, and its use as a session change."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest import TestCase
from unittest.mock import patch
from uuid import UUID, uuid4

from budgie.matching import categorizer as categorizer_module
from budgie.ledger.records.categorization import Categorization, CategorizationSource, OverridePolicy
from budgie.matching.categorizer import (
    DEFAULT_MINIMUM_CONFIDENCE, SIGN_FALLBACK_PATTERN, Outcome, categorize, explain,
)
from budgie.utils.errors import StalePlanError
from budgie.matching.matcher import KeywordScores, score
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord
from budgie.ledger.records.rules import AllOf, KeywordSpec, MatchField, Not, RegexSpec, RuleRecord
from budgie.ledger.records.transaction import TransactionRecord
from budgie.session.session import Session
from tests.ledger.test_write_methods import made_in_one_commit
from budgie.ledger.state import LedgerState

AUTO = CategorizationSource.AUTO_REGEX
KEYWORD = CategorizationSource.AUTO_KEYWORD
MANUAL = CategorizationSource.MANUAL
IMPORTED = CategorizationSource.IMPORTED



class Shop:
    """A small ledger: Expense > Food > Groceries, Income > Salary, and an account."""

    def __init__(self) -> None:
        self.expense = CategoryRecord(uuid4(), "Expense", CategoryLevel.One)
        self.income = CategoryRecord(uuid4(), "Income", CategoryLevel.One)
        self.food = CategoryRecord(uuid4(), "Food", CategoryLevel.Two, self.expense.id)
        self.groceries = CategoryRecord(uuid4(), "Groceries", CategoryLevel.Three, self.food.id)
        self.dining = CategoryRecord(uuid4(), "Dining", CategoryLevel.Three, self.food.id)
        self.salary = CategoryRecord(uuid4(), "Salary", CategoryLevel.Two, self.income.id)
        self.account = AccountRecord(uuid4(), "Main", AccountType.CHECKING)
        self.state = (LedgerState()
                      .with_(self.expense, self.income, self.food, self.groceries, self.dining, self.salary)
                      .with_(self.account))
        self.count = 0

    def add_transactions(self, *specs: tuple[str, str]) -> list[TransactionRecord]:
        """Add transactions given as ``(description, amount)``; returns them in order."""
        made = []
        for description, amount in specs:
            self.count += 1
            made.append(TransactionRecord(uuid4(), self.account.id, datetime(2025, 1, 1, tzinfo=timezone.utc) + timedelta(days=self.count),
                                          Decimal(amount), description))
        self.state = self.state.with_(*made)
        return made

    def add_rules(self, *rules: RuleRecord) -> None:
        self.state = self.state.with_(*rules)

    def rule(self, category: CategoryRecord, spec, **kw) -> RuleRecord:
        return RuleRecord(uuid4(), category.id, spec, **kw)

    def categorize(self, **kw):
        return categorize(self.state, **kw)

    def outcome(self, transaction, **kw) -> Outcome:
        run = self.categorize(**kw)
        return next(d.outcome for d in run.decisions if d.transaction_id == transaction.id)

    def apply(self, **kw) -> LedgerState:
        run = self.categorize(**kw)
        self.state = run(self.state)
        return self.state


class TestOverridePolicy(TestCase):
    def make(self, source, confidence=100.0):
        return Categorization(uuid4(), source, confidence)

    def test_an_uncategorized_transaction_needs_the_flag(self):
        self.assertTrue(OverridePolicy.SAFE.can_override(None, 50))
        self.assertTrue(OverridePolicy.UNCATEGORIZED.can_override(None, 0))
        self.assertFalse(OverridePolicy.AUTO.can_override(None, 100))
        self.assertFalse(OverridePolicy.NONE.can_override(None, 100))

    def test_safe_replaces_automatic_assignments_only(self):
        for source in (AUTO, KEYWORD):
            self.assertTrue(OverridePolicy.SAFE.can_override(self.make(source), 0))
        for source in (MANUAL, IMPORTED):
            self.assertFalse(OverridePolicy.SAFE.can_override(self.make(source), 100))

    def test_imported_is_protected_like_manual(self):
        self.assertFalse(OverridePolicy.SAFE.can_override(self.make(IMPORTED), 100))
        self.assertTrue(OverridePolicy.ALL.can_override(self.make(IMPORTED), 0))

    def test_all_replaces_everything(self):
        for source in CategorizationSource:
            self.assertTrue(OverridePolicy.ALL.can_override(self.make(source), 0))

    def test_manual_flag_alone_does_not_cover_automatic_ones(self):
        self.assertFalse(OverridePolicy.MANUAL.can_override(self.make(AUTO), 100))

    def test_higher_confidence_compares_with_the_existing_one(self):
        policy = OverridePolicy.AUTO_ONLY
        existing = self.make(AUTO, 90)
        self.assertFalse(policy.can_override(existing, 89.9))
        self.assertTrue(policy.can_override(existing, 90))   # equal is enough
        self.assertTrue(policy.can_override(existing, 95))

    def test_flags_combine(self):
        policy = OverridePolicy.AUTO | OverridePolicy.HIGHER_CONFIDENCE
        self.assertFalse(policy.can_override(None, 100))
        self.assertTrue(policy.can_override(self.make(AUTO, 50), 60))

    def test_presets(self):
        self.assertEqual(OverridePolicy.UNCATEGORIZED | OverridePolicy.AUTO, OverridePolicy.SAFE)
        self.assertEqual(OverridePolicy.SAFE | OverridePolicy.HIGHER_CONFIDENCE, OverridePolicy.AUTO_ONLY)
        self.assertEqual(OverridePolicy.SAFE | OverridePolicy.MANUAL, OverridePolicy.ALL)


class TestMatchingAndAssigning(TestCase):
    def setUp(self) -> None:
        self.shop = Shop()
        (self.coffee,) = self.shop.add_transactions(("STARBUCKS COFFEE", "-4.50"))
        self.rule = self.shop.rule(self.shop.dining, RegexSpec("starbucks"))
        self.shop.add_rules(self.rule)

    def test_a_matching_rule_assigns_its_category(self):
        state = self.shop.apply()
        assigned = state.categorizations[self.coffee.id]
        self.assertEqual(self.shop.dining.id, assigned.target_id)
        self.assertEqual((AUTO, 100.0, "starbucks", self.rule.id),
                         (assigned.source, assigned.confidence, assigned.matched_pattern, assigned.matched_rule_id))

    def test_no_rule_no_assignment(self):
        (other,) = self.shop.add_transactions(("SHELL GAS", "-30"))
        run = self.shop.categorize()
        self.assertEqual(Outcome.NO_MATCH, next(d.outcome for d in run.decisions if d.transaction_id == other.id))
        self.assertNotIn(other.id, run(self.shop.state).categorizations)

    def test_keyword_matches_are_keyword_assignments_with_the_fuzzy_score(self):
        (grocer,) = self.shop.add_transactions(("BIG GROCERY STORE", "-20"))
        self.shop.add_rules(self.shop.rule(self.shop.groceries, KeywordSpec("grocery")))
        assigned = self.shop.apply().categorizations[grocer.id]
        self.assertEqual((KEYWORD, 100.0, "grocery"), (assigned.source, assigned.confidence, assigned.matched_pattern))

    def test_the_minimum_confidence_gates_weak_matches(self):
        (weak,) = self.shop.add_transactions(("GROXXRY", "-5"))
        self.shop.add_rules(self.shop.rule(self.shop.groceries, KeywordSpec("grocery")))
        self.assertTrue(0 < score(KeywordSpec("grocery"), weak) < 85)
        self.assertEqual(Outcome.NO_MATCH, self.shop.outcome(weak))
        self.assertEqual(Outcome.APPLY, self.shop.outcome(weak, minimum_confidence=50))
        self.assertEqual(85.0, DEFAULT_MINIMUM_CONFIDENCE)

    def test_a_weak_match_does_not_hide_a_strong_one_of_lower_precision(self):
        """'SALARY' resembles 'diner' a little; that must not block the exact rule on its type."""
        s = self.shop
        (pay,) = s.add_transactions(("SALARY", "5"))
        s.add_rules(s.rule(s.food, KeywordSpec("diner")), s.rule(s.income, RegexSpec("salary")))
        self.assertTrue(0 < score(KeywordSpec("diner"), pay) < 85)
        self.assertEqual(s.income.id, s.apply().categorizations[pay.id].target_id)

    def test_only_weak_matches_mean_no_match(self):
        s = self.shop
        (t,) = s.add_transactions(("SHELL", "-3"))
        s.add_rules(s.rule(s.food, KeywordSpec("diner")), s.rule(s.dining, KeywordSpec("grocery")))
        self.assertTrue(all(0 < score(KeywordSpec(k), t) < 85 for k in ("diner", "grocery")))
        decision = next(d for d in s.categorize().decisions if d.transaction_id == t.id)
        self.assertEqual((Outcome.NO_MATCH, None), (decision.outcome, decision.candidate))
        self.assertEqual(2, len(explain(s.state, t.id)))  # explain still shows the weak matches

    def test_a_rule_confidence_below_the_minimum_never_assigns(self):
        (t,) = self.shop.add_transactions(("COSTCO", "-60"))
        self.shop.add_rules(self.shop.rule(self.shop.groceries, RegexSpec("costco"), confidence=70))
        self.assertEqual(Outcome.NO_MATCH, self.shop.outcome(t))
        self.assertEqual(Outcome.APPLY, self.shop.outcome(t, minimum_confidence=70))

    def test_the_minimum_must_be_a_percentage(self):
        for bad in (-1, 100.5):
            with self.assertRaises(ValueError):
                self.shop.categorize(minimum_confidence=bad)

    def test_disabled_rules_are_ignored(self):
        self.shop.add_rules(replace(self.rule, enabled=False))
        self.assertEqual(Outcome.NO_MATCH, self.shop.outcome(self.coffee))

    def test_detached_rules_are_ignored(self):
        self.shop.state = self.shop.state.without(self.shop.dining.id)
        self.assertIn(self.rule.id, self.shop.state.rules)
        self.assertEqual(Outcome.NO_MATCH, self.shop.outcome(self.coffee))

    def test_a_detached_rule_works_again_once_pointed_at_a_category(self):
        self.shop.state = self.shop.state.without(self.shop.dining.id)
        self.shop.add_rules(replace(self.rule, category_id=self.shop.groceries.id))
        self.assertEqual(Outcome.APPLY, self.shop.outcome(self.coffee))

    def test_a_broken_pattern_is_reported_and_never_aborts_the_run(self):
        self.shop.add_rules(self.shop.rule(self.shop.groceries, RegexSpec("(")))
        run = self.shop.categorize()
        self.assertEqual(1, len(run.report.rule_problems))
        self.assertIn("Expense > Food > Groceries", run.report.rule_problems[0])
        self.assertEqual(Outcome.APPLY, next(d.outcome for d in run.decisions if d.transaction_id == self.coffee.id))

    def test_exclusions_in_combinations(self):
        (payment,) = self.shop.add_transactions(("STARBUCKS PAYMENT", "-50"))
        self.shop.add_rules(replace(self.rule, spec=AllOf((RegexSpec("starbucks"), Not(RegexSpec("payment"))))))
        self.assertEqual(Outcome.APPLY, self.shop.outcome(self.coffee))
        self.assertEqual(Outcome.NO_MATCH, self.shop.outcome(payment))

    def test_field_specific_rules(self):
        (t,) = self.shop.add_transactions(("PURCHASE", "-9"))
        t2 = replace(t, merchant="Costco")
        self.shop.state = self.shop.state.with_(t2)
        self.shop.add_rules(self.shop.rule(self.shop.groceries, RegexSpec("costco", MatchField.MERCHANT)))
        self.assertEqual(Outcome.APPLY, self.shop.outcome(t))


class TestRepeatedText(TestCase):
    """A description seen before is not worked out again, and the answers are the same either way."""

    def setUp(self) -> None:
        self.shop = Shop()
        s = self.shop
        self.rows = s.add_transactions(*[("COSTCO" if i % 3 == 0 else "SHELL" if i % 3 == 1 else "ACME DINER", str(-i - 1))
                                         for i in range(30)])
        s.add_rules(s.rule(s.groceries, RegexSpec("costco")), s.rule(s.food, KeywordSpec("diner")))

    def signature(self, run):
        return [(d.transaction_id, d.outcome, d.candidate.rule.id if d.candidate else None) for d in run.decisions]

    def test_repeated_text_gets_identical_decisions(self):
        run = self.shop.categorize()
        by_text = {}
        for d in run.decisions:
            text = self.shop.state.transactions[d.transaction_id].description
            by_text.setdefault(text, set()).add((d.outcome, d.candidate.rule.id if d.candidate else None))
        self.assertEqual({1}, {len(v) for v in by_text.values()})

    def test_the_result_is_the_same_with_the_shortcut_switched_off(self):
        with_shortcut = self.signature(self.shop.categorize())
        with patch("budgie.matching.categorizer.is_text_only", return_value=False):
            without = self.signature(self.shop.categorize())
        self.assertEqual(with_shortcut, without)

    def test_the_shortcut_really_skips_repeated_work(self):
        calls = []
        real = categorizer_module._candidates
        with patch("budgie.matching.categorizer._candidates", side_effect=lambda *a, **k: calls.append(1) or real(*a, **k)):
            self.shop.categorize()
        self.assertEqual(3, len(calls))                                     # three distinct descriptions
        calls.clear()
        with patch("budgie.matching.categorizer.is_text_only", return_value=False), \
                patch("budgie.matching.categorizer._candidates", side_effect=lambda *a, **k: calls.append(1) or real(*a, **k)):
            self.shop.categorize()
        self.assertEqual(30, len(calls))                                    # one per transaction

    def test_the_merchant_is_part_of_the_text(self):
        s = self.shop
        twin = replace(self.rows[0], id=uuid4(), merchant="Costco")
        s.state = s.state.with_(twin)
        s.add_rules(s.rule(s.dining, RegexSpec("costco", MatchField.MERCHANT), priority=5))
        outcomes = {d.transaction_id: d.candidate.category.id for d in s.categorize().decisions if d.candidate}
        self.assertEqual(s.groceries.id, outcomes[self.rows[0].id])    # the description alone: the first rule
        self.assertEqual(s.dining.id, outcomes[twin.id])               # same description, different merchant


class TestBatchedKeywords(TestCase):
    """Scoring keywords in one batch must not change a single decision."""

    def build(self):
        from pathlib import Path
        from budgie.interchange import Import
        from budgie.interchange.formats.json_format import JsonCategoryFormat
        from budgie.interchange.subjects.categories import CategorySubject
        real = Path(__file__).resolve().parents[2] / "dev_files" / "categories.json"
        state = LedgerState()
        if real.exists():
            state = Import(CategorySubject(), JsonCategoryFormat()).prepare(state, real).verdict()(state)
        account = AccountRecord(uuid4(), "Main", AccountType.CHECKING)
        words = ["STARBUCKS", "COSTCO WHOLESALE", "PAYROLL DEPOSIT", "SHELL GAS", "NETFLIX", "LOYER", "HYDRO QUEBEC",
                 "UBER TRIP", "AMAZON MKTPLACE", "RESTAURANT LA FOURCHETTE", "PHARMAPRIX", "TRANSFER", "GROCERY STORE"]
        transactions = [
            TransactionRecord(uuid4(), account.id, datetime(2025, 1, 1, tzinfo=timezone.utc) + timedelta(minutes=i), Decimal(i % 97 - 40),
                              f"{words[i % len(words)]} #{i % 211}", "Costco" if i % 13 == 0 else "")
            for i in range(600)
        ]
        return state.with_(account).with_(*transactions)

    def signature(self, run):
        return [(d.transaction_id, d.outcome, d.candidate and (d.candidate.rule.id, d.candidate.confidence),
                 d.assigned) for d in run.decisions]

    def test_the_batch_and_the_one_at_a_time_path_decide_identically(self):
        state = self.build()
        if not state.rules:
            self.skipTest("needs dev_files/categories.json")
        for minimum in (50.0, 70.0, 85.0, 100.0):
            with self.subTest(minimum=minimum):
                batched = categorize(state, minimum_confidence=minimum)
                with patch("budgie.matching.categorizer.BATCH_MIN_CUTOFF", 1000.0):
                    plain = categorize(state, minimum_confidence=minimum)
                self.assertEqual(self.signature(plain), self.signature(batched))
                self.assertGreater(batched.report.count(Outcome.APPLY), 0)

    def test_the_batch_is_built_once_for_the_run(self):
        state = self.build()
        if not state.rules:
            self.skipTest("needs dev_files/categories.json")
        with patch("budgie.matching.categorizer.KeywordScores.build", wraps=KeywordScores.build) as build:
            categorize(state)
        self.assertEqual(1, build.call_count)

    def test_a_low_minimum_does_not_build_a_batch(self):
        state = self.build()
        with patch("budgie.matching.categorizer.KeywordScores.build", wraps=KeywordScores.build) as build:
            categorize(state, minimum_confidence=40)
        self.assertEqual(0, build.call_count)

    def test_no_keywords_or_no_transactions_build_no_batch(self):
        shop = Shop()
        shop.add_transactions(("COSTCO", "-1"))
        shop.add_rules(shop.rule(shop.groceries, RegexSpec("costco")))
        with patch("budgie.matching.categorizer.KeywordScores.build", wraps=KeywordScores.build) as build:
            shop.categorize()
            self.assertEqual(0, build.call_count)
            shop.add_rules(shop.rule(shop.food, KeywordSpec("diner")))
            shop.categorize(transactions=[])
            self.assertEqual(0, build.call_count)
            shop.categorize()
            self.assertEqual(1, build.call_count)

    def test_explain_still_shows_weak_matches(self):
        shop = Shop()
        (t,) = shop.add_transactions(("SHELL", "-3"))
        shop.add_rules(shop.rule(shop.food, KeywordSpec("diner")))
        self.assertEqual(1, len(explain(shop.state, t.id)))
        self.assertEqual(Outcome.NO_MATCH, shop.outcome(t))


class TestRanking(TestCase):
    def setUp(self) -> None:
        self.shop = Shop()
        (self.t,) = self.shop.add_transactions(("GROCERY STORE COSTCO", "-80"))

    def winner(self) -> uuid4:
        run = self.shop.categorize()
        return run(self.shop.state).categorizations[self.t.id].target_id

    def test_a_subcategory_beats_a_category_beats_a_type(self):
        s = self.shop
        s.add_rules(s.rule(s.expense, RegexSpec("costco"), priority=99),
                    s.rule(s.food, RegexSpec("costco"), priority=50),
                    s.rule(s.groceries, RegexSpec("costco"), priority=0))
        self.assertEqual(s.groceries.id, self.winner())

    def test_specificity_beats_exactness(self):
        s = self.shop
        s.add_rules(s.rule(s.food, RegexSpec("costco")), s.rule(s.groceries, KeywordSpec("grocery")))
        self.assertEqual(s.groceries.id, self.winner())

    def test_exact_beats_fuzzy_at_the_same_level(self):
        s = self.shop
        s.add_rules(s.rule(s.dining, KeywordSpec("grocery"), priority=10), s.rule(s.groceries, RegexSpec("costco")))
        self.assertEqual(s.groceries.id, self.winner())

    def test_a_combination_with_a_keyword_counts_as_fuzzy(self):
        s = self.shop
        s.add_rules(s.rule(s.dining, AllOf((RegexSpec("costco"), KeywordSpec("grocery"))), priority=10),
                    s.rule(s.groceries, RegexSpec("costco")))
        self.assertEqual(s.groceries.id, self.winner())

    def test_priority_breaks_a_tie_of_equal_kind(self):
        s = self.shop
        s.add_rules(s.rule(s.dining, RegexSpec("costco"), priority=1), s.rule(s.groceries, RegexSpec("costco"), priority=2))
        self.assertEqual(s.groceries.id, self.winner())

    def test_confidence_breaks_a_tie_of_priority(self):
        s = self.shop
        weaker = RuleRecord(UUID(int=1), s.dining.id, RegexSpec("costco"), confidence=90)   # would win an id tie
        stronger = RuleRecord(UUID(int=2), s.groceries.id, RegexSpec("costco"), confidence=95)
        s.add_rules(weaker, stronger)
        self.assertEqual(s.groceries.id, self.winner())

    def test_a_complete_tie_is_settled_the_same_way_every_time(self):
        s = self.shop
        s.add_rules(s.rule(s.dining, RegexSpec("costco")), s.rule(s.groceries, RegexSpec("costco")))
        self.assertEqual({self.winner() for _ in range(5)}, {self.winner()})

    def test_explain_lists_every_match_best_first(self):
        s = self.shop
        a, b, c = (s.rule(s.expense, RegexSpec("costco")), s.rule(s.groceries, RegexSpec("costco")),
                   s.rule(s.food, RegexSpec("nothing")))
        s.add_rules(a, b, c)
        ranked = explain(s.state, self.t.id)
        self.assertEqual([b.id, a.id], [candidate.rule.id for candidate in ranked])
        self.assertTrue(ranked[0].sort_key > ranked[1].sort_key)

    def test_explain_of_an_unknown_transaction_raises(self):
        with self.assertRaises(KeyError):
            explain(self.shop.state, uuid4())


class TestPolicyAndStaleAssignments(TestCase):
    def setUp(self) -> None:
        self.shop = Shop()
        (self.t,) = self.shop.add_transactions(("COSTCO", "-80"))
        self.rule = self.shop.rule(self.shop.groceries, RegexSpec("costco"))
        self.shop.add_rules(self.rule)

    def give(self, categorization: Categorization) -> None:
        self.shop.state = self.shop.state.with_(categorization.for_transaction(self.t.id))

    def test_manual_assignments_are_safe_from_the_default_policy(self):
        self.give(Categorization(self.shop.dining.id, MANUAL))
        self.assertEqual(Outcome.POLICY_SKIP, self.shop.outcome(self.t))
        self.assertEqual(self.shop.dining.id, self.shop.apply().categorizations[self.t.id].target_id)

    def test_all_overrides_manual_assignments(self):
        self.give(Categorization(self.shop.dining.id, MANUAL))
        state = self.shop.apply(policy=OverridePolicy.ALL)
        self.assertEqual(self.shop.groceries.id, state.categorizations[self.t.id].target_id)

    def test_an_automatic_assignment_is_replaced_when_the_rules_changed(self):
        self.give(Categorization(self.shop.dining.id, AUTO, 100.0, "old", self.rule.id))
        self.assertEqual(Outcome.APPLY, self.shop.outcome(self.t))

    def test_the_same_assignment_is_left_alone(self):
        self.shop.apply()
        self.assertEqual(Outcome.UNCHANGED, self.shop.outcome(self.t))

    def test_a_second_run_changes_nothing_and_returns_the_same_state(self):
        self.shop.apply()
        before = self.shop.state
        run = self.shop.categorize()
        self.assertIs(before, run(before))
        self.assertEqual(0, run.report.changed)

    def test_the_same_category_through_another_rule_updates_the_rule_link(self):
        self.shop.apply()
        replacement = self.shop.rule(self.shop.groceries, RegexSpec("costco"), priority=5)
        self.shop.add_rules(replacement)
        self.assertEqual(Outcome.APPLY, self.shop.outcome(self.t))
        self.assertEqual(replacement.id, self.shop.apply().categorizations[self.t.id].matched_rule_id)

    def test_deleting_the_rule_that_made_a_categorization_is_picked_up_by_the_next_run(self):
        self.shop.apply()
        self.shop.state = self.shop.state.without(self.rule.id)
        self.shop.add_rules(replace(self.rule, id=uuid4()))
        self.assertEqual(Outcome.APPLY, self.shop.outcome(self.t))

    def test_a_stale_automatic_assignment_is_cleared(self):
        self.shop.apply()
        self.shop.state = self.shop.state.with_(replace(self.rule, enabled=False))
        self.assertEqual(Outcome.CLEAR, self.shop.outcome(self.t))
        self.assertEqual(1, self.shop.categorize().report.changed)
        self.assertNotIn(self.t.id, self.shop.apply().categorizations)

    def test_clearing_one_and_assigning_another_is_one_step(self):
        self.shop.apply()
        (cafe,) = self.shop.add_transactions(("CAFE", "-4"))
        self.shop.add_rules(self.shop.rule(self.shop.dining, RegexSpec("cafe")))
        self.shop.state = self.shop.state.with_(replace(self.rule, enabled=False))
        before = self.shop.state
        after = self.shop.apply()
        self.assertTrue(made_in_one_commit(before, after))
        self.assertNotIn(self.t.id, after.categorizations)            # the stale one is cleared ...
        self.assertIn(self.t.id, after.transactions)                  # ... and its transaction is still there
        self.assertEqual(self.shop.dining.id, after.categorizations[cafe.id].target_id)

    def test_a_stale_assignment_is_also_cleared_when_the_match_got_too_weak(self):
        self.shop.apply()
        self.shop.state = self.shop.state.with_(replace(self.rule, confidence=10))
        self.assertEqual(Outcome.CLEAR, self.shop.outcome(self.t))

    def test_a_manual_assignment_is_never_cleared_by_the_default_policy(self):
        self.give(Categorization(self.shop.dining.id, MANUAL))
        self.shop.state = self.shop.state.with_(replace(self.rule, enabled=False))
        self.assertEqual(Outcome.NO_MATCH, self.shop.outcome(self.t))
        self.assertIn(self.t.id, self.shop.apply().categorizations)

    def test_a_manual_assignment_is_never_stale_even_under_the_all_policy(self):
        self.give(Categorization(self.shop.dining.id, MANUAL))
        self.shop.state = self.shop.state.with_(replace(self.rule, enabled=False))
        self.assertEqual(Outcome.NO_MATCH, self.shop.outcome(self.t, policy=OverridePolicy.ALL))
        self.assertIn(self.t.id, self.shop.apply(policy=OverridePolicy.ALL).categorizations)

    def test_higher_confidence_policy_keeps_a_stale_assignment(self):
        self.shop.apply()
        self.shop.state = self.shop.state.with_(replace(self.rule, enabled=False))
        self.assertEqual(Outcome.NO_MATCH, self.shop.outcome(self.t, policy=OverridePolicy.AUTO_ONLY))

    def test_without_the_uncategorized_flag_nothing_new_is_categorized(self):
        self.assertEqual(Outcome.POLICY_SKIP, self.shop.outcome(self.t, policy=OverridePolicy.AUTO))


class TestSignFallback(TestCase):
    def setUp(self) -> None:
        self.shop = Shop()
        self.credit, self.debit, self.zero = self.shop.add_transactions(("PAY", "100"), ("RENT", "-900"), ("ZERO", "0"))

    def test_off_by_default(self):
        self.assertEqual(0, len(self.shop.apply().categorizations))

    def test_uncategorized_transactions_are_filed_by_sign(self):
        state = self.shop.apply(type_fallback=True)
        self.assertEqual(self.shop.income.id, state.categorizations[self.credit.id].target_id)
        self.assertEqual(self.shop.expense.id, state.categorizations[self.debit.id].target_id)
        self.assertEqual(self.shop.income.id, state.categorizations[self.zero.id].target_id)  # zero counts as income
        made = state.categorizations[self.credit.id]
        self.assertEqual((AUTO, 100.0, SIGN_FALLBACK_PATTERN, None),
                         (made.source, made.confidence, made.matched_pattern, made.matched_rule_id))

    def test_matched_and_manual_transactions_are_left_alone(self):
        self.shop.add_rules(self.shop.rule(self.shop.groceries, RegexSpec("rent")))
        self.shop.state = self.shop.state.with_(Categorization(self.shop.salary.id, MANUAL).for_transaction(self.credit.id))
        state = self.shop.apply(type_fallback=True)
        self.assertEqual(self.shop.groceries.id, state.categorizations[self.debit.id].target_id)
        self.assertEqual(self.shop.salary.id, state.categorizations[self.credit.id].target_id)

    def test_a_cleared_stale_assignment_falls_back_instead_of_going_blank(self):
        rule = self.shop.rule(self.shop.groceries, RegexSpec("rent"))
        self.shop.add_rules(rule)
        self.shop.apply()
        self.shop.state = self.shop.state.with_(replace(rule, enabled=False))
        state = self.shop.apply(type_fallback=True)
        self.assertEqual(self.shop.expense.id, state.categorizations[self.debit.id].target_id)

    def test_only_transactions_in_scope_are_filed(self):
        state = self.shop.apply(type_fallback=True, transactions=[self.debit.id])
        self.assertEqual({self.debit.id}, set(state.categorizations))

    def test_a_missing_root_is_noted_and_the_other_sign_still_works(self):
        self.shop.state = self.shop.state.without(self.shop.income.id)
        run = self.shop.categorize(type_fallback=True)
        self.assertEqual(1, len(run.report.notes))
        self.assertIn("Income", run.report.notes[0])
        state = run(self.shop.state)
        self.assertEqual({self.debit.id}, set(state.categorizations))

    def test_fallbacks_are_counted(self):
        run = self.shop.categorize(type_fallback=True)
        self.assertEqual(3, run.report.count(Outcome.FALLBACK))
        self.assertEqual(3, run.report.changed)


class TestScope(TestCase):
    def setUp(self) -> None:
        self.shop = Shop()
        self.a, self.b = self.shop.add_transactions(("COSTCO A", "-1"), ("COSTCO B", "-2"))
        self.shop.add_rules(self.shop.rule(self.shop.groceries, RegexSpec("costco")))

    def test_only_the_named_transactions_are_processed(self):
        state = self.shop.apply(transactions=[self.a.id])
        self.assertEqual({self.a.id}, set(state.categorizations))

    def test_naming_one_twice_decides_it_once(self):
        run = self.shop.categorize(transactions=[self.a.id, self.a.id])
        self.assertEqual(1, run.report.processed)

    def test_an_unknown_transaction_is_refused(self):
        with self.assertRaises(ValueError):
            self.shop.categorize(transactions=[self.a.id, uuid4()])

    def test_an_empty_scope_does_nothing(self):
        run = self.shop.categorize(transactions=[])
        self.assertEqual(0, run.report.processed)
        self.assertIs(self.shop.state, run(self.shop.state))

    def test_decisions_come_oldest_first(self):
        many = [TransactionRecord(uuid4(), self.shop.account.id, datetime(2025, 6, 1, tzinfo=timezone.utc) - timedelta(days=day), Decimal("-1"), "X")
                for day in range(40)]
        self.shop.state = self.shop.state.with_(*many)
        run = self.shop.categorize()
        dates = [self.shop.state.transactions[d.transaction_id].date for d in run.decisions]
        self.assertEqual(sorted(dates), dates)
        self.assertEqual(42, len(dates))


class TestAsASessionChange(TestCase):
    def setUp(self) -> None:
        self.shop = Shop()
        self.a, self.b = self.shop.add_transactions(("COSTCO", "-1"), ("SHELL", "-2"))
        self.shop.add_rules(self.shop.rule(self.shop.groceries, RegexSpec("costco")))
        self.session = Session(self.shop.state)

    def test_the_preview_shows_the_diff_and_the_report_before_anything_changes(self):
        run = categorize(self.session.state)
        preview = self.session.preview(run)
        self.assertEqual({self.a.id}, set(preview.diff.categorizations.added))
        self.assertIs(run.report, preview.report)
        self.assertEqual("Categorize 2 transactions", preview.label)
        self.assertEqual(0, len(self.session.state.categorizations))

    def test_commit_and_one_undo(self):
        self.session.apply(categorize(self.session.state))
        self.assertEqual(1, len(self.session.state.categorizations))
        self.session.undo()
        self.assertEqual(0, len(self.session.state.categorizations))

    def test_a_run_is_refused_after_the_ledger_changed(self):
        run = categorize(self.session.state)
        self.session.apply(lambda s: s.with_(AccountRecord(uuid4(), "Other", AccountType.SAVINGS)))
        with self.assertRaises(StalePlanError):
            self.session.preview(run)

    def test_the_label_can_be_chosen(self):
        self.assertEqual("Re-run", categorize(self.session.state, label="Re-run").label)

    def test_the_diff_of_a_clear_shows_the_removal(self):
        self.session.apply(categorize(self.session.state))
        rule = next(iter(self.session.state.rules.values()))
        self.session.apply(lambda s: s.with_(replace(rule, enabled=False)))
        preview = self.session.preview(categorize(self.session.state))
        self.assertEqual({self.a.id}, set(preview.diff.categorizations.removed))

    def test_the_index_stays_correct_after_a_run(self):
        self.session.apply(categorize(self.session.state))
        self.session.state.verify_index()
        self.assertEqual({self.a.id}, set(self.session.state.index.txns_for_category(self.shop.groceries.id)))
        rule = next(iter(self.session.state.rules.values()))
        self.assertEqual({self.a.id}, set(self.session.state.index.categorizations_for_rule(rule.id)))


class TestReport(TestCase):
    def test_counts_by_outcome_precision_and_source(self):
        shop = Shop()
        shop.add_transactions(("COSTCO", "-1"), ("ACME DINER", "-2"), ("SHELL", "-3"), ("SALARY", "5"))
        shop.add_rules(shop.rule(shop.groceries, RegexSpec("costco")),
                       shop.rule(shop.food, KeywordSpec("diner")),
                       shop.rule(shop.income, RegexSpec("salary")))
        report = shop.categorize().report
        self.assertEqual(4, report.processed)
        self.assertEqual((3, 1), (report.count(Outcome.APPLY), report.count(Outcome.NO_MATCH)))
        self.assertEqual({"subcategory": 1, "category": 1, "type": 1}, report.by_precision)
        self.assertEqual({AUTO: 2, KEYWORD: 1}, report.by_source)
        self.assertEqual(3, report.changed)

    def test_text(self):
        shop = Shop()
        shop.add_transactions(("COSTCO", "-1"))
        shop.add_rules(shop.rule(shop.groceries, RegexSpec("costco")))
        self.assertIn("1 processed, 1 changed", str(shop.categorize().report))
        self.assertIn("apply: 1", str(shop.categorize().report))


class TestProgressAndCancel(TestCase):
    def shop(self, count: int) -> Shop:
        shop = Shop()
        shop.add_transactions(*[(f"IGA {i}", "-5") for i in range(count)])
        shop.add_rules(shop.rule(shop.groceries, RegexSpec("IGA")))
        return shop

    def test_progress_starts_at_zero_and_ends_at_the_total(self):
        calls = []
        with patch.object(categorizer_module, "PROGRESS_EVERY", 2):
            categorize(self.shop(5).state, progress=lambda done, total: calls.append((done, total)))
        self.assertEqual([(0, 5), (2, 5), (4, 5), (5, 5)], calls)

    def test_an_empty_scope_reports_nothing_to_do_once(self):
        calls = []
        categorize(Shop().state, progress=lambda done, total: calls.append((done, total)))
        self.assertEqual([(0, 0)], calls)

    def test_a_callback_can_cancel_the_run(self):
        from budgie.utils.progress import Cancelled

        def stop(done: int, total: int) -> None:
            if done >= 2:
                raise Cancelled()

        shop = self.shop(6)
        with patch.object(categorizer_module, "PROGRESS_EVERY", 2), self.assertRaises(Cancelled):
            categorize(shop.state, progress=stop)
        self.assertEqual(0, len(shop.state.categorizations))   # a cancelled run leaves the state alone

    def test_progress_does_not_change_the_decisions(self):
        shop = self.shop(5)
        with_progress = categorize(shop.state, progress=lambda done, total: None)
        self.assertEqual(categorize(shop.state).decisions, with_progress.decisions)
