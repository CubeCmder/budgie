"""Amount and date limits of a rule: what they allow, how they match, and that a rule always has text to match."""
import json
import tempfile
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import get_args
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from budgie.matching import categorizer as categorizer_module
from budgie.matching.categorizer import categorize, explain
from budgie.gui.logic.category_ops import parse_days_of_month
from budgie.interchange import Export, Import
from budgie.interchange.category_sync import plan_sync
from budgie.interchange.formats.json_format import JsonCategoryFormat
from budgie.interchange.subjects.categories import CategoryItem, CategorySubject
from budgie.matching.matcher import (
    Probe, compile_constraint, compile_limits, compile_rule, compile_rule_text, describe_constraint, describe_rule, evaluate,
)
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord
from budgie.ledger.records.rules import (
    AllOf, AmountConstraint, DateConstraint, Direction, KeywordSpec, MatchField, Not, RegexSpec, RuleBody, RuleRecord,
    RuleSpec,
)
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.state import LedgerState
from tests.interchange.test_category_sync import GROCERIES, SyncCase
from tests.interchange.test_interchange_categories import SMALL, import_items, item

#: 2025-03-01 is a Saturday: weekday 5.
SATURDAY = date(2025, 3, 1)


def txn(amount: str = "-50", day: date = SATURDAY, description: str = "IGA EXTRA", merchant: str = "") -> TransactionRecord:
    """A transaction on a given UTC day."""
    moment = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
    return TransactionRecord(uuid4(), uuid4(), moment, Decimal(amount), description, merchant)


def amount(minimum: str = "0", maximum: "str | None" = None, direction: Direction = Direction.ANY) -> AmountConstraint:
    return AmountConstraint(Decimal(minimum), None if maximum is None else Decimal(maximum), direction)


def rule(spec: RuleSpec, *constraints, **kw) -> RuleRecord:
    return RuleRecord(uuid4(), uuid4(), spec, constraints=constraints, **kw)


def passes(constraint, transaction: TransactionRecord) -> bool:
    return compile_constraint(constraint)(transaction)


class TestAmountConstraint(TestCase):
    def test_a_limit_that_lets_every_amount_through_is_refused(self):
        with self.assertRaises(ValueError):
            AmountConstraint()
        with self.assertRaises(ValueError):
            amount("0", None, Direction.ANY)

    def test_a_direction_alone_is_a_limit(self):
        self.assertTrue(passes(amount(direction=Direction.EXPENSE), txn("-1")))

    def test_bad_limits_are_refused(self):
        for args in (("-1", None), ("10", "9.99")):
            with self.subTest(args), self.assertRaises(ValueError):
                amount(*args)
        with self.assertRaises(ValueError):
            AmountConstraint(Decimal("NaN"), None, Direction.EXPENSE)
        with self.assertRaises(ValueError):
            AmountConstraint(Decimal(0), Decimal("Infinity"))

    def test_the_range_is_inclusive_at_both_ends(self):
        limit = amount("20", "100")
        for value, expected in (("-19.99", False), ("-20", True), ("-100", True), ("-100.01", False)):
            with self.subTest(value):
                self.assertEqual(expected, passes(limit, txn(value)))

    def test_the_sign_is_ignored_unless_a_direction_is_given(self):
        limit = amount("20", "100")
        self.assertTrue(passes(limit, txn("-50")))
        self.assertTrue(passes(limit, txn("50")))

    def test_direction_reads_the_sign(self):
        expense, income = amount("1", None, Direction.EXPENSE), amount("1", None, Direction.INCOME)
        self.assertTrue(passes(expense, txn("-5")))
        self.assertFalse(passes(expense, txn("5")))
        self.assertTrue(passes(income, txn("5")))
        self.assertFalse(passes(income, txn("-5")))

    def test_zero_is_income_like_the_sign_fallback(self):
        self.assertTrue(passes(amount(direction=Direction.INCOME), txn("0")))
        self.assertFalse(passes(amount(direction=Direction.EXPENSE), txn("0")))

    def test_an_exact_amount_is_a_range_of_one(self):
        mortgage = amount("788.42", "788.42")
        self.assertTrue(passes(mortgage, txn("-788.42")))
        self.assertFalse(passes(mortgage, txn("-788.43")))
        self.assertFalse(passes(mortgage, txn("-788.41")))

    def test_no_maximum_is_open_ended(self):
        self.assertTrue(passes(amount("500"), txn("-1000000")))
        self.assertFalse(passes(amount("500"), txn("-499.99")))

    def test_money_is_never_a_float(self):
        self.assertTrue(passes(amount("0.30", "0.30"), txn(str(Decimal("0.1") + Decimal("0.2")))))


