"""The numbers behind the dashboard."""
from datetime import date, datetime
from decimal import Decimal
from unittest import TestCase
from uuid import uuid4

from budgie.ledger.records.categorization import Categorization, CategorizationSource
from budgie.gui.logic.dashboard_data import (
    MAX_PERIODS, SliceData, categorized_share, drilled_slices, flow_bucket, flow_totals, fold_small, health,
    next_period, period_key, period_label, periodize, root_slices, top_expense_categories,
)
from budgie.analysis.entries import CategoryView, build_entries
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord, CategoryType
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.state import LedgerState
from budgie.utils.timeutil import as_utc


def cat(name, level, parent=None):
    return CategoryRecord(uuid4(), name, level, parent.id if parent else None)


EXPENSE, INCOME, SAVINGS = (cat(n, CategoryLevel.One) for n in ("Expense", "Income", "Savings"))
FOOD = cat("Food", CategoryLevel.Two, EXPENSE)
HOME = cat("Home", CategoryLevel.Two, EXPENSE)
GROCERIES = cat("Groceries", CategoryLevel.Three, FOOD)
COFFEE = cat("Coffee", CategoryLevel.Three, FOOD)
SALARY_CAT = cat("Employment", CategoryLevel.Two, INCOME)
TFSA = cat("TFSA", CategoryLevel.Two, SAVINGS)
ACCOUNT = AccountRecord(uuid4(), "Main", AccountType.CHECKING)
CATEGORIES = [EXPENSE, INCOME, SAVINGS, FOOD, HOME, GROCERIES, COFFEE, SALARY_CAT, TFSA]


def txn(amount, day=1, month=1, description="X"):
    return TransactionRecord(uuid4(), ACCOUNT.id, as_utc(datetime(2026, month, day)), Decimal(amount), description)


def rows_of(*pairs):
    """Rows for ``(transaction, target category or None[, source])`` triples."""
    state = LedgerState().with_categories(CATEGORIES).with_accounts([ACCOUNT])
    state = state.with_transactions([p[0] for p in pairs])
    assignments = {p[0].id: Categorization(p[1].id, p[2] if len(p) > 2 else CategorizationSource.MANUAL)
                   for p in pairs if p[1] is not None}
    state = state.with_categorizations(assignments)
    return build_entries(state), CategoryView(state)


class TestFlow(TestCase):
    def test_a_categorized_row_uses_the_type_of_its_category(self):
        rows, _ = rows_of((txn("-5"), GROCERIES), (txn("100"), SALARY_CAT), (txn("-50"), TFSA))
        self.assertEqual({CategoryType.Expense, CategoryType.Income, CategoryType.Savings}, {flow_bucket(r) for r in rows})

    def test_an_uncategorized_row_follows_the_sign_of_the_amount(self):
        rows, _ = rows_of((txn("-5"), None), (txn("5"), None), (txn("0"), None))
        by_amount = {r.txn.amount: flow_bucket(r) for r in rows}
        self.assertEqual(CategoryType.Expense, by_amount[Decimal("-5")])
        self.assertEqual(CategoryType.Income, by_amount[Decimal("5")])
        self.assertEqual(CategoryType.Income, by_amount[Decimal("0")])   # zero or more is income

    def test_totals_and_net_leave_savings_and_transfers_out(self):
        rows, _ = rows_of((txn("1000"), SALARY_CAT), (txn("-300"), GROCERIES), (txn("-200"), TFSA), (txn("-20"), None))
        totals = flow_totals(rows)
        self.assertEqual(1000.0, totals.sums[CategoryType.Income])
        self.assertEqual(-320.0, totals.sums[CategoryType.Expense])
        self.assertEqual(-200.0, totals.sums[CategoryType.Savings])
        self.assertEqual((1, 2, 1, 0), tuple(totals.counts[t] for t in (CategoryType.Income, CategoryType.Expense, CategoryType.Savings, CategoryType.Transfer)))
        self.assertEqual(680.0, totals.net)

    def test_empty(self):
        totals = flow_totals([])
        self.assertEqual((0.0, 0), (totals.net, sum(totals.counts.values())))


