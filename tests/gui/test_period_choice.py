"""The date chips without Qt: which chip a range is, what a click picks, where the steppers go, how a span reads."""
from datetime import date
from unittest import TestCase

from budgie.gui.logic.period_choice import Choice, choice_of, compared_with, label, pick, step


def d(month, day, year=2026):
    return date(year, month, day)


DATA = (d(11, 20, 2025), d(3, 20))          # Nov 20, 2025 to Mar 20, 2026


class TestChoiceOf(TestCase):
    def test_a_whole_unit_is_its_chip(self):
        self.assertIs(Choice.MONTH, choice_of(d(2, 1), d(2, 28), DATA))
        self.assertIs(Choice.QUARTER, choice_of(d(1, 1), d(3, 31), DATA))
        self.assertIs(Choice.YEAR, choice_of(d(1, 1), d(12, 31), DATA))
        self.assertIs(Choice.WEEK, choice_of(d(1, 12), d(1, 18), DATA))

    def test_the_span_of_the_data_is_all(self):
        self.assertIs(Choice.ALL, choice_of(*DATA, DATA))

    def test_anything_else_is_custom(self):
        self.assertIs(Choice.CUSTOM, choice_of(d(2, 2), d(2, 28), DATA))
        self.assertIs(Choice.CUSTOM, choice_of(d(3, 1), d(3, 1), DATA))

    def test_a_whole_unit_wins_over_all_when_the_data_is_that_unit(self):
        self.assertIs(Choice.MONTH, choice_of(d(2, 1), d(2, 28), (d(2, 1), d(2, 28))))

    def test_without_data_nothing_is_all(self):
        self.assertIs(Choice.CUSTOM, choice_of(*DATA, None))

    def test_a_range_that_ends_before_it_starts_is_custom(self):
        self.assertIs(Choice.CUSTOM, choice_of(d(3, 2), d(3, 1), DATA))


class TestPick(TestCase):
    def test_a_unit_chip_picks_the_unit_that_holds_the_end_of_the_range(self):
        self.assertEqual((d(2, 1), d(2, 28)), pick(Choice.MONTH, d(1, 10), d(2, 14), DATA))
        self.assertEqual((d(1, 1), d(3, 31)), pick(Choice.QUARTER, d(2, 1), d(2, 14), DATA))
        self.assertEqual((d(1, 1), d(12, 31)), pick(Choice.YEAR, d(2, 1), d(2, 14), DATA))
        self.assertEqual((d(2, 9), d(2, 15)), pick(Choice.WEEK, d(1, 1), d(2, 14), DATA))

    def test_a_range_that_runs_past_the_data_picks_the_unit_of_the_last_day_of_data(self):
        self.assertEqual((d(3, 1), d(3, 31)), pick(Choice.MONTH, d(1, 1), d(12, 31), DATA))

    def test_without_data_the_end_of_the_range_is_used(self):
        self.assertEqual((d(5, 1), d(5, 31)), pick(Choice.MONTH, d(5, 2), d(5, 9), None))

    def test_all_picks_the_span_of_the_data(self):
        self.assertEqual(DATA, pick(Choice.ALL, d(2, 1), d(2, 14), DATA))

    def test_all_and_custom_pick_nothing_without_data_or_at_all(self):
        self.assertIsNone(pick(Choice.ALL, d(2, 1), d(2, 14), None))
        self.assertIsNone(pick(Choice.CUSTOM, d(2, 1), d(2, 14), DATA))


class TestStep(TestCase):
    def test_the_month_before_and_after(self):
        self.assertEqual((d(1, 1), d(1, 31)), step(d(2, 1), d(2, 28), -1, DATA))
        self.assertEqual((d(3, 1), d(3, 31)), step(d(2, 1), d(2, 28), +1, DATA))

    def test_a_typed_whole_month_steps_by_months(self):
        self.assertEqual((d(1, 1), d(1, 31)), step(d(2, 1), d(2, 28), -1, DATA))

    def test_a_free_range_steps_by_its_own_length(self):
        self.assertEqual((d(1, 21), d(1, 30)), step(d(1, 31), d(2, 9), -1, DATA))
        self.assertEqual((d(2, 10), d(2, 19)), step(d(1, 31), d(2, 9), +1, DATA))

    def test_no_step_into_the_empty_past(self):
        self.assertIsNone(step(d(11, 1, 2025), d(11, 30, 2025), -1, DATA))      # starts before the first day of data
        self.assertIsNone(step(d(11, 20, 2025), d(11, 30, 2025), -1, DATA))     # starts on it

    def test_no_step_into_the_empty_future(self):
        self.assertIsNone(step(d(3, 1), d(3, 31), +1, DATA))
        self.assertIsNone(step(d(3, 15), d(3, 20), +1, DATA))                   # ends on the last day of data

    def test_the_day_before_the_end_can_still_step_forward(self):
        self.assertIsNotNone(step(d(3, 1), d(3, 19), +1, DATA))

    def test_no_step_without_data(self):
        self.assertIsNone(step(d(2, 1), d(2, 28), -1, None))
        self.assertIsNone(step(d(2, 1), d(2, 28), +1, None))

    def test_no_step_from_a_broken_range(self):
        self.assertIsNone(step(d(3, 2), d(3, 1), -1, DATA))

    def test_stepping_back_over_the_year_end(self):
        self.assertEqual((d(12, 1, 2025), d(12, 31, 2025)), step(d(1, 1), d(1, 31), -1, DATA))


