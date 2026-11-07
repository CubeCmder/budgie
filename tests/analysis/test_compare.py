"""This span against the one before it: the deltas and the biggest movers."""
from datetime import date, datetime
from decimal import Decimal
from unittest import TestCase
from uuid import uuid4

from budgie.analysis.compare import Delta, compare, movers, rose_and_fell, within
from budgie.analysis.entries import CategoryView, build_entries
from budgie.analysis.aggregate import Period
from budgie.analysis.measures import SliceKind
from budgie.analysis.span import Span
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord, CategoryType
from budgie.ledger.records.categorization import Categorization, CategorizationSource
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.state import LedgerState
from budgie.utils.timeutil import as_utc


def cat(name, level, parent=None):
    return CategoryRecord(uuid4(), name, level, parent.id if parent else None)


EXPENSE, INCOME, SAVINGS = (cat(n, CategoryLevel.One) for n in ("Expense", "Income", "Savings"))
FOOD = cat("Food", CategoryLevel.Two, EXPENSE)
HOME = cat("Home", CategoryLevel.Two, EXPENSE)
FUN = cat("Fun", CategoryLevel.Two, EXPENSE)
PAY = cat("Employment", CategoryLevel.Two, INCOME)
TFSA = cat("TFSA", CategoryLevel.Two, SAVINGS)
ACCOUNT = AccountRecord(uuid4(), "Main", AccountType.CHECKING)
MARCH = Span.of(Period.MONTH, date(2026, 3, 15))
AFTER_MARCH = date(2026, 4, 10)


def line(amount, month, day, target=None):
    """A ``(transaction, target)`` pair on a day of 2026."""
    return (TransactionRecord(uuid4(), ACCOUNT.id, as_utc(datetime(2026, month, day)), Decimal(amount), "X"), target)


def entries_of(*pairs):
    state = LedgerState().with_categories([EXPENSE, INCOME, SAVINGS, FOOD, HOME, FUN, PAY, TFSA])
    state = state.with_accounts([ACCOUNT]).with_transactions([t for t, _ in pairs])
    state = state.with_categorizations(
        {t.id: Categorization(c.id, CategorizationSource.MANUAL) for t, c in pairs if c is not None})
    return build_entries(state), CategoryView(state)


class TestDelta(TestCase):
    def test_the_difference_is_now_less_before(self):
        self.assertEqual(Delta(Decimal(120), Decimal(100)).difference, Decimal(20))
        self.assertEqual(Delta(Decimal(80), Decimal(100)).difference, Decimal(-20))

    def test_the_ratio_is_the_share_of_what_was_before(self):
        self.assertEqual(Delta(Decimal(120), Decimal(100)).ratio, Decimal("0.2"))
        self.assertEqual(Delta(Decimal(50), Decimal(100)).ratio, Decimal("-0.5"))

    def test_there_is_no_ratio_against_nothing(self):
        self.assertIsNone(Delta(Decimal(50), Decimal(0)).ratio)


class TestWithin(TestCase):
    def test_both_ends_of_the_span_are_in(self):
        entries, _ = entries_of(line(-1, 2, 28), line(-2, 3, 1), line(-3, 3, 31), line(-4, 4, 1))
        self.assertEqual(sorted(e.txn.amount for e in within(entries, MARCH)), [Decimal(-3), Decimal(-2)])


