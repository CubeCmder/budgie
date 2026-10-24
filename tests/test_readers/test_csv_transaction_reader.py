import os
import tempfile
from datetime import datetime
from decimal import Decimal

from budgie.readers.dates import DateFormatConfidence, parse_date
from budgie.readers.csv_data_parser import MissingHeaderError
from budgie.readers.csv_transaction_reader import parse_csv_transactions, read_csv_transactions
from unittest import TestCase
from unittest.mock import patch, mock_open

from budgie.readers.parsed import (
    AmbiguousDateFormatError,
    ColumnMapping,
    CSVRowError,
    MappingError,
    ParsedTransaction,
    ParseResult,
    RowError,
)
from budgie.readers.utils import parse_money

TEST_CSV_DATA = (
    ['Date','Description','Amount'],
    ['2026-03-30','"COSTCO WHOLESALE W505 LONGUEUIL, QC"','238.81'],
    ['2026-02-27','PRE-AUTHORIZED PAYMENT - THANK YOU','296.74'],
)
TEST_CSV_STRING = "\n".join(
                    [','.join(row) for row in TEST_CSV_DATA]
                )

class TestParseCSVTransactions(TestCase):
    """Raw transaction data extracted from one CSV row."""
    def test_raises_file_not_found(self):
        with self.assertRaises(FileNotFoundError):
            parse_csv_transactions('this/path/does/not/exist', None)

    # Patch 'csv_reader.detect_delimiter' so it doesn't try to open the fake file early
    @patch("budgie.readers.csv_data_parser.detect_delimiter", return_value=",")
    def test_raises_unknown_encoding(self, mock_detect):
        # We patch builtins.open to side_effect (raise) a LookupError.
        with patch("builtins.open", side_effect=LookupError):
            with self.assertRaises(LookupError) as context:
                parse_csv_transactions("this/path/does/not/exist", None, encoding="unknown")

    def test_parses_csv_data(self):
        mapping = ColumnMapping(date='Date',
                                description='Description',
                                amount='Amount')
        with patch("builtins.open", mock_open(read_data=TEST_CSV_STRING)):
            result = parse_csv_transactions('././.', mapping)
            for idx, l in enumerate(TEST_CSV_DATA):
                if idx == 0:
                    continue
                date_exp = parse_date(l[0], fmt='%Y-%m-%d')
                amount_exp = parse_money(l[-1])
                desc_exp = l[1].replace('"', '')
                l[1] = desc_exp
                exp_transaction = ParsedTransaction(date_exp, amount_exp, desc_exp, '', '', '', l)

                self.assertEqual(exp_transaction, result[idx-1])


GOOD = "Date,Description,Amount\n2025-03-04,COFFEE,-4.50\n2025-03-05,GROCER,-80.00\n2025-03-06,RENT,-1450.00\n"
MAPPING = ColumnMapping(date="Date", description="Description", amount="Amount")


