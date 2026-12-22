"""Rule records, how specs match, and how rules live in a ``LedgerState``."""
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from budgie.ledger.records.categorization import Categorization, CategorizationSource
from budgie.ledger.diff import diff
from budgie.graph import Graph, Node, OnDelete, Schema, node, ref
from budgie.ledger.schema import BUDGIE
from budgie.matching import matcher as matching
from budgie.matching.matcher import (
    KeywordScores, Probe, compile_rule, compile_spec, describe, errors, evaluate, is_exact, is_text_only,
    keywords_of, score,
)
from rapidfuzz import fuzz
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord
from budgie.ledger.records.rules import AllOf, AnyOf, KeywordSpec, MatchField, Not, RegexSpec, RuleRecord
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.state import LedgerState


def txn(description: str = "", merchant: str = "") -> TransactionRecord:
    return TransactionRecord(uuid4(), uuid4(), datetime(2025, 3, 1, tzinfo=timezone.utc), Decimal("-5"), description, merchant)


def rule(spec, category=None, **kw) -> RuleRecord:
    return RuleRecord(uuid4(), category or uuid4(), spec, **kw)


class TestRuleRecord(TestCase):
    def test_confidence_must_be_a_percentage(self):
        for bad in (-0.1, 100.1):
            with self.subTest(bad):
                with self.assertRaises(ValueError):
                    rule(RegexSpec("x"), confidence=bad)
        rule(RegexSpec("x"), confidence=0)
        rule(RegexSpec("x"), confidence=100)

    def test_defaults(self):
        r = rule(RegexSpec("x"))
        self.assertEqual((100.0, 0, True), (r.confidence, r.priority, r.enabled))

    def test_records_and_specs_are_hashable_values(self):
        spec = AllOf((RegexSpec("a"), Not(KeywordSpec("b"))))
        self.assertEqual(spec, AllOf((RegexSpec("a"), Not(KeywordSpec("b")))))
        self.assertEqual(1, len({spec, AllOf((RegexSpec("a"), Not(KeywordSpec("b"))))}))


class TestRegexSpec(TestCase):
    def test_searches_not_anchored_and_ignores_case(self):
        self.assertEqual(100.0, score(RegexSpec("starbucks"), txn("PURCHASE STARBUCKS #12")))
        self.assertIsNone(score(RegexSpec("^starbucks"), txn("PURCHASE STARBUCKS")))

    def test_field_selects_where_to_look(self):
        t = txn("nothing", "Costco")
        self.assertEqual(100.0, score(RegexSpec("costco"), t))
        self.assertEqual(100.0, score(RegexSpec("costco", MatchField.MERCHANT), t))
        self.assertIsNone(score(RegexSpec("costco", MatchField.DESCRIPTION), t))
        self.assertIsNone(score(RegexSpec("nothing", MatchField.MERCHANT), t))

    def test_an_invalid_pattern_never_matches_and_is_reported(self):
        self.assertIsNone(score(RegexSpec("("), txn("(")))
        self.assertEqual(["invalid regular expression '('"], errors(RegexSpec("(")))
        self.assertEqual([], errors(RegexSpec("ok")))

    def test_accents_and_special_characters(self):
        self.assertEqual(100.0, score(RegexSpec("DÉPÔT DE PAIE"), txn("dépôt de paie ba")))

    def test_empty_text_never_matches(self):
        self.assertIsNone(score(RegexSpec(".*"), txn("", "")))


