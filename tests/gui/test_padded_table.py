"""A table with padded columns has the same room left and right of the text (a stylesheet padding gives it on one side)."""
import pytest
from PyQt5.QtWidgets import QTableWidget, QTableWidgetItem

from budgie.gui.widgets.padded_table import pad_columns
from tests.gui.test_gui_smoke import GuiCase

pytestmark = pytest.mark.integration


class TestPaddedTable(GuiCase):
    def table(self, padded):
        table = QTableWidget(1, 1)
        table.setItem(0, 0, QTableWidgetItem("Interest"))
        if padded:
            pad_columns(table, 20)
        return table

    def test_a_padded_cell_is_wider_by_the_room_on_both_sides(self):
        plain, padded = self.table(False), self.table(True)
        index = plain.model().index(0, 0)
        self.assertEqual(40, padded.itemDelegate().sizeHint(self.option(padded), index).width()
                         - plain.itemDelegate().sizeHint(self.option(plain), index).width())

    def option(self, table):
        from PyQt5.QtWidgets import QStyleOptionViewItem
        option = QStyleOptionViewItem()
        option.initFrom(table)
        return option

    def test_the_text_is_drawn_inside_the_cell_by_the_room_asked_on_both_sides(self):
        from PyQt5.QtCore import QRect
        from PyQt5.QtGui import QImage, QPainter

        class Recorder(QPainter):
            rects = []

            def drawText(self, rect, *args):
                self.rects.append(QRect(rect))
                return super().drawText(rect, *args)

        table = self.table(True)
        option = self.option(table)
        option.widget, option.rect = table, QRect(0, 0, 200, 30)
        image = QImage(200, 30, QImage.Format_RGB32)
        painter = Recorder(image)
        table.itemDelegate().paint(painter, option, table.model().index(0, 0))
        painter.end()
        (rect,) = Recorder.rects
        self.assertEqual((20, 180), (rect.left(), rect.right() + 1))
