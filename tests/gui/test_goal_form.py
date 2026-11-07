"""What the goal editor accepts and says, without Qt: the amount a person types, the words, and the lines of a category."""
from decimal import Decimal
from unittest import TestCase
from uuid import uuid4

from budgie.analysis.entries import CategoryView
from budgie.gui.logic.goal_form import (
    default_unit, edit_text, format_amount, free_units, goal_lines, parse_amount, unit_phrase)
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord
from budgie.ledger.records.goals import GoalRecord, GoalUnit
from budgie.ledger.state import LedgerState

M, Y, Q, W = GoalUnit.MONTH, GoalUnit.YEAR, GoalUnit.QUARTER, GoalUnit.WEEK


def dec(text):
    return Decimal(text)


class TestParseAmount(TestCase):
    def test_a_plain_or_formatted_amount_is_read(self):
        self.assertEqual(dec("500"), parse_amount("500"))
        self.assertEqual(dec("1200.50"), parse_amount("$1,200.50"))
        self.assertEqual(dec("12.5"), parse_amount("12.5"))
        self.assertEqual(dec("80"), parse_amount("  80 "))
        self.assertEqual(dec("0.5"), parse_amount(".5"))
        self.assertEqual(dec("7"), parse_amount("$ 7"))

    def test_what_is_not_a_positive_amount_is_refused(self):
        for text in ("", " ", "$", "0", "0.00", "-5", "abc", "1,2", "1.234", "1e3", "nan", "inf", "5 dollars", "1,2345"):
            self.assertIsNone(parse_amount(text), text)


class TestWords(TestCase):
    def test_a_whole_amount_has_no_cents_and_any_other_has_two_decimals(self):
        self.assertEqual("$500", format_amount(dec("500")))
        self.assertEqual("$1,200", format_amount(dec("1200.00")))
        self.assertEqual("$12.50", format_amount(dec("12.5")))

    def test_the_box_shows_an_amount_that_reads_back_the_same(self):
        for amount in (dec("500"), dec("12.5"), dec("1200"), dec("0.05")):
            self.assertEqual(amount, parse_amount(edit_text(amount)))

    def test_every_unit_has_words(self):
        self.assertEqual(["a week", "a month", "a quarter", "a year"], [unit_phrase(u) for u in (W, M, Q, Y)])


class TestLines(TestCase):
    """Expense > Food > Coffee; Food has a goal of 300 a month."""

    def setUp(self):
        self.expense = CategoryRecord(uuid4(), "Expense", CategoryLevel.One)
        self.food = CategoryRecord(uuid4(), "Food", CategoryLevel.Two, self.expense.id)
        self.coffee = CategoryRecord(uuid4(), "Coffee", CategoryLevel.Three, self.food.id)
        self.state = LedgerState().with_categories([self.expense, self.food, self.coffee])

    def give(self, category, amount, per=M):
        self.state = self.state.with_goals([GoalRecord(uuid4(), dec(amount), category_id=category.id, per=per)])

    def lines(self, category):
        return goal_lines(self.state, CategoryView(self.state), category.id)

    def test_a_category_without_goals_has_no_lines(self):
        self.assertEqual([], self.lines(self.food))

    def test_the_lines_run_from_the_shortest_unit_to_the_longest(self):
        self.give(self.food, "3000", Y)
        self.give(self.food, "300", M)
        self.give(self.food, "70", W)
        self.assertEqual(["a week", "a month", "a year"], [line.unit for line in self.lines(self.food)])

    def test_a_goal_that_is_held_down_by_the_goal_above_says_so(self):
        self.give(self.food, "300")
        self.give(self.coffee, "500")
        [line] = self.lines(self.coffee)
        self.assertEqual(dec("500"), line.goal.amount)                 # what was typed stays
        self.assertEqual("Held to $300 a month by Food", line.held)

    def test_a_goal_that_is_lower_than_the_goal_above_is_not_held(self):
        self.give(self.food, "300")
        self.give(self.coffee, "50")
        self.assertIsNone(self.lines(self.coffee)[0].held)
        self.assertIsNone(self.lines(self.food)[0].held)

    def test_a_goal_of_another_unit_holds_nothing(self):
        self.give(self.food, "300", M)
        self.give(self.coffee, "500", Y)
        self.assertIsNone(self.lines(self.coffee)[0].held)

    def test_the_note_gives_the_cents_of_the_goal_that_holds(self):
        self.give(self.food, "12.5")
        self.give(self.coffee, "50")
        self.assertEqual("Held to $12.50 a month by Food", self.lines(self.coffee)[0].held)

    def test_a_category_has_a_goal_for_each_unit_and_the_free_ones_are_listed(self):
        self.give(self.food, "300", M)
        self.give(self.food, "70", W)
        self.assertEqual([Q, Y], free_units(self.state, self.food.id))
        self.assertEqual(list(GoalUnit), free_units(self.state, self.coffee.id))

    def test_the_first_unit_offered_is_the_month_when_it_is_free(self):
        self.assertIs(M, default_unit([W, M, Q, Y]))
        self.assertIs(Q, default_unit([Q, Y]))
        self.assertIsNone(default_unit([]))
