"""What the stat cards say about how their figure moved, without Qt: the words, the tone and when there is nothing to say."""
from datetime import date, datetime
from decimal import Decimal
from unittest import TestCase
from uuid import uuid4

from budgie.analysis.aggregate import Period
from budgie.analysis.compare import Delta
from budgie.analysis.entries import build_entries
from budgie.analysis.span import Span
from budgie.gui.logic.stat_changes import Tone, can_compare, change_text, stat_changes
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.state import LedgerState
from budgie.utils.timeutil import as_utc


def dec(text):
    return Decimal(text)


def d(month, day, year=2026):
    return date(year, month, day)


MARCH = Span.of(Period.MONTH, d(3, 10))
DATA = (d(1, 5), d(3, 20))


def entries(lines):
    """Entries for ``(month, day, amount)`` lines on one account; an unfiled amount is income or an expense by its sign."""
    account = AccountRecord(uuid4(), "Main", AccountType.CHECKING)
    txns = [TransactionRecord(uuid4(), account.id, as_utc(datetime(2026, m, day)), dec(amount), "X")
            for m, day, amount in lines]
    return build_entries(LedgerState().with_accounts([account]).with_transactions(txns))


#: February: 1000 in, 200 out. March: 1100 in, 150 out.
TWO_MONTHS = [(2, 5, "1000"), (2, 10, "-200"), (3, 5, "1100"), (3, 10, "-150")]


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


class TestStatChanges(TestCase):
    def changes(self, lines=TWO_MONTHS, span=MARCH, as_of=d(4, 2), data=(d(2, 5), d(3, 10))):
        return stat_changes(entries(lines), span, data, as_of)

    def test_income_expenses_and_net_have_a_change_and_savings_has_none(self):
        self.assertEqual({"Income", "Expenses", "Net"}, set(self.changes().rows))

    def test_it_says_what_the_month_is_compared_with(self):
        self.assertEqual("February 2026", self.changes().against)
        self.assertEqual("the first 7 days of February 2026", self.changes(as_of=d(3, 7)).against)

    def test_the_change_of_each_figure_and_the_figure_before(self):
        rows = self.changes().rows
        self.assertEqual(("was $1,000", "+$100 · +10%"), (rows["Income"].before, rows["Income"].change))
        self.assertEqual(("was $200", "-$50 · -25%"), (rows["Expenses"].before, rows["Expenses"].change))
        self.assertEqual(("was +$800", "+$150 · +19%"), (rows["Net"].before, rows["Net"].change))   # net carries its sign

    def test_a_net_that_is_a_loss_reads_with_a_minus(self):
        net = self.changes([(2, 5, "500"), (2, 10, "-200"), (3, 5, "100"), (3, 10, "-300")]).rows["Net"]
        self.assertEqual("was +$300", net.before)

    def test_more_income_and_less_spending_are_good_news_and_the_arrows_follow_the_figure(self):
        rows = self.changes().rows
        self.assertEqual((Tone.GOOD, "▲"), (rows["Income"].tone, rows["Income"].arrow))
        self.assertEqual((Tone.GOOD, "▼"), (rows["Expenses"].tone, rows["Expenses"].arrow))
        self.assertEqual((Tone.GOOD, "▲"), (rows["Net"].tone, rows["Net"].arrow))

    def test_less_income_and_more_spending_are_bad_news(self):
        rows = self.changes([(2, 5, "1000"), (2, 10, "-200"), (3, 5, "900"), (3, 10, "-250")]).rows
        self.assertEqual((Tone.BAD, "▼"), (rows["Income"].tone, rows["Income"].arrow))
        self.assertEqual((Tone.BAD, "▲"), (rows["Expenses"].tone, rows["Expenses"].arrow))
        self.assertEqual((Tone.BAD, "▼"), (rows["Net"].tone, rows["Net"].arrow))

    def test_a_figure_that_did_not_move_is_neutral_and_has_no_arrow(self):
        income = self.changes([(2, 5, "1000"), (3, 5, "1000")]).rows["Income"]
        self.assertEqual((Tone.NEUTRAL, "", "no change"), (income.tone, income.arrow, income.change))

    def test_it_counts_the_month_before_though_the_entries_are_not_cut_by_the_dates(self):
        # ``undated`` holds both months; the comparison cuts them by span itself
        self.assertEqual("was $1,000", self.changes().rows["Income"].before)

    def test_nothing_to_say_where_a_range_cannot_be_compared(self):
        self.assertIsNone(self.changes(span=Span.between(*DATA), data=DATA))
        self.assertIsNone(self.changes(span=None))
        self.assertIsNone(self.changes(as_of=d(2, 20)))
        self.assertIsNone(self.changes(span=Span.of(Period.MONTH, d(2, 10)), data=(d(2, 5), d(3, 10))))   # no January


class TestCanCompare(TestCase):
    def test_a_period_with_a_period_before_it_can_be_compared(self):
        self.assertTrue(can_compare(MARCH, DATA, d(4, 2)))
        self.assertTrue(can_compare(MARCH, DATA, d(3, 12)))

    def test_no_data_means_no_comparison(self):
        self.assertFalse(can_compare(None, None, d(4, 2)))
        self.assertFalse(can_compare(MARCH, None, d(4, 2)))
        self.assertFalse(can_compare(None, DATA, d(4, 2)))

    def test_the_whole_data_has_nothing_before_it(self):
        self.assertFalse(can_compare(Span.between(*DATA), DATA, d(4, 2)))

    def test_a_period_that_has_not_begun(self):
        self.assertFalse(can_compare(MARCH, DATA, d(2, 20)))

    def test_a_period_before_the_first_day_of_data_has_nothing_before_it(self):
        january = Span.of(Period.MONTH, d(1, 10))
        self.assertFalse(can_compare(january, DATA, d(4, 2)))
        self.assertFalse(can_compare(january, (d(1, 1), d(3, 20)), d(4, 2)))

    def test_a_period_before_that_ends_on_the_first_day_of_data_can_be_compared(self):
        self.assertTrue(can_compare(MARCH, (d(2, 28), d(3, 20)), d(4, 2)))            # one day of February
        self.assertFalse(can_compare(MARCH, (d(3, 1), d(3, 20)), d(4, 2)))            # none

    def test_a_period_whose_before_reaches_into_the_data_can_be_compared(self):
        self.assertTrue(can_compare(Span.of(Period.MONTH, d(2, 10)), DATA, d(4, 2)))  # January holds data from the 5th
