import os, pathlib

import budgie.readers.csv_data_parser as csv_reader
from unittest import TestCase
from unittest.mock import patch, mock_open

TEST_CSV_STREAM = (
    r"\n\n\n"
    r'Date,Description,Amount'
    r'2026-03-30,"COSTCO WHOLESALE W505 LONGUEUIL, QC",238.81,,5268********0386'
    r'2026-03-16,"COSTCO WHOLESALE W505 LONGUEUIL, QC",99.62,,5268********0386'
    r'2026-02-27,PRE-AUTHORIZED PAYMENT - THANK YOU,,296.74,5268********0386'
    r'2026-02-13,BONUS OFFER OFFRE BONIS,,65.00,5268********0386'
    r'2026-02-06,"COSTCO WHOLESALE W505 LONGUEUIL, QC",40.46,,5268********0386'
    r'2026-02-06,"COSTCO WHOLESALE W505 LONGUEUIL, QC",3.45,,5268********0386'
    r'2026-02-02,"COSTCO WHOLESALE W505 LONGUEUIL, QC",317.83,,5268********0386'
)

class TestDetectDelimiter(TestCase):


    @patch("builtins.open", new_callable=mock_open, read_data="")
    def test_empty_file_raises(self, mock_file):
        """Should raise ValueError when the file is completely empty."""
        with self.assertRaises(ValueError):
            result = csv_reader.detect_delimiter("empty.csv")
            self.assertEqual(result, ",")

    @patch(
        "builtins.open",
        new_callable=mock_open,
        read_data="a,b,c\n1,2,3\n4,5,6\n",
    )
    def test_detects_comma(self, mock_file):
        """Should correctly identify a comma-delimited file structure."""
        result = csv_reader.detect_delimiter("data.csv")
        self.assertEqual(result, ",")

    @patch(
        "builtins.open",
        new_callable=mock_open,
        read_data="id\tname\tage\n1\tAlice\t30\n2\tBob\t25\n",
    )
    def test_detects_tab(self, mock_file):
        """Should correctly identify a tab-delimited file structure."""
        result = csv_reader.detect_delimiter("data.tsv")
        self.assertEqual(result, "\t")

    @patch(
        "builtins.open",
        new_callable=mock_open,
        read_data="col1;col2\nval1;val2\n;;\n",
    )
    def test_detects_semicolon_with_empty_values(self, mock_file):
        """Should identify semicolons even when some fields are empty."""
        result = csv_reader.detect_delimiter("data.csv")
        self.assertEqual(result, ";")

    @patch(
        "builtins.open",
        new_callable=mock_open,
        read_data="a,b|c;d\n1,2|3;4\n5,6|7;8\n",
    )
    def test_candidate_delimiters_override(self, mock_file):
        """Should only check custom delimiters if candidate_delimiters is overridden."""
        # The sample has commas, pipes, and semicolons, but we force it to only look for pipe
        result = csv_reader.detect_delimiter("data.txt", candidate_delimiters="|")
        self.assertEqual(result, "|")

    @patch("builtins.open", new_callable=mock_open)
    def test_stops_reading_after_ten_valid_lines(self, mock_file):
        """Should stop scanning metrics once it hits the 10 line safety threshold."""
        # Generate 15 lines of comma-separated dummy text
        fifteen_lines = "\n".join(["a,b"] * 15)
        mock_file.return_value.read.return_value = fifteen_lines

        result = csv_reader.detect_delimiter("large_data.csv")

        # The algorithm should still robustly parse out the comma
        self.assertEqual(result, ",")

    @patch(
        "builtins.open",
        new_callable=mock_open,
        read_data="\n\n\n\n\n\n\n\n\n\n",
    )
    def test_empty_lines_raises(self, mock_file):
        """Should return ',' when the lines don't have a reliable, repeating character match."""
        with self.assertRaises(ValueError):
            csv_reader.detect_delimiter("messy.txt")

    @patch(
        "builtins.open",
        new_callable=mock_open,
        read_data="a,b,c\na;b,c\na b c\n"
    )
    def test_raises_when_not_uniform(self, mock_file):
        """Should raise when the lines don't have a reliable, repeating character match."""
        with self.assertRaises(ValueError):
            csv_reader.detect_delimiter("messy.txt")

    @patch(
        "builtins.open",
        new_callable=mock_open,
        read_data="a,b;c\na,b;c\n"
                  "a,b;c\na,b;c\n"
    )
    def test_raises_when_score_is_tied(self, mock_file):
        """Should raise when different candidates tie scores."""
        with self.assertRaises(ValueError):
            csv_reader.detect_delimiter("messy.txt")