class ReaderTestCase(TestCase):
    """Writes real files, so encodings, delimiters and line numbers behave as they do in production."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = directory.name
        self.count = 0

    def write(self, text, encoding="utf-8", raw=None):
        self.count += 1
        path = os.path.join(self.directory, f"file{self.count}.csv")
        with open(path, "wb") as handle:
            handle.write(raw if raw is not None else text.encode(encoding))
        return path

    def read(self, text, mapping=MAPPING, **kw):
        return read_csv_transactions(self.write(text), mapping, **kw)


class TestReadResult(ReaderTestCase):
    """read_csv_transactions: a full report, not just a list."""

    def test_returns_a_parse_result(self):
        result = self.read(GOOD)
        self.assertIsInstance(result, ParseResult)
        self.assertEqual(3, len(result.transactions))
        self.assertTrue(result.ok)
        self.assertEqual((), result.errors)

    def test_values_are_typed(self):
        txn = self.read(GOOD).transactions[0]
        self.assertEqual(datetime(2025, 3, 4), txn.date)
        self.assertEqual(Decimal("-4.50"), txn.amount)
        self.assertEqual("COFFEE", txn.description)

    def test_rows_keep_file_order(self):
        self.assertEqual(["COFFEE", "GROCER", "RENT"], [t.description for t in self.read(GOOD).transactions])

    def test_reports_what_it_detected(self):
        result = self.read("Date;Description;Amount\n2025-03-04;A;1\n2025-03-05;B;2\n")
        self.assertEqual(";", result.delimiter)
        self.assertEqual("utf-8-sig", result.encoding)

    def test_each_transaction_knows_its_physical_line(self):
        result = self.read("\n" + GOOD)  # a leading blank line pushes everything down by one
        self.assertEqual([3, 4, 5], [t.line for t in result.transactions])

    def test_the_raw_row_is_kept(self):
        self.assertEqual(["2025-03-04", "COFFEE", "-4.50"], list(self.read(GOOD).transactions[0].raw_row))

    def test_an_empty_file_raises(self):
        with self.assertRaises(ValueError):
            self.read("")

    def test_a_header_only_file_yields_nothing(self):
        result = self.read("Date,Description,Amount\n", delimiter=",", has_header=True)
        self.assertEqual((), result.transactions)
        self.assertTrue(result.ok)

    def test_the_file_is_not_modified(self):
        path = self.write(GOOD)
        with open(path, "rb") as handle:
            before = handle.read()
        read_csv_transactions(path, MAPPING)
        with open(path, "rb") as handle:
            self.assertEqual(before, handle.read())


class TestRowErrors(ReaderTestCase):
    """One bad row must not hide the good ones, and must say where it is."""

    BAD = ("Date,Description,Amount\n"
           "2025-03-04,COFFEE,-4.50\n"      # line 2
           "2025-03-05,GROCER,N/A\n"        # line 3: bad amount
           "not-a-date,RENT,-1450.00\n"     # line 4: bad date
           "2025-03-07,TAXI,-12.00\n")      # line 5

    def test_good_rows_survive_bad_ones(self):
        result = self.read(self.BAD)
        self.assertEqual(["COFFEE", "TAXI"], [t.description for t in result.transactions])
        self.assertFalse(result.ok)

    def test_each_error_has_its_line_and_column(self):
        errors = self.read(self.BAD).errors
        self.assertEqual([(3, "Amount"), (4, "Date")], [(e.line, e.column) for e in errors])

    def test_each_error_quotes_the_offending_value(self):
        errors = self.read(self.BAD).errors
        self.assertEqual(["N/A", "not-a-date"], [e.value for e in errors])

    def test_errors_are_row_errors_with_readable_text(self):
        error = self.read(self.BAD).errors[0]
        self.assertIsInstance(error, RowError)
        self.assertIn("line 3", str(error))
        self.assertIn("'Amount'", str(error))

    def test_a_row_with_two_problems_reports_both(self):
        result = self.read("Date,Description,Amount\n2025-03-04,A,1\nnope,B,N/A\n2025-03-06,C,3\n")
        self.assertEqual([(3, "Date"), (3, "Amount")], [(e.line, e.column) for e in result.errors])
        self.assertEqual(2, len(result.transactions))

    def test_line_numbers_are_physical_with_blank_lines_and_a_title(self):
        text = "Statement\n\nDate,Description,Amount\n\n2025-03-04,A,1\n2025-03-05,B,oops\n"
        self.assertEqual([6], [e.line for e in self.read(text).errors])

    def test_line_numbers_account_for_multiline_quoted_cells(self):
        text = 'Date,Description,Amount\n2025-03-04,"two\nlines",1\n2025-03-05,B,oops\n'
        self.assertEqual([4], [e.line for e in self.read(text).errors])

    def test_a_short_row_is_reported_not_fatal(self):
        result = self.read("Date,Description,Amount\n2025-03-04,A,1\n2025-03-05,B\n2025-03-06,C,3\n")
        self.assertEqual(2, len(result.transactions))
        self.assertEqual(1, len(result.errors))
        self.assertEqual(3, result.errors[0].line)
        self.assertIsNone(result.errors[0].column)
        self.assertIn("Amount", result.errors[0].message)

    def test_a_totals_footer_is_one_error_not_a_failed_import(self):
        result = self.read(GOOD + "Total,,-1534.50\n")
        self.assertEqual(3, len(result.transactions))
        self.assertEqual([(5, "Date")], [(e.line, e.column) for e in result.errors])

    def test_a_footer_with_too_few_cells_is_one_error_too(self):
        result = self.read(GOOD + "Total\n")
        self.assertEqual(3, len(result.transactions))
        self.assertEqual(1, len(result.errors))

    def test_blank_and_empty_rows_are_ignored_and_counted(self):
        result = self.read("Date,Description,Amount\n2025-03-04,A,1\n,,\n   ,  ,  \n2025-03-05,B,2\n")
        self.assertEqual(2, len(result.transactions))
        self.assertEqual(2, result.skipped_blank)
        self.assertTrue(result.ok)

    def test_zero_errors_when_everything_parses(self):
        self.assertEqual(0, len(self.read(GOOD).errors))


class TestStrictMode(ReaderTestCase):
    """parse_csv_transactions raises at the first bad row instead of collecting."""

    def test_raises_csv_row_error(self):
        path = self.write(TestRowErrors.BAD)
        with self.assertRaises(CSVRowError) as context:
            parse_csv_transactions(path, MAPPING)
        self.assertEqual(3, context.exception.error.line)
        self.assertEqual("Amount", context.exception.error.column)

    def test_the_message_names_the_line_and_the_column(self):
        path = self.write(TestRowErrors.BAD)
        with self.assertRaises(CSVRowError) as context:
            parse_csv_transactions(path, MAPPING)
        self.assertIn("line 3", str(context.exception))
        self.assertIn("Amount", str(context.exception))

    def test_csv_row_error_is_a_value_error(self):
        with self.assertRaises(ValueError):
            parse_csv_transactions(self.write(TestRowErrors.BAD), MAPPING)

    def test_read_with_strict_true_behaves_the_same(self):
        with self.assertRaises(CSVRowError):
            read_csv_transactions(self.write(TestRowErrors.BAD), MAPPING, strict=True)

    def test_a_clean_file_returns_a_tuple(self):
        result = parse_csv_transactions(self.write(GOOD), MAPPING)
        self.assertIsInstance(result, tuple)
        self.assertEqual(3, len(result))

    def test_a_short_row_raises_in_strict_mode(self):
        with self.assertRaises(CSVRowError) as context:
            parse_csv_transactions(self.write("Date,Description,Amount\n2025-03-04,A,1\n2025-03-05,B\n"), MAPPING)
        self.assertEqual(3, context.exception.error.line)

    def test_lenient_is_the_default_for_read(self):
        self.assertFalse(self.read(TestRowErrors.BAD).ok)


class TestMappingAndHeader(ReaderTestCase):
    def test_a_wrong_column_name_is_a_mapping_error_not_an_empty_date(self):
        """It used to surface as 'Empty date' on the first row, blaming the data for a mapping typo."""
        with self.assertRaises(MappingError) as context:
            self.read("Posted,Memo,Value\n2025-03-04,A,1\n")
        self.assertIn("Available columns", str(context.exception))

    def test_header_matching_ignores_case_and_whitespace(self):
        result = self.read("DATE ,  description,AMOUNT\n2025-03-04,A,1\n2025-03-05,B,2\n")
        self.assertEqual(2, len(result.transactions))

    def test_a_utf8_bom_file_works_end_to_end(self):
        result = self.read("\ufeff" + GOOD)
        self.assertEqual(3, len(result.transactions))

    def test_a_windows_1252_file_works_end_to_end(self):
        path = self.write("Date,Description,Amount\n2025-03-04,CAFÉ,-4.50\n2025-03-05,B,-1\n", encoding="cp1252")
        result = read_csv_transactions(path, MAPPING)
        self.assertEqual("CAFÉ", result.transactions[0].description)
        self.assertEqual("cp1252", result.encoding)

    def test_a_missing_header_raises_a_clear_error(self):
        with self.assertRaises(MissingHeaderError) as context:
            self.read("2025-03-04,COFFEE,-4.50\n2025-03-05,GROCER,-80.00\n", has_header=False)
        self.assertIn("header", str(context.exception))

    def test_an_explicit_header_serves_a_headerless_file(self):
        result = self.read("2025-03-04,COFFEE,-4.50\n2025-03-05,GROCER,-80.00\n", has_header=False,
                           header=["Date", "Description", "Amount"])
        self.assertEqual(2, len(result.transactions))
        self.assertEqual([1, 2], [t.line for t in result.transactions])

    def test_a_missing_mapping_is_a_type_error_not_an_attribute_error(self):
        with self.assertRaises(TypeError):
            read_csv_transactions(self.write(GOOD), None)  # type: ignore[arg-type]

    def test_a_missing_file_is_reported_before_a_missing_mapping(self):
        with self.assertRaises(FileNotFoundError):
            read_csv_transactions(os.path.join(self.directory, "nope.csv"), None)  # type: ignore[arg-type]

    def test_title_lines_above_the_table_are_skipped_with_a_warning(self):
        result = self.read("Account Statement\nPeriod: March\n" + GOOD)
        self.assertEqual(3, len(result.transactions))
        self.assertTrue(any("2 leading line" in w for w in result.warnings))
        self.assertEqual([4, 5, 6], [t.line for t in result.transactions])

    def test_a_clean_file_has_no_warnings(self):
        self.assertEqual((), self.read(GOOD).warnings)

    def test_extra_unmapped_columns_are_ignored(self):
        result = self.read("Date,Card,Description,Amount,Balance\n2025-03-04,1234,A,1,100\n2025-03-05,1234,B,2,98\n")
        self.assertEqual(["A", "B"], [t.description for t in result.transactions])

    def test_semicolon_files(self):
        result = self.read("Date;Description;Amount\n2025-03-04;A;1\n2025-03-05;B;2\n")
        self.assertEqual(2, len(result.transactions))


class TestOptionalColumns(ReaderTestCase):
    FULL = ColumnMapping(date="Date", description="Description", amount="Amount", merchant="Payee", ext_id="Ref", notes="Memo")

    def test_merchant_notes_and_external_id_are_carried(self):
        result = self.read("Date,Description,Amount,Payee,Ref,Memo\n2025-03-04,COSTCO 123,-4.50,Costco,R-1,weekly\n2025-03-05,B,-1,,R-2,\n",
                           mapping=self.FULL)
        first, second = result.transactions
        self.assertEqual(("Costco", "R-1", "weekly"), (first.merchant, first.ext_id, first.notes))
        self.assertEqual(("", "R-2", ""), (second.merchant, second.ext_id, second.notes))

    def test_the_external_id_is_stripped(self):
        result = self.read("Date,Description,Amount,Payee,Ref,Memo\n2025-03-04,A,-1,x,  R-1 ,y\n2025-03-05,B,-2,x,R-2,y\n", mapping=self.FULL)
        self.assertEqual("R-1", result.transactions[0].ext_id)

    def test_unmapped_optionals_are_empty(self):
        txn = self.read(GOOD).transactions[0]
        self.assertEqual(("", "", ""), (txn.merchant, txn.ext_id, txn.notes))

    def test_a_typo_in_an_optional_column_is_a_mapping_error(self):
        with self.assertRaises(MappingError):
            self.read(GOOD, mapping=ColumnMapping(date="Date", description="Description", amount="Amount", merchant="Payee"))


class TestAmountHandling(ReaderTestCase):
    def test_us_thousands_separators_are_not_read_as_decimals(self):
        result = self.read('Date,Description,Amount\n2025-03-04,A,"1,234"\n2025-03-05,B,"$1,234.50"\n')
        self.assertEqual([Decimal("1234"), Decimal("1234.50")], [t.amount for t in result.transactions])

    def test_accounting_negatives(self):
        result = self.read('Date,Description,Amount\n2025-03-04,A,(12.34)\n2025-03-05,B,12.34-\n')
        self.assertEqual([Decimal("-12.34"), Decimal("-12.34")], [t.amount for t in result.transactions])

    def test_direction_markers_are_not_supported_and_reported_per_row(self):
        result = self.read('Date,Description,Amount\n2025-03-04,A,5.00 DR\n2025-03-05,B,5.00 CR\n2025-03-06,C,1.00\n')
        self.assertEqual([2, 3], [e.line for e in result.errors])
        self.assertEqual(1, len(result.transactions))

    def test_european_file_needs_the_decimal_setting(self):
        text = "Date;Description;Amount\n04/03/2025;A;1.234,56\n25/03/2025;B;-12,50\n"
        lenient = self.read(text)
        self.assertEqual(1, len(lenient.errors))
        self.assertEqual("Amount", lenient.errors[0].column)

        european = ColumnMapping(date="Date", description="Description", amount="Amount", decimal_separator=",")
        result = self.read(text, mapping=european)
        self.assertEqual([Decimal("1234.56"), Decimal("-12.50")], [t.amount for t in result.transactions])

    def test_a_bad_amount_does_not_lose_the_date(self):
        """Both cells are checked, so a row with one problem reports exactly one."""
        result = self.read("Date,Description,Amount\n2025-03-04,A,1\n2025-03-05,B,N/A\n")
        self.assertEqual(["Amount"], [e.column for e in result.errors])


class TestDateFormatDecision(ReaderTestCase):
    """The inference result is acted on, not just its .fmt."""

    def test_an_unambiguous_column_is_certain_and_silent(self):
        result = self.read(GOOD)
        self.assertEqual(DateFormatConfidence.CERTAIN, result.date_format.confidence)
        self.assertEqual("%Y-%m-%d", result.date_format.fmt)
        self.assertEqual((), result.warnings)

    def test_one_day_above_twelve_proves_the_order_silently(self):
        result = self.read("Date,Description,Amount\n03/04/2025,A,1\n25/03/2025,B,2\n")
        self.assertEqual([datetime(2025, 4, 3), datetime(2025, 3, 25)], [t.date for t in result.transactions])
        self.assertEqual(DateFormatConfidence.CERTAIN, result.date_format.confidence)
        self.assertEqual((), result.warnings)

    def test_an_inferred_format_is_used_but_flagged_for_confirmation(self):
        text = "Date,Description,Amount\n01/01/2025,A,1\n02/01/2025,B,2\n03/01/2025,C,3\n04/01/2025,D,4\n"
        result = self.read(text)
        self.assertEqual(DateFormatConfidence.INFERRED, result.date_format.confidence)
        self.assertEqual(datetime(2025, 1, 2), result.transactions[1].date)  # day-first
        self.assertEqual(1, len(result.warnings))
        self.assertIn("%d/%m/%Y", result.warnings[0])
        self.assertIn("inferred", result.warnings[0])

    def test_an_ambiguous_column_raises_with_the_candidates(self):
        with self.assertRaises(AmbiguousDateFormatError) as context:
            self.read("Date,Description,Amount\n03/04/2025,A,1\n")
        self.assertEqual({"%d/%m/%Y", "%m/%d/%Y"}, set(context.exception.candidates))
        self.assertIn("date_format", str(context.exception))

    def test_the_ambiguity_is_fatal_in_strict_mode_too(self):
        with self.assertRaises(AmbiguousDateFormatError):
            parse_csv_transactions(self.write("Date,Description,Amount\n03/04/2025,A,1\n"), MAPPING)

    def test_ambiguity_is_a_value_error(self):
        with self.assertRaises(ValueError):
            self.read("Date,Description,Amount\n03/04/2025,A,1\n")

    def test_prefer_day_first_resolves_it_and_says_so(self):
        mapping = ColumnMapping(date="Date", description="Description", amount="Amount", prefer_day_first=True)
        result = self.read("Date,Description,Amount\n03/04/2025,A,1\n", mapping=mapping)
        self.assertEqual(datetime(2025, 4, 3), result.transactions[0].date)
        self.assertEqual(DateFormatConfidence.ASSUMED, result.date_format.confidence)
        self.assertTrue(any("assumed" in w for w in result.warnings))

    def test_prefer_month_first(self):
        mapping = ColumnMapping(date="Date", description="Description", amount="Amount", prefer_day_first=False)
        result = self.read("Date,Description,Amount\n03/04/2025,A,1\n", mapping=mapping)
        self.assertEqual(datetime(2025, 3, 4), result.transactions[0].date)

    def test_the_preference_never_overrides_the_evidence(self):
        mapping = ColumnMapping(date="Date", description="Description", amount="Amount", prefer_day_first=False)
        result = self.read("Date,Description,Amount\n25/03/2025,A,1\n", mapping=mapping)
        self.assertEqual(datetime(2025, 3, 25), result.transactions[0].date)
        self.assertEqual(DateFormatConfidence.CERTAIN, result.date_format.confidence)

    def test_an_explicit_format_skips_inference(self):
        result = self.read("Date,Description,Amount\n03/04/2025,A,1\n", date_format="%m/%d/%Y")
        self.assertEqual(datetime(2025, 3, 4), result.transactions[0].date)
        self.assertIsNone(result.date_format)
        self.assertEqual((), result.warnings)

    def test_the_mapping_can_carry_the_format(self):
        mapping = ColumnMapping(date="Date", description="Description", amount="Amount", date_format="%d/%m/%Y")
        result = self.read("Date,Description,Amount\n03/04/2025,A,1\n", mapping=mapping)
        self.assertEqual(datetime(2025, 4, 3), result.transactions[0].date)

    def test_the_argument_beats_the_mapping(self):
        mapping = ColumnMapping(date="Date", description="Description", amount="Amount", date_format="%d/%m/%Y")
        result = self.read("Date,Description,Amount\n03/04/2025,A,1\n", mapping=mapping, date_format="%m/%d/%Y")
        self.assertEqual(datetime(2025, 3, 4), result.transactions[0].date)

    def test_a_wrong_explicit_format_reports_each_row(self):
        result = self.read(GOOD, date_format="%d/%m/%Y")
        self.assertEqual(0, len(result.transactions))
        self.assertEqual(3, len(result.errors))

    def test_one_stray_row_does_not_make_the_column_unreadable(self):
        """Inference used to return nothing for the whole column because of a 'Total' row."""
        result = self.read("Date,Description,Amount\n03/04/2025,A,1\n25/03/2025,B,2\n26/03/2025,C,3\nTotal,,6\n")
        self.assertEqual([datetime(2025, 4, 3), datetime(2025, 3, 25), datetime(2025, 3, 26)], [t.date for t in result.transactions])
        self.assertEqual(1, len(result.errors))
        self.assertEqual(5, result.errors[0].line)
        self.assertTrue(any("did not match" in w for w in result.warnings))

    def test_a_stray_row_in_an_ambiguous_column_still_asks_for_a_decision(self):
        with self.assertRaises(AmbiguousDateFormatError):
            self.read("Date,Description,Amount\n03/04/2025,A,1\n04/05/2025,B,2\nTotal,,3\n")

    def test_no_consistent_format_warns_and_reports_per_row(self):
        result = self.read("Date,Description,Amount\nfoo,A,1\nbar,B,2\n")
        self.assertEqual(0, len(result.transactions))
        self.assertEqual(2, len(result.errors))
        self.assertTrue(any("No single date format" in w for w in result.warnings))

    def test_times_of_day_are_kept(self):
        result = self.read("Date,Description,Amount\n2025-03-04 14:05,A,1\n2025-03-05 09:30:15,B,2\n")
        self.assertEqual([datetime(2025, 3, 4, 14, 5), datetime(2025, 3, 5, 9, 30, 15)], [t.date for t in result.transactions])

    def test_an_empty_file_body_has_no_date_decision(self):
        result = self.read("Date,Description,Amount\n", delimiter=",", has_header=True)
        self.assertIsNone(result.date_format)
        self.assertEqual((), result.warnings)

    def test_a_blank_date_cell_is_a_row_error(self):
        result = self.read("Date,Description,Amount\n2025-03-04,A,1\n,B,2\n2025-03-06,C,3\n")
        self.assertEqual([(3, "Date")], [(e.line, e.column) for e in result.errors])
        self.assertEqual(2, len(result.transactions))
