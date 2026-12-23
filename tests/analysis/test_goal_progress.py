"""How much of a goal is used up over a span, for the household and for what the filters let through."""
from datetime import date, datetime
from decimal import Decimal
from unittest import TestCase
from uuid import uuid4

from budgie.analysis.aggregate import Period
from budgie.analysis.entries import build_entries
from budgie.analysis.goal_progress import (
    GoalKind, MIN_ELAPSED, Standing, allowance, budget_tree, goal_periods, goal_progress, goal_window, goals_progress,
    kind_of, typical_cap, unfollowed,
)
from budgie.analysis.span import Span
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord, CategoryType
from budgie.ledger.records.categorization import Categorization, CategorizationSource
from budgie.ledger.records.goals import CategoryGoalRecord, GoalUnit, GroupGoalRecord
from budgie.ledger.records.groups import GroupRecord, MembershipRecord
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.state import LedgerState
from budgie.utils.timeutil import as_utc

W, M, Q, Y = GoalUnit.WEEK, GoalUnit.MONTH, GoalUnit.QUARTER, GoalUnit.YEAR
FEBRUARY = Span.of(Period.MONTH, date(2026, 2, 10))            # 28 days, exactly 4 weeks
MARCH = Span.of(Period.MONTH, date(2026, 3, 15))
LATE = date(2026, 4, 10)               # March is over
MID = date(2026, 3, 16)                # 16 of the 31 days of March are over


def dec(text):
    return Decimal(text)


def cat(name, level, parent=None):
    return CategoryRecord(uuid4(), name, parent.id if parent else None)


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
        self.state = (LedgerState().with_(self.mine, self.theirs).with_(self.trip)
                      .with_(self.expense, self.income, self.savings, self.transfer, self.food, self.groceries,
                                        self.coffee, self.fun, self.pay, self.tfsa, self.moves))

    def add(self, amount, month, day, target=None, account=None, group=None):
        """Add a transaction to the ledger; it is filed under ``target`` and in ``group`` when given."""
        txn = TransactionRecord(uuid4(), (account or self.mine).id, as_utc(datetime(2026, month, day)), dec(amount), "X")
        self.state = self.state.with_(txn)
        if target is not None:
            self.state = self.state.with_(Categorization(target.id, CategorizationSource.MANUAL).for_transaction(txn.id))
        if group is not None:
            self.state = self.state.with_(MembershipRecord(group.id, txn.id))
        return txn

    def goal(self, category=None, amount="500", per=M, group=None):
        record = (CategoryGoalRecord(category.id, dec(amount), per) if category else GroupGoalRecord(group.id, dec(amount), per))
        self.state = self.state.with_(record)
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


class TestTheHierarchyAcrossUnits(World):
    """Goals of different units meet in dollars for the span looked at."""

    def test_a_weekly_goal_is_held_by_a_monthly_one_when_the_month_has_more_weeks(self):
        parent = self.goal(self.food, "300")
        child = self.goal(self.groceries, "70", per=W)
        march = allowance(self.state, child, MARCH)                # 31 days: 310 for the child
        self.assertEqual((march.amount, march.capped_by), (dec(300), parent))

    def test_the_same_weekly_goal_is_not_held_in_a_month_of_four_weeks(self):
        self.goal(self.food, "300")
        child = self.goal(self.groceries, "70", per=W)
        february = allowance(self.state, child, FEBRUARY)          # 28 days: 280 for the child
        self.assertEqual((february.amount, february.capped_by), (dec(280), None))

    def test_a_monthly_goal_is_held_by_a_yearly_one_in_dollars_for_the_span(self):
        parent = self.goal(self.food, "3000", per=Y)
        child = self.goal(self.groceries, "400")
        found = allowance(self.state, child, MARCH)
        self.assertAlmostEqual(found.amount, dec(3000) * 31 / dec(365), places=8)
        self.assertEqual(found.capped_by, parent)

    def test_a_yearly_goal_under_a_monthly_one_is_held_to_the_months_of_the_span(self):
        self.goal(self.food, "100")
        child = self.goal(self.groceries, "5000", per=Y)
        year = Span.of(Period.YEAR, date(2026, 6, 1))
        self.assertEqual(allowance(self.state, child, year).amount, dec(1200))

    def test_the_progress_of_the_child_is_judged_against_the_dollars_that_apply(self):
        parent = self.goal(self.food, "300")
        child = self.goal(self.groceries, "70", per=W)
        self.add(-290, 3, 5, self.groceries)
        p = self.progress(child)
        self.assertEqual((p.allowance, p.capped_by, p.standing), (dec(300), parent, Standing.ON_TRACK))
        self.add(-20, 3, 6, self.groceries)
        self.assertEqual(self.progress(child).standing, Standing.OVER)

    def test_the_goal_above_is_the_tightest_in_dollars_whatever_its_unit(self):
        top = self.goal(self.expense, "1000", per=Y)                # about 85 for March
        near = self.goal(self.food, "300")
        child = self.goal(self.groceries, "900")
        self.assertEqual(allowance(self.state, child, MARCH).capped_by, top)
        self.state = self.state.with_(CategoryGoalRecord(top.category_id, dec("10000"), Y))
        self.assertEqual(allowance(self.state, child, MARCH).capped_by, near)         # about 850 for March

    def test_a_goal_with_no_unit_takes_no_span(self):
        goal = self.goal(group=self.trip, amount="350", per=None)
        self.assertEqual(allowance(self.state, goal, MARCH).amount, dec(350))
        self.assertEqual(allowance(self.state, goal, Span.of(Period.YEAR, date(2026, 6, 1))).amount, dec(350))