class TestLabel(TestCase):
    def test_units_read_as_names(self):
        self.assertEqual("March 2026", label(d(3, 1), d(3, 31), Choice.MONTH))
        self.assertEqual("Q1 2026", label(d(1, 1), d(3, 31), Choice.QUARTER))
        self.assertEqual("Q4 2025", label(d(10, 1, 2025), d(12, 31, 2025), Choice.QUARTER))
        self.assertEqual("2026", label(d(1, 1), d(12, 31), Choice.YEAR))
        self.assertEqual("All data", label(*DATA, Choice.ALL))

    def test_a_range_inside_one_month(self):
        self.assertEqual("Mar 2 – 8, 2026", label(d(3, 2), d(3, 8), Choice.WEEK))
        self.assertEqual("Mar 2 – 19, 2026", label(d(3, 2), d(3, 19), Choice.CUSTOM))

    def test_a_range_over_a_month_end(self):
        self.assertEqual("Feb 23 – Mar 1, 2026", label(d(2, 23), d(3, 1), Choice.WEEK))

    def test_a_range_over_a_year_end_names_both_years(self):
        self.assertEqual("Dec 29, 2025 – Jan 4, 2026", label(d(12, 29, 2025), d(1, 4), Choice.WEEK))

    def test_one_day(self):
        self.assertEqual("Mar 2, 2026", label(d(3, 2), d(3, 2), Choice.CUSTOM))

    def test_a_broken_range(self):
        self.assertEqual("No days", label(d(3, 2), d(3, 1), Choice.CUSTOM))


class TestComparedWith(TestCase):
    """What a range is compared with, in words. The data runs from 2025-11-20 to 2026-03-20."""

    def test_a_month_that_is_over_is_compared_with_the_whole_month_before(self):
        self.assertEqual("February 2026", compared_with(d(3, 1), d(3, 31), DATA, d(4, 12)))

    def test_a_month_that_is_not_over_is_compared_with_the_same_days_of_the_month_before(self):
        self.assertEqual("the first 12 days of February 2026", compared_with(d(3, 1), d(3, 31), DATA, d(3, 12)))

    def test_one_day_in_is_the_first_day(self):
        self.assertEqual("the first day of February 2026", compared_with(d(3, 1), d(3, 31), DATA, d(3, 1)))

    def test_a_month_longer_than_the_one_before_is_compared_with_all_of_it(self):
        self.assertEqual("February 2026", compared_with(d(3, 1), d(3, 31), DATA, d(3, 30)))

    def test_a_quarter_and_a_year_are_named(self):
        self.assertEqual("Q4 2025", compared_with(d(1, 1), d(3, 31), DATA, d(4, 12)))
        self.assertEqual("2025", compared_with(d(1, 1), d(12, 31), DATA, date(2027, 1, 5)))
        self.assertEqual("the first 71 days of Q4 2025", compared_with(d(1, 1), d(3, 31), DATA, d(3, 12)))

    def test_a_week_is_named_by_its_days(self):
        self.assertEqual("the week of Mar 9 – 15, 2026", compared_with(d(3, 16), d(3, 22), DATA, d(4, 1)))
        self.assertEqual("the first 4 days of Mar 9 – 15, 2026", compared_with(d(3, 16), d(3, 22), DATA, d(3, 19)))

    def test_a_free_range_is_compared_with_the_days_of_its_own_length_before(self):
        self.assertEqual("Feb 21 – Mar 4, 2026", compared_with(d(3, 5), d(3, 16), DATA, d(5, 1)))

    def test_a_free_range_that_is_not_over_is_compared_with_the_same_days_of_the_range_before(self):
        self.assertEqual("Feb 21 – 24, 2026", compared_with(d(3, 5), d(3, 16), DATA, d(3, 8)))

    def test_the_whole_data_is_compared_with_nothing(self):
        self.assertIsNone(compared_with(*DATA, DATA, d(5, 1)))

    def test_a_range_that_has_not_begun_or_is_empty_is_compared_with_nothing(self):
        self.assertIsNone(compared_with(d(3, 1), d(3, 31), DATA, d(2, 20)))
        self.assertIsNone(compared_with(d(3, 10), d(3, 1), DATA, d(5, 1)))
