"""What the goal editor accepts and says, without Qt: the amount a person types, the words, and the lines of a category."""
from decimal import Decimal
from unittest import TestCase
from uuid import uuid4

from budgie.analysis.entries import CategoryView
from budgie.gui.logic.goal_form import (
    DEFAULT_UNIT, UNITS, edit_text, format_amount, goal_line, held_note, parse_amount, unit_phrase)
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


class TestLine(TestCase):
    """Expense > Food > Coffee; Food has a goal of 300 a month."""

    def setUp(self):
        self.expense = CategoryRecord(uuid4(), "Expense", CategoryLevel.One)
        self.food = CategoryRecord(uuid4(), "Food", CategoryLevel.Two, self.expense.id)
        self.coffee = CategoryRecord(uuid4(), "Coffee", CategoryLevel.Three, self.food.id)
        self.state = LedgerState().with_categories([self.expense, self.food, self.coffee])

    def give(self, category, amount, per=M):
        self.state = self.state.with_goals([GoalRecord(uuid4(), dec(amount), category_id=category.id, per=per)])

    def line(self, category):
        return goal_line(self.state, CategoryView(self.state), category.id)

    def test_a_category_without_a_goal_has_no_line(self):
        self.assertIsNone(self.line(self.food))

    def test_the_line_has_the_goal_and_its_unit(self):
        self.give(self.food, "70", W)
        line = self.line(self.food)
        self.assertEqual((dec("70"), "a week", None), (line.goal.amount, line.unit, line.held))

    def test_a_goal_that_is_held_down_by_the_goal_above_says_so(self):
        self.give(self.food, "300")
        self.give(self.coffee, "500")
        line = self.line(self.coffee)
        self.assertEqual(dec("500"), line.goal.amount)                 # what was typed stays
        self.assertEqual("Held to $300 a month by Food", line.held)

    def test_a_goal_that_is_lower_than_the_goal_above_is_not_held(self):
        self.give(self.food, "300")
        self.give(self.coffee, "50")
        self.assertIsNone(self.line(self.coffee).held)
        self.assertIsNone(self.line(self.food).held)

    def test_a_goal_of_another_unit_holds_by_the_average_length_of_the_unit_and_says_about(self):
        self.give(self.food, "304.375")
        self.give(self.coffee, "100", W)
        self.assertEqual("Held to about $70 a week by Food ($304.38 a month)", self.line(self.coffee).held)

    def test_a_goal_of_another_unit_that_fits_is_not_held(self):
        self.give(self.food, "304.375")
        self.give(self.coffee, "60", W)
        self.assertIsNone(self.line(self.coffee).held)

    def test_the_note_gives_the_cents_of_the_goal_that_holds(self):
        self.give(self.food, "12.5")
        self.give(self.coffee, "50")
        self.assertEqual("Held to $12.50 a month by Food", self.line(self.coffee).held)

    def test_the_units_offered_run_from_the_shortest_to_the_longest_and_start_on_the_month(self):
        self.assertEqual([W, M, Q, Y], UNITS)
        self.assertIs(M, DEFAULT_UNIT)

    def test_the_note_of_a_whole_figure_has_no_cents(self):
        above = GoalRecord(uuid4(), dec("1200"), category_id=self.food.id, per=Y)
        below = GoalRecord(uuid4(), dec("500"), category_id=self.coffee.id, per=M)
        self.assertEqual("Held to about $100 a month by Food ($1,200 a year)",
                         held_note(below, above, dec("99.9999"), "Food"))