class TestTheTypicalCap(World):
    """Where no span is looked at, units meet by their average length."""

    def test_nothing_above_holds_nothing(self):
        self.assertIsNone(typical_cap(self.state, self.goal(self.food)))

    def test_a_goal_of_the_same_unit_is_held_to_the_amount_above(self):
        parent = self.goal(self.food, "300")
        self.assertEqual(typical_cap(self.state, self.goal(self.groceries, "500")), (parent, dec(300)))

    def test_a_lower_goal_is_not_held(self):
        self.goal(self.food, "300")
        self.assertIsNone(typical_cap(self.state, self.goal(self.groceries, "100")))

    def test_a_monthly_goal_above_a_weekly_one_is_seen_in_weeks(self):
        parent = self.goal(self.food, "304.375")
        found = typical_cap(self.state, self.goal(self.groceries, "100", per=W))
        self.assertEqual(found, (parent, dec(70)))                 # 304.375 over 30.4375 days is 10 a day

    def test_a_weekly_goal_that_fits_in_the_month_is_not_held(self):
        self.goal(self.food, "304.375")
        self.assertIsNone(typical_cap(self.state, self.goal(self.groceries, "60", per=W)))

    def test_a_yearly_goal_above_a_monthly_one_is_seen_in_months(self):
        parent = self.goal(self.food, "3652.5", per=Y)
        found = typical_cap(self.state, self.goal(self.groceries, "500"))
        self.assertEqual(found, (parent, dec(304.375)))

    def test_the_goal_that_lets_least_through_is_the_one_named(self):
        self.goal(self.expense, "1000")
        near = self.goal(self.food, "400", per=Q)                  # about 133 a month
        child = self.goal(self.groceries, "900")
        self.assertEqual(typical_cap(self.state, child)[0], near)

    def test_a_goal_on_a_group_is_never_held_by_a_category_goal(self):
        """A group goal has nothing above it, whatever the categories hold: not for a span, not for the average unit."""
        self.goal(self.expense, "10")
        self.goal(self.food, "10")
        for per in (None, M, Y):
            with self.subTest(per=per):
                held = allowance(self.state, self.goal(group=self.trip, amount="350", per=per), MARCH)
                self.assertIsNone(held.capped_by)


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
        food_year = self.goal(self.groceries, "6000", per=Y)
        food = self.goal(self.food, "500")
        self.goal(self.moves, "10")                                          # a transfer: no progress
        everything = build_entries(self.state)
        found = goals_progress(self.state, everything, everything, MARCH, LATE)
        self.assertEqual([p.goal for p in found], [food, food_year, fun, trip])

    def test_the_goals_of_a_group_go_from_the_total_to_the_longest_unit(self):
        goals = {unit: self.goal(group=self.trip, amount="100", per=unit)
                 for unit in (GoalUnit.YEAR, None, GoalUnit.WEEK, GoalUnit.QUARTER, GoalUnit.MONTH)}
        everything = build_entries(self.state)
        found = goals_progress(self.state, everything, everything, MARCH, LATE)
        self.assertEqual([p.goal.per for p in found],
                         [None, GoalUnit.WEEK, GoalUnit.MONTH, GoalUnit.QUARTER, GoalUnit.YEAR])
        self.assertEqual({p.goal for p in found}, set(goals.values()))

    def test_the_goals_of_two_groups_go_by_the_name_of_the_group_after_those_of_the_categories(self):
        ahead = GroupRecord(uuid4(), "Ahead")
        self.state = self.state.with_(ahead)
        trip = self.goal(group=self.trip, amount="100", per=M)
        first = self.goal(group=ahead, amount="100", per=M)
        food = self.goal(self.food, "500")
        everything = build_entries(self.state)
        found = goals_progress(self.state, everything, everything, MARCH, LATE)
        self.assertEqual([p.goal for p in found], [food, first, trip])

    def test_there_are_none_without_goals(self):
        self.assertEqual(goals_progress(self.state, [], [], MARCH, LATE), [])


