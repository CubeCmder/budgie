"""The Audit page: the list of checks, the duplicates and their fix, the unmatched transfers (no fix)."""
from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from PyQt5.QtWidgets import QComboBox, QPushButton

from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord
from budgie.ledger.records.categorization import Categorization
from budgie.ledger.records.person import PersonRecord
from budgie.ledger.records.transaction import TransactionRecord
from tests.gui.test_gui_smoke import GuiCase, flush

pytestmark = pytest.mark.integration


def txn(account, day, amount, text):
    return TransactionRecord(uuid4(), account.id, datetime(2026, 7, day, tzinfo=timezone.utc), Decimal(amount), text)


class TestAuditPage(GuiCase):
    def setUp(self):
        super().setUp()
        self.open_project()
        self.card = AccountRecord(uuid4(), "Card", AccountType.CREDIT_CARD)
        self.savings = AccountRecord(uuid4(), "Savings", AccountType.SAVINGS)
        self.transfer = CategoryRecord(uuid4(), "Transfer", CategoryLevel.One)
        self.interest = txn(self.savings, 3, "1.26", "INTEREST")
        self.copy = txn(self.card, 3, "1.26", "INTEREST")
        self.shop = [txn(self.card, d, "-10", f"SHOP {d}") for d in range(10, 14)]
        self.loose = txn(self.card, 20, "-500", "TO SOMEWHERE")
        self.projects.apply(
            lambda s: s.with_accounts([self.card, self.savings]).with_transactions([self.interest, self.copy, self.loose, *self.shop])
            .with_categories([self.transfer]).with_categorizations({self.loose.id: Categorization(self.transfer.id)}), "Seed")
        flush()
        self.audit = self.page("Audit")

    def titles(self):
        return [check.title for check in self.audit._checks]

    def test_the_page_is_under_tools_and_lists_the_checks(self):
        self.assertIn("Audit", self.window._pages)
        self.assertEqual(["Duplicate lines", "Repeated lines", "Unmatched transfers"], self.titles())
        self.assertEqual([1, 0, 1], [c.count for c in self.audit._checks])

    def test_the_page_shows_without_a_project(self):
        self.projects.close_project()
        flush()
        self.assertEqual([], self.audit._checks)
        self.assertEqual("No project open", self.audit._subtitle.text())

    def test_removing_the_copies_deletes_them_in_one_undoable_step(self):
        (pair,) = self.audit._pairs
        before = len(self.projects.state.transactions)
        self.assertTrue(self.audit.remove_copies(pair, pair.suggested_keep))
        flush()
        self.assertEqual(before - 1, len(self.projects.state.transactions))
        self.assertNotIn(self.copy.id, self.projects.state.transactions)
        self.assertEqual(0, self.audit._checks[0].count)                      # the check passes now
        self.assertIn("duplicate", self.projects.history().current.label)
        self.window._undo()
        flush()
        self.assertIn(self.copy.id, self.projects.state.transactions)
        self.assertEqual(1, self.audit._checks[0].count)

    def test_keeping_the_other_account_removes_the_other_copy(self):
        (pair,) = self.audit._pairs
        self.audit.remove_copies(pair, self.card.id)
        self.assertNotIn(self.interest.id, self.projects.state.transactions)
        self.assertIn(self.copy.id, self.projects.state.transactions)

    def test_the_unmatched_transfers_have_no_fix(self):
        self.assertFalse(self.audit._checks[2].fixable)
        self.audit._choose("transfers")
        flush()
        self.assertEqual([self.loose.id], [e.id for e in self.audit._transfers.unmatched])
        buttons = [b.text() for b in self.audit.findChildren(QPushButton)]
        self.assertFalse([t for t in buttons if t.startswith("Remove")])          # the detail has no fix button

    def test_a_remembered_choice_survives_a_redraw(self):
        (pair,) = self.audit._pairs
        self.audit._keep[frozenset(pair.accounts)] = self.card.id
        self.audit._draw_detail()
        combo = self.audit.findChildren(QComboBox)[0]
        self.assertEqual(self.card.id, combo.currentData())


