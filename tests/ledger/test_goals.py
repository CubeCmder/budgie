"""Goals: the two records, their stores and links, one goal for a category (and for a group and unit) by construction,
and the goals that limit a goal."""
import os
import random
import subprocess
import sys
from decimal import Decimal
from unittest import TestCase
from uuid import UUID, uuid4

from budgie.ledger.diff import diff
from budgie.ledger.goals import (
    goal_of, goals_on_group, group_goal_of, limiting_goals, remove_goal, set_category_goal, set_group_goal, unit_rank,
)
from budgie.ledger.ids import Id
from budgie.ledger.records.categories import CategoryRecord
from budgie.ledger.records.goals import CategoryGoalRecord, GoalUnit, GroupGoalRecord
from budgie.ledger.records.groups import GroupRecord
from budgie.ledger.schema import BUDGIE
from budgie.ledger.state import LedgerState
from budgie.ledger.violations import GoalInvalid, LedgerMisused, LedgerRefused
from budgie.session.history import describe_diff

M, Y, Q, W = GoalUnit.MONTH, GoalUnit.YEAR, GoalUnit.QUARTER, GoalUnit.WEEK


def dec(text):
    return Decimal(text)


class GoalCase(TestCase):
    """Expense > Food > Groceries and Coffee; Expense > Fun; a group; no goals yet."""

    def setUp(self):
        self.expense = CategoryRecord(uuid4(), "Expense")
        self.food = CategoryRecord(uuid4(), "Food", self.expense.id)
        self.groceries = CategoryRecord(uuid4(), "Groceries", self.food.id)
        self.coffee = CategoryRecord(uuid4(), "Coffee", self.food.id)
        self.fun = CategoryRecord(uuid4(), "Fun", self.expense.id)
        self.trip = GroupRecord(uuid4(), "Trip")
        self.state = (LedgerState().with_(self.expense, self.food, self.groceries, self.coffee, self.fun)
                      .with_(self.trip))

    def with_goal(self, category, amount, per=M):
        """The state with a goal on a category, and the goal."""
        goal = CategoryGoalRecord(category.id, dec(amount), per)
        self.state = self.state.with_(goal)
        return goal

    def with_group_goal(self, group, amount, per=None):
        """The state with a goal on a group, and the goal."""
        goal = GroupGoalRecord(group.id, dec(amount), per)
        self.state = self.state.with_(goal)
        return goal


class TestTheRecords(TestCase):
    def test_a_goal_on_a_category_always_has_a_unit(self):
        goal = CategoryGoalRecord(uuid4(), dec("500"), M)
        self.assertIs(M, goal.per)

    def test_a_goal_on_a_group_may_have_none(self):
        self.assertIsNone(GroupGoalRecord(uuid4(), dec("500"), None).per)

    def test_the_units_use_the_names_of_the_calendar_periods(self):
        from budgie.analysis.aggregate import Period
        self.assertEqual({"weekly", "monthly", "quarterly", "yearly"}, {u.value for u in GoalUnit})
        for unit in GoalUnit:
            self.assertEqual(unit.value, Period(unit.value).value)

    def test_units_are_ranked_from_the_shortest_and_a_total_comes_first(self):
        self.assertEqual([None, W, M, Q, Y], sorted([Y, None, Q, W, M], key=unit_rank, reverse=False))


