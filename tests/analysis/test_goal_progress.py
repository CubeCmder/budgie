"""How much of a goal is used up over a span, for the household and for what the filters let through."""
from datetime import date, datetime
from decimal import Decimal
from unittest import TestCase
from uuid import uuid4

from budgie.analysis.aggregate import Period
from budgie.analysis.entries import build_entries
from budgie.analysis.goal_progress import (
    GoalKind, MIN_ELAPSED, Standing, goal_progress, goals_progress, kind_of,
)
from budgie.analysis.span import Span
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord, CategoryType
from budgie.ledger.records.categorization import Categorization, CategorizationSource
from budgie.ledger.records.goals import GoalRecord, GoalUnit
from budgie.ledger.records.groups import GroupRecord, MembershipRecord
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.state import LedgerState
from budgie.utils.timeutil import as_utc

M, Q, Y = GoalUnit.MONTH, GoalUnit.QUARTER, GoalUnit.YEAR
MARCH = Span.of(Period.MONTH, date(2026, 3, 15))
LATE = date(2026, 4, 10)               # March is over
MID = date(2026, 3, 16)                # 16 of the 31 days of March are over


def dec(text):
    return Decimal(text)


def cat(name, level, parent=None):
    return CategoryRecord(uuid4(), name, level, parent.id if parent else None)


class World(TestCase):
    """Two accounts (``mine`` and ``theirs``), a category tree of each type and a group; goals and lines are added."""

    def setUp(self):
        self.expense, self.income, self.savings, self.transfer = (
            cat(n, CategoryLevel.One) for n in ("Expense", "Income", "Savings", "Transfer"))
        self.food = cat("Food", CategoryLevel.Two, self.expense)
        self.groceries = cat("Groceries", CategoryLevel.Three, self.food)
        self.coffee = cat("Coffee", CategoryLevel.Three, self.food)
        self.fun = cat("Fun", CategoryLevel.Two, self.expense)
        self.pay = cat("Employment", CategoryLevel.Two, self.income)
        self.tfsa = cat("TFSA", CategoryLevel.Two, self.savings)
        self.moves = cat("Between accounts", CategoryLevel.Two, self.transfer)
        self.trip = GroupRecord(uuid4(), "Trip")
        self.mine = AccountRecord(uuid4(), "Mine", AccountType.CHECKING)
        self.theirs = AccountRecord(uuid4(), "Theirs", AccountType.CHECKING)
        self.state = (LedgerState().with_accounts([self.mine, self.theirs]).with_groups([self.trip])
                      .with_categories([self.expense, self.income, self.savings, self.transfer, self.food, self.groceries,
                                        self.coffee, self.fun, self.pay, self.tfsa, self.moves]))

    def add(self, amount, month, day, target=None, account=None, group=None):
        """Add a transaction to the ledger; it is filed under ``target`` and in ``group`` when given."""
        txn = TransactionRecord(uuid4(), (account or self.mine).id, as_utc(datetime(2026, month, day)), dec(amount), "X")
        self.state = self.state.with_transactions([txn])
        if target is not None:
            self.state = self.state.with_categorizations({txn.id: Categorization(target.id, CategorizationSource.MANUAL)})
        if group is not None:
            self.state = self.state.with_memberships([MembershipRecord(group.id, txn.id)])
        return txn

    def goal(self, category=None, amount="500", per=M, group=None):
        record = GoalRecord(uuid4(), dec(amount), category.id if category else None, group.id if group else None, per)
        self.state = self.state.with_goals([record])
        return record

    def progress(self, goal, as_of=LATE, span=MARCH, mine_only=False):
        everything = build_entries(self.state)
        viewed = [e for e in everything if e.account.id == self.mine.id] if mine_only else everything
        return goal_progress(self.state, goal, everything, viewed, span, as_of)


class TestKind(TestCase):
    def test_an_expense_is_capped_and_income_and_savings_are_targets(self):
        self.assertEqual(kind_of(CategoryType.Expense), GoalKind.CAP)
        self.assertEqual(kind_of(CategoryType.Income), GoalKind.TARGET)
        self.assertEqual(kind_of(CategoryType.Savings), GoalKind.TARGET)

    def test_a_transfer_or_an_unknown_type_takes_no_goal(self):
        self.assertIsNone(kind_of(CategoryType.Transfer))
        self.assertIsNone(kind_of(None))


