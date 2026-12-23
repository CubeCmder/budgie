"""The audit checks: lines that sit in more than one account, and transfers with no other half."""
from datetime import datetime, timezone
from decimal import Decimal
from unittest import TestCase
from uuid import uuid4

from budgie.analysis.audit import find_duplicate_pairs, find_repeated_runs, match_transfers
from budgie.analysis.entries import build_entries
from budgie.app import commands
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord
from budgie.ledger.records.categorization import Categorization
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.state import LedgerState

TRANSFER = CategoryRecord(uuid4(), "Transfer", CategoryLevel.One)


def remove_copies(state, pair):
    """The state after the fix of a duplicate pair: the copies not in the account it keeps are deleted."""
    gone = [copy.id for copy in pair.copies_to_remove(pair.suggested_keep)]
    return commands.remove_duplicate_lines(gone, "the accounts")(state)


def remove_surplus(state, runs):
    """The state after the fix of repeated runs."""
    return commands.remove_repeated_lines([copy.id for run in runs for copy in run.surplus], "the account")(state)


def txn(account, day, amount, text, **extra):
    return TransactionRecord(uuid4(), account.id, datetime(2026, 7, day, tzinfo=timezone.utc), Decimal(amount), text, **extra)


class AuditCase(TestCase):
    def setUp(self):
        self.big = AccountRecord(uuid4(), "Card", AccountType.CREDIT_CARD)
        self.small = AccountRecord(uuid4(), "Savings", AccountType.SAVINGS)
        self.third = AccountRecord(uuid4(), "Chequing", AccountType.CHECKING)

    def state(self, transactions, transfers=()):
        """A ledger of these transactions; those in ``transfers`` are filed under the Transfer type."""
        return (LedgerState().with_(self.big, self.small, self.third).with_(*transactions)
                .with_(TRANSFER).with_(*[Categorization(TRANSFER.id).for_transaction(t.id) for t in transfers]))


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
        after = remove_copies(self.state_, pair)
        self.assertEqual(len(self.state_.transactions) - 1, len(after.transactions))
        self.assertIn(self.interest.id, after.transactions)
        self.assertNotIn(self.copy.id, after.transactions)
        self.assertEqual([], find_duplicate_pairs(build_entries(after)))

    def test_removing_a_copy_removes_its_categorization(self):
        filed = self.state_.with_(Categorization(TRANSFER.id).for_transaction(self.copy.id))
        (pair,) = find_duplicate_pairs(build_entries(filed))
        after = remove_copies(filed, pair)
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