class TestTheBudget(World):
    def tree(self, mine_only=False):
        everything = build_entries(self.state)
        viewed = [e for e in everything if e.account.id == self.mine.id] if mine_only else everything
        return budget_tree(self.state, everything, viewed, MARCH, LATE)

    def shape(self, nodes=None):
        """The goals of the tree as nested lists: ``[goal, [children...]]``."""
        nodes = self.tree() if nodes is None else nodes
        return [[n.progress.goal, self.shape(n.children)] if n.children else n.progress.goal for n in nodes]

    def test_a_goal_that_no_goal_above_holds_down_starts_a_tree(self):
        fun = self.goal(self.fun, "50")
        food = self.goal(self.food, "500")
        self.assertEqual([food, fun], self.shape())

    def test_the_goals_below_a_budget_are_inside_it_whatever_their_unit(self):
        food = self.goal(self.food, "500")
        groceries = self.goal(self.groceries, "100", per=W)
        coffee = self.goal(self.coffee, "30")
        self.assertEqual([[food, [coffee, groceries]]], self.shape())            # by path: Coffee before Groceries

    def test_a_budget_for_all_expenses_holds_every_other_goal(self):
        everything = self.goal(self.expense, "2000")
        food = self.goal(self.food, "500")
        fun = self.goal(self.fun, "50")
        self.assertEqual([[everything, [food, fun]]], self.shape())

    def test_a_goal_hangs_under_the_nearest_goal_above_it(self):
        everything = self.goal(self.expense, "2000")
        food = self.goal(self.food, "500")
        coffee = self.goal(self.coffee, "30")
        self.assertEqual([[everything, [[food, [coffee]]]]], self.shape())

    def test_a_level_may_be_skipped(self):
        everything = self.goal(self.expense, "2000")
        coffee = self.goal(self.coffee, "30")                                   # no goal on Food
        self.assertEqual([[everything, [coffee]]], self.shape())

    def test_a_goal_moves_up_once_the_goal_above_it_is_gone(self):
        food = self.goal(self.food, "500")
        groceries = self.goal(self.groceries, "100")
        self.state = self.state.without(food.id)
        self.assertEqual([groceries], self.shape())

    def test_targets_transfers_and_groups_are_not_budgets(self):
        self.goal(self.pay, "3000")
        self.goal(self.tfsa, "200")
        self.goal(self.moves, "10")
        self.goal(group=self.trip, amount="900", per=None)
        self.assertEqual([], self.tree())

    def test_each_goal_is_measured_as_goal_progress_measures_it(self):
        self.add(-120, 3, 2, self.food)
        self.add(-80, 3, 3, self.food, account=self.theirs)
        food = self.goal(self.food, "500")
        found, = self.tree(mine_only=True)
        self.assertEqual(self.progress(food, mine_only=True), found.progress)
        self.assertEqual((dec("120"), dec("200")), (found.progress.viewed, found.progress.household))

    def test_a_goal_below_is_scaled_to_the_span_and_held_by_the_goal_above(self):
        food = self.goal(self.food, "300")
        weekly = self.goal(self.coffee, "100", per=W)                            # 4.43 weeks of March, 443 dollars
        found, = self.tree()[0].children
        self.assertEqual(weekly, found.progress.goal)
        self.assertEqual((dec("300"), food), (found.progress.allowance, found.progress.capped_by))

    def test_a_ledger_with_no_goal_has_no_budget(self):
        self.add(-120, 3, 2, self.food)
        self.assertEqual([], self.tree())


