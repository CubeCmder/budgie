"""Emptying a layout leaves no ghost: a widget that is only taken out and scheduled for deletion keeps painting until
the event loop deletes it."""
import os
import unittest

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtWidgets import QApplication, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from budgie.gui.widgets.layouts import clear_layout

pytestmark = pytest.mark.integration


class TestClearLayout(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from budgie.gui.app import BudgieApp
        cls.app = BudgieApp.instance() or BudgieApp([])

    def test_widgets_are_hidden_and_detached_at_once(self):
        host = QWidget()
        host.show()
        layout = QVBoxLayout(host)
        labels = [QLabel(str(n)) for n in range(3)]
        for label in labels:
            layout.addWidget(label)
        QApplication.processEvents()
        self.assertTrue(all(label.isVisible() for label in labels))
        clear_layout(layout)
        self.assertEqual(0, layout.count())
        for label in labels:                       # before the event loop has deleted anything
            self.assertIsNone(label.parent())
            self.assertFalse(label.isVisible())
        host.deleteLater()

    def test_nested_layouts_and_spacers_go_too(self):
        host = QWidget()
        outer = QVBoxLayout(host)
        inner = QHBoxLayout()
        label = QLabel("x")
        inner.addWidget(label)
        outer.addLayout(inner)
        outer.addSpacing(10)
        outer.addStretch()
        clear_layout(outer)
        self.assertEqual(0, outer.count())
        self.assertEqual(0, inner.count())
        self.assertIsNone(label.parent())
        host.deleteLater()


@pytest.mark.integration
class TestNoGhostInThePanel(unittest.TestCase):
    """The rows of the filter panel are replaced on every reload (Re-run): the old ones must be gone at once."""

    @classmethod
    def setUpClass(cls):
        from budgie.gui.app import BudgieApp
        cls.app = BudgieApp.instance() or BudgieApp([])

    def test_the_old_rows_are_not_on_screen_after_a_reload(self):
        from PyQt5.QtWidgets import QCheckBox
        from budgie.gui.logic.group_filter import GroupLine
        from budgie.gui.pages.transactions_page import FilterPanel
        from uuid import uuid4
        panel = FilterPanel()
        panel.resize(300, 800)
        panel.show()
        panel._set_groups_visible(True)
        panel._groups.set_groups([GroupLine(uuid4(), "Condo", "#7F77DD", 2)], 1)
        QApplication.processEvents()
        old = panel._groups.findChildren(QCheckBox)
        self.assertTrue(old and all(box.isVisible() for box in old))
        panel._groups.set_groups([GroupLine(uuid4(), "Trip", "#378ADD", 2)], 1)    # no event loop in between
        self.assertFalse(any(box.isVisible() for box in old))
        panel.deleteLater()


class TestNoHandRolledClearing(unittest.TestCase):
    def test_only_clear_layout_empties_a_layout(self):
        """A loop that takes items out and calls ``deleteLater`` leaves a ghost for a frame: use ``clear_layout``."""
        import re
        from pathlib import Path
        gui = Path(__file__).resolve().parents[2] / "budgie" / "gui"
        offenders = [str(p.relative_to(gui)) for p in gui.rglob("*.py")
                     if p.name != "layouts.py" and re.search(r"while [\w.]+\.count\(\):\s*\n\s*item = [\w.]+\.takeAt\(0\)", p.read_text(encoding="utf-8"))]
        self.assertEqual([], offenders)