class TestKeywordSpec(TestCase):
    def test_score_is_the_fuzzy_ratio(self):
        self.assertEqual(100.0, score(KeywordSpec("grocery"), txn("BIG GROCERY STORE")))
        partial = score(KeywordSpec("grocery"), txn("GROCERIE"))
        self.assertIsNotNone(partial)
        self.assertTrue(0 < partial < 100)

    def test_threshold_makes_weak_matches_abstain(self):
        self.assertIsNotNone(score(KeywordSpec("grocery"), txn("GROCERIE")))
        self.assertIsNone(score(KeywordSpec("grocery", threshold=99), txn("GROCERIE")))

    def test_merchant_counts_and_case_is_ignored(self):
        self.assertEqual(100.0, score(KeywordSpec("COSTCO"), txn("x", "costco wholesale")))

    def test_no_resemblance_means_no_match(self):
        self.assertIsNone(score(KeywordSpec("zzzzzz"), txn("abc", "def")))

    def test_a_cutoff_hides_weaker_scores_and_keeps_stronger_ones(self):
        t = txn("GROXXRY")
        weak = score(KeywordSpec("grocery"), t)
        self.assertTrue(0 < weak < 85)
        self.assertEqual(weak, score(KeywordSpec("grocery"), t, cutoff=weak))
        self.assertIsNone(score(KeywordSpec("grocery"), t, cutoff=weak + 1))
        self.assertEqual(100.0, score(KeywordSpec("grocery"), txn("GROCERY"), cutoff=99))

    def test_a_cutoff_never_changes_the_scores_it_lets_through(self):
        for text in ("GROCERY STORE", "GROCERIES", "XX GROCER", "GRO", "SHELL"):
            full = score(KeywordSpec("grocery"), txn(text))
            for cutoff in (0, 30, 60, 85):
                with self.subTest(text=text, cutoff=cutoff):
                    cut = score(KeywordSpec("grocery"), txn(text), cutoff=cutoff)
                    self.assertEqual(full if full is not None and full >= cutoff else None, cut)

    def test_a_keyword_threshold_and_a_cutoff_combine(self):
        t = txn("GROXXRY")
        weak = score(KeywordSpec("grocery"), t)
        self.assertIsNone(score(KeywordSpec("grocery", threshold=weak + 1), t, cutoff=0))
        self.assertIsNone(score(KeywordSpec("grocery", threshold=0), t, cutoff=weak + 1))

    def test_empty_keyword_never_matches_and_is_reported(self):
        self.assertIsNone(score(KeywordSpec(""), txn("anything")))
        self.assertEqual(["empty keyword"], errors(KeywordSpec(" ")))


