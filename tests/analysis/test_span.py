"""A span: a closed range of days that knows the one before it, and how many calendar units it covers."""
from datetime import date
from decimal import Decimal
from unittest import TestCase

from budgie.analysis.aggregate import Period
from budgie.analysis.scope import DateRange
from budgie.analysis.span import Span


def d(month, day, year=2026):
    return date(year, month, day)


class TestPeriodUnits(TestCase):
    def test_a_quarter_starts_in_january_april_july_or_october(self):
        starts = {m: Period.QUARTER.start(d(m, 17)) for m in range(1, 13)}
        self.assertEqual([d(1, 1)] * 3 + [d(4, 1)] * 3 + [d(7, 1)] * 3 + [d(10, 1)] * 3, [starts[m] for m in range(1, 13)])

    def test_a_year_starts_on_the_first_of_january(self):
        self.assertEqual(d(1, 1), Period.YEAR.start(d(9, 30)))

    def test_the_following_quarter_and_year(self):
        self.assertEqual(d(4, 1), Period.QUARTER.following(d(1, 1)))
        self.assertEqual(d(1, 1, 2027), Period.QUARTER.following(d(10, 1)))        # across the year
        self.assertEqual(d(1, 1, 2027), Period.YEAR.following(d(1, 1)))

    def test_a_month_still_follows_across_the_year(self):
        self.assertEqual(d(1, 1, 2027), Period.MONTH.following(d(12, 1)))


class TestWholeUnits(TestCase):
    def test_a_unit_span_runs_from_the_start_to_the_day_before_the_next(self):
        self.assertEqual((d(2, 1), d(2, 28)), (Span.of(Period.MONTH, d(2, 14)).first, Span.of(Period.MONTH, d(2, 14)).last))
        self.assertEqual(d(2, 29, 2028), Span.of(Period.MONTH, d(2, 3, 2028)).last)    # a leap year
        self.assertEqual((d(1, 1), d(12, 31)), (Span.of(Period.YEAR, d(6, 6)).first, Span.of(Period.YEAR, d(6, 6)).last))

    def test_a_unit_that_does_not_fit_the_days_is_refused(self):
        with self.assertRaises(ValueError):
            Span(d(3, 2), d(3, 31), Period.MONTH)
        with self.assertRaises(ValueError):
            Span(d(3, 1), d(3, 30), Period.MONTH)

    def test_a_span_cannot_end_before_it_starts(self):
        with self.assertRaises(ValueError):
            Span(d(3, 2), d(3, 1))
        with self.assertRaises(ValueError):
            Span.between(d(3, 2), d(3, 1))

    def test_days_count_both_ends(self):
        self.assertEqual(1, Span(d(3, 1), d(3, 1)).days)
        self.assertEqual(31, Span.of(Period.MONTH, d(3, 9)).days)

    def test_contains_includes_both_ends(self):
        span = Span(d(3, 1), d(3, 10))
        self.assertEqual([False, True, True, False], [span.contains(x) for x in (d(2, 28), d(3, 1), d(3, 10), d(3, 11))])


class TestRecognisingAUnit(TestCase):
    def test_the_days_of_a_whole_month_are_a_month(self):
        self.assertIs(Period.MONTH, Span.between(d(3, 1), d(3, 31)).unit)

    def test_the_days_of_a_whole_quarter_year_and_week_are_those_units(self):
        self.assertIs(Period.QUARTER, Span.between(d(1, 1), d(3, 31)).unit)
        self.assertIs(Period.YEAR, Span.between(d(1, 1), d(12, 31)).unit)
        self.assertIs(Period.WEEK, Span.between(d(1, 12), d(1, 18)).unit)        # Monday to Sunday

    def test_a_range_that_is_no_whole_unit_is_free(self):
        self.assertIsNone(Span.between(d(3, 2), d(3, 31)).unit)
        self.assertIsNone(Span.between(d(1, 13), d(1, 19)).unit)                 # seven days, but Tuesday to Monday
        self.assertIsNone(Span.between(d(3, 1), d(3, 1)).unit)                   # a day is no recognised unit

    def test_a_range_of_two_months_is_free(self):
        self.assertIsNone(Span.between(d(1, 1), d(2, 28)).unit)


