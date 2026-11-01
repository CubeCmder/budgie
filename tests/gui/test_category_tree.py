"""The tree on the left of the Categories page: what the search, the type chips, the sort and the fold leave in it."""
from uuid import uuid4

import pytest
from PyQt5.QtWidgets import QLabel

from budgie.gui.widgets.category_rows import TreeRow
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord, CategoryType
from tests.gui.test_gui_smoke import GuiCase

pytestmark = pytest.mark.integration


class TestCategoryTree(GuiCase):
    def setUp(self):
        super().setUp()
        self.seed()
        self.bills = CategoryRecord(uuid4(), "Bills", CategoryLevel.Two, self.expense.id)
        self.projects.apply(lambda s: s.with_categories([self.bills]), "Add Bills")
        self.page_ = self.page("Categories")

    def rows(self):
        """``(kind, name)`` of every row of the tree, in order."""
        rows = [self.page_._tree_layout.itemAt(i).widget() for i in range(self.page_._tree_layout.count())]
        return [(r.kind, next(l.text() for l in r.findChildren(QLabel) if l.text() and not l.text().isdigit()))
                for r in rows if isinstance(r, TreeRow)]

    def test_every_node_is_listed_under_its_type_with_the_uncategorized_bucket_last(self):
        self.assertEqual([("cat", "Employment"), ("cat", "Bills"), ("cat", "Food"), ("sub", "Coffee"), ("uncat", "Uncategorized")],
                         self.rows())

    def test_a_search_keeps_a_category_for_the_subcategories_that_match(self):
        self.page_._search.setText("coffee")
        self.assertEqual([("cat", "Food"), ("sub", "Coffee")], self.rows())

    def test_a_search_that_matches_nothing_leaves_an_empty_tree(self):
        self.page_._search.setText("zzz")
        self.assertEqual([], self.rows())

    def test_a_search_for_the_bucket_leaves_only_the_bucket(self):
        self.page_._search.setText("uncat")
        self.assertEqual([("uncat", "Uncategorized")], self.rows())

    def test_a_type_that_is_switched_off_is_not_listed(self):
        self.page_._chips[CategoryType.Expense].setChecked(False)
        self.assertEqual([("cat", "Employment"), ("uncat", "Uncategorized")], self.rows())

    def test_collapse_all_hides_the_subcategories_and_expand_all_brings_them_back(self):
        self.page_._toggle_expand_all()
        self.assertNotIn(("sub", "Coffee"), self.rows())
        self.page_._toggle_expand_all()
        self.assertIn(("sub", "Coffee"), self.rows())

    def test_a_search_opens_the_categories_that_were_collapsed(self):
        self.page_._toggle_expand_all()
        self.page_._search.setText("coffee")
        self.assertIn(("sub", "Coffee"), self.rows())

    def test_the_sort_by_count_puts_the_fuller_category_first(self):
        groups = [g for g in self.page_._view.groups() if g.cat_type == CategoryType.Expense]
        counts = {self.food.id: 5, self.bills.id: 0}
        self.assertEqual(["Bills", "Food"], [g.name for g, _ in self.page_._visible_groups(groups, "", counts)])
        self.page_._toggle_sort()
        self.assertEqual(["Food", "Bills"], [g.name for g, _ in self.page_._visible_groups(groups, "", counts)])
