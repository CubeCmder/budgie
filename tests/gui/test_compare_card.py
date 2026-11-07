"""What the "Compared with before" card says, without Qt: the rows, the tone of a change and the reasons for no figures."""
from datetime import date
from decimal import Decimal
from unittest import TestCase

from budgie.analysis.aggregate import Period
from budgie.analysis.compare import Comparison, Delta
from budgie.analysis.span import Span
from budgie.gui.logic.compare_card import Tone, change_text, compare_rows, nothing_to_compare


def dec(text):
    return Decimal(text)


def d(month, day, year=2026):
    return date(year, month, day)


MARCH = Span.of(Period.MONTH, d(3, 10))
DATA = (d(1, 5), d(3, 20))


def comparison(income=("1100", "1000"), expenses=("150", "200"), savings=("0", "0")):
    pair = lambda p: Delta(dec(p[0]), dec(p[1]))            # noqa: E731
    return Comparison(MARCH, MARCH, MARCH.previous(), pair(income), pair(expenses), pair(savings))


class TestChangeText(TestCase):
    def test_the_amount_and_the_share_of_what_it_was(self):
        self.assertEqual("+$100 · +10%", change_text(Delta(dec("1100"), dec("1000"))))
        self.assertEqual("-$50 · -25%", change_text(Delta(dec("150"), dec("200"))))

    def test_a_small_share_keeps_a_decimal_and_a_large_one_does_not(self):
        self.assertEqual("+$52 · +5.2%", change_text(Delta(dec("1052"), dec("1000"))))
        self.assertEqual("+$1,000 · +100%", change_text(Delta(dec("2000"), dec("1000"))))
        self.assertEqual("-$30 · -9.1%", change_text(Delta(dec("300"), dec("330"))))

    def test_no_share_when_nothing_was_there_before(self):
        self.assertEqual("+$200", change_text(Delta(dec("200"), dec("0"))))

    def test_no_change(self):
        self.assertEqual("no change", change_text(Delta(dec("200"), dec("200"))))
        self.assertEqual("no change", change_text(Delta(dec("0"), dec("0"))))


class TestRows(TestCase):
    def test_income_expenses_and_net_in_that_order(self):
        rows = compare_rows(comparison())
        self.assertEqual(["Income", "Expenses", "Net"], [r.name for r in rows])

    def test_the_figure_now_and_the_figure_before(self):
        income, expenses, net = compare_rows(comparison())
        self.assertEqual(("$1,100", "was $1,000"), (income.now, income.before))
        self.assertEqual(("$150", "was $200"), (expenses.now, expenses.before))
        self.assertEqual(("+$950", "was +$800"), (net.now, net.before))     # net carries its sign

    def test_a_net_that_is_a_loss_reads_with_a_minus(self):
        net = compare_rows(comparison(income=("100", "500"), expenses=("300", "200")))[2]
        self.assertEqual(("-$200", "was +$300"), (net.now, net.before))

    def test_more_income_and_less_spending_are_good_news_and_the_arrows_follow_the_figure(self):
        income, expenses, net = compare_rows(comparison())
        self.assertEqual((Tone.GOOD, "▲"), (income.tone, income.arrow))
        self.assertEqual((Tone.GOOD, "▼"), (expenses.tone, expenses.arrow))
        self.assertEqual((Tone.GOOD, "▲"), (net.tone, net.arrow))

    def test_less_income_and_more_spending_are_bad_news(self):
        income, expenses, net = compare_rows(comparison(income=("900", "1000"), expenses=("250", "200")))
        self.assertEqual((Tone.BAD, "▼"), (income.tone, income.arrow))
        self.assertEqual((Tone.BAD, "▲"), (expenses.tone, expenses.arrow))
        self.assertEqual((Tone.BAD, "▼"), (net.tone, net.arrow))

    def test_a_figure_that_did_not_move_is_neutral_and_has_no_arrow(self):
        income = compare_rows(comparison(income=("1000", "1000")))[0]
        self.assertEqual((Tone.NEUTRAL, "", "no change"), (income.tone, income.arrow, income.change))


class TestNothingToCompare(TestCase):
    def test_a_period_with_a_period_before_it_can_be_compared(self):
        self.assertIsNone(nothing_to_compare(MARCH, DATA, d(4, 2)))
        self.assertIsNone(nothing_to_compare(MARCH, DATA, d(3, 12)))

    def test_no_data_means_no_comparison(self):
        self.assertEqual("There are no transactions to compare.", nothing_to_compare(None, None, d(4, 2)))
        self.assertEqual("There are no transactions to compare.", nothing_to_compare(MARCH, None, d(4, 2)))
        self.assertEqual("There are no transactions to compare.", nothing_to_compare(None, DATA, d(4, 2)))

    def test_the_whole_data_is_asked_to_pick_a_period(self):
        everything = Span.between(*DATA)
        self.assertIn("Pick a week, month, quarter or year", nothing_to_compare(everything, DATA, d(4, 2)))

    def test_a_period_that_has_not_begun(self):
        self.assertEqual("This period has not started yet.", nothing_to_compare(MARCH, DATA, d(2, 20)))

    def test_a_period_before_the_first_day_of_data_names_that_day(self):
        january = Span.of(Period.MONTH, d(1, 10))
        self.assertEqual("The ledger starts on January 5, 2026, so nothing lies before this period.",
                         nothing_to_compare(january, DATA, d(4, 2)))

    def test_a_period_that_starts_on_the_first_day_of_data_has_nothing_before_it_either(self):
        january = Span.of(Period.MONTH, d(1, 10))
        self.assertIsNotNone(nothing_to_compare(january, (d(1, 1), d(3, 20)), d(4, 2)))

    def test_a_period_before_that_ends_on_the_first_day_of_data_can_be_compared(self):
        self.assertIsNone(nothing_to_compare(MARCH, (d(2, 28), d(3, 20)), d(4, 2)))           # one day of February
        self.assertIsNotNone(nothing_to_compare(MARCH, (d(3, 1), d(3, 20)), d(4, 2)))         # none

    def test_a_period_whose_before_reaches_into_the_data_can_be_compared(self):
        february = Span.of(Period.MONTH, d(2, 10))
        self.assertIsNone(nothing_to_compare(february, DATA, d(4, 2)))               # January holds data from the 5th
