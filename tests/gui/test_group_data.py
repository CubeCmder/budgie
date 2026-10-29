"""The numbers of the Groups page and the dashboard's hidden-group rule."""
from dataclasses import replace
from datetime import date, datetime, timezone
from decimal import Decimal
from unittest import TestCase
from uuid import uuid4

from budgie.ledger.records.categorization import Categorization
from budgie.gui.logic.group_data import group_lines, summarize, without_hidden
from budgie.analysis.entries import build_entries
from budgie.ledger.grouping import add_to_group, members_of
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord
from budgie.ledger.records.groups import GroupRecord
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.state import LedgerState

EXPENSE = CategoryRecord(uuid4(), "Expense", CategoryLevel.One)
INCOME = CategoryRecord(uuid4(), "Income", CategoryLevel.One)
SAVINGS = CategoryRecord(uuid4(), "Savings", CategoryLevel.One)
TRANSFER = CategoryRecord(uuid4(), "Transfer", CategoryLevel.One)
MORTGAGE = CategoryRecord(uuid4(), "Mortgage", CategoryLevel.Two, EXPENSE.id)


def txn(account, month, day, amount, text):
    return TransactionRecord(uuid4(), account.id, datetime(2026, month, day, tzinfo=timezone.utc), Decimal(amount), text)


class DataCase(TestCase):
    def setUp(self) -> None:
        self.account = AccountRecord(uuid4(), "Main", AccountType.CHECKING)
        self.down = txn(self.account, 6, 1, "-5000", "DOWN PAYMENT")        # to Savings
        self.notary = txn(self.account, 6, 20, "-800", "NOTARY")            # Expense (mortgage)
        self.sofa = txn(self.account, 7, 3, "-1200", "SOFA")                # not filed: falls back by sign
        self.refund = txn(self.account, 7, 9, "100", "REFUND")              # not filed, positive: Income
        self.move = txn(self.account, 7, 10, "-300", "MOVE FUNDS")          # Transfer
        self.coffee = txn(self.account, 7, 11, "-4", "COFFEE")              # not in any group
        self.all = [self.down, self.notary, self.sofa, self.refund, self.move, self.coffee]
        self.condo = GroupRecord(uuid4(), "Condo")
        self.state = (LedgerState().with_accounts([self.account]).with_transactions(self.all)
                      .with_categories([EXPENSE, INCOME, SAVINGS, TRANSFER, MORTGAGE]).with_groups([self.condo])
                      .with_categorizations({self.down.id: Categorization(SAVINGS.id), self.notary.id: Categorization(MORTGAGE.id),
                                             self.move.id: Categorization(TRANSFER.id)}))
        self.state = add_to_group(self.condo.id, [t.id for t in self.all[:5]])(self.state)
        self.rows = build_entries(self.state)

    def summary(self):
        return summarize(self.condo, self.rows, members_of(self.state, self.condo.id))


class TestSummary(DataCase):
    def test_the_members_are_listed_newest_first_and_the_others_are_left_out(self):
        self.assertEqual(["MOVE FUNDS", "REFUND", "SOFA", "NOTARY", "DOWN PAYMENT"], [r.txn.description for r in self.summary().rows])

    def test_totals_are_by_category_type_like_the_dashboard(self):
        totals = self.summary().totals
        from budgie.ledger.records.categories import CategoryType as T
        self.assertEqual({T.Income: 100.0, T.Expense: -2000.0, T.Savings: -5000.0, T.Transfer: -300.0}, totals.sums)
        self.assertEqual({T.Income: 1, T.Expense: 2, T.Savings: 1, T.Transfer: 1}, totals.counts)

    def test_the_total_is_every_amount_whatever_its_type(self):
        self.assertEqual(-7200.0, self.summary().total)
        self.assertEqual(5, self.summary().count)

    def test_the_date_span(self):
        s = self.summary()
        self.assertEqual((date(2026, 6, 1), date(2026, 7, 10)), (s.first, s.last))

    def test_the_months_are_continuous_and_leave_transfers_out(self):
        months = self.summary().months
        self.assertEqual(["Jun 2026", "Jul 2026"], [m[0] for m in months])
        self.assertEqual((0.0, 800.0, 5000.0), months[0][1])
        self.assertEqual((100.0, 1200.0, 0.0), months[1][1])

    def test_an_empty_group(self):
        empty = GroupRecord(uuid4(), "Nothing")
        state = self.state.with_groups([empty])
        s = summarize(empty, build_entries(state), members_of(state, empty.id))
        self.assertEqual((0, 0.0, None, None, []), (s.count, s.total, s.first, s.last, s.months))


class TestLines(DataCase):
    def test_each_group_with_its_size_and_total_by_name(self):
        other = GroupRecord(uuid4(), "alpha")
        state = self.state.with_groups([other])
        lines = group_lines(state, build_entries(state))
        self.assertEqual(["alpha", "Condo"], [line.group.name for line in lines])
        self.assertEqual((0, 0.0), (lines[0].count, lines[0].total))
        self.assertEqual((5, -7200.0), (lines[1].count, lines[1].total))


class TestWithoutHidden(DataCase):
    def test_nothing_changes_when_no_group_is_hidden(self):
        kept, left_out = without_hidden(self.state, self.rows)
        self.assertEqual((6, 0), (len(kept), left_out))
        self.assertIs(self.rows, kept)

    def test_a_hidden_group_takes_its_transactions_out(self):
        state = self.state.with_groups([replace(self.condo, hide_from_totals=True)])
        kept, left_out = without_hidden(state, build_entries(state))
        self.assertEqual((["COFFEE"], 5), ([r.txn.description for r in kept], left_out))
