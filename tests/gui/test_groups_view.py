"""The Groups page as a view of its viewmodel: it is lazy, it lets go of the workspace with its window, it shows what the
viewmodel raises and keeps a bug from leaving the slot."""
import io
from unittest import mock

import pytest

from budgie.app.commands import add_group
from budgie.viewmodels.groups import GroupsViewModel
from budgie.viewmodels.keys import key_of
from budgie.viewmodels.prompts import FAULT_TEXT, FAULT_TITLE
from tests.gui.test_gui_smoke import HAVE_QT, GuiCase, flush

pytestmark = pytest.mark.integration

if HAVE_QT:
    from PyQt5.QtCore import Qt
    from PyQt5.QtWidgets import QMessageBox
    from budgie.gui.app import MainWindow
    from budgie.gui.dialogs.group_pick import AddTransactionsDialog
    from budgie.gui.widgets.lazy import ReloadingPage


class TestTheViewIsLazyAndLetsGo(GuiCase):
    def setUp(self):
        super().setUp()
        self.seed()

    def test_a_page_that_is_not_shown_builds_no_snapshot_until_it_is(self):
        ReloadingPage.lazy = True
        with mock.patch.object(GroupsViewModel, "_build", autospec=True, side_effect=GroupsViewModel._build) as build:
            window = MainWindow()                                   # a window of its own, never shown
            self.addCleanup(window.deleteLater)
            page = window._pages["Groups"]
            flush()
            self.assertEqual(0, build.call_count)                   # not even when it is made
            self.projects.apply(add_group("Condo", None), "New group")
            self.projects.apply(add_group("Trip", None), "New group")
            self.assertEqual(0, build.call_count)
            self.assertTrue(page.is_stale)
            window._switch_page(window._page_index["Groups"])
            self.assertEqual(1, build.call_count)
            self.assertEqual("2 groups", page._subtitle.text())

    def test_a_window_that_is_gone_is_no_longer_listened_to(self):
        workspace = self.projects.workspace
        before = len(workspace._listeners)
        window = MainWindow()
        self.assertEqual(before + 1, len(workspace._listeners))       # the Groups viewmodel follows the workspace
        window.deleteLater()
        flush()
        self.assertEqual(before, len(workspace._listeners))
        self.projects.apply(add_group("Condo", None), "New group")    # and an edit now touches no dead widget


class TestWhatTheViewDoesWithAnIntent(GuiCase):
    def setUp(self):
        super().setUp()
        self.seed()
        self.page = self.page("Groups")

    def test_a_bug_in_an_intent_is_told_printed_and_does_not_leave_the_slot(self):
        with mock.patch.object(self.page._vm, "select", side_effect=ZeroDivisionError), \
                mock.patch.object(QMessageBox, "warning") as warning, mock.patch("sys.stderr", new_callable=io.StringIO) as err:
            self.page.show_group(key_of(self.person.id))
        self.assertEqual((FAULT_TITLE, FAULT_TEXT), warning.call_args.args[1:3])
        self.assertIn("ZeroDivisionError", err.getvalue())

    def test_a_refusal_is_shown_by_settle_once_the_intent_is_over(self):
        self.projects.apply(add_group("Condo", None), "New group")
        flush()
        shown = []

        def warn(parent, title, text):
            shown.append((title, text, self.page._vm._prompt))      # the snapshot has already been dismissed when it shows
        with mock.patch.object(QMessageBox, "warning", side_effect=warn):
            form = self.page._vm.new_form()
            form.submit("condo", "")
            from budgie.gui.binding import settle
            settle(self.page, form)
        self.assertEqual(1, len(shown))
        self.assertIn("There is already a group called", shown[0][1])


class TestThePickerTable(GuiCase):
    def test_ticking_a_box_keeps_the_rows_and_a_search_replaces_them(self):
        self.seed()
        self.projects.apply(add_group("Condo", None), "New group")
        dialog = AddTransactionsDialog(self.page("Groups")._vm.add_transactions())
        self.addCleanup(dialog.close)
        first = dialog._table.item(0, 1)
        dialog._table.item(0, 0).setCheckState(Qt.Checked)
        self.assertIs(first, dialog._table.item(0, 1))               # same cells: the table was not rebuilt
        self.assertEqual("Add 1", dialog._add.text())
        dialog._search.setText("iga")
        self.assertIsNot(first, dialog._table.item(0, 1))
        self.assertEqual(1, dialog._table.rowCount())
