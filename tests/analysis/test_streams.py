"""The categories of one bucket, period by period (``analysis/streams.py``)."""
from datetime import date
from decimal import Decimal
from unittest import TestCase

from budgie.analysis.aggregate import Period
from budgie.analysis.measures import breakdown
from budgie.analysis.streams import category_streams
from budgie.ledger.records.categories import CategoryType
from tests.analysis.test_measures import COFFEE, FOOD, GROCERIES, HOME, SALARY_CAT, TFSA, rows_of, txn


def amounts_of(streams, key):
    return next(s.amounts for s in streams.streams if s.key == key)


class TestPeriods(TestCase):
    def test_the_periods_run_from_the_first_entry_to_the_last_with_no_gap(self):
        rows, _ = rows_of((txn("-10", 5, 1), GROCERIES), (txn("-20", 3, 4), GROCERIES))
        result = category_streams(rows, CategoryType.Expense, Period.MONTH)
        self.assertEqual((date(2026, 1, 1), date(2026, 2, 1), date(2026, 3, 1), date(2026, 4, 1)), result.starts)
        self.assertEqual((Decimal(10), Decimal(0), Decimal(0), Decimal(20)), amounts_of(result, ("cat", FOOD.id)))

    def test_a_week_starts_on_monday(self):
        rows, _ = rows_of((txn("-1", 7, 1), HOME), (txn("-1", 14, 1), HOME))      # Wednesday the 7th, the 14th
        result = category_streams(rows, CategoryType.Expense, Period.WEEK)
        self.assertEqual((date(2026, 1, 5), date(2026, 1, 12)), result.starts)

    def test_no_entry_of_the_bucket_means_no_periods(self):
        rows, _ = rows_of((txn("100"), SALARY_CAT))
        result = category_streams(rows, CategoryType.Expense, Period.MONTH)
        self.assertEqual(((), ()), (result.starts, result.streams))
        self.assertEqual(((), ()), (category_streams([], CategoryType.Expense, Period.DAY).starts,) * 2)


class TestOneBucketOnly(TestCase):
    def setUp(self):
        self.rows, _ = rows_of(
            (txn("-30", 1, 1), GROCERIES), (txn("1000", 1, 1), SALARY_CAT), (txn("-200", 1, 1), TFSA),
            (txn("-12", 2, 1), None))

    def test_each_option_keeps_only_its_own_type(self):
        expense = category_streams(self.rows, CategoryType.Expense, Period.MONTH)
        income = category_streams(self.rows, CategoryType.Income, Period.MONTH)
        savings = category_streams(self.rows, CategoryType.Savings, Period.MONTH)
        self.assertEqual({("cat", FOOD.id), "uncat"}, {s.key for s in expense.streams})
        self.assertEqual({("cat", SALARY_CAT.id)}, {s.key for s in income.streams})
        self.assertEqual({("cat", TFSA.id)}, {s.key for s in savings.streams})

    def test_a_subcategory_counts_toward_its_category(self):
        rows, _ = rows_of((txn("-10"), GROCERIES), (txn("-5"), COFFEE), (txn("-1"), FOOD))
        result = category_streams(rows, CategoryType.Expense, Period.MONTH)
        self.assertEqual([("cat", FOOD.id)], [s.key for s in result.streams])
        self.assertEqual((Decimal(16),), result.streams[0].amounts)


class TestTheFiguresAgreeWithTheBreakdown(TestCase):
    def test_a_stream_adds_up_to_its_slice(self):
        rows, view = rows_of(
            (txn("-30", 3, 1), GROCERIES), (txn("-45", 9, 2), COFFEE), (txn("10", 20, 2), GROCERIES),    # a refund
            (txn("-100", 11, 3), HOME), (txn("-7", 12, 3), None))
        result = category_streams(rows, CategoryType.Expense, Period.MONTH)
        for piece in breakdown(rows, CategoryType.Expense, view):
            mine = next(s for s in result.streams if s.key == piece.key)
            self.assertEqual(piece.total, mine.total)
        # The refund lowers its month and never takes it below zero
        self.assertEqual((Decimal(30), Decimal(35), Decimal(0)), amounts_of(result, ("cat", FOOD.id)))

    def test_money_is_exact(self):
        rows, _ = rows_of(*[(txn("-0.10"), HOME) for _ in range(3)])
        self.assertEqual((Decimal("0.30"),), category_streams(rows, CategoryType.Expense, Period.MONTH).streams[0].amounts)


