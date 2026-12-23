"""Saving asks the graph what changed since the last save, so it must be right whichever way the session moved.

Forwards through edits, backwards through undo, across a jump, after a long run whose old versions were dropped, and
into a new file: the file always holds exactly the state it was given, and writes only what differs.
"""
import dataclasses
import gc
import tempfile
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from budgie.graph import diff
from budgie.ledger.ids import Id
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.person import PersonRecord
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.state import LedgerState
from budgie.project import ProjectFile
from budgie.session.session import Session

from tests.ledger.test_write_methods import contents


class SaveCase(TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        pat = PersonRecord(Id.new(PersonRecord), "Pat", "#123456")
        account = AccountRecord(Id.new(AccountRecord), "Main", AccountType.CHECKING, owner_id=pat.id)
        when = datetime(2026, 1, 5, tzinfo=timezone.utc)
        self.rows = [TransactionRecord(Id.new(TransactionRecord), account.id, when, Decimal(-n), f"row {n}") for n in range(1, 21)]
        self.state = LedgerState().with_(pat, account, *self.rows)
        self.project = ProjectFile.create(self.folder / "a.budgie", self.state)

    def edit(self, n: int):
        """A change that rewrites the notes of one row."""
        row = self.rows[n % len(self.rows)]
        return lambda s: s.with_(dataclasses.replace(s.transactions[row.id], notes=f"note {n}"))

    def reopened(self, path: Path | None = None) -> LedgerState:
        return ProjectFile.open(path or self.project.path)[1]

    def assertSaved(self, state: LedgerState) -> None:
        """The file holds exactly ``state``."""
        self.assertEqual(contents(state), contents(self.reopened()))


class TestForwards(SaveCase):
    def test_one_edit_writes_one_row(self):
        session = Session(self.state)
        session.apply(self.edit(1), "Edit")
        result = self.project.save(session.state)
        self.assertEqual((0, 1, 0), (result.inserted, result.updated, result.deleted))
        self.assertSaved(session.state)

    def test_a_paused_autosave_saves_everything_made_meanwhile(self):
        session = Session(self.state)
        for n in range(30):
            session.apply(self.edit(n), f"Edit {n}")
        session.apply(lambda s: s.without(self.rows[0].id), "Delete")
        session.apply(lambda s: s.with_(dataclasses.replace(self.rows[0], id=Id.new(TransactionRecord))), "Add")
        with patch("budgie.graph.diff.diff", side_effect=AssertionError("fell back to the structural diff")):
            result = self.project.save(session.state)
        self.assertEqual((1, 19, 1), (result.inserted, result.updated, result.deleted))
        self.assertSaved(session.state)

    def test_an_edit_and_its_reversal_write_nothing(self):
        session = Session(self.state)
        original = self.state.transactions[self.rows[2].id]
        session.apply(self.edit(2), "Edit")
        session.apply(lambda s: s.with_(original), "Back")
        before = self.project._container.revision
        self.assertEqual(0, self.project.save(session.state).written)
        self.assertEqual(before, self.project._container.revision)
        self.assertSaved(session.state)


class TestBackwards(SaveCase):
    def test_a_save_after_undo_goes_back_to_what_was_saved_earlier(self):
        session = Session(self.state)
        for n in range(4):
            session.apply(self.edit(n), f"Edit {n}")
        self.project.save(session.state)
        session.undo()
        session.undo()
        with patch("budgie.graph.diff.diff", side_effect=AssertionError("fell back to the structural diff")):
            result = self.project.save(session.state)
        self.assertEqual(2, result.updated)
        self.assertSaved(session.state)

    def test_a_save_after_a_jump_across_many_steps(self):
        session = Session(self.state)
        for n in range(12):
            session.apply(self.edit(n), f"Edit {n}")
        self.project.save(session.state)
        session.jump_to(3)
        with patch("budgie.graph.diff.diff", side_effect=AssertionError("fell back to the structural diff")):
            self.project.save(session.state)
        self.assertSaved(session.state)
        session.jump_to(0)
        self.project.save(session.state)
        self.assertEqual(contents(self.state), contents(self.reopened()))
        session.jump_to(12)
        self.project.save(session.state)
        self.assertSaved(session.state)

    def test_undo_then_a_new_edit_then_save_crosses_a_fork(self):
        session = Session(self.state)
        for n in range(3):
            session.apply(self.edit(n), f"Edit {n}")
        self.project.save(session.state)
        session.undo()
        session.undo()
        session.apply(self.edit(10), "Another")
        self.project.save(session.state)
        self.assertSaved(session.state)


class TestWhenTheChainIsGone(SaveCase):
    def test_a_long_run_with_a_short_history_still_saves_the_right_rows(self):
        session = Session(self.state, max_history=2)
        for n in range(40):
            session.apply(self.edit(n), f"Edit {n}")
        gc.collect()
        with patch("budgie.graph.diff.diff", wraps=diff) as spy:
            self.project.save(session.state)
        self.assertEqual(1, spy.call_count)       # the versions between are gone: the structural diff answers
        self.assertSaved(session.state)


class TestSaveAs(SaveCase):
    def test_save_as_after_a_jump_holds_the_state_it_was_given(self):
        session = Session(self.state)
        for n in range(6):
            session.apply(self.edit(n), f"Edit {n}")
        session.jump_to(2)
        moved = self.project.save_as(self.folder / "b.budgie", session.state)
        self.assertEqual(contents(session.state), contents(self.reopened(moved.path)))
        session.apply(self.edit(9), "Later")
        moved.save(session.state)
        self.assertEqual(contents(session.state), contents(self.reopened(moved.path)))
