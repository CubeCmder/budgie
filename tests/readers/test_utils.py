from decimal import Decimal
from unittest import TestCase
from budgie.readers.utils import parse_money

class TestMoneyParser(TestCase):
    def test_empty_string_returns_zero(self):
        self.assertEqual(Decimal(0), parse_money(""))

    def test_parenthesis_returns_negative(self):
        self.assertEqual(Decimal(-1), parse_money("(1)"))

    def test_can_parse_away_money_symbol(self):
        self.assertEqual(Decimal(3), parse_money("$3"))
        self.assertEqual(Decimal(-3), parse_money("$(3)"))

    def test_keeps_comma_as_thousands_separator_when_period_present(self):
        self.assertEqual(Decimal('1234.56'), parse_money("1,234.56"))

    def test_comma_as_separator_is_european_decimal(self):
        self.assertEqual(Decimal('1234.56'), parse_money("1234,56"))

    def test_malformed_raises(self):
        with self.assertRaises(ValueError):
            parse_money("1.234,56")


class TestMoneySeparators(TestCase):
    """Telling a thousands separator from a decimal one, cell by cell."""

    def check(self, cases):
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(Decimal(expected), parse_money(text))

    def test_lone_comma_before_three_digits_is_a_thousands_separator(self):
        """'1,234' is one thousand two hundred thirty-four, not 1.234 (a 1000x error)."""
        self.check({
            "1,234": "1234",
            "$1,234": "1234",
            "12,345": "12345",
            "123,456": "123456",
            "-1,234": "-1234",
            "(1,234)": "-1234",
        })

    def test_repeated_commas_are_thousands_separators(self):
        self.check({"1,234,567": "1234567", "1,234,567.89": "1234567.89", "-12,345,678": "-12345678"})

    def test_lone_comma_is_a_decimal_comma_otherwise(self):
        self.check({
            "1234,56": "1234.56",
            "12,5": "12.5",
            "1,23": "1.23",
            "0,123": "0.123",       # a leading zero cannot start a thousands group
            "1234,567": "1234.567",  # four digits before the comma: not a thousands group
            "0,50": "0.50",
        })

    def test_when_both_appear_the_last_one_is_the_decimal_separator(self):
        self.check({"1,234.56": "1234.56", "12,345.6": "12345.6", "1,234,567.8": "1234567.8"})

    def test_plain_numbers(self):
        self.check({"1234.56": "1234.56", "1234": "1234", ".5": "0.5", "5.": "5", "0.001": "0.001", "0": "0"})

    def test_spaces_and_apostrophes_are_grouping(self):
        self.check({
            "1 234,56": "1234.56",
            "1\u00a0234,56": "1234.56",      # no-break space
            "1\u202f234,56": "1234.56",      # narrow no-break space (French)
            "1'234.50": "1234.50",           # Swiss
            "1\u2019234.50": "1234.50",
            " 12.50 ": "12.50",
        })

    def test_currency_symbols_are_dropped(self):
        self.check({"$3": "3", "€12,50": "12.50", "£1,234.50": "1234.50", "¥500": "500", "-$5.00": "-5.00", "$-5.00": "-5.00"})

    def test_result_is_exact_decimal_not_float(self):
        self.assertIsInstance(parse_money("0.1"), Decimal)
        self.assertEqual(Decimal("0.3"), parse_money("0.1") + parse_money("0.2"))
        self.assertEqual("1234.56", str(parse_money("1,234.56")))

    def test_trailing_zeros_are_preserved(self):
        self.assertEqual("5.00", str(parse_money("5.00")))
        self.assertEqual("12.50", str(parse_money("12,50")))


class TestMoneySigns(TestCase):
    """Every way a bank writes 'negative', and the direction markers."""

    def check(self, cases):
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(Decimal(expected), parse_money(text))

    def test_negative_forms(self):
        self.check({
            "-5": "-5",
            "5-": "-5",                 # trailing minus
            "(5)": "-5",                # accounting parentheses
            "-12.34": "-12.34",
            "12.34-": "-12.34",
            "(12.34)": "-12.34",
            "(1,234.56)": "-1234.56",
            "\u221212.34": "-12.34",    # Unicode minus sign
            "12.34\u2212": "-12.34",
        })

    def test_plus_sign_is_ignored(self):
        self.check({"+5.00": "5.00", "5.00+": "5.00"})

    def test_direction_markers_are_not_supported_yet(self):
        """CR/DR used to be understood; until a bank needs it they raise like any other letters."""
        for text in ("12.34 DR", "DR 12.34", "12.34 CR", "CR 12.34"):
            with self.subTest(text=text):
                with self.assertRaises(ValueError):
                    parse_money(text)

    def test_conflicting_signs_raise(self):
        for text in ("(5)-", "--5", "(-5)", "-(5)", "5--"):
            with self.subTest(text=text):
                with self.assertRaises(ValueError):
                    parse_money(text)


