"""The ledger's registration with the kernel: the record specs round-trip through the codec and the manifest, and the
fixed kinds of the root categories, the detached rules and the derived ids behave as designed."""
import dataclasses
from datetime import date, datetime, timezone
from decimal import Decimal
from unittest import TestCase
from uuid import UUID, uuid4

from budgie.graph.encoding import codec_of
from budgie.graph.manifest import build_manifest, load_manifest, manifest_hash, manifest_text
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord, CategoryType, canonical_kind
from budgie.ledger.records.categorization import Categorization
from budgie.ledger.records.groups import GroupRecord, MembershipRecord, membership_id
from budgie.ledger.records.rules import (
    AllOf, AmountConstraint, AnyOf, DateConstraint, Direction, KeywordSpec, MatchField, Not, RegexSpec, RuleRecord,
)
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.schema import BUDGIE, KIND_NAMES, NAMESPACES
from budgie.ledger.state import LedgerState

CODEC = codec_of(BUDGIE)

# One of every spec, nested: the union of specs is recursive (``AllOf`` holds specs).
DEEP = AllOf((
    RegexSpec("a.*", MatchField.MERCHANT),
    AnyOf((KeywordSpec("fuzzy", threshold=60), Not(RegexSpec("nope")), AllOf((RegexSpec("x"), KeywordSpec("y"))))),
))


def rule(spec=DEEP, category=None, **fields) -> RuleRecord:
    return RuleRecord(uuid4(), category, spec, **fields)


class TestRegistration(TestCase):
    def test_every_name_and_namespace_is_fixed_and_snake_case(self):
        for name in (*BUDGIE.nodes, *BUDGIE.values, *BUDGIE.enums):
            with self.subTest(name):
                self.assertRegex(name, r"^[a-z][a-z0-9_]*$")
        self.assertEqual(len(set(NAMESPACES.values())), len(NAMESPACES))        # no two types share a namespace
        self.assertEqual(set(NAMESPACES), {*BUDGIE.nodes, *BUDGIE.enums})

    def test_the_nine_stores_are_the_nine_node_types(self):
        self.assertEqual({"person", "account", "transaction", "category", "categorization", "rule", "group",
                          "membership", "goal"}, set(BUDGIE.nodes))

    def test_the_manifest_is_stable_and_round_trips(self):
        manifest = build_manifest(BUDGIE, 1)
        again = load_manifest(manifest_text(manifest))
        self.assertEqual(manifest_hash(manifest), manifest_hash(again))
        self.assertEqual(manifest_hash(manifest), manifest_hash(build_manifest(BUDGIE, 1)))

    def test_the_manifest_names_the_recursive_spec_union(self):
        text = manifest_text(build_manifest(BUDGIE, 1))
        for name in ("regex_spec", "keyword_spec", "all_of", "any_of", "not_spec"):
            self.assertIn(name, text)


class TestSpecsThroughTheCodec(TestCase):
    def test_a_deeply_nested_spec_round_trips(self):
        record = rule(DEEP)
        again = CODEC.decode("rule", str(record.id), CODEC.encode(record))
        self.assertEqual(record, again)
        self.assertEqual(DEEP, again.spec)

    def test_every_kind_of_spec_round_trips_alone(self):
        for spec in (RegexSpec("p"), KeywordSpec("k"), AllOf((RegexSpec("a"),)), AnyOf((KeywordSpec("b"),)),
                     Not(AnyOf((RegexSpec("c"), Not(KeywordSpec("d")))))):
            with self.subTest(spec):
                record = rule(spec)
                self.assertEqual(record, CODEC.decode("rule", str(record.id), CODEC.encode(record)))

    def test_limits_keep_their_exact_amounts_and_dates(self):
        limits = (AmountConstraint(Decimal("0.10"), Decimal("1234567.89"), Direction.EXPENSE),
                  DateConstraint(weekdays=frozenset({0, 4}), days_of_month=frozenset({1, 15}), start=date(2026, 1, 1)))
        record = rule(RegexSpec("x"), constraints=limits)
        again = CODEC.decode("rule", str(record.id), CODEC.encode(record))
        self.assertEqual(limits, again.constraints)

    def test_the_same_record_gives_the_same_text_every_time(self):
        record = rule(DEEP)
        self.assertEqual(CODEC.encode(record), CODEC.encode(dataclasses.replace(record)))

    def test_a_detached_rule_round_trips_with_no_category(self):
        record = rule(RegexSpec("x"), category=None)
        again = CODEC.decode("rule", str(record.id), CODEC.encode(record))
        self.assertIsNone(again.category_id)