class TestTheIdentity(GoalCase):
    """One goal for a category and one for a group and unit, by construction: the id is what the goal is set on."""

    def test_the_id_of_a_category_goal_is_set_when_it_is_built_and_does_not_depend_on_amount_or_unit(self):
        a = CategoryGoalRecord(self.food.id, dec("5"), M)
        self.assertTrue(a.id.assigned)
        self.assertEqual(a.id, CategoryGoalRecord(self.food.id, dec("9000"), Y).id)
        self.assertNotEqual(a.id, CategoryGoalRecord(self.fun.id, dec("5"), M).id)

    def test_the_id_of_a_group_goal_depends_on_the_group_and_the_unit_and_not_on_the_amount(self):
        a = GroupGoalRecord(self.trip.id, dec("5"), M)
        self.assertEqual(a.id, GroupGoalRecord(self.trip.id, dec("500"), M).id)
        self.assertNotEqual(a.id, GroupGoalRecord(self.trip.id, dec("5"), Y).id)
        self.assertNotEqual(a.id, GroupGoalRecord(self.trip.id, dec("5"), None).id)
        self.assertNotEqual(GroupGoalRecord(self.trip.id, dec("5"), None).id, GroupGoalRecord(uuid4(), dec("5"), None).id)

    def test_the_two_types_never_share_an_id(self):
        shared = uuid4()
        self.assertNotEqual(CategoryGoalRecord(shared, dec("5"), M).id, GroupGoalRecord(shared, dec("5"), M).id)

    def test_the_ids_are_the_same_in_every_process(self):
        """Derived from the namespaces and the ids alone, never from hashing or from the order of anything."""
        probe = (
            "from decimal import Decimal; from uuid import UUID\n"
            "from budgie.ledger.records.goals import CategoryGoalRecord, GoalUnit, GroupGoalRecord\n"
            "c, g = UUID(int=1), UUID(int=2)\n"
            "print(CategoryGoalRecord(c, Decimal(1), GoalUnit.WEEK).id)\n"
            "print(*(GroupGoalRecord(g, Decimal(1), per).id for per in (None, *GoalUnit)), sep='\\n')\n")
        seen = set()
        for seed in ("0", "1", "random"):
            run = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, check=True,
                                 env={**os.environ, "PYTHONHASHSEED": seed, "BUDGIE_SETTINGS_FILE": os.devnull})
            seen.add(run.stdout)
        self.assertEqual(1, len(seen), seen)
        (lines,) = seen
        c, g = UUID(int=1), UUID(int=2)
        ids = [str(CategoryGoalRecord(c, dec("1"), W).id)] + [str(GroupGoalRecord(g, dec("1"), per).id) for per in (None, *GoalUnit)]
        self.assertEqual(ids, lines.split())

    def test_the_ids_are_pinned(self):
        """A derived id is stored in files: a change of a namespace, of the order of the identity or of its notation
        changes it. These values never change."""
        c, g = UUID(int=1), UUID(int=2)
        self.assertEqual("43774047-b52e-5c81-bcb6-3494daaadb82", str(CategoryGoalRecord(c, dec("1"), W).id))
        self.assertEqual("3f32f9a7-9223-513b-9fe9-fa8f513e611b", str(GroupGoalRecord(g, dec("1"), None).id))
        self.assertEqual("48113c19-e111-5372-902a-bc7cef9c9862", str(GroupGoalRecord(g, dec("1"), M).id))

    def test_the_ids_follow_the_documented_notation(self):
        """uuid5 of the namespace of the type and a JSON array: a reference as [namespace of its type, id], an enum member as
        [namespace of the enum, member name], nothing as null. Written out here, not taken from the kernel."""
        import json
        from uuid import uuid5
        from budgie.ledger.schema import NAMESPACES
        c, g = UUID(int=1), UUID(int=2)

        def canonical(*items):
            return json.dumps(list(items), separators=(",", ":"))

        self.assertEqual(uuid5(NAMESPACES["category_goal"], canonical([str(NAMESPACES["category"]), str(c)])),
                         CategoryGoalRecord(c, dec("1"), W).id)
        group = [str(NAMESPACES["group"]), str(g)]
        self.assertEqual(uuid5(NAMESPACES["group_goal"], canonical(group, None)), GroupGoalRecord(g, dec("1"), None).id)
        self.assertEqual(uuid5(NAMESPACES["group_goal"], canonical(group, [str(NAMESPACES["goal_unit"]), "MONTH"])),
                         GroupGoalRecord(g, dec("1"), M).id)

    def test_the_validator_of_data_checks_the_goal_ids_of_the_ledger_schema_from_its_manifest(self):
        """The check that runs over data with no classes (a migration's) derives the same ids, a total included."""
        from budgie.graph.datacheck import validate_data
        from budgie.graph.encoding import codec_of
        from budgie.graph.manifest import build_manifest
        self.with_goal(self.food, "500")
        for per in (None, M, Y):
            self.with_group_goal(self.trip, "9000", per)
        codec, graph = codec_of(BUDGIE), self.state.graph
        data: dict = {}
        for cls in BUDGIE.types:
            for record in graph.all(cls).values():
                data.setdefault(BUDGIE.name_of(cls), {})[str(record.id)] = codec.encode_fields(record, graph.index.kind_of)
        manifest = build_manifest(BUDGIE, 1)
        self.assertEqual((), validate_data(manifest, data))
        total = next(key for key, fields in data["group_goal"].items() if fields["per"] is None)
        data["group_goal"][total]["per"] = "WEEK"
        self.assertTrue(validate_data(manifest, data))

    def test_the_fast_derivation_equals_the_plain_one_for_every_unit(self):
        from budgie.graph.identity import derive_id_reference
        rng = random.Random(7)
        for _ in range(200):
            category, group = Id(UUID(int=rng.getrandbits(128)), CategoryRecord), Id(UUID(int=rng.getrandbits(128)), GroupRecord)
            for record in (CategoryGoalRecord(category, dec("1"), rng.choice(list(GoalUnit))),
                           GroupGoalRecord(group, dec("1"), rng.choice([None, *GoalUnit]))):
                self.assertEqual(derive_id_reference(BUDGIE, record), record.id)
                self.assertEqual(BUDGIE.derive_id(record), record.id)

    def test_a_second_goal_for_a_category_replaces_the_first_whatever_it_says(self):
        first = self.with_goal(self.food, "500", M)
        state = self.state.with_(CategoryGoalRecord(self.food.id, dec("9000"), Y))
        self.assertEqual(1, len(state.category_goals))
        self.assertEqual((first.id, dec("9000"), Y), (state.category_goals[first.id].id, state.category_goals[first.id].amount,
                                                       state.category_goals[first.id].per))

    def test_two_goals_for_a_category_in_one_write_are_a_misuse_not_a_state(self):
        a, b = CategoryGoalRecord(self.food.id, dec("1"), M), CategoryGoalRecord(self.food.id, dec("2"), Y)
        with self.assertRaises(LedgerMisused):
            self.state.with_(a, b)
        with self.assertRaises(LedgerMisused):
            LedgerState.load([self.expense, self.food, a, b])

    def test_two_goals_for_a_group_and_unit_in_one_write_are_a_misuse_and_two_units_are_fine(self):
        a, b = GroupGoalRecord(self.trip.id, dec("1"), M), GroupGoalRecord(self.trip.id, dec("2"), M)
        with self.assertRaises(LedgerMisused):
            self.state.with_(a, b)
        state = self.state.with_(a, GroupGoalRecord(self.trip.id, dec("2"), Y), GroupGoalRecord(self.trip.id, dec("3"), None))
        self.assertEqual(3, len(state.group_goals))
        self.assertEqual(1, len(LedgerState.load([self.trip, a]).group_goals))

    def test_a_goal_that_arrives_with_an_id_that_is_not_its_own_is_refused_whole(self):
        """What a file with a goal copied under a new id is: the id must be the one its target derives."""
        foreign = CategoryGoalRecord(self.food.id, dec("1"), M, id=Id.new(CategoryGoalRecord))
        for build in (lambda: self.state.with_(foreign), lambda: LedgerState.load([self.expense, self.food, foreign])):
            with self.assertRaises(LedgerMisused):
                build()
        other = GroupGoalRecord(self.trip.id, dec("1"), W, id=Id.new(GroupGoalRecord))
        with self.assertRaises(LedgerMisused):
            self.state.with_(other)