class TestTheWindow(World):
    """A goal is followed over a calendar period; a longer goal is followed over its own period, never scaled down."""

    WEEK_INTO_APRIL = Span.of(Period.WEEK, date(2026, 4, 1))            # Monday 30 March to Sunday 5 April
    WEEK_INTO_2027 = Span.of(Period.WEEK, date(2026, 12, 30))           # Monday 28 December to Sunday 3 January

    def window(self, per, span=MARCH):
        return goal_window(CategoryGoalRecord(self.food.id, dec(100), per), span)

    def test_a_goal_of_a_shorter_or_equal_unit_is_followed_over_the_span(self):
        for per in (W, M):
            self.assertEqual(MARCH, self.window(per))
        self.assertEqual(Span.of(Period.YEAR, date(2026, 1, 1)), self.window(Y, span=Span.of(Period.YEAR, date(2026, 5, 1))))

    def test_a_goal_of_a_longer_unit_is_followed_over_its_own_period(self):
        self.assertEqual(Span.of(Period.QUARTER, date(2026, 3, 1)), self.window(Q))
        self.assertEqual(Span.of(Period.YEAR, date(2026, 3, 1)), self.window(Y))

    def test_each_unit_is_longer_than_the_one_before_it(self):
        year, quarter, week = (Span.of(unit, date(2026, 5, 20)) for unit in (Period.YEAR, Period.QUARTER, Period.WEEK))
        self.assertEqual(year, self.window(Q, year))                       # a year holds four quarters: scaled up
        self.assertEqual(Span.of(Period.YEAR, date(2026, 5, 20)), self.window(Y, quarter))
        self.assertEqual(Span.of(Period.QUARTER, date(2026, 5, 20)), self.window(Q, week))
        self.assertEqual(quarter, self.window(M, quarter))
        self.assertEqual(week, self.window(W, week))

    def test_a_week_belongs_to_the_period_that_holds_its_last_day(self):
        self.assertEqual(Span.of(Period.MONTH, date(2026, 4, 1)), self.window(M, self.WEEK_INTO_APRIL))
        self.assertEqual(Span.of(Period.QUARTER, date(2026, 4, 1)), self.window(Q, self.WEEK_INTO_APRIL))
        self.assertEqual(Span.of(Period.YEAR, date(2027, 1, 1)), self.window(Y, self.WEEK_INTO_2027))

    def test_a_free_range_follows_no_goal(self):
        free = Span(date(2026, 3, 1), date(2026, 3, 20))
        for per in (W, M, Q, Y):
            self.assertIsNone(self.window(per, free))

    def test_a_goal_with_no_unit_takes_any_span(self):
        total = GroupGoalRecord(self.trip.id, dec(100), None)
        self.assertEqual(Span(date(2026, 3, 1), date(2026, 3, 20)), goal_window(total, Span(date(2026, 3, 1), date(2026, 3, 20))))