class TestDateConstraint(TestCase):
    def test_a_limit_that_lets_every_day_through_is_refused(self):
        with self.assertRaises(ValueError):
            DateConstraint()

    def test_bad_limits_are_refused(self):
        for kwargs in ({"weekdays": frozenset({7})}, {"weekdays": frozenset({-1})}, {"days_of_month": frozenset({0})},
                       {"days_of_month": frozenset({32})}, {"start": date(2026, 2, 1), "end": date(2026, 1, 31)}):
            with self.subTest(kwargs), self.assertRaises(ValueError):
                DateConstraint(**kwargs)

    def test_weekdays_count_from_monday(self):
        saturday = DateConstraint(weekdays=frozenset({5}))
        self.assertTrue(passes(saturday, txn(day=SATURDAY)))
        self.assertFalse(passes(saturday, txn(day=SATURDAY + timedelta(days=1))))
        self.assertTrue(passes(DateConstraint(weekdays=frozenset({0, 6})), txn(day=SATURDAY + timedelta(days=1))))

    def test_days_of_the_month(self):
        first_or_15th = DateConstraint(days_of_month=frozenset({1, 15}))
        self.assertTrue(passes(first_or_15th, txn(day=date(2025, 3, 1))))
        self.assertTrue(passes(first_or_15th, txn(day=date(2025, 3, 15))))
        self.assertFalse(passes(first_or_15th, txn(day=date(2025, 3, 2))))

    def test_the_31st_never_passes_in_a_month_without_one(self):
        limit = DateConstraint(days_of_month=frozenset({31}))
        self.assertTrue(passes(limit, txn(day=date(2025, 1, 31))))
        self.assertFalse(passes(limit, txn(day=date(2025, 4, 30))))

    def test_first_and_last_day_are_inclusive(self):
        limit = DateConstraint(start=date(2025, 3, 1), end=date(2025, 3, 31))
        for day, expected in ((date(2025, 2, 28), False), (date(2025, 3, 1), True), (date(2025, 3, 31), True), (date(2025, 4, 1), False)):
            with self.subTest(day):
                self.assertEqual(expected, passes(limit, txn(day=day)))

    def test_one_side_can_be_open(self):
        self.assertTrue(passes(DateConstraint(start=date(2025, 3, 1)), txn(day=date(2030, 1, 1))))
        self.assertTrue(passes(DateConstraint(end=date(2025, 3, 1)), txn(day=date(2000, 1, 1))))

    def test_every_part_that_is_set_must_hold(self):
        limit = DateConstraint(weekdays=frozenset({5}), days_of_month=frozenset({1}), start=date(2025, 1, 1))
        self.assertTrue(passes(limit, txn(day=date(2025, 3, 1))))          # a Saturday, the 1st, after the start
        self.assertFalse(passes(limit, txn(day=date(2025, 3, 8))))         # a Saturday, but not the 1st
        self.assertFalse(passes(limit, txn(day=date(2024, 6, 1))))         # a Saturday and the 1st, but before the start

    def test_the_day_is_the_utc_day(self):
        late_evening_in_new_york = TransactionRecord(
            uuid4(), uuid4(), datetime(2025, 3, 1, 22, 0, tzinfo=timezone(timedelta(hours=-5))), Decimal("-5"), "X")
        self.assertTrue(passes(DateConstraint(days_of_month=frozenset({2})), late_evening_in_new_york))   # 03:00 UTC the next day
        self.assertFalse(passes(DateConstraint(days_of_month=frozenset({1})), late_evening_in_new_york))


