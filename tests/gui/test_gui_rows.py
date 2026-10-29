"""What the pages show: rows, their classification and the category groups."""
import dataclasses
from datetime import datetime
from decimal import Decimal
from unittest import TestCase
from uuid import uuid4

from budgie.ledger.records.categorization import Categorization, CategorizationSource
from budgie.gui.logic.rows import REVIEW_BELOW, CategoryView, build_rows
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


def only_row(target=None, source=CategorizationSource.MANUAL, confidence=100.0):
    t = txn()
    state = state_with((t, Categorization(target.id, source, confidence) if target else None))
    (row,) = build_rows(state)
    return row


class TestClassification(TestCase):
    def test_uncategorized(self):
        row = only_row()
        self.assertEqual(({"review"}, "REVIEW", "uncat", "Uncategorized"),
                         (row.status_classes, row.badge[1], row.category_key, row.pill_text))
        self.assertEqual(("badge-review", None, None), (row.badge[0], row.precision, row.cat_type))
        self.assertTrue(row.needs_review)
        self.assertFalse(row.is_categorized)

    def test_manual_and_imported_are_the_same_protection_class(self):
        for source in (CategorizationSource.MANUAL, CategorizationSource.IMPORTED):
            with self.subTest(source):
                row = only_row(GROCERIES, source)
                self.assertEqual(({"manual"}, "MANUAL", "badge-manual"), (row.status_classes, row.badge[1], row.badge[0]))
                self.assertFalse(row.needs_review)

    def test_a_confident_automatic_match_is_auto(self):
        row = only_row(GROCERIES, CategorizationSource.AUTO_REGEX, 90.0)
        self.assertEqual(({"auto"}, "AUTO", "badge-auto"), (row.status_classes, row.badge[1], row.badge[0]))

    def test_a_weak_automatic_match_needs_review_too(self):
        weak = only_row(GROCERIES, CategorizationSource.AUTO_KEYWORD, REVIEW_BELOW - 0.1)
        edge = only_row(GROCERIES, CategorizationSource.AUTO_KEYWORD, REVIEW_BELOW)
        self.assertEqual({"auto", "review"}, weak.status_classes)
        self.assertEqual({"auto"}, edge.status_classes)

    def test_the_level_of_the_target_is_its_precision_and_bucket(self):
        sub, category, kind = only_row(GROCERIES), only_row(FOOD), only_row(EXPENSE)
        self.assertEqual(("subcategory", "category", "type"), (sub.precision, category.precision, kind.precision))
        self.assertEqual(("cat", FOOD.id), sub.category_key)        # a subcategory rolls up to its category
        self.assertEqual(("cat", FOOD.id), category.category_key)
        self.assertEqual(("type", "Expense"), kind.category_key)

    def test_paths_and_the_pill(self):
        sub, category, kind = only_row(GROCERIES), only_row(FOOD), only_row(EXPENSE)
        self.assertEqual(("Expense > Food > Groceries", "Expense > Food", "Expense"),
                         (sub.path_text, category.path_text, kind.path_text))
        # The pill drops the type, which the bubble shows; a type-level row has only the type to show.
        self.assertEqual(("Food › Groceries", "Food", "Expense"), (sub.pill_text, category.pill_text, kind.pill_text))
        self.assertEqual((CategoryType.Expense,) * 3, (sub.cat_type, category.cat_type, kind.cat_type))
        self.assertEqual(CategoryType.Income, only_row(EMPLOYMENT).cat_type)

    def test_a_categorization_whose_category_is_gone_reads_as_uncategorized(self):
        t = txn()
        state = state_with((t, None))
        state = dataclasses.replace(state, categorizations=state.categorizations.set(t.id, Categorization(uuid4())))
        (row,) = build_rows(state)
        self.assertEqual(("uncat", None), (row.category_key, row.categorization))

    def test_the_row_knows_its_account_and_id(self):
        t = txn()
        (row,) = build_rows(state_with((t, None)))
        self.assertEqual((t.id, ACCOUNT), (row.id, row.account))


class TestBuild(TestCase):
    def test_one_row_per_transaction(self):
        pairs = [(txn(f"T{i}"), None) for i in range(5)]
        rows = build_rows(state_with(*pairs))
        self.assertEqual({t.id for t, _ in pairs}, {r.id for r in rows})

    def test_an_empty_ledger_has_no_rows(self):
        self.assertEqual([], build_rows(LedgerState()))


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
        odd = cat("Hobbies", CategoryLevel.One)
        view = CategoryView(LedgerState().with_categories([odd]))
        self.assertIsNone(view.type_of(odd.id))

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
