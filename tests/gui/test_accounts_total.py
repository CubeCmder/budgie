"""The total on the Accounts & Persons page is the balance change of the accounts: every transaction, transfers included.
It is not the Dashboard's Net (income minus expenses), and the page says so."""
from uuid import uuid4

import pytest

from budgie.ledger.records.categories import CategoryLevel, CategoryRecord
from budgie.ledger.records.categorization import Categorization
from tests.gui.test_gui_smoke import GuiCase, flush

pytestmark = pytest.mark.integration


class TestAccountsTotal(GuiCase):
    def setUp(self):
        super().setUp()
        self.seed()
        self.page_ = self.page("Accounts & Persons")

    def file_as_transfer(self, description):
        transfer = CategoryRecord(uuid4(), "Transfer", CategoryLevel.One)
        txn = next(t for t in self.projects.state.transactions.values() if t.description == description)
        self.projects.apply(lambda s: s.with_categories([transfer]).with_categorizations({txn.id: Categorization(transfer.id)}),
                            "Transfer")
        flush()

    def test_the_total_is_called_a_balance_change_not_a_net(self):
        text = self.page_._subtitle.text()
        self.assertIn("balance change", text)
        self.assertNotIn("net", text.lower().replace("balance change", ""))

    def test_it_adds_up_every_transaction_and_a_transfer_is_in_it(self):
        self.assertIn("$955.51", self.page_._subtitle.text())            # 1000 - 4.50 - 30 - 9.99
        self.file_as_transfer("IGA EXTRA")                               # -30, now a transfer
        self.assertIn("$955.51", self.page_._subtitle.text())            # the same: a transfer still moved money

    def test_the_dashboards_net_leaves_the_transfer_out_and_the_tooltip_says_why(self):
        self.file_as_transfer("IGA EXTRA")
        self.assertEqual("+$986", self.page("Dashboard")._stat_net._value.text())      # 955.51 + 30, to the dollar
        tip = self.page_._subtitle.toolTip()
        self.assertIn("transfers", tip)
        self.assertIn("Net", tip)
