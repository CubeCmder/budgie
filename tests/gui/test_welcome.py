"""The welcome window and the launcher that swaps it with the main window, driven without a screen."""
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QEvent, QMimeData, QPointF, QSettings, QUrl, Qt
from PyQt5.QtGui import QDropEvent
from PyQt5.QtWidgets import QApplication, QWidget

from budgie.project import ProjectFile

pytestmark = pytest.mark.integration


class WelcomeCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from budgie.gui.app import BudgieApp
        cls.app = BudgieApp.instance() or BudgieApp([])

    def setUp(self):
        from budgie.gui.welcome import Launcher, WelcomeWindow
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.projects = self.app.projects
        # Settings in a file of this test: tests must not touch the real recent list.
        self.projects.machine.store = QSettings(str(Path(self.folder.name) / "settings.ini"), QSettings.IniFormat)
        self.addCleanup(self.projects.close_project)
        self.main = QWidget()
        self.welcome = WelcomeWindow(self.projects)
        self.launcher = Launcher(self.projects, self.main, self.welcome)
        self.addCleanup(self._destroy)   # registered last: runs first, before the project closes

    def _destroy(self):
        """Delete the windows, so that later tests do not redraw them when the shared project changes."""
        for window in (self.launcher, self.welcome, self.main):
            if isinstance(window, QWidget):
                window.hide()
            window.deleteLater()
        QApplication.processEvents()
        QApplication.sendPostedEvents(None, QEvent.DeferredDelete)   # gone now: the project closes after this

    def wait_until(self, condition, seconds: float = 10.0) -> None:
        """Run the event loop until ``condition()`` holds: a project opens on a worker thread."""
        end = time.monotonic() + seconds
        while not condition() and time.monotonic() < end:
            QApplication.processEvents()
            time.sleep(0.01)
        self.assertTrue(condition(), "timed out")

    def make_project(self, name: str) -> Path:
        path = Path(self.folder.name) / f"{name}.budgie"
        ProjectFile.create(path)
        return path

    def listed(self) -> list[str]:
        return [self.welcome._list.item(i).data(Qt.UserRole) for i in range(self.welcome._list.count())]


class TestWelcomeWindow(WelcomeCase):
    def test_recent_projects_are_listed_newest_first_and_a_missing_one_is_marked(self):
        first, second = self.make_project("First"), self.make_project("Second")
        self.projects.open_project(first)
        self.projects.open_project(second)
        self.projects.close_project()
        first.unlink()
        self.welcome.refresh()      # closing the project already showed the window
        self.assertEqual([str(second), str(first)], self.listed())
        self.assertEqual([True, False], [project.exists for project in self.welcome._recent])

    def test_without_recent_projects_a_hint_replaces_the_list(self):
        self.welcome.show()
        self.assertTrue(self.welcome._empty.isVisibleTo(self.welcome))
        self.assertFalse(self.welcome._list.isVisibleTo(self.welcome))

    def test_activating_a_row_opens_that_project(self):
        path = self.make_project("Home")
        self.projects.open_project(path)
        self.projects.close_project()
        self.welcome.show()
        self.welcome._activate_item(self.welcome._list.item(0))
        self.wait_until(lambda: self.projects.path == path)

    def test_removing_from_the_list_keeps_the_file(self):
        path = self.make_project("Home")
        self.projects.open_project(path)
        self.projects.close_project()
        self.projects.forget_recent(path)
        self.welcome.refresh()
        self.assertEqual([], self.listed())
        self.assertTrue(path.exists())

    def test_the_startup_option_follows_the_checkbox(self):
        self.welcome.show()
        self.assertTrue(self.welcome._reopen.isChecked())          # on by default
        self.welcome._reopen.setChecked(False)
        self.assertFalse(self.projects.reopen_last)
        self.welcome.hide()
        self.welcome.show()
        self.assertFalse(self.welcome._reopen.isChecked())

    def test_dropping_a_project_file_opens_it(self):
        path = self.make_project("Dropped")
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(path))])
        self.welcome.dropEvent(QDropEvent(QPointF(10, 10), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))
        self.wait_until(lambda: self.projects.path == path)

    def test_the_window_is_frameless_and_fixed(self):
        self.assertTrue(self.welcome.windowFlags() & Qt.FramelessWindowHint)
        self.assertEqual(self.welcome.minimumSize(), self.welcome.maximumSize())