class TestTheAmount(GoalCase):
    """A bad amount is refused by the kernel's check at the commit, in the sentence a person reads."""

    def test_the_record_can_be_built_and_the_commit_refuses_it(self):
        for bad in ("0", "-5", "NaN", "Infinity", "-Infinity"):
            for goal in (CategoryGoalRecord(self.food.id, dec(bad), M), GroupGoalRecord(self.trip.id, dec(bad), None)):
                with self.subTest(bad=bad, goal=type(goal).__name__), self.assertRaises(LedgerRefused) as caught:
                    self.state.with_(goal)
                (violation,) = caught.exception.violations
                self.assertIsInstance(violation, GoalInvalid)
                self.assertEqual(f"a goal needs a positive amount, got {dec(bad)}", violation.render())

    def test_the_smallest_positive_amount_is_fine(self):
        state = self.state.with_(CategoryGoalRecord(self.food.id, dec("0.01"), M))
        self.assertEqual(dec("0.01"), goal_of(state, self.food.id).amount)

    def test_a_bad_amount_that_arrives_in_a_load_is_the_same_sentence(self):
        with self.assertRaises(LedgerRefused) as caught:
            LedgerState.load([self.expense, self.food, CategoryGoalRecord(self.food.id, dec("-1"), M)])
        self.assertEqual("a goal needs a positive amount, got -1", caught.exception.violations[0].render())


