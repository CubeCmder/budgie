"""The label of a category (essential or discretionary): where it lives, which one applies, and the change that sets it."""
from unittest import TestCase
from uuid import uuid4

from budgie.ledger.diff import diff
from budgie.ledger.necessity import (
    DEFAULT, children_labelled_apart, necessity_of, own_necessity, set_necessity,
)
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord, Necessity
from budgie.ledger.state import LedgerState

E, D = Necessity.ESSENTIAL, Necessity.DISCRETIONARY


class NecessityCase(TestCase):
    """Expense > Food > Groceries and Restaurants; Expense > Fun; Income > Pay. No label anywhere yet."""

    def setUp(self):
        self.expense = CategoryRecord(uuid4(), "Expense", CategoryLevel.One)
        self.food = CategoryRecord(uuid4(), "Food", CategoryLevel.Two, self.expense.id)
        self.groceries = CategoryRecord(uuid4(), "Groceries", CategoryLevel.Three, self.food.id)
        self.restaurants = CategoryRecord(uuid4(), "Restaurants", CategoryLevel.Three, self.food.id)
        self.fun = CategoryRecord(uuid4(), "Fun", CategoryLevel.Two, self.expense.id)
        self.income = CategoryRecord(uuid4(), "Income", CategoryLevel.One)
        self.pay = CategoryRecord(uuid4(), "Pay", CategoryLevel.Two, self.income.id)
        self.state = LedgerState().with_categories([self.expense, self.food, self.groceries, self.restaurants, self.fun,
                                                    self.income, self.pay])

    def label(self, category, necessity):
        """Put a label on a category of the state (through the change) and return the state."""
        self.state = set_necessity(category.id, necessity)(self.state)
        return self.state


class TestWhichLabelApplies(NecessityCase):
    def test_a_tree_with_no_label_is_discretionary(self):
        self.assertEqual(DEFAULT, necessity_of(self.state, self.groceries.id))
        self.assertEqual(D, DEFAULT)

    def test_a_label_covers_everything_below_it(self):
        self.label(self.food, E)
        self.assertEqual(E, necessity_of(self.state, self.food.id))
        self.assertEqual(E, necessity_of(self.state, self.groceries.id))
        self.assertEqual(E, necessity_of(self.state, self.restaurants.id))
        self.assertEqual(D, necessity_of(self.state, self.fun.id))        # a sibling branch is not touched

    def test_a_label_lower_down_overrides_the_one_above(self):
        self.label(self.food, E)
        self.label(self.restaurants, D)
        self.assertEqual(E, necessity_of(self.state, self.groceries.id))
        self.assertEqual(D, necessity_of(self.state, self.restaurants.id))
        self.assertEqual(E, necessity_of(self.state, self.food.id))       # money filed at Food itself stays essential

    def test_a_label_at_the_root_covers_the_whole_type(self):
        self.label(self.expense, E)
        self.assertEqual({E}, {necessity_of(self.state, c.id) for c in (self.food, self.groceries, self.fun)})

    def test_own_label_is_only_what_was_put_on_the_category(self):
        self.label(self.food, E)
        self.assertEqual(E, own_necessity(self.state, self.food.id))
        self.assertIsNone(own_necessity(self.state, self.groceries.id))   # it follows Food, it does not hold a label
        self.assertIsNone(own_necessity(self.state, uuid4()))

    def test_an_unknown_category_is_the_default(self):
        self.assertEqual(DEFAULT, necessity_of(self.state, uuid4()))


class TestSettingTheLabel(NecessityCase):
    def test_taking_the_label_off_makes_the_category_follow_the_one_above_again(self):
        self.label(self.food, E)
        self.label(self.restaurants, D)
        self.label(self.restaurants, None)
        self.assertIsNone(own_necessity(self.state, self.restaurants.id))
        self.assertEqual(E, necessity_of(self.state, self.restaurants.id))

    def test_the_same_label_again_gives_back_the_same_state(self):
        self.label(self.food, E)
        before = self.state
        self.assertIs(before, set_necessity(self.food.id, E)(before))
        self.assertIs(before, set_necessity(self.groceries.id, None)(before))   # nothing to take off

    def test_setting_a_label_changes_only_that_category(self):
        before = self.state
        after = set_necessity(self.food.id, E)(before)
        changed = diff(before, after)
        self.assertEqual({self.food.id}, {record_id for record_id in after.categories
                                          if after.categories[record_id] != before.categories[record_id]})
        self.assertIsNotNone(changed)
        for category in (self.expense, self.groceries, self.restaurants, self.fun):
            self.assertEqual(category, after.categories[category.id])

    def test_the_rest_of_the_record_is_kept(self):
        after = set_necessity(self.food.id, E)(self.state)
        food = after.categories[self.food.id]
        self.assertEqual((self.food.name, self.food.level, self.food.parent_id), (food.name, food.level, food.parent_id))

    def test_an_unknown_category_fails_when_the_change_runs(self):
        change = set_necessity(uuid4(), E)
        with self.assertRaises(KeyError):
            change(self.state)


class TestSplitCategories(NecessityCase):
    def test_a_category_with_children_labelled_apart_says_which(self):
        self.label(self.food, E)
        self.label(self.restaurants, D)
        self.assertEqual((self.restaurants.id,), children_labelled_apart(self.state, self.food.id))

    def test_children_that_follow_their_parent_are_not_apart(self):
        self.label(self.food, E)
        self.assertEqual((), children_labelled_apart(self.state, self.food.id))

    def test_a_child_labelled_like_its_parent_is_not_apart(self):
        self.label(self.food, E)
        self.label(self.groceries, E)
        self.assertEqual((), children_labelled_apart(self.state, self.food.id))