class TestWhatCounts(World):
    def test_a_goal_counts_what_is_filed_under_its_category_and_below(self):
        self.add(-100, 3, 2, self.food)
        self.add(-30, 3, 3, self.groceries)
        self.add(-20, 3, 4, self.coffee)
        self.add(-70, 3, 5, self.fun)                       # a sibling of Food
        p = self.progress(self.goal(self.food))
        self.assertEqual((p.viewed, p.household), (dec(150), dec(150)))

    def test_a_goal_on_a_subcategory_leaves_its_sibling_out(self):
        self.add(-30, 3, 3, self.groceries)
        self.add(-20, 3, 4, self.coffee)
        self.assertEqual(self.progress(self.goal(self.coffee)).household, dec(20))

    def test_only_the_days_of_the_span_count(self):
        self.add(-100, 2, 28, self.food)
        self.add(-40, 3, 1, self.food)
        self.add(-60, 3, 31, self.food)
        self.add(-500, 4, 1, self.food)
        self.assertEqual(self.progress(self.goal(self.food)).household, dec(100))

    def test_a_refund_lowers_what_is_spent(self):
        self.add(-100, 3, 2, self.food)
        self.add(25, 3, 3, self.food)
        self.assertEqual(self.progress(self.goal(self.food)).household, dec(75))

    def test_a_goal_on_all_expenses_counts_every_expense_even_one_not_filed(self):
        self.add(-100, 3, 2, self.food)
        self.add(-50, 3, 3)                                 # not filed, an expense by its sign
        self.add(-10, 3, 4, self.tfsa)                      # savings are not expenses
        self.add(900, 3, 5, self.pay)
        p = self.progress(self.goal(self.expense))
        self.assertEqual(p.household, dec(150))

    def test_an_income_goal_is_a_target_that_counts_the_money_in(self):
        self.add(900, 3, 5, self.pay)
        self.add(-40, 3, 6, self.food)
        p = self.progress(self.goal(self.pay, "2000"))
        self.assertEqual((p.kind, p.household), (GoalKind.TARGET, dec(900)))

    def test_a_savings_goal_counts_the_money_that_moved_either_way(self):
        self.add(-200, 3, 5, self.tfsa)
        self.add(75, 3, 6, self.tfsa)
        self.assertEqual(self.progress(self.goal(self.tfsa, "1000")).household, dec(275))

    def test_a_transfer_takes_no_progress(self):
        self.add(-200, 3, 5, self.moves)
        self.assertIsNone(self.progress(self.goal(self.moves)))
        self.assertIsNone(self.progress(self.goal(self.transfer)))


class TestTheFilters(World):
    def setUp(self):
        super().setUp()
        self.add(-120, 3, 2, self.food)
        self.add(-60, 3, 3, self.food)
        self.add(-230, 3, 4, self.food, account=self.theirs)
        self.goal_ = self.goal(self.food)

    def test_the_viewed_figure_is_what_the_filter_lets_through_and_the_household_all_of_it(self):
        p = self.progress(self.goal_, mine_only=True)
        self.assertEqual((p.viewed, p.household), (dec(180), dec(410)))

    def test_with_no_filter_the_two_figures_are_the_same(self):
        p = self.progress(self.goal_)
        self.assertEqual(p.viewed, p.household)

    def test_the_allowance_is_the_households_whoever_is_viewed(self):
        self.assertEqual(self.progress(self.goal_, mine_only=True).allowance, dec(500))

    def test_the_standing_is_judged_on_the_viewed_figure(self):
        self.add(-200, 3, 6, self.food, account=self.theirs)         # the household is now over 500
        everyone = self.progress(self.goal_)
        alone = self.progress(self.goal_, mine_only=True)
        self.assertEqual((everyone.household, everyone.standing), (dec(610), Standing.OVER))
        self.assertEqual((alone.household, alone.standing), (dec(610), Standing.ON_TRACK))

    def test_an_entry_the_household_does_not_have_cannot_add_to_the_viewed_figure(self):
        everything = build_entries(self.state)
        mine = [e for e in everything if e.account.id == self.mine.id]
        p = goal_progress(self.state, self.goal_, mine, everything, MARCH, LATE)
        self.assertEqual((p.viewed, p.household), (dec(180), dec(180)))


