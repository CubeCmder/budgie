"""The accounts of the filter panel grouped by owner: the groups, their counts and how much of a group is checked."""
from unittest import TestCase
from uuid import uuid4

from budgie.gui.logic.account_filter import UNASSIGNED, Check, build_groups, check_state
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.person import PersonRecord

ANA = PersonRecord(uuid4(), "ana", "#1D9E75")
BEN = PersonRecord(uuid4(), "Ben", "#378ADD")
CARA = PersonRecord(uuid4(), "Cara", "#7F77DD")      # owns nothing


def account(name, owner=None, kind=AccountType.CHECKING):
    return AccountRecord(uuid4(), name, kind, owner_id=owner.id if owner else None)


class TestGroups(TestCase):
    def setUp(self):
        self.ana_card = account("Card", ANA, AccountType.CREDIT_CARD)
        self.ana_main = account("main", ANA)
        self.ben_main = account("Main", BEN)
        self.shared = account("Shared")
        self.accounts = [self.ana_card, self.ana_main, self.ben_main, self.shared]
        self.counts = {self.ana_card.id: 2, self.ana_main.id: 5, self.ben_main.id: 1, self.shared.id: 4}

    def names(self, groups):
        return [g.name for g in groups]

    def test_persons_by_name_ignoring_case_then_the_unassigned_accounts(self):
        groups = build_groups([BEN, CARA, ANA], self.accounts, self.counts)
        self.assertEqual(["ana", "Ben", UNASSIGNED], self.names(groups))
        self.assertEqual([ANA.id, BEN.id, None], [g.owner_id for g in groups])
        self.assertEqual(["#1D9E75", "#378ADD", None], [g.color for g in groups])

    def test_the_accounts_of_a_person_are_sorted_by_name_and_carry_their_counts_and_types(self):
        (ana, *_) = build_groups([ANA, BEN], self.accounts, self.counts)
        self.assertEqual([("Card", "credit_card", 2), ("main", "checking", 5)],
                         [(line.name, line.type_name, line.count) for line in ana.accounts])
        self.assertEqual(7, ana.count)
        self.assertEqual(frozenset({self.ana_card.id, self.ana_main.id}), ana.account_ids)

    def test_a_person_with_no_account_is_left_out(self):
        self.assertNotIn("Cara", self.names(build_groups([ANA, BEN, CARA], self.accounts, self.counts)))

    def test_a_person_whose_accounts_have_no_transaction_is_left_out(self):
        counts = {self.ana_card.id: 2, self.ana_main.id: 5, self.shared.id: 4}
        self.assertEqual(["ana", UNASSIGNED], self.names(build_groups([ANA, BEN], self.accounts, counts)))

    def test_an_account_with_no_transaction_stays_in_a_group_that_has_others(self):
        counts = {self.ana_card.id: 2}
        (ana, *_) = build_groups([ANA], self.accounts, counts)
        self.assertEqual([("Card", 2), ("main", 0)], [(line.name, line.count) for line in ana.accounts])

    def test_no_unassigned_group_when_every_account_has_an_owner(self):
        groups = build_groups([ANA, BEN], [self.ana_card, self.ben_main], self.counts)
        self.assertEqual(["ana", "Ben"], self.names(groups))

    def test_two_accounts_with_one_name_stay_two_lines(self):
        twin = account("Main", BEN)
        (ben,) = build_groups([BEN], [self.ben_main, twin], {self.ben_main.id: 1, twin.id: 1})
        self.assertEqual(2, len(ben.accounts))

    def test_nothing_at_all(self):
        self.assertEqual([], build_groups([], [], {}))


class TestCheckState(TestCase):
    def test_all_some_or_none_of_a_group_is_checked(self):
        a, b = account("A", ANA), account("B", ANA)
        (group,) = build_groups([ANA], [a, b], {a.id: 1, b.id: 1})
        self.assertEqual(Check.ALL, check_state(group, []))
        self.assertEqual(Check.SOME, check_state(group, [a.id]))
        self.assertEqual(Check.NONE, check_state(group, [a.id, b.id]))
        self.assertEqual(Check.ALL, check_state(group, [uuid4()]))     # an account of another group


class TestAccountsWithoutTransactions(TestCase):
    def setUp(self):
        self.idle = account("Idle", ANA)

    def test_a_group_with_no_transaction_is_left_out_of_the_filter(self):
        self.assertEqual([], build_groups([ANA], [self.idle], {}))

    def test_an_export_keeps_it(self):
        (group,) = build_groups([ANA], [self.idle], {}, keep_empty=True)
        self.assertEqual([self.idle.id], [line.id for line in group.accounts])

    def test_a_person_with_no_account_is_still_left_out(self):
        self.assertEqual([], build_groups([ANA], [], {}, keep_empty=True))