class TestCombinations(TestCase):
    coffee = txn("STARBUCKS COFFEE")
    payment = txn("STARBUCKS PAYMENT")

    def test_all_of_needs_every_child_and_reports_the_weakest(self):
        spec = AllOf((RegexSpec("starbucks"), KeywordSpec("coffee", threshold=80)))
        self.assertEqual(100.0, score(spec, self.coffee))
        self.assertIsNone(score(spec, txn("STARBUCKS")))
        weak = score(AllOf((RegexSpec("starbucks"), KeywordSpec("coffe"))), txn("STARBUCKS COFFE"))
        self.assertEqual(score(KeywordSpec("coffe"), txn("STARBUCKS COFFE")), weak)

    def test_any_of_needs_one_child_and_reports_the_strongest(self):
        spec = AnyOf((RegexSpec("tim hortons"), RegexSpec("starbucks")))
        self.assertEqual(100.0, score(spec, self.coffee))
        self.assertIsNone(score(spec, txn("SHELL")))

    def test_children_with_different_scores_give_the_weakest_for_all_of_and_the_strongest_for_any_of(self):
        t = txn("GROCERIE")
        weak = score(KeywordSpec("grocery"), t)
        weaker = score(KeywordSpec("grocer y"), t)
        self.assertTrue(weaker < weak < 100)
        self.assertEqual(weak, score(AllOf((RegexSpec("GROCER"), KeywordSpec("grocery"))), t))
        self.assertEqual(weaker, score(AllOf((KeywordSpec("grocery"), KeywordSpec("grocer y"))), t))
        self.assertEqual(100.0, score(AnyOf((RegexSpec("GROCER"), KeywordSpec("grocery"))), t))
        self.assertEqual(weak, score(AnyOf((KeywordSpec("grocer y"), KeywordSpec("grocery"))), t))

    def test_a_cutoff_reaches_the_children_of_all_of_and_any_of(self):
        t = txn("GROXXRY")
        weak = score(KeywordSpec("grocery"), t)
        for spec in (AllOf((RegexSpec("gro"), KeywordSpec("grocery"))), AnyOf((KeywordSpec("grocery"), RegexSpec("zzz")))):
            with self.subTest(spec):
                self.assertEqual(weak, score(spec, t))
                self.assertIsNone(score(spec, t, cutoff=weak + 1))

    def test_a_cutoff_does_not_make_not_see_a_weak_match_as_absent(self):
        t = txn("GROXXRY")
        weak = score(KeywordSpec("grocery"), t)
        self.assertIsNone(score(Not(KeywordSpec("grocery")), t, cutoff=weak + 1))   # still "a match", so Not fails

    def test_not_inverts(self):
        self.assertEqual(100.0, score(Not(RegexSpec("payment")), self.coffee))
        self.assertIsNone(score(Not(RegexSpec("payment")), self.payment))

    def test_an_exclusion_inside_all_of(self):
        spec = AllOf((RegexSpec("starbucks"), Not(RegexSpec("payment"))))
        self.assertEqual(100.0, score(spec, self.coffee))
        self.assertIsNone(score(spec, self.payment))

    def test_empty_combinations_never_match(self):
        for spec in (AllOf(()), AnyOf(())):
            with self.subTest(spec):
                self.assertIsNone(score(spec, self.coffee))
                self.assertEqual(["no conditions"], errors(spec))

    def test_nesting(self):
        spec = AnyOf((AllOf((RegexSpec("a"), RegexSpec("b"))), Not(RegexSpec("c"))))
        self.assertEqual(100.0, score(spec, txn("xyz")))      # not c
        self.assertIsNone(score(spec, txn("c")))
        self.assertEqual(100.0, score(spec, txn("c a b")))    # a and b

    def test_errors_are_found_at_any_depth(self):
        spec = AllOf((RegexSpec("ok"), Not(AnyOf((RegexSpec("("), KeywordSpec(""))))))
        self.assertEqual(["invalid regular expression '('", "empty keyword"], errors(spec))


class TestExactnessAndText(TestCase):
    def test_keywords_are_fuzzy_and_anything_containing_one_is_too(self):
        self.assertTrue(is_exact(RegexSpec("x")))
        self.assertFalse(is_exact(KeywordSpec("x")))
        self.assertTrue(is_exact(AllOf((RegexSpec("x"), Not(RegexSpec("y"))))))
        self.assertFalse(is_exact(AllOf((RegexSpec("x"), KeywordSpec("y")))))
        self.assertFalse(is_exact(Not(KeywordSpec("y"))))
        self.assertFalse(is_exact(AnyOf((AllOf((KeywordSpec("y"),)),))))

    def test_describe(self):
        self.assertEqual("PAYROLL", describe(RegexSpec("PAYROLL")))
        self.assertEqual("salary", describe(KeywordSpec("salary")))
        self.assertEqual("(a) AND (NOT (b))", describe(AllOf((RegexSpec("a"), Not(RegexSpec("b"))))))
        self.assertEqual("(a) OR (b)", describe(AnyOf((RegexSpec("a"), RegexSpec("b")))))