class TestALongerGoal(World):
    """A yearly goal of 1200 for Food: 100 in January, 200 in March, 50 in May."""

    def setUp(self):
        super().setUp()
        self.add(-100, 1, 10, self.food)
        self.add(-200, 3, 10, self.food)
        self.add(-50, 5, 10, self.food)
        self.yearly = self.goal(self.food, "1200", per=Y)

    def only(self, span=MARCH, as_of=MID):
        everything = build_entries(self.state)
        node, = budget_tree(self.state, everything, everything, span, as_of)
        return node.progress

    def test_it_counts_the_year_so_far(self):
        p = self.only()
        self.assertEqual((p.span, p.viewed, p.allowance), (Span.of(Period.YEAR, MID), dec(300), dec(1200)))
        self.assertEqual(p.elapsed, dec(75) / dec(365))                  # 31 + 28 + 16 days of the year are over
        self.assertEqual(p.through, MID)

    def test_what_comes_after_the_day_that_ends_the_count_is_left_out(self):
        self.add(-30, 3, 20, self.food)                      # in March, but after today
        self.assertEqual(dec(300), self.only(as_of=MID).viewed)
        self.assertEqual(dec(330), self.only(as_of=date(2026, 6, 1)).viewed)       # March is over: up to its end, not May

    def test_from_a_past_month_it_counts_only_up_to_the_end_of_that_month(self):
        february = Span.of(Period.MONTH, date(2026, 2, 1))
        p = self.only(february, as_of=date(2026, 11, 9))
        self.assertEqual((p.viewed, p.through, p.elapsed), (dec(100), date(2026, 2, 28), dec(59) / dec(365)))

    def test_looked_at_from_the_last_month_it_is_the_whole_year(self):
        december = Span.of(Period.MONTH, date(2026, 12, 1))
        p = self.only(december, as_of=date(2027, 2, 1))
        self.assertEqual((p.viewed, p.through, p.elapsed), (dec(350), date(2026, 12, 31), dec(1)))

    def test_from_a_month_of_a_year_that_has_not_begun_nothing_is_counted(self):
        txn = TransactionRecord(uuid4(), self.mine.id, as_utc(datetime(2027, 2, 10)), dec(-70), "X")      # dated ahead
        self.state = self.state.with_(txn).with_(
            Categorization(self.food.id, CategorizationSource.MANUAL).for_transaction(txn.id))
        p = self.only(Span.of(Period.MONTH, date(2027, 2, 1)), as_of=MID)
        self.assertEqual((p.viewed, p.elapsed, p.standing), (dec(0), dec(0), Standing.ON_TRACK))

    def test_a_year_looked_at_is_the_goal_itself_and_counts_the_whole_year(self):
        year = Span.of(Period.YEAR, date(2026, 1, 1))
        p = self.only(year, as_of=date(2026, 6, 1))
        self.assertEqual((p.span, p.viewed, p.through), (year, dec(350), None))

    def test_one_payment_under_the_cap_is_on_track_whatever_the_pace(self):
        year = Span.of(Period.YEAR, date(2026, 1, 1))
        self.add(-800, 3, 12, self.food)                    # 1150 by the end of June: the pace says 2300
        self.assertEqual(Standing.ON_TRACK, self.only(year, as_of=date(2026, 6, 30)).standing)

    def test_a_quarterly_goal_still_has_a_pace(self):
        self.state = self.state.without(self.yearly.id)
        self.add(-200, 2, 10, self.fun)
        self.goal(self.fun, "300", per=Q)
        q1 = Span.of(Period.QUARTER, date(2026, 1, 1))
        p = self.only(q1, as_of=date(2026, 2, 15))           # 200 in 46 of 90 days is about 391
        self.assertEqual(Standing.AT_RISK, p.standing)

    def test_the_goals_above_are_scaled_to_the_same_period(self):
        self.state = self.state.without(self.yearly.id)
        monthly = self.goal(self.food, "300", per=M)         # Food at 300 a month holds Coffee to 3600 over a year
        coffee = self.goal(self.coffee, "5000", per=Y)
        everything = build_entries(self.state)
        food, = budget_tree(self.state, everything, everything, MARCH, MID)
        inner, = food.children
        self.assertEqual((inner.progress.goal, inner.progress.allowance, inner.progress.capped_by),
                         (coffee, dec(3600), monthly))

    def test_a_free_range_has_no_budgets(self):
        everything = build_entries(self.state)
        self.assertEqual([], budget_tree(self.state, everything, everything, Span(date(2026, 3, 1), date(2026, 3, 12)), MID))

    def test_a_goal_of_the_same_unit_has_no_stop_before_the_end_of_the_span(self):
        self.state = self.state.without(self.yearly.id)
        self.goal(self.food, "500")
        self.add(-30, 3, 20, self.food)                      # after the day that counts as today, in the span
        everything = build_entries(self.state)
        node, = budget_tree(self.state, everything, everything, MARCH, MID)
        self.assertEqual((node.progress.through, node.progress.viewed), (None, dec(230)))


DATA = (date(2026, 1, 1), date(2026, 12, 31))                   # the days that the ledger covers, unless a test says less
FREE = Span(date(2026, 1, 1), date(2026, 3, 20))                # January and February are whole, March is cut