class TestCompare(TestCase):
    def test_a_finished_month_is_set_against_the_whole_month_before(self):
        entries, _ = entries_of(
            line(-100, 3, 5, FOOD), line(-50, 3, 20, HOME), line(2000, 3, 1, PAY),
            line(-80, 2, 5, FOOD), line(-20, 2, 27, HOME), line(1900, 2, 1, PAY))
        result = compare(entries, MARCH, AFTER_MARCH)
        self.assertEqual(result.expenses, Delta(Decimal(150), Decimal(100)))
        self.assertEqual(result.income, Delta(Decimal(2000), Decimal(1900)))
        self.assertEqual(result.before, Span.of(Period.MONTH, date(2026, 2, 1)))
        self.assertEqual(result.counted, MARCH)

    def test_a_month_in_progress_is_set_against_the_same_days_of_the_month_before(self):
        entries, _ = entries_of(
            line(-100, 3, 5, FOOD), line(-999, 3, 20, FOOD),         # the 20th is not over on the 12th
            line(-80, 2, 5, FOOD), line(-500, 2, 20, FOOD))          # the 20th of February is not like the 12th
        result = compare(entries, MARCH, date(2026, 3, 12))
        self.assertEqual(result.expenses, Delta(Decimal(100), Decimal(80)))
        self.assertEqual(result.counted, Span(date(2026, 3, 1), date(2026, 3, 12)))
        self.assertEqual(result.before, Span(date(2026, 2, 1), date(2026, 2, 12)))
        self.assertEqual(result.span, MARCH)

    def test_nothing_is_compared_before_the_span_starts(self):
        entries, _ = entries_of(line(-100, 3, 5, FOOD))
        self.assertIsNone(compare(entries, MARCH, date(2026, 2, 28)))

    def test_a_refund_lowers_the_expenses(self):
        entries, _ = entries_of(line(-100, 3, 5, FOOD), line(30, 3, 9, FOOD))
        self.assertEqual(compare(entries, MARCH, AFTER_MARCH).expenses.now, Decimal(70))

    def test_expenses_never_fall_below_zero(self):
        entries, _ = entries_of(line(30, 3, 9, FOOD))
        self.assertEqual(compare(entries, MARCH, AFTER_MARCH).expenses.now, Decimal(0))

    def test_a_negative_line_lowers_the_income_and_it_never_falls_below_zero(self):
        entries, _ = entries_of(line(1000, 3, 1, PAY), line(-100, 3, 2, PAY))
        self.assertEqual(compare(entries, MARCH, AFTER_MARCH).income.now, Decimal(900))
        entries, _ = entries_of(line(-30, 3, 2, PAY))
        self.assertEqual(compare(entries, MARCH, AFTER_MARCH).income.now, Decimal(0))

    def test_savings_count_the_money_that_moved_either_way(self):
        entries, _ = entries_of(line(-200, 3, 5, TFSA), line(50, 3, 9, TFSA))
        self.assertEqual(compare(entries, MARCH, AFTER_MARCH).savings.now, Decimal(250))

    def test_net_is_income_less_expenses_for_both_spans(self):
        entries, _ = entries_of(line(1000, 3, 1, PAY), line(-400, 3, 5, FOOD), line(900, 2, 1, PAY), line(-100, 2, 5, FOOD))
        net = compare(entries, MARCH, AFTER_MARCH).net
        self.assertEqual((net.now, net.before), (Decimal(600), Decimal(800)))

    def test_an_unfiled_expense_counts_by_its_sign(self):
        entries, _ = entries_of(line(-60, 3, 5), line(-40, 2, 5))
        self.assertEqual(compare(entries, MARCH, AFTER_MARCH).expenses, Delta(Decimal(60), Decimal(40)))

    def test_a_free_range_is_set_against_the_range_of_the_same_length_before(self):
        entries, _ = entries_of(line(-10, 3, 3, FOOD), line(-7, 3, 12, FOOD))
        week = Span(date(2026, 3, 10), date(2026, 3, 16))
        result = compare(entries, week, AFTER_MARCH)
        self.assertEqual((result.before.first, result.before.last), (date(2026, 3, 3), date(2026, 3, 9)))
        self.assertEqual(result.expenses, Delta(Decimal(7), Decimal(10)))


class TestMovers(TestCase):
    def setUp(self):
        self.entries, self.view = entries_of(
            line(-300, 3, 5, FOOD), line(-100, 2, 5, FOOD),         # +205 with the 5 below
            line(-50, 3, 6, HOME), line(-250, 2, 6, HOME),          # -200
            line(-40, 3, 7, FUN),                                   # new: +40
            line(-60, 2, 8, TFSA), line(-5, 3, 9, FOOD))

    def movers(self, n=10, as_of=AFTER_MARCH):
        return movers(self.entries, MARCH, as_of, CategoryType.Expense, self.view, n)

    def test_the_largest_change_comes_first_whichever_way_it_went(self):
        found = self.movers()
        self.assertEqual([m.name for m in found], ["Food", "Home", "Fun"])
        self.assertEqual([m.delta.difference for m in found], [Decimal(205), Decimal(-200), Decimal(40)])

    def test_a_category_in_only_one_span_has_zero_in_the_other(self):
        fun = next(m for m in self.movers() if m.name == "Fun")
        self.assertEqual(fun.delta, Delta(Decimal(40), Decimal(0)))
        entries, view = entries_of(line(-70, 2, 6, HOME))
        only_before = movers(entries, MARCH, AFTER_MARCH, CategoryType.Expense, view, 10)
        self.assertEqual([(m.name, m.delta) for m in only_before], [("Home", Delta(Decimal(0), Decimal(70)))])

    def test_a_category_that_did_not_change_is_left_out(self):
        entries, view = entries_of(line(-70, 3, 6, HOME), line(-70, 2, 6, HOME))
        self.assertEqual(movers(entries, MARCH, AFTER_MARCH, CategoryType.Expense, view, 10), [])

    def test_only_the_first_n_are_returned(self):
        self.assertEqual([m.name for m in self.movers(n=2)], ["Food", "Home"])

    def test_equal_changes_go_by_name(self):
        # Six categories, so that the order the entries come in cannot be the order of the names by chance
        names = ["Fruit", "Bills", "Shoes", "Alpha", "Toys", "Games"]
        cats = [cat(name, CategoryLevel.Two, EXPENSE) for name in names]
        state = LedgerState().with_categories([EXPENSE, *cats]).with_accounts([ACCOUNT])
        pairs = [line(-10, 3, 6 + i, c) for i, c in enumerate(cats)]
        state = state.with_transactions([t for t, _ in pairs]).with_categorizations(
            {t.id: Categorization(c.id, CategorizationSource.MANUAL) for t, c in pairs})
        found = movers(build_entries(state), MARCH, AFTER_MARCH, CategoryType.Expense, CategoryView(state), 10)
        self.assertEqual([m.name for m in found], sorted(names))

    def test_a_mover_carries_the_scope_to_show_its_entries(self):
        food = next(m for m in self.movers() if m.name == "Food")
        self.assertEqual(food.kind, SliceKind.CATEGORY)
        self.assertEqual({e.txn.amount for e in food.scope.select(self.entries)} - {Decimal(-5)},
                         {Decimal(-300), Decimal(-100)})

    def test_only_the_days_that_are_over_count(self):
        found = {m.name: m.delta for m in self.movers(as_of=date(2026, 3, 6))}
        self.assertEqual(found["Food"], Delta(Decimal(300), Decimal(100)))       # the 5th is over, the 9th is not
        self.assertNotIn("Fun", found)                                           # the 7th is not over

    def test_there_are_no_movers_before_the_span_starts(self):
        self.assertEqual(self.movers(as_of=date(2026, 2, 1)), [])


