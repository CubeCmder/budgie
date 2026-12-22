"""Entries: a transaction with its account, category and classification, and the category groups."""
import dataclasses
from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest import TestCase
from uuid import uuid4

from immutables import Map

from budgie.ledger.records.categorization import Categorization, CategorizationSource
from budgie.analysis.entries import REVIEW_BELOW, CategoryView, Precision, Status, build_entries
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord, CategoryType
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.state import LedgerState
from budgie.utils.timeutil import as_utc


def cat(name, level, parent=None):
    return CategoryRecord(uuid4(), name, level, parent.id if parent else None)


EXPENSE = cat("Expense", CategoryLevel.One)
INCOME = cat("Income", CategoryLevel.One)
FOOD = cat("Food", CategoryLevel.Two, EXPENSE)
HOME = cat("Home", CategoryLevel.Two, EXPENSE)
GROCERIES = cat("Groceries", CategoryLevel.Three, FOOD)
COFFEE = cat("Coffee", CategoryLevel.Three, FOOD)
EMPLOYMENT = cat("Employment", CategoryLevel.Two, INCOME)
ACCOUNT = AccountRecord(uuid4(), "Checking", AccountType.CHECKING)


def txn(description="X", amount="-1"):
    return TransactionRecord(uuid4(), ACCOUNT.id, as_utc(datetime(2026, 1, 5)), Decimal(amount), description)


def state_with(*pairs):
    """A ledger with the given ``(transaction, Categorization or None)`` pairs."""
    state = LedgerState().with_categories([EXPENSE, INCOME, FOOD, HOME, GROCERIES, COFFEE, EMPLOYMENT])
    state = state.with_accounts([ACCOUNT]).with_transactions([t for t, _ in pairs])
    return state.with_categorizations({t.id: c for t, c in pairs if c is not None})


class Dangling:
    """A stand-in for a state whose categorization points at no category.

    A ``LedgerState`` can no longer hold one (it refuses the write, and a delete takes the categorization with its
    category), so the fallback of ``build_entries`` for such a record is exercised on a copy of a real state that
    answers ``categorizations`` with the given mapping and everything else as the state does.
    """

    def __init__(self, state, categorizations):
        self._state = state
        self.categorizations = categorizations

    def __getattr__(self, name):
        return getattr(self._state, name)


def only_entry(target=None, source=CategorizationSource.MANUAL, confidence=100.0):
    t = txn()
    state = state_with((t, Categorization(target.id, source, confidence) if target else None))
    (entry,) = build_entries(state)
    return entry


class TestClassification(TestCase):
    def test_uncategorized(self):
        entry = only_entry()
        self.assertEqual((frozenset({Status.REVIEW}), "uncat"), (entry.statuses, entry.category_key))
        self.assertEqual((None, None), (entry.precision, entry.cat_type))
        self.assertTrue(entry.needs_review)
        self.assertFalse(entry.is_categorized)

    def test_manual_and_imported_are_the_same_protection_class(self):
        for source in (CategorizationSource.MANUAL, CategorizationSource.IMPORTED):
            with self.subTest(source):
                entry = only_entry(GROCERIES, source)
                self.assertEqual(frozenset({Status.MANUAL}), entry.statuses)
                self.assertFalse(entry.needs_review)

    def test_a_confident_automatic_match_is_auto(self):
        entry = only_entry(GROCERIES, CategorizationSource.AUTO_REGEX, 90.0)
        self.assertEqual(frozenset({Status.AUTO}), entry.statuses)

    def test_a_weak_automatic_match_needs_review_too(self):
        weak = only_entry(GROCERIES, CategorizationSource.AUTO_KEYWORD, REVIEW_BELOW - 0.1)
        edge = only_entry(GROCERIES, CategorizationSource.AUTO_KEYWORD, REVIEW_BELOW)
        self.assertEqual(frozenset({Status.AUTO, Status.REVIEW}), weak.statuses)
        self.assertEqual(frozenset({Status.AUTO}), edge.statuses)

    def test_the_level_of_the_target_is_its_precision_and_bucket(self):
        sub, category, kind = only_entry(GROCERIES), only_entry(FOOD), only_entry(EXPENSE)
        self.assertEqual((Precision.SUBCATEGORY, Precision.CATEGORY, Precision.TYPE),
                         (sub.precision, category.precision, kind.precision))
        self.assertEqual(("cat", FOOD.id), sub.category_key)        # a subcategory rolls up to its category
        self.assertEqual(("cat", FOOD.id), category.category_key)
        self.assertEqual(("type", "Expense"), kind.category_key)

    def test_paths_and_types(self):
        sub, category, kind = only_entry(GROCERIES), only_entry(FOOD), only_entry(EXPENSE)
        self.assertEqual(("Expense > Food > Groceries", "Expense > Food", "Expense"),
                         (sub.path_text, category.path_text, kind.path_text))
        self.assertEqual((CategoryType.Expense,) * 3, (sub.cat_type, category.cat_type, kind.cat_type))
        self.assertEqual(CategoryType.Income, only_entry(EMPLOYMENT).cat_type)

    def test_a_categorization_whose_category_is_gone_reads_as_uncategorized(self):
        t = txn()
        state = state_with((t, None))
        state = Dangling(state, {t.id: Categorization(uuid4())})
        (entry,) = build_entries(state)
        self.assertEqual(("uncat", None), (entry.category_key, entry.categorization))

    def test_the_row_knows_its_account_and_id(self):
        t = txn()
        (entry,) = build_entries(state_with((t, None)))
        self.assertEqual((t.id, ACCOUNT), (entry.id, entry.account))


