"""The accounts under their persons in the filter panel, driven without a screen: boxes, folding and what the panel
reports."""
import os
import unittest
from datetime import datetime
from decimal import Decimal
from uuid import uuid4

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import Qt

from budgie.analysis.entries import build_entries
from budgie.gui.logic.account_filter import Check, build_groups
from budgie.gui.logic.filter_state import scope_of
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.person import PersonRecord
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.state import LedgerState
from budgie.utils.timeutil import as_utc

pytestmark = pytest.mark.integration

ANA = PersonRecord(uuid4(), "Ana", "#1D9E75")
BEN = PersonRecord(uuid4(), "Ben", "#378ADD")
ANA_MAIN = AccountRecord(uuid4(), "Main", AccountType.CHECKING, owner_id=ANA.id)
ANA_CARD = AccountRecord(uuid4(), "Card", AccountType.CREDIT_CARD, owner_id=ANA.id)
BEN_MAIN = AccountRecord(uuid4(), "Main", AccountType.CHECKING, owner_id=BEN.id)
SHARED = AccountRecord(uuid4(), "Shared", AccountType.CASH)


def txn(account, day):
    return TransactionRecord(uuid4(), account.id, as_utc(datetime(2026, 1, day)), Decimal("-5"), f"T{day}")


def state_of(*pairs):
    """A ledger with the persons, every account, and the transactions ``(account, day)``."""
    state = LedgerState().with_persons([ANA, BEN]).with_accounts([ANA_MAIN, ANA_CARD, BEN_MAIN, SHARED])
    return state.with_transactions([txn(a, d) for a, d in pairs])


class WidgetCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from budgie.gui.app import BudgieApp
        cls.app = BudgieApp.instance() or BudgieApp([])

    def make(self, state):
        from budgie.gui.widgets.account_filter import AccountFilter
        widget = AccountFilter()
        self.addCleanup(widget.deleteLater)
        counts = {}
        for entry in build_entries(state):
            counts[entry.account.id] = counts.get(entry.account.id, 0) + 1
        widget.set_groups(build_groups(state.persons.values(), state.accounts.values(), counts))
        self.events = []
        widget.changed.connect(lambda: self.events.append(1))
        return widget


