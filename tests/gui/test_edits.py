"""``apply_or_warn``: how a page changes the project, and what happens when the ledger refuses."""
import io
from unittest import mock
from uuid import uuid4

import pytest
from PyQt5.QtWidgets import QMessageBox, QWidget

from budgie.gui.widgets.edits import FAULT_AFTER_TEXT, FAULT_TEXT, FAULT_TITLE, REFUSED_TITLE, apply_or_warn
from budgie.ledger.violations import Dangling, LedgerRefused, RecordMissing
from budgie.project.violations import FileRefused
from budgie.project import ProjectError
from budgie.session.session import StaleStateError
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
            raise LedgerRefused([RecordMissing(Dangling.ACCOUNT_OWNER, (uuid4(),))])

        before = self.projects.state
        with mock.patch.object(QMessageBox, "warning") as warning:
            self.assertFalse(apply_or_warn(self.parent_, refused, "Break it"))
        self.assertIs(before, self.projects.state)
        title, text = warning.call_args.args[1:3]
        self.assertEqual(REFUSED_TITLE, title)
        self.assertIn(Dangling.ACCOUNT_OWNER.value, text)

    def test_a_refusal_of_any_layer_is_reported_as_a_refusal(self):
        """One ``except Refused``: the ledger, the project file, a stale preview are all shown the same way."""
        for refusal in (ProjectError([FileRefused("the file is locked")]), StaleStateError()):
            def refused(state, refusal=refusal):
                raise refusal

            with self.subTest(refusal=type(refusal).__name__), mock.patch.object(QMessageBox, "warning") as warning:
                self.assertFalse(apply_or_warn(self.parent_, refused, "Try"))
                title, text = warning.call_args.args[1:3]
                self.assertEqual((REFUSED_TITLE, str(refusal)), (title, text))

    def test_a_bug_is_told_as_a_fault_of_budgie_and_never_leaves_the_slot(self):
        """Anything that is not a refusal is a bug: it must not look like the person's doing, must not escape (a
        PyQt5 slot that raises ends the process) and must leave its traceback on stderr."""
        for bug in (ValueError("a plain ValueError is not a refusal"), KeyError("gone"), ZeroDivisionError()):
            def broken(state, bug=bug):
                raise bug

            before = self.projects.state
            with self.subTest(bug=type(bug).__name__), mock.patch.object(QMessageBox, "warning") as warning, \
                    mock.patch("sys.stderr", new_callable=io.StringIO) as stderr:
                self.assertFalse(apply_or_warn(self.parent_, broken, "Try"))
            self.assertIs(before, self.projects.state)
            title, text = warning.call_args.args[1:3]
            self.assertEqual((FAULT_TITLE, FAULT_TEXT), (title, text))
            self.assertIn("Traceback", stderr.getvalue())
            self.assertIn(type(bug).__name__, stderr.getvalue())

    def test_a_fault_after_the_change_does_not_say_that_nothing_changed(self):
        def fails(_state):
            raise RuntimeError("a listener is broken")

        victim = next(iter(self.projects.state.transactions))
        self.addCleanup(self.projects.session.subscribe(fails))
        with mock.patch.object(QMessageBox, "warning") as warning, mock.patch("sys.stderr", new_callable=io.StringIO):
            self.assertTrue(apply_or_warn(self.parent_, lambda s: s.without_transactions([victim]), "Delete one"))
        self.assertNotIn(victim, self.projects.state.transactions)
        self.assertEqual((FAULT_TITLE, FAULT_AFTER_TEXT), warning.call_args.args[1:3])

    def test_no_page_wraps_projects_apply_in_a_warning_of_its_own(self):
        import re
        from pathlib import Path
        pages = Path(__file__).resolve().parents[2] / "budgie" / "gui" / "pages"
        offenders = [p.name for p in pages.glob("*.py")
                     if re.search(r'QMessageBox\.warning\(self, "Cannot apply change"', p.read_text(encoding="utf-8"))]
        self.assertEqual([], offenders)
