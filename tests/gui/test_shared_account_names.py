"""Two people with an account of one name: the pages must tell the accounts apart and never confuse them."""
from uuid import uuid4

import pytest

from tests.gui.test_gui_smoke import HAVE_QT, GuiCase

pytestmark = pytest.mark.integration

if HAVE_QT:
    from PyQt5.QtWidgets import QLabel

from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.person import PersonRecord
from budgie.ledger.records.transaction import TransactionRecord
from budgie.utils.timeutil import as_utc
from datetime import datetime
from decimal import Decimal


class SharedNames(GuiCase):
    def setUp(self):
        super().setUp()
        self.open_project()
        self.ana, self.ben = PersonRecord(uuid4(), "Ana", "#1D9E75"), PersonRecord(uuid4(), "Ben", "#378ADD")
        self.mine = AccountRecord(uuid4(), "Chequing", AccountType.CHECKING, owner_id=self.ana.id)
        self.theirs = AccountRecord(uuid4(), "Chequing", AccountType.CHECKING, owner_id=self.ben.id)
        self.t_mine = TransactionRecord(uuid4(), self.mine.id, as_utc(datetime(2026, 1, 2)), Decimal("-5"), "MINE")
        self.t_theirs = TransactionRecord(uuid4(), self.theirs.id, as_utc(datetime(2026, 1, 3)), Decimal("-7"), "THEIRS")
        self.projects.apply(
            lambda s: s.with_(self.ana, self.ben).with_(self.mine, self.theirs)
            .with_(self.t_mine, self.t_theirs), "Seed")


class TestTransactions(SharedNames):
    def test_the_cards_show_which_account_each_belongs_to(self):
        page = self.page("Transactions")
        texts = {label.text() for card in page._window.cards for label in card.findChildren(QLabel)}
        self.assertIn("Chequing (Ana)", texts)
        self.assertIn("Chequing (Ben)", texts)

    def test_editing_a_transaction_of_the_second_account_does_not_pick_the_first(self):
        from budgie.analysis.entries import build_entries
        from budgie.gui.dialogs.transaction_editor import TransactionEditor
        from budgie.ledger.accounts import account_labels
        page = self.page("Transactions")
        entry = next(e for e in build_entries(self.projects.state) if e.id == self.t_theirs.id)
        editor = TransactionEditor(page._accounts(), account_labels(self.projects.state), entry=entry)
        self.addCleanup(editor.deleteLater)
        self.assertEqual(self.theirs.id, page._accounts()[editor._account.currentIndex()].id)
        self.assertEqual(["Chequing (Ana)", "Chequing (Ben)"],
                         [editor._account.itemText(i) for i in range(editor._account.count())])

    def test_the_dashboard_counts_two_accounts_of_one_name_as_two(self):
        self.assertIn("2 accounts", self.page("Dashboard")._stat_net._context.text())


class TestImportWizard(SharedNames):
    def test_each_account_remembers_its_own_column_layout(self):
        from budgie.gui.dialogs.import_wizard import ImportWizard
        wizard = ImportWizard(path=str(self.csv))
        self.addCleanup(wizard.deleteLater)
        keys = []
        for index in range(wizard._account.count()):
            wizard._account.setCurrentIndex(index)
            keys.append(wizard._mapping_key())
        self.assertEqual(2, len(set(keys)))
        self.assertEqual({f"import_mapping/{self.mine.id}", f"import_mapping/{self.theirs.id}"}, set(keys))
        self.assertEqual(["Chequing (Ana)", "Chequing (Ben)"],
                         [wizard._account.itemText(i) for i in range(wizard._account.count())])


class TestAccountsPage(SharedNames):
    def refused_text(self, name, owner_id):
        """The text of the box that the page shows when the account dialog asks for this name and owner."""
        from unittest.mock import patch
        from PyQt5.QtWidgets import QDialog, QMessageBox
        from budgie.gui.pages.accounts_page import AccountDialog
        values = {"name": name, "type": AccountType.CHECKING, "institution": "", "owner_id": owner_id, "sign": None}
        before = self.projects.state
        with patch.object(AccountDialog, "exec_", return_value=QDialog.Accepted), \
                patch.object(AccountDialog, "values", return_value=values), \
                patch.object(QMessageBox, "warning") as warning:
            self.page("Accounts & Persons")._add_account(None)
        self.assertIs(before, self.projects.state)
        return warning.call_args.args[2]

    def test_the_refusal_names_the_owner(self):
        self.assertIn("Ana already has an account called", self.refused_text("chequing", self.ana.id))
        self.assertIn("Ben already has an account called", self.refused_text("Chequing ", self.ben.id))

    def test_the_same_name_for_a_third_owner_or_for_none_is_accepted(self):
        from unittest.mock import patch
        from PyQt5.QtWidgets import QDialog, QMessageBox
        from budgie.gui.pages.accounts_page import AccountDialog
        for owner_id in (None, self.ana.id):
            name = "Chequing" if owner_id is None else "Savings"
            values = {"name": name, "type": AccountType.CHECKING, "institution": "", "owner_id": owner_id, "sign": None}
            with patch.object(AccountDialog, "exec_", return_value=QDialog.Accepted), \
                    patch.object(AccountDialog, "values", return_value=values), \
                    patch.object(QMessageBox, "warning") as warning:
                self.page("Accounts & Persons")._add_account(None)
            warning.assert_not_called()
            self.assertEqual(f"Add account {name}", self.projects.history().current.label)
        self.assertIn("There is already a shared", self.refused_text("chequing", None))