class TestPeriods(TestCase):
    def test_period_starts(self):
        wed = as_utc(datetime(2026, 1, 14))   # a Wednesday
        self.assertEqual(date(2026, 1, 14), period_key(wed, "daily"))
        self.assertEqual(date(2026, 1, 12), period_key(wed, "weekly"))   # Monday
        self.assertEqual(date(2026, 1, 1), period_key(wed, "monthly"))

    def test_the_next_period(self):
        self.assertEqual(date(2026, 1, 15), next_period(date(2026, 1, 14), "daily"))
        self.assertEqual(date(2026, 1, 19), next_period(date(2026, 1, 12), "weekly"))
        self.assertEqual(date(2026, 2, 1), next_period(date(2026, 1, 1), "monthly"))
        self.assertEqual(date(2027, 1, 1), next_period(date(2026, 12, 1), "monthly"))   # across the year

    def test_labels(self):
        self.assertEqual("Jan 2026", period_label(date(2026, 1, 1), "monthly"))
        self.assertEqual("Jan 14", period_label(date(2026, 1, 14), "daily"))

    def test_income_expenses_and_savings_are_magnitudes_per_period(self):
        rows, _ = rows_of((txn("1000", 5, 1), SALARY_CAT), (txn("-30", 6, 1), GROCERIES), (txn("-20", 7, 1), COFFEE),
                          (txn("-100", 9, 1), TFSA), (txn("-40", 3, 2), GROCERIES))
        self.assertEqual([("Jan 2026", (1000.0, 50.0, 100.0)), ("Feb 2026", (0.0, 40.0, 0.0))], periodize(rows, "monthly"))

    def test_empty_periods_between_are_zeros(self):
        rows, _ = rows_of((txn("-10", 1, 1), GROCERIES), (txn("-10", 1, 4), GROCERIES))
        periods = periodize(rows, "monthly")
        self.assertEqual(["Jan 2026", "Feb 2026", "Mar 2026", "Apr 2026"], [label for label, _ in periods])
        self.assertEqual((0.0, 0.0, 0.0), periods[1][1])

    def test_weeks_start_on_monday(self):
        rows, _ = rows_of((txn("-10", 12, 1), GROCERIES), (txn("-5", 18, 1), GROCERIES), (txn("-1", 19, 1), GROCERIES))
        self.assertEqual([("Jan 12", (0.0, 15.0, 0.0)), ("Jan 19", (0.0, 1.0, 0.0))], periodize(rows, "weekly"))

    def test_only_the_most_recent_periods_are_kept(self):
        rows, _ = rows_of(*[(txn("-1", 1 + i % 28, 1 + i // 28 % 12), GROCERIES) for i in range(0, 28 * 12)])
        daily = periodize(rows, "daily")
        self.assertEqual(MAX_PERIODS, len(periodize(rows, "daily")))
        self.assertEqual("Dec 28", daily[-1][0])

    def test_transfers_are_not_plotted(self):
        transfer = cat("Transfer", CategoryLevel.One)
        state = LedgerState().with_categories([transfer]).with_accounts([ACCOUNT])
        t = txn("-10")
        state = state.with_transactions([t]).with_categorizations({t.id: Categorization(transfer.id)})
        self.assertEqual([("Jan 2026", (0.0, 0.0, 0.0))], periodize(build_entries(state), "monthly"))

    def test_no_rows_no_periods(self):
        self.assertEqual([], periodize([], "monthly"))


class TestRanking(TestCase):
    def test_subcategories_roll_up_to_their_category_largest_first(self):
        rows, _ = rows_of((txn("-30"), GROCERIES), (txn("-20"), COFFEE), (txn("-100"), HOME), (txn("-5"), None),
                          (txn("500"), SALARY_CAT))
        self.assertEqual([("Home", 100.0), ("Food", 50.0), ("Uncategorized", 5.0)], top_expense_categories(rows, 5))

    def test_n_limits_the_list(self):
        rows, _ = rows_of((txn("-30"), GROCERIES), (txn("-100"), HOME), (txn("-5"), None))
        self.assertEqual(["Home"], [name for name, _ in top_expense_categories(rows, 1)])

    def test_a_type_level_assignment_is_labelled_so(self):
        rows, _ = rows_of((txn("-7"), EXPENSE))
        self.assertEqual([("Expense (type-level)", 7.0)], top_expense_categories(rows, 5))

    def test_a_positive_row_in_an_expense_category_adds_to_its_magnitude(self):
        rows, _ = rows_of((txn("-30"), GROCERIES), (txn("10"), GROCERIES))
        # Both rows are Expense-typed (their category's type) and magnitudes add: the ranking shows spend, not net.
        self.assertEqual([("Food", 40.0)], top_expense_categories(rows, 5))


class TestHealth(TestCase):
    def test_counts_by_source_class_and_common_unmatched(self):
        rows, _ = rows_of(
            (txn("-1", description="A"), GROCERIES, CategorizationSource.AUTO_REGEX),
            (txn("-1", description="B"), GROCERIES, CategorizationSource.AUTO_KEYWORD),
            (txn("-1", description="B2"), GROCERIES, CategorizationSource.AUTO_KEYWORD),
            (txn("-1", description="C"), GROCERIES, CategorizationSource.MANUAL),
            (txn("-1", description="D"), GROCERIES, CategorizationSource.IMPORTED),
            (txn("-1", description="MYSTERY "), None), (txn("-1", description="MYSTERY"), None),
            (txn("-1", description="OTHER"), None),
        )
        result = health(rows)
        self.assertEqual({"auto": 3, "manual": 2, "uncat": 3}, result.counts)
        self.assertEqual([("MYSTERY", 2), ("OTHER", 1)], result.unmatched)   # trimmed, commonest first

    def test_the_unmatched_list_is_limited(self):
        rows, _ = rows_of(*[(txn("-1", description=f"D{i}"), None) for i in range(10)])
        self.assertEqual(4, len(health(rows).unmatched))
        self.assertEqual(2, len(health(rows, top=2).unmatched))

    def test_categorized_share(self):
        rows, _ = rows_of((txn("-1"), GROCERIES), (txn("-1"), None), (txn("-1"), None), (txn("-1"), GROCERIES))
        self.assertEqual((4, 50.0), categorized_share(rows))
        self.assertEqual((0, 0.0), categorized_share([]))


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
        self.assertTrue(all(s.filter_keys == frozenset({("cat", FOOD.id)}) for s in slices.values()))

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