class TestBuild(TestCase):
    def test_one_row_per_transaction(self):
        pairs = [(txn(f"T{i}"), None) for i in range(5)]
        rows = build_entries(state_with(*pairs))
        self.assertEqual({t.id for t, _ in pairs}, {r.id for r in rows})

    def test_an_empty_ledger_has_no_rows(self):
        self.assertEqual([], build_entries(LedgerState()))


class TestCategoryView(TestCase):
    def setUp(self):
        self.view = CategoryView(state_with())

    def test_paths(self):
        self.assertEqual(("Expense", "Food", "Coffee"), self.view.path(COFFEE.id))
        self.assertEqual(("Income",), self.view.path(INCOME.id))
        self.assertEqual((), self.view.path(uuid4()))

    def test_types(self):
        self.assertEqual(CategoryType.Expense, self.view.type_of(COFFEE.id))
        self.assertIsNone(self.view.type_of(uuid4()))

    def test_a_root_that_is_not_one_of_the_four_types_has_no_type(self):
        # A ledger refuses such a root, so the view's own fallback is exercised on a stand-in that holds one.
        odd = cat("Hobbies", CategoryLevel.One)
        view = CategoryView(SimpleNamespace(categories=Map({odd.id: odd})))
        self.assertIsNone(view.type_of(odd.id))
        with self.assertRaises(ValueError):
            LedgerState().with_categories([odd])

    def test_groups_are_ordered_by_type_then_name_with_sorted_subcategories(self):
        groups = self.view.groups()
        self.assertEqual(["Employment", "Food", "Home"], [g.name for g in groups])   # Income before Expense
        food = groups[1]
        self.assertEqual(["Coffee", "Groceries"], [name for _, name in food.subs])
        self.assertEqual((CategoryType.Income, CategoryType.Expense), (groups[0].cat_type, food.cat_type))
        self.assertEqual((), groups[2].subs)

    def test_the_type_decides_the_order_before_the_name(self):
        zebra = cat("Zebra Income", CategoryLevel.Two, INCOME)
        alpha = cat("Alpha Expense", CategoryLevel.Two, EXPENSE)
        state = state_with().with_categories([zebra, alpha])
        names = [g.name for g in CategoryView(state).groups()]
        self.assertLess(names.index("Zebra Income"), names.index("Alpha Expense"))   # Income comes first whatever the names

    def test_only_level_two_categories_are_groups(self):
        ids = {g.id for g in self.view.groups()}
        self.assertEqual({FOOD.id, HOME.id, EMPLOYMENT.id}, ids)


class TestSharedEntries(TestCase):
    def test_the_same_state_is_worked_out_once_and_every_caller_gets_its_own_list(self):
        from unittest import mock
        state = state_with((txn(), None))
        with mock.patch("budgie.analysis.entries._make_entries", wraps=__import__("budgie.analysis.entries", fromlist=["x"])._make_entries) as make:
            first, second = build_entries(state), build_entries(state)
        self.assertEqual(1, make.call_count)
        self.assertIsNot(first, second)
        self.assertIs(first[0], second[0])
        first.clear()                                  # a caller may change its list
        self.assertEqual(1, len(build_entries(state)))

    def test_a_changed_state_gets_new_entries(self):
        before = state_with((txn(), None))
        t = txn()
        after = before.with_transactions([t])
        self.assertEqual(1, len(build_entries(before)))
        self.assertEqual(2, len(build_entries(after)))
        self.assertEqual(1, len(build_entries(before)))


class TestAccountLabel(TestCase):
    def test_an_entry_carries_the_label_that_tells_its_account_from_one_of_the_same_name(self):
        from budgie.ledger.records.person import PersonRecord
        ana, ben = PersonRecord(uuid4(), "Ana", "#1D9E75"), PersonRecord(uuid4(), "Ben", "#378ADD")
        mine = AccountRecord(uuid4(), "Chequing", AccountType.CHECKING, owner_id=ana.id)
        theirs = AccountRecord(uuid4(), "Chequing", AccountType.CHECKING, owner_id=ben.id)
        other = AccountRecord(uuid4(), "Visa", AccountType.CREDIT_CARD, owner_id=ana.id)
        txns = [dataclasses.replace(txn(), account_id=a.id) for a in (mine, theirs, other)]
        state = LedgerState().with_persons([ana, ben]).with_accounts([mine, theirs, other]).with_transactions(txns)
        labels = {e.account.id: e.account_label for e in build_entries(state)}
        self.assertEqual({mine.id: "Chequing (Ana)", theirs.id: "Chequing (Ben)", other.id: "Visa"}, labels)
