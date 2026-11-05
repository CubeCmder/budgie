"""Goals: the record, the store and its links, and the limit that applies to a goal under the hierarchy."""
from decimal import Decimal
from unittest import TestCase
from uuid import uuid4

from budgie.ledger.diff import diff
from budgie.ledger.goals import (
    capped_by, effective_amount, goal_of, goals_on_category, goals_on_group, limiting_goals, remove_goal,
    set_category_goal, set_group_goal,
)
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord
from budgie.ledger.records.goals import GoalRecord, GoalUnit
from budgie.ledger.records.groups import GroupRecord
from budgie.ledger.state import LedgerState
from budgie.session.history import describe_diff

M, Y, Q, W = GoalUnit.MONTH, GoalUnit.YEAR, GoalUnit.QUARTER, GoalUnit.WEEK


def dec(text):
    return Decimal(text)


class GoalCase(TestCase):
    """Expense > Food > Groceries and Coffee; Expense > Fun; a group; no goals yet."""

    def setUp(self):
        self.expense = CategoryRecord(uuid4(), "Expense", CategoryLevel.One)
        self.food = CategoryRecord(uuid4(), "Food", CategoryLevel.Two, self.expense.id)
        self.groceries = CategoryRecord(uuid4(), "Groceries", CategoryLevel.Three, self.food.id)
        self.coffee = CategoryRecord(uuid4(), "Coffee", CategoryLevel.Three, self.food.id)
        self.fun = CategoryRecord(uuid4(), "Fun", CategoryLevel.Two, self.expense.id)
        self.trip = GroupRecord(uuid4(), "Trip")
        self.state = (LedgerState().with_categories([self.expense, self.food, self.groceries, self.coffee, self.fun])
                      .with_groups([self.trip]))

    def with_goal(self, category, amount, per=M):
        """The state with a goal on a category, and the goal."""
        goal = GoalRecord(uuid4(), dec(amount), category_id=category.id, per=per)
        self.state = self.state.with_goals([goal])
        return goal


class TestTheRecord(TestCase):
    def test_a_goal_on_a_category_needs_a_unit(self):
        with self.assertRaises(ValueError):
            GoalRecord(uuid4(), dec("500"), category_id=uuid4())

    def test_a_goal_on_a_group_may_have_none(self):
        self.assertIsNone(GoalRecord(uuid4(), dec("500"), group_id=uuid4()).per)

    def test_a_goal_is_on_a_category_or_a_group_and_on_one_only(self):
        with self.assertRaises(ValueError):
            GoalRecord(uuid4(), dec("500"), per=M)
        with self.assertRaises(ValueError):
            GoalRecord(uuid4(), dec("500"), category_id=uuid4(), group_id=uuid4(), per=M)

    def test_the_amount_is_positive_and_a_number(self):
        for bad in ("0", "-5", "NaN", "Infinity"):
            with self.subTest(bad), self.assertRaises(ValueError):
                GoalRecord(uuid4(), dec(bad), group_id=uuid4())

    def test_the_units_use_the_names_of_the_calendar_periods(self):
        from budgie.analysis.aggregate import Period
        self.assertEqual({"weekly", "monthly", "quarterly", "yearly"}, {u.value for u in GoalUnit})
        for unit in GoalUnit:
            self.assertEqual(unit.value, Period(unit.value).value)