class TestCompiledForm(TestCase):
    """A spec compiled once and run many times gives the same answers as the one-off functions."""

    texts = ["STARBUCKS COFFEE", "GROCERY STORE", "GROXXRY", "", "payroll deposit", "COSTCO #12"]
    specs = [
        RegexSpec("starbucks"), RegexSpec("("), RegexSpec("costco", MatchField.MERCHANT), KeywordSpec("grocery"),
        KeywordSpec("grocery", threshold=90), KeywordSpec(""), AllOf((RegexSpec("store"), KeywordSpec("grocery"))),
        AnyOf((RegexSpec("coffee"), KeywordSpec("payroll"))), Not(RegexSpec("coffee")), AllOf(()), AnyOf(()),
    ]

    def test_compiled_and_one_off_agree(self):
        for spec in self.specs:
            matcher = compile_spec(spec)
            for text in self.texts:
                with self.subTest(spec=spec, text=text):
                    t = txn(text, "Costco" if "COSTCO" in text else "")
                    self.assertEqual(score(spec, t), matcher(Probe.of(t)))

    def test_one_matcher_serves_many_transactions(self):
        matcher = compile_spec(RegexSpec("coffee"))
        self.assertEqual([100.0, None, 100.0], [matcher(Probe.of(txn(t))) for t in ("COFFEE", "TEA", "iced coffee")])

    def test_the_probe_prepares_the_text_once(self):
        probe = Probe.of(txn("Ab", "Cd"))
        self.assertEqual(("Ab", "Cd", "ab", "cd"), (probe.description, probe.merchant, probe.description_lower, probe.merchant_lower))

    def test_a_rule_that_cannot_reach_the_minimum_compiles_to_nothing(self):
        self.assertIsNone(compile_rule(rule(RegexSpec("x"), confidence=60), minimum=70))
        self.assertIsNone(compile_rule(rule(RegexSpec("x"), enabled=False)))
        self.assertIsNotNone(compile_rule(rule(RegexSpec("x"), confidence=70), minimum=70))

    def test_a_rule_matcher_caps_the_score(self):
        matcher = compile_rule(rule(RegexSpec("x"), confidence=70))
        self.assertEqual(70.0, matcher(Probe.of(txn("x"))))


