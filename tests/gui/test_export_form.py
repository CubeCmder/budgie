"""The Export page without Qt: boxes to selection, the sound category tree, and the words of the summary."""
from dataclasses import replace
from datetime import date
from unittest import TestCase
from uuid import uuid4

from budgie.gui.logic.account_filter import build_groups
from budgie.gui.logic.export_form import (
    ExportChoice, after_check, category_tree, count_lines, parents_of, to_selection,
)
from budgie.interchange.exporter import ExportCounts, ExportSelection, extract
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord
from budgie.ledger.records.person import PersonRecord
from budgie.ledger.state import LedgerState

SPAN = (date(2026, 1, 1), date(2026, 12, 31))


class TestToSelection(TestCase):
    def setUp(self):
        self.a, self.b, self.c = uuid4(), uuid4(), uuid4()
        self.x, self.y = uuid4(), uuid4()
        self.everything = ExportChoice(frozenset({self.a, self.b}), SPAN[0], SPAN[1], frozenset({self.x, self.y}))

    def select(self, choice):
        return to_selection(choice, frozenset({self.a, self.b}), frozenset({self.x, self.y}), SPAN)

    def test_a_box_that_takes_everything_is_no_limit(self):
        selection = self.select(self.everything)
        self.assertEqual((None, None, None, None), (selection.accounts, selection.first, selection.last, selection.categories))

    def test_some_accounts_and_categories_are_named(self):
        selection = self.select(replace(self.everything, accounts=frozenset({self.a}), categories=frozenset()))
        self.assertEqual(frozenset({self.a}), selection.accounts)
        self.assertEqual(frozenset(), selection.categories)

    def test_a_date_inside_the_span_is_a_limit_and_one_at_its_end_is_not(self):
        selection = self.select(replace(self.everything, first=date(2026, 3, 1), last=date(2026, 12, 31)))
        self.assertEqual((date(2026, 3, 1), None), (selection.first, selection.last))

    def test_without_data_there_is_no_date_limit(self):
        selection = to_selection(self.everything, frozenset(), frozenset(), None)
        self.assertEqual((None, None), (selection.first, selection.last))

    def test_the_include_boxes_pass_through(self):
        selection = self.select(replace(self.everything, keep_rules=False, keep_groups=False, keep_categorizations=False))
        self.assertEqual((False, False, False), (selection.keep_rules, selection.keep_groups, selection.keep_categorizations))


class TestCategoryTree(TestCase):
    def setUp(self):
        self.expense = CategoryRecord(uuid4(), "Expense", CategoryLevel.One)
        self.food = CategoryRecord(uuid4(), "food", CategoryLevel.Two, self.expense.id)
        self.bakery = CategoryRecord(uuid4(), "Bakery", CategoryLevel.Three, self.food.id)
        self.car = CategoryRecord(uuid4(), "Car", CategoryLevel.Two, self.expense.id)
        self.income = CategoryRecord(uuid4(), "Income", CategoryLevel.One)
        self.state = LedgerState().with_categories([self.expense, self.food, self.bakery, self.car, self.income])
        self.parents = parents_of(category_tree(self.state))

    def test_the_tree_goes_type_category_subcategory_by_name_ignoring_case(self):
        (expense, income) = category_tree(self.state)
        self.assertEqual(["Expense", "Income"], [expense.label, income.label])
        self.assertEqual(["Car", "food"], [c.label for c in expense.children])
        self.assertEqual(["Bakery"], [c.label for c in expense.children[1].children])

    def test_every_category_has_its_parent(self):
        self.assertEqual({self.expense.id: None, self.food.id: self.expense.id, self.bakery.id: self.food.id,
                          self.car.id: self.expense.id, self.income.id: None}, self.parents)

    def test_ticking_a_subcategory_ticks_the_boxes_above_it(self):
        ticked = after_check(frozenset(), self.bakery.id, True, self.parents)
        self.assertEqual({self.expense.id, self.food.id, self.bakery.id}, ticked)

    def test_ticking_a_category_does_not_tick_the_ones_below(self):
        self.assertEqual({self.expense.id, self.food.id}, after_check(frozenset(), self.food.id, True, self.parents))

    def test_clearing_a_category_clears_the_ones_below_it_and_no_other(self):
        every = frozenset({self.expense.id, self.food.id, self.bakery.id, self.car.id, self.income.id})
        ticked = after_check(every, self.food.id, False, self.parents)
        self.assertEqual({self.expense.id, self.car.id, self.income.id}, ticked)

    def test_clearing_a_type_clears_everything_under_it(self):
        every = frozenset({self.expense.id, self.food.id, self.bakery.id, self.car.id, self.income.id})
        self.assertEqual({self.income.id}, after_check(every, self.expense.id, False, self.parents))

    def test_the_choice_it_returns_can_always_be_exported_without_added_parents(self):
        for category in (self.bakery, self.car, self.income):
            with self.subTest(category=category.name):
                ticked = after_check(frozenset(), category.id, True, self.parents)
                self.assertEqual((), extract(self.state, ExportSelection(categories=ticked)).notes)


class TestCountLines(TestCase):
    def test_only_the_kinds_that_are_not_empty_are_named(self):
        self.assertEqual(["1 account", "120 transactions", "2 categories"],
                         count_lines(ExportCounts(accounts=1, transactions=120, categories=2)))

    def test_nothing_gives_no_line(self):
        self.assertEqual([], count_lines(ExportCounts()))


class TestAccountsWithoutTransactions(TestCase):
    def setUp(self):
        self.ana = PersonRecord(uuid4(), "Ana", "#111111")
        self.idle = AccountRecord(uuid4(), "Idle", AccountType.CHECKING, owner_id=self.ana.id)

    def test_a_group_with_no_transaction_is_left_out_of_the_filter(self):
        self.assertEqual([], build_groups([self.ana], [self.idle], {}))

    def test_an_export_keeps_it(self):
        (group,) = build_groups([self.ana], [self.idle], {}, keep_empty=True)
        self.assertEqual([self.idle.id], [line.id for line in group.accounts])

    def test_a_person_with_no_account_is_still_left_out(self):
        self.assertEqual([], build_groups([self.ana], [], {}, keep_empty=True))