class TestTheOrder(TestCase):
    def test_largest_first(self):
        rows, _ = rows_of((txn("-5"), HOME), (txn("-9"), GROCERIES), (txn("-5"), None))
        keys = [s.key for s in category_streams(rows, CategoryType.Expense, Period.MONTH).streams]
        self.assertEqual(("cat", FOOD.id), keys[0])
        self.assertEqual({("cat", HOME.id), "uncat"}, set(keys[1:]))        # the tie is in no set order (hash order)

    def test_a_category_that_was_refunded_in_full_has_no_stream(self):
        rows, _ = rows_of((txn("-10", 1, 1), HOME), (txn("10", 2, 1), HOME), (txn("-4", 3, 1), GROCERIES))
        keys = [s.key for s in category_streams(rows, CategoryType.Expense, Period.MONTH).streams]
        self.assertEqual([("cat", FOOD.id)], keys)

    def test_every_stream_has_an_amount_for_every_period(self):
        rows, _ = rows_of((txn("-1", 1, 1), HOME), (txn("-1", 1, 5), GROCERIES))
        result = category_streams(rows, CategoryType.Expense, Period.MONTH)
        self.assertEqual({len(result.starts)}, {len(s.amounts) for s in result.streams})


class TestOpeningACategory(TestCase):
    def setUp(self):
        self.rows, self.view = rows_of(
            (txn("-10", 3, 1), GROCERIES), (txn("-4", 9, 1), COFFEE), (txn("-6", 4, 2), COFFEE),
            (txn("-3", 5, 2), FOOD), (txn("-50", 6, 2), HOME), (txn("-7", 7, 3), None))

    def test_the_streams_are_the_subcategories_and_what_is_filed_at_the_category(self):
        result = category_streams(self.rows, CategoryType.Expense, Period.MONTH, FOOD.id)
        self.assertEqual({("sub", GROCERIES.id, "Groceries"), ("sub", COFFEE.id, "Coffee"), ("direct", FOOD.id)},
                         {s.key for s in result.streams})
        self.assertEqual((Decimal(10), Decimal(0)), amounts_of(result, ("sub", GROCERIES.id, "Groceries"))[:2])
        self.assertEqual((Decimal(4), Decimal(6)), amounts_of(result, ("sub", COFFEE.id, "Coffee"))[:2])
        self.assertEqual((Decimal(0), Decimal(3)), amounts_of(result, ("direct", FOOD.id))[:2])

    def test_the_periods_are_those_of_the_category_alone(self):
        result = category_streams(self.rows, CategoryType.Expense, Period.MONTH, FOOD.id)
        self.assertEqual((date(2026, 1, 1), date(2026, 2, 1)), result.starts)          # not March: that is Home and none

    def test_every_stream_adds_up_to_its_slice_of_the_drill(self):
        from budgie.analysis.measures import drill
        result = category_streams(self.rows, CategoryType.Expense, Period.MONTH, FOOD.id)
        for piece in drill(self.rows, CategoryType.Expense, FOOD.id, self.view):
            mine = next(s for s in result.streams if s.key == piece.key)
            self.assertEqual(piece.total, mine.total)

    def test_a_category_with_nothing_in_it_has_no_stream(self):
        result = category_streams(self.rows, CategoryType.Expense, Period.MONTH, HOME.id)
        self.assertEqual(("direct", HOME.id), result.streams[0].key)               # filed at the category itself
        result = category_streams(self.rows, CategoryType.Income, Period.MONTH, FOOD.id)
        self.assertEqual(((), ()), (result.starts, result.streams))