class TestKeywordScores(TestCase):
    """The batch gives the scores the one-at-a-time path gives, and never changes an answer."""

    texts = ["starbucks coffee", "grocery store", "groxxry", "payroll deposit", "costco #12", "shell gas", "caf\u00e9 du coin"]
    keywords = ["coffee", "grocery", "payroll", "gas", "caf\u00e9"]

    def test_hits_equal_direct_comparison_exactly(self):
        table = KeywordScores.build(self.texts, self.keywords, cutoff=60)
        for text in self.texts:
            for keyword in self.keywords:
                with self.subTest(text=text, keyword=keyword):
                    direct = fuzz.partial_ratio(text, keyword, score_cutoff=60)
                    self.assertEqual(direct, table.lookup(text, keyword))

    def test_scores_below_the_cutoff_read_as_zero_but_known(self):
        table = KeywordScores.build(["shell gas"], ["coffee"], cutoff=80)
        self.assertEqual(0.0, table.lookup("shell gas", "coffee"))

    def test_a_pair_outside_the_batch_is_unknown(self):
        table = KeywordScores.build(["a b"], ["coffee"], cutoff=60)
        self.assertIsNone(table.lookup("other text", "coffee"))
        self.assertIsNone(table.lookup("a b", "other"))

    def test_empty_texts_and_keywords_are_ignored(self):
        table = KeywordScores.build(["", "abc"], ["", "abc"], cutoff=60)
        self.assertIsNone(table.lookup("", "abc"))
        self.assertIsNone(table.lookup("abc", ""))
        self.assertEqual(100.0, table.lookup("abc", "abc"))

    def test_nothing_to_score_is_fine(self):
        self.assertIsNone(KeywordScores.build([], ["a"], 60).lookup("x", "a"))
        self.assertIsNone(KeywordScores.build(["x"], [], 60).lookup("x", "a"))

    def test_chunking_does_not_change_the_result(self):
        many = [f"{word} #{i}" for i in range(40) for word in ("coffee", "gas")]
        whole = KeywordScores.build(many, self.keywords, 60)
        with patch.object(matching, "_CHUNK", 3):
            chunked = KeywordScores.build(many, self.keywords, 60)
        for text in many:
            for keyword in self.keywords:
                self.assertEqual(whole.lookup(text, keyword), chunked.lookup(text, keyword))

    def test_repeated_texts_and_keywords_count_once(self):
        table = KeywordScores.build(["coffee", "coffee"], ["coffee", "coffee"], 60)
        self.assertEqual(100.0, table.lookup("coffee", "coffee"))

    def test_a_compiled_spec_gives_the_same_answers_with_the_batch(self):
        specs = [
            KeywordSpec("coffee"), KeywordSpec("grocery", threshold=90), KeywordSpec("caf\u00e9"),
            AllOf((RegexSpec("store"), KeywordSpec("grocery"))), AnyOf((KeywordSpec("gas"), KeywordSpec("payroll"))),
            Not(KeywordSpec("coffee")),
        ]
        transactions = [txn(text, merchant) for text in self.texts for merchant in ("", "Costco", "Gas Station")]
        for cutoff in (60.0, 85.0):
            table = KeywordScores.build(
                {t.description.lower() for t in transactions} | {t.merchant.lower() for t in transactions},
                {k for spec in specs for k in keywords_of(spec)}, cutoff)
            for spec in specs:
                plain, batched = compile_spec(spec, cutoff), compile_spec(spec, cutoff, table)
                for t in transactions:
                    with self.subTest(spec=spec, cutoff=cutoff, text=t.description, merchant=t.merchant):
                        self.assertEqual(plain(Probe.of(t)), batched(Probe.of(t)))

    def test_a_table_built_for_another_cutoff_is_not_used(self):
        table = KeywordScores.build(["groxxry"], ["grocery"], cutoff=90)    # drops the 70-ish score
        weak = score(KeywordSpec("grocery"), txn("groxxry"))
        self.assertTrue(0 < weak < 90)
        self.assertEqual(weak, compile_spec(KeywordSpec("grocery"), cutoff=0.0, scores=table)(Probe.of(txn("groxxry"))))

    def test_a_text_the_batch_never_saw_is_compared_directly(self):
        table = KeywordScores.build(["something else"], ["grocery"], cutoff=60)
        matcher = compile_spec(KeywordSpec("grocery"), cutoff=60, scores=table)
        self.assertEqual(100.0, matcher(Probe.of(txn("grocery store"))))

    def test_the_merchant_is_read_from_the_batch_too(self):
        table = KeywordScores.build(["x", "costco"], ["costco"], cutoff=60)
        matcher = compile_spec(KeywordSpec("costco"), cutoff=60, scores=table)
        self.assertEqual(100.0, matcher(Probe.of(txn("x", "Costco"))))

    def test_a_covered_pair_is_never_compared_again(self):
        """The point of the batch: description and merchant are both read from it, not recomputed."""
        table = KeywordScores.build(["starbucks coffee", "costco", "x"], ["coffee", "costco"], cutoff=60)
        calls = []
        real = fuzz.partial_ratio

        def spy(*args, **kwargs):
            calls.append(args)
            return real(*args, **kwargs)

        with patch.object(matching.fuzz, "partial_ratio", spy):
            matcher = compile_spec(KeywordSpec("coffee"), cutoff=60, scores=table)
            self.assertEqual(100.0, matcher(Probe.of(txn("Starbucks Coffee", "Costco"))))
            self.assertEqual(100.0, compile_spec(KeywordSpec("costco"), cutoff=60, scores=table)(Probe.of(txn("x", "Costco"))))
        self.assertEqual([], calls)

    def test_only_scores_that_reach_the_cutoff_are_kept(self):
        table = KeywordScores.build(self.texts, self.keywords, cutoff=60)
        kept = table._hits
        self.assertTrue(kept)
        self.assertTrue(all(value >= 60 for value in kept.values()))
        expected = sum(1 for t in self.texts for k in self.keywords if fuzz.partial_ratio(t, k, score_cutoff=60) > 0)
        self.assertEqual(expected, len(kept))

    def test_keywords_of_lists_them_lowered_and_skips_what_is_under_not(self):
        spec = AllOf((KeywordSpec("Coffee"), AnyOf((KeywordSpec("GAS"), RegexSpec("x"))), Not(KeywordSpec("tea"))))
        self.assertEqual(["coffee", "gas"], list(keywords_of(spec)))


