"""``apply_or_warn``: how a page changes the project, and what happens when the ledger refuses."""
from unittest import mock

import pytest
from PyQt5.QtWidgets import QMessageBox, QWidget

from budgie.gui.widgets.edits import apply_or_warn
from tests.gui.test_gui_smoke import GuiCase

pytestmark = pytest.mark.integration


class TestApplyOrWarn(GuiCase):
    def setUp(self):
        super().setUp()
        self.seed()
        self.parent_ = QWidget()

    def test_a_change_is_applied_with_its_label_and_reported_as_done(self):
        victim = next(iter(self.projects.state.transactions))
        before = len(self.projects.state.transactions)
        self.assertTrue(apply_or_warn(self.parent_, lambda s: s.without_transactions([victim]), "Delete one"))
        self.assertEqual(before - 1, len(self.projects.state.transactions))
        self.assertEqual("Delete one", self.projects.history().current.label)

    def test_a_refused_change_is_reported_to_the_user_and_nothing_changes(self):
        def refused(state):
            raise ValueError("this would break a reference")

        before = self.projects.state
        with mock.patch.object(QMessageBox, "warning") as warning:
            self.assertFalse(apply_or_warn(self.parent_, refused, "Break it"))
        self.assertIs(before, self.projects.state)
        title, text = warning.call_args.args[1:3]
        self.assertEqual("Cannot apply change", title)
        self.assertIn("this would break a reference", text)

    def test_no_page_wraps_projects_apply_in_a_warning_of_its_own(self):
        import re
        from pathlib import Path
        pages = Path(__file__).resolve().parents[2] / "budgie" / "gui" / "pages"
        offenders = [p.name for p in pages.glob("*.py")
                     if re.search(r'QMessageBox\.warning\(self, "Cannot apply change"', p.read_text(encoding="utf-8"))]
        self.assertEqual([], offenders)
