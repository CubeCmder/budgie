"""``Workspace``: opening and closing, saving, undo, and the events it tells (their order, and what a failing listener does)."""
from __future__ import annotations

import threading
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from budgie.app import commands
from budgie.app.events import (
    AutosaveChanged, DirtyChanged, FiltersChanged, ProjectClosed, ProjectOpened, SaveFailed, StateChanged,
)
from budgie.app.settings import MemoryMachineSettings
from budgie.app.violations import AppCode, FileUnusable, NoProjectOpen
from budgie.app.workspace import MAX_RECENT, ListenersFailed, Workspace
from budgie.ledger.state import LedgerState
from budgie.project import ProjectError, ProjectFile
from budgie.project.violations import FileRefused, NotAProjectFile
from budgie.utils.errors import Refused
from tests.app.support import Household
from tests.ledger.test_write_methods import made_in_one_commit


class Heard:
    """A listener that keeps every event, with what the workspace said about itself at that moment."""

    def __init__(self, workspace: Workspace) -> None:
        self.events: list[object] = []
        self.dirty_when_heard: list[bool] = []
        self._workspace = workspace
        workspace.subscribe(self)

    def __call__(self, event: object) -> None:
        self.events.append(event)
        self.dirty_when_heard.append(self._workspace.is_dirty)

    def of(self, kind: type) -> list[object]:
        return [e for e in self.events if isinstance(e, kind)]

    def kinds(self) -> list[type]:
        return [type(e) for e in self.events]


class TestWithNothingOpen(TestCase):
    def setUp(self) -> None:
        self.workspace = Workspace(MemoryMachineSettings())

    def test_it_says_there_is_nothing(self):
        self.assertIsNone(self.workspace.state)
        self.assertIsNone(self.workspace.path)
        self.assertIsNone(self.workspace.name)
        self.assertFalse(self.workspace.is_open)
        self.assertFalse(self.workspace.is_dirty)
        self.assertFalse(self.workspace.can_undo or self.workspace.can_redo)
        self.assertEqual(0, len(self.workspace.history().entries))
        self.assertIsNone(self.workspace.saved_position())

    def test_every_operation_that_needs_a_project_is_refused_with_a_typed_violation(self):
        change = commands.add_person("Cy", "#000000")
        calls = {
            "run": lambda: self.workspace.run(change), "preview": lambda: self.workspace.preview(change),
            "commit": lambda: self.workspace.commit(None), "undo": self.workspace.undo, "redo": self.workspace.redo,
            "jump_to": lambda: self.workspace.jump_to(0), "save": self.workspace.save,
            "settings": lambda: self.workspace.settings,
        }
        for name, call in calls.items():
            with self.subTest(name):
                with self.assertRaises(Refused) as caught:
                    call()
                (violation,) = caught.exception.violations
                self.assertIsInstance(violation, NoProjectOpen)
                self.assertEqual(AppCode.NO_PROJECT_OPEN, violation.code)

    def test_closing_nothing_is_nothing(self):
        heard = Heard(self.workspace)
        self.workspace.close()
        self.assertEqual([], heard.events)


