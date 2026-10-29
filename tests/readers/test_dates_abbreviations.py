"""Month abbreviations as banks print them: with a period ("19 Jan. 2026"), and "Sept"."""
import tempfile
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from unittest import TestCase

from budgie.readers.csv_transaction_reader import read_csv_transactions
from budgie.readers.dates import AmbiguousDateError, DateFormatConfidence, infer_date_format, parse_date
from budgie.readers.parsed import ColumnMapping


class TestParsingAbbreviationDots(TestCase):
    def test_a_period_after_the_month_is_accepted(self):
        cases = {
            "19 Jan. 2026": datetime(2026, 1, 19),
            "02 Mar. 2026": datetime(2026, 3, 2),
            "5 Feb. 2026": datetime(2026, 2, 5),
            "Jan. 19, 2026": datetime(2026, 1, 19),
            "Dec. 31 2025": datetime(2025, 12, 31),
            "19 JAN. 2026": datetime(2026, 1, 19),
        }
        for text, expected in cases.items():
            with self.subTest(text):
                self.assertEqual(expected, parse_date(text))

    def test_the_same_dates_without_the_period_still_work(self):
        self.assertEqual(datetime(2026, 1, 19), parse_date("19 Jan 2026"))
        self.assertEqual(datetime(2026, 1, 19), parse_date("19 January 2026"))

    def test_sept_is_september(self):
        self.assertEqual(datetime(2025, 9, 5), parse_date("5 Sept. 2025"))
        self.assertEqual(datetime(2025, 9, 5), parse_date("Sept 5, 2025"))
        self.assertEqual(datetime(2025, 9, 5), parse_date("5 Sep. 2025"))

    def test_a_time_after_such_a_date_is_kept(self):
        self.assertEqual(datetime(2026, 1, 19, 14, 5), parse_date("19 Jan. 2026 14:05"))
        self.assertEqual(datetime(2026, 1, 19, 14, 5), parse_date("19 Jan. 2026 2:05 PM"))

    def test_only_one_period_after_a_month_is_tolerated(self):
        for text in ("19 Jan.. 2026", "19 Jan.2026x", "19 Jan, 2026."):
            with self.subTest(text):
                with self.assertRaises(ValueError):
                    parse_date(text)

    def test_periods_between_digits_are_untouched(self):
        self.assertEqual(datetime(2025, 3, 4), parse_date("2025.03.04"))
        self.assertEqual(datetime(2025, 3, 13), parse_date("13.03.2025"))
        with self.assertRaises(AmbiguousDateError):
            parse_date("04.03.2025")

    def test_the_period_does_not_make_nonsense_valid(self):
        for text in ("Foo. 2026", "19 Janu. 2026", "32 Jan. 2026"):
            with self.subTest(text):
                with self.assertRaises(ValueError):
                    parse_date(text)


class TestExplicitFormats(TestCase):
    def test_a_format_without_the_period_reads_dates_with_it(self):
        self.assertEqual(datetime(2026, 1, 19), parse_date("19 Jan. 2026", fmt="%d %b %Y"))
        self.assertEqual(datetime(2026, 1, 19), parse_date("19 Jan 2026", fmt="%d %b %Y"))

    def test_a_format_that_spells_the_period_still_works(self):
        self.assertEqual(datetime(2026, 1, 19), parse_date("19 Jan. 2026", fmt="%d %b. %Y"))

    def test_a_format_is_still_strict_about_everything_else(self):
        with self.assertRaises(ValueError):
            parse_date("2026-01-19", fmt="%d %b %Y")
        with self.assertRaises(ValueError):
            parse_date("19 Jan. 26", fmt="%d %b %Y")


class TestInferringAbbreviationDots(TestCase):
    def test_a_column_of_such_dates_has_one_certain_format(self):
        guess = infer_date_format(["19 Jan. 2026", "18 Jan. 2026", "02 Mar. 2026", "5 Feb. 2026"])
        self.assertEqual((DateFormatConfidence.CERTAIN, "%d %b %Y"), (guess.confidence, guess.fmt))

    def test_the_inferred_format_reads_every_value_of_the_column(self):
        column = ["19 Jan. 2026", "02 Feb. 2026", "30 Mar. 2026"]
        guess = infer_date_format(column)
        self.assertEqual([datetime(2026, 1, 19), datetime(2026, 2, 2), datetime(2026, 3, 30)],
                         [parse_date(cell, fmt=guess.fmt) for cell in column])

    def test_a_mix_with_and_without_the_period_is_still_one_format(self):
        guess = infer_date_format(["19 Jan. 2026", "20 Jan 2026"])
        self.assertEqual((DateFormatConfidence.CERTAIN, "%d %b %Y"), (guess.confidence, guess.fmt))

    def test_a_stray_footer_row_is_still_tolerated(self):
        guess = infer_date_format(["19 Jan. 2026"] * 30 + ["Total"], tolerate=1)
        self.assertEqual("%d %b %Y", guess.fmt)


class TestReadingAStatement(TestCase):
    """The Amex layout: 'DD Mon. YYYY' in two date columns."""

    def test_a_statement_with_dotted_months_reads_without_problems(self):
        text = (
            "Date,Date Processed,Description,Amount,Merchant\n"
            "19 Jan. 2026,20 Jan. 2026,COFFEE SHOP,-4.50,Joe\n"
            "02 Mar. 2026,03 Mar. 2026,GROCER,-30.00,Shop\n"
            "11 Feb. 2026,12 Feb. 2026,PAY,1000.00,Boss\n"
        )
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "amex.csv"
            path.write_text(text, encoding="utf-8")
            result = read_csv_transactions(
                str(path), ColumnMapping(date="Date", amount="Amount", description="Description", merchant="Merchant"))
        self.assertEqual((), result.errors)
        self.assertEqual([datetime(2026, 1, 19), datetime(2026, 3, 2), datetime(2026, 2, 11)], [t.date for t in result.transactions])
        self.assertEqual([Decimal("-4.50"), Decimal("-30.00"), Decimal("1000.00")], [t.amount for t in result.transactions])
        self.assertEqual("%d %b %Y", result.date_format.fmt)