class TestTheStore(GoalCase):
    def test_a_goal_needs_its_category(self):
        with self.assertRaises(ValueError):
            self.state.with_goals([GoalRecord(uuid4(), dec("5"), category_id=uuid4(), per=M)])

    def test_a_goal_needs_its_group(self):
        with self.assertRaises(ValueError):
            self.state.with_goals([GoalRecord(uuid4(), dec("5"), group_id=uuid4())])

    def test_a_goal_can_come_with_its_category_in_one_batch(self):
        extra = CategoryRecord(uuid4(), "Extra", CategoryLevel.Two, self.expense.id)
        goal = GoalRecord(uuid4(), dec("5"), category_id=extra.id, per=M)
        state = self.state.with_categories([extra]).with_goals([goal])
        self.assertEqual(goal, state.goals[goal.id])

    def test_writing_the_same_goal_again_changes_nothing(self):
        goal = self.with_goal(self.food, "500")
        self.assertIs(self.state, self.state.with_goals([goal]))

    def test_a_goal_is_replaced_by_id(self):
        goal = self.with_goal(self.food, "500")
        state = self.state.with_goals([GoalRecord(goal.id, dec("600"), category_id=self.food.id, per=M)])
        self.assertEqual(dec("600"), state.goals[goal.id].amount)
        self.assertEqual(1, len(state.goals))

    def test_deleting_a_category_deletes_its_goals(self):
        goal = self.with_goal(self.coffee, "50")
        self.assertNotIn(goal.id, self.state.without_categories([self.coffee.id]).goals)

    def test_deleting_a_category_deletes_the_goals_of_its_subtree(self):
        under = self.with_goal(self.groceries, "300")
        above = self.with_goal(self.expense, "2000")
        state = self.state.without_categories([self.food.id])
        self.assertNotIn(under.id, state.goals)
        self.assertIn(above.id, state.goals)

    def test_deleting_a_group_deletes_its_goals(self):
        goal = GoalRecord(uuid4(), dec("9000"), group_id=self.trip.id)
        state = self.state.with_goals([goal]).without_groups([self.trip.id])
        self.assertNotIn(goal.id, state.goals)

    def test_other_goals_stay(self):
        keep = self.with_goal(self.fun, "100")
        self.with_goal(self.coffee, "50")
        self.assertIn(keep.id, self.state.without_categories([self.coffee.id]).goals)

    def test_without_goals_deletes_only_goals(self):
        goal = self.with_goal(self.food, "500")
        state = self.state.without_goals([goal.id, uuid4()])
        self.assertEqual({}, dict(state.goals))
        self.assertEqual(set(self.state.categories), set(state.categories))
        self.assertIs(state, state.without_goals([goal.id]))

    def test_an_undo_of_a_category_delete_brings_the_goals_back(self):
        goal = self.with_goal(self.coffee, "50")
        deleted = self.state.without_categories([self.coffee.id])
        self.assertEqual(set(self.state.goals), set(diff(deleted, self.state).goals.added))
        self.assertEqual(goal, diff(deleted, self.state).goals.added[goal.id])

    def test_the_index_lists_goals_by_category_and_by_group(self):
        a = self.with_goal(self.food, "500")
        b = self.with_goal(self.food, "6000", Y)
        c = GoalRecord(uuid4(), dec("9000"), group_id=self.trip.id)
        self.state = self.state.with_goals([c])
        self.assertEqual({a.id, b.id}, set(self.state.index.goals_for_category(self.food.id)))
        self.assertEqual({c.id}, set(self.state.index.goals_for_group(self.trip.id)))
        self.assertEqual(set(), set(self.state.index.goals_for_category(self.fun.id)))

    def test_the_index_follows_a_goal_that_moves_and_stays_whole(self):
        goal = self.with_goal(self.food, "500")
        self.state.index                                          # build it, so the next edits carry it forward
        moved = self.state.with_goals([GoalRecord(goal.id, dec("500"), category_id=self.fun.id, per=M)])
        self.assertEqual(set(), set(moved.index.goals_for_category(self.food.id)))
        self.assertEqual({goal.id}, set(moved.index.goals_for_category(self.fun.id)))
        moved.verify_index()
        moved.without_categories([self.fun.id]).verify_index()

    def test_the_diff_and_the_history_name_goals(self):
        goal = self.with_goal(self.food, "500")
        changes = diff(LedgerState(), self.state)
        self.assertEqual({goal.id}, set(changes.goals.added))
        self.assertIn("+1 goal", describe_diff(changes))
        self.assertTrue(changes)
        self.assertIn("goals +1", changes.summary())

    def test_the_history_counts_several_goals(self):
        self.with_goal(self.food, "500")
        self.with_goal(self.fun, "100")
        self.assertIn("+2 goals", describe_diff(diff(LedgerState(), self.state)))