class TestRoseAndFell(TestCase):
    """Food +205 (305 against 100), Home -200 (50 against 250), Fun +40 (new)."""

    def setUp(self):
        self.entries, self.view = entries_of(
            line(-300, 3, 5, FOOD), line(-100, 2, 5, FOOD), line(-5, 3, 9, FOOD),
            line(-50, 3, 6, HOME), line(-250, 2, 6, HOME),
            line(-40, 3, 7, FUN),
            line(-70, 2, 8, TFSA))

    def lists(self, n=10, flow=CategoryType.Expense, as_of=AFTER_MARCH):
        rose, fell = rose_and_fell(self.entries, MARCH, as_of, flow, self.view, n)
        return [m.name for m in rose], [m.name for m in fell]

    def test_the_rises_and_the_falls_are_two_lists_each_with_the_largest_first(self):
        self.assertEqual((["Food", "Fun"], ["Home"]), self.lists())

    def test_each_list_has_the_most_n_and_the_n_of_one_does_not_cut_the_other(self):
        self.assertEqual((["Food"], ["Home"]), self.lists(n=1))

    def test_each_list_is_cut_to_n_whichever_way_it_went(self):
        entries, view = entries_of(line(-250, 2, 5, HOME), line(-50, 3, 5, HOME), line(-100, 2, 6, FOOD),
                                   line(-60, 3, 6, FOOD), line(-90, 2, 7, FUN), line(-85, 3, 7, FUN))
        rose, fell = rose_and_fell(entries, MARCH, AFTER_MARCH, CategoryType.Expense, view, 2)
        self.assertEqual(([], ["Home", "Food"]), ([m.name for m in rose], [m.name for m in fell]))
        entries, view = entries_of(line(-10, 2, 5, HOME), line(-90, 3, 5, HOME), line(-10, 2, 6, FOOD),
                                   line(-60, 3, 6, FOOD), line(-10, 2, 7, FUN), line(-35, 3, 7, FUN))
        rose, fell = rose_and_fell(entries, MARCH, AFTER_MARCH, CategoryType.Expense, view, 2)
        self.assertEqual((["Home", "Food"], []), ([m.name for m in rose], [m.name for m in fell]))

    def test_a_large_rise_does_not_crowd_out_the_falls(self):
        # Food rose by 205, more than Home fell by (200): the one largest change of all is Food, yet the fall is listed
        once = movers(self.entries, MARCH, AFTER_MARCH, CategoryType.Expense, self.view, 1)
        self.assertEqual(["Food"], [m.name for m in once])
        self.assertEqual((["Food"], ["Home"]), self.lists(n=1))

    def test_a_category_that_did_not_change_is_in_neither(self):
        entries, view = entries_of(line(-70, 3, 6, HOME), line(-70, 2, 6, HOME))
        self.assertEqual(([], []), rose_and_fell(entries, MARCH, AFTER_MARCH, CategoryType.Expense, view, 10))

    def test_nothing_before_the_span_has_begun(self):
        self.assertEqual(([], []), self.lists(as_of=date(2026, 2, 10)))

    def test_it_agrees_with_movers_about_each_change(self):
        rose, fell = rose_and_fell(self.entries, MARCH, AFTER_MARCH, CategoryType.Expense, self.view, 10)
        both = movers(self.entries, MARCH, AFTER_MARCH, CategoryType.Expense, self.view, 10)
        self.assertEqual(sorted(both, key=lambda m: m.name), sorted(rose + fell, key=lambda m: m.name))
