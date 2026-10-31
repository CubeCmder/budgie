"""The one table of transactions: the same look for every page and dialog that lists them."""
import re
from pathlib import Path
from uuid import uuid4

import pytest
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QAbstractItemView, QHeaderView

from budgie.gui.widgets.padded_table import PaddedDelegate
from budgie.gui.widgets.transaction_table import EntryTable, TransactionTable
from tests.gui.test_gui_smoke import GuiCase

pytestmark = pytest.mark.integration

GUI = Path(__file__).resolve().parents[2] / "budgie" / "gui"


class TestTransactionTable(GuiCase):
    def test_the_description_takes_the_room_and_the_others_fit(self):
        table = TransactionTable(["Date", "Description", "Amount"])
        modes = [table.horizontalHeader().sectionResizeMode(i) for i in range(3)]
        self.assertEqual([QHeaderView.ResizeToContents, QHeaderView.Stretch, QHeaderView.ResizeToContents], modes)

    def test_it_is_read_only_without_row_numbers_or_a_grid_and_has_padded_columns(self):
        table = TransactionTable(["Date", "Amount"])
        self.assertFalse(table.verticalHeader().isVisible())
        self.assertFalse(table.showGrid())
        self.assertEqual(QAbstractItemView.NoEditTriggers, table.editTriggers())
        self.assertIsInstance(table.itemDelegate(), PaddedDelegate)

    def test_the_amount_is_on_the_right_and_green_or_red_by_its_sign(self):
        table = TransactionTable(["Description", "Amount"])
        table.set_rows([["a", "+$1.00"], ["b", "-$2.00"]], [1.0, -2.0])
        p = self.app.palette
        self.assertTrue(table.item(0, 1).textAlignment() & Qt.AlignRight)
        self.assertEqual(p.income.lower(), table.item(0, 1).foreground().color().name().lower())
        self.assertEqual(p.expense.lower(), table.item(1, 1).foreground().color().name().lower())

    def test_a_row_colour_wins_over_the_colour_of_the_amount(self):
        table = TransactionTable(["Description", "Amount"])
        table.set_rows([["a", "1"], ["b", "2"]], [1.0, 2.0], ["#BA7517", None])
        self.assertEqual("#ba7517", table.item(0, 1).foreground().color().name().lower())
        self.assertEqual(self.app.palette.income.lower(), table.item(1, 1).foreground().color().name().lower())

    def test_set_rows_replaces_the_rows(self):
        table = TransactionTable(["Description"])
        table.set_rows([["a"], ["b"], ["c"]])
        table.set_rows([["z"]])
        self.assertEqual(1, table.rowCount())
        self.assertEqual("z", table.item(0, 0).text())

    def test_a_short_table_is_as_tall_as_its_rows_and_a_long_one_stops_at_the_limit(self):
        table = TransactionTable(["Description"])
        table.set_rows([["a"]] * 2)
        table.fit_height()
        small = table.maximumHeight()
        self.assertEqual(table.minimumHeight(), small)                      # exactly as tall as its rows
        table.set_rows([["a"]] * 50)
        table.fit_height(420)
        self.assertLess(small, 420)
        self.assertEqual(420, table.minimumHeight())                        # a long one scrolls beyond the limit
        self.assertGreater(table.maximumHeight(), 420)


class TestEntryTable(GuiCase):
    def setUp(self):
        super().setUp()
        self.seed()
        from budgie.analysis.entries import build_entries
        self.entries = sorted(build_entries(self.projects.state), key=lambda e: e.txn.description)

    def test_the_default_columns_and_the_cells_of_an_entry(self):
        table = EntryTable()
        table.set_entries(self.entries)
        self.assertEqual(["Date", "Description", "Account", "Category", "Amount"],
                         [table.horizontalHeaderItem(i).text() for i in range(5)])
        row = [e.txn.description for e in self.entries].index("IGA EXTRA")
        self.assertEqual("-$30.00", table.item(row, 4).text())
        self.assertEqual("Main", table.item(row, 2).text())

    def test_the_columns_can_be_chosen_and_the_account_written_another_way(self):
        table = EntryTable(("description", "account", "amount"))
        table.set_entries(self.entries, name=lambda e: f"{e.account_label} (Alex)")
        self.assertEqual("Main (Alex)", table.item(0, 1).text())

    def test_checked_makes_the_first_column_checkable(self):
        table = EntryTable(("date", "description"))
        table.set_entries(self.entries, checked={self.entries[1].id})
        self.assertEqual(Qt.Unchecked, table.item(0, 0).checkState())
        self.assertEqual(Qt.Checked, table.item(1, 0).checkState())

    def test_without_checked_there_are_no_boxes(self):
        table = EntryTable(("date", "description"))
        table.set_entries(self.entries)
        self.assertIsNone(table.item(0, 0).data(Qt.CheckStateRole))               # a box is drawn only for a check state


class TestOneTableForAll:
    def test_no_page_or_dialog_builds_a_table_of_its_own(self):
        """A list of transactions is a ``TransactionTable`` (or an ``EntryTable``): a new page does not make its own."""
        offenders = [str(p.relative_to(GUI)) for p in GUI.rglob("*.py")
                     if p.name not in ("transaction_table.py", "resources_rc.py") and re.search(r"\bQTableWidget\(", p.read_text(encoding="utf-8"))]
        assert offenders == []
