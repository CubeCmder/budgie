"""What the Budget card says: a row for each budget with its bar, its words and its tone."""
from datetime import date, datetime
from decimal import Decimal
from unittest import TestCase
from uuid import uuid4

from budgie.analysis.aggregate import Period
from budgie.analysis.entries import build_entries
from budgie.analysis.span import Span
from budgie.gui.logic.budget_card import ORDERS, Order, budget_rows, empty_message
from budgie.gui.logic.stat_changes import Tone
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord
from budgie.ledger.records.categorization import Categorization, CategorizationSource
from budgie.ledger.records.goals import GoalRecord, GoalUnit
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.state import LedgerState
from budgie.utils.timeutil import as_utc

MARCH = Span.of(Period.MONTH, date(2026, 3, 15))
MID = date(2026, 3, 16)             # 16 of the 31 days are over
BEFORE = date(2026, 2, 20)          # March has not begun
AFTER = date(2026, 4, 10)           # March is over


def cat(name, level, parent=None):
    return CategoryRecord(uuid4(), name, level, parent.id if parent else None)


class BudgetCase(TestCase):
    """Expense categories with an account of each of two people; goals and spending are added by the tests."""

    def setUp(self):
        self.expense = cat("Expense", CategoryLevel.One)
        self.income = cat("Income", CategoryLevel.One)
        self.food = cat("Food", CategoryLevel.Two, self.expense)
        self.coffee = cat("Coffee", CategoryLevel.Three, self.food)
        self.groceries = cat("Groceries", CategoryLevel.Three, self.food)
        self.fun = cat("Fun", CategoryLevel.Two, self.expense)
        self.housing = cat("Housing", CategoryLevel.Two, self.expense)
        self.pay = cat("Employment", CategoryLevel.Two, self.income)
        self.mine = AccountRecord(uuid4(), "Mine", AccountType.CHECKING)
        self.theirs = AccountRecord(uuid4(), "Theirs", AccountType.CHECKING)
        self.state = (LedgerState().with_accounts([self.mine, self.theirs]).with_categories(
            [self.expense, self.income, self.food, self.coffee, self.groceries, self.fun, self.housing, self.pay]))

    def spend(self, amount, target, day=2, account=None, month=3):
        txn = TransactionRecord(uuid4(), (account or self.mine).id, as_utc(datetime(2026, month, day)), Decimal(-amount), "X")
        self.state = self.state.with_transactions([txn]).with_categorizations(
            {txn.id: Categorization(target.id, CategorizationSource.MANUAL)})

    def goal(self, category, amount, per=GoalUnit.MONTH):
        record = GoalRecord(uuid4(), Decimal(amount), category.id, None, per)
        self.state = self.state.with_goals([record])
        return record

    def rows(self, as_of=MID, order=Order.MOST_USED, mine_only=False, span=MARCH):
        everything = build_entries(self.state)
        viewed = [e for e in everything if e.account.id == self.mine.id] if mine_only else everything
        return budget_rows(self.state, everything, viewed, span, as_of, order)

    def row(self, **kwargs):
        found = self.rows(**kwargs)
        self.assertEqual(1, len(found))
        return found[0]


class TestWhenThereIsNothingToMeasure(BudgetCase):
    def test_no_project_gives_no_rows(self):
        self.assertIsNone(budget_rows(None, [], [], MARCH, MID))

    def test_no_span_gives_no_rows(self):
        self.goal(self.food, 500)
        self.assertIsNone(self.rows(span=None))

    def test_no_goal_is_an_empty_list_not_none(self):
        self.spend(100, self.food)
        self.assertEqual([], self.rows())

    def test_each_case_says_what_to_do(self):
        self.goal(self.food, 500)
        rows = self.rows()
        self.assertEqual("", empty_message(self.state, MARCH, rows))
        self.assertIn("Nothing to measure", empty_message(None, MARCH, None))
        self.assertIn("Nothing to measure", empty_message(self.state, None, None))
        self.state = self.state.without_goals(list(self.state.goals))
        self.assertIn("No expense budget yet", empty_message(self.state, MARCH, self.rows()))