class TestThePreviousSpan(TestCase):
    def test_the_month_before_is_the_whole_month_before(self):
        before = Span.of(Period.MONTH, d(3, 15)).previous()
        self.assertEqual((d(2, 1), d(2, 28), Period.MONTH), (before.first, before.last, before.unit))

    def test_the_month_before_march_in_a_leap_year_has_29_days(self):
        self.assertEqual(29, Span.of(Period.MONTH, d(3, 1, 2028)).previous().days)

    def test_the_quarter_and_the_year_before(self):
        quarter = Span.of(Period.QUARTER, d(1, 20)).previous()
        self.assertEqual((d(10, 1, 2025), d(12, 31, 2025)), (quarter.first, quarter.last))
        year = Span.of(Period.YEAR, d(5, 5)).previous()
        self.assertEqual((d(1, 1, 2025), d(12, 31, 2025)), (year.first, year.last))

    def test_a_free_range_steps_back_by_its_own_length(self):
        before = Span(d(3, 11), d(3, 20)).previous()
        self.assertEqual((d(3, 1), d(3, 10)), (before.first, before.last))
        self.assertIsNone(before.unit)

    def test_a_free_range_steps_back_across_a_year_end(self):
        before = Span(d(1, 3), d(1, 7)).previous()
        self.assertEqual((d(12, 29, 2025), d(1, 2, 2026)), (before.first, before.last))

    def test_the_following_span_mirrors_the_previous(self):
        month = Span.of(Period.MONTH, d(12, 5))
        self.assertEqual(Span.of(Period.MONTH, d(1, 5, 2027)), month.following())
        free = Span(d(3, 1), d(3, 10))
        self.assertEqual((d(3, 11), d(3, 20)), (free.following().first, free.following().last))

    def test_stepping_forward_then_back_comes_home(self):
        for span in (Span.of(Period.MONTH, d(3, 9)), Span(d(3, 2), d(3, 19)), Span.of(Period.YEAR, d(8, 8))):
            with self.subTest(span):
                self.assertEqual(span, span.following().previous())

    def test_a_free_range_that_lands_on_a_whole_month_is_one(self):
        # 30 days back from 1 May is exactly April
        self.assertIs(Period.MONTH, Span(d(5, 1), d(5, 30)).previous().unit)


class TestTheSameTimeLastYear(TestCase):
    def test_a_month_goes_to_the_same_month(self):
        last_year = Span.of(Period.MONTH, d(3, 9)).same_time_last_year()
        self.assertEqual((d(3, 1, 2025), d(3, 31, 2025), Period.MONTH), (last_year.first, last_year.last, last_year.unit))

    def test_a_free_range_keeps_its_days(self):
        last_year = Span(d(3, 5), d(3, 20)).same_time_last_year()
        self.assertEqual((d(3, 5, 2025), d(3, 20, 2025)), (last_year.first, last_year.last))

    def test_the_29th_of_february_becomes_the_28th(self):
        last_year = Span(d(2, 1, 2028), d(2, 29, 2028)).same_time_last_year()
        self.assertEqual((d(2, 1, 2027), d(2, 28, 2027), Period.MONTH), (last_year.first, last_year.last, last_year.unit))