class TestARuleAlwaysHasText(TestCase):
    """Limits are a field of the rule, beside a spec that is required: a rule of limits alone cannot exist."""

    def test_a_limit_is_not_a_rule_spec(self):
        self.assertNotIn(AmountConstraint, get_args(RuleSpec))
        self.assertNotIn(DateConstraint, get_args(RuleSpec))

    def test_a_rule_cannot_be_built_without_a_spec(self):
        with self.assertRaises(TypeError):
            RuleRecord(uuid4(), uuid4(), constraints=(amount("1"),))                   # type: ignore[call-arg]
        with self.assertRaises(TypeError):
            RuleBody(constraints=(amount("1"),))                                       # type: ignore[call-arg]


class TestRuleValues(TestCase):
    limits = (amount("100"), DateConstraint(weekdays=frozenset({5})))

    def test_a_rule_has_no_limits_unless_given(self):
        self.assertEqual((), RuleRecord(uuid4(), uuid4(), RegexSpec("x")).constraints)
        self.assertEqual((), RuleBody(RegexSpec("x")).constraints)

    def test_the_body_carries_the_limits_to_a_record_and_back(self):
        record = rule(RegexSpec("x"), *self.limits, confidence=80.0, priority=2)
        self.assertEqual(self.limits, record.body.constraints)
        self.assertEqual(record, record.body.to_record(record.id, record.category_id))

    def test_rules_with_other_limits_are_other_rules(self):
        plain, limited = RuleBody(RegexSpec("x")), RuleBody(RegexSpec("x"), constraints=(amount("1"),))
        self.assertNotEqual(plain, limited)
        self.assertEqual(2, len({plain, limited}))                                      # hashable values

    def test_older_positional_construction_still_works(self):
        self.assertEqual((), RuleRecord(uuid4(), uuid4(), RegexSpec("x"), 90.5, 3, False).constraints)


class TestRuleMatching(TestCase):
    big_iga = rule(RegexSpec("iga"), amount("100"))

    def test_the_text_and_the_limits_must_both_hold(self):
        for transaction, expected in (
                (txn("-150", description="IGA"), 100.0),
                (txn("-50", description="IGA"), None),                       # text matches, amount too small
                (txn("-150", description="SHELL"), None),                    # amount fits, text does not
                (txn("-50", description="SHELL"), None)):
            with self.subTest(f"{transaction.amount} {transaction.description}"):
                self.assertEqual(expected, evaluate(self.big_iga, transaction))

    def test_the_confidence_is_the_texts_and_the_rules_own_confidence_caps_it(self):
        fuzzy = rule(KeywordSpec("grocery"), amount("1"))
        plain = rule(KeywordSpec("grocery"))
        self.assertEqual(evaluate(plain, txn("-5", description="GROCERX")), evaluate(fuzzy, txn("-5", description="GROCERX")))
        self.assertLess(evaluate(fuzzy, txn("-5", description="GROCERX")), 100.0)
        capped = rule(RegexSpec("iga"), amount("100"), confidence=70.0)
        self.assertEqual(70.0, evaluate(capped, txn("-150", description="IGA")))

    def test_a_minimum_reaches_the_text(self):
        self.assertIsNone(evaluate(rule(KeywordSpec("grocery"), amount("1")), txn("-5", description="GROXXRY"), minimum=90))

    def test_every_limit_must_pass(self):
        limited = rule(RegexSpec("iga"), amount("100"), DateConstraint(weekdays=frozenset({5})))
        self.assertEqual(100.0, evaluate(limited, txn("-150", SATURDAY, "IGA")))
        self.assertIsNone(evaluate(limited, txn("-150", SATURDAY + timedelta(days=1), "IGA")))
        self.assertIsNone(evaluate(limited, txn("-50", SATURDAY, "IGA")))

    def test_a_disabled_rule_never_matches_whatever_its_limits(self):
        self.assertIsNone(evaluate(rule(RegexSpec("iga"), amount("1"), enabled=False), txn("-5", description="IGA")))

    def test_the_text_part_ignores_the_limits(self):
        """The engine keeps the text part for every transaction with the same text, so it must not read the amount."""
        matcher = compile_rule_text(self.big_iga)
        self.assertEqual(100.0, matcher(Probe.of(txn("-5", description="IGA"))))       # the amount is too small for the rule
        self.assertIsNone(compile_rule(self.big_iga)(Probe.of(txn("-5", description="IGA"))))

    def test_no_limits_means_no_test(self):
        self.assertIsNone(compile_limits(()))
        self.assertIsNotNone(compile_limits((amount("1"),)))

    def test_a_rule_without_limits_matches_as_the_text_alone(self):
        plain = rule(RegexSpec("iga"))
        for transaction in (txn("-5", description="IGA"), txn("-5", description="SHELL")):
            self.assertEqual(compile_rule_text(plain)(Probe.of(transaction)), compile_rule(plain)(Probe.of(transaction)))


