"""What the streams card shows (``gui/logic/stream_card.py``): its options as filters, its periods, names and figure."""
from datetime import date, datetime
from decimal import Decimal
from unittest import TestCase
from uuid import uuid4

from budgie.analysis.aggregate import Period
from budgie.analysis.entries import CategoryView, build_entries
from budgie.gui.logic.dashboard_data import MAX_PERIODS
from budgie.gui.logic.stream_card import (
    FLOWS, MAX_STREAMS, MIN_PERIODS, PERIODS, axis_labels, build_figure, choose_period, empty_message, period_text,
    stream_name, title,
)
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord, CategoryType
from budgie.ledger.records.categorization import Categorization, CategorizationSource
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.state import LedgerState
from budgie.utils.timeutil import as_utc
from tests.analysis.test_measures import ACCOUNT, COFFEE, FOOD, GROCERIES, HOME, SALARY_CAT, TFSA, rows_of, txn

E, I, S = CategoryType.Expense, CategoryType.Income, CategoryType.Savings


class TestTheOptions(TestCase):
    def test_every_kind_of_money_is_an_option_and_expenses_come_first(self):
        self.assertEqual([E, I, S], [flow for flow, _ in FLOWS])
        self.assertEqual("Expenses over time", title(E))
        self.assertEqual("Income over time", title(I))
        self.assertEqual("Savings over time", title(S))

    def test_the_period_options_are_automatic_daily_weekly_and_monthly(self):
        self.assertEqual([None, Period.DAY, Period.WEEK, Period.MONTH], [value for value, _ in PERIODS])
        self.assertEqual(["Automatic periods", "Daily", "Weekly", "Monthly"], [label for _, label in PERIODS])

    def test_an_option_is_a_filter_on_the_entries_it_is_given(self):
        rows, view = rows_of((txn("-30", 1, 1), GROCERIES), (txn("1000", 1, 1), SALARY_CAT), (txn("-200", 1, 2), TFSA),
                             (txn("-5", 1, 2), HOME), (txn("900", 1, 2), SALARY_CAT))
        keys = {flow: {band.key for band in build_figure(rows, flow, Period.MONTH, view).bands} for flow, _ in FLOWS}
        self.assertEqual({("cat", FOOD.id), ("cat", HOME.id)}, keys[E])
        self.assertEqual({("cat", SALARY_CAT.id)}, keys[I])
        self.assertEqual({("cat", TFSA.id)}, keys[S])


class TestThePeriod(TestCase):
    def test_a_few_days_are_days_some_months_are_weeks_and_more_are_months(self):
        start = date(2026, 1, 1)
        self.assertEqual(Period.DAY, choose_period(start, date(2026, 1, 21)))          # 21 days
        self.assertEqual(Period.WEEK, choose_period(start, date(2026, 1, 22)))         # 22 days
        self.assertEqual(Period.WEEK, choose_period(start, date(2026, 5, 30)))         # 150 days
        self.assertEqual(Period.MONTH, choose_period(start, date(2026, 5, 31)))        # 151 days
        self.assertEqual(Period.DAY, choose_period(start, start))

    def test_automatic_takes_the_period_from_the_days_of_the_money_it_follows(self):
        rows, view = rows_of((txn("-1", 1, 1), HOME), (txn("-1", 10, 1), HOME), (txn("1", 1, 9), SALARY_CAT))
        self.assertEqual(Period.DAY, build_figure(rows, E, None, view).period)       # the expenses span ten days
        self.assertEqual(Period.MONTH, build_figure(rows, E, Period.MONTH, view).period)
        self.assertEqual(Period.WEEK, build_figure(rows, E, Period.WEEK, view).period)

    def test_words_for_a_period(self):
        self.assertEqual("Mar 02, 2026", period_text(date(2026, 3, 2), Period.DAY))
        self.assertEqual("Mar 02 – Mar 08, 2026", period_text(date(2026, 3, 2), Period.WEEK))
        self.assertEqual("March 2026", period_text(date(2026, 3, 1), Period.MONTH))