class TestTheStore(GoalCase):
    def test_a_goal_needs_its_category(self):
        with self.assertRaises(ValueError):
            self.state.with_(CategoryGoalRecord(uuid4(), dec("5"), M))

    def test_a_goal_needs_its_group(self):
        with self.assertRaises(ValueError):
            self.state.with_(GroupGoalRecord(uuid4(), dec("5"), None))

    def test_a_goal_can_come_with_its_category_in_one_batch(self):
        extra = CategoryRecord(uuid4(), "Extra", self.expense.id)
        goal = CategoryGoalRecord(extra.id, dec("5"), M)
        state = self.state.with_(extra, goal)
        self.assertEqual(goal, state.category_goals[goal.id])

    def test_writing_the_same_goal_again_changes_nothing(self):
        goal = self.with_goal(self.food, "500")
        self.assertIs(self.state, self.state.with_(goal))

    def test_a_goal_is_replaced_by_id(self):
        goal = self.with_goal(self.food, "500")
        state = self.state.with_(CategoryGoalRecord(self.food.id, dec("600"), M))
        self.assertEqual(dec("600"), state.category_goals[goal.id].amount)
        self.assertEqual(1, len(state.category_goals))

    def test_the_two_stores_are_apart(self):
        category_goal = self.with_goal(self.food, "500")
        group_goal = self.with_group_goal(self.trip, "9000")
        self.assertEqual({category_goal.id}, set(self.state.category_goals))
        self.assertEqual({group_goal.id}, set(self.state.group_goals))

    def test_deleting_a_category_deletes_its_goal(self):
        goal = self.with_goal(self.coffee, "50")
        self.assertNotIn(goal.id, self.state.without(self.coffee.id).category_goals)

    def test_deleting_a_category_deletes_the_goals_of_its_subtree(self):
        under = self.with_goal(self.groceries, "300")
        above = self.with_goal(self.expense, "2000")
        state = self.state.without(self.food.id)
        self.assertNotIn(under.id, state.category_goals)
        self.assertIn(above.id, state.category_goals)

    def test_deleting_a_group_deletes_its_goals_of_every_unit(self):
        goals = [self.with_group_goal(self.trip, "9000"), self.with_group_goal(self.trip, "700", M)]
        state = self.state.without(self.trip.id)
        for goal in goals:
            self.assertNotIn(goal.id, state.group_goals)
        self.assertEqual(0, len(state.group_goals))

    def test_other_goals_stay(self):
        keep = self.with_goal(self.fun, "100")
        self.with_goal(self.coffee, "50")
        self.assertIn(keep.id, self.state.without(self.coffee.id).category_goals)

    def test_a_delete_of_a_goal_deletes_only_that_goal(self):
        goal = self.with_goal(self.food, "500")
        group_goal = self.with_group_goal(self.trip, "9000")
        state = self.state.without(goal.id, Id.new(CategoryGoalRecord))
        self.assertEqual({}, dict(state.category_goals))
        self.assertEqual({group_goal.id}, set(state.group_goals))
        self.assertEqual(set(self.state.categories), set(state.categories))
        self.assertIs(state, state.without(goal.id))

    def test_an_undo_of_a_category_delete_brings_the_very_goal_back(self):
        goal = self.with_goal(self.coffee, "50")
        deleted = self.state.without(self.coffee.id)
        restored = diff(deleted, self.state)
        self.assertEqual(set(self.state.category_goals), set(restored.category_goals.added))
        self.assertIs(goal, restored.category_goals.added[goal.id])      # the same object: nothing was copied
        self.assertIs(self.state.category_goals[goal.id], goal)

    def test_an_undo_of_a_group_delete_brings_every_goal_back(self):
        a, b = self.with_group_goal(self.trip, "9000"), self.with_group_goal(self.trip, "700", M)
        deleted = self.state.without(self.trip.id)
        restored = diff(deleted, self.state)
        self.assertEqual({a.id, b.id}, set(restored.group_goals.added))
        self.assertIs(a, restored.group_goals.added[a.id])
        self.assertIs(b, restored.group_goals.added[b.id])

    def test_the_index_lists_goals_by_category_and_by_group(self):
        a = self.with_goal(self.food, "500")
        c = self.with_group_goal(self.trip, "9000")
        d = self.with_group_goal(self.trip, "700", M)
        self.assertEqual({a.id}, set(self.state.index.goals_for_category(self.food.id)))
        self.assertEqual({c.id, d.id}, set(self.state.index.goals_for_group(self.trip.id)))
        self.assertEqual(set(), set(self.state.index.goals_for_category(self.fun.id)))
        self.state.verify_index()

    def test_the_index_follows_a_goal_that_changes_its_unit_and_stays_whole(self):
        goal = self.with_goal(self.food, "500")
        self.state.index                                          # build it, so the next edits carry it forward
        changed = self.state.with_(CategoryGoalRecord(self.food.id, dec("500"), Y))
        self.assertEqual({goal.id}, set(changed.index.goals_for_category(self.food.id)))
        changed.verify_index()
        changed.without(self.food.id).verify_index()