class TestDescribe(TestCase):
    def test_a_rule_without_limits_reads_as_its_spec(self):
        self.assertEqual("iga", describe_rule(rule(RegexSpec("iga"))))

    def test_limits_follow_the_spec(self):
        self.assertEqual("(iga) WITH amount of at least 100", describe_rule(rule(RegexSpec("iga"), amount("100"))))
        mixed = rule(KeywordSpec("rent"), amount("1300", "1300", Direction.INCOME),
                     DateConstraint(days_of_month=frozenset({1, 15}), weekdays=frozenset({0, 4})))
        self.assertEqual("(rent) WITH income of exactly 1300, on Mon, Fri, on day 1, 15 of the month", describe_rule(mixed))

    def test_a_body_reads_the_same_as_its_record(self):
        record = rule(RegexSpec("iga"), amount("100"))
        self.assertEqual(describe_rule(record), describe_rule(record.body))

    def test_describe_constraint(self):
        for constraint, text in (
                (amount("0", None, Direction.EXPENSE), "expense"),
                (amount("20", "100", Direction.EXPENSE), "expense from 20 to 100"),
                (amount("0", "10"), "amount up to 10"),
                (amount("788.42", "788.42"), "amount of exactly 788.42"),
                (DateConstraint(start=date(2026, 7, 1)), "from 2026-07-01"),
                (DateConstraint(end=date(2026, 9, 30)), "until 2026-09-30"),
                (DateConstraint(start=date(2026, 7, 1), end=date(2026, 9, 30)), "from 2026-07-01 to 2026-09-30")):
            with self.subTest(text):
                self.assertEqual(text, describe_constraint(constraint))


class TestParseDaysOfMonth(TestCase):
    def test_days_ranges_and_separators(self):
        self.assertEqual(frozenset({1, 15}), parse_days_of_month("1, 15"))
        self.assertEqual(frozenset({1, 2, 3, 28}), parse_days_of_month("1-3 28"))
        self.assertEqual(frozenset({5}), parse_days_of_month("5-5"))
        self.assertEqual(frozenset(), parse_days_of_month("  "))

    def test_nonsense_is_a_value_error_that_names_the_part(self):
        for text in ("0", "32", "abc", "5-2", "-3", "1,,x", "1-32"):
            with self.subTest(text), self.assertRaises(ValueError):
                parse_days_of_month(text)
        with self.assertRaisesRegex(ValueError, "abc"):
            parse_days_of_month("1, abc")