class TestLauncher(WelcomeCase):
    def test_the_last_project_opens_by_itself(self):
        path = self.make_project("Home")
        self.projects.open_project(path)
        self.projects.close_project()
        self.launcher.begin()
        self.wait_until(lambda: self.projects.path == path)
        self.assertEqual((True, False), (self.main.isVisible(), self.welcome.isVisible()))

    def test_with_the_option_off_the_welcome_window_shows_first(self):
        path = self.make_project("Home")
        self.projects.open_project(path)
        self.projects.close_project()
        self.projects.reopen_last = False
        self.launcher.begin()
        self.assertEqual((False, True, None), (self.main.isVisible(), self.welcome.isVisible(), self.projects.path))

    def test_without_a_recent_project_the_welcome_window_shows(self):
        self.launcher.begin()
        self.assertEqual((False, True), (self.main.isVisible(), self.welcome.isVisible()))

    def test_closing_the_project_brings_the_welcome_window_back_and_opening_swaps_again(self):
        path = self.make_project("Home")
        self.projects.open_project(path)
        self.assertEqual((True, False), (self.main.isVisible(), self.welcome.isVisible()))
        self.projects.close_project()
        self.assertEqual((False, True), (self.main.isVisible(), self.welcome.isVisible()))
        self.assertEqual([str(path)], self.listed())
        self.welcome._activate_item(self.welcome._list.item(0))
        self.wait_until(lambda: self.projects.path == path)
        self.assertEqual((True, False), (self.main.isVisible(), self.welcome.isVisible()))


class TestSpinner(WelcomeCase):
    def test_the_spinner_turns_from_the_start_of_an_open_until_the_project_is_active(self):
        path = self.make_project("Home")
        self.welcome.show()
        overlay = self.welcome._feedback.overlay
        self.assertFalse(overlay.is_spinning)
        self.assertTrue(self.welcome.open_path(path))
        self.assertTrue(overlay.is_spinning)                         # at once, before the file is read
        self.assertTrue(self.projects.is_opening)
        self.wait_until(lambda: self.projects.path == path)
        self.wait_until(lambda: not self.projects.is_opening)
        self.assertFalse(overlay.is_spinning)

    def test_a_second_open_is_refused_while_one_runs(self):
        path = self.make_project("Home")
        self.welcome.show()
        self.assertTrue(self.welcome.open_path(path))
        self.assertFalse(self.welcome.open_path(path))
        self.wait_until(lambda: not self.projects.is_opening)

    def test_a_file_that_cannot_be_opened_stops_the_spinner_and_says_why(self):
        bad = Path(self.folder.name) / "Broken.budgie"
        bad.write_bytes(b"this is not a project")
        self.welcome.show()
        with mock.patch("budgie.gui.widgets.busy.QMessageBox.warning") as warning:
            self.welcome.open_path(bad)
            self.wait_until(lambda: not self.projects.is_opening)
        self.assertFalse(self.welcome._feedback.overlay.is_spinning)
        self.assertIsNone(self.projects.path)
        warning.assert_called_once()
        self.assertEqual(self.projects.last_error, warning.call_args.args[2])
        self.assertNotIn("ProjectError", warning.call_args.args[2])

    def test_a_hidden_window_shows_no_spinner(self):
        path = self.make_project("Home")
        self.welcome.hide()
        self.projects.open_project_async(path, self.app.tasks)
        self.assertFalse(self.welcome._feedback.overlay.is_spinning)
        self.wait_until(lambda: not self.projects.is_opening)


class TestRemovingARecentProject(WelcomeCase):
    """A small x shows next to the project under the mouse and takes it off the list; the file stays."""

    def setUp(self):
        super().setUp()
        self.first, self.second = self.make_project("First"), self.make_project("Second")
        self.projects.open_project(self.first)
        self.projects.open_project(self.second)
        self.projects.close_project()
        self.welcome.refresh()

    def row(self, index):
        return self.welcome._list.itemWidget(self.welcome._list.item(index))

    def settle(self):
        for _ in range(3):
            QApplication.processEvents()

    def test_the_x_shows_only_while_the_mouse_is_over_the_row(self):
        row = self.row(0)
        self.assertFalse(row.remove_button.isVisibleTo(row))
        row.enterEvent(QEvent(QEvent.Enter))
        self.assertTrue(row.remove_button.isVisibleTo(row))
        row.leaveEvent(QEvent(QEvent.Leave))
        self.assertFalse(row.remove_button.isVisibleTo(row))

    def test_the_x_takes_the_project_off_the_list_and_keeps_the_file(self):
        row = self.row(0)                                            # Second: the newest
        row.enterEvent(QEvent(QEvent.Enter))
        row.remove_button.click()
        self.settle()
        self.assertEqual([str(self.first)], self.listed())
        self.assertEqual([self.first], self.projects.recent_projects())
        self.assertTrue(self.second.exists())                        # not deleted
        ProjectFile.info(self.second)                                # and still a project

    def test_the_other_rows_are_not_touched(self):
        self.row(1).remove_button.click()
        self.settle()
        self.assertEqual([str(self.second)], self.listed())

    def test_removing_the_last_one_shows_the_empty_list(self):
        for _ in range(2):
            self.row(0).remove_button.click()
            self.settle()
        self.assertEqual([], self.listed())
        self.assertFalse(self.welcome._empty.isHidden())