class TestOpening(Household):
    def test_create_adds_the_suffix_and_opens(self):
        other = Workspace(MemoryMachineSettings())
        heard = Heard(other)
        other.create(self.folder / "fresh")
        self.assertEqual(self.folder / "fresh.budgie", other.path)
        self.assertEqual("fresh", other.name)
        self.assertEqual(0, len(other.state.persons))
        self.assertEqual([ProjectOpened(self.folder / "fresh.budgie")], heard.of(ProjectOpened))
        other.close()

    def test_create_over_a_file_that_exists_is_refused_and_leaves_the_open_project(self):
        before, path = self.workspace.state, self.workspace.path
        with self.assertRaises(Refused) as caught:
            self.workspace.create(self.path)
        self.assertIsInstance(caught.exception.violations[0], FileRefused)
        self.assertEqual((before, path), (self.workspace.state, self.workspace.path))

    def test_create_in_a_folder_that_is_missing_is_refused(self):
        with self.assertRaises(Refused):
            self.workspace.create(self.folder / "missing" / "p.budgie")
        self.assertEqual(self.path, self.workspace.path)

    def test_the_system_refusing_a_file_is_a_typed_violation(self):
        with patch.object(ProjectFile, "create", side_effect=PermissionError("denied")):
            with self.assertRaises(Refused) as caught:
                self.workspace.create(self.folder / "x.budgie")
        (violation,) = caught.exception.violations
        self.assertEqual((AppCode.FILE_UNUSABLE, "denied"), (violation.code, violation.reason))
        self.assertIsInstance(violation, FileUnusable)
        with patch.object(ProjectFile, "open", side_effect=OSError("disk gone")):
            with self.assertRaises(Refused) as caught:
                Workspace.read(self.path)
        self.assertIsInstance(caught.exception.violations[0], FileUnusable)

    def test_a_failed_open_leaves_the_open_project_exactly_as_it_was(self):
        self.workspace.run(commands.add_person("Cy", "#000000"))
        before, path, undo = self.workspace.state, self.workspace.path, self.workspace.undo_label
        heard = Heard(self.workspace)
        garbage = self.folder / "garbage.budgie"
        garbage.write_text("not a project")
        for target in (garbage, self.folder / "nowhere.budgie"):
            with self.subTest(target.name):
                with self.assertRaises(Refused) as caught:
                    self.workspace.open(target)
                self.assertIsInstance(caught.exception.violations[0], NotAProjectFile)
        self.assertEqual((before, path, undo), (self.workspace.state, self.workspace.path, self.workspace.undo_label))
        self.assertEqual([], heard.events)
        self.workspace.run(commands.add_person("Di", "#000000"))                 # still saving to the same file
        self.assertFalse(self.workspace.is_dirty)

    def test_read_touches_no_workspace_and_may_run_on_a_thread(self):
        other = Workspace(MemoryMachineSettings())
        found: list[object] = []
        worker = threading.Thread(target=lambda: found.append(Workspace.read(self.path)))
        worker.start()
        worker.join()
        (opened,) = found
        self.assertIsNone(other.state)
        self.assertEqual(set(self.state.persons), set(opened.state.persons))
        other.activate(opened)
        self.assertEqual(self.path, other.path)
        self.assertIs(opened.state, other.state)
        other.close()

    def test_open_replaces_the_open_project(self):
        other = self.folder / "other.budgie"
        ProjectFile.create(other)
        heard = Heard(self.workspace)
        self.workspace.open(other)
        self.assertEqual(other, self.workspace.path)
        self.assertEqual(0, len(self.workspace.state.persons))
        self.assertEqual([ProjectOpened], [type(e) for e in heard.events if isinstance(e, ProjectOpened)])

    def test_close_tells_and_forgets_the_project(self):
        heard = Heard(self.workspace)
        self.workspace.close()
        self.assertEqual([ProjectClosed()], heard.of(ProjectClosed))
        self.assertIsNone(self.workspace.state)
        self.assertIsNone(self.workspace.path)

    def test_a_project_comes_back_from_its_file(self):
        self.workspace.run(commands.add_person("Cy", "#000000"))
        self.workspace.close()
        again = Workspace(MemoryMachineSettings())
        again.open(self.path)
        self.assertIn("Cy", {p.name for p in again.state.persons.values()})
        again.close()


class TestChanges(Household):
    def test_run_saves_and_one_undo_restores_the_state_object(self):
        before = self.workspace.state
        preview = self.workspace.run(commands.add_person("Cy", "#000000"))
        self.assertEqual("Add person Cy", preview.label)
        self.assertTrue(made_in_one_commit(before, self.workspace.state))
        self.assertFalse(self.workspace.is_dirty)
        self.assertEqual("Add person Cy", self.workspace.undo_label)
        saved = ProjectFile.open(self.path)[1]
        self.assertIn("Cy", {p.name for p in saved.persons.values()})
        undone = self.workspace.undo()
        self.assertEqual("Add person Cy", undone.label)
        self.assertIs(before, self.workspace.state)
        self.assertEqual("Add person Cy", self.workspace.redo_label)
        self.workspace.redo()
        self.assertIsNot(before, self.workspace.state)

    def test_preview_applies_nothing(self):
        before = self.workspace.state
        preview = self.workspace.preview(commands.add_person("Cy", "#000000"))
        self.assertIs(before, self.workspace.state)
        self.assertEqual({"persons": 1}, {k: len(v.added) for k, v in vars_of(preview.diff).items() if v.added})
        self.workspace.commit(preview)
        self.assertIs(preview.after, self.workspace.state)

    def test_a_refused_command_changes_nothing_and_is_not_in_the_history(self):
        before, steps = self.workspace.state, len(self.workspace.history().entries)
        with self.assertRaises(Refused):
            self.workspace.run(commands.add_person("ana", "#000000"))
        self.assertEqual((before, steps), (self.workspace.state, len(self.workspace.history().entries)))
        self.assertFalse(self.workspace.is_dirty)

    def test_jump_goes_to_any_commit_with_one_event(self):
        for name in ("Cy", "Di", "Ed"):
            self.workspace.run(commands.add_person(name, "#000000"))
        heard = Heard(self.workspace)
        self.assertEqual(-3, self.workspace.jump_to(0))
        self.assertEqual(1, len(heard.of(StateChanged)))
        self.assertEqual(2, self.workspace.jump_to(2))
        self.assertEqual({"Cy", "Di"}, {p.name for p in self.workspace.state.persons.values()} - {"Ana", "Ben"})
        with self.assertRaises(IndexError):
            self.workspace.jump_to(9)

    def test_saved_position_follows_the_file(self):
        self.assertEqual(0, self.workspace.saved_position())
        self.workspace.run(commands.add_person("Cy", "#000000"))
        self.assertEqual(1, self.workspace.saved_position())
        self.workspace.undo()
        self.assertEqual(0, self.workspace.saved_position())


