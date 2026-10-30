"""Account names: unique for one owner, and a label that tells two accounts of one name apart."""
from unittest import TestCase
from uuid import uuid4

from budgie.ledger.accounts import UNASSIGNED, account_labels, account_name_taken
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.person import PersonRecord
from budgie.ledger.state import LedgerState

ALEX = PersonRecord(uuid4(), "Alex", "#1D9E75")
SAM = PersonRecord(uuid4(), "Sam", "#7F77DD")


def account(name, owner=None):
    return AccountRecord(uuid4(), name, AccountType.CHECKING, owner_id=owner.id if owner else None)


def state_of(*accounts):
    return LedgerState().with_persons([ALEX, SAM]).with_accounts(list(accounts))


class TestNameTaken(TestCase):
    def setUp(self):
        self.alex_main = account("Chequing", ALEX)
        self.free = account("Cash")
        self.state = state_of(self.alex_main, self.free)

    def test_the_same_owner_cannot_have_two_accounts_of_one_name(self):
        self.assertTrue(account_name_taken(self.state, "Chequing", ALEX.id))

    def test_another_owner_can_use_the_name(self):
        self.assertFalse(account_name_taken(self.state, "Chequing", SAM.id))

    def test_accounts_with_no_owner_share_one_namespace(self):
        self.assertTrue(account_name_taken(self.state, "Cash", None))
        self.assertFalse(account_name_taken(self.state, "Chequing", None))      # Alex's, not an unassigned one
        self.assertFalse(account_name_taken(self.state, "Cash", ALEX.id))

    def test_case_and_the_spaces_around_a_name_do_not_count(self):
        self.assertTrue(account_name_taken(self.state, "  chequing ", ALEX.id))

    def test_the_account_being_edited_is_left_out(self):
        self.assertFalse(account_name_taken(self.state, "Chequing", ALEX.id, keep=self.alex_main.id))
        self.assertTrue(account_name_taken(self.state, "Chequing", ALEX.id, keep=self.free.id))

    def test_an_empty_ledger_takes_nothing(self):
        self.assertFalse(account_name_taken(LedgerState(), "Chequing", None))


class TestLabels(TestCase):
    def test_a_name_that_nobody_else_has_is_its_own_label(self):
        a, b = account("Chequing", ALEX), account("Visa", ALEX)
        self.assertEqual({a.id: "Chequing", b.id: "Visa"}, account_labels(state_of(a, b)))

    def test_a_shared_name_gets_its_owner(self):
        a, b, c = account("Chequing", ALEX), account("Chequing", SAM), account("Visa", ALEX)
        labels = account_labels(state_of(a, b, c))
        self.assertEqual(["Chequing (Alex)", "Chequing (Sam)", "Visa"], [labels[x.id] for x in (a, b, c)])

    def test_an_account_with_no_owner_is_called_unassigned(self):
        a, b = account("Chequing", ALEX), account("Chequing")
        self.assertEqual(f"Chequing ({UNASSIGNED})", account_labels(state_of(a, b))[b.id])

    def test_names_that_differ_only_by_case_or_spaces_count_as_shared(self):
        a, b = account("Chequing", ALEX), account(" chequing", SAM)
        labels = account_labels(state_of(a, b))
        self.assertEqual(["Chequing (Alex)", " chequing (Sam)"], [labels[a.id], labels[b.id]])

    def test_every_label_differs_when_names_are_unique_for_each_owner(self):
        accounts = [account("Chequing", ALEX), account("Chequing", SAM), account("Chequing"), account("Visa", SAM)]
        labels = account_labels(state_of(*accounts))
        self.assertEqual(len(accounts), len(set(labels.values())))

    def test_no_accounts(self):
        self.assertEqual({}, account_labels(LedgerState()))
