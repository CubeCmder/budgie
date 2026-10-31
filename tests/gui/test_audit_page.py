"""The Audit page: the list of checks, the duplicates and their fix, the unmatched transfers (no fix)."""
from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from PyQt5.QtWidgets import QComboBox, QPushButton

from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord
from budgie.ledger.records.categorization import Categorization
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

    def test_the_page_is_under_tools_and_lists_the_two_checks(self):
        self.assertIn("Audit", self.window._pages)
        self.assertEqual(["Duplicate lines", "Unmatched transfers"], self.titles())
        self.assertEqual([1, 1], [c.count for c in self.audit._checks])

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
        self.assertFalse(self.audit._checks[1].fixable)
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