class TestTextOnly(TestCase):
    def test_current_kinds_look_only_at_text(self):
        for spec in (RegexSpec("a"), KeywordSpec("a"), Not(RegexSpec("a")), AllOf((RegexSpec("a"), KeywordSpec("b"))),
                     AnyOf((Not(KeywordSpec("a")),)), AllOf(())):
            with self.subTest(spec):
                self.assertTrue(is_text_only(spec))

    def test_an_unknown_kind_is_assumed_to_look_at_more(self):
        class AmountSpec:   # stands for a future kind that reads the amount
            pass
        self.assertFalse(is_text_only(AmountSpec()))                       # type: ignore[arg-type]
        self.assertFalse(is_text_only(AllOf((RegexSpec("a"), AmountSpec()))))   # type: ignore[arg-type]
        self.assertFalse(is_text_only(Not(AmountSpec())))                  # type: ignore[arg-type]


class TestEvaluate(TestCase):
    def test_rule_confidence_caps_the_score(self):
        self.assertEqual(100.0, evaluate(rule(RegexSpec("x")), txn("x")))
        self.assertEqual(70.0, evaluate(rule(RegexSpec("x"), confidence=70), txn("x")))
        capped = evaluate(rule(KeywordSpec("grocery"), confidence=60), txn("GROCERY"))
        self.assertEqual(60.0, capped)

    def test_a_disabled_rule_never_matches(self):
        self.assertIsNone(evaluate(rule(RegexSpec("x"), enabled=False), txn("x")))

    def test_a_minimum_hides_weaker_confidences(self):
        self.assertEqual(70.0, evaluate(rule(RegexSpec("x"), confidence=70), txn("x"), minimum=70))
        self.assertIsNone(evaluate(rule(RegexSpec("x"), confidence=70), txn("x"), minimum=70.1))
        self.assertIsNone(evaluate(rule(KeywordSpec("grocery")), txn("GROXXRY"), minimum=85))

    def test_no_match_stays_no_match(self):
        self.assertIsNone(evaluate(rule(RegexSpec("x")), txn("y")))


class RuleWorld:
    def __init__(self) -> None:
        self.root = CategoryRecord(uuid4(), "Expense", CategoryLevel.One)
        self.food = CategoryRecord(uuid4(), "Food", CategoryLevel.Two, self.root.id)
        self.other = CategoryRecord(uuid4(), "Fun", CategoryLevel.Two, self.root.id)
        self.account = AccountRecord(uuid4(), "Main", AccountType.CHECKING)
        self.t1 = TransactionRecord(uuid4(), self.account.id, datetime(2025, 3, 1, tzinfo=timezone.utc), Decimal("-1"), "GROCER")
        self.t2 = TransactionRecord(uuid4(), self.account.id, datetime(2025, 3, 2, tzinfo=timezone.utc), Decimal("-2"), "SHOP")
        self.rule = RuleRecord(uuid4(), self.food.id, RegexSpec("GROCER"))
        self.sibling = RuleRecord(uuid4(), self.food.id, KeywordSpec("grocery"))
        state = LedgerState().with_categories([self.root, self.food, self.other]).with_accounts([self.account])
        state = state.with_transactions([self.t1, self.t2]).with_rules([self.rule, self.sibling])
        self.by_rule = Categorization(self.food.id, CategorizationSource.AUTO_REGEX, 100.0, "GROCER", self.rule.id)
        self.by_hand = Categorization(self.food.id, CategorizationSource.MANUAL)
        self.state = state.with_categorizations({self.t1.id: self.by_rule, self.t2.id: self.by_hand})
        self.state.index


