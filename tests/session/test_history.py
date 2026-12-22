"""The undo history of a session: its entries, the wording of a diff, and jumping through it."""
from datetime import timedelta, timezone
from datetime import datetime
from unittest import TestCase
from uuid import uuid4

from budgie.ledger.diff import diff
from budgie.session.history import DEFAULT_LABEL, describe_diff
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord
from budgie.ledger.records.person import PersonRecord
from budgie.session.session import Session
from budgie.ledger.state import LedgerState


def person(name: str) -> PersonRecord:
    return PersonRecord(uuid4(), name, "#123456")


def add(name: str):
    """A change that adds one person; returns the change and the person."""
    record = person(name)
    return (lambda s: s.with_persons([record])), record


class TestDescribeDiff(TestCase):
    def test_nothing_changed(self):
        state = LedgerState()
        self.assertEqual("no changes", describe_diff(diff(state, state)))

    def test_one_is_singular_and_many_are_plural(self):
        one = LedgerState().with_persons([person("a")])
        two = one.with_persons([person("b"), person("c")])
        self.assertEqual("+1 person", describe_diff(diff(LedgerState(), one)))
        self.assertEqual("+2 persons", describe_diff(diff(one, two)))

    def test_removed_and_edited_have_their_own_signs(self):
        a = person("a")
        state = LedgerState().with_persons([a])
        renamed = state.with_persons([PersonRecord(a.id, "b", a.color)])
        self.assertEqual("~1 person", describe_diff(diff(state, renamed)))
        self.assertEqual("-1 person", describe_diff(diff(state, LedgerState())))

    def test_several_collections_are_listed_in_the_ledger_order(self):
        cat = CategoryRecord(uuid4(), "Expense", CategoryLevel.One)
        after = LedgerState().with_persons([person("a")]).with_categories([cat])
        self.assertEqual("+1 person, +1 category", describe_diff(diff(LedgerState(), after)))


class SessionCase(TestCase):
    def setUp(self) -> None:
        self.session = Session()
        self.people = {}
        for name in ("one", "two", "three"):
            change, record = add(name)
            self.people[name] = record
            self.session.apply(change, f"Add {name}")

    def labels(self, history=None):
        return [e.label for e in (history or self.session.history())]


class TestHistory(SessionCase):
    def test_entries_are_oldest_first_and_all_applied(self):
        history = self.session.history()
        self.assertEqual(["Add one", "Add two", "Add three"], self.labels())
        self.assertEqual((3, [1, 2, 3], [True] * 3), (history.applied, [e.position for e in history], [e.applied for e in history]))

    def test_an_undone_commit_stays_listed_after_the_applied_ones(self):
        self.session.undo()
        self.session.undo()
        history = self.session.history()
        self.assertEqual(["Add one", "Add two", "Add three"], self.labels(history))   # nearest redo first
        self.assertEqual((1, [True, False, False]), (history.applied, [e.applied for e in history]))

    def test_a_new_commit_drops_the_undone_ones(self):
        self.session.undo()
        change, _ = add("four")
        self.session.apply(change, "Add four")
        self.assertEqual(["Add one", "Add two", "Add four"], self.labels())

    def test_a_blank_label_gets_a_default(self):
        change, _ = add("x")
        self.session.apply(change)
        self.assertEqual(DEFAULT_LABEL, self.session.history().entries[-1].label)

    def test_each_entry_says_what_it_changed_and_when(self):
        entry = self.session.history().entries[0]
        self.assertEqual("+1 person", entry.summary)
        self.assertIsNotNone(entry.when.tzinfo)
        self.assertEqual(timezone.utc.utcoffset(None), entry.when.utcoffset())
        self.assertLess(datetime.now(timezone.utc) - entry.when, timedelta(minutes=1))

    def test_current_is_the_last_applied_entry(self):
        self.session.undo()
        self.assertEqual("Add two", self.session.history().current.label)
        self.session.jump_to(0)
        self.assertIsNone(self.session.history().current)

    def test_an_empty_session_has_an_empty_history(self):
        history = Session().history()
        self.assertEqual((0, 0), (len(history), history.applied))

    def test_states_follow_the_commits(self):
        history = self.session.history()
        self.assertIs(history.base, history.entries[0].before)
        self.assertEqual(0, len(history.state_at(0).persons))
        self.assertEqual(2, len(history.state_at(2).persons))
        self.assertIs(self.session.state, history.state_at(3))
        with self.assertRaises(IndexError):
            history.state_at(4)

    def test_previews_that_differ_only_in_time_are_equal(self):
        import dataclasses
        change, _ = add("x")
        first = Session().preview(change, "Add")
        later = dataclasses.replace(first, when=first.when + timedelta(hours=1))
        self.assertIsNotNone(first.when)
        self.assertEqual(first, later)