class TestARow(BudgetCase):
    def test_a_budget_that_is_on_track(self):
        self.spend(150, self.food)
        self.goal(self.food, 500)
        row = self.row()
        self.assertEqual("Food", row.name)
        self.assertEqual("$350 left", row.left)
        self.assertEqual("$150 of $500", row.detail)
        self.assertEqual(Tone.GOOD, row.tone)
        self.assertAlmostEqual(0.3, row.used)
        self.assertAlmostEqual(16 / 31, row.pace)

    def test_a_budget_that_the_pace_would_pass_says_where_the_pace_leads(self):
        self.spend(60, self.fun)                                    # 60 in 16 of 31 days is about 116 for the month
        self.goal(self.fun, 100)
        row = self.row()
        self.assertEqual(Tone.WARN, row.tone)
        self.assertEqual("$40 left", row.left)
        self.assertEqual("$60 of $100 · on pace for $116", row.detail)

    def test_a_budget_that_is_passed_says_by_how_much(self):
        self.spend(1100, self.housing)
        self.goal(self.housing, 1000)
        row = self.row()
        self.assertEqual(Tone.BAD, row.tone)
        self.assertEqual("$100 over", row.left)
        self.assertEqual("$1,100 of $1,000", row.detail)
        self.assertAlmostEqual(1.1, row.used)

    def test_spending_exactly_the_budget_is_not_over(self):
        self.spend(500, self.food)
        self.goal(self.food, 500)
        row = self.row(as_of=AFTER)
        self.assertEqual(("$0 left", Tone.GOOD), (row.left, row.tone))

    def test_no_spending_is_all_left(self):
        self.goal(self.food, 500)
        row = self.row()
        self.assertEqual(("$500 left", "$0 of $500", 0.0), (row.left, row.detail, row.used))

    def test_the_goal_is_scaled_to_the_span(self):
        self.spend(100, self.food)
        self.goal(self.food, 100, per=GoalUnit.WEEK)                # March holds 31 / 7 weeks
        self.assertEqual("$100 of $443", self.row().detail)


class TestThePace(BudgetCase):
    def test_there_is_a_marker_only_while_the_span_runs(self):
        self.goal(self.food, 500)
        self.assertIsNone(self.row(as_of=BEFORE).pace)
        self.assertAlmostEqual(16 / 31, self.row(as_of=MID).pace)
        self.assertIsNone(self.row(as_of=AFTER).pace)

    def test_a_pace_is_not_projected_from_the_first_days(self):
        self.spend(400, self.food, day=1)                           # a rent on the first day is no pace
        self.goal(self.food, 500)
        row = self.row(as_of=date(2026, 3, 3))
        self.assertEqual(Tone.GOOD, row.tone)
        self.assertNotIn("on pace", row.detail)

    def test_the_words_about_a_pace_only_come_with_a_warning(self):
        self.spend(10, self.food)
        self.goal(self.food, 500)
        self.assertNotIn("on pace", self.row().detail)


class TestTheHousehold(BudgetCase):
    def test_the_bar_shows_what_the_filters_let_through_and_the_household_beside_it(self):
        self.spend(100, self.food)
        self.spend(150, self.food, account=self.theirs)
        self.goal(self.food, 500)
        row = self.row(mine_only=True)
        self.assertEqual("$100 of $500 · household $250", row.detail)
        self.assertEqual("$400 left", row.left)
        self.assertAlmostEqual(0.2, row.used)
        self.assertAlmostEqual(0.5, row.household)

    def test_with_no_filter_there_is_no_household_note(self):
        self.spend(100, self.food)
        self.spend(150, self.food, account=self.theirs)
        self.goal(self.food, 500)
        row = self.row()
        self.assertNotIn("household", row.detail)
        self.assertEqual(row.used, row.household)


class TestWhichBudgets(BudgetCase):
    def test_a_goal_below_a_budget_is_a_row_inside_it(self):
        self.goal(self.food, 500)
        self.goal(self.coffee, 50)
        food, = self.rows()
        self.assertEqual("Food", food.name)
        self.assertEqual(["Coffee"], [r.name for r in food.children])

    def test_a_subcategory_with_a_goal_of_its_own_is_named_by_its_path(self):
        self.goal(self.coffee, 50)
        self.assertEqual(["Food › Coffee"], [r.name for r in self.rows()])

    def test_income_is_not_a_budget(self):
        self.goal(self.pay, 3000)
        self.assertEqual([], self.rows())