class TestWhatIsOver(TestCase):
    month = Span.of(Period.MONTH, d(3, 9))

    def test_elapsed_days_count_the_day_itself(self):
        self.assertEqual(12, self.month.elapsed_days(d(3, 12)))
        self.assertEqual(1, self.month.elapsed_days(d(3, 1)))

    def test_nothing_is_over_before_the_span_and_all_of_it_after(self):
        self.assertEqual(0, self.month.elapsed_days(d(2, 28)))
        self.assertEqual(31, self.month.elapsed_days(d(4, 20)))
        self.assertEqual(31, self.month.elapsed_days(d(3, 31)))

    def test_cut_ends_on_the_day(self):
        cut = self.month.cut(d(3, 12))
        self.assertEqual((d(3, 1), d(3, 12), None), (cut.first, cut.last, cut.unit))

    def test_a_span_that_is_over_is_not_cut_and_one_that_has_not_begun_is_nothing(self):
        self.assertIs(self.month, self.month.cut(d(5, 1)))
        self.assertIsNone(self.month.cut(d(2, 28)))

    def test_the_part_of_the_previous_month_that_matches(self):
        like = self.month.previous_like(d(3, 12))
        self.assertEqual((d(2, 1), d(2, 12)), (like.first, like.last))

    def test_the_match_is_never_longer_than_the_previous_span(self):
        like = self.month.previous_like(d(3, 30))             # 30 days of March, but February has 28
        self.assertEqual((d(2, 1), d(2, 28)), (like.first, like.last))

    def test_a_short_span_that_is_over_matches_the_whole_previous_one_though_it_is_longer(self):
        february = Span.of(Period.MONTH, d(2, 10))                # 28 days; January has 31
        for as_of in (d(2, 28), d(3, 5)):
            with self.subTest(as_of=as_of):
                self.assertEqual(february.previous(), february.previous_like(as_of))
        like = february.previous_like(d(2, 20))                   # a span that is not over is cut to match
        self.assertEqual((d(1, 1), d(1, 20)), (like.first, like.last))

    def test_a_span_that_is_over_matches_the_whole_previous_one(self):
        self.assertEqual(self.month.previous(), self.month.previous_like(d(6, 1)))

    def test_a_span_that_has_not_begun_has_no_match(self):
        self.assertIsNone(self.month.previous_like(d(2, 10)))

    def test_a_free_range_matches_the_start_of_the_range_before(self):
        free = Span(d(3, 11), d(3, 20))
        like = free.previous_like(d(3, 14))                   # 4 days over
        self.assertEqual((d(3, 1), d(3, 4)), (like.first, like.last))


class TestUnitsCovered(TestCase):
    def test_whole_units_count_one_each(self):
        self.assertEqual(Decimal(3), Span.of(Period.QUARTER, d(2, 2)).units(Period.MONTH))
        self.assertEqual(Decimal(1), Span.of(Period.MONTH, d(2, 2)).units(Period.MONTH))
        self.assertEqual(Decimal(1), Span.of(Period.YEAR, d(2, 2)).units(Period.YEAR))

    def test_months_of_different_length_still_count_one_each(self):
        self.assertEqual(Decimal(2), Span(d(1, 1), d(2, 28)).units(Period.MONTH))

    def test_a_part_of_a_month_counts_its_share_of_days(self):
        self.assertEqual(Decimal(12) / Decimal(30), Span(d(4, 1), d(4, 12)).units(Period.MONTH))

    def test_a_range_over_a_month_end_adds_the_two_shares(self):
        self.assertEqual(Decimal(16) / Decimal(31) + Decimal(15) / Decimal(28), Span(d(1, 16), d(2, 15)).units(Period.MONTH))

    def test_a_week_in_a_month_unit_is_a_share_of_it(self):
        self.assertEqual(Decimal(7) / Decimal(31), Span(d(3, 2), d(3, 8)).units(Period.MONTH))

    def test_a_year_counted_in_weeks_and_days(self):
        self.assertEqual(Decimal(365), Span.of(Period.YEAR, d(6, 6)).units(Period.DAY))
        self.assertEqual(Decimal(1), Span.of(Period.WEEK, d(6, 6)).units(Period.WEEK))

    def test_a_year_counted_in_months_is_twelve(self):
        self.assertEqual(Decimal(12), Span.of(Period.YEAR, d(6, 6)).units(Period.MONTH))

    def test_one_day_in_a_year_is_a_share_of_it(self):
        self.assertEqual(Decimal(1) / Decimal(365), Span(d(6, 6), d(6, 6)).units(Period.YEAR))


class TestResolvingADateRange(TestCase):
    data = (d(1, 2), d(3, 20))

    def test_both_ends_given(self):
        self.assertEqual(Span(d(2, 1), d(2, 10)), DateRange(d(2, 1), d(2, 10)).resolve(self.data))

    def test_an_open_end_is_filled_from_the_data(self):
        self.assertEqual(Span(d(2, 1), d(3, 20)), DateRange(d(2, 1), None).resolve(self.data))
        self.assertEqual(Span(d(1, 2), d(2, 10)), DateRange(None, d(2, 10)).resolve(self.data))
        self.assertEqual(Span(*self.data), DateRange().resolve(self.data))

    def test_without_data_an_open_end_cannot_be_filled(self):
        self.assertIsNone(DateRange(d(2, 1), None).resolve(None))
        self.assertIsNone(DateRange().resolve(None))

    def test_two_given_ends_need_no_data(self):
        self.assertEqual(Span(d(2, 1), d(2, 10)), DateRange(d(2, 1), d(2, 10)).resolve(None))

    def test_a_range_that_ends_before_it_starts_is_nothing(self):
        self.assertIsNone(DateRange(d(3, 1), d(2, 1)).resolve(self.data))

    def test_a_range_of_a_whole_month_is_that_month(self):
        self.assertIs(Period.MONTH, DateRange(d(3, 1), d(3, 31)).resolve(self.data).unit)