class TestAuditPageDetails(GuiCase):
    def setUp(self):
        super().setUp()
        self.open_project()
        self.alex, self.sam = PersonRecord(uuid4(), "Alex", "#1D9E75"), PersonRecord(uuid4(), "Sam", "#7F77DD")
        self.card = AccountRecord(uuid4(), "Card", AccountType.CREDIT_CARD, owner_id=self.alex.id)
        self.savings = AccountRecord(uuid4(), "Savings", AccountType.SAVINGS, owner_id=self.alex.id)
        self.joint = AccountRecord(uuid4(), "Joint", AccountType.CHECKING, owner_id=self.sam.id)
        self.shop = [txn(self.card, d, "-10", f"SHOP {d}") for d in range(10, 14)]
        # two separate sets: Card + Savings share one line, Card + Joint share another
        self.one = [txn(self.card, 3, "1.26", "INTEREST"), txn(self.savings, 3, "1.26", "INTEREST")]
        self.two = [txn(self.card, 4, "-9", "GYM"), txn(self.joint, 4, "-9", "GYM")]
        self.projects.apply(
            lambda s: s.with_persons([self.alex, self.sam]).with_accounts([self.card, self.savings, self.joint])
            .with_transactions([*self.shop, *self.one, *self.two]), "Seed")
        flush()
        self.audit = self.page("Audit")

    def test_two_separate_sets_get_a_card_each_with_their_own_choice(self):
        self.assertEqual(2, len(self.audit._pairs))
        self.assertEqual(2, len(self.audit.findChildren(QComboBox)))
        first, second = self.audit._pairs
        self.audit._keep[frozenset(first.accounts)] = max(first.accounts, key=lambda a: first.sizes[a])
        self.audit._draw_detail()
        flush()
        self.assertEqual(2, len(self.audit.findChildren(QComboBox)))
        self.audit.remove_copies(first, self.audit._keep[frozenset(first.accounts)])      # one set fixed, the other stays
        flush()
        self.assertEqual(1, len(self.audit._pairs))
        self.assertEqual(frozenset(second.accounts), frozenset(self.audit._pairs[0].accounts))

    def test_every_account_is_shown_with_its_owner(self):
        self.assertEqual("Card (Alex)", self.audit._names[self.card.id])
        self.assertEqual("Joint (Sam)", self.audit._names[self.joint.id])
        combo_texts = [c.itemText(i) for c in self.audit.findChildren(QComboBox) for i in range(c.count())]
        self.assertTrue(all("(Alex)" in t or "(Sam)" in t for t in combo_texts))

    def test_a_shared_account_name_does_not_get_the_owner_twice(self):
        twin = AccountRecord(uuid4(), "Card", AccountType.CREDIT_CARD, owner_id=self.sam.id)
        self.projects.apply(lambda s: s.with_accounts([twin]), "Twin")
        flush()
        self.assertEqual("Card (Alex)", self.audit._names[self.card.id])
        self.assertEqual("Card (Sam)", self.audit._names[twin.id])


class TestRepeatedLinesPage(GuiCase):
    def setUp(self):
        super().setUp()
        self.open_project()
        self.card = AccountRecord(uuid4(), "Card", AccountType.CREDIT_CARD)
        # the statement of five days was imported twice: every line is there two times
        self.doubled = [txn(self.card, d, "-10", f"SHOP {d}") for d in range(1, 6) for _ in range(2)]
        self.single = txn(self.card, 20, "-3", "ONE")
        self.projects.apply(lambda s: s.with_accounts([self.card]).with_transactions([*self.doubled, self.single]), "Seed")
        flush()
        self.audit = self.page("Audit")

    def test_the_check_counts_the_extra_copies(self):
        check = next(c for c in self.audit._checks if c.key == "repeats")
        self.assertEqual(5, check.count)
        self.assertIn("5 extra copies in 1 stretch", check.summary)

    def test_removing_the_extra_copies_leaves_one_of_each_and_can_be_undone(self):
        (run,) = self.audit._runs
        self.assertTrue(self.audit.remove_surplus(run))
        flush()
        self.assertEqual(6, len(self.projects.state.transactions))
        self.assertEqual([], self.audit._runs)
        self.window._undo()
        flush()
        self.assertEqual(11, len(self.projects.state.transactions))

    def test_the_stretch_is_drawn_as_a_card_with_its_button(self):
        self.audit._choose("repeats")
        flush()
        texts = [b.text() for b in self.audit.findChildren(QPushButton)]
        self.assertIn("Remove 5 extra copies", texts)