class TestTheAllowance(World):
    def test_a_whole_unit_gets_the_amount(self):
        self.assertEqual(self.progress(self.goal(self.food, "500")).allowance, dec(500))

    def test_a_quarter_holds_three_months_of_a_monthly_goal(self):
        first_quarter = Span.of(Period.QUARTER, date(2026, 2, 1))
        self.assertEqual(self.progress(self.goal(self.food, "500"), span=first_quarter).allowance, dec(1500))

    def test_a_goal_per_quarter_is_the_amount_for_a_quarter(self):
        first_quarter = Span.of(Period.QUARTER, date(2026, 2, 1))
        self.assertEqual(self.progress(self.goal(self.food, "900", per=Q), span=first_quarter).allowance, dec(900))

    def test_part_of_a_month_gets_its_share_of_the_days(self):
        twelve = Span(date(2026, 3, 1), date(2026, 3, 12))
        self.assertAlmostEqual(self.progress(self.goal(self.food, "310"), span=twelve).allowance,
                               dec(310) * 12 / dec(31), places=10)

    def test_a_goal_above_in_the_tree_lowers_it_and_is_named(self):
        parent = self.goal(self.food, "300")
        child = self.goal(self.groceries, "500")
        p = self.progress(child)
        self.assertEqual((p.allowance, p.capped_by), (dec(300), parent))
        self.assertIsNone(self.progress(parent).capped_by)

    def test_the_lowered_amount_is_scaled_to_the_span_too(self):
        self.goal(self.food, "300")
        quarter = Span.of(Period.QUARTER, date(2026, 2, 1))
        self.assertEqual(self.progress(self.goal(self.groceries, "500"), span=quarter).allowance, dec(900))


class TestTheStanding(World):
    def spend(self, amount, day=2):
        self.add(-amount, 3, day, self.food)

    def test_a_cap_that_is_passed_is_over_even_early(self):
        self.spend(501)
        self.assertEqual(self.progress(self.goal(self.food), as_of=date(2026, 3, 2)).standing, Standing.OVER)

    def test_spending_exactly_the_cap_is_not_over(self):
        self.spend(500)
        self.assertEqual(self.progress(self.goal(self.food), as_of=LATE).standing, Standing.ON_TRACK)

    def test_a_cap_is_at_risk_when_the_pace_would_pass_it(self):
        self.spend(400)                                   # 400 in 16 of 31 days is about 775
        self.assertEqual(self.progress(self.goal(self.food), as_of=MID).standing, Standing.AT_RISK)

    def test_a_cap_is_on_track_when_the_pace_stays_under_it(self):
        self.spend(200)                                   # 200 in 16 of 31 days is about 388
        self.assertEqual(self.progress(self.goal(self.food), as_of=MID).standing, Standing.ON_TRACK)

    def test_the_first_days_are_not_projected(self):
        self.spend(400)
        p = self.progress(self.goal(self.food), as_of=date(2026, 3, 5))        # 5 of 31 days: under the minimum
        self.assertLess(p.elapsed, MIN_ELAPSED)
        self.assertEqual(p.standing, Standing.ON_TRACK)

    def test_a_projection_starts_at_the_minimum_share_of_the_span(self):
        four_days = Span(date(2026, 3, 1), date(2026, 3, 4))
        self.spend(20, day=1)                             # allowance 500 * 4/31 = 64.5; 20 in one of four days is 80
        p = self.progress(self.goal(self.food), as_of=date(2026, 3, 1), span=four_days)
        self.assertEqual(p.elapsed, MIN_ELAPSED)
        self.assertEqual(p.standing, Standing.AT_RISK)

    def test_a_cap_that_would_be_used_up_exactly_is_not_at_risk(self):
        february = Span.of(Period.MONTH, date(2026, 2, 1))
        self.add(-250, 2, 3, self.food)                   # 250 in 14 of 28 days is exactly 500
        p = self.progress(self.goal(self.food, "500"), as_of=date(2026, 2, 14), span=february)
        self.assertEqual((p.elapsed, p.standing), (dec("0.5"), Standing.ON_TRACK))

    def test_a_target_that_would_be_met_exactly_is_not_at_risk(self):
        february = Span.of(Period.MONTH, date(2026, 2, 1))
        self.add(1000, 2, 3, self.pay)                    # 1000 in 14 of 28 days is exactly 2000
        p = self.progress(self.goal(self.pay, "2000"), as_of=date(2026, 2, 14), span=february)
        self.assertEqual(p.standing, Standing.ON_TRACK)

    def test_a_cap_that_was_kept_is_on_track_when_the_span_is_over(self):
        self.spend(400)
        self.assertEqual(self.progress(self.goal(self.food), as_of=LATE).standing, Standing.ON_TRACK)

    def test_a_target_that_is_met_is_reached_even_early(self):
        self.add(2000, 3, 2, self.pay)
        p = self.progress(self.goal(self.pay, "2000"), as_of=date(2026, 3, 2))
        self.assertEqual(p.standing, Standing.REACHED)

    def test_a_target_that_is_not_met_when_the_span_is_over_is_missed(self):
        self.add(1999, 3, 2, self.pay)
        self.assertEqual(self.progress(self.goal(self.pay, "2000"), as_of=LATE).standing, Standing.MISSED)

    def test_a_target_is_at_risk_when_the_pace_would_fall_short(self):
        self.add(500, 3, 2, self.pay)                     # 500 in 16 of 31 days is about 969 of 2000
        self.assertEqual(self.progress(self.goal(self.pay, "2000"), as_of=MID).standing, Standing.AT_RISK)

    def test_a_target_is_on_track_when_the_pace_reaches_it(self):
        self.add(1200, 3, 2, self.pay)                    # 1200 in 16 of 31 days is about 2325
        self.assertEqual(self.progress(self.goal(self.pay, "2000"), as_of=MID).standing, Standing.ON_TRACK)

    def test_a_span_that_has_not_begun_has_nothing_over_and_nothing_at_risk(self):
        p = self.progress(self.goal(self.pay, "2000"), as_of=date(2026, 2, 1))
        self.assertEqual((p.elapsed, p.viewed, p.standing), (dec(0), dec(0), Standing.ON_TRACK))

    def test_the_marker_of_the_pace_sits_at_the_share_of_the_allowance_that_is_over(self):
        p = self.progress(self.goal(self.food, "310"), as_of=date(2026, 3, 11))        # 11 of 31 days
        self.assertAlmostEqual(p.pace, dec(310) * 11 / dec(31), places=10)
        self.assertEqual((p.remaining, p.used), (dec(310), dec(0)))

    def test_remaining_goes_below_zero_once_a_cap_is_passed(self):
        self.spend(620)
        p = self.progress(self.goal(self.food, "500"))
        self.assertEqual((p.remaining, p.used), (dec(-120), dec("1.24")))


