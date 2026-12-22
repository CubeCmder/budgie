"""The category tree behind the filter window: nodes, key expansion, summaries, and the row filter key."""
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest import TestCase
from uuid import uuid4

from immutables import Map

from budgie.ledger.records.categorization import Categorization
from budgie.gui.logic.category_filter import (
    all_leaf_keys, build_tree, expand_keys, selected_count, selection_summary,
)
from budgie.analysis.entries import CategoryView, build_entries
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.state import LedgerState

EXPENSE = CategoryRecord(uuid4(), "Expense", CategoryLevel.One)
INCOME = CategoryRecord(uuid4(), "Income", CategoryLevel.One)
FOOD = CategoryRecord(uuid4(), "Food", CategoryLevel.Two, EXPENSE.id)
GROCERIES = CategoryRecord(uuid4(), "Groceries", CategoryLevel.Three, FOOD.id)
CAFES = CategoryRecord(uuid4(), "Cafes", CategoryLevel.Three, FOOD.id)
TRAVEL = CategoryRecord(uuid4(), "Travel", CategoryLevel.Two, EXPENSE.id)          # no subcategories
SALARY = CategoryRecord(uuid4(), "Salary", CategoryLevel.Two, INCOME.id)
ALL = [EXPENSE, INCOME, FOOD, GROCERIES, CAFES, TRAVEL, SALARY]


def groups():
    return CategoryView(LedgerState().with_categories(ALL)).groups()


def node(roots, *labels):
    """Walk the tree by labels, e.g. node(roots, "Expense", "Food")."""
    current = next(r for r in roots if r.label == labels[0])
    for label in labels[1:]:
        current = next(c for c in current.children if c.label == label)
    return current


COUNTS = {"uncat": 4, ("sub", GROCERIES.id): 5, ("sub", CAFES.id): 2, ("cat", FOOD.id): 1,
          ("cat", TRAVEL.id): 3, ("cat", SALARY.id): 7}


class TestBuildTree(TestCase):
    def setUp(self) -> None:
        self.counts = dict(COUNTS)
        self.roots = build_tree(groups(), self.counts)

    def test_uncategorized_comes_first_then_the_types_in_order(self):
        self.assertEqual(["Uncategorized", "Income", "Expense"], [r.label for r in self.roots])

    def test_a_category_with_subcategories_is_a_container_of_them(self):
        food = node(self.roots, "Expense", "Food")
        self.assertIsNone(food.key)
        self.assertEqual(["Cafes", "Groceries", "Directly in Food"], [c.label for c in food.children])
        self.assertEqual(8, food.count)

    def test_a_category_without_subcategories_is_a_leaf(self):
        travel = node(self.roots, "Expense", "Travel")
        self.assertEqual((("cat", TRAVEL.id), 3, True), (travel.key, travel.count, travel.is_leaf))

    def test_the_own_bucket_only_exists_when_something_is_filed_there(self):
        counts = {k: v for k, v in self.counts.items() if k != ("cat", FOOD.id)}
        food = node(build_tree(groups(), counts), "Expense", "Food")
        self.assertEqual(["Cafes", "Groceries"], [c.label for c in food.children])

    def test_totals_add_up_through_the_levels(self):
        self.assertEqual(11, node(self.roots, "Expense").count)
        self.assertEqual(7, node(self.roots, "Income").count)

    def test_every_box_is_the_sum_of_its_leaves(self):
        def leaves(n):
            return [n] if n.is_leaf else [leaf for child in n.children for leaf in leaves(child)]
        for root in self.roots:
            self.assertEqual(root.count, sum(leaf.count for leaf in leaves(root)), root.label)

    def test_a_type_without_categories_or_transactions_is_left_out(self):
        self.assertNotIn("Savings", [r.label for r in self.roots])

    def test_transactions_filed_at_a_type_get_their_own_line(self):
        roots = build_tree(groups(), {**self.counts, ("type", "Expense"): 2})
        self.assertEqual(2, node(roots, "Expense", "Directly in Expense").count)

    def test_categories_outside_the_four_types_go_under_other(self):
        weird = CategoryRecord(uuid4(), "Hobbies", CategoryLevel.One)
        thing = CategoryRecord(uuid4(), "Models", CategoryLevel.Two, weird.id)
        # A ledger refuses a root that is not a type, so the view is given a stand-in that holds one.
        stand_in = SimpleNamespace(categories=Map({weird.id: weird, thing.id: thing}))
        roots = build_tree(CategoryView(stand_in).groups(), {("cat", thing.id): 1})
        self.assertEqual(["Uncategorized", "Other"], [r.label for r in roots])
        self.assertEqual("Models", roots[1].children[0].label)

    def test_leaf_keys_are_unique_and_complete(self):
        keys = all_leaf_keys(self.roots)
        self.assertEqual({"uncat", ("sub", GROCERIES.id), ("sub", CAFES.id), ("cat", FOOD.id), ("cat", TRAVEL.id),
                          ("cat", SALARY.id)}, set(keys))