class TestTheDiffAndTheHistory(GoalCase):
    def test_the_diff_and_the_history_name_goals_of_either_type(self):
        goal = self.with_goal(self.food, "500")
        changes = diff(LedgerState(), self.state)
        self.assertEqual({goal.id}, set(changes.goals.added))
        self.assertIn("+1 goal", describe_diff(changes))
        self.assertTrue(changes)
        self.assertIn("category_goals +1", changes.summary())

    def test_goals_of_both_types_are_counted_together(self):
        self.with_goal(self.food, "500")
        self.with_goal(self.fun, "100")
        self.with_group_goal(self.trip, "9000")
        changes = diff(LedgerState(), self.state)
        self.assertEqual("+3 goals", [part for part in describe_diff(changes).split(", ") if "goal" in part][0])
        self.assertEqual(3, len(changes.goals.added))

    def test_a_goal_of_one_type_alone_reads_the_same_way(self):
        self.with_group_goal(self.trip, "9000")
        self.assertEqual(["+1 goal"], [p for p in describe_diff(diff(LedgerState(), self.state)).split(", ") if "goal" in p])

    def test_a_change_of_the_unit_of_a_category_goal_is_one_goal_changed(self):
        before = self.with_goal(self.food, "500", M)
        earlier = self.state
        later = set_category_goal(self.food.id, dec("500"), Y)(self.state)
        changes = diff(earlier, later)
        self.assertEqual(([], [], [before.id]), (list(changes.goals.added), list(changes.goals.removed), list(changes.goals.changed)))
        self.assertEqual("~1 goal", describe_diff(changes))

    def test_a_change_of_the_unit_of_a_group_goal_is_another_goal(self):
        """The unit is part of what the goal is: the goal of the month goes, the goal of the year comes."""
        monthly = self.with_group_goal(self.trip, "700", M)
        earlier = self.state
        later = remove_goal(monthly.id)(self.state).with_(GroupGoalRecord(self.trip.id, dec("700"), Y))
        changes = diff(earlier, later)
        self.assertEqual(([GroupGoalRecord(self.trip.id, dec("700"), Y).id], [monthly.id], []),
                         (list(changes.goals.added), list(changes.goals.removed), list(changes.goals.changed)))
        self.assertEqual("+1 goal, -1 goal", describe_diff(changes))

    def test_deleting_a_category_with_a_goal_says_so(self):
        self.with_goal(self.coffee, "50")
        self.with_group_goal(self.trip, "9000")
        self.assertIn("-1 goal", describe_diff(diff(self.state, self.state.without(self.coffee.id))))
        self.assertIn("-2 goals", describe_diff(diff(self.state, LedgerState())))


