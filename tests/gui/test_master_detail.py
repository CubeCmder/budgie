"""The shared parts of the master-detail pages and of every page heading (``widgets/master_detail.py``)."""
import re
from pathlib import Path

import pytest
from PyQt5.QtCore import QEvent, QPoint, Qt
from PyQt5.QtGui import QMouseEvent
from PyQt5.QtWidgets import QApplication, QLabel, QScrollArea, QVBoxLayout, QWidget

from budgie.gui.widgets.master_detail import SelectableRow, hint_label, master_detail, page_header, widget_detail
from tests.gui.test_gui_smoke import GuiCase

pytestmark = pytest.mark.integration

PAGES = Path(__file__).resolve().parents[2] / "budgie" / "gui" / "pages"


class TestPageHeader(GuiCase):
    def test_the_heading_and_the_subtitle_carry_the_roles_the_stylesheet_looks_for(self):
        bar, subtitle = page_header("Things")
        host = QWidget()
        host.setLayout(bar)
        roles = {label.text(): label.property("role") for label in host.findChildren(QLabel)}
        self.assertEqual({"Things": "page-title", "No project open": "page-subtitle"}, roles)
        self.assertEqual("page-subtitle", subtitle.property("role"))

    def test_a_bar_that_is_given_is_filled_and_ends_in_a_stretch_for_the_buttons(self):
        from PyQt5.QtWidgets import QHBoxLayout
        bar = QHBoxLayout()
        returned, _ = page_header("Things", bar)
        self.assertIs(bar, returned)
        self.assertIsNotNone(bar.itemAt(1).spacerItem())

    def test_no_page_writes_its_own_heading(self):
        offenders = [f.name for f in PAGES.glob("*.py") if re.search(r'"page-title"', f.read_text(encoding="utf-8"))]
        self.assertEqual([], offenders)


class TestMasterDetail(GuiCase):
    def test_the_list_has_a_fixed_width_and_the_detail_takes_the_rest(self):
        columns = master_detail(250)
        host = QWidget()
        host.setLayout(columns.body)
        scrolls = host.findChildren(QScrollArea)
        self.assertEqual(250, scrolls[0].maximumWidth())
        self.assertEqual(250, scrolls[0].minimumWidth())
        self.assertEqual(1, columns.body.stretch(1))
        self.assertEqual(0, columns.body.stretch(0))

    def test_both_columns_are_layouts_one_can_fill(self):
        columns = master_detail(250)
        self.assertIsInstance(columns.master, QVBoxLayout)
        self.assertIsInstance(columns.detail, QVBoxLayout)
        self.assertIsNot(columns.master, columns.detail)


class TestWidgetDetail(GuiCase):
    def test_the_widget_is_the_left_column_and_the_detail_takes_the_rest(self):
        left = QWidget()
        left.setFixedWidth(200)
        body, detail = widget_detail(left)
        host = QWidget()
        host.setLayout(body)
        self.assertIs(left, body.itemAt(0).widget())
        self.assertEqual((0, 1), (body.stretch(0), body.stretch(1)))
        self.assertIsInstance(detail, QVBoxLayout)

    def test_the_layout_it_returns_is_the_one_inside_the_scrolling_column(self):
        body, detail = widget_detail(QWidget())
        host = QWidget()
        host.setLayout(body)
        scroll = host.findChildren(QScrollArea)[0]
        self.assertIs(detail, scroll.widget().layout())

    def test_master_detail_still_gives_the_layout_of_its_detail_column(self):
        columns = master_detail(250)
        host = QWidget()
        host.setLayout(columns.body)
        self.assertIs(columns.detail, host.findChildren(QScrollArea)[1].widget().layout())


class TestHintLabel(GuiCase):
    def test_the_note_is_centred_and_wraps(self):
        owner = QWidget()
        layout = QVBoxLayout(owner)
        label = hint_label(layout, "Nothing here")
        self.assertIs(label, layout.itemAt(0).widget())
        self.assertTrue(label.wordWrap())
        self.assertEqual(Qt.AlignCenter, label.alignment())


class TestSelectableRow(GuiCase):
    def _click(self, row: SelectableRow, button=Qt.LeftButton, at=QPoint(5, 5)) -> None:
        QApplication.sendEvent(row, QMouseEvent(QEvent.MouseButtonRelease, at, button, button, Qt.NoModifier))

    def test_a_left_click_inside_the_row_calls_back_once(self):
        calls = []
        row = SelectableRow(False, lambda: calls.append(1))
        row.resize(200, 40)
        self._click(row)
        self.assertEqual([1], calls)

    def test_a_right_click_or_a_release_outside_does_nothing(self):
        calls = []
        row = SelectableRow(False, lambda: calls.append(1))
        row.resize(200, 40)
        self._click(row, Qt.RightButton)
        self._click(row, at=QPoint(500, 500))
        self.assertEqual([], calls)

    def test_the_chosen_row_is_marked_by_an_accent_bar_and_a_bolder_title(self):
        chosen, other = SelectableRow(True, lambda: None), SelectableRow(False, lambda: None)
        self.assertIn(f"border-left: 3px solid {self.app.palette.accent}", chosen.styleSheet())
        self.assertIn("border-left: 3px solid transparent", other.styleSheet())
        self.assertIn("font-weight: 600", chosen.title_style())
        self.assertIn("font-weight: 500", other.title_style())

    def test_sealing_lets_clicks_on_the_children_reach_the_row(self):
        row = SelectableRow(False, lambda: None)
        child = QLabel("x", row)
        row.row.addWidget(child)
        self.assertFalse(child.testAttribute(Qt.WA_TransparentForMouseEvents))
        row.seal()
        self.assertTrue(child.testAttribute(Qt.WA_TransparentForMouseEvents))