class TestExpandKeys(TestCase):
    def setUp(self) -> None:
        self.roots = build_tree(groups(), COUNTS)

    def test_a_category_key_means_the_category_and_everything_below_it(self):
        self.assertEqual({("cat", FOOD.id), ("sub", GROCERIES.id), ("sub", CAFES.id)},
                         set(expand_keys({("cat", FOOD.id)}, self.roots)))

    def test_a_category_without_subcategories_stays_itself(self):
        self.assertEqual({("cat", TRAVEL.id)}, set(expand_keys({("cat", TRAVEL.id)}, self.roots)))

    def test_a_direct_key_is_only_the_bucket_of_the_category_itself(self):
        self.assertEqual({("cat", FOOD.id)}, set(expand_keys({("direct", FOOD.id)}, self.roots)))

    def test_a_subcategory_key_stays_itself(self):
        self.assertEqual({("sub", CAFES.id)}, set(expand_keys({("sub", CAFES.id)}, self.roots)))

    def test_uncategorized_and_type_keys_pass_through(self):
        self.assertEqual({"uncat", ("type", "Expense")}, set(expand_keys({"uncat", ("type", "Expense")}, self.roots)))

    def test_several_keys_are_combined(self):
        keys = expand_keys({("cat", FOOD.id), ("cat", TRAVEL.id), "uncat"}, self.roots)
        self.assertEqual(5, len(keys))


class TestSummary(TestCase):
    def setUp(self) -> None:
        self.roots = build_tree(groups(), COUNTS)
        self.everything = all_leaf_keys(self.roots)

    def test_everything_and_nothing(self):
        self.assertEqual("All categories", selection_summary(self.roots, self.everything))
        self.assertEqual("None selected", selection_summary(self.roots, frozenset()))

    def test_a_whole_category_is_named_by_itself(self):
        keys = expand_keys({("cat", FOOD.id)}, self.roots)
        self.assertEqual("Food", selection_summary(self.roots, keys))

    def test_a_whole_type_is_named_by_itself(self):
        self.assertEqual("Income", selection_summary(self.roots, node(self.roots, "Income").leaf_keys()))

    def test_part_of_a_category_names_the_subcategories_with_their_category(self):
        self.assertEqual("Food › Groceries", selection_summary(self.roots, frozenset({("sub", GROCERIES.id)})))

    def test_the_own_bucket_is_named_with_its_category(self):
        self.assertEqual("Food › Directly in Food", selection_summary(self.roots, frozenset({("cat", FOOD.id)})))

    def test_a_long_list_is_cut_and_counted(self):
        keys = frozenset({"uncat", ("cat", TRAVEL.id), ("cat", SALARY.id), ("sub", CAFES.id)})
        self.assertEqual("Uncategorized, Income, Food › Cafes +1 more", selection_summary(self.roots, keys))

    def test_selected_count_gives_buckets_and_transactions(self):
        keys = frozenset({"uncat", ("sub", GROCERIES.id)})
        self.assertEqual((2, 6, 9), selected_count(self.roots, keys))

    def test_unknown_keys_are_ignored(self):
        self.assertEqual((0, 6, 0), selected_count(self.roots, frozenset({("sub", uuid4())})))


class TestRowFilterKey(TestCase):
    def rows(self, *targets):
        account = AccountRecord(uuid4(), "Main", AccountType.CHECKING)
        state = LedgerState().with_accounts([account]).with_categories(ALL)
        for i, target in enumerate(targets):
            txn = TransactionRecord(uuid4(), account.id, datetime(2026, 1, i + 1, tzinfo=timezone.utc), Decimal("-5"), f"T{i}")
            state = state.with_transactions([txn])
            if target is not None:
                state = state.with_categorizations({txn.id: Categorization(target.id)})
        return {r.txn.description: r for r in build_entries(state)}

    def test_each_level_has_its_own_key_but_the_rollup_key_is_unchanged(self):
        rows = self.rows(None, EXPENSE, FOOD, GROCERIES)
        self.assertEqual(["uncat", ("type", "Expense"), ("cat", FOOD.id), ("sub", GROCERIES.id)],
                         [rows[f"T{i}"].filter_key for i in range(4)])
        self.assertEqual(("cat", FOOD.id), rows["T3"].category_key)            # the dashboard still rolls up
