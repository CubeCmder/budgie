"""The audit checks: lines that sit in more than one account, and transfers with no other half."""
from datetime import datetime, timezone
from decimal import Decimal
from unittest import TestCase
from uuid import uuid4

from budgie.analysis.audit import find_duplicate_pairs, match_transfers, remove_copies
from budgie.analysis.entries import build_entries
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord
from budgie.ledger.records.categorization import Categorization
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.state import LedgerState

TRANSFER = CategoryRecord(uuid4(), "Transfer", CategoryLevel.One)


def txn(account, day, amount, text, **extra):
    return TransactionRecord(uuid4(), account.id, datetime(2026, 7, day, tzinfo=timezone.utc), Decimal(amount), text, **extra)


class AuditCase(TestCase):
    def setUp(self):
        self.big = AccountRecord(uuid4(), "Card", AccountType.CREDIT_CARD)
        self.small = AccountRecord(uuid4(), "Savings", AccountType.SAVINGS)
        self.third = AccountRecord(uuid4(), "Chequing", AccountType.CHECKING)

    def state(self, transactions, transfers=()):
        """A ledger of these transactions; those in ``transfers`` are filed under the Transfer type."""
        return (LedgerState().with_accounts([self.big, self.small, self.third]).with_transactions(transactions)
                .with_categories([TRANSFER]).with_categorizations({t.id: Categorization(TRANSFER.id) for t in transfers}))


class TestDuplicatePairs(AuditCase):
    def setUp(self):
        super().setUp()
        self.interest = txn(self.small, 3, "1.26", "INTEREST")
        self.copy = txn(self.big, 3, "1.26", "interest ")           # the same line, written a little differently
        self.other = [txn(self.big, d, "-10", f"SHOP {d}") for d in range(10, 15)]
        self.state_ = self.state([self.interest, self.copy, *self.other])

    def pairs(self):
        return find_duplicate_pairs(build_entries(self.state_))

    def test_the_same_day_amount_and_description_in_two_accounts_is_found(self):
        (pair,) = self.pairs()
        self.assertEqual(1, len(pair.lines))
        self.assertEqual({self.interest.id, self.copy.id}, {c.id for c in pair.lines[0].copies})

    def test_the_account_with_fewer_transactions_is_the_one_to_keep(self):
        (pair,) = self.pairs()
        self.assertEqual(self.small.id, pair.suggested_keep)
        self.assertEqual([self.copy.id], [c.id for c in pair.copies_to_remove(pair.suggested_keep)])
        self.assertEqual([self.interest.id], [c.id for c in pair.copies_to_remove(self.big.id)])

    def test_the_same_line_twice_in_one_account_is_not_a_duplicate(self):
        twice = [txn(self.big, 5, "-4", "COFFEE"), txn(self.big, 5, "-4", "COFFEE")]
        self.state_ = self.state(twice)
        self.assertEqual([], self.pairs())

    def test_the_two_halves_of_a_transfer_are_not_copies(self):
        self.state_ = self.state([txn(self.big, 5, "-100", "MOVE"), txn(self.small, 5, "100", "MOVE")])
        self.assertEqual([], self.pairs())

    def test_a_different_amount_or_day_is_another_line(self):
        self.state_ = self.state([txn(self.big, 5, "-4", "COFFEE"), txn(self.small, 6, "-4", "COFFEE"), txn(self.third, 5, "-5", "COFFEE")])
        self.assertEqual([], self.pairs())

    def test_lines_are_grouped_by_the_accounts_that_share_them(self):
        both = [txn(self.big, 9, "-7", "A"), txn(self.small, 9, "-7", "A")]
        three = [txn(self.big, 8, "-8", "B"), txn(self.small, 8, "-8", "B"), txn(self.third, 8, "-8", "B")]
        self.state_ = self.state(both + three)
        pairs = self.pairs()
        self.assertEqual([1, 1], [len(p.lines) for p in pairs])
        self.assertEqual({2, 3}, {len(p.accounts) for p in pairs})

    def test_removing_the_copies_leaves_the_kept_lines_and_everything_else(self):
        (pair,) = self.pairs()
        after = remove_copies(pair.copies_to_remove(pair.suggested_keep))(self.state_)
        self.assertEqual(len(self.state_.transactions) - 1, len(after.transactions))
        self.assertIn(self.interest.id, after.transactions)
        self.assertNotIn(self.copy.id, after.transactions)
        self.assertEqual([], find_duplicate_pairs(build_entries(after)))

    def test_removing_a_copy_removes_its_categorization(self):
        filed = self.state_.with_categorizations({self.copy.id: Categorization(TRANSFER.id)})
        (pair,) = find_duplicate_pairs(build_entries(filed))
        after = remove_copies(pair.copies_to_remove(pair.suggested_keep))(filed)
        self.assertNotIn(self.copy.id, after.categorizations)


class TestMatchTransfers(AuditCase):
    def match(self, transfers, others=()):
        state = self.state([*transfers, *others], transfers)
        return match_transfers(build_entries(state))

    def test_an_out_and_an_in_of_the_same_amount_in_two_accounts_are_a_pair(self):
        out, into = txn(self.big, 5, "-100", "TO SAVINGS"), txn(self.small, 6, "100", "FROM CARD")
        match = self.match([out, into])
        self.assertEqual(1, len(match.pairs))
        self.assertEqual([], list(match.unmatched))

    def test_a_transfer_alone_is_unmatched_and_the_total_is_its_amount(self):
        match = self.match([txn(self.big, 5, "-100", "TO SOMEWHERE"), txn(self.big, 9, "-50", "TO SOMEWHERE")])
        self.assertEqual(2, len(match.unmatched))
        self.assertEqual(Decimal(-150), match.unmatched_total)

    def test_halves_too_far_apart_in_time_do_not_pair(self):
        match = self.match([txn(self.big, 1, "-100", "OUT"), txn(self.small, 20, "100", "IN")])
        self.assertEqual(0, len(match.pairs))
        self.assertEqual(2, len(match.unmatched))

    def test_halves_in_the_same_account_do_not_pair(self):
        match = self.match([txn(self.big, 5, "-100", "OUT"), txn(self.big, 5, "100", "IN")])
        self.assertEqual(2, len(match.unmatched))

    def test_a_shared_transfer_id_pairs_the_halves_whatever_their_dates(self):
        match = self.match([txn(self.big, 1, "-100", "OUT", transfer_id="t1"), txn(self.small, 25, "100", "IN", transfer_id="t1")])
        self.assertEqual(1, len(match.pairs))

    def test_a_transfer_joins_one_pair_only_and_the_nearest_date_wins(self):
        out = txn(self.big, 10, "-100", "OUT")
        near, far = txn(self.small, 11, "100", "NEAR"), txn(self.third, 14, "100", "FAR")
        match = self.match([out, near, far])
        self.assertEqual({out.id, near.id}, {e.id for e in match.pairs[0]})
        self.assertEqual([far.id], [e.id for e in match.unmatched])

    def test_only_transfers_are_looked_at(self):
        match = self.match([], others=[txn(self.big, 5, "-100", "RENT")])
        self.assertEqual((), match.unmatched)
