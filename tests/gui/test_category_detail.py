"""The editor on the right of the Categories page (``widgets/category_detail.py``) and how it tells the page what to show."""
from unittest import mock

import pytest
from PyQt5.QtWidgets import QLineEdit, QMessageBox, QPushButton, QToolButton

from PyQt5.QtCore import Qt
from PyQt5.QtTest import QTest

from tests.gui.test_gui_smoke import GuiCase, flush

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

    def type_a_name_and_click_out(self, name, apply=None):
        """Rename the open category inline and leave the box with Tab (a click elsewhere takes the same road)."""
        self.window.resize(1300, 900)
        self.window.show()
        self.window._switch_page(self.window._page_index["Categories"])
        flush()
        self.page_._select(("cat", self.food.id))
        flush()
        self.detail._start_rename()
        flush()
        edit = next(e for e in self.detail.findChildren(QLineEdit) if e.text() == "Food")
        edit.setFocus()
        QTest.qWait(50)
        self.assertTrue(edit.hasFocus())
        edit.selectAll()
        QTest.keyClicks(edit, name)
        QTest.keyClick(edit, Qt.Key_Tab)
        if apply is not None:
            # Not yet: the box is inside its focus-out event, and the redraw that ends a rename deletes it (on
            # Windows that ends the process; the offscreen platform survives it, so this looks at the timing)
            apply.assert_not_called()
        QTest.qWait(50)
        flush()

    def test_a_click_out_of_the_name_box_renames_after_its_focus_out_event(self):
        with mock.patch.object(type(self.detail), "_rename") as rename:
            self.type_a_name_and_click_out("Groceries", rename)
            rename.assert_called_once()
            self.assertEqual("Groceries", rename.call_args[0][1])

    def test_a_click_out_of_the_name_box_renames_the_category(self):
        self.type_a_name_and_click_out("Groceries")
        self.assertEqual("Groceries", self.projects.state.categories[self.food.id].name)
        self.assertEqual("Rename Food to Groceries", self.projects.history().current.label)

    def test_a_click_out_of_the_name_box_with_the_same_name_closes_it(self):
        self.type_a_name_and_click_out("Food")
        self.assertEqual("Food", self.projects.state.categories[self.food.id].name)
        self.assertFalse(self.detail._renaming)