class TestWholeUnitsInside(TestCase):
    """The calendar units that lie wholly inside a span: an edge that is cut does not count."""

    def test_a_range_holds_the_months_that_it_covers_from_the_first_to_the_last_day(self):
        found = Span(d(1, 1), d(3, 31)).whole(Period.MONTH)
        self.assertEqual([(d(1, 1), d(1, 31)), (d(2, 1), d(2, 28)), (d(3, 1), d(3, 31))], [(s.first, s.last) for s in found])
        self.assertTrue(all(s.unit is Period.MONTH for s in found))

    def test_a_month_that_is_cut_at_either_end_is_left_out(self):
        found = Span(d(1, 15), d(3, 30)).whole(Period.MONTH)
        self.assertEqual([d(2, 1)], [s.first for s in found])

    def test_an_open_end_keeps_the_unit_it_cuts(self):
        span = Span(d(1, 15), d(3, 20))
        self.assertEqual([d(2, 1)], [s.first for s in span.whole(Period.MONTH)])
        self.assertEqual([d(1, 1), d(2, 1)], [s.first for s in span.whole(Period.MONTH, open_first=True)])
        self.assertEqual([d(2, 1), d(3, 1)], [s.first for s in span.whole(Period.MONTH, open_last=True)])
        self.assertEqual([d(1, 1), d(2, 1), d(3, 1)], [s.first for s in span.whole(Period.MONTH, True, True)])

    def test_an_open_end_keeps_a_unit_of_which_the_span_holds_one_day(self):
        self.assertEqual([d(1, 1), d(2, 1), d(3, 1)], [s.first for s in Span(d(1, 1), d(3, 1)).whole(Period.MONTH, open_last=True)])
        self.assertEqual([d(1, 1), d(2, 1)], [s.first for s in Span(d(1, 31), d(2, 28)).whole(Period.MONTH, open_first=True)])

    def test_an_open_end_adds_the_unit_that_holds_the_whole_span(self):
        inside = Span(d(3, 3), d(3, 20))
        self.assertEqual([], inside.whole(Period.MONTH, open_first=True))               # one end is cut still
        self.assertEqual([d(3, 1)], [s.first for s in inside.whole(Period.MONTH, True, True)])

    def test_the_end_of_the_year_and_the_start_of_the_next_hold_no_month(self):
        self.assertEqual([], Span(d(12, 15), d(1, 25, 2027)).whole(Period.MONTH))
        self.assertEqual([d(12, 1)], [s.first for s in Span(d(12, 1), d(1, 25, 2027)).whole(Period.MONTH)])

    def test_weeks_begin_on_monday(self):
        found = Span(d(1, 1), d(1, 31)).whole(Period.WEEK)                 # 1 January 2026 is a Thursday
        self.assertEqual([d(1, 5), d(1, 12), d(1, 19)], [s.first for s in found])

    def test_a_span_that_is_one_unit_holds_that_unit(self):
        self.assertEqual([Span.of(Period.QUARTER, d(2, 1))], Span.of(Period.QUARTER, d(2, 1)).whole(Period.QUARTER))

    def test_a_short_span_holds_none_of_a_longer_unit(self):
        for unit in (Period.MONTH, Period.QUARTER, Period.YEAR):
            self.assertEqual([], Span(d(3, 1), d(3, 3)).whole(unit))

    def test_a_year_holds_four_quarters_and_twelve_months(self):
        year = Span.of(Period.YEAR, d(6, 1))
        self.assertEqual((4, 12, 1), tuple(len(year.whole(unit)) for unit in (Period.QUARTER, Period.MONTH, Period.YEAR)))

    def test_a_range_from_a_january_to_the_next_summer_holds_one_whole_year(self):
        self.assertEqual([d(1, 1, 2025)], [s.first for s in Span(d(1, 1, 2025), d(8, 9, 2026)).whole(Period.YEAR)])
        self.assertEqual([], Span(d(6, 1, 2025), d(8, 9, 2026)).whole(Period.YEAR))