class TestCountingPeriods(World):
    """Food at 100 a month: 60 in January, 150 in February, 90 in March."""

    def setUp(self):
        super().setUp()
        self.add(-60, 1, 10, self.food)
        self.add(-150, 2, 10, self.food)
        self.add(-90, 3, 10, self.food)
        self.monthly = self.goal(self.food, "100")

    def count(self, goal=None, span=FREE, as_of=LATE, data=DATA, mine_only=False):
        entries = build_entries(self.state)
        if mine_only:
            entries = [e for e in entries if e.account.id == self.mine.id]
        return goal_periods(self.state, goal or self.monthly, entries, span, as_of, data)

    def test_it_counts_the_whole_periods_and_says_which_were_kept(self):
        found = self.count()
        self.assertEqual([(date(2026, 1, 1), dec(60), True), (date(2026, 2, 1), dec(150), False)],
                         [(r.span.first, r.counted, r.met) for r in found.periods])
        self.assertEqual((found.met, found.kind), (1, GoalKind.CAP))

    def test_each_period_has_the_dollars_of_the_goal_not_a_share_of_the_range(self):
        self.assertEqual([dec(100), dec(100)], [r.allowance for r in self.count().periods])

    def test_spending_exactly_the_goal_keeps_it(self):
        self.add(-40, 1, 11, self.food)
        self.assertTrue(self.count().periods[0].met)

    def test_a_period_that_is_not_over_is_not_counted(self):
        everything = Span(date(2026, 1, 1), date(2026, 3, 31))
        found = self.count(span=everything, as_of=date(2026, 3, 15))
        self.assertEqual([date(2026, 1, 1), date(2026, 2, 1)], [r.span.first for r in found.periods])

    def test_the_last_day_of_a_period_is_not_over_until_the_day_has_gone(self):
        found = self.count(span=Span(date(2026, 1, 1), date(2026, 2, 28)), as_of=date(2026, 2, 28))
        self.assertEqual([date(2026, 1, 1)], [r.span.first for r in found.periods])

    def test_a_period_that_the_data_does_not_touch_is_not_counted(self):
        found = self.count(data=(date(2026, 2, 5), date(2026, 3, 31)))         # the data begins after January
        self.assertEqual([date(2026, 2, 1)], [r.span.first for r in found.periods])
        found = self.count(data=(date(2026, 1, 1), date(2026, 1, 20)))         # and, here, stops before February
        self.assertEqual([date(2026, 1, 1)], [r.span.first for r in found.periods])

    def test_a_period_that_the_data_covers_in_part_is_counted(self):
        found = self.count(data=(date(2026, 1, 20), date(2026, 3, 31)))        # the data begins in the middle of January
        self.assertEqual([date(2026, 1, 1), date(2026, 2, 1)], [r.span.first for r in found.periods])
        found = self.count(data=(date(2026, 1, 1), date(2026, 2, 27)))         # and stops before the end of February
        self.assertEqual([date(2026, 1, 1), date(2026, 2, 1)], [r.span.first for r in found.periods])

    def test_one_day_of_data_in_a_period_is_enough(self):
        found = self.count(data=(date(2026, 1, 31), date(2026, 3, 31)))        # the last day of January
        self.assertEqual([date(2026, 1, 1), date(2026, 2, 1)], [r.span.first for r in found.periods])
        found = self.count(data=(date(2026, 1, 1), date(2026, 2, 1)))          # the first day of February
        self.assertEqual([date(2026, 1, 1), date(2026, 2, 1)], [r.span.first for r in found.periods])

    def test_a_range_that_stops_where_the_data_does_counts_the_period_it_cuts(self):
        everything = Span(date(2026, 1, 20), date(2026, 3, 31))                # the data, as the All chip has it
        found = self.count(span=everything, as_of=date(2026, 5, 1), data=(date(2026, 1, 20), date(2026, 3, 31)))
        self.assertEqual([(date(2026, 1, 1), True), (date(2026, 2, 1), False), (date(2026, 3, 1), True)],
                         [(r.span.first, r.met) for r in found.periods])
        ending = Span(date(2026, 1, 1), date(2026, 2, 20))
        found = self.count(span=ending, as_of=date(2026, 5, 1), data=(date(2026, 1, 1), date(2026, 2, 20)))
        self.assertEqual([date(2026, 1, 1), date(2026, 2, 1)], [r.span.first for r in found.periods])

    def test_a_range_the_person_chose_is_not_stretched(self):
        chosen = Span(date(2026, 1, 20), date(2026, 3, 31))
        found = self.count(span=chosen, as_of=date(2026, 5, 1), data=(date(2026, 1, 1), date(2026, 12, 31)))
        self.assertEqual([date(2026, 2, 1), date(2026, 3, 1)], [r.span.first for r in found.periods])
        found = self.count(span=Span(date(2026, 1, 1), date(2026, 3, 20)), as_of=date(2026, 5, 1),
                           data=(date(2026, 1, 1), date(2026, 3, 20)))         # a last day that is the data's
        self.assertEqual([date(2026, 1, 1), date(2026, 2, 1), date(2026, 3, 1)], [r.span.first for r in found.periods])
        found = self.count(span=Span(date(2026, 1, 1), date(2026, 3, 20)), as_of=date(2026, 5, 1),
                           data=(date(2026, 1, 1), date(2026, 12, 31)))        # but a last day that is not
        self.assertEqual([date(2026, 1, 1), date(2026, 2, 1)], [r.span.first for r in found.periods])

    def test_a_range_that_begins_before_the_data_cuts_by_choice(self):
        found = self.count(span=Span(date(2026, 1, 5), date(2026, 3, 31)), as_of=date(2026, 5, 1),
                           data=(date(2026, 1, 20), date(2026, 3, 31)))
        self.assertEqual([date(2026, 2, 1), date(2026, 3, 1)], [r.span.first for r in found.periods])
        found = self.count(span=Span(date(2026, 1, 1), date(2026, 3, 20)), as_of=date(2026, 5, 1),
                           data=(date(2026, 1, 1), date(2026, 3, 10)))         # and a range that ends after it
        self.assertEqual([date(2026, 1, 1), date(2026, 2, 1)], [r.span.first for r in found.periods])

    def test_only_the_end_that_is_the_datas_is_open(self):
        found = self.count(span=Span(date(2026, 1, 20), date(2026, 3, 20)), as_of=date(2026, 5, 1),
                           data=(date(2026, 1, 20), date(2026, 12, 31)))
        self.assertEqual([date(2026, 1, 1), date(2026, 2, 1)], [r.span.first for r in found.periods])   # March is cut by choice

    def test_with_no_data_there_is_no_period(self):
        self.assertEqual((), self.count(data=None).periods)

    def test_a_range_with_no_whole_period_has_none(self):
        self.assertEqual((), self.count(span=Span(date(2026, 1, 5), date(2026, 1, 20))).periods)

    def test_a_month_with_nothing_spent_is_kept(self):
        found = self.count(span=Span(date(2026, 4, 1), date(2026, 4, 30)), as_of=date(2026, 5, 1))
        self.assertEqual([True], [r.met for r in found.periods])

    def test_a_goal_above_holds_it_down_in_each_period_whatever_its_own_amount(self):
        self.add(-350, 1, 12, self.coffee)
        coffee = self.goal(self.coffee, "400")                  # allows 400, but Food allows 100 a month
        found = self.count(coffee)
        self.assertEqual([dec(100)] * 2, [r.allowance for r in found.periods])
        self.assertEqual([False, True], [r.met for r in found.periods])             # 350 in January, nothing in February

    def test_only_what_the_filters_let_through_is_counted(self):
        self.add(-100, 1, 12, self.food, account=self.theirs)
        self.assertEqual(dec(160), self.count().periods[0].counted)
        self.assertEqual(dec(60), self.count(mine_only=True).periods[0].counted)

    def test_a_weekly_goal_counts_the_weeks(self):
        weekly = self.goal(self.fun, "10", per=W)
        self.add(-30, 1, 14, self.fun)                          # in the week of 12 January
        found = self.count(weekly, span=Span(date(2026, 1, 1), date(2026, 1, 31)))
        self.assertEqual([(date(2025, 12, 29), True), (date(2026, 1, 5), True), (date(2026, 1, 12), False),
                          (date(2026, 1, 19), True)],                   # the data begins on 1 January, in the week of 29 December
                         [(r.span.first, r.met) for r in found.periods])

    def test_a_target_is_kept_when_it_is_reached(self):
        self.add(2500, 1, 5, self.pay)
        self.add(1500, 2, 5, self.pay)
        found = self.count(self.goal(self.pay, "2000"))
        self.assertEqual((GoalKind.TARGET, [True, False]), (found.kind, [r.met for r in found.periods]))

    def test_a_target_that_is_exactly_reached_is_kept(self):
        self.add(2000, 1, 5, self.pay)
        self.assertTrue(self.count(self.goal(self.pay, "2000")).periods[0].met)

    def test_a_goal_with_no_unit_or_no_measure_has_no_count(self):
        self.assertIsNone(self.count(self.goal(group=self.trip, amount="100", per=None)))
        self.assertIsNone(self.count(self.goal(self.moves, "10")))