def vars_of(diff) -> dict:
    return {name: getattr(diff, name) for name in ("persons", "accounts", "transactions", "categories", "categorizations",
                                                    "rules", "groups", "memberships", "goals")}


class TestEvents(Household):
    def setUp(self) -> None:
        super().setUp()
        self.heard = Heard(self.workspace)

    def test_a_change_is_saved_before_listeners_hear_of_the_state_and_dirty_is_not_told(self):
        self.workspace.run(commands.add_person("Cy", "#000000"))
        self.assertEqual([StateChanged], self.heard.kinds())
        self.assertEqual([False], self.heard.dirty_when_heard, "the save had happened when the state was told")
        self.assertIs(self.workspace.state, self.heard.events[0].state)

    def test_with_autosave_off_dirty_is_told_once_for_each_flip(self):
        self.workspace.set_autosave(False)
        self.assertFalse(self.machine.autosave)
        self.heard.events.clear()
        self.workspace.run(commands.add_person("Cy", "#000000"))
        self.workspace.run(commands.add_person("Di", "#000000"))
        self.assertEqual([StateChanged, DirtyChanged, StateChanged], self.heard.kinds())
        self.assertEqual([DirtyChanged(True)], self.heard.of(DirtyChanged))
        self.assertTrue(self.workspace.is_dirty)
        self.workspace.save()
        self.assertEqual([DirtyChanged(True), DirtyChanged(False)], self.heard.of(DirtyChanged))
        self.assertIn("Di", {p.name for p in ProjectFile.open(self.path)[1].persons.values()})

    def test_turning_autosave_on_saves_what_was_made_meanwhile(self):
        self.workspace.set_autosave(False)
        self.workspace.run(commands.add_person("Cy", "#000000"))
        self.heard.events.clear()
        self.workspace.set_autosave(True)
        self.assertEqual([AutosaveChanged(True), DirtyChanged(False)], self.heard.events)
        self.assertFalse(self.workspace.is_dirty)
        self.assertIn("Cy", {p.name for p in ProjectFile.open(self.path)[1].persons.values()})

    def test_the_autosave_setting_is_the_machines_and_a_new_project_honours_it(self):
        self.workspace.set_autosave(False)
        self.assertFalse(self.workspace.autosave_enabled)
        other = Workspace(self.machine)
        other.open(self.path)
        other.run(commands.add_person("Cy", "#000000"))
        self.assertTrue(other.is_dirty)
        other.close()

    def test_undo_and_redo_tell_the_state_too(self):
        self.workspace.run(commands.add_person("Cy", "#000000"))
        self.workspace.undo()
        self.workspace.redo()
        self.assertEqual([StateChanged] * 3, self.heard.kinds())

    def test_opening_and_closing_tell_dirty_when_it_flips(self):
        self.workspace.set_autosave(False)
        self.workspace.run(commands.add_person("Cy", "#000000"))
        self.heard.events.clear()
        self.workspace.close()
        self.assertEqual([DirtyChanged, ProjectClosed], self.heard.kinds())
        self.assertEqual([DirtyChanged(False)], self.heard.of(DirtyChanged))

    def test_unsubscribing_stops_it(self):
        again = []
        stop = self.workspace.subscribe(again.append)
        stop()
        stop()
        self.workspace.run(commands.add_person("Cy", "#000000"))
        self.assertEqual([], again)

    def test_a_failed_save_after_a_change_is_told_before_the_state_and_the_change_stays(self):
        with patch.object(ProjectFile, "save", side_effect=ProjectError([FileRefused("disk full")])):
            self.workspace.run(commands.add_person("Cy", "#000000"))
        self.assertEqual([SaveFailed, StateChanged, DirtyChanged], self.heard.kinds())
        (failed,) = self.heard.of(SaveFailed)
        self.assertIsInstance(failed.violations[0], FileRefused)
        self.assertIn("disk full", failed.violations[0].render())
        self.assertTrue(self.workspace.is_dirty)
        self.assertIn("Cy", {p.name for p in self.workspace.state.persons.values()})
        self.workspace.run(commands.add_person("Di", "#000000"))             # the next change tries again, and works
        self.assertFalse(self.workspace.is_dirty)
        self.assertEqual(DirtyChanged(False), self.heard.events[-1])

    def test_a_save_that_fails_for_the_system_is_a_typed_violation(self):
        with patch.object(ProjectFile, "save", side_effect=OSError("read-only")):
            self.workspace.run(commands.add_person("Cy", "#000000"))
        self.assertEqual("read-only", self.heard.of(SaveFailed)[0].violations[0].reason)

    def test_a_save_that_was_asked_for_raises_and_is_not_also_told(self):
        self.workspace.set_autosave(False)
        self.workspace.run(commands.add_person("Cy", "#000000"))
        self.heard.events.clear()
        with patch.object(ProjectFile, "save", side_effect=OSError("read-only")):
            with self.assertRaises(Refused) as caught:
                self.workspace.save()
            self.assertIsInstance(caught.exception.violations[0], FileUnusable)
            self.assertEqual([], self.heard.of(SaveFailed))
            self.assertTrue(self.workspace.is_dirty)
            with self.assertRaises(Refused):
                self.workspace.set_autosave(True)
        self.assertTrue(self.machine.autosave, "the setting is on all the same")
        self.assertEqual([], self.heard.of(SaveFailed))
        self.assertIn(AutosaveChanged(True), self.heard.events)


    def test_a_bug_in_a_save_that_was_asked_for_is_not_told_as_an_unusable_file(self):
        self.workspace.set_autosave(False)
        self.workspace.run(commands.add_person("Cy", "#000000"))
        with patch.object(ProjectFile, "save", side_effect=ZeroDivisionError("a bug")):
            with self.assertRaises(ZeroDivisionError):
                self.workspace.save()
        self.assertTrue(self.workspace.is_dirty)


