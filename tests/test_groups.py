"""Groups in the ledger: the records, the links, the index, the diff, undo, and the helpers in ``budgie.ledger.grouping``."""
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal
from unittest import TestCase
from uuid import uuid4

from budgie.ledger.diff import diff
from budgie.ledger.grouping import (
    add_to_group, create_group_with, groups_of, hidden_transactions, members_of, remove_from_group,
)
from budgie.session.history import describe_diff
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.groups import GroupRecord, MembershipRecord, MembershipSource, membership_id
from budgie.ledger.records.transaction import TransactionRecord
from budgie.session.session import Session
from budgie.ledger.state import LedgerState


def txn(account, i):
    return TransactionRecord(uuid4(), account.id, datetime(2026, 6, i + 1, tzinfo=timezone.utc), Decimal(f"-{i + 1}"), f"T{i}")


class GroupCase(TestCase):
    def setUp(self) -> None:
        self.account = AccountRecord(uuid4(), "Main", AccountType.CHECKING)
        self.txns = [txn(self.account, i) for i in range(4)]
        self.condo = GroupRecord(uuid4(), "Condo")
        self.renos = GroupRecord(uuid4(), "Renos")
        self.state = (LedgerState().with_accounts([self.account]).with_transactions(self.txns)
                      .with_groups([self.condo, self.renos]))


class TestMembershipRecord(TestCase):
    def test_the_id_comes_from_the_pair_and_is_stable(self):
        g, t = uuid4(), uuid4()
        self.assertEqual(membership_id(g, t), MembershipRecord(g, t).id)
        self.assertEqual(MembershipRecord(g, t).id, MembershipRecord(g, t, MembershipSource.RULE).id)
        self.assertNotEqual(membership_id(g, t), membership_id(t, g))
        self.assertNotEqual(membership_id(g, t), membership_id(g, uuid4()))


class TestState(GroupCase):
    def test_a_transaction_can_be_in_several_groups(self):
        state = self.state.with_memberships([MembershipRecord(self.condo.id, self.txns[0].id),
                                             MembershipRecord(self.renos.id, self.txns[0].id)])
        self.assertEqual(["Condo", "Renos"], [g.name for g in groups_of(state, self.txns[0].id)])
        state.verify_index()

    def test_writing_a_pair_again_is_a_no_op(self):
        state = self.state.with_memberships([MembershipRecord(self.condo.id, self.txns[0].id)])
        self.assertIs(state, state.with_memberships([MembershipRecord(self.condo.id, self.txns[0].id)]))

    def test_an_unknown_group_or_transaction_is_refused(self):
        with self.assertRaises(ValueError):
            self.state.with_memberships([MembershipRecord(uuid4(), self.txns[0].id)])
        with self.assertRaises(ValueError):
            self.state.with_memberships([MembershipRecord(self.condo.id, uuid4())])

    def test_deleting_a_group_removes_its_memberships_and_keeps_the_transactions(self):
        state = self.state.with_memberships([MembershipRecord(g.id, t.id) for g in (self.condo, self.renos) for t in self.txns[:2]])
        after = state.without_groups([self.condo.id])
        self.assertEqual((1, 2, 4), (len(after.groups), len(after.memberships), len(after.transactions)))
        self.assertEqual(frozenset(), members_of(after, self.condo.id))
        after.verify_index()

    def test_deleting_a_transaction_removes_it_from_every_group(self):
        state = self.state.with_memberships([MembershipRecord(g.id, self.txns[0].id) for g in (self.condo, self.renos)])
        after = state.without_transactions([self.txns[0].id])
        self.assertEqual((0, 2), (len(after.memberships), len(after.groups)))
        after.verify_index()

    def test_deleting_an_account_reaches_the_memberships_of_its_transactions(self):
        state = self.state.with_memberships([MembershipRecord(self.condo.id, t.id) for t in self.txns])
        after = state.without_accounts([self.account.id])
        self.assertEqual((0, 0, 2), (len(after.transactions), len(after.memberships), len(after.groups)))

    def test_taking_a_transaction_out_keeps_the_others(self):
        state = self.state.with_memberships([MembershipRecord(self.condo.id, t.id) for t in self.txns[:3]])
        after = state.without_memberships([membership_id(self.condo.id, self.txns[1].id)])
        self.assertEqual({self.txns[0].id, self.txns[2].id}, set(members_of(after, self.condo.id)))

    def test_the_index_follows_a_long_run_of_edits(self):
        state = self.state
        _ = state.index                                    # built once; every step below must keep it exact
        for i in range(4):
            state = state.with_memberships([MembershipRecord(self.condo.id, self.txns[i].id)])
        state = state.without_memberships([membership_id(self.condo.id, self.txns[0].id)])
        state = state.without_transactions([self.txns[1].id]).without_groups([self.renos.id])
        state.verify_index()
        self.assertEqual({self.txns[2].id, self.txns[3].id}, set(members_of(state, self.condo.id)))


