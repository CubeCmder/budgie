"""What the dashboard plots: labels, the periods and wedges that stay readable, and the filter keys of a wedge."""
from datetime import date
from unittest import TestCase
from uuid import uuid4

from budgie.analysis.entries import build_entries
from budgie.gui.logic.dashboard_data import (
    MAX_PERIODS, SliceData, drilled_slices, fold_small, period_label, periodize, root_slices, top_expense_categories,
)
from budgie.ledger.records.categories import CategoryLevel, CategoryType
from budgie.ledger.records.categorization import Categorization
from budgie.ledger.state import LedgerState
from tests.analysis.test_measures import (
    ACCOUNT, COFFEE, EXPENSE, FOOD, GROCERIES, HOME, SALARY_CAT, TFSA, cat, rows_of, txn,
)


class TestPeriods(TestCase):
    def test_labels(self):
        self.assertEqual("Jan 2026", period_label(date(2026, 1, 1), "monthly"))
        self.assertEqual("Jan 14", period_label(date(2026, 1, 14), "daily"))

    def test_income_expenses_and_savings_are_floats_with_labels(self):
        rows, _ = rows_of((txn("1000", 5, 1), SALARY_CAT), (txn("-30", 6, 1), GROCERIES), (txn("-20", 7, 1), COFFEE),
                          (txn("-100", 9, 1), TFSA), (txn("-40", 3, 2), GROCERIES))
        self.assertEqual([("Jan 2026", (1000.0, 50.0, 100.0)), ("Feb 2026", (0.0, 40.0, 0.0))], periodize(rows, "monthly"))

    def test_weeks_are_labelled_by_their_monday(self):
        rows, _ = rows_of((txn("-10", 12, 1), GROCERIES), (txn("-5", 18, 1), GROCERIES), (txn("-1", 19, 1), GROCERIES))
        self.assertEqual([("Jan 12", (0.0, 15.0, 0.0)), ("Jan 19", (0.0, 1.0, 0.0))], periodize(rows, "weekly"))

    def test_only_the_most_recent_periods_are_kept(self):
        rows, _ = rows_of(*[(txn("-1", 1 + i % 28, 1 + i // 28 % 12), GROCERIES) for i in range(0, 28 * 12)])
        daily = periodize(rows, "daily")
        self.assertEqual(MAX_PERIODS, len(daily))
        self.assertEqual("Dec 28", daily[-1][0])

    def test_transfers_leave_a_period_of_zeros(self):
        transfer = cat("Transfer", CategoryLevel.One)
        state = LedgerState().with_categories([transfer]).with_accounts([ACCOUNT])
        t = txn("-10")
        state = state.with_transactions([t]).with_categorizations({t.id: Categorization(transfer.id)})
        self.assertEqual([("Jan 2026", (0.0, 0.0, 0.0))], periodize(build_entries(state), "monthly"))

    def test_no_rows_no_periods(self):
        self.assertEqual([], periodize([], "monthly"))


class TestRanking(TestCase):
    def test_subcategories_roll_up_to_their_category_largest_first(self):
        rows, view = rows_of((txn("-30"), GROCERIES), (txn("-20"), COFFEE), (txn("-100"), HOME), (txn("-5"), None),
                             (txn("500"), SALARY_CAT))
        self.assertEqual([("Home", 100.0), ("Food", 50.0), ("Uncategorized", 5.0)], top_expense_categories(rows, 5, view))

    def test_n_limits_the_list(self):
        rows, view = rows_of((txn("-30"), GROCERIES), (txn("-100"), HOME), (txn("-5"), None))
        self.assertEqual(["Home"], [name for name, _ in top_expense_categories(rows, 1, view)])

    def test_a_type_level_assignment_is_labelled_so(self):
        rows, view = rows_of((txn("-7"), EXPENSE))
        self.assertEqual([("Expense (type-level)", 7.0)], top_expense_categories(rows, 5, view))

    def test_a_positive_row_in_an_expense_category_adds_to_its_magnitude(self):
        rows, view = rows_of((txn("-30"), GROCERIES), (txn("10"), GROCERIES))
        # Both rows are Expense-typed (their category's type) and magnitudes add: the ranking shows spend, not net.
        self.assertEqual([("Food", 40.0)], top_expense_categories(rows, 5, view))


class TestPie(TestCase):
    def test_root_slices_group_by_category_and_mark_the_drillable(self):
        rows, view = rows_of((txn("-30"), GROCERIES), (txn("-20"), COFFEE), (txn("-100"), HOME), (txn("-5"), None),
                             (txn("500"), SALARY_CAT))
        slices = {s.label: s for s in root_slices(rows, CategoryType.Expense, view)}
        self.assertEqual({"Food", "Home", "Uncategorized"}, set(slices))
        self.assertEqual((50.0, 2, True), (slices["Food"].value, slices["Food"].count, slices["Food"].drillable))
        self.assertFalse(slices["Home"].drillable)            # no subcategories to open
        self.assertFalse(slices["Uncategorized"].drillable)
        self.assertEqual(frozenset({("cat", FOOD.id)}), slices["Food"].filter_keys)
        self.assertEqual(frozenset({"uncat"}), slices["Uncategorized"].filter_keys)

    def test_only_the_chosen_type_is_broken_down(self):
        rows, view = rows_of((txn("-30"), GROCERIES), (txn("500"), SALARY_CAT))
        self.assertEqual(["Employment"], [s.label for s in root_slices(rows, CategoryType.Income, view)])

    def test_a_category_that_nets_to_zero_is_not_a_slice(self):
        rows, view = rows_of((txn("-30"), GROCERIES), (txn("30"), GROCERIES))
        self.assertEqual([], root_slices(rows, CategoryType.Expense, view))

    def test_type_level_rows_are_their_own_slice(self):
        rows, view = rows_of((txn("-9"), EXPENSE))
        (only,) = root_slices(rows, CategoryType.Expense, view)
        self.assertEqual(("Expense (type-level)", frozenset({("type", "Expense")})), (only.label, only.filter_keys))

    def test_drilled_slices_per_subcategory_with_tone_positions(self):
        rows, view = rows_of((txn("-30"), GROCERIES), (txn("-20"), COFFEE), (txn("-10"), FOOD), (txn("-99"), HOME))
        slices = {s.label: s for s in drilled_slices(rows, CategoryType.Expense, FOOD.id, view)}
        self.assertEqual({"Groceries", "Coffee", "Directly assigned"}, set(slices))
        self.assertEqual((0, 1, 2), (slices["Coffee"].tone_index, slices["Groceries"].tone_index, slices["Coffee"].tone_count))
        self.assertEqual(10.0, slices["Directly assigned"].value)
        # a click on a wedge shows that wedge, not the whole category
        self.assertEqual(frozenset({("sub", COFFEE.id)}), slices["Coffee"].filter_keys)
        self.assertEqual(frozenset({("sub", GROCERIES.id)}), slices["Groceries"].filter_keys)
        self.assertEqual(frozenset({("direct", FOOD.id)}), slices["Directly assigned"].filter_keys)

    def test_drilling_into_an_unknown_category_gives_nothing(self):
        rows, view = rows_of((txn("-30"), GROCERIES))
        self.assertEqual([], drilled_slices(rows, CategoryType.Expense, uuid4(), view))

    def test_folding_keeps_the_largest_and_adds_up_the_rest(self):
        slices = [SliceData(("cat", i), f"C{i}", float(i), i, False, frozenset({("cat", i)})) for i in range(1, 11)]
        folded = fold_small(slices, 4)
        self.assertEqual(["C10", "C9", "C8", "Other (7)"], [s.label for s in folded])
        other = folded[-1]
        self.assertEqual((sum(range(1, 8)), sum(range(1, 8)), "other"), (other.value, other.count, other.key))
        self.assertEqual(frozenset(("cat", i) for i in range(1, 8)), other.filter_keys)

    def test_nothing_is_folded_up_to_the_limit(self):
        slices = [SliceData(i, f"C{i}", float(i), 1, False, frozenset()) for i in range(3)]
        self.assertEqual([2.0, 1.0, 0.0], [s.value for s in fold_small(slices, 3)])