class TestRulesInTheState(TestCase):
    def setUp(self) -> None:
        self.w = RuleWorld()

    def test_rules_are_stored_and_listed_by_category(self):
        self.assertEqual({self.w.rule.id, self.w.sibling.id}, set(self.w.state.index.rules_for_category(self.w.food.id)))
        self.assertEqual(set(), set(self.w.state.index.rules_for_category(self.w.other.id)))

    def test_rewriting_the_same_rule_changes_nothing(self):
        self.assertIs(self.w.state, self.w.state.with_rules([self.w.rule]))
        self.assertIs(self.w.state, self.w.state.with_rules([]))

    def test_editing_a_rule_replaces_it_in_place(self):
        edited = replace(self.w.rule, priority=5)
        after = self.w.state.with_rules([edited])
        self.assertEqual(5, after.rules[self.w.rule.id].priority)
        self.assertEqual(2, len(after.rules))
        after.verify_index()

    def test_a_rule_may_not_name_a_category_that_does_not_exist(self):
        loose = rule(RegexSpec("x"))
        with self.assertRaisesRegex(ValueError, "^Rules reference unknown categories: "):
            self.w.state.with_rules([loose])

    def test_a_rule_may_name_no_category(self):
        loose = RuleRecord(uuid4(), None, RegexSpec("x"))
        self.assertIn(loose.id, self.w.state.with_rules([loose]).rules)

    def test_a_rule_can_be_moved_to_another_category(self):
        after = self.w.state.with_rules([replace(self.w.rule, category_id=self.w.other.id)])
        self.assertEqual({self.w.rule.id}, set(after.index.rules_for_category(self.w.other.id)))
        self.assertEqual({self.w.sibling.id}, set(after.index.rules_for_category(self.w.food.id)))
        after.verify_index()


class TestDeletingCategories(TestCase):
    """A rule outlives its category: it is kept, detached (no category), and can be given a new one."""

    def setUp(self) -> None:
        self.w = RuleWorld()
        self.after = self.w.state.without_categories([self.w.food.id])

    def test_the_rules_survive(self):
        self.assertEqual({self.w.rule.id, self.w.sibling.id}, set(self.after.rules))
        self.assertIsNone(self.after.rules[self.w.rule.id].category_id)
        self.assertEqual(self.w.rule.spec, self.after.rules[self.w.rule.id].spec)

    def test_the_categorizations_still_go(self):
        self.assertEqual(0, len(self.after.categorizations))
        self.assertEqual(2, len(self.after.transactions))

    def test_detached_rules_are_listed_under_no_category(self):
        self.assertEqual(set(), set(self.after.index.rules_for_category(self.w.food.id)))
        self.after.verify_index()

    def test_a_detached_rule_can_be_reused_by_pointing_it_elsewhere(self):
        reused = self.after.with_rules([replace(self.w.rule, category_id=self.w.other.id)])
        self.assertEqual(self.w.other.id, reused.rules[self.w.rule.id].category_id)
        self.assertIn(self.w.other.id, reused.categories)
        reused.verify_index()

    def test_deleting_a_parent_detaches_the_rules_of_its_whole_subtree(self):
        after = self.w.state.without_categories([self.w.root.id])
        self.assertEqual(2, len(after.rules))
        self.assertEqual({None}, {r.category_id for r in after.rules.values()})
        self.assertNotIn(self.w.food.id, after.categories)


class TestDeletingRules(TestCase):
    def setUp(self) -> None:
        self.w = RuleWorld()
        self.after = self.w.state.without_rules([self.w.rule.id])

    def test_the_rule_goes_and_the_other_stays(self):
        self.assertEqual({self.w.sibling.id}, set(self.after.rules))

    def test_the_categorization_it_made_stays_without_the_link(self):
        kept = self.after.categorizations[self.w.t1.id]
        self.assertIsNone(kept.matched_rule_id)
        self.assertEqual(("GROCER", self.w.food.id, CategorizationSource.AUTO_REGEX),
                         (kept.matched_pattern, kept.target_id, kept.source))

    def test_other_categorizations_are_untouched(self):
        self.assertEqual(self.w.by_hand, self.after.categorizations[self.w.t2.id])

    def test_the_index_follows(self):
        self.assertEqual(set(), set(self.after.index.categorizations_for_rule(self.w.rule.id)))
        self.after.verify_index()

    def test_the_change_shows_in_the_diff(self):
        d = diff(self.w.state, self.after)
        self.assertEqual(1, len(d.rules.removed))
        self.assertEqual(1, len(d.categorizations.changed))
        self.assertEqual(0, len(d.transactions.removed))

    def test_unknown_ids_change_nothing(self):
        self.assertIs(self.w.state, self.w.state.without_rules([uuid4()]))

    def test_a_rule_and_the_transaction_it_categorized_can_go_together(self):
        after = self.w.state.without_rules([self.w.rule.id]).without_transactions([self.w.t1.id])
        self.assertNotIn(self.w.t1.id, after.categorizations)
        after.verify_index()


