"""Transaction dates are timezone-aware and canonical (UTC)."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest import TestCase
from uuid import uuid4

from budgie.interchange.subjects.transactions import TransactionSubject
from budgie.readers.parsed import ParsedTransaction
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.state import LedgerState
from budgie.utils.timeutil import UTC, as_utc

PLUS_FIVE = timezone(timedelta(hours=5))
MINUS_EIGHT = timezone(timedelta(hours=-8))


def record(date: datetime) -> TransactionRecord:
    return TransactionRecord(uuid4(), uuid4(), date, Decimal("-1"), "X")


class TestAsUtc(TestCase):
    def test_a_naive_value_keeps_its_fields_and_gains_utc(self):
        self.assertEqual(datetime(2025, 3, 4, 13, 5, tzinfo=UTC), as_utc(datetime(2025, 3, 4, 13, 5)))

    def test_an_aware_value_is_converted(self):
        converted = as_utc(datetime(2025, 3, 4, 1, 0, tzinfo=PLUS_FIVE))
        self.assertEqual(datetime(2025, 3, 3, 20, 0, tzinfo=UTC), converted)
        self.assertEqual(UTC, converted.tzinfo)

    def test_the_moment_never_changes(self):
        original = datetime(2025, 3, 4, 1, 0, tzinfo=MINUS_EIGHT)
        self.assertEqual(original, as_utc(original))

    def test_utc_in_utc_out(self):
        value = datetime(2025, 3, 4, tzinfo=UTC)
        self.assertEqual(value, as_utc(value))


class TestRecordDates(TestCase):
    def test_a_naive_date_is_refused(self):
        with self.assertRaises(ValueError) as context:
            record(datetime(2025, 3, 4))
        self.assertIn("timezone-aware", str(context.exception))

    def test_an_aware_date_is_accepted_as_it_is_in_utc(self):
        stamp = datetime(2025, 3, 4, tzinfo=UTC)
        self.assertEqual(stamp, record(stamp).date)

    def test_another_zone_is_converted_to_utc(self):
        made = record(datetime(2025, 3, 4, 1, 0, tzinfo=PLUS_FIVE))
        self.assertEqual(UTC, made.date.tzinfo)
        self.assertEqual(datetime(2025, 3, 3, 20, 0, tzinfo=UTC), made.date)

    def test_the_same_moment_in_two_zones_gives_equal_records(self):
        ident, account = uuid4(), uuid4()
        a = TransactionRecord(ident, account, datetime(2025, 3, 4, 1, 0, tzinfo=PLUS_FIVE), Decimal(1), "X")
        b = TransactionRecord(ident, account, datetime(2025, 3, 3, 20, 0, tzinfo=UTC), Decimal(1), "X")
        self.assertEqual(a, b)
        self.assertEqual(hash(a), hash(b))

    def test_records_still_compare_and_sort_by_date(self):
        early, late = record(datetime(2025, 1, 1, tzinfo=UTC)), record(datetime(2025, 1, 2, tzinfo=PLUS_FIVE))
        self.assertLess(early.date, late.date)


class TestFilesStayCalendarDates(TestCase):
    def setUp(self) -> None:
        self.account = AccountRecord(uuid4(), "Main", AccountType.CHECKING)
        self.state = LedgerState().with_accounts([self.account])
        self.subject = TransactionSubject(self.account.id)

    def row(self, when: datetime) -> ParsedTransaction:
        return ParsedTransaction(when, Decimal("-4.50"), "COFFEE", "", "", "", ["raw"])

    def test_a_date_read_from_a_file_becomes_midnight_utc_of_that_day(self):
        built = self.subject.build(self.state, self.row(datetime(2025, 3, 4)))
        self.assertEqual(datetime(2025, 3, 4, tzinfo=UTC), built.date)
        self.assertEqual(datetime(2025, 3, 4).date(), built.date.date())

    def test_writing_a_record_gives_back_the_calendar_date_it_came_from(self):
        built = self.subject.build(self.state, self.row(datetime(2025, 3, 4)))
        written = self.subject.to_item(self.state, built)
        self.assertEqual(datetime(2025, 3, 4), written.date)
        self.assertIsNone(written.date.tzinfo)

    def test_the_day_of_a_stored_record_is_its_utc_day(self):
        # 02:00 at +05:00 is 21:00 the day before in UTC, so the record is of the 3rd, not the 4th
        stored = TransactionRecord(uuid4(), self.account.id, datetime(2025, 3, 4, 2, 0, tzinfo=PLUS_FIVE), Decimal("-4.50"), "COFFEE")
        self.assertEqual(datetime(2025, 3, 3).date(), self.subject.fingerprint(stored)[0])
        built = self.subject.build(self.state, self.row(datetime(2025, 3, 3)))
        self.assertEqual(self.subject.fingerprint(stored), self.subject.fingerprint(built))

    def test_matching_ignores_the_time_of_day(self):
        stored = TransactionRecord(uuid4(), self.account.id, datetime(2025, 3, 4, 17, 45, tzinfo=UTC), Decimal("-4.50"), "COFFEE")
        built = self.subject.build(self.state, self.row(datetime(2025, 3, 4)))
        self.assertEqual(self.subject.fingerprint(stored), self.subject.fingerprint(built))

    def test_an_aware_value_from_a_richer_source_is_converted_not_relabelled(self):
        built = self.subject.build(self.state, self.row(datetime(2025, 3, 4, 1, 0, tzinfo=PLUS_FIVE)))
        self.assertEqual(datetime(2025, 3, 3, 20, 0, tzinfo=UTC), built.date)
