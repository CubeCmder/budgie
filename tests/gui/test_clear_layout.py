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
        cls.app = QApplication.instance() or QApplication([])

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