class TestCategorizationsNeedRealRules(TestCase):
    def setUp(self) -> None:
        self.w = RuleWorld()

    def test_a_categorization_cannot_cite_an_unknown_rule(self):
        with self.assertRaises(ValueError) as context:
            self.w.state.with_categorizations({self.w.t2.id: Categorization(self.w.food.id, matched_rule_id=uuid4())})
        self.assertIn("unknown rules", str(context.exception))

    def test_a_categorization_may_cite_no_rule(self):
        self.w.state.with_categorizations({self.w.t2.id: Categorization(self.w.food.id)})

    def test_citing_a_rule_updates_the_index(self):
        after = self.w.state.with_categorizations({self.w.t2.id: replace(self.w.by_hand, matched_rule_id=self.w.rule.id)})
        self.assertEqual({self.w.t1.id, self.w.t2.id}, set(after.index.categorizations_for_rule(self.w.rule.id)))
        after.verify_index()


class TestNewConnectionsNeedOnlyANewDeclaration(TestCase):
    """The point of the schema: a new connection is one declaration on a record, with no mutation method edited.

    The kernel derives what a delete does from the field (identity or required: cascade; optional: unlink) and
    ``ref(on_delete=...)`` overrides it, so a record of a toy model shows each policy from its declaration alone.
    """

    def toy(self, policy):
        """A schema of a parent and a child whose reference carries ``policy``; returns ``(schema, Parent, Child)``."""
        from uuid import UUID
        from typing import Optional
        from budgie.graph import Ref

        @node
        class Parent(Node):
            name: str

        @node
        class Child(Node):
            parent: Optional[Ref[Parent]] = ref(on_delete=policy, default=None)

        schema = Schema(nodes={"parent": Parent, "child": Child},
                        namespaces={"parent": UUID(int=1), "child": UUID(int=2)})
        return schema, Parent, Child

    def test_the_policy_of_a_reference_is_what_the_record_declares(self):
        for policy in (OnDelete.CASCADE, OnDelete.UNLINK):
            with self.subTest(policy):
                schema, parent, child = self.toy(policy)
                (edge,) = schema.edges_of(child)
                self.assertEqual(policy, edge.policy)

    def test_a_cascade_deletes_the_child_and_an_unlink_keeps_it(self):
        for policy, kept in ((OnDelete.CASCADE, False), (OnDelete.UNLINK, True)):
            with self.subTest(policy):
                schema, parent, child = self.toy(policy)
                p = parent(name="p")
                c = child(parent=p.id)
                graph, _ = Graph.empty(schema).commit(put=[p, c])
                graph, _ = graph.commit(delete=[p])
                self.assertEqual(kept, c.id in set(graph.all(child)))


class TestEdgePolicies(TestCase):
    """What each reference of the ledger does when its target goes: the rows the old link table held."""

    def test_the_rule_to_category_edge_unlinks_and_may_be_empty(self):
        (edge,) = [e for e in BUDGIE.edges_of(RuleRecord) if e.field == "category_id"]
        self.assertEqual((OnDelete.UNLINK, True), (edge.policy, edge.optional))

    def test_every_other_edge_into_a_category_cascades(self):
        edges = [e for e in BUDGIE.edges_into(CategoryRecord) if e.source is not RuleRecord]
        self.assertTrue(edges)
        self.assertEqual({OnDelete.CASCADE}, {e.policy for e in edges})