class TestDerivedIds(TestCase):
    def test_a_membership_id_is_derived_from_its_pair(self):
        group, txn = uuid4(), uuid4()
        member = MembershipRecord(group, txn)
        self.assertEqual(member.id, membership_id(group, txn))
        self.assertEqual(member.id, MembershipRecord(group, txn).id)
        self.assertNotEqual(member.id, membership_id(txn, group))

    def test_a_categorization_id_is_derived_from_its_transaction(self):
        account = AccountRecord(uuid4(), "A", AccountType.CASH)
        state = LedgerState().with_accounts([account])
        txn = TransactionRecord(uuid4(), account.id, datetime(2026, 1, 1, tzinfo=timezone.utc), Decimal("-1"), "X")
        root = CategoryRecord(uuid4(), "Expense", CategoryLevel.One)
        state = state.with_transactions([txn]).with_categories([root])
        first = state.with_categorizations({txn.id: Categorization(root.id)})
        second = state.with_categorizations({txn.id: Categorization(root.id, confidence=50.0)})
        # The id is a function of the transaction alone: the content of the categorization does not enter it.
        self.assertEqual(BUDGIE.derive_id(first.categorizations[txn.id]), BUDGIE.derive_id(second.categorizations[txn.id]))
        self.assertEqual(first.graph.index.lookup(type(first.categorizations[txn.id]), "transaction_id", txn.id),
                         {BUDGIE.derive_id(first.categorizations[txn.id])})


class TestFixedKinds(TestCase):
    def root(self, name: str) -> CategoryRecord:
        return CategoryRecord(uuid4(), name, CategoryLevel.One)

    def test_the_four_kinds_are_the_category_types(self):
        self.assertEqual({type_.value for type_ in CategoryType}, set(KIND_NAMES))

    def test_a_root_must_be_one_of_the_four_kinds(self):
        with self.assertRaisesRegex(ValueError, "level-One category is one of"):
            LedgerState().with_categories([self.root("Hobbies")])

    def test_fewer_than_four_roots_is_fine(self):
        state = LedgerState().with_categories([self.root("Expense"), self.root("Income")])
        self.assertEqual(2, len(state.categories))

    def test_no_two_roots_share_a_kind(self):
        state = LedgerState().with_categories([self.root("Expense")])
        with self.assertRaises(ValueError):
            state.with_categories([self.root("Expense")])
        with self.assertRaises(ValueError):
            LedgerState().with_categories([self.root("Income"), self.root("Income")])

    def test_a_root_cannot_be_renamed_to_a_name_that_is_not_a_kind(self):
        root = self.root("Expense")
        state = LedgerState().with_categories([root])
        with self.assertRaises(ValueError):
            state.with_categories([dataclasses.replace(root, name="Spending")])

    def test_a_deeper_category_may_have_any_name(self):
        root = self.root("Expense")
        state = LedgerState().with_categories([root, CategoryRecord(uuid4(), "Hobbies", CategoryLevel.Two, root.id)])
        self.assertEqual(2, len(state.categories))

    def test_the_kind_is_matched_without_case_or_surrounding_spaces(self):
        for spelled in ("expense", "  EXPENSE ", "Expense"):
            self.assertEqual("Expense", canonical_kind(spelled))
        for other in ("", "Expenses", "Exp ense", "Food"):
            self.assertIsNone(canonical_kind(other))


class TestNodeApiRoots(TestCase):
    def test_adding_a_root_stores_the_canonical_name(self):
        change = LedgerState().ledger.categories.add("  income ")
        state = change(LedgerState())
        self.assertEqual(["Income"], [c.name for c in state.categories.values()])

    def test_a_root_that_is_not_a_kind_is_refused_with_a_clear_message(self):
        with self.assertRaisesRegex(ValueError, "Income, Savings, Expense, Transfer"):
            LedgerState().ledger.categories.add("Hobbies")

    def test_a_second_root_of_a_kind_is_refused(self):
        state = LedgerState().ledger.categories.add("Expense")(LedgerState())
        with self.assertRaisesRegex(ValueError, "already"):
            state.ledger.categories.add("expense")

    def test_a_child_may_be_named_freely(self):
        state = LedgerState().ledger.categories.add("Expense")(LedgerState())
        (root,) = state.categories.values()
        child = state.ledger.categories.add("Hobbies", root.id)(state)
        self.assertEqual(2, len(child.categories))


class TestDetachedRules(TestCase):
    def setUp(self) -> None:
        self.root = CategoryRecord(uuid4(), "Expense", CategoryLevel.One)
        self.food = CategoryRecord(uuid4(), "Food", CategoryLevel.Two, self.root.id)
        self.rule = rule(RegexSpec("x"), self.food.id)
        self.state = LedgerState().with_categories([self.root, self.food]).with_rules([self.rule])

    def test_deleting_the_category_detaches_the_rule_and_keeps_the_rest_of_it(self):
        after = self.state.without_categories([self.food.id])
        kept = after.rules[self.rule.id]
        self.assertIsNone(kept.category_id)
        self.assertEqual(dataclasses.replace(self.rule, category_id=None), kept)

    def test_a_rule_naming_no_category_at_all_is_allowed(self):
        loose = rule(RegexSpec("y"), None)
        self.assertIn(loose.id, self.state.with_rules([loose]).rules)

    def test_a_rule_naming_a_category_that_does_not_exist_is_refused(self):
        with self.assertRaisesRegex(ValueError, "^Rules reference unknown categories: "):
            self.state.with_rules([rule(RegexSpec("z"), uuid4())])

    def test_the_index_forgets_the_old_category(self):
        after = self.state.without_categories([self.food.id])
        self.assertEqual(set(), set(after.index.rules_for_category(self.food.id)))
        after.verify_index()