class Ledger:
    """A shop with one expense category per kind of purchase and an account."""

    def __init__(self) -> None:
        self.root = CategoryRecord(uuid4(), "Expense", CategoryLevel.One)
        self.big = CategoryRecord(uuid4(), "Big shop", CategoryLevel.Two, self.root.id)
        self.small = CategoryRecord(uuid4(), "Top-up", CategoryLevel.Two, self.root.id)
        self.food = CategoryRecord(uuid4(), "Food", CategoryLevel.Two, self.root.id)
        self.account = AccountRecord(uuid4(), "Main", AccountType.CHECKING)
        self.state = (LedgerState().with_categories([self.root, self.big, self.small, self.food])
                      .with_accounts([self.account]))
        self.day = 0

    def buy(self, description: str, value: str, on: "date | None" = None) -> TransactionRecord:
        self.day += 1
        moment = (datetime(on.year, on.month, on.day, tzinfo=timezone.utc) if on
                  else datetime(2025, 1, 1, tzinfo=timezone.utc) + timedelta(days=self.day))
        record = TransactionRecord(uuid4(), self.account.id, moment, Decimal(value), description)
        self.state = self.state.with_transactions([record])
        return record

    def rule(self, category: CategoryRecord, spec: RuleSpec, constraints=(), **kw) -> RuleRecord:
        record = RuleRecord(uuid4(), category.id, spec, constraints=tuple(constraints), **kw)
        self.state = self.state.with_rules([record])
        return record

    def decision(self, transaction: TransactionRecord):
        return next(d for d in categorize(self.state).decisions if d.transaction_id == transaction.id)

    def category_of(self, transaction: TransactionRecord):
        decision = self.decision(transaction)
        return decision.candidate.category if decision.candidate else None


class TestInTheEngine(TestCase):
    def test_the_same_text_with_different_amounts_gets_different_categories(self):
        ledger = Ledger()
        ledger.rule(ledger.big, RegexSpec("iga"), (amount("100"),))
        ledger.rule(ledger.small, RegexSpec("iga"), (amount("0.01", "99.99"),))
        small, big = ledger.buy("IGA EXTRA", "-12.00"), ledger.buy("IGA EXTRA", "-250.00")
        self.assertEqual(ledger.small, ledger.category_of(small))
        self.assertEqual(ledger.big, ledger.category_of(big))

    def test_the_same_text_on_different_days_gets_different_categories(self):
        ledger = Ledger()
        ledger.rule(ledger.big, RegexSpec("rent"), (DateConstraint(days_of_month=frozenset({1})),))
        first, other = ledger.buy("RENT", "-900", date(2025, 3, 1)), ledger.buy("RENT", "-900", date(2025, 3, 2))
        self.assertEqual(ledger.big, ledger.category_of(first))
        self.assertIsNone(ledger.category_of(other))

    def test_a_plain_rule_and_a_limited_rule_are_ranked_together(self):
        ledger = Ledger()
        ledger.rule(ledger.food, RegexSpec("iga"))
        ledger.rule(ledger.big, RegexSpec("iga"), (amount("100"),), priority=5)
        small, big = ledger.buy("IGA", "-12"), ledger.buy("IGA", "-250")
        self.assertEqual(ledger.food, ledger.category_of(small))     # the limited rule does not apply
        self.assertEqual(ledger.big, ledger.category_of(big))        # both apply: the higher priority wins

    def test_a_run_agrees_with_explain_for_every_transaction(self):
        ledger = Ledger()
        ledger.rule(ledger.food, RegexSpec("iga"))
        ledger.rule(ledger.big, KeywordSpec("iga extra", 60.0), (amount("100"),), priority=2)
        ledger.rule(ledger.small, RegexSpec("shell"), (DateConstraint(weekdays=frozenset({5, 6})),))
        for i in range(40):
            ledger.buy(("IGA EXTRA", "SHELL", "ACME")[i % 3], str(-(i * 7 % 300) - 1))
        for decision in categorize(ledger.state).decisions:
            ranked = explain(ledger.state, decision.transaction_id)
            expected = ranked[0].rule.id if ranked else None
            with self.subTest(str(decision.transaction_id)):
                self.assertEqual(expected, decision.candidate.rule.id if decision.candidate else None)

    def test_the_text_work_is_still_done_once_per_distinct_text(self):
        ledger = Ledger()
        ledger.rule(ledger.food, RegexSpec("iga"))
        ledger.rule(ledger.big, RegexSpec("iga"), (amount("100"),))
        for i in range(30):
            ledger.buy("IGA" if i % 2 else "SHELL", str(-i - 1))
        calls = []
        real = categorizer_module._candidates
        with patch("budgie.matching.categorizer._candidates", side_effect=lambda *a, **k: calls.append(1) or real(*a, **k)):
            categorize(ledger.state)
        self.assertEqual(2, len(calls))                      # two distinct texts, limited rule or not

    def test_the_limits_are_tested_only_where_the_text_matched(self):
        ledger = Ledger()
        ledger.rule(ledger.big, RegexSpec("iga"), (amount("100"),))
        for i in range(10):
            ledger.buy("IGA" if i < 4 else "SHELL", "-150")
        tested = []

        def spy(constraints):
            check = compile_limits(constraints)
            return None if check is None else (lambda transaction: tested.append(1) or check(transaction))

        with patch("budgie.matching.categorizer.compile_limits", side_effect=spy):
            categorize(ledger.state)
        self.assertEqual(4, len(tested))                     # the four IGA rows, not the six SHELL rows

    def test_what_is_stored_with_a_categorization_says_the_limits(self):
        ledger = Ledger()
        ledger.rule(ledger.big, RegexSpec("iga"), (amount("100"),))
        bought = ledger.buy("IGA", "-250")
        stored = ledger.decision(bought).candidate.categorization()
        self.assertEqual("(iga) WITH amount of at least 100", stored.matched_pattern)

    def test_a_rule_that_is_disabled_is_ignored(self):
        ledger = Ledger()
        limited = ledger.rule(ledger.big, RegexSpec("iga"), (amount("1"),), enabled=False)
        bought = ledger.buy("IGA", "-5")
        self.assertIsNone(ledger.category_of(bought))
        ledger.state = ledger.state.with_rules([replace(limited, enabled=True)])
        self.assertEqual(ledger.big, ledger.category_of(bought))