class TestCSVHasHeader(TestCase):

    def test_empty_or_single_row_returns_false(self):
        """Should return False if data is empty or contains fewer than 2 rows."""
        result, _ = csv_reader.csv_has_header([])
        self.assertFalse(result)
        self.assertEqual(_, (0, 0))

        result, _ = csv_reader.csv_has_header([["Header1", "Header2"]])
        self.assertFalse(result)
        self.assertEqual(_, (0, 0))

    def test_empty_first_row_returns_false(self):
        """Should return False if the first row is completely empty."""
        rows = [[], ["data1", "data2"]]
        result, _ = csv_reader.csv_has_header(rows)
        self.assertFalse(result)
        self.assertEqual(_, (0, 0))

    def test_type_divergence_digit_vs_string(self):
        """Should return True when header contains text and data contains digits (classic pattern)."""
        rows = [
            ["Name", "Age", "Score"],  # Text
            ["Alice", "25", "95"],  # Digits trigger heavy votes_for_header
            ["Bob", "30", "88"],
        ]
        result, _ = csv_reader.csv_has_header(rows)
        self.assertTrue(result)

    def test_type_divergence_reversed(self):
        """Should return False if the top row looks like a uniform data digit row."""
        rows = [
            ["123", "456"],  # Uniform digit row looks like regular data
            ["abc", "xyz"],
            ["def", "uvw"],
        ]
        result, _ = csv_reader.csv_has_header(rows)
        self.assertFalse(result)

    def test_case_variance_upper_vs_lower(self):
        """Should return True if header is UPPERCASE and data is lowercase."""
        rows = [
            ["NAME", "CITY"],  # UPPERCASE
            ["alice", "toronto"],  # lowercase
            ["bob", "montreal"],
        ]
        result, _ = csv_reader.csv_has_header(rows)
        self.assertTrue(result)

    def test_string_structural_length_variance(self):
        """Should detect variance based on string structural length variations."""
        rows = [
            ["First Name", "Status Header Line"],  # Longer text
            ["John", "Active"],  # Shorter text
            ["Mary", "Pending"],
        ]
        result, _ = csv_reader.csv_has_header(rows)
        self.assertTrue(result)

    def test_caps_evaluation_to_sample_size(self):
        """Should limit performance analysis to sample_size rows even if massive list is supplied."""
        # Setup 100 rows where only the first few rows carry distinguishing structural patterns
        rows = [["Name", "ID"]] + [["alice", "1"]] * 99

        # Test normal performance with custom sample size constraint
        result, _ = csv_reader.csv_has_header(rows, sample_size=3)
        self.assertTrue(result)

    def test_skips_empty_sub_rows(self):
        """Should cleanly bypass embedded empty rows without breaking layout evaluations."""
        rows = [
            ["Name", "Age"],
            [],  # Empty middle row should be skipped cleanly
            ["Alice", "25"],
        ]

        result, _ = csv_reader.csv_has_header(rows)
        self.assertTrue(result)

    def test_mismatched_column_lengths(self):
        """Should handle rows with fewer columns than the header row securely."""
        rows = [
            ["Name", "Age", "ExtraColumn"],
            ["Alice", "25"],  # Short data row safely evaluated using min() bounds
            ["Bob", "30"],
        ]
        result, _ = csv_reader.csv_has_header(rows)
        self.assertTrue(result)

TEST_CSV_DATA = (
    ['Date','Description','Amount'],
    ['2026-03-30','"COSTCO WHOLESALE W505 LONGUEUIL, QC"','238.81'],
    ['2026-02-27','PRE-AUTHORIZED PAYMENT - THANK YOU','296.74'],
)


class TestCSVReader(TestCase):
    def test_raises_file_not_found(self):
        with self.assertRaises(FileNotFoundError):
            csv_reader.parse('this/path/does/not/exist')

    # Patch 'csv_reader.detect_delimiter' so it doesn't try to open the fake file early
    @patch("budgie.readers.csv_data_parser.detect_delimiter", return_value=",")
    def test_raises_unknown_encoding(self, mock_detect):
        # We patch builtins.open to side_effect (raise) a LookupError.
        with patch("builtins.open", side_effect=LookupError):
            with self.assertRaises(LookupError) as context:
                csv_reader.parse("this/path/does/not/exist", encoding="unknown")

    def test_csv_with_various_delimiters(self):
        """Tests that the parser automatically identifies and splits data using different delimiters."""
        delimiters = [",", "\t", ";", "|"]

        for delim in delimiters:
            with self.subTest(delimiter=delim):
                # 1. Stitch the data matrix into a flat string using the current delimiter
                stitched_string = "\n".join(
                    [delim.join(row) for row in TEST_CSV_DATA]
                )

                # 2. Add empty rows
                stitched_string = "\n\n\n" + stitched_string

                # 3. Patch builtins.open with the dynamic string structure
                with patch("builtins.open", mock_open(read_data=stitched_string)):
                    result = csv_reader.parse("this/path/does/not/exist")

                # 4. Assertions (The csv.reader unquotes values automatically)
                self.assertEqual(
                    result.header, ["Date", "Description", "Amount"]
                )
                self.assertEqual(
                    result.data[0],
                    ["2026-03-30", "COSTCO WHOLESALE W505 LONGUEUIL, QC", "238.81"],
                )
                self.assertEqual(
                    result.data[1],
                    [
                        "2026-02-27",
                        "PRE-AUTHORIZED PAYMENT - THANK YOU",
                        "296.74",
                    ],
                )
                self.assertEqual(result.delimiter, delim)

    def test_csv_no_headers(self):
        """Tests that the parser automatically identifies and splits data using different delimiters."""
        delimiter = ","

        # 1. Stitch the data matrix into a flat string using the current delimiter
        stitched_string = "\n".join(
            [delimiter.join(row) for row in TEST_CSV_DATA[1:]]
        )

        # 2. Patch builtins.open with the dynamic string structure
        with patch("builtins.open", mock_open(read_data=stitched_string)):
            result = csv_reader.parse("this/path/does/not/exist")

        # 4. Assertions (The csv.reader unquotes values automatically)
        self.assertEqual(
            result.header, None
        )
        self.assertEqual(
            result.data[0],
            ["2026-03-30", "COSTCO WHOLESALE W505 LONGUEUIL, QC", "238.81"],
        )
        self.assertEqual(
            result.data[1],
            [
                "2026-02-27",
                "PRE-AUTHORIZED PAYMENT - THANK YOU",
                "296.74",
            ],
        )
        self.assertEqual(result.delimiter, delimiter)