class TestTheTotal(BudgetCase):
    """A budget for all expenses stands apart above the rest, so rows nest one level at most."""

    def test_a_budget_for_all_expenses_comes_first_and_holds_no_rows(self):
        self.goal(self.expense, 2000)
        self.goal(self.food, 500)
        total, food = self.rows()
        self.assertEqual(("All expenses", True, ()), (total.name, total.total, total.children))
        self.assertEqual(("Food", False), (food.name, food.total))

    def test_the_rows_it_holds_nest_one_level_at_most(self):
        self.goal(self.expense, 2000)
        self.goal(self.food, 500)
        self.goal(self.coffee, 50)
        found = self.rows()
        self.assertEqual(["All expenses", "Food"], [r.name for r in found])
        self.assertEqual(["Coffee"], [r.name for r in found[1].children])

    def test_a_level_that_is_skipped_is_named_by_its_path(self):
        self.goal(self.expense, 2000)
        self.goal(self.coffee, 50)                                  # no goal on Food
        self.assertEqual(["All expenses", "Food › Coffee"], [r.name for r in self.rows()])

    def test_it_says_nothing_about_the_rows_it_holds(self):
        self.spend(110, self.coffee)
        self.goal(self.expense, 2000)
        self.goal(self.coffee, 60)
        total, coffee = self.rows()
        self.assertEqual(Tone.BAD, coffee.tone)
        self.assertEqual(("", Tone.NEUTRAL), (total.note, total.note_tone))

    def test_a_row_without_a_total_is_not_marked_as_one(self):
        self.goal(self.food, 500)
        self.assertFalse(self.row().total)


class TestRowsInside(BudgetCase):
    def test_a_row_inside_knows_its_category_and_what_a_click_sends(self):
        self.goal(self.food, 500)
        self.goal(self.coffee, 50)
        food = self.row()
        coffee, = food.children
        self.assertEqual((self.food.id, self.coffee.id), (food.id, coffee.id))
        self.assertEqual(frozenset({("sub", self.coffee.id)}), coffee.keys)
        self.assertEqual((), coffee.children)

    def test_a_row_inside_is_measured_like_a_budget(self):
        self.spend(40, self.coffee)
        self.goal(self.food, 500)
        self.goal(self.coffee, 50)
        coffee, = self.row().children
        self.assertEqual(("$10 left", "$40 of $50"), (coffee.left, coffee.detail.split(" · ")[0]))
        self.assertAlmostEqual(0.8, coffee.used)

    def test_a_goal_that_a_goal_above_holds_lower_says_so(self):
        self.spend(10, self.coffee)
        self.goal(self.food, 300)
        self.goal(self.coffee, 100, per=GoalUnit.WEEK)              # 443 dollars in March, held to 300
        food = self.row()
        coffee, = food.children
        self.assertEqual("$10 of $300 · held by Food", coffee.detail)
        self.assertEqual("$10 of $300", food.detail)

    def test_a_goal_that_nothing_holds_lower_does_not(self):
        self.goal(self.food, 300)
        self.goal(self.coffee, 50)
        coffee, = self.row().children
        self.assertNotIn("held", coffee.detail)

    def test_the_total_can_hold_a_goal_lower(self):
        self.goal(self.expense, 2000)
        self.goal(self.food, 3000)
        food = self.rows()[1]
        self.assertEqual("$0 of $2,000 · held by All expenses", food.detail)

    def test_the_order_is_asked_for_inside_every_budget(self):
        self.goal(self.food, 1000)
        self.goal(self.groceries, 400)
        self.goal(self.coffee, 100)
        self.spend(380, self.groceries)                             # 95%
        self.spend(10, self.coffee)                                 # 10%
        self.assertEqual(["Groceries", "Coffee"], [r.name for r in self.row(order=Order.MOST_USED).children])
        self.assertEqual(["Coffee", "Groceries"], [r.name for r in self.row(order=Order.CATEGORY).children])