class TestChanges(GoalCase):
    def test_a_goal_is_set_on_a_category(self):
        state = set_category_goal(self.food.id, dec("500"), M)(self.state)
        goal = goal_of(state, self.food.id)
        self.assertEqual((dec("500"), M), (goal.amount, goal.per))

    def test_setting_it_again_edits_the_amount_and_keeps_the_goal(self):
        first = set_category_goal(self.food.id, dec("500"), M)(self.state)
        before = goal_of(first, self.food.id)
        second = set_category_goal(self.food.id, dec("650"), M)(first)
        self.assertEqual(1, len(second.category_goals))
        self.assertEqual((before.id, dec("650")), (goal_of(second, self.food.id).id, goal_of(second, self.food.id).amount))

    def test_the_same_amount_changes_nothing(self):
        first = set_category_goal(self.food.id, dec("500"), M)(self.state)
        self.assertIs(first, set_category_goal(self.food.id, dec("500"), M)(first))

    def test_a_category_has_one_goal_and_setting_another_unit_changes_that_goal(self):
        first = set_category_goal(self.food.id, dec("500"), M)(self.state)
        second = set_category_goal(self.food.id, dec("5000"), Y)(first)
        goal = goal_of(second, self.food.id)
        self.assertEqual((goal_of(first, self.food.id).id, dec("5000"), Y), (goal.id, goal.amount, goal.per))
        self.assertEqual(1, len(second.category_goals))

    def test_the_unit_alone_can_change(self):
        first = set_category_goal(self.food.id, dec("500"), M)(self.state)
        second = set_category_goal(self.food.id, dec("500"), W)(first)
        self.assertIsNot(first, second)
        self.assertEqual(W, goal_of(second, self.food.id).per)

    def test_the_goal_of_another_category_is_left_alone(self):
        other = self.with_goal(self.fun, "50")
        state = set_category_goal(self.food.id, dec("200"), Q)(self.state)
        self.assertEqual(other, goal_of(state, self.fun.id))

    def test_a_category_without_a_goal_has_none(self):
        self.assertIsNone(goal_of(self.state, self.food.id))
        self.assertIsNone(goal_of(self.state, Id.new(CategoryRecord)))

    def test_a_goal_on_an_unknown_category_is_refused_when_the_change_runs(self):
        change = set_category_goal(uuid4(), dec("5"), M)
        with self.assertRaises(ValueError):
            change(self.state)

    def test_a_bad_amount_is_refused_at_once_in_the_sentence_of_the_ledger(self):
        for build in (lambda amount: set_category_goal(self.food.id, amount, M),
                      lambda amount: set_group_goal(self.trip.id, amount)):
            for bad in ("0", "-1", "NaN", "Infinity"):
                with self.subTest(bad=bad), self.assertRaises(LedgerRefused) as caught:
                    build(dec(bad))
                (violation,) = caught.exception.violations
                self.assertIsInstance(violation, GoalInvalid)
                self.assertEqual(f"a goal needs a positive amount, got {dec(bad)}", violation.render())

    def test_a_group_goal_with_a_unit_and_one_without(self):
        state = set_group_goal(self.trip.id, dec("9000"))(self.state)
        state = set_group_goal(self.trip.id, dec("700"), M)(state)
        self.assertEqual([None, M], [g.per for g in goals_on_group(state, self.trip.id)])

    def test_the_goals_of_a_group_are_ordered_a_total_first_then_by_unit(self):
        state = self.state
        for per in (Y, M, None, W, Q):
            state = set_group_goal(self.trip.id, dec("1"), per)(state)
        self.assertEqual([None, W, M, Q, Y], [g.per for g in goals_on_group(state, self.trip.id)])

    def test_setting_a_group_goal_again_edits_it(self):
        first = set_group_goal(self.trip.id, dec("9000"))(self.state)
        second = set_group_goal(self.trip.id, dec("9500"))(first)
        self.assertEqual(1, len(second.group_goals))
        self.assertEqual(dec("9500"), goals_on_group(second, self.trip.id)[0].amount)
        self.assertEqual(goals_on_group(first, self.trip.id)[0].id, goals_on_group(second, self.trip.id)[0].id)

    def test_the_goal_of_a_group_for_a_unit_is_found_by_the_unit(self):
        state = set_group_goal(self.trip.id, dec("700"), M)(set_group_goal(self.trip.id, dec("9000"))(self.state))
        self.assertEqual(dec("700"), group_goal_of(state, self.trip.id, M).amount)
        self.assertEqual(dec("9000"), group_goal_of(state, self.trip.id, None).amount)
        self.assertIsNone(group_goal_of(state, self.trip.id, Y))

    def test_a_goal_is_removed(self):
        goal = self.with_goal(self.food, "500")
        self.assertEqual({}, dict(remove_goal(goal.id)(self.state).category_goals))

    def test_a_goal_on_a_group_is_removed(self):
        goal = self.with_group_goal(self.trip, "500", W)
        self.assertEqual({}, dict(remove_goal(goal.id)(self.state).group_goals))

    def test_removing_what_is_not_there_changes_nothing(self):
        self.assertIs(self.state, remove_goal(Id.new(CategoryGoalRecord))(self.state))
        self.assertIs(self.state, remove_goal(Id.new(GroupGoalRecord))(self.state))


