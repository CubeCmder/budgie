"""What the Budget card says: a row for each budget with its bar, its words and its tone."""
from datetime import date, datetime
from decimal import Decimal
from unittest import TestCase
from uuid import uuid4

from budgie.analysis.aggregate import Period
from budgie.analysis.entries import build_entries
from budgie.analysis.span import Span
from budgie.gui.logic.budget_card import ORDERS, Order, budget_rows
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
        self.fun = cat("Fun", CategoryLevel.Two, self.expense)
        self.housing = cat("Housing", CategoryLevel.Two, self.expense)
        self.pay = cat("Employment", CategoryLevel.Two, self.income)
        self.mine = AccountRecord(uuid4(), "Mine", AccountType.CHECKING)
        self.theirs = AccountRecord(uuid4(), "Theirs", AccountType.CHECKING)
        self.state = (LedgerState().with_accounts([self.mine, self.theirs]).with_categories(
            [self.expense, self.income, self.food, self.coffee, self.fun, self.housing, self.pay]))

    def spend(self, amount, target, day=2, account=None):
        txn = TransactionRecord(uuid4(), (account or self.mine).id, as_utc(datetime(2026, 3, day)), Decimal(-amount), "X")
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
    def test_a_goal_below_a_budget_is_part_of_it(self):
        self.goal(self.food, 500)
        self.goal(self.coffee, 50)
        self.assertEqual(["Food"], [r.name for r in self.rows()])

    def test_a_subcategory_with_a_goal_of_its_own_is_named_by_its_path(self):
        self.goal(self.coffee, 50)
        self.assertEqual(["Food › Coffee"], [r.name for r in self.rows()])

    def test_a_budget_for_all_expenses_is_named_so(self):
        self.goal(self.expense, 2000)
        self.goal(self.food, 500)
        self.assertEqual(["All expenses"], [r.name for r in self.rows()])

    def test_income_is_not_a_budget(self):
        self.goal(self.pay, 3000)
        self.assertEqual([], self.rows())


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