class TestWhatIsWrongInside(BudgetCase):
    """A row that is closed says in its figures what is wrong in the rows under it."""

    def setUp(self):
        super().setUp()
        self.goal(self.food, 500)

    def test_nothing_wrong_says_nothing(self):
        self.spend(10, self.coffee)
        self.goal(self.coffee, 50)
        self.assertEqual(("", Tone.NEUTRAL), (self.row().note, self.row().note_tone))

    def test_a_row_that_is_passed_is_named(self):
        self.spend(110, self.coffee)
        self.goal(self.coffee, 60)
        food = self.row()
        self.assertEqual(("Coffee over", Tone.BAD), (food.note, food.note_tone))
        self.assertEqual(Tone.GOOD, food.tone)                      # the row keeps its own colour

    def test_a_row_at_risk_is_named(self):
        self.spend(60, self.coffee)                                 # 60 in 16 of 31 days is about 116 for the month
        self.goal(self.coffee, 100)
        food = self.row()
        self.assertEqual(("Coffee at risk", Tone.WARN), (food.note, food.note_tone))

    def test_a_row_that_is_passed_comes_before_one_that_is_at_risk(self):
        self.spend(60, self.coffee)                                 # at risk, and first by path
        self.goal(self.coffee, 100)
        self.spend(450, self.groceries)
        self.goal(self.groceries, 400)                              # over
        food = self.row(order=Order.CATEGORY)                       # by use, the one that is over comes first anyway
        self.assertEqual(("Groceries over +1", Tone.BAD), (food.note, food.note_tone))

    def test_more_than_one_are_counted_and_the_first_by_the_order_is_named(self):
        self.spend(110, self.coffee)
        self.goal(self.coffee, 60)
        self.spend(150, self.groceries)
        self.goal(self.groceries, 100)
        self.assertEqual("Coffee over +1", self.row().note)

    def test_a_budget_with_no_rows_inside_has_no_note(self):
        self.spend(600, self.food)
        self.assertEqual("", self.row().note)
        self.assertEqual(Tone.BAD, self.row().tone)

class TestWhatAClickShows(BudgetCase):
    def test_the_filter_keys_follow_the_level_of_the_category(self):
        self.goal(self.expense, 2000)
        self.assertEqual({frozenset({("type", "Expense")})}, {r.keys for r in self.rows()})
        self.setUp()
        self.goal(self.food, 500)
        self.assertEqual({frozenset({("cat", self.food.id)})}, {r.keys for r in self.rows()})
        self.setUp()
        self.goal(self.coffee, 50)
        self.assertEqual({frozenset({("sub", self.coffee.id)})}, {r.keys for r in self.rows()})


class TestTheOrder(BudgetCase):
    def setUp(self):
        super().setUp()
        self.spend(100, self.food)                                  # 20% of 500
        self.spend(90, self.fun)                                    # 90% of 100
        self.spend(1100, self.housing)                              # 110% of 1000
        self.goal(self.food, 500)
        self.goal(self.fun, 100)
        self.goal(self.housing, 1000)

    def test_the_most_used_come_first_and_the_passed_ones_lead(self):
        self.assertEqual(["Housing", "Fun", "Food"], [r.name for r in self.rows(order=Order.MOST_USED)])

    def test_by_category_follows_the_path(self):
        self.assertEqual(["Food", "Fun", "Housing"], [r.name for r in self.rows(order=Order.CATEGORY)])

    def test_the_most_used_is_the_default(self):
        everything = build_entries(self.state)
        found = budget_rows(self.state, everything, everything, MARCH, MID)           # no order given
        self.assertEqual(["Housing", "Fun", "Food"], [r.name for r in found])

    def test_a_tie_keeps_the_order_of_the_path(self):
        BudgetCase.setUp(self)                                      # a ledger without the goals above
        self.spend(25, self.fun)
        self.spend(50, self.food)
        self.goal(self.fun, 50)                                     # both half used
        self.goal(self.food, 100)
        self.assertEqual(["Food", "Fun"], [r.name for r in self.rows()])

    def test_the_menu_offers_both_orders_with_words(self):
        self.assertEqual([(Order.MOST_USED, "Most used first"), (Order.CATEGORY, "By category")], list(ORDERS))


class TestAFreeRange(BudgetCase):
    FREE = Span(date(2026, 3, 1), date(2026, 3, 12))

    def test_no_budget_is_followed_over_a_range_that_is_not_a_calendar_period(self):
        self.goal(self.food, 500)
        self.assertEqual([], self.rows(span=self.FREE))

    def test_the_card_says_which_ranges_it_follows(self):
        self.goal(self.food, 500)
        message = empty_message(self.state, self.FREE, self.rows(span=self.FREE))
        self.assertIn("a week, a month, a quarter or a year", message)
        self.assertNotIn("No expense budget", message)