class TestExportRoundTrip(TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.sink = Path(self.directory.name) / "out.json"
        self.format = JsonCategoryFormat()

    def round_trip(self, *bodies):
        self.format.write(self.sink, [CategoryItem(("Expense",), "", tuple(bodies))])
        return self.format.read(self.sink)

    def test_rules_with_limits_come_back_equal(self):
        bodies = (
            RuleBody(RegexSpec("big"), constraints=(amount("100.50", "250", Direction.EXPENSE),)),
            RuleBody(KeywordSpec("fuzzy", 60), 80.0, 2, False, (
                amount("5"), DateConstraint(frozenset({0, 4}), frozenset({1, 15}), date(2026, 1, 1), date(2026, 12, 31)))),
            RuleBody(AllOf((RegexSpec("a", MatchField.MERCHANT), Not(RegexSpec("b")))),
                     constraints=(DateConstraint(days_of_month=frozenset({31})),)),
        )
        batch = self.round_trip(*bodies)
        self.assertEqual(((), ()), (batch.problems, batch.notes))
        self.assertEqual(bodies, batch.items[0].rules)

    def test_nothing_is_left_out(self):
        self.assertEqual((), self.format.write(self.sink, [CategoryItem(("Expense",), "", (
            RuleBody(RegexSpec("big"), constraints=(amount("100"),)),))]))

    def test_settings_at_their_default_are_left_out(self):
        self.round_trip(RuleBody(RegexSpec("plain")))
        written = json.loads(self.sink.read_text(encoding="utf-8"))["Expense"]
        self.assertEqual(["spec"], list(written["rules"][0]))

    def test_amounts_keep_their_digits(self):
        body = RuleBody(RegexSpec("x"), constraints=(AmountConstraint(Decimal("0.10"), Decimal("1234567.89")),))
        self.assertEqual((body,), self.round_trip(body).items[0].rules)

    def test_a_whole_ledger_survives_export_then_import(self):
        state = import_items(LedgerState(), [item(("Expense",), "", (), ("PLAIN",))])
        target = next(c.id for c in state.categories.values() if c.name == "Expense")
        limited = RuleBody(RegexSpec("big"), constraints=(amount("100"),)).to_record(uuid4(), target)
        Export(CategorySubject(), self.format).run(state.with_rules([limited]), self.sink)
        empty = LedgerState()
        again = Import(CategorySubject(), self.format).prepare(empty, self.sink).verdict()(empty)
        self.assertCountEqual([r.body for r in state.rules.values()] + [limited.body], [r.body for r in again.rules.values()])

    def test_a_bad_rule_is_a_problem_and_skips_its_node(self):
        cases = {
            "not an object": 5,
            "no spec": {"confidence": 5},
            "unknown kind": {"spec": {"kind": "nope"}},
            "broken regex": {"spec": {"kind": "regex", "pattern": "(", "field": "any"}},
            "unknown setting": {"spec": {"kind": "regex", "pattern": "x", "field": "any"}, "colour": 1},
            "confidence too high": {"spec": {"kind": "regex", "pattern": "x", "field": "any"}, "confidence": 101},
            "priority as text": {"spec": {"kind": "regex", "pattern": "x", "field": "any"}, "priority": "1"},
            "enabled as text": {"spec": {"kind": "regex", "pattern": "x", "field": "any"}, "enabled": "no"},
            "limit of an unknown kind": {"spec": {"kind": "regex", "pattern": "x", "field": "any"},
                                         "constraints": [{"kind": "account"}]},
            "limit that limits nothing": {"spec": {"kind": "regex", "pattern": "x", "field": "any"},
                                          "constraints": [{"kind": "amount", "minimum": "0", "maximum": None,
                                                           "direction": "any"}]},
            "limits not a list": {"spec": {"kind": "regex", "pattern": "x", "field": "any"}, "constraints": {}},
        }
        for label, entry in cases.items():
            with self.subTest(label):
                self.sink.write_text(json.dumps({"Expense": {"rules": [entry]}, "Income": {}}), encoding="utf-8")
                batch = self.format.read(self.sink)
                self.assertEqual([("Income",)], [i.path for i in batch.items])
                self.assertEqual([("Expense", "rules")], [(p.where, p.field) for p in batch.problems])

    def test_rules_must_be_a_list(self):
        self.sink.write_text(json.dumps({"Expense": {"rules": {}}}), encoding="utf-8")
        self.assertEqual([("Expense", "rules")], [(p.where, p.field) for p in self.format.read(self.sink).problems])


class TestSyncKeepsLimitedRulesApart(SyncCase):
    def groceries_id(self):
        return next(c.id for c in self.state.categories.values() if c.name == "Groceries")

    def add_limited(self, spec):
        limited = RuleBody(spec, constraints=(amount("100"),)).to_record(uuid4(), self.groceries_id())
        self.state = self.state.with_rules([limited])
        return limited

    def test_a_limited_rule_and_the_same_text_without_limits_are_two_rules(self):
        limited = self.add_limited(RegexSpec("GROCER"))               # Groceries also has the plain GROCER from the file
        sync = plan_sync(self.state, self.write(self.groceries()))
        self.assertTrue(sync.is_empty)                                # the file lacks nothing, and nothing is removed
        self.assertIn(limited.id, sync(self.state).rules)

    def test_removal_takes_out_the_limited_rule_the_file_lacks_and_only_that(self):
        plain = self.rule_for(self.state, RegexSpec("GROCER"))          # before the limited rule exists: the same spec
        limited = self.add_limited(RegexSpec("GROCER"))
        after = plan_sync(self.state, self.write(self.groceries()), remove_missing=True)(self.state)
        self.assertNotIn(limited.id, after.rules)
        self.assertIn(plain.id, after.rules)

    def test_a_plain_rule_in_the_file_is_added_beside_a_limited_one_with_the_same_text(self):
        self.add_limited(RegexSpec("IGA"))
        after = plan_sync(self.state, self.write(self.groceries(regex=("GROCER", "IGA"))))(self.state)
        iga = [r for r in after.rules.values() if r.spec == RegexSpec("IGA")]
        self.assertEqual([(), (amount("100"),)], sorted((r.constraints for r in iga), key=len))