class TestTheFigure(TestCase):
    def test_a_figure_needs_two_periods_and_a_stream(self):
        rows, view = rows_of((txn("-1", 1, 1), HOME))
        figure = build_figure(rows, E, Period.MONTH, view)
        self.assertEqual(1, len(figure.starts))
        self.assertFalse(figure.drawable)
        rows, view = rows_of((txn("-1", 1, 1), HOME), (txn("-1", 1, 2), HOME))
        self.assertTrue(build_figure(rows, E, Period.MONTH, view).drawable)
        self.assertEqual(2, MIN_PERIODS)

    def test_nothing_of_the_kind_gives_an_empty_figure(self):
        rows, view = rows_of((txn("100"), SALARY_CAT))
        figure = build_figure(rows, E, None, view)
        self.assertEqual(((), ()), (figure.starts, figure.bands))
        self.assertFalse(figure.drawable)
        self.assertFalse(build_figure([], E, None, view).drawable)

    def test_a_band_carries_what_a_click_needs(self):
        rows, view = rows_of((txn("-10", 1, 1), GROCERIES), (txn("-5", 1, 2), COFFEE), (txn("-2", 1, 2), HOME))
        figure = build_figure(rows, E, Period.MONTH, view)
        food = figure.bands[0]
        self.assertEqual(("Food", ("cat", FOOD.id), (10.0, 5.0), 15.0, 2),
                         (food.label, food.key, food.amounts, food.size, food.count))
        self.assertEqual(frozenset({("cat", FOOD.id)}), food.filter_keys)
        self.assertEqual("Home", figure.bands[1].label)

    def test_names(self):
        _, view = rows_of((txn("-1"), HOME))
        self.assertEqual("Uncategorized", stream_name("uncat", view))
        self.assertEqual("Food", stream_name(("cat", FOOD.id), view))
        self.assertEqual("Expense (type-level)", stream_name(("type", "Expense"), view))
        self.assertEqual("Unknown", stream_name(("cat", uuid4()), view))