class TestABudgetOfALongerUnit(BudgetCase):
    YEAR = Span.of(Period.YEAR, date(2026, 1, 1))

    def setUp(self):
        super().setUp()
        self.spend(100, self.food, month=1)
        self.spend(200, self.food)
        self.goal(self.food, 1200, per=GoalUnit.YEAR)

    def test_it_says_the_year_so_far(self):
        row = self.row()
        self.assertEqual(("$900 left", "$300 of $1,200 \u00b7 2026 so far"), (row.left, row.detail))
        self.assertAlmostEqual(0.25, row.used)
        self.assertAlmostEqual(75 / 365, row.pace)               # where the year stands, not where March stands

    def test_looked_at_from_a_past_month_it_counts_to_the_end_of_that_month(self):
        february = Span.of(Period.MONTH, date(2026, 2, 1))
        row = self.row(span=february, as_of=date(2026, 11, 9))
        self.assertEqual("$100 of $1,200 \u00b7 2026 to Feb 28", row.detail)
        self.assertAlmostEqual(59 / 365, row.pace)

    def test_once_the_year_is_over_it_is_just_the_year_and_has_no_marker(self):
        december = Span.of(Period.MONTH, date(2026, 12, 1))
        row = self.row(span=december, as_of=date(2027, 2, 1))
        self.assertEqual("$300 of $1,200 \u00b7 2026", row.detail)
        self.assertIsNone(row.pace)

    def test_a_year_looked_at_is_the_goal_itself(self):
        self.assertEqual("$300 of $1,200", self.row(span=self.YEAR, as_of=date(2026, 6, 30)).detail)

    def test_one_payment_does_not_put_a_yearly_budget_at_risk(self):
        self.spend(800, self.food, day=12)                      # 1100 by June, which the pace would double
        row = self.row(span=self.YEAR, as_of=date(2026, 6, 30))
        self.assertEqual(Tone.GOOD, row.tone)
        self.assertNotIn("on pace", row.detail)

    def test_a_yearly_budget_that_is_passed_is_over(self):
        self.spend(1000, self.food, day=12)
        row = self.row()
        self.assertEqual((Tone.BAD, "$100 over"), (row.tone, row.left))

    def test_a_quarterly_budget_is_followed_over_the_quarter(self):
        self.state = self.state.without_goals(list(self.state.goals))
        self.goal(self.food, 300, per=GoalUnit.QUARTER)
        january = Span.of(Period.MONTH, date(2026, 1, 1))
        row = self.row(span=january, as_of=date(2026, 1, 20))
        self.assertEqual("$100 of $300 \u00b7 Q1 2026 so far", row.detail)

    def test_the_second_quarter_is_named_as_such(self):
        self.state = self.state.without_goals(list(self.state.goals))
        self.goal(self.food, 300, per=GoalUnit.QUARTER)
        row = self.row(span=Span.of(Period.MONTH, date(2026, 5, 1)), as_of=date(2026, 5, 20))
        self.assertEqual("$0 of $300 \u00b7 Q2 2026 so far", row.detail)

    def test_a_week_into_april_follows_a_monthly_budget_over_april(self):
        self.state = self.state.without_goals(list(self.state.goals))
        self.spend(40, self.food, day=2, month=4)
        self.goal(self.food, 200, per=GoalUnit.MONTH)
        week = Span.of(Period.WEEK, date(2026, 4, 1))              # 30 March to 5 April
        row = self.row(span=week, as_of=date(2026, 4, 3))
        self.assertEqual("$40 of $200 \u00b7 April 2026 so far", row.detail)

    def test_a_shorter_budget_inside_it_is_scaled_to_the_month_and_held_by_it(self):
        self.goal(self.groceries, 100, per=GoalUnit.WEEK)          # 4.4 weeks of March is 443, the year lets 102 through
        food, = self.rows()
        groceries, = food.children
        self.assertEqual(("Groceries", "$0 of $102 \u00b7 held by Food"), (groceries.name, groceries.detail))