class TestTheGoalsThatLimit(GoalCase):
    """Which goals hold a goal down. How much they let through depends on the span: see ``tests/analysis``."""

    def test_a_goal_with_nothing_above_it_is_limited_by_nothing(self):
        goal = self.with_goal(self.food, "500")
        self.assertEqual((), limiting_goals(self.state, goal))

    def test_a_goal_is_limited_by_the_goal_of_its_parent(self):
        parent = self.with_goal(self.food, "500")
        child = self.with_goal(self.groceries, "800")
        self.assertEqual((parent,), limiting_goals(self.state, child))

    def test_the_parent_is_not_limited_by_its_children(self):
        parent = self.with_goal(self.food, "500")
        self.with_goal(self.groceries, "100")
        self.assertEqual((), limiting_goals(self.state, parent))

    def test_the_amount_that_was_typed_stays_in_the_record(self):
        self.with_goal(self.food, "500")
        child = self.with_goal(self.groceries, "800")
        self.assertEqual(dec("800"), self.state.category_goals[child.id].amount)

    def test_a_goal_above_limits_over_a_category_with_no_goal_and_the_nearest_comes_first(self):
        top = self.with_goal(self.expense, "1000")
        child = self.with_goal(self.groceries, "900")
        self.assertEqual((top,), limiting_goals(self.state, child))
        near = self.with_goal(self.food, "400")
        self.assertEqual((near, top), limiting_goals(self.state, child))

    def test_a_goal_of_another_unit_limits_too(self):
        parent = self.with_goal(self.food, "100", Y)
        child = self.with_goal(self.groceries, "400", M)
        self.assertEqual((parent,), limiting_goals(self.state, child))

    def test_a_sibling_does_not_limit_a_category(self):
        self.with_goal(self.fun, "10")
        goal = self.with_goal(self.food, "500")
        self.assertEqual((), limiting_goals(self.state, goal))


