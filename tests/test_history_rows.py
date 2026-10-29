"""What the history panel, the drop-downs and the undo note say."""
from datetime import datetime, timedelta, timezone
from unittest import TestCase
from uuid import uuid4

from budgie.gui.logic.history_rows import (
    MENU_LIMIT, START_DETAIL, START_TITLE, RowKind, history_rows, menu_rows, relative_time, step_note,
)
from budgie.ledger.records.person import PersonRecord
from budgie.session.session import Session

NOW = datetime(2026, 10, 25, 12, 0, tzinfo=timezone.utc)


def ago(**delta) -> datetime:
    return NOW - timedelta(**delta)


class TestRelativeTime(TestCase):
    def test_wording_grows_with_the_age(self):
        cases = [
            (timedelta(seconds=3), "just now"),
            (timedelta(seconds=42), "42 s ago"),
            (timedelta(minutes=5, seconds=30), "5 min ago"),
            (timedelta(hours=3, minutes=20), "3 h ago"),
        ]
        for age, text in cases:
            with self.subTest(age=age):
                self.assertEqual(text, relative_time(NOW - age, NOW))

    def test_a_day_or_more_gives_yesterday_then_the_date(self):
        local_noon = datetime(2026, 10, 25, 12, 0).astimezone()
        self.assertEqual("yesterday", relative_time(local_noon - timedelta(days=1), local_noon))
        self.assertEqual("2026-10-22", relative_time(local_noon - timedelta(days=3), local_noon))

    def test_unknown_and_future_times(self):
        self.assertEqual("", relative_time(None, NOW))
        self.assertEqual("just now", relative_time(NOW + timedelta(minutes=5), NOW))


def session_with(*labels: str) -> Session:
    session = Session()
    for label in labels:
        person = PersonRecord(uuid4(), label, "#123456")
        session.apply(lambda s, p=person: s.with_persons([p]), label)
    return session


class TestHistoryRows(TestCase):
    def test_nothing_done_gives_no_rows(self):
        self.assertEqual([], history_rows(Session().history(), None, NOW))

    def test_newest_first_ending_with_the_start(self):
        rows = history_rows(session_with("A", "B", "C").history(), None, NOW)
        self.assertEqual(["C", "B", "A", START_TITLE], [r.title for r in rows])
        self.assertEqual([3, 2, 1, 0], [r.position for r in rows])
        self.assertEqual(START_DETAIL, rows[-1].detail)

    def test_kinds_follow_the_position_of_the_session(self):
        session = session_with("A", "B", "C")
        session.jump_to(2)
        rows = history_rows(session.history(), None, NOW)
        self.assertEqual([RowKind.UNDONE, RowKind.CURRENT, RowKind.APPLIED, RowKind.START], [r.kind for r in rows])

    def test_at_the_start_every_commit_is_undone(self):
        session = session_with("A", "B")
        session.jump_to(0)
        kinds = [r.kind for r in history_rows(session.history(), None, NOW)]
        self.assertEqual([RowKind.UNDONE, RowKind.UNDONE, RowKind.START], kinds)

    def test_only_the_saved_position_is_marked(self):
        history = session_with("A", "B", "C").history()
        for saved in (0, 1, 2, 3):
            with self.subTest(saved=saved):
                rows = history_rows(history, saved, NOW)
                self.assertEqual([saved], [r.position for r in rows if r.saved])
        self.assertEqual([], [r for r in history_rows(history, None, NOW) if r.saved])

    def test_the_detail_gives_the_change_and_its_age(self):
        row = history_rows(session_with("A").history(), None, datetime.now(timezone.utc))[0]
        self.assertEqual("+1 person · just now", row.detail)

    def test_the_detail_has_no_dangling_separator_without_a_time(self):
        import dataclasses
        history = session_with("A").history()
        timeless = dataclasses.replace(history, entries=tuple(dataclasses.replace(e, when=None) for e in history.entries))
        self.assertEqual("+1 person", history_rows(timeless, None, NOW)[0].detail)


class TestMenuRows(TestCase):
    def test_undo_lists_applied_commits_newest_first_and_jumps_to_before_each(self):
        rows = menu_rows(session_with("A", "B", "C").history(), redo=False, now=NOW)
        self.assertEqual([("C", 2), ("B", 1), ("A", 0)], [(r.title, r.position) for r in rows])

    def test_redo_lists_undone_commits_nearest_first_and_jumps_to_after_each(self):
        session = session_with("A", "B", "C")
        session.jump_to(0)
        rows = menu_rows(session.history(), redo=True, now=NOW)
        self.assertEqual([("A", 1), ("B", 2), ("C", 3)], [(r.title, r.position) for r in rows])

    def test_each_menu_only_has_its_own_side(self):
        session = session_with("A", "B", "C")
        session.undo()
        self.assertEqual(["B", "A"], [r.title for r in menu_rows(session.history(), redo=False)])
        self.assertEqual(["C"], [r.title for r in menu_rows(session.history(), redo=True)])

    def test_the_menu_is_limited(self):
        history = session_with(*[f"step {i}" for i in range(MENU_LIMIT + 5)]).history()
        self.assertEqual(MENU_LIMIT, len(menu_rows(history, redo=False)))
        self.assertEqual(3, len(menu_rows(history, redo=False, limit=3)))

    def test_clicking_a_menu_row_does_what_it_says(self):
        session = session_with("A", "B", "C")
        undo_b = menu_rows(session.history(), redo=False)[1]      # "B": undo B and C
        session.jump_to(undo_b.position)
        self.assertEqual("A", session.undo_label)
        redo_c = menu_rows(session.history(), redo=True)[1]       # second undone: B then C
        session.jump_to(redo_c.position)
        self.assertEqual("C", session.undo_label)


class TestStepNote(TestCase):
    def test_wording(self):
        self.assertEqual("Undid: Rename", step_note("undo", "Rename"))
        self.assertEqual("Redid: Rename", step_note("redo", "Rename"))
        self.assertEqual("Went to: Import", step_note("jump", "Import"))
        self.assertEqual("Went back to the start", step_note("jump", ""))


class TestLongLabels(TestCase):
    def test_a_long_label_is_cut_with_an_ellipsis_in_every_list(self):
        long_label = "Add rule " + "x" * 120
        session = session_with(long_label)
        history = session.history()
        for title in (history_rows(history, None, NOW)[0].title, menu_rows(history, redo=False, now=NOW)[0].title):
            self.assertLessEqual(len(title), 56)
            self.assertTrue(title.endswith("…"))
        self.assertEqual(long_label, history.entries[0].label)         # the history itself keeps the whole text

    def test_a_short_label_is_untouched(self):
        self.assertEqual("Add rule", history_rows(session_with("Add rule").history(), None, NOW)[0].title)
