from dataclasses import FrozenInstanceError
from datetime import datetime, timedelta
from unittest import TestCase

from budgie.readers.dates import (
    CANDIDATE_FORMATS,
    AmbiguousDateError,
    DateFormatConfidence,
    infer_date_format,
    parse_date,
)

CERTAIN = DateFormatConfidence.CERTAIN
INFERRED = DateFormatConfidence.INFERRED
ASSUMED = DateFormatConfidence.ASSUMED
AMBIGUOUS = DateFormatConfidence.AMBIGUOUS
NONE = DateFormatConfidence.NONE

DAY_FIRST = "%d/%m/%Y"
MONTH_FIRST = "%m/%d/%Y"


class TestParseDateWithoutFormat(TestCase):
    """parse_date(value) with no fmt: only self-describing dates parse."""

    def test_self_describing_dates(self):
        """Year-first and month-name dates are never ambiguous."""
        cases = {
            "2025-03-04": datetime(2025, 3, 4),
            "2025/3/4": datetime(2025, 3, 4),
            "2025.03.04": datetime(2025, 3, 4),
            "20250304": datetime(2025, 3, 4),
            "4 Mar 2025": datetime(2025, 3, 4),
            "4 March 2025": datetime(2025, 3, 4),
            "Mar 4, 2025": datetime(2025, 3, 4),
            "March 4, 2025": datetime(2025, 3, 4),
            "04-Mar-2025": datetime(2025, 3, 4),
            "04-Mar-25": datetime(2025, 3, 4),
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(expected, parse_date(text))

    def test_surrounding_whitespace_is_ignored(self):
        self.assertEqual(datetime(2025, 3, 4), parse_date("  2025-03-04\t"))

    def test_time_of_day_is_kept(self):
        cases = {
            "2025-03-04 14:05": datetime(2025, 3, 4, 14, 5),
            "2025-03-04 14:05:09": datetime(2025, 3, 4, 14, 5, 9),
            "2025-03-04T14:05:09": datetime(2025, 3, 4, 14, 5, 9),
            "2025-03-04 14:05:09.123": datetime(2025, 3, 4, 14, 5, 9),
            "4 Mar 2025 9:30": datetime(2025, 3, 4, 9, 30),
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(expected, parse_date(text))

    def test_twelve_hour_clock(self):
        cases = {
            "2025-03-04 2:05 PM": datetime(2025, 3, 4, 14, 5),
            "2025-03-04 2:05 pm": datetime(2025, 3, 4, 14, 5),
            "2025-03-04 12:00 AM": datetime(2025, 3, 4, 0, 0),
            "2025-03-04 12:30 PM": datetime(2025, 3, 4, 12, 30),
            "2025-03-04 11:59 PM": datetime(2025, 3, 4, 23, 59),
            "4 Mar 2025 2:05 p.m.": datetime(2025, 3, 4, 14, 5),
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(expected, parse_date(text))

    def test_timezone_is_dropped_not_converted(self):
        """A date must stay what the bank printed, even near midnight."""
        cases = {
            "2025-03-04T23:30:00Z": datetime(2025, 3, 4, 23, 30),
            "2025-03-04T23:30:00-05:00": datetime(2025, 3, 4, 23, 30),
            "2025-03-04T23:30:00+0900": datetime(2025, 3, 4, 23, 30),
            "2025-03-04 23:30 UTC": datetime(2025, 3, 4, 23, 30),
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                result = parse_date(text)
                self.assertEqual(expected, result)
                self.assertIsNone(result.tzinfo)

    def test_numeric_date_resolved_when_a_part_exceeds_twelve(self):
        cases = {
            "25/03/2025": datetime(2025, 3, 25),  # first part must be the day
            "03/25/2025": datetime(2025, 3, 25),  # second part must be the day
            "25-03-2025": datetime(2025, 3, 25),
            "25.03.2025": datetime(2025, 3, 25),
            "03.25.2025": datetime(2025, 3, 25),
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(expected, parse_date(text))

    def test_numeric_date_is_unambiguous_when_both_parts_are_equal(self):
        self.assertEqual(datetime(2025, 5, 5), parse_date("05/05/2025"))

    def test_two_digit_year_pivot_matches_strptime(self):
        self.assertEqual(datetime(2025, 3, 25), parse_date("25/03/25"))
        self.assertEqual(datetime(2068, 3, 25), parse_date("25/03/68"))
        self.assertEqual(datetime(1969, 3, 25), parse_date("25/03/69"))
        self.assertEqual(datetime(1985, 3, 25), parse_date("25/03/85"))

    def test_order_ambiguous_numeric_date_raises(self):
        """03/04/2025 is March 4 or April 3; refuse to guess."""
        for text in ("03/04/2025", "03-04-2025", "03.04.2025", "11/12/25"):
            with self.subTest(text=text):
                with self.assertRaises(AmbiguousDateError):
                    parse_date(text)

    def test_ambiguous_error_is_a_value_error(self):
        """Callers that only catch ValueError must still be covered."""
        with self.assertRaises(ValueError):
            parse_date("03/04/2025")

    def test_ambiguous_error_points_to_the_remedy(self):
        with self.assertRaises(AmbiguousDateError) as context:
            parse_date("03/04/2025")
        message = str(context.exception)
        self.assertIn("03/04/2025", message)
        self.assertIn("fmt", message)

    def test_impossible_dates_raise(self):
        for text in ("31/02/2025", "2025-02-30", "2025-13-01", "30 Feb 2025", "13/14/2025", "00/00/2025"):
            with self.subTest(text=text):
                with self.assertRaises(ValueError):
                    parse_date(text)

    def test_free_text_is_rejected(self):
        """dateparser accepted these; a bank file never contains them."""
        for text in ("yesterday", "today", "5 days ago", "next friday", "TOTAL", "N/A", "March"):
            with self.subTest(text=text):
                with self.assertRaises(ValueError):
                    parse_date(text)

    def test_empty_raises(self):
        for text in ("", "   ", "\t"):
            with self.subTest(text=repr(text)):
                with self.assertRaises(ValueError):
                    parse_date(text)

    def test_invalid_times_raise(self):
        for text in (
            "2025-03-04 25:00",
            "2025-03-04 10:75",
            "2025-03-04 10:00:75",
            "2025-03-04 13:00 PM",
            "2025-03-04 0:30 AM",
        ):
            with self.subTest(text=text):
                with self.assertRaises(ValueError):
                    parse_date(text)


class TestParseDateWithFormat(TestCase):
    """parse_date(value, fmt=...) applies the format exactly."""

    def test_format_decides_day_month_order(self):
        self.assertEqual(datetime(2025, 4, 3), parse_date("03/04/2025", fmt=DAY_FIRST))
        self.assertEqual(datetime(2025, 3, 4), parse_date("03/04/2025", fmt=MONTH_FIRST))

    def test_format_is_honoured_for_any_layout(self):
        cases = [
            ("04.03.25", "%d.%m.%y", datetime(2025, 3, 4)),
            ("2025-03-04", "%Y-%m-%d", datetime(2025, 3, 4)),
            ("Mar 4, 2025", "%b %d, %Y", datetime(2025, 3, 4)),
            ("4/3/2025", "%d/%m/%Y", datetime(2025, 3, 4)),  # no zero padding
        ]
        for text, fmt, expected in cases:
            with self.subTest(text=text, fmt=fmt):
                self.assertEqual(expected, parse_date(text, fmt=fmt))

    def test_trailing_time_is_accepted_with_a_date_only_format(self):
        self.assertEqual(datetime(2025, 4, 3, 14, 5), parse_date("03/04/2025 14:05", fmt=DAY_FIRST))
        self.assertEqual(datetime(2025, 4, 3, 14, 5), parse_date("03/04/2025 2:05 PM", fmt=DAY_FIRST))

    def test_format_with_time_directives_owns_the_whole_cell(self):
        self.assertEqual(
            datetime(2025, 4, 3, 14, 5, 9),
            parse_date("03/04/2025 14:05:09", fmt="%d/%m/%Y %H:%M:%S"),
        )

    def test_value_not_matching_the_format_raises(self):
        with self.assertRaises(ValueError):
            parse_date("2025-03-04", fmt=DAY_FIRST)

    def test_error_names_the_value_and_the_format(self):
        with self.assertRaises(ValueError) as context:
            parse_date("25/13/2025", fmt=DAY_FIRST)
        message = str(context.exception)
        self.assertIn("25/13/2025", message)
        self.assertIn(DAY_FIRST, message)

    def test_format_mismatch_is_not_reported_as_ambiguity(self):
        """With a format given there is nothing to disambiguate."""
        with self.assertRaises(ValueError) as context:
            parse_date("2025-03-04", fmt=DAY_FIRST)
        self.assertNotIsInstance(context.exception, AmbiguousDateError)

    def test_empty_raises_even_with_a_format(self):
        with self.assertRaises(ValueError):
            parse_date("  ", fmt=DAY_FIRST)


class TestCandidateFormats(TestCase):
    """The master format list is the one thing every inference depends on."""

    def test_no_duplicates(self):
        self.assertEqual(len(CANDIDATE_FORMATS), len(set(CANDIDATE_FORMATS)))

    def test_every_format_round_trips(self):
        """Guards against typos: format a date with it, then parse the result back."""
        day = datetime(2025, 3, 25)  # day > 12 so day/month cannot be confused
        for fmt in CANDIDATE_FORMATS:
            with self.subTest(fmt=fmt):
                self.assertEqual(day, datetime.strptime(day.strftime(fmt), fmt))

    def test_every_format_survives_inference(self):
        """Each format, applied to a real column, is the one inference recovers (or an equal reading)."""
        days = [datetime(2025, 1, 1) + timedelta(days=17 * i) for i in range(30)]
        for fmt in CANDIDATE_FORMATS:
            with self.subTest(fmt=fmt):
                guess = infer_date_format([day.strftime(fmt) for day in days])
                self.assertTrue(guess.is_usable)
                reading = [parse_date(day.strftime(fmt), fmt=guess.fmt) for day in days]
                self.assertEqual(days, reading)


class TestInferDateFormat(TestCase):
    """infer_date_format(values): one format for a whole column, with an honest confidence."""

    # -- certain -------------------------------------------------------------

    def test_iso_column_is_certain(self):
        guess = infer_date_format(["2025-03-04", "2025-03-05"])
        self.assertEqual("%Y-%m-%d", guess.fmt)
        self.assertEqual(CERTAIN, guess.confidence)
        self.assertTrue(guess.is_usable)

    def test_month_name_columns(self):
        cases = {
            "%b %d, %Y": ["Jan 5, 2025", "Feb 9, 2025"],
            "%d %b %Y": ["5 Jan 2025", "9 Feb 2025"],
            "%d-%b-%y": ["05-Jan-25", "09-Feb-25"],
        }
        for fmt, column in cases.items():
            with self.subTest(fmt=fmt):
                guess = infer_date_format(column)
                self.assertEqual(fmt, guess.fmt)
                self.assertEqual(CERTAIN, guess.confidence)

    def test_one_day_above_twelve_proves_day_first(self):
        guess = infer_date_format(["03/04/2025", "25/03/2025", "01/05/2025"])
        self.assertEqual((DAY_FIRST, CERTAIN), (guess.fmt, guess.confidence))
        self.assertEqual(1, len(guess.candidates))

    def test_one_day_above_twelve_proves_month_first(self):
        guess = infer_date_format(["03/04/2025", "03/25/2025"])
        self.assertEqual((MONTH_FIRST, CERTAIN), (guess.fmt, guess.confidence))

    def test_separator_and_year_width_are_part_of_the_format(self):
        cases = {
            "%d-%m-%Y": ["25-03-2025", "26-03-2025"],
            "%d.%m.%Y": ["25.03.2025", "26.03.2025"],
            "%d/%m/%y": ["25/03/25", "26/03/25"],
        }
        for fmt, column in cases.items():
            with self.subTest(fmt=fmt):
                self.assertEqual(fmt, infer_date_format(column).fmt)

    def test_time_of_day_is_stripped_before_inferring(self):
        guess = infer_date_format(["2025-03-04 10:00:00", "2025-03-05 11:30:00"])
        self.assertEqual(("%Y-%m-%d", CERTAIN), (guess.fmt, guess.confidence))

    def test_blank_cells_are_ignored(self):
        guess = infer_date_format(["", "  ", "2025-03-04", ""])
        self.assertEqual("%Y-%m-%d", guess.fmt)
        self.assertEqual(1, guess.sampled)

    def test_abbreviated_and_full_month_names_are_one_reading(self):
        """%b and %B read 'May' identically, so they must not look like a conflict."""
        guess = infer_date_format(["5 May 2025", "9 May 2025"])
        self.assertEqual(CERTAIN, guess.confidence)
        self.assertEqual(1, len(guess.candidates))

    def test_preference_never_overrides_evidence(self):
        guess = infer_date_format(["25/03/2025"], prefer_day_first=False)
        self.assertEqual((DAY_FIRST, CERTAIN), (guess.fmt, guess.confidence))

    # -- inferred from the shape of the column -------------------------------

    def test_tighter_date_range_wins(self):
        """Both readings are sorted here, so only the range can decide: 3 days vs 3 months."""
        guess = infer_date_format(["01/01/2025", "02/01/2025", "03/01/2025", "04/01/2025"])
        self.assertEqual((DAY_FIRST, INFERRED), (guess.fmt, guess.confidence))
        self.assertIn("tighter", guess.reason)

    def test_only_the_sorted_reading_wins(self):
        """Day-first spans 149 days, month-first 240: too close for the range rule, so sortedness decides."""
        guess = infer_date_format(["05/01/2025", "11/01/2025", "04/02/2025", "03/06/2025"])
        self.assertEqual((DAY_FIRST, INFERRED), (guess.fmt, guess.confidence))
        self.assertIn("sorted", guess.reason)

    def test_descending_export_counts_as_sorted(self):
        """Day-first descends (188-day range); month-first zig-zags (212 days)."""
        guess = infer_date_format(["09/09/2025", "07/09/2025", "02/09/2025", "05/03/2025"])
        self.assertEqual((DAY_FIRST, INFERRED), (guess.fmt, guess.confidence))
        self.assertIn("sorted", guess.reason)

    def test_month_first_can_be_inferred_by_sortedness(self):
        cases = {
            "ascending": ["02/02/2025", "02/08/2025", "03/10/2025", "09/09/2025"],
            "descending": ["11/11/2025", "10/01/2025", "09/02/2025", "04/09/2025"],
        }
        for direction, column in cases.items():
            with self.subTest(direction=direction):
                guess = infer_date_format(column)
                self.assertEqual((MONTH_FIRST, INFERRED), (guess.fmt, guess.confidence))
                self.assertIn("sorted", guess.reason)

    def test_unsorted_file_with_close_ranges_stays_ambiguous(self):
        """When neither reading is sorted and the ranges are close, there is no evidence to use."""
        guess = infer_date_format(["05/01/2025", "11/03/2025", "04/02/2025", "03/06/2025"])
        self.assertEqual((None, AMBIGUOUS), (guess.fmt, guess.confidence))

    def test_inferred_candidates_still_list_the_alternative(self):
        guess = infer_date_format(["01/01/2025", "02/01/2025", "03/01/2025", "04/01/2025"])
        self.assertEqual({DAY_FIRST, MONTH_FIRST}, set(guess.candidates))

    # -- ambiguous and assumed -----------------------------------------------

    def test_single_ambiguous_value_is_ambiguous(self):
        guess = infer_date_format(["03/04/2025"])
        self.assertIsNone(guess.fmt)
        self.assertEqual(AMBIGUOUS, guess.confidence)
        self.assertFalse(guess.is_usable)
        self.assertEqual({DAY_FIRST, MONTH_FIRST}, set(guess.candidates))

    def test_repeated_identical_value_is_still_ambiguous(self):
        """A tie in the date range is not evidence."""
        guess = infer_date_format(["03/04/2025"] * 5)
        self.assertEqual((None, AMBIGUOUS), (guess.fmt, guess.confidence))

    def test_preference_resolves_ambiguity_and_says_so(self):
        day_first = infer_date_format(["03/04/2025"], prefer_day_first=True)
        self.assertEqual((DAY_FIRST, ASSUMED), (day_first.fmt, day_first.confidence))

        month_first = infer_date_format(["03/04/2025"], prefer_day_first=False)
        self.assertEqual((MONTH_FIRST, ASSUMED), (month_first.fmt, month_first.confidence))

    def test_assumed_still_reports_both_candidates(self):
        guess = infer_date_format(["03/04/2025"], prefer_day_first=True)
        self.assertEqual({DAY_FIRST, MONTH_FIRST}, set(guess.candidates))

    def test_ambiguous_reason_asks_for_a_choice(self):
        guess = infer_date_format(["03/04/2025"])
        self.assertIn("ambiguous", guess.reason)

    # -- nothing fits --------------------------------------------------------

    def test_empty_column(self):
        for column in ([], [""], ["  ", "\t"]):
            with self.subTest(column=column):
                guess = infer_date_format(column)
                self.assertEqual((None, NONE, 0), (guess.fmt, guess.confidence, guess.sampled))

    def test_unrecognisable_values(self):
        guess = infer_date_format(["not a date", "also not"])
        self.assertEqual((None, NONE), (guess.fmt, guess.confidence))
        self.assertIn("not a date", guess.reason)

    def test_one_junk_row_fails_by_default(self):
        guess = infer_date_format(["2025-03-04", "2025-03-05", "TOTAL"])
        self.assertEqual((None, NONE), (guess.fmt, guess.confidence))

    def test_mixed_two_and_four_digit_years_fit_nothing(self):
        guess = infer_date_format(["25/03/2025", "26/03/25"])
        self.assertEqual(NONE, guess.confidence)

    def test_mixed_layouts_fit_nothing(self):
        guess = infer_date_format(["2025-03-04", "04/03/2025"])
        self.assertEqual(NONE, guess.confidence)

    # -- tolerance and sampling ----------------------------------------------

    def test_tolerate_absorbs_a_footer_row_and_reports_it(self):
        guess = infer_date_format(["2025-03-04", "2025-03-05", "TOTAL"], tolerate=1)
        self.assertEqual("%Y-%m-%d", guess.fmt)
        self.assertEqual(1, guess.unparsed)

    def test_tolerate_does_not_absorb_more_than_allowed(self):
        guess = infer_date_format(["2025-03-04", "TOTAL", "SUBTOTAL"], tolerate=1)
        self.assertEqual(NONE, guess.confidence)

    def test_clean_column_reports_zero_unparsed(self):
        self.assertEqual(0, infer_date_format(["2025-03-04"], tolerate=2).unparsed)

    def test_sample_is_capped(self):
        column = [(datetime(2020, 1, 1) + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(1000)]
        self.assertEqual(50, infer_date_format(column, sample_size=50).sampled)
        self.assertEqual(1000, infer_date_format(column, sample_size=5000).sampled)

    def test_sample_always_includes_both_ends(self):
        """A deciding value at the very start or end of a big column must not be skipped."""
        ambiguous = ["01/02/2025"] * 998
        for label, column in {
            "last": ambiguous + ["01/02/2025", "25/03/2025"],
            "first": ["25/03/2025", "01/02/2025"] + ambiguous,
        }.items():
            with self.subTest(deciding_value=label):
                guess = infer_date_format(column, sample_size=10)
                self.assertEqual((DAY_FIRST, CERTAIN), (guess.fmt, guess.confidence))

    def test_accepts_any_iterable(self):
        guess = infer_date_format(iter(["2025-03-04", "2025-03-05"]))
        self.assertEqual("%Y-%m-%d", guess.fmt)

    def test_is_deterministic(self):
        column = ["01/01/2025", "02/01/2025", "03/01/2025"]
        self.assertEqual(infer_date_format(column), infer_date_format(column))

    def test_guess_is_immutable(self):
        guess = infer_date_format(["2025-03-04"])
        with self.assertRaises(FrozenInstanceError):
            guess.fmt = "%d/%m/%Y"  # type: ignore[misc]

    # -- the two functions together ------------------------------------------

    def test_inferred_format_parses_the_whole_column(self):
        days = [datetime(2025, 1, 1) + timedelta(days=i) for i in range(400)]
        column = [day.strftime(DAY_FIRST) for day in days]
        guess = infer_date_format(column)
        self.assertEqual((DAY_FIRST, CERTAIN), (guess.fmt, guess.confidence))
        self.assertEqual(days, [parse_date(cell, fmt=guess.fmt) for cell in column])

    def test_inferred_format_with_times_parses_the_whole_column(self):
        days = [datetime(2025, 1, 1, 8, 30) + timedelta(days=i, minutes=7 * i) for i in range(60)]
        column = [day.strftime("%d/%m/%Y %H:%M") for day in days]
        guess = infer_date_format(column)
        self.assertEqual(DAY_FIRST, guess.fmt)
        self.assertEqual(days, [parse_date(cell, fmt=guess.fmt) for cell in column])
