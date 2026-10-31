"""The project switcher of the sidebar: a small x next to a recent project that is not the open one takes it off the
list; the file stays."""
import pytest

from PyQt5.QtCore import QEvent

from budgie.project import ProjectFile
from tests.gui.test_gui_smoke import GuiCase, flush

pytestmark = pytest.mark.integration


class TestSwitcherRemove(GuiCase):
    def setUp(self):
        super().setUp()
        from budgie.gui.widgets.sidebar import _PopupRow
        self._row_type = _PopupRow
        self.open_project()
        self.current = self.projects.path
        self.other = self.current.with_name("other.budgie")
        ProjectFile.create(self.other)
        self.projects.open_project(self.other)
        self.projects.open_project(self.current)                         # the open one is first; "other" is second
        self.popup = self.window.sidebar._switcher._popup
        self.popup.rebuild()
        flush()

    def rows(self):
        return [row for row in self.popup.findChildren(self._row_type) if row.remove_button is not None]

    def test_the_open_project_has_no_x_and_the_other_one_has(self):
        self.assertEqual([self.current, self.other], self.projects.recent_projects())
        self.assertEqual(1, len(self.rows()))

    def test_the_x_shows_only_while_the_mouse_is_over_the_row(self):
        (row,) = self.rows()
        self.assertFalse(row.remove_button.isVisibleTo(row))
        row.enterEvent(QEvent(QEvent.Enter))
        self.assertTrue(row.remove_button.isVisibleTo(row))
        row.leaveEvent(QEvent(QEvent.Leave))
        self.assertFalse(row.remove_button.isVisibleTo(row))

    def test_the_x_takes_the_project_off_the_list_keeps_the_file_and_leaves_the_open_project_open(self):
        (row,) = self.rows()
        row.enterEvent(QEvent(QEvent.Enter))
        row.remove_button.click()
        flush()
        self.assertEqual([self.current], self.projects.recent_projects())
        self.assertEqual([], self.rows())                                  # the list was drawn again
        self.assertTrue(self.other.exists())
        ProjectFile.info(self.other)
        self.assertEqual(self.current, self.projects.path)

    def test_a_click_on_the_x_does_not_open_the_project(self):
        (row,) = self.rows()
        picked = []
        self.popup.projectPicked.connect(picked.append)
        row.remove_button.click()
        flush()
        self.assertEqual([], picked)