class TestTheBudgetCountedByPeriods(World):
    def setUp(self):
        super().setUp()
        self.add(-60, 1, 10, self.food)
        self.add(-30, 1, 11, self.coffee)
        self.add(-150, 2, 10, self.food)
        self.add(-90, 3, 10, self.fun)

    def tree(self, span=FREE, as_of=LATE, by_periods=False, data=DATA):
        everything = build_entries(self.state)
        return budget_tree(self.state, everything, everything, span, as_of, data, by_periods)

    def test_over_a_free_range_every_budget_is_counted_by_periods(self):
        self.goal(self.food, "100")
        node, = self.tree()
        self.assertIsNone(node.progress)
        self.assertEqual(2, len(node.periods.periods))
        self.assertEqual(node.goal, node.periods.goal)

    def test_a_budget_below_another_stays_inside_it(self):
        food, coffee = self.goal(self.food, "100"), self.goal(self.coffee, "40")
        node, = self.tree()
        inner, = node.children
        self.assertEqual((food, coffee), (node.goal, inner.goal))
        self.assertIsNotNone(inner.periods)

    def test_a_budget_with_no_period_to_count_is_left_out_and_listed(self):
        self.goal(self.food, "100")
        yearly = self.goal(self.fun, "1200", per=Y)
        self.assertEqual(["Food"], [self.state.categories[n.goal.category_id].name for n in self.tree()])
        self.assertEqual([yearly], unfollowed(self.state, FREE, LATE, DATA))

    def test_what_is_left_out_goes_from_the_shortest_unit_to_the_longest(self):
        yearly, quarterly = self.goal(self.fun, "1200", per=Y), self.goal(self.food, "900", per=Q)
        self.assertEqual([quarterly, yearly], unfollowed(self.state, Span(date(2026, 1, 5), date(2026, 1, 20)), LATE, DATA))

    def test_a_budget_is_also_left_out_when_the_data_covers_none_of_its_periods(self):
        monthly = self.goal(self.food, "100")
        self.assertEqual([monthly], unfollowed(self.state, FREE, LATE, None))
        self.assertEqual([], self.tree(data=None))

    def test_a_calendar_period_counts_a_shorter_budget_as_a_total_unless_asked(self):
        weekly = self.goal(self.food, "50", per=W)
        march = Span.of(Period.MONTH, date(2026, 3, 1))
        node, = self.tree(march, as_of=date(2026, 3, 16))
        self.assertIsNotNone(node.progress)
        node, = self.tree(march, as_of=date(2026, 3, 16), by_periods=True)
        self.assertEqual((None, weekly), (node.progress, node.goal))
        self.assertEqual([date(2026, 3, 2), date(2026, 3, 9)], [r.span.first for r in node.periods.periods])

    def test_a_budget_of_the_same_or_a_longer_unit_is_a_total_even_when_asked_for_periods(self):
        self.goal(self.food, "100")
        self.goal(self.fun, "1200", per=Y)
        march = Span.of(Period.MONTH, date(2026, 3, 1))
        nodes = self.tree(march, as_of=date(2026, 3, 16), by_periods=True)
        self.assertEqual([True, True], [n.progress is not None for n in nodes])

    def test_nothing_is_left_out_of_a_calendar_period_that_counts_as_a_total(self):
        self.goal(self.fun, "1200", per=Y)
        self.assertEqual([], unfollowed(self.state, Span.of(Period.MONTH, date(2026, 3, 1)), LATE, DATA))

    def test_a_budget_counted_by_periods_that_is_not_a_cap_is_not_a_budget(self):
        self.goal(self.pay, "2000")
        self.assertEqual([], self.tree())