class TestTooManyStreams(TestCase):
    def world(self, count):
        expense = CategoryRecord(uuid4(), "Expense", CategoryLevel.One)
        cats = [CategoryRecord(uuid4(), f"C{i:02d}", CategoryLevel.Two, expense.id) for i in range(count)]
        txns = [TransactionRecord(uuid4(), ACCOUNT.id, as_utc(datetime(2026, m, 1)), Decimal(-(10 + i)), "X")
                for i, _ in enumerate(cats) for m in (1, 2)]
        state = LedgerState().with_categories([expense, *cats]).with_accounts([ACCOUNT]).with_transactions(txns)
        state = state.with_categorizations({t.id: Categorization(cats[i // 2].id, CategorizationSource.MANUAL)
                                            for i, t in enumerate(txns)})
        return build_entries(state), CategoryView(state), cats

    def test_the_smallest_fold_into_other_and_nothing_is_lost(self):
        rows, view, cats = self.world(12)
        figure = build_figure(rows, E, Period.MONTH, view)
        self.assertEqual(MAX_STREAMS, len(figure.bands))
        other = figure.bands[-1]
        self.assertEqual(("other", f"Other ({12 - (MAX_STREAMS - 1)})"), (other.key, other.label))
        # The largest stay, the smaller go to "Other"
        self.assertEqual([f"C{11 - i:02d}" for i in range(MAX_STREAMS - 1)], [b.label for b in figure.bands[:-1]])
        folded = {("cat", c.id) for c in cats[:12 - (MAX_STREAMS - 1)]}
        self.assertEqual(folded, set(other.filter_keys))
        self.assertAlmostEqual(sum(10 + i for i in range(12)) * 2, sum(b.size for b in figure.bands))
        self.assertEqual(2 * (12 - (MAX_STREAMS - 1)), other.count)
        self.assertEqual(2, len(other.amounts))

    def test_eight_streams_or_fewer_are_all_kept(self):
        rows, view, _ = self.world(MAX_STREAMS)
        figure = build_figure(rows, E, Period.MONTH, view)
        self.assertEqual(MAX_STREAMS, len(figure.bands))
        self.assertNotIn("other", [b.key for b in figure.bands])


class TestTheAxis(TestCase):
    def starts(self, count):
        return tuple(date(2025 + (i // 12), i % 12 + 1, 1) for i in range(count))

    def test_labels_are_evenly_spaced_and_start_with_the_first_period(self):
        labels = axis_labels(self.starts(13), Period.MONTH, 5)
        self.assertEqual([0, 3, 6, 9, 12], [i for i, _ in labels])
        self.assertEqual(["Jan 2025", "Jan 2026"], [labels[0][1], labels[-1][1]])

    def test_no_two_labels_are_closer_than_the_room_allows(self):
        for count in range(2, 70):
            for room in range(1, 14):
                indexes = [i for i, _ in axis_labels(self.starts(count), Period.MONTH, room)]
                self.assertLessEqual(len(indexes), room, (count, room))
                self.assertEqual(0, indexes[0])
                gaps = {b - a for a, b in zip(indexes, indexes[1:])}
                self.assertLessEqual(len(gaps), 1, (count, room))              # one step all along
                if gaps:
                    self.assertGreaterEqual(gaps.pop() * room, count, (count, room))

    def test_few_periods_are_all_labelled_and_none_twice(self):
        self.assertEqual([0, 1, 2], [i for i, _ in axis_labels(self.starts(3), Period.MONTH, 8)])
        self.assertEqual([0], [i for i, _ in axis_labels(self.starts(5), Period.WEEK, 1)])

    def test_days_and_weeks_are_labelled_by_day_and_nothing_gives_nothing(self):
        self.assertEqual("Jan 01", axis_labels(self.starts(2), Period.DAY, 3)[0][1])
        self.assertEqual([], axis_labels((), Period.DAY, 3))
        self.assertEqual([], axis_labels(self.starts(3), Period.DAY, 0))


class TestTheEmptyMessage(TestCase):
    def test_it_says_which_of_the_two_is_missing(self):
        rows, view = rows_of((txn("100"), SALARY_CAT))
        self.assertEqual("No expenses in the current filters", empty_message(build_figure(rows, E, None, view)))
        self.assertEqual("No income in the current filters", empty_message(build_figure([], I, None, view)))
        rows, view = rows_of((txn("-1", 1, 1), HOME))
        self.assertIn("Too short", empty_message(build_figure(rows, E, Period.MONTH, view)))


class TestOpeningACategory(TestCase):
    def setUp(self):
        self.rows, self.view = rows_of(
            (txn("-10", 3, 1), GROCERIES), (txn("-4", 9, 1), COFFEE), (txn("-6", 4, 2), COFFEE),
            (txn("-3", 5, 2), FOOD), (txn("-50", 6, 2), HOME), (txn("-7", 7, 3), None))

    def top(self):
        return {band.label: band for band in build_figure(self.rows, E, Period.MONTH, self.view).bands}

    def test_only_a_category_with_subcategories_can_be_opened_from_the_top(self):
        bands = self.top()
        self.assertTrue(bands["Food"].drillable)
        self.assertFalse(bands["Home"].drillable)
        self.assertFalse(bands["Uncategorized"].drillable)

    def test_an_opened_category_has_a_band_for_each_subcategory_and_one_for_what_is_filed_at_it(self):
        figure = build_figure(self.rows, E, Period.MONTH, self.view, FOOD.id)
        bands = {band.label: band for band in figure.bands}
        self.assertEqual({"Groceries", "Coffee", "Directly assigned"}, set(bands))
        self.assertFalse(any(band.drillable for band in figure.bands))                    # one level deeper only
        self.assertEqual(frozenset({("sub", COFFEE.id)}), bands["Coffee"].filter_keys)
        self.assertEqual(frozenset({("direct", FOOD.id)}), bands["Directly assigned"].filter_keys)
        self.assertEqual((10.0, 4.0), (bands["Groceries"].size, bands["Coffee"].size - 6.0))

    def test_the_tone_of_a_subcategory_is_its_place_among_its_siblings(self):
        bands = {band.label: band for band in build_figure(self.rows, E, Period.MONTH, self.view, FOOD.id).bands}
        siblings = [(FOOD, GROCERIES), (FOOD, COFFEE)]
        self.assertEqual({0, 1}, {bands["Groceries"].tone_index, bands["Coffee"].tone_index})
        self.assertEqual({2}, {bands["Groceries"].tone_count, bands["Coffee"].tone_count})
        self.assertEqual((0, 1), (bands["Directly assigned"].tone_index, bands["Directly assigned"].tone_count))
        self.assertEqual(2, len(siblings))

    def test_a_category_that_is_gone_or_has_nothing_of_this_kind_draws_nothing(self):
        self.assertFalse(build_figure(self.rows, E, Period.MONTH, self.view, uuid4()).bands)
        self.assertFalse(build_figure(self.rows, I, Period.MONTH, self.view, FOOD.id).bands)

    def test_the_period_follows_the_days_of_the_opened_category(self):
        # Food spans Jan 3 to Feb 5, 34 days: weeks. The whole ledger runs to March 7 (64 days): also weeks, so shorten it
        rows, view = rows_of((txn("-1", 1, 1), COFFEE), (txn("-1", 3, 1), COFFEE), (txn("-1", 1, 12), HOME))
        self.assertEqual(Period.MONTH, build_figure(rows, E, None, view).period)
        self.assertEqual(Period.DAY, build_figure(rows, E, None, view, FOOD.id).period)

    def test_names_inside_a_category(self):
        self.assertEqual("Coffee", stream_name(("sub", COFFEE.id, "Coffee"), self.view))
        self.assertEqual("Directly assigned", stream_name(("direct", FOOD.id), self.view))

    def test_the_title_and_the_empty_message_name_the_open_category(self):
        self.assertEqual("Expenses › Food over time", title(E, "Food"))
        self.assertEqual("Expenses over time", title(E))
        empty = build_figure(self.rows, I, Period.MONTH, self.view, FOOD.id)
        self.assertEqual("No transactions for Food in the current filters", empty_message(empty, "Food"))
        self.assertEqual("No income in the current filters", empty_message(empty))

    def test_daily_is_an_option_and_gives_a_period_for_each_day(self):
        figure = build_figure(self.rows, E, Period.DAY, self.view)
        self.assertEqual(Period.DAY, figure.period)
        # Jan 3 to Mar 7 is 64 days, and the figure keeps the most recent MAX_PERIODS of them
        self.assertEqual(MAX_PERIODS, len(figure.starts))
        self.assertEqual(date(2026, 3, 7), figure.starts[-1])
        self.assertEqual(date(2026, 1, 7), figure.starts[0])
        self.assertEqual(Period.DAY, build_figure(self.rows, E, Period.DAY, self.view, FOOD.id).period)


class TestSmoothingTheDays(TestCase):
    def setUp(self):
        self.rows, self.view = rows_of(
            *[(txn("-10", day, 1), GROCERIES) for day in (2, 9, 16, 23)],
            *[(txn("-4", day, 1), HOME) for day in (5, 12)], (txn("-30", 28, 1), COFFEE))

    def test_days_are_drawn_smoothed_and_weeks_and_months_as_they_are(self):
        from budgie.gui.logic.stream_card import SMOOTHING
        self.assertEqual({Period.DAY}, set(SMOOTHING))
        daily = build_figure(self.rows, E, Period.DAY, self.view)
        self.assertTrue(daily.smoothed)
        for band in daily.bands:
            self.assertEqual(len(band.amounts), len(band.shape))
            self.assertNotEqual(band.amounts, band.shape)
        for period in (Period.WEEK, Period.MONTH):
            figure = build_figure(self.rows, E, period, self.view)
            self.assertFalse(figure.smoothed)
            self.assertTrue(all(band.shape == () and band.drawn == band.amounts for band in figure.bands))

    def test_the_figures_stay_the_real_ones_and_only_the_shape_is_smoothed(self):
        daily = build_figure(self.rows, E, Period.DAY, self.view)
        food = next(band for band in daily.bands if band.label == "Food")
        self.assertEqual(70.0, food.size)                                       # 4 x 10 for groceries and 30 for coffee
        self.assertEqual({0.0, 10.0, 30.0}, set(food.amounts))                  # the days that had spending, and the rest
        self.assertGreater(min(food.shape), 0.0)                                # the shape has no empty day between
        self.assertAlmostEqual(70.0, sum(food.shape))                           # and it holds the same money
        self.assertLess(max(food.shape), 30.0)

    def test_the_folded_band_is_smoothed_from_the_streams_it_holds(self):
        import budgie.gui.logic.stream_card as module
        figure = build_figure(self.rows, E, Period.DAY, self.view)
        original = module.MAX_STREAMS
        module.MAX_STREAMS = 1                                                  # everything folds into "Other"
        try:
            folded = build_figure(self.rows, E, Period.DAY, self.view)
        finally:
            module.MAX_STREAMS = original
        [other] = folded.bands
        self.assertEqual("other", other.key)
        for got, want in zip(other.shape, [sum(column) for column in zip(*(b.drawn for b in figure.bands))]):
            self.assertAlmostEqual(want, got)
        self.assertAlmostEqual(sum(b.size for b in figure.bands), other.size)