class TestMoneyDecimalOption(TestCase):
    """decimal= makes parsing deterministic for a file whose convention is known."""

    def test_european_file(self):
        cases = {"1.234,56": "1234.56", "1.234.567,5": "1234567.5", "1234,56": "1234.56", "1.234": "1234", "12,5": "12.5", "-1.234,56": "-1234.56"}
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(Decimal(expected), parse_money(text, decimal=","))

    def test_comma_is_a_decimal_when_told_so_even_with_three_digits(self):
        self.assertEqual(Decimal("1.234"), parse_money("1,234", decimal=","))

    def test_north_american_file(self):
        cases = {"1,234.56": "1234.56", "1,234": "1234", "1,234,567.5": "1234567.5", "1234.56": "1234.56"}
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(Decimal(expected), parse_money(text, decimal="."))

    def test_the_other_convention_is_rejected(self):
        for text, decimal in (("1.234,56", "."), ("1,234.56", ",")):
            with self.subTest(text=text, decimal=decimal):
                with self.assertRaises(ValueError):
                    parse_money(text, decimal=decimal)

    def test_misplaced_grouping_is_rejected(self):
        for text in ("12,34,56", "1,2,3", "1234,567,890", "1,23,456"):
            with self.subTest(text=text):
                with self.assertRaises(ValueError):
                    parse_money(text, decimal=".")

    def test_invalid_option_raises(self):
        for decimal in (";", "", " ", "dot"):
            with self.subTest(decimal=decimal):
                with self.assertRaises(ValueError):
                    parse_money("1", decimal=decimal)

    def test_blank_is_still_zero(self):
        self.assertEqual(Decimal(0), parse_money("  ", decimal=","))


class TestMoneyErrors(TestCase):
    """Anything that is not clearly a number raises, quoting the original cell."""

    def test_not_a_number_raises(self):
        for text in ("N/A", "abc", "TOTAL", "--", "-", "()", "$", "12.34.56.78", "1e5", "12 34 abc"):
            with self.subTest(text=text):
                with self.assertRaises(ValueError):
                    parse_money(text)

    def test_ambiguous_separators_raise_with_a_hint(self):
        """1.234,56 is European; refuse to guess unless the caller says so."""
        with self.assertRaises(ValueError) as context:
            parse_money("1.234,56")
        self.assertIn("decimal", str(context.exception))

    def test_repeated_decimal_points_raise(self):
        for text in ("1.234.567", "1.5.5"):
            with self.subTest(text=text):
                with self.assertRaises(ValueError):
                    parse_money(text)

    def test_bad_thousands_grouping_raises(self):
        for text in ("1,2,3", "12,34,56", "1,234,5", "1234,567,890"):
            with self.subTest(text=text):
                with self.assertRaises(ValueError):
                    parse_money(text)

    def test_message_quotes_the_original_cell_not_the_stripped_one(self):
        """It used to print an empty string for 'N/A' because the letters were removed first."""
        with self.assertRaises(ValueError) as context:
            parse_money("N/A")
        self.assertIn("'N/A'", str(context.exception))

        with self.assertRaises(ValueError) as context:
            parse_money("$ 1,2,3")
        self.assertIn("'$ 1,2,3'", str(context.exception))

    def test_letters_are_not_blamed_on_digit_grouping(self):
        """The reason given must match the problem: 'N/A' is not a grouping error."""
        for text in ("N/A", "abc", "12 apples"):
            with self.subTest(text=text):
                with self.assertRaises(ValueError) as context:
                    parse_money(text)
                self.assertNotIn("grouping", str(context.exception))

    def test_bad_grouping_says_grouping(self):
        with self.assertRaises(ValueError) as context:
            parse_money("1,2,3")
        self.assertIn("grouping", str(context.exception))

    def test_conflicting_sign_message_says_so(self):
        with self.assertRaises(ValueError) as context:
            parse_money("(-5)")
        self.assertIn("sign", str(context.exception))