class TestRepeatedRuns(AuditCase):
    def lines(self, counts, account=None, first_day=1, same_day=False):
        """One distinct line per count, one per day (or all on one day), each seen that many times."""
        account = account or self.big
        out = []
        for i, count in enumerate(counts):
            day = first_day if same_day else first_day + i
            out += [txn(account, day, "-5", f"SHOP {first_day}-{i}") for _ in range(count)]
        return out

    def runs(self, transactions, **kw):
        return find_repeated_runs(build_entries(self.state(transactions)), **kw)

    def test_a_statement_imported_twice_is_a_run_with_factor_two(self):
        (run,) = self.runs(self.lines([4, 2, 2, 2]))
        self.assertEqual(2, run.factor)
        self.assertEqual([2, 1, 1, 1], [line.keep for line in run.lines])
        self.assertEqual(5, len(run.surplus))

    def test_three_four_two_two_two_flags_only_the_last_four_lines(self):
        (run,) = self.runs(self.lines([3, 4, 2, 2, 2]))
        self.assertEqual([4, 2, 2, 2], [len(line.copies) for line in run.lines])
        self.assertEqual(2, run.factor)

    def test_the_same_with_three_lines_when_the_user_asks_for_fewer(self):
        (run,) = self.runs(self.lines([3, 4, 2, 2]), min_descriptions=3)
        self.assertEqual([4, 2, 2], [len(line.copies) for line in run.lines])

    def test_too_few_lines_are_not_a_run(self):
        self.assertEqual([], self.runs(self.lines([4, 2, 2])))                  # 3 descriptions, 4 needed
        self.assertEqual([], self.runs(self.lines([2, 2, 1, 2, 2])))            # a line seen once ends a run of two

    def test_a_habit_is_not_a_run(self):
        habit = [txn(self.big, d, "-4", "COFFEE") for d in range(1, 8) for _ in range(2)]       # the same coffee, twice a day
        self.assertEqual([], self.runs(habit))

    def test_a_line_seen_once_between_ends_the_run(self):
        self.assertEqual([], self.runs(self.lines([2, 2, 2, 1, 2, 2, 2])))                # 3 and 3: neither has 4
        (run,) = self.runs(self.lines([2, 2, 2, 2, 1, 2, 2]))
        self.assertEqual(4, len(run.lines))

    def test_the_lines_of_one_day_are_taken_together(self):
        (run,) = self.runs(self.lines([2, 2, 2, 2], same_day=True))
        self.assertEqual(4, len(run.lines))

    def test_two_runs_in_different_accounts_are_two_runs(self):
        runs = self.runs(self.lines([2, 2, 2, 2]) + self.lines([2, 2, 2, 2], account=self.small))
        self.assertEqual({self.big.id, self.small.id}, {r.account for r in runs})

    def test_counts_that_share_no_factor_are_left_alone(self):
        self.assertEqual([], self.runs(self.lines([3, 2, 3, 2])))

    def test_removing_the_surplus_keeps_the_real_copies_and_the_run_is_gone(self):
        transactions = self.lines([4, 2, 2, 2])
        state = self.state(transactions)
        after = remove_surplus(state, find_repeated_runs(build_entries(state)))
        self.assertEqual(len(transactions) - 5, len(after.transactions))
        self.assertEqual([], find_repeated_runs(build_entries(after)))

    def test_a_hand_filed_copy_is_the_one_that_stays(self):
        transactions = self.lines([2, 2, 2, 2])
        filed = transactions[1]                                  # the second copy of the first line
        state = self.state(transactions).with_(Categorization(TRANSFER.id).for_transaction(filed.id))
        run = find_repeated_runs(build_entries(state), min_descriptions=4)[0]
        self.assertNotIn(filed.id, {e.id for e in run.surplus})

    def test_a_habit_with_other_expenses_between_is_not_a_run(self):
        """Two coffees a day, each day with an ordinary expense seen once: nothing is doubled."""
        habit = [txn(self.big, d, "-4", "COFFEE") for d in range(1, 8) for _ in range(2)]
        others = [txn(self.big, d, "-9", f"SHOP {d}") for d in range(1, 8)]
        self.assertEqual([], self.runs(habit + others))

    def test_a_habit_is_a_run_when_other_expenses_share_its_pattern(self):
        """The same coffee twice a day, and on the first days three other lines seen twice too: that looks doubled."""
        habit = [txn(self.big, d, "-4", "COFFEE") for d in range(1, 6) for _ in range(2)]
        others = [txn(self.big, d, "-9", f"SHOP {d}") for d in range(1, 4) for _ in range(2)]
        (run,) = self.runs(habit + others)
        self.assertEqual(5, len({line.day for line in run.lines}))
        self.assertEqual({"COFFEE", "SHOP 1", "SHOP 2", "SHOP 3"}, {line.description for line in run.lines})

    def test_one_ordinary_expense_on_a_day_keeps_that_day_out_of_the_run(self):
        doubled = self.lines([2, 2, 2, 2, 2])                                  # five days, all doubled
        single = txn(self.big, 3, "-1", "ONCE")                                # day 3 has a line seen once too
        runs = self.runs(doubled + [single])
        self.assertEqual([], [r for r in runs if any(l.day.day == 3 for l in r.lines)])
