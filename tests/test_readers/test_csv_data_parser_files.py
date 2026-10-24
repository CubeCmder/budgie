"""parse() / detect_delimiter() against real files on disk.

The mock-based tests in test_csv_readers.py cover the heuristics; these cover what only a real file
exercises: byte encodings, physical line numbers, and layouts found in actual bank exports.
"""
import os
import tempfile
from unittest import TestCase

from budgie.readers import csv_data_parser
from budgie.readers.csv_data_parser import csv_has_header, detect_delimiter, parse

HEADER = "Date,Description,Amount"
ROWS = "2025-03-04,COFFEE,-4.50\n2025-03-05,GROCER,-80.00\n2025-03-06,RENT,-1450.00\n"


class FileTestCase(TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = directory.name

    def write(self, text, name="file.csv", encoding="utf-8", raw=None):
        path = os.path.join(self.directory, name)
        with open(path, "wb") as handle:
            handle.write(raw if raw is not None else text.encode(encoding))
        return path


class TestEncoding(FileTestCase):
    def test_plain_utf8(self):
        parsed = parse(self.write(f"{HEADER}\n{ROWS}"))
        self.assertEqual(["Date", "Description", "Amount"], parsed.header)

    def test_a_utf8_bom_is_not_part_of_the_first_header_cell(self):
        """Excel writes U+FEFF first; it used to turn 'Date' into '\\ufeffDate' and break the mapping."""
        parsed = parse(self.write("\ufeff" + f"{HEADER}\n{ROWS}"))
        self.assertEqual("Date", parsed.header[0])
        self.assertEqual("utf-8-sig", parsed.encoding)

    def test_windows_1252_is_read_when_utf8_fails(self):
        path = self.write(f"{HEADER}\n2025-03-04,CAFÉ – crème,-4.50\n2025-03-05,A,-1\n", encoding="cp1252")
        parsed = parse(path)
        self.assertEqual("CAFÉ – crème", parsed.data[0][1])
        self.assertEqual("cp1252", parsed.encoding)

    def test_the_encoding_used_is_reported(self):
        self.assertEqual("utf-8-sig", parse(self.write(f"{HEADER}\n{ROWS}")).encoding)

    def test_an_explicit_encoding_is_used_as_given_with_no_fallback(self):
        path = self.write(f"{HEADER}\n2025-03-04,CAFÉ,-4.50\n2025-03-05,A,-1\n", encoding="cp1252")
        with self.assertRaises(ValueError) as context:
            parse(path, encoding="utf-8")
        self.assertIn("utf-8", str(context.exception))
        self.assertIn(path, str(context.exception))  # says which file, unlike a bare UnicodeDecodeError
        self.assertNotIsInstance(context.exception, UnicodeDecodeError)

    def test_an_explicit_encoding_that_matches_works(self):
        path = self.write(f"{HEADER}\n2025-03-04,CAFÉ,-4.50\n2025-03-05,A,-1\n", encoding="cp1252")
        parsed = parse(path, encoding="cp1252")
        self.assertEqual("CAFÉ", parsed.data[0][1])

    def test_undecodable_in_every_candidate_raises_a_clear_value_error(self):
        # 0x81 is not valid UTF-8 and is undefined in Windows-1252.
        path = self.write("", raw=b"Date,Description,Amount\n2025-03-04,\x81,1\n2025-03-05,B,2\n")
        with self.assertRaises(ValueError) as context:
            parse(path)
        self.assertIn(path, str(context.exception))

    def test_an_unknown_codec_raises_lookup_error(self):
        with self.assertRaises(LookupError):
            parse(self.write(f"{HEADER}\n{ROWS}"), encoding="no-such-codec")

    def test_a_missing_file_raises_file_not_found(self):
        with self.assertRaises(FileNotFoundError):
            parse(os.path.join(self.directory, "nope.csv"))


class TestLineNumbers(FileTestCase):
    """Rows remember the physical line they start on, so errors can point at the file."""

    def test_simple_file(self):
        parsed = parse(self.write(f"{HEADER}\n{ROWS}"))
        self.assertEqual(1, parsed.header_line)
        self.assertEqual((2, 3, 4), parsed.data_lines)

    def test_blank_lines_count_as_lines(self):
        parsed = parse(self.write(f"\n\n{HEADER}\n\n2025-03-04,A,1\n\n2025-03-05,B,2\n"))
        self.assertEqual(3, parsed.header_line)
        self.assertEqual((5, 7), parsed.data_lines)

    def test_a_quoted_field_spanning_lines_shifts_what_follows(self):
        parsed = parse(self.write(f'{HEADER}\n2025-03-04,"line one\nline two",1\n2025-03-05,B,2\n'))
        self.assertEqual((2, 4), parsed.data_lines)
        self.assertEqual("line one\nline two", parsed.data[0][1])

    def test_windows_line_endings(self):
        parsed = parse(self.write((HEADER + "\n" + ROWS).replace("\n", "\r\n")))
        self.assertEqual((2, 3, 4), parsed.data_lines)
        self.assertEqual("-4.50", parsed.data[0][2])

    def test_lines_align_with_rows(self):
        parsed = parse(self.write(f"{HEADER}\n{ROWS}"))
        self.assertEqual(len(parsed.data), len(parsed.data_lines))

    def test_a_headerless_file_has_no_header_line(self):
        parsed = parse(self.write(ROWS), has_header=False)
        self.assertIsNone(parsed.header_line)
        self.assertEqual((1, 2, 3), parsed.data_lines)


class TestPreamble(FileTestCase):
    """Title and metadata lines above the table are skipped; the physical lines stay accurate."""

    def test_title_lines_are_skipped(self):
        parsed = parse(self.write(f"Account Statement\nPeriod: January\n{HEADER}\n{ROWS}"))
        self.assertEqual(["Date", "Description", "Amount"], parsed.header)
        self.assertEqual(2, parsed.preamble_lines)
        self.assertEqual(3, parsed.header_line)
        self.assertEqual((4, 5, 6), parsed.data_lines)

    def test_two_cell_metadata_rows_are_skipped_above_a_wider_table(self):
        text = "Account:,1234\nPeriod:,Jan\nDate,Description,Debit,Credit,Balance\n" + \
               "2025-03-04,COFFEE,4.50,,100\n2025-03-05,GROCER,80.00,,20\n"
        parsed = parse(self.write(text))
        self.assertEqual(2, parsed.preamble_lines)
        self.assertEqual("Date", parsed.header[0])

    def test_a_clean_file_has_no_preamble(self):
        self.assertEqual(0, parse(self.write(f"{HEADER}\n{ROWS}")).preamble_lines)

    def test_a_header_one_column_narrower_than_its_data_is_not_dropped(self):
        """Some exports end every data row with a trailing comma; the header must survive that."""
        parsed = parse(self.write("Date,Description,Amount\n2025-03-04,A,1,\n2025-03-05,B,2,\n2025-03-06,C,3,\n"))
        self.assertEqual(0, parsed.preamble_lines)
        self.assertEqual(["Date", "Description", "Amount"], parsed.header)

    def test_an_explicitly_headerless_file_keeps_its_first_row(self):
        parsed = parse(self.write(ROWS), has_header=False)
        self.assertEqual(0, parsed.preamble_lines)
        self.assertEqual(3, len(parsed.data))

    def test_a_single_row_is_never_treated_as_preamble(self):
        parsed = parse(self.write("only,one,row\n"), has_header=False)
        self.assertEqual(1, len(parsed.data))


class TestHeaderDetection(FileTestCase):
    def test_a_headerless_file_the_heuristic_rejects_is_not_given_a_header(self):
        """csv_has_header returns a tuple, which is always truthy: parse() must use its [0]."""
        rows = [["123", "456"], ["abc", "xyz"], ["def", "uvw"]]
        self.assertFalse(csv_has_header(rows)[0])  # the premise

        parsed = parse(self.write("123,456\nabc,xyz\ndef,uvw\n"))
        self.assertIsNone(parsed.header)
        self.assertEqual(3, len(parsed.data))

    def test_a_clear_header_is_detected(self):
        parsed = parse(self.write("Name,Age,Score\nAlice,25,95\nBob,30,88\n"))
        self.assertEqual(["Name", "Age", "Score"], parsed.header)
        self.assertEqual(2, len(parsed.data))

    def test_has_header_true_forces_it(self):
        parsed = parse(self.write("123,456\nabc,xyz\ndef,uvw\n"), has_header=True)
        self.assertEqual(["123", "456"], parsed.header)

    def test_has_header_false_forces_none(self):
        parsed = parse(self.write("Name,Age\nAlice,25\nBob,30\n"), has_header=False)
        self.assertIsNone(parsed.header)
        self.assertEqual(3, len(parsed.data))

    def test_a_file_of_only_blank_lines_does_not_crash_with_a_forced_header(self):
        parsed = parse(self.write("\n\n\n"), has_header=True, delimiter=",")
        self.assertIsNone(parsed.header)
        self.assertEqual((), parsed.data)

    def test_a_column_empty_in_every_data_row_does_not_divide_by_zero(self):
        """A 'Credit' column in a month with no credits."""
        rows = [["Date", "Description", "Debit", "Credit"], ["2025-03-04", "COFFEE", "4.50", ""], ["2025-03-05", "GROCER", "80.00", ""]]
        decision, votes = csv_has_header(rows)
        self.assertTrue(decision)

        parsed = parse(self.write("Date,Description,Debit,Credit\n2025-03-04,COFFEE,4.50,\n2025-03-05,GROCER,80.00,\n"))
        self.assertEqual("Credit", parsed.header[3])

    def test_the_decision_and_the_votes_are_both_returned(self):
        decision, votes = csv_has_header([["Name", "Age"], ["Alice", "25"], ["Bob", "30"]])
        self.assertTrue(decision)
        self.assertGreater(votes[0], votes[1])


class TestDelimiterWithRealFiles(FileTestCase):
    def test_each_common_delimiter(self):
        for delimiter in (",", ";", "\t", "|"):
            with self.subTest(delimiter=repr(delimiter)):
                text = "\n".join(delimiter.join(row) for row in (
                    ["Date", "Description", "Amount"], ["2025-03-04", "A B", "1"], ["2025-03-05", "C D", "2"], ["2025-03-06", "E F", "3"]))
                self.assertEqual(delimiter, detect_delimiter(self.write(text)))

    def test_a_header_with_spaces_does_not_confuse_a_comma_file(self):
        """Regression guard: spaces appear in the header but not on every line."""
        path = self.write("Trans Date,Post Date,Amount\n2025-03-04,2025-03-05,1.00\n2025-03-06,2025-03-07,2.00\n")
        self.assertEqual(",", detect_delimiter(path))

    def test_a_title_line_above_the_table_does_not_break_detection(self):
        path = self.write(f"Account Statement\n{HEADER}\n{ROWS}")
        self.assertEqual(",", detect_delimiter(path))

    def test_several_title_lines_above_the_table(self):
        title = "Account Statement\nAccount: 1234\nFrom: Jan 1\nTo: Mar 1\nRun date: Mar 2\n"
        self.assertEqual(",", detect_delimiter(self.write(title + HEADER + "\n" + ROWS * 4)))

    def test_title_lines_above_a_semicolon_table(self):
        text = "Releve de compte\nDate;Description;Montant\n2025-03-04;A b;1,5\n2025-03-05;C d;2,5\n2025-03-06;E f;3,5\n"
        self.assertEqual(";", detect_delimiter(self.write(text)))

    def test_a_totals_line_after_a_short_table(self):
        path = self.write(f"{HEADER}\n{ROWS}Total\n")
        self.assertEqual(",", detect_delimiter(path))

    def test_a_title_and_a_totals_line_together(self):
        path = self.write(f"Statement\n{HEADER}\n{ROWS}Total\n")
        self.assertEqual(",", detect_delimiter(path))

    def test_a_clean_file_is_decided_by_its_first_window(self):
        """The strict result must not change for ordinary files."""
        self.assertEqual(",", detect_delimiter(self.write(f"{HEADER}\n{ROWS * 5}")))

    def test_a_large_file_cut_mid_line_by_the_sample_limit(self):
        rows = "".join(f"2025-03-{(i % 28) + 1:02d},MERCHANT NUMBER {i},-{i}.00\n" for i in range(600))
        path = self.write(f"{HEADER}\n{rows}")
        self.assertGreater(os.path.getsize(path), 8192)
        self.assertEqual(",", detect_delimiter(path))

    def test_no_consistent_delimiter_still_raises(self):
        path = self.write("alpha beta\ngamma;delta\nepsilon|zeta\neta\ttheta\niota,kappa\n")
        with self.assertRaises(ValueError):
            detect_delimiter(path)

    def test_two_delimiters_that_tie_still_raise(self):
        path = self.write("a,b;c\na,b;c\na,b;c\na,b;c\n")
        with self.assertRaises(ValueError):
            detect_delimiter(path)

    def test_a_tiny_file_is_judged_whole(self):
        """With under three lines there is nothing to skip: a title line makes it inconclusive."""
        with self.assertRaises(ValueError):
            detect_delimiter(self.write("Title\nDate,Amount\n"))

    def test_an_empty_file_raises(self):
        with self.assertRaises(ValueError):
            detect_delimiter(self.write(""))

    def test_a_file_of_blank_lines_raises(self):
        with self.assertRaises(ValueError):
            detect_delimiter(self.write("\n\n\n\n"))

    def test_candidates_can_be_restricted(self):
        path = self.write("a,b|c\n1,2|3\n4,5|6\n")
        self.assertEqual("|", detect_delimiter(path, candidate_delimiters="|"))

    def test_a_forced_delimiter_skips_detection(self):
        parsed = parse(self.write("Date;Description;Amount\n2025-03-04;A;1\n2025-03-05;B;2\n"), delimiter=";")
        self.assertEqual(";", parsed.delimiter)
        self.assertEqual(["Date", "Description", "Amount"], parsed.header)


class TestParseResultShape(FileTestCase):
    def test_header_is_a_list_and_rows_are_lists(self):
        parsed = parse(self.write(f"{HEADER}\n{ROWS}"))
        self.assertIsInstance(parsed.header, list)
        self.assertIsInstance(parsed.data, tuple)
        self.assertTrue(all(isinstance(row, list) for row in parsed.data))

    def test_blank_lines_are_not_rows(self):
        parsed = parse(self.write(f"{HEADER}\n\n2025-03-04,A,1\n\n\n2025-03-05,B,2\n"))
        self.assertEqual(2, len(parsed.data))

    def test_quoted_delimiters_stay_inside_the_cell(self):
        parsed = parse(self.write(f'{HEADER}\n2025-03-04,"COSTCO, LONGUEUIL, QC",-4.50\n2025-03-05,GROCER,-80.00\n'))
        self.assertEqual("COSTCO, LONGUEUIL, QC", parsed.data[0][1])
        self.assertEqual(3, len(parsed.data[0]))

    def test_escaped_quotes(self):
        parsed = parse(self.write(f'{HEADER}\n2025-03-04,"THE ""BEST"" SHOP",-4.50\n2025-03-05,GROCER,-80.00\n'))
        self.assertEqual('THE "BEST" SHOP', parsed.data[0][1])
