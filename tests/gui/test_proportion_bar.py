"""The bars of the ranked list: solid from the baseline, and a name that is too long is cut with an ellipsis."""
import os
import unittest

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytestmark = pytest.mark.integration


class TestRankedBars(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from budgie.gui.app import BudgieApp
        cls.app = BudgieApp.instance() or BudgieApp([])

    def test_a_bar_is_rounded_at_both_ends_and_solid_between(self):
        from budgie.gui.widgets.dashboard_charts import ProportionBar
        bar = ProportionBar("#D85A30")
        self.addCleanup(bar.deleteLater)
        bar.resize(200, 8)
        bar.set_fraction(1.0)
        image = bar.grab().toImage()
        solid = "#d85a30"
        for x in (0, 199):                              # the corners are cut at both ends
            self.assertNotEqual(solid, image.pixelColor(x, 0).name())
            self.assertNotEqual(solid, image.pixelColor(x, 7).name())
        self.assertEqual({solid}, {image.pixelColor(x, 4).name() for x in range(2, 198)})     # no hole

    def test_a_long_name_is_elided_and_keeps_its_full_text_in_the_tip(self):
        from PyQt5.QtWidgets import QLabel
        from budgie.gui.widgets.dashboard_charts import RankedBarList
        widget = RankedBarList("#D85A30")
        self.addCleanup(widget.deleteLater)
        name = "Shopping & Entertainment and much more"
        widget.set_data([(name, 10.0)])
        label = next(l for l in widget.findChildren(QLabel) if l.toolTip() == name)
        self.assertTrue(label.text().endswith("…"))
