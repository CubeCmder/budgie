"""The editor on the right of the Categories page (``widgets/category_detail.py``) and how it tells the page what to show."""
from unittest import mock

import pytest
from PyQt5.QtWidgets import QLineEdit, QMessageBox, QPushButton, QToolButton

from tests.gui.test_gui_smoke import GuiCase

pytestmark = pytest.mark.integration


class TestCategoryDetail(GuiCase):
    def setUp(self):
        super().setUp()
        self.seed()
        self.page_ = self.page("Categories")
        self.detail = self.page_._detail

    def button(self, tooltip):
        return next(b for b in self.detail.findChildren(QToolButton) if b.toolTip() == tooltip)

    def test_the_open_button_of_a_subcategory_row_selects_that_subcategory(self):
        self.page_._select(("cat", self.food.id))
        self.button("Open").click()
        self.assertEqual(("sub", self.coffee.id), self.page_._selection)

    def test_a_new_subcategory_becomes_the_selection(self):
        self.page_._select(("cat", self.food.id))
        self.detail._start_add_sub()
        name = next(e for e in self.detail.findChildren(QLineEdit) if e.placeholderText() == "Subcategory name…")
        name.setText("Bakery")
        name.returnPressed.emit()
        made = next(c for c in self.projects.state.categories.values() if c.name == "Bakery")
        self.assertEqual(("sub", made.id), self.page_._selection)
        self.assertEqual("Add subcategory Bakery", self.projects.history().current.label)

    def test_deleting_a_subcategory_selects_its_category(self):
        self.page_._select(("sub", self.coffee.id))
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            self.detail._delete_category_record(self.coffee)
        self.assertNotIn(self.coffee.id, self.projects.state.categories)
        self.assertEqual(("cat", self.food.id), self.page_._selection)

    def test_deleting_a_category_clears_the_selection(self):
        self.page_._select(("cat", self.food.id))
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            self.detail._delete_category_record(self.food)
        self.assertIsNone(self.page_._selection)

    def test_declining_the_delete_changes_nothing(self):
        self.page_._select(("sub", self.coffee.id))
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.No):
            self.detail._delete_category_record(self.coffee)
        self.assertIn(self.coffee.id, self.projects.state.categories)
        self.assertEqual(("sub", self.coffee.id), self.page_._selection)

    def test_a_click_on_view_all_reaches_the_page_signal(self):
        self.page_._select(("sub", self.coffee.id))
        got = []
        self.page_.showTransactions.connect(got.append)
        link = next(b for b in self.detail.findChildren(QPushButton) if b.text().startswith("View all"))
        link.click()
        self.assertEqual([("cat", self.food.id)], got)