class TestAListenerThatRaises(Household):
    def test_every_listener_is_told_and_the_change_stands(self):
        told: list[object] = []

        def broken(event: object) -> None:
            raise RuntimeError("listener bug")

        self.workspace.subscribe(broken)
        self.workspace.subscribe(told.append)
        before = self.workspace.state
        with self.assertRaises(ListenersFailed) as caught:
            self.workspace.run(commands.add_person("Cy", "#000000"))
        self.assertNotIsInstance(caught.exception, Refused)
        self.assertEqual(1, len(caught.exception.errors))
        self.assertIsInstance(caught.exception.errors[0], RuntimeError)
        self.assertIs(caught.exception.errors[0], caught.exception.__cause__)
        self.assertEqual([StateChanged], [type(e) for e in told], "the listener after the broken one was told")
        self.assertIn("Cy", {p.name for p in self.workspace.state.persons.values()})
        self.assertFalse(self.workspace.is_dirty, "it was saved")
        self.assertEqual("Add person Cy", self.workspace.undo_label)
        self.assertIn("Cy", {p.name for p in ProjectFile.open(self.path)[1].persons.values()})
        with self.assertRaises(ListenersFailed):
            self.workspace.undo()
        self.assertIs(before, self.workspace.state, "the undo was done all the same")

    def test_all_the_errors_of_one_operation_are_gathered(self):
        def broken(event: object) -> None:
            raise ValueError(type(event).__name__)

        self.workspace.set_autosave(False)
        self.workspace.subscribe(broken)
        with self.assertRaises(ListenersFailed) as caught:
            self.workspace.run(commands.add_person("Cy", "#000000"))
        self.assertEqual(["StateChanged", "DirtyChanged"], [str(e) for e in caught.exception.errors])

    def test_a_refusal_is_not_hidden_by_a_failing_listener(self):
        self.workspace.subscribe(lambda event: 1 / 0)
        with self.assertRaises(Refused):
            self.workspace.run(commands.add_person("Ana", "#000000"))      # refused: no event, so nothing to fail
        with self.assertRaises(ListenersFailed):
            self.workspace.run(commands.add_person("Zed", "#000000"))      # the next one is made, and the failure is told
        self.assertIn("Zed", {p.name for p in self.workspace.state.persons.values()})

    def test_a_failing_listener_on_open_leaves_the_project_open(self):
        other = Workspace(MemoryMachineSettings())
        other.subscribe(lambda event: 1 / 0)
        with self.assertRaises(ListenersFailed):
            other.open(self.path)
        self.assertEqual(self.path, other.path)
        self.assertTrue(other.is_open)

    def test_a_listener_may_start_an_operation_of_its_own(self):
        seen: list[str] = []

        def follow(event: object) -> None:
            if isinstance(event, StateChanged) and "Di" not in {p.name for p in event.state.persons.values()}:
                self.workspace.run(commands.add_person("Di", "#000000"))
            seen.append(type(event).__name__)

        self.workspace.subscribe(follow)
        self.workspace.run(commands.add_person("Cy", "#000000"))
        self.assertEqual({"Cy", "Di"}, {p.name for p in self.workspace.state.persons.values()} - {"Ana", "Ben"})


