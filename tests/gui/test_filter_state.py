"""What the dashboard asks of a filter besides its scope: the entries with no dates, the span of the dates, the data span."""
from datetime import date, datetime
from decimal import Decimal
from unittest import TestCase
from uuid import uuid4

from budgie.analysis.entries import build_entries
from budgie.gui.logic.filter_state import FilterState, data_span, scope_of, span_of, undated_scope
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.state import LedgerState
from budgie.utils.timeutil import as_utc


def d(month, day, year=2026):
    return date(year, month, day)


class FilterCase(TestCase):
    """One account with a transaction on the 5th of January, February, March and April 2026; the one of March is coffee."""

    def setUp(self):
        account = AccountRecord(uuid4(), "Main", AccountType.CHECKING)
        txns = [TransactionRecord(uuid4(), account.id, as_utc(datetime(2026, m, 5)), Decimal(-10),
                                  "COFFEE" if m == 3 else "OTHER") for m in (1, 2, 3, 4)]
        self.entries = build_entries(LedgerState().with_accounts([account]).with_transactions(txns))


class TestDataSpan(FilterCase):
    def test_it_runs_from_the_first_day_to_the_last(self):
        self.assertEqual((d(1, 5), d(4, 5)), data_span(self.entries))

    def test_it_does_not_depend_on_the_order(self):
        self.assertEqual((d(1, 5), d(4, 5)), data_span(list(reversed(self.entries))))

    def test_no_entries_have_no_span(self):
        self.assertIsNone(data_span([]))


class TestSpanOf(FilterCase):
    def test_both_ends_of_the_filter_are_the_span(self):
        span = span_of(FilterState(date_from=d(2, 1), date_to=d(2, 28)), data_span(self.entries))
        self.assertEqual((d(2, 1), d(2, 28)), (span.first, span.last))

    def test_an_open_end_is_filled_in_from_the_data(self):
        data = data_span(self.entries)
        early = span_of(FilterState(date_to=d(2, 28)), data)
        late = span_of(FilterState(date_from=d(2, 1)), data)
        self.assertEqual((d(1, 5), d(2, 28)), (early.first, early.last))
        self.assertEqual((d(2, 1), d(4, 5)), (late.first, late.last))

    def test_there_is_no_span_when_an_open_end_has_no_data_to_fill_it(self):
        self.assertIsNone(span_of(FilterState(date_to=d(2, 28)), None))


class TestUndatedScope(FilterCase):
    def test_it_lets_through_what_the_dates_would_cut(self):
        state = FilterState(date_from=d(2, 1), date_to=d(2, 28))
        self.assertEqual(1, len(scope_of(state).select(self.entries)))
        self.assertEqual(4, len(undated_scope(state).select(self.entries)))

    def test_an_end_alone_is_dropped_too(self):
        for state in (FilterState(date_from=d(3, 1)), FilterState(date_to=d(2, 1))):
            with self.subTest(state=state):
                self.assertEqual(4, len(undated_scope(state).select(self.entries)))

    def test_the_other_filters_still_apply(self):
        state = FilterState(date_from=d(2, 1), date_to=d(2, 28), search="coffee")
        self.assertEqual(["COFFEE"], [e.txn.description for e in undated_scope(state).select(self.entries)])
