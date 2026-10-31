"""The filter panel slides and fades itself, and both tabs of the Ledger page share that code and its page layout."""
import re
from pathlib import Path

import pytest
from PyQt5.QtTest import QTest

from budgie.gui.pages.transactions_page import FilterPanel
from tests.gui.test_gui_smoke import GuiCase

pytestmark = pytest.mark.integration

PAGES = Path(__file__).resolve().parents[2] / "budgie" / "gui" / "pages"


class TestPanelSlide(GuiCase):
    def wait_for_slide(self, panel):
        for _ in range(40):
            if panel._slide is None:
                return
            QTest.qWait(25)
        self.fail("the slide did not finish")

    def test_the_toggle_button_is_a_checked_funnel_that_hides_and_shows_the_panel(self):
        panel = FilterPanel()
        button = panel.make_toggle()
        self.assertTrue(button.isCheckable() and button.isChecked())
        button.setChecked(False)
        self.wait_for_slide(panel)
        self.assertEqual(0, panel.maximumWidth())
        self.assertEqual(0.0, panel._fx.opacity())
        button.setChecked(True)
        self.wait_for_slide(panel)
        self.assertEqual(FilterPanel.WIDTH, panel.width() if panel.isVisible() else panel.maximumWidth())
        self.assertEqual(1.0, panel._fx.opacity())

    def test_the_slide_runs_to_the_full_width_or_to_nothing(self):
        panel = FilterPanel()
        panel.slide_to(False)
        self.assertEqual(0, panel._slide.animationAt(0).endValue())
        self.wait_for_slide(panel)
        panel.slide_to(True)
        self.assertEqual(FilterPanel.WIDTH, panel._slide.animationAt(0).endValue())
        self.assertEqual(1.0, panel._slide.animationAt(1).endValue())

    def test_a_second_toggle_during_the_slide_stops_the_first(self):
        panel = FilterPanel()
        panel.slide_to(False)
        first = panel._slide
        panel.slide_to(True)
        self.assertIsNot(first, panel._slide)
        self.wait_for_slide(panel)
        self.assertEqual(FilterPanel.WIDTH, panel.maximumWidth())

    def test_both_tabs_use_the_panels_toggle_and_the_shared_layout(self):
        ledger = self.window._pages["Ledger"]
        for page in (ledger.dashboard, ledger.transactions):
            page._filter_toggle.setChecked(False)
            self.wait_for_slide(page._panel)
            self.assertEqual(0, page._panel.maximumWidth())
            page._filter_toggle.setChecked(True)
            self.wait_for_slide(page._panel)


class TestNoCopies:
    def test_a_page_does_not_write_its_own_slide_or_page_root(self):
        """The slide lives in ``FilterPanel`` and the root layout in ``side_panel_layout``: a page does not copy them."""
        for name in ("dashboard_page.py", "transactions_page.py"):
            text = (PAGES / name).read_text(encoding="utf-8")
            assert "_toggle_panel" not in text, name
            assert "QPropertyAnimation(self._panel" not in text, name
            assert "side_panel_layout(self, self._panel)" in text, name
            assert re.search(r"\._panel\.make_toggle\(\)", text), name