class TestAccountFilter(WidgetCase):
    def setUp(self):
        self.state = state_of((ANA_MAIN, 1), (ANA_CARD, 2), (BEN_MAIN, 3), (SHARED, 4))
        self.widget = self.make(self.state)

    def test_everything_starts_checked(self):
        self.assertTrue(self.widget.all_checked())
        self.assertEqual({ANA_MAIN.id, ANA_CARD.id, BEN_MAIN.id, SHARED.id}, self.widget.checked_ids())
        self.assertEqual(Check.ALL, self.widget.check_header_state(ANA.id))

    def test_clicking_a_person_unchecks_all_their_accounts_once_and_clicking_again_checks_them(self):
        header = self.widget._headers[ANA.id]
        header.click()
        self.assertEqual({BEN_MAIN.id, SHARED.id}, self.widget.checked_ids())
        self.assertEqual(Check.NONE, self.widget.check_header_state(ANA.id))
        self.assertEqual([False, False], [self.widget._boxes[a.id].isChecked() for a in (ANA_MAIN, ANA_CARD)])
        self.assertTrue(self.widget._boxes[BEN_MAIN.id].isChecked())      # what the user sees, not only the set
        self.assertEqual(1, len(self.events))                  # one change for two accounts
        header.click()
        self.assertTrue(self.widget.all_checked())
        self.assertEqual([True, True], [self.widget._boxes[a.id].isChecked() for a in (ANA_MAIN, ANA_CARD)])
        self.assertEqual(2, len(self.events))

    def test_one_account_off_makes_its_person_partly_checked_and_a_click_checks_all(self):
        self.widget._boxes[ANA_CARD.id].setChecked(False)
        self.assertEqual(Qt.PartiallyChecked, self.widget._headers[ANA.id].checkState())
        self.assertEqual(Check.SOME, self.widget.check_header_state(ANA.id))
        self.widget._headers[ANA.id].click()
        self.assertEqual(Qt.Checked, self.widget._headers[ANA.id].checkState())
        self.assertTrue(self.widget.all_checked())

    def test_the_other_people_are_not_touched(self):
        self.widget._headers[BEN.id].click()
        self.assertEqual(Check.ALL, self.widget.check_header_state(ANA.id))
        self.assertEqual({ANA_MAIN.id, ANA_CARD.id, SHARED.id}, self.widget.checked_ids())

    def test_unassigned_accounts_form_their_own_group(self):
        self.widget._headers[None].click()
        self.assertEqual({ANA_MAIN.id, ANA_CARD.id, BEN_MAIN.id}, self.widget.checked_ids())

    def test_folding_hides_the_accounts_and_keeps_what_is_checked(self):
        self.widget._boxes[ANA_CARD.id].setChecked(False)
        self.widget._chevrons[ANA.id].click()
        self.assertTrue(self.widget.is_folded(ANA.id))
        self.assertTrue(self.widget._bodies[ANA.id].isHidden())
        self.assertEqual("Show the accounts", self.widget._chevrons[ANA.id].toolTip())
        self.assertNotIn(ANA_CARD.id, self.widget.checked_ids())
        self.widget._chevrons[ANA.id].click()
        self.assertFalse(self.widget._bodies[ANA.id].isHidden())
        self.assertEqual("Hide the accounts", self.widget._chevrons[ANA.id].toolTip())

    def test_folding_is_not_a_change_of_the_filter(self):
        self.widget._chevrons[ANA.id].click()
        self.assertEqual([], self.events)

    def test_the_choice_and_the_folding_survive_a_redraw_and_a_new_account_is_checked(self):
        self.widget._boxes[BEN_MAIN.id].setChecked(False)
        self.widget._chevrons[ANA.id].click()
        extra = AccountRecord(uuid4(), "Extra", AccountType.CASH, owner_id=BEN.id)
        state = self.state.with_accounts([extra]).with_transactions([txn(extra, 5)])
        counts = {e.account.id: 1 for e in build_entries(state)}
        self.widget.set_groups(build_groups(state.persons.values(), state.accounts.values(), counts))
        self.assertNotIn(BEN_MAIN.id, self.widget.checked_ids())
        self.assertIn(extra.id, self.widget.checked_ids())
        self.assertTrue(self.widget.is_folded(ANA.id))
        self.assertEqual(Check.SOME, self.widget.check_header_state(BEN.id))

    def test_an_account_that_goes_away_is_forgotten(self):
        self.widget._boxes[SHARED.id].setChecked(False)
        state = state_of((ANA_MAIN, 1))
        self.widget.set_groups(build_groups(state.persons.values(), state.accounts.values(), {ANA_MAIN.id: 1}))
        self.assertTrue(self.widget.all_checked())

    def test_check_all_can_stay_silent(self):
        self.widget._headers[ANA.id].click()
        before = len(self.events)
        self.widget.check_all(emit=False)
        self.assertEqual(before, len(self.events))
        self.assertTrue(self.widget.all_checked())
        self.assertEqual(Qt.Checked, self.widget._headers[ANA.id].checkState())


class TestPanel(WidgetCase):
    def make_panel(self, state):
        from budgie.analysis.entries import CategoryView
        from budgie.gui.pages.transactions_page import FilterPanel
        panel = FilterPanel()
        self.addCleanup(panel.deleteLater)
        panel.set_data(build_entries(state), list(state.persons.values()), CategoryView(state).groups(),
                       list(state.accounts.values()))
        return panel

    def test_a_person_unchecked_in_the_panel_filters_their_transactions_out(self):
        state = state_of((ANA_MAIN, 1), (ANA_CARD, 2), (BEN_MAIN, 3))
        panel = self.make_panel(state)
        self.assertIsNone(panel.state().accounts)                         # nothing filters by default
        panel._owners._headers[ANA.id].click()
        self.assertEqual({BEN_MAIN.id}, panel.state().accounts)
        kept = scope_of(panel.state()).select(build_entries(state))
        self.assertEqual(["T3"], [e.txn.description for e in kept])

    def test_reset_checks_everything_again(self):
        panel = self.make_panel(state_of((ANA_MAIN, 1), (BEN_MAIN, 3)))
        panel._owners._headers[BEN.id].click()
        panel.reset()
        self.assertIsNone(panel.state().accounts)

    def test_the_panel_has_no_separate_person_filter(self):
        panel = self.make_panel(state_of((ANA_MAIN, 1)))
        self.assertFalse(hasattr(panel, "_persons"))