class TestGroupGoals(World):
    def setUp(self):
        super().setUp()
        self.add(-100, 1, 10, self.food, group=self.trip)
        self.add(-300, 3, 10, self.fun, group=self.trip)
        self.add(-40, 3, 11, self.fun)                                       # not in the group
        self.add(500, 3, 12, self.pay, group=self.trip)                      # money in is not cost

    def test_a_total_counts_every_date_of_the_expenses_of_the_group(self):
        p = self.progress(self.goal(group=self.trip, amount="350", per=None))
        self.assertEqual((p.viewed, p.allowance, p.kind), (dec(400), dec(350), GoalKind.CAP))
        self.assertEqual((p.span, p.elapsed, p.pace, p.standing), (None, None, None, Standing.OVER))

    def test_a_total_that_is_kept_is_on_track(self):
        self.assertEqual(self.progress(self.goal(group=self.trip, amount="400", per=None)).standing, Standing.ON_TRACK)

    def test_a_goal_per_unit_on_a_group_counts_only_the_span(self):
        p = self.progress(self.goal(group=self.trip, amount="350", per=M))
        self.assertEqual((p.viewed, p.span, p.standing), (dec(300), MARCH, Standing.ON_TRACK))


class TestAllGoals(World):
    def test_every_goal_that_takes_progress_is_listed_categories_first(self):
        trip = self.goal(group=self.trip, amount="900", per=None)
        fun = self.goal(self.fun, "50")
        food_year = self.goal(self.food, "6000", per=Y)
        food = self.goal(self.food, "500")
        self.goal(self.moves, "10")                                          # a transfer: no progress
        everything = build_entries(self.state)
        found = goals_progress(self.state, everything, everything, MARCH, LATE)
        self.assertEqual([p.goal for p in found], [food, food_year, fun, trip])

    def test_goals_of_one_category_go_from_the_shortest_unit_to_the_longest(self):
        goals = {unit: self.goal(self.food, "100", per=unit)
                 for unit in (GoalUnit.YEAR, GoalUnit.WEEK, GoalUnit.QUARTER, GoalUnit.MONTH)}
        everything = build_entries(self.state)
        found = goals_progress(self.state, everything, everything, MARCH, LATE)
        self.assertEqual([p.goal.per for p in found],
                         [GoalUnit.WEEK, GoalUnit.MONTH, GoalUnit.QUARTER, GoalUnit.YEAR])
        self.assertEqual({p.goal for p in found}, set(goals.values()))

    def test_there_are_none_without_goals(self):
        self.assertEqual(goals_progress(self.state, [], [], MARCH, LATE), [])