class TestChanges(GroupCase):
    def test_add_puts_transactions_in_and_repeating_it_changes_nothing(self):
        once = add_to_group(self.condo.id, [t.id for t in self.txns[:2]])(self.state)
        self.assertEqual(2, len(once.memberships))
        self.assertIs(once, add_to_group(self.condo.id, [t.id for t in self.txns[:2]])(once))

    def test_add_ignores_a_transaction_listed_twice(self):
        state = add_to_group(self.condo.id, [self.txns[0].id, self.txns[0].id])(self.state)
        self.assertEqual(1, len(state.memberships))

    def test_a_rule_does_not_replace_a_manual_membership(self):
        manual = add_to_group(self.condo.id, [self.txns[0].id])(self.state)
        again = add_to_group(self.condo.id, [self.txns[0].id], MembershipSource.RULE)(manual)
        self.assertIs(manual, again)
        self.assertEqual(MembershipSource.MANUAL, next(iter(again.memberships.values())).source)

    def test_remove_ignores_transactions_that_are_not_in_the_group(self):
        state = add_to_group(self.condo.id, [self.txns[0].id])(self.state)
        after = remove_from_group(self.condo.id, [self.txns[0].id, self.txns[1].id])(state)
        self.assertEqual(0, len(after.memberships))

    def test_create_with_makes_the_group_and_fills_it_in_one_step(self):
        new = GroupRecord(uuid4(), "Trip")
        session = Session(self.state)
        session.apply(create_group_with(new, [self.txns[0].id, self.txns[1].id]), "New group Trip")
        self.assertEqual({self.txns[0].id, self.txns[1].id}, set(members_of(session.state, new.id)))
        session.undo()                                          # one undo takes both back
        self.assertNotIn(new.id, session.state.groups)
        self.assertIs(self.state, session.state)

    def test_adding_to_an_unknown_group_fails_when_the_change_runs(self):
        change = add_to_group(uuid4(), [self.txns[0].id])      # building it is harmless
        with self.assertRaises(ValueError):
            change(self.state)

    def test_undo_and_redo_of_an_add(self):
        session = Session(self.state)
        session.apply(add_to_group(self.condo.id, [t.id for t in self.txns]), "Add 4 to Condo")
        self.assertEqual(4, len(session.state.memberships))
        session.undo()
        self.assertEqual(0, len(session.state.memberships))
        session.redo()
        self.assertEqual(4, len(session.state.memberships))


class TestHiddenFromTotals(GroupCase):
    def test_only_groups_with_the_flag_hide_their_transactions(self):
        hidden_group = replace(self.condo, hide_from_totals=True)
        state = (self.state.with_groups([hidden_group])
                 .with_memberships([MembershipRecord(self.condo.id, self.txns[0].id), MembershipRecord(self.renos.id, self.txns[1].id)]))
        self.assertEqual({self.txns[0].id}, set(hidden_transactions(state)))

    def test_a_transaction_in_one_hidden_group_and_one_visible_group_is_hidden(self):
        state = (self.state.with_groups([replace(self.condo, hide_from_totals=True)])
                 .with_memberships([MembershipRecord(g.id, self.txns[0].id) for g in (self.condo, self.renos)]))
        self.assertEqual({self.txns[0].id}, set(hidden_transactions(state)))

    def test_turning_the_flag_off_shows_them_again(self):
        state = (self.state.with_groups([replace(self.condo, hide_from_totals=True)])
                 .with_memberships([MembershipRecord(self.condo.id, self.txns[0].id)]))
        self.assertEqual(1, len(hidden_transactions(state)))
        self.assertEqual(0, len(hidden_transactions(state.with_groups([replace(self.condo, hide_from_totals=False)]))))

    def test_no_groups_hides_nothing(self):
        self.assertEqual(frozenset(), hidden_transactions(self.state))


class TestDiffAndHistory(GroupCase):
    def test_the_diff_lists_groups_and_memberships(self):
        after = add_to_group(self.condo.id, [t.id for t in self.txns[:3]])(self.state)
        d = diff(self.state, after)
        self.assertEqual((3, 0), (len(d.memberships.added), len(d.groups.added)))
        self.assertEqual("+3 grouped transactions", describe_diff(d))

    def test_a_cascade_shows_in_the_diff(self):
        state = add_to_group(self.condo.id, [t.id for t in self.txns[:2]])(self.state)
        d = diff(state, state.without_groups([self.condo.id]))
        self.assertEqual("-1 group, -2 grouped transactions", describe_diff(d))