class TestJump(SessionCase):
    def test_back_to_the_start(self):
        self.assertEqual(-3, self.session.jump_to(0))
        self.assertEqual(0, len(self.session.state.persons))
        self.assertEqual((False, True), (self.session.can_undo, self.session.can_redo))

    def test_back_one_commit_is_the_same_as_undo(self):
        expected = Session()
        for name in ("one", "two"):
            expected.apply(lambda s, n=name: s.with_persons([self.people[n]]), name)
        self.session.jump_to(2)
        self.assertEqual(set(expected.state.persons), set(self.session.state.persons))

    def test_forward_again(self):
        latest = self.session.state
        self.session.jump_to(0)
        self.assertEqual(3, self.session.jump_to(3))
        self.assertIs(latest, self.session.state)
        self.assertFalse(self.session.can_redo)

    def test_forward_in_the_middle(self):
        self.session.jump_to(0)
        self.session.jump_to(2)
        self.assertEqual(("Add two", "Add three"), (self.session.undo_label, self.session.redo_label))
        self.assertEqual({"one", "two"}, {p.name for p in self.session.state.persons.values()})

    def test_staying_where_it_is_changes_nothing_and_tells_nobody(self):
        calls = []
        self.session.subscribe(calls.append)
        self.assertEqual(0, self.session.jump_to(3))
        self.assertEqual([], calls)

    def test_subscribers_are_told_once_for_a_long_jump(self):
        calls = []
        self.session.subscribe(calls.append)
        self.session.jump_to(0)
        self.assertEqual(1, len(calls))
        self.assertIs(self.session.state, calls[0])
        self.session.jump_to(3)
        self.assertEqual(2, len(calls))

    def test_outside_the_history_is_refused_and_nothing_moves(self):
        latest = self.session.state
        for bad in (-1, 4):
            with self.subTest(position=bad):
                with self.assertRaises(IndexError):
                    self.session.jump_to(bad)
                self.assertIs(latest, self.session.state)
                self.assertEqual((3, 3), (self.session.history().applied, len(self.session.history())))   # no half-done jump

    def test_undo_and_redo_keep_working_after_a_jump(self):
        self.session.jump_to(1)
        self.assertEqual("Add two", self.session.redo().label)
        self.assertEqual("Add two", self.session.undo().label)
        self.assertEqual("Add one", self.session.undo().label)
        self.assertIsNone(self.session.undo())

    def test_a_commit_after_a_jump_forks_the_history(self):
        self.session.jump_to(1)
        change, _ = add("fork")
        self.session.apply(change, "Add fork")
        self.assertEqual(["Add one", "Add fork"], self.labels())
        self.assertFalse(self.session.can_redo)


class TestSavedPosition(SessionCase):
    def test_the_saved_state_is_found_in_the_history(self):
        history = self.session.history()
        for position in range(4):
            with self.subTest(position=position):
                self.assertEqual(position, history.saved_position(history.state_at(position)))

    def test_a_state_not_in_the_history_is_not_found(self):
        self.assertIsNone(self.session.history().saved_position(LedgerState().with_persons([person("z")])))

    def test_the_position_follows_the_jump(self):
        saved = self.session.history().state_at(2)
        self.session.jump_to(0)
        self.assertEqual(2, self.session.history().saved_position(saved))


class TestLimit(TestCase):
    def test_the_oldest_commits_are_forgotten_and_the_base_moves_up(self):
        session = Session(max_history=2)
        for name in ("a", "b", "c"):
            change, _ = add(name)
            session.apply(change, f"Add {name}")
        history = session.history()
        self.assertEqual(["Add b", "Add c"], [e.label for e in history])
        self.assertEqual(1, len(history.base.persons))                  # what stood before "Add b"
        session.jump_to(0)
        self.assertEqual(1, len(session.state.persons))


class TestADiffIsCheapToKeep(TestCase):
    """The session keeps one diff for each step of its history, so the empty parts of a diff must not cost memory."""

    def test_every_empty_part_of_every_diff_is_the_same_object(self):
        person = PersonRecord(uuid4(), "Pat", "#112233")
        first = diff(LedgerState(), LedgerState().with_persons([person]))
        second = diff(LedgerState().with_persons([person]), LedgerState())
        empties = [part.added for part in (first.accounts, first.rules, second.accounts, second.goals)]
        empties += [part.changed for part in (first.persons, first.accounts, second.persons)]
        empties += [first.accounts.removed, second.categories.changed]
        self.assertEqual(1, len({id(each) for each in empties}))
        self.assertEqual({}, dict(empties[0]))

    def test_the_shared_empty_part_cannot_be_changed(self):
        empty = diff(LedgerState(), LedgerState()).persons.added
        with self.assertRaises(TypeError):
            empty["x"] = 1                       # type: ignore[index]