class TestChanges(GoalCase):
    def test_a_goal_is_set_on_a_category(self):
        state = set_category_goal(self.food.id, dec("500"), M)(self.state)
        (goal,) = goals_on_category(state, self.food.id)
        self.assertEqual((dec("500"), M, None), (goal.amount, goal.per, goal.group_id))

    def test_setting_it_again_edits_the_amount_and_keeps_the_goal(self):
        first = set_category_goal(self.food.id, dec("500"), M)(self.state)
        before = goal_of(first, self.food.id, M)
        second = set_category_goal(self.food.id, dec("650"), M)(first)
        self.assertEqual(1, len(second.goals))
        self.assertEqual((before.id, dec("650")), (goal_of(second, self.food.id, M).id, goal_of(second, self.food.id, M).amount))

    def test_the_same_amount_changes_nothing(self):
        first = set_category_goal(self.food.id, dec("500"), M)(self.state)
        self.assertIs(first, set_category_goal(self.food.id, dec("500"), M)(first))

    def test_a_category_has_one_goal_for_each_unit(self):
        state = set_category_goal(self.food.id, dec("500"), M)(self.state)
        state = set_category_goal(self.food.id, dec("5000"), Y)(state)
        self.assertEqual([M, Y], [g.per for g in goals_on_category(state, self.food.id)])

    def test_goals_come_in_the_order_of_their_units(self):
        state = self.state
        for unit in (Y, W, Q, M):
            state = set_category_goal(self.food.id, dec("1"), unit)(state)
        self.assertEqual([W, M, Q, Y], [g.per for g in goals_on_category(state, self.food.id)])

    def test_a_goal_on_an_unknown_category_is_refused_when_the_change_runs(self):
        change = set_category_goal(uuid4(), dec("5"), M)
        with self.assertRaises(ValueError):
            change(self.state)

    def test_a_bad_amount_is_refused_at_once(self):
        with self.assertRaises(ValueError):
            set_category_goal(self.food.id, dec("0"), M)
        with self.assertRaises(ValueError):
            set_group_goal(self.trip.id, dec("-1"))

    def test_a_group_goal_with_a_unit_and_one_without(self):
        state = set_group_goal(self.trip.id, dec("9000"))(self.state)
        state = set_group_goal(self.trip.id, dec("700"), M)(state)
        self.assertEqual([None, M], [g.per for g in goals_on_group(state, self.trip.id)])

    def test_setting_a_group_goal_again_edits_it(self):
        first = set_group_goal(self.trip.id, dec("9000"))(self.state)
        second = set_group_goal(self.trip.id, dec("9500"))(first)
        self.assertEqual(1, len(second.goals))
        self.assertEqual(dec("9500"), goals_on_group(second, self.trip.id)[0].amount)

    def test_a_goal_is_removed(self):
        goal = self.with_goal(self.food, "500")
        self.assertEqual({}, dict(remove_goal(goal.id)(self.state).goals))

    def test_removing_what_is_not_there_changes_nothing(self):
        self.assertIs(self.state, remove_goal(uuid4())(self.state))