class TestRecentProjects(TestCase):
    def setUp(self) -> None:
        import tempfile
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.machine = MemoryMachineSettings()
        self.workspace = Workspace(self.machine)

    def make(self, name: str) -> Path:
        path = self.folder / f"{name}.budgie"
        ProjectFile.create(path)
        return path

    def test_the_latest_comes_first_and_none_twice(self):
        a, b = self.make("a"), self.make("b")
        for path in (a, b, a):
            self.workspace.open(path)
        self.assertEqual([a, b], self.workspace.recent_projects())
        self.assertEqual((a, b), self.machine.recent_projects)
        self.workspace.close()

    def test_only_the_most_recent_are_kept(self):
        paths = [self.make(f"p{i}") for i in range(MAX_RECENT + 2)]
        for path in paths:
            self.workspace.open(path)
        self.assertEqual(list(reversed(paths))[:MAX_RECENT], self.workspace.recent_projects())
        self.workspace.close()

    def test_a_file_that_is_gone_is_left_out_unless_asked_for(self):
        a, b = self.make("a"), self.make("b")
        self.workspace.open(a)
        self.workspace.open(b)
        a.unlink()
        self.assertEqual([b], self.workspace.recent_projects())
        self.assertEqual([b, a], self.workspace.recent_projects(include_missing=True))
        self.workspace.close()

    def test_forget_takes_it_off_without_touching_the_file(self):
        a = self.make("a")
        self.workspace.open(a)
        self.workspace.forget_recent(a)
        self.assertEqual([], self.workspace.recent_projects())
        self.assertTrue(a.exists())
        self.workspace.close()

    def test_a_failed_open_is_not_remembered(self):
        with self.assertRaises(Refused):
            self.workspace.open(self.folder / "nowhere.budgie")
        self.assertEqual((), self.machine.recent_projects)


class TestProjectSettings(Household):
    def test_named_filters_are_kept_in_the_file_and_tell_filters_changed(self):
        heard = Heard(self.workspace)
        settings = self.workspace.settings
        settings.save_filter("Groceries", "body-1")
        settings.save_filter("Rent", "body-2")
        settings.save_filter("Groceries", "body-3")
        self.assertEqual({"Groceries": "body-3", "Rent": "body-2"}, settings.saved_filters())
        self.assertEqual(["Groceries", "Rent"], list(settings.saved_filters()))
        settings.delete_filter("Rent")
        self.assertEqual({"Groceries": "body-3"}, settings.saved_filters())
        self.assertEqual([FiltersChanged] * 4, heard.kinds())
        self.workspace.close()
        again = Workspace(self.machine)
        again.open(self.path)
        self.assertEqual({"Groceries": "body-3"}, again.settings.saved_filters())
        again.close()

    def test_the_last_filter_and_the_view_settings_tell_nobody_and_change_no_state(self):
        heard = Heard(self.workspace)
        before = self.workspace.state
        settings = self.workspace.settings
        self.assertIsNone(settings.last_filter())
        settings.set_last_filter("last")
        settings.set_view_setting("dashboard_layout", "layout")
        self.assertEqual(("last", "layout", None), (settings.last_filter(), settings.view_setting("dashboard_layout"),
                                                    settings.view_setting("other")))
        settings.set_last_filter(None)
        settings.set_view_setting("dashboard_layout", None)
        self.assertEqual((None, None), (settings.last_filter(), settings.view_setting("dashboard_layout")))
        self.assertEqual([], heard.events)
        self.assertIs(before, self.workspace.state)
        self.assertEqual(0, len(self.workspace.history().entries))

    def test_the_settings_of_a_closed_project_are_not_reachable(self):
        self.workspace.close()
        with self.assertRaises(Refused):
            self.workspace.settings.saved_filters()

    def test_a_write_that_fails_is_a_refusal(self):
        with patch.object(ProjectFile, "save_filter", side_effect=ProjectError([FileRefused("no")])):
            with self.assertRaises(Refused):
                self.workspace.settings.save_filter("a", "b")
