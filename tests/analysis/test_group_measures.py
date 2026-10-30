"""What a group adds up to, and the scope of groups and of the hidden-group rule."""
from dataclasses import replace
from datetime import date, datetime, timezone
from decimal import Decimal
from unittest import TestCase
from uuid import uuid4

from budgie.analysis.aggregate import by_groups, group_by_each
from budgie.analysis.entries import build_entries
from budgie.analysis.groups import group_lines, summarize
from budgie.analysis.scope import InGroup, InGroups, Scope
from budgie.ledger.grouping import add_to_group
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord, CategoryType as T
from budgie.ledger.records.categorization import Categorization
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
        self.entries = build_entries(self.state)

    def summary(self):
        return summarize(self.condo, self.entries)


class TestSummary(DataCase):
    def test_the_members_are_listed_newest_first_and_the_others_are_left_out(self):
        self.assertEqual(["MOVE FUNDS", "REFUND", "SOFA", "NOTARY", "DOWN PAYMENT"],
                         [e.txn.description for e in self.summary().entries])

    def test_totals_are_by_category_type_like_the_dashboard(self):
        totals = self.summary().totals
        self.assertEqual({T.Income: 100, T.Expense: -2000, T.Savings: -5000, T.Transfer: -300}, totals.sums)
        self.assertEqual({T.Income: 1, T.Expense: 2, T.Savings: 1, T.Transfer: 1}, totals.counts)

    def test_the_total_is_every_amount_whatever_its_type(self):
        self.assertEqual(Decimal(-7200), self.summary().total)
        self.assertEqual(5, self.summary().count)

    def test_the_date_span(self):
        s = self.summary()
        self.assertEqual((date(2026, 6, 1), date(2026, 7, 10)), (s.first, s.last))

    def test_the_months_are_continuous_and_leave_transfers_out(self):
        months = self.summary().months
        self.assertEqual([date(2026, 6, 1), date(2026, 7, 1)], [m.start for m in months])
        self.assertEqual((0, 800, 5000), (months[0].income, months[0].expenses, months[0].savings))
        self.assertEqual((100, 1200, 0), (months[1].income, months[1].expenses, months[1].savings))

    def test_an_empty_group(self):
        empty = GroupRecord(uuid4(), "Nothing")
        state = self.state.with_groups([empty])
        s = summarize(empty, build_entries(state))
        self.assertEqual((0, Decimal(0), None, None, []), (s.count, s.total, s.first, s.last, s.months))


class TestLines(DataCase):
    def test_each_group_with_its_size_and_total_by_name(self):
        other = GroupRecord(uuid4(), "alpha")
        state = self.state.with_groups([other])
        lines = group_lines(state.groups.values(), build_entries(state))
        self.assertEqual(["alpha", "Condo"], [line.group.name for line in lines])
        self.assertEqual((0, Decimal(0)), (lines[0].count, lines[0].total))
        self.assertEqual((5, Decimal(-7200)), (lines[1].count, lines[1].total))

    def test_a_transaction_in_two_groups_counts_in_both(self):
        other = GroupRecord(uuid4(), "Moving")
        state = self.state.with_groups([other])
        state = add_to_group(other.id, [self.move.id, self.coffee.id])(state)
        entries = build_entries(state)
        lines = {line.group.name: line for line in group_lines(state.groups.values(), entries)}
        self.assertEqual((5, 2), (lines["Condo"].count, lines["Moving"].count))
        self.assertEqual(Decimal(-304), lines["Moving"].total)
        totals = group_by_each(entries, by_groups)
        self.assertEqual({self.condo.id: 5, other.id: 2}, {k: t.count for k, t in totals.items()})


class TestScopes(DataCase):
    def test_in_group_picks_the_members(self):
        self.assertEqual(5, len(Scope((InGroup(self.condo.id),)).select(self.entries)))
        self.assertEqual([], Scope((InGroup(uuid4()),)).select(self.entries))

    def test_every_group_and_the_ungrouped_let_everything_through(self):
        everything = InGroups(frozenset(self.state.groups), ungrouped=True)
        self.assertEqual(6, len(Scope((everything,)).select(self.entries)))

    def test_leaving_a_group_out_removes_the_transactions_only_it_holds(self):
        scope = Scope((InGroups(frozenset(), ungrouped=True),))
        self.assertEqual(["COFFEE"], [e.txn.description for e in scope.select(self.entries)])

    def test_only_a_group_isolates_it(self):
        scope = Scope((InGroups(frozenset({self.condo.id}), ungrouped=False),))
        self.assertEqual(5, len(scope.select(self.entries)))

    def test_several_groups_are_a_union_and_a_transaction_in_two_counts_once(self):
        other = GroupRecord(uuid4(), "Other")
        state = add_to_group(other.id, [self.coffee.id, self.move.id])(self.state.with_groups([other]))
        scope = Scope((InGroups(frozenset({self.condo.id, other.id}), ungrouped=False),))
        kept = scope.select(build_entries(state))
        self.assertEqual(6, len(kept))
        self.assertEqual(len(kept), len({e.id for e in kept}))

    def test_a_transaction_in_a_shown_and_a_left_out_group_is_still_shown(self):
        other = GroupRecord(uuid4(), "Other")
        state = add_to_group(other.id, [self.move.id])(self.state.with_groups([other]))
        scope = Scope((InGroups(frozenset({other.id}), ungrouped=False),))
        self.assertEqual([self.move.id], [e.id for e in scope.select(build_entries(state))])