class TestAgainstAPlainModel(GoalCase):
    """Random edits of goals, checked after each step against two plain dictionaries."""

    def test_random_edits_agree_with_a_dictionary_model(self):
        rng = random.Random(20261223)
        categories = [self.expense, self.food, self.groceries, self.coffee, self.fun]
        groups = [self.trip, GroupRecord(uuid4(), "Condo"), GroupRecord(uuid4(), "Moves")]
        state = self.state.with_(*groups[1:])
        by_category: dict[UUID, tuple[Decimal, GoalUnit]] = {}
        by_group: dict[tuple[UUID, GoalUnit | None], Decimal] = {}
        ids: dict[object, UUID] = {}              # the id each goal had when it first appeared: edits must keep it
        for step in range(600):
            action = rng.choice(["set_category", "set_category", "set_group", "set_group", "remove", "delete_category",
                                 "delete_group", "restore"])
            amount = dec(str(rng.randint(1, 5000)))
            if action == "set_category":
                category, per = rng.choice(categories), rng.choice(list(GoalUnit))
                if category.id in state.categories:
                    state = set_category_goal(category.id, amount, per)(state)
                    by_category[category.id] = (amount, per)
            elif action == "set_group":
                group, per = rng.choice(groups), rng.choice([None, *GoalUnit])
                if group.id in state.groups:
                    state = set_group_goal(group.id, amount, per)(state)
                    by_group[(group.id, per)] = amount
            elif action == "remove":
                if by_category and rng.random() < 0.5:
                    key = rng.choice(sorted(by_category, key=str))
                    state = remove_goal(goal_of(state, key).id)(state)
                    del by_category[key]
                elif by_group:
                    key2 = rng.choice(sorted(by_group, key=str))
                    state = remove_goal(group_goal_of(state, *key2).id)(state)
                    del by_group[key2]
            elif action == "delete_category":
                victim = rng.choice(categories[1:])
                if victim.id in state.categories:
                    below = {victim.id} | {c.id for c in categories if c.parent_id == victim.id}
                    state = state.without(victim.id)
                    for gone in below:
                        by_category.pop(gone, None)
            elif action == "delete_group":
                victim_group = rng.choice(groups)
                if victim_group.id in state.groups:
                    state = state.without(victim_group.id)
                    for key3 in [k for k in by_group if k[0] == victim_group.id]:
                        del by_group[key3]
            else:                                                          # bring back whatever was deleted
                state = state.with_(*[c for c in categories if c.id not in state.categories],
                                    *[g for g in groups if g.id not in state.groups])
            self.assertEqual(by_category, {g.category_id: (g.amount, g.per) for g in state.category_goals.values()}, step)
            self.assertEqual(by_group, {(g.group_id, g.per): g.amount for g in state.group_goals.values()}, step)
            for category_id, (value, unit) in by_category.items():
                found = goal_of(state, category_id)
                self.assertEqual((value, unit), (found.amount, found.per))
                self.assertEqual(ids.setdefault(category_id, found.id), found.id)
            for (group_id, per), value in by_group.items():
                self.assertEqual(value, group_goal_of(state, group_id, per).amount)
            if step % 25 == 0:
                state.verify_index()
        state.verify_index()