class TestTheLimitThatApplies(GoalCase):
    def test_a_goal_with_nothing_above_it_keeps_its_amount(self):
        goal = self.with_goal(self.food, "500")
        self.assertEqual(dec("500"), effective_amount(self.state, goal))
        self.assertIsNone(capped_by(self.state, goal))
        self.assertEqual((), limiting_goals(self.state, goal))

    def test_a_child_is_held_to_its_parent(self):
        parent = self.with_goal(self.food, "500")
        child = self.with_goal(self.groceries, "800")
        self.assertEqual(dec("500"), effective_amount(self.state, child))
        self.assertEqual(parent, capped_by(self.state, child))

    def test_the_amount_that_was_typed_stays_in_the_record(self):
        self.with_goal(self.food, "500")
        child = self.with_goal(self.groceries, "800")
        self.assertEqual(dec("800"), self.state.goals[child.id].amount)

    def test_a_child_below_its_parent_keeps_its_amount(self):
        self.with_goal(self.food, "500")
        child = self.with_goal(self.groceries, "300")
        self.assertEqual(dec("300"), effective_amount(self.state, child))
        self.assertIsNone(capped_by(self.state, child))

    def test_children_need_not_add_up_to_the_parent(self):
        self.with_goal(self.food, "500")
        a, b = self.with_goal(self.groceries, "400"), self.with_goal(self.coffee, "400")
        self.assertEqual([dec("400"), dec("400")], [effective_amount(self.state, g) for g in (a, b)])

    def test_the_parent_is_not_held_to_its_children(self):
        parent = self.with_goal(self.food, "500")
        self.with_goal(self.groceries, "100")
        self.assertEqual(dec("500"), effective_amount(self.state, parent))

    def test_lowering_the_parent_lowers_what_applies_and_leaves_the_child_alone(self):
        parent = self.with_goal(self.food, "500")
        child = self.with_goal(self.groceries, "400")
        lowered = set_category_goal(self.food.id, dec("200"), M)(self.state)
        self.assertEqual(dec("400"), lowered.goals[child.id].amount)
        self.assertEqual(dec("200"), effective_amount(lowered, lowered.goals[child.id]))
        self.assertEqual(parent.id, capped_by(lowered, lowered.goals[child.id]).id)

    def test_a_grandparent_holds_a_grandchild_over_a_category_with_no_goal(self):
        top = self.with_goal(self.expense, "1000")
        child = self.with_goal(self.groceries, "1500")
        self.assertEqual(dec("1000"), effective_amount(self.state, child))
        self.assertEqual(top, capped_by(self.state, child))

    def test_the_smallest_goal_above_holds_it_and_the_nearest_is_named_on_a_tie(self):
        self.with_goal(self.expense, "1000")
        near = self.with_goal(self.food, "400")
        child = self.with_goal(self.groceries, "900")
        self.assertEqual(dec("400"), effective_amount(self.state, child))
        self.assertEqual(near, capped_by(self.state, child))
        tie = set_category_goal(self.expense.id, dec("400"), M)(self.state)
        self.assertEqual(near.id, capped_by(tie, tie.goals[child.id]).id)

    def test_nearest_first(self):
        top = self.with_goal(self.expense, "1000")
        near = self.with_goal(self.food, "400")
        child = self.with_goal(self.groceries, "900")
        self.assertEqual((near, top), limiting_goals(self.state, child))

    def test_goals_of_another_unit_do_not_hold_each_other(self):
        self.with_goal(self.food, "100", Y)
        child = self.with_goal(self.groceries, "400", M)
        self.assertEqual(dec("400"), effective_amount(self.state, child))
        self.assertIsNone(capped_by(self.state, child))

    def test_a_sibling_does_not_hold_a_category(self):
        self.with_goal(self.fun, "10")
        goal = self.with_goal(self.food, "500")
        self.assertEqual(dec("500"), effective_amount(self.state, goal))

    def test_a_group_goal_has_nothing_above_it(self):
        goal = GoalRecord(uuid4(), dec("9000"), group_id=self.trip.id)
        self.state = self.state.with_goals([goal])
        self.assertEqual((), limiting_goals(self.state, goal))
        self.assertEqual(dec("9000"), effective_amount(self.state, goal))

    def test_two_goals_for_one_unit_on_a_category_use_the_lower_id_and_hold_a_child_to_the_smaller(self):
        # A file from outside can hold both; the questions must still answer, the same way on every run.
        low, high = sorted((uuid4(), uuid4()), key=str)
        a = GoalRecord(low, dec("500"), category_id=self.food.id, per=M)
        b = GoalRecord(high, dec("300"), category_id=self.food.id, per=M)
        child = GoalRecord(uuid4(), dec("900"), category_id=self.groceries.id, per=M)
        state = self.state.with_goals([b, a, child])
        self.assertEqual(a, goal_of(state, self.food.id, M))
        self.assertEqual(dec("500"), effective_amount(state, child))
