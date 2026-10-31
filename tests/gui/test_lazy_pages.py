"""A page that is not on screen does not redraw on every change of the project; it redraws when it is shown."""
from unittest import mock

import pytest

from tests.gui.test_gui_smoke import HAVE_QT, GuiCase, flush

pytestmark = pytest.mark.integration

if HAVE_QT:
    from budgie.gui.widgets.lazy import ReloadingPage


class LazyCase(GuiCase):
    def setUp(self):
        super().setUp()
        ReloadingPage.lazy = True                  # the smoke tests switch it off; here it is the point
        self.transactions = self.page("Transactions")
        self.index = self.window._page_index["Transactions"]

    def add_category(self, name: str) -> None:
        from uuid import uuid4
        from budgie.ledger.records.categories import CategoryLevel, CategoryRecord
        self.projects.apply(lambda s: s.with_categories([CategoryRecord(uuid4(), name, CategoryLevel.One)]), "Add")


class TestLazyPages(LazyCase):
    def test_a_page_that_is_not_visible_is_marked_out_of_date_and_not_redrawn(self):
        self.open_project()
        with mock.patch.object(self.transactions, "_reload") as reload:
            self.add_category("Expense")
            self.add_category("Income")
        reload.assert_not_called()
        self.assertTrue(self.transactions.is_stale)

    def test_it_redraws_once_when_it_is_shown_after_several_changes(self):
        self.open_project()
        self.window.show()
        flush()
        with mock.patch.object(self.transactions, "_reload") as reload:
            self.add_category("Expense")
            self.add_category("Income")
            self.add_category("Savings")
            reload.assert_not_called()
            self.window._show_transactions()
            flush()
        reload.assert_called_once()
        self.assertFalse(self.transactions.is_stale)

    def test_the_page_on_screen_redraws_at_once_and_the_others_wait(self):
        self.open_project()
        self.window.show()
        flush()
        ledger = self.window._pages["Ledger"]
        current = ledger._stack.currentWidget()          # the tab on screen: the Overview
        others = [page for page in (*self.window._pages.values(), ledger.transactions)
                  if page is not current and isinstance(page, ReloadingPage)]
        self.assertTrue(isinstance(current, ReloadingPage) and ledger.transactions in others)
        self.add_category("Expense")
        self.assertFalse(current.is_stale)
        self.assertTrue(all(page.is_stale for page in others))

    def test_a_page_shows_the_current_project_after_the_switch(self):
        self.seed()
        self.assertTrue(self.transactions.is_stale)
        self.window._show_transactions()                 # also for a window that was never shown
        self.assertFalse(self.transactions.is_stale)
        self.assertIn("4 transactions", self.transactions._set_line.text())

    def test_the_old_behaviour_is_still_there_with_lazy_off(self):
        ReloadingPage.lazy = False
        self.seed()
        self.assertFalse(self.transactions.is_stale)
        self.assertIn("4 transactions", self.transactions._set_line.text())
