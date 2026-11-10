"""Customize mode of the Overview, its widgets: the board of folded cards, the card store and the drag between them."""
import unittest
from unittest import mock

import pytest

from budgie.gui.logic.card_grid import cell_rects, grid_height, place
from budgie.gui.logic.card_registry import DEFAULT_ORDER
from budgie.gui.logic.dashboard_layout import Layout, default_layout, hide, put, show, widths
from tests.gui.test_gui_smoke import HAVE_QT, flush

pytestmark = pytest.mark.integration

if HAVE_QT:
    from PyQt5 import sip
    from PyQt5.QtCore import QAbstractAnimation, QEvent, QPoint, QPointF, QRect, Qt
    from PyQt5.QtGui import QMouseEvent
    from PyQt5.QtTest import QTest
    from PyQt5.QtWidgets import QApplication, QHBoxLayout, QLabel, QVBoxLayout, QWidget

    from budgie.gui.widgets.card_arranger import CardArranger, CardBoard, CardStore, CardTile, StoreEntry

WIDTH = 610      # of the board: two columns of 300 and a gap of 10


def rects_of(ids, width=WIDTH):
    """Where the grid puts each card of ``ids`` on a board of this width, by id."""
    cells = place(widths(ids))
    found = cell_rects(cells, width, CardBoard.ROW_HEIGHT, CardBoard.GAP)
    return {ids[cell.index]: QRect(*rect) for cell, rect in zip(cells, found)}


@unittest.skipUnless(HAVE_QT, "PyQt5 is not installed")
class WidgetCase(unittest.TestCase):
    """A window of the test's own to put the widgets in, deleted after the test."""

    @classmethod
    def setUpClass(cls):
        from budgie.gui.app import BudgieApp
        cls.app = BudgieApp.instance() or BudgieApp([])

    def setUp(self):
        self.host = QWidget()
        self.host.resize(1000, 600)
        self.addCleanup(self._destroy)
        self.jump()

    def _destroy(self):
        if not sip.isdeleted(self.host):
            self.host.deleteLater()
        flush()

    def jump(self, ms=0):
        """How long a tile slides in this test (0: it is at its place at once)."""
        before = CardBoard.DURATION_MS
        CardBoard.DURATION_MS = ms
        self.addCleanup(setattr, CardBoard, "DURATION_MS", before)


class TestTheBoard(WidgetCase):
    def setUp(self):
        super().setUp()
        self.board = CardBoard(self.host)
        self.board.resize(WIDTH, 10)

    def test_every_card_is_a_tile_in_the_cell_the_grid_gives_it(self):
        self.board.show_order(DEFAULT_ORDER)
        expected = rects_of(DEFAULT_ORDER)
        for card_id in DEFAULT_ORDER:
            self.assertEqual(expected[card_id], self.board.tile(card_id).geometry(), card_id)
            self.assertEqual(expected[card_id], self.board.target(card_id))
            self.assertFalse(self.board.tile(card_id).isHidden())
        # The two half cards share a row, each a half of the width
        self.assertEqual((0, 300), (expected["top_expenses"].x(), expected["top_expenses"].width()))
        self.assertEqual((310, 300), (expected["recent_transactions"].x(), expected["recent_transactions"].width()))

    def test_the_board_is_as_tall_as_its_rows(self):
        self.board.show_order(DEFAULT_ORDER)
        self.assertEqual(grid_height(place(widths(DEFAULT_ORDER)), CardBoard.ROW_HEIGHT, CardBoard.GAP),
                         self.board.height())
        self.board.show_order(["budget"])
        self.assertEqual(CardBoard.ROW_HEIGHT, self.board.height())

    def test_a_card_that_leaves_the_order_is_hidden_and_keeps_its_tile(self):
        self.board.show_order(DEFAULT_ORDER)
        tile = self.board.tile("budget")
        rest = [card_id for card_id in DEFAULT_ORDER if card_id != "budget"]
        self.board.show_order(rest)
        self.assertTrue(tile.isHidden())
        self.assertIsNone(self.board.target("budget"))
        self.assertEqual(rects_of(rest)["top_expenses"], self.board.tile("top_expenses").geometry())
        self.board.show_order(DEFAULT_ORDER)
        self.assertIs(tile, self.board.tile("budget"))
        self.assertFalse(tile.isHidden())

    def test_an_empty_board_says_so_and_keeps_one_row_of_room(self):
        hint = self.board.findChild(QLabel)
        self.board.show_order(["budget"])
        self.assertTrue(hint.isHidden())
        self.board.show_order([])
        self.assertFalse(hint.isHidden())
        self.assertIn("No card is on the dashboard", hint.text())
        self.assertEqual(CardBoard.ROW_HEIGHT, self.board.height())

    def test_the_card_in_the_hand_is_an_empty_place(self):
        self.board.show_order(DEFAULT_ORDER, slot="budget")
        tile = self.board.tile("budget")
        self.assertTrue(tile.is_slot())
        self.assertEqual("card-slot", tile.property("role"))
        self.assertTrue(all(label.isHidden() for label in tile.findChildren(QLabel)))
        self.assertEqual("card-tile", self.board.tile("cash_flow").property("role"))
        self.board.show_order(DEFAULT_ORDER)
        self.assertFalse(tile.is_slot())
        self.assertEqual("card-tile", tile.property("role"))
        self.assertFalse(any(label.isHidden() for label in tile.findChildren(QLabel)))

    def test_a_tile_slides_to_another_cell(self):
        self.jump(60)
        self.board.show_order(["budget", "cash_flow"])
        was = self.board.tile("budget").geometry()
        self.board.show_order(["cash_flow", "budget"])
        target = rects_of(["cash_flow", "budget"])["budget"]
        self.assertEqual(target, self.board.target("budget"))
        self.assertNotEqual(was, target)
        self.assertEqual(was, self.board.tile("budget").geometry())          # still on its way
        QTest.qWait(150)
        self.assertEqual(target, self.board.tile("budget").geometry())

    def test_a_tile_that_comes_to_the_board_appears_in_its_cell(self):
        self.jump(60)
        self.board.show_order(["budget"])
        self.board.show_order(["budget", "cash_flow"])
        self.assertEqual(rects_of(["budget", "cash_flow"])["cash_flow"], self.board.tile("cash_flow").geometry())
        # And one that comes back does not slide from where it was hidden
        self.board.show_order(["cash_flow"])
        self.board.show_order(["cash_flow", "budget"])
        self.assertEqual(rects_of(["cash_flow", "budget"])["budget"], self.board.tile("budget").geometry())

    def test_a_slide_is_not_started_again_by_an_order_that_sends_the_tile_to_the_same_cell(self):
        self.jump(400)
        self.board.show_order(["budget", "cash_flow", "biggest_movers"])
        self.board.show_order(["cash_flow", "budget", "biggest_movers"])
        slide = self.board._moves["budget"]
        QTest.qWait(60)
        on_its_way = slide.currentTime()
        self.assertGreater(on_its_way, 0)
        # Another card goes; the cell of Budget is the same
        self.board.show_order(["cash_flow", "budget"])
        self.assertEqual(QAbstractAnimation.Running, slide.state())
        self.assertGreaterEqual(slide.currentTime(), on_its_way)

    def test_the_same_order_again_lays_nothing_out(self):
        self.board.show_order(DEFAULT_ORDER, slot="budget")
        with mock.patch.object(self.board, "_lay") as lay:
            self.board.show_order(list(DEFAULT_ORDER), slot="budget")
            lay.assert_not_called()
            self.board.show_order(DEFAULT_ORDER)
            lay.assert_called_once()

    def test_a_new_width_moves_the_tiles_at_once(self):
        self.jump(400)
        self.board.show_order(DEFAULT_ORDER)
        self.host.show()                                     # a hidden widget gets no resize event
        self.board.resize(810, self.board.height())
        flush()
        expected = rects_of(DEFAULT_ORDER, 810)
        for card_id in DEFAULT_ORDER:
            self.assertEqual(expected[card_id], self.board.tile(card_id).geometry(), card_id)

    def test_a_dragged_card_goes_to_the_place_nearest_the_pointer(self):
        others = ["cash_flow", "budget", "top_expenses", "recent_transactions"]
        self.board.show_order(others)
        row = CardBoard.ROW_HEIGHT + CardBoard.GAP
        self.assertEqual(0, self.board.drop_index(others, "biggest_movers", QPoint(300, 10)))
        self.assertEqual(1, self.board.drop_index(others, "biggest_movers", QPoint(300, row + 10)))
        # Below the last row. A whole card after one half card waits for the row to fill, so the places before and
        # after the second half card draw the same grid, and the first of them is the answer.
        self.assertEqual(3, self.board.drop_index(others, "biggest_movers", QPoint(300, 5 * row)))
        self.assertEqual(2, self.board.drop_index(others[:2], "biggest_movers", QPoint(300, 5 * row)))

    def test_the_cross_of_a_tile_asks_to_take_the_card_off(self):
        self.board.show_order(DEFAULT_ORDER)
        asked = []
        self.board.removeAsked.connect(asked.append)
        self.board.tile("budget")._remove.click()
        self.assertEqual(["budget"], asked)


class TestPickingUp(WidgetCase):
    """A tile says it was picked up once the pointer has gone far enough with the button down."""

    def setUp(self):
        super().setUp()
        self.board = CardBoard(self.host)
        self.board.resize(WIDTH, 10)
        self.board.show_order(DEFAULT_ORDER)
        self.tile = self.board.tile("budget")
        self.picked = []
        self.board.picked.connect(lambda card_id, at: self.picked.append((card_id, at)))
        self.far = QApplication.startDragDistance() + 2

    def move(self, x, held=None):
        """Send the tile a move of the pointer to ``x`` with a button held (``QTest.mouseMove`` holds none)."""
        at = QPoint(x, 20)
        buttons = Qt.LeftButton if held is None else held
        QApplication.sendEvent(self.tile, QMouseEvent(QEvent.MouseMove, QPointF(at), QPointF(self.tile.mapToGlobal(at)),
                                                      Qt.NoButton, buttons, Qt.NoModifier))

    def test_a_press_and_a_move_pick_the_card_up_once(self):
        QTest.mousePress(self.tile, Qt.LeftButton, pos=QPoint(40, 20))
        self.move(40 + self.far)
        self.move(40 + 3 * self.far)
        self.assertEqual(["budget"], [card_id for card_id, _ in self.picked])
        self.assertEqual(self.tile.mapToGlobal(QPoint(40 + self.far, 20)), self.picked[0][1])

    def test_a_click_picks_nothing_up(self):
        QTest.mouseClick(self.tile, Qt.LeftButton, pos=QPoint(40, 20))
        self.move(40 + self.far, held=Qt.NoButton)
        self.move(40 + 2 * self.far)                         # a button that was pressed somewhere else
        self.assertEqual([], self.picked)

    def test_a_small_move_picks_nothing_up(self):
        QTest.mousePress(self.tile, Qt.LeftButton, pos=QPoint(40, 20))
        self.move(40 + self.far - 3)
        self.assertEqual([], self.picked)

    def test_the_other_button_picks_nothing_up(self):
        QTest.mousePress(self.tile, Qt.RightButton, pos=QPoint(40, 20))
        self.move(40 + self.far, held=Qt.RightButton)
        self.move(40 + 2 * self.far, held=Qt.LeftButton | Qt.RightButton)
        self.assertEqual([], self.picked)

    def test_a_press_whose_release_the_tile_never_saw_is_forgotten(self):
        # The release can be lost (another window came in front with the button down)
        QTest.mousePress(self.tile, Qt.LeftButton, pos=QPoint(40, 20))
        self.move(40 + self.far, held=Qt.RightButton)        # a later move, the left button is up
        self.move(40 + 2 * self.far)
        self.assertEqual([], self.picked)


class StoreCase(WidgetCase):
    """A board and a store side by side, as on the page, with their arranger."""

    def setUp(self):
        super().setUp()
        row = QHBoxLayout(self.host)
        row.setContentsMargins(0, 0, 0, 0)
        column = QVBoxLayout()
        self.board = CardBoard()
        column.addWidget(self.board)
        column.addStretch(1)
        row.addLayout(column, stretch=1)
        self.store = CardStore()
        row.addWidget(self.store)
        self.arranger = CardArranger(self.board, self.store, self.host)
        self.changes = []
        self.arranger.changed.connect(self.changes.append)
        self.host.show()
        flush()

    def open_store(self):
        self.store.slide_to(True)
        QTest.qWait(300)                                     # the slide

    def over(self, card_id, dx=20, dy=10):
        """A point of the screen inside the cell that a card has on the board."""
        return self.board.mapToGlobal(self.board.target(card_id).topLeft() + QPoint(dx, dy))

    def entry(self, card_id):
        return next(entry for entry in self.store.findChildren(StoreEntry) if entry.card_id == card_id)


class TestTheStore(StoreCase):
    def test_it_starts_folded_away_and_its_button_opens_it(self):
        self.assertFalse(self.store.is_open())
        self.assertEqual(0, self.store.width())
        toggle = self.store.make_toggle()
        self.addCleanup(toggle.deleteLater)
        self.assertFalse(toggle.isChecked())
        toggle.setChecked(True)
        self.assertTrue(self.store.is_open())
        QTest.qWait(300)
        self.assertEqual(CardStore.WIDTH, self.store.width())
        toggle.setChecked(False)
        self.assertFalse(self.store.is_open())

    def test_it_lists_the_cards_that_are_off_the_dashboard_under_their_groups(self):
        layout = hide(hide(hide(default_layout(), "top_expenses"), "cash_flow"), "category_breakdown")
        self.store.set_layout(layout)
        flush()
        self.assertEqual(["cash_flow", "category_breakdown", "top_expenses"], self.store.entries())   # registry order
        texts = [label.text() for label in self.store.findChildren(QLabel)]
        self.assertIn("TRENDS", texts)
        self.assertIn("SPENDING", texts)
        self.assertNotIn("GOALS", texts)                     # no card of that group is off
        self.assertIn("Cash flow", texts)
        self.assertNotIn("Every card is on the dashboard.", texts)

    def test_with_every_card_on_the_dashboard_it_says_so(self):
        self.store.set_layout(hide(default_layout(), "budget"))
        self.store.set_layout(default_layout())
        flush()
        self.assertEqual([], self.store.entries())
        self.assertEqual([], self.store.findChildren(StoreEntry))
        self.assertIn("Every card is on the dashboard.", [label.text() for label in self.store.findChildren(QLabel)])

    def test_reset_is_for_a_layout_that_is_not_the_default(self):
        self.store.set_layout(default_layout())
        self.assertFalse(self.store._reset.isEnabled())
        self.store.set_layout(put(default_layout(), "budget", 0))
        self.assertTrue(self.store._reset.isEnabled())

    def test_a_point_is_over_the_store_only_while_it_is_open(self):
        inside = QPoint(self.host.width() - 40, 100)
        self.assertFalse(self.store.holds(self.host.mapToGlobal(inside)))
        self.open_store()
        self.assertTrue(self.store.holds(self.host.mapToGlobal(inside)))
        self.assertFalse(self.store.holds(self.host.mapToGlobal(QPoint(100, 100))))
        self.store.slide_to(False)
        self.assertFalse(self.store.holds(self.host.mapToGlobal(inside)))

    def test_it_says_when_a_drop_would_take_the_card_off(self):
        self.assertEqual("false", self.store.property("dropTarget"))
        resting = self.store.note()
        self.store.set_drop_target(True)
        self.assertEqual("true", self.store.property("dropTarget"))
        self.assertIn("take it off", self.store.note())
        self.store.set_drop_target(False)
        self.assertEqual(("false", resting), (self.store.property("dropTarget"), self.store.note()))


class TestArrangingWithButtons(StoreCase):
    def test_it_starts_with_the_default_layout(self):
        self.assertEqual(default_layout(), self.arranger.layout())
        self.assertEqual(tuple(DEFAULT_ORDER), self.board.order())
        self.assertEqual([], self.store.entries())

    def test_the_cross_takes_a_card_off_and_the_store_offers_it(self):
        self.board.tile("budget")._remove.click()
        expected = hide(default_layout(), "budget")
        self.assertEqual([expected], self.changes)
        self.assertEqual(expected, self.arranger.layout())
        self.assertEqual(expected.shown, self.board.order())
        self.assertEqual(["budget"], self.store.entries())

    def test_the_plus_brings_a_card_back_after_the_others(self):
        self.arranger.set_layout(hide(default_layout(), "cash_flow"))
        self.entry("cash_flow").findChild(type(self.store.make_toggle())).click()
        expected = show(hide(default_layout(), "cash_flow"), "cash_flow")
        self.assertEqual([expected], self.changes)
        self.assertEqual("cash_flow", self.board.order()[-1])
        self.assertEqual([], self.store.entries())

    def test_reset_goes_back_to_the_default(self):
        self.arranger.set_layout(put(hide(default_layout(), "cash_flow"), "budget", 0))
        self.store._reset.click()
        self.assertEqual([default_layout()], self.changes)
        self.assertEqual(tuple(DEFAULT_ORDER), self.board.order())

    def test_a_layout_that_is_given_is_shown_and_not_said(self):
        layout = hide(default_layout(), "budget")
        self.arranger.set_layout(layout)
        self.assertEqual([], self.changes)
        self.assertEqual((layout.shown, ["budget"]), (self.board.order(), self.store.entries()))


class TestDragging(StoreCase):
    def test_a_card_in_the_hand_shows_what_a_drop_would_give_and_changes_nothing_yet(self):
        self.arranger.begin("budget", self.over("budget"))
        self.assertEqual("budget", self.arranger.dragged())
        self.assertTrue(self.board.is_tracking())
        self.arranger.move_to(self.over("cash_flow"))
        expected = put(default_layout(), "budget", 0)
        self.assertEqual(expected, self.arranger.preview())
        self.assertEqual((expected.shown, "budget"), (self.board.order(), self.board.slot()))
        self.assertEqual("budget", self.board.order()[0])
        self.assertEqual(default_layout(), self.arranger.layout())
        self.assertEqual([], self.changes)

    def test_a_drop_makes_it_the_layout(self):
        self.arranger.begin("budget", self.over("budget"))
        self.arranger.move_to(self.over("cash_flow"))
        self.arranger.drop()
        expected = put(default_layout(), "budget", 0)
        self.assertEqual([expected], self.changes)
        self.assertEqual(expected, self.arranger.layout())
        self.assertEqual((expected.shown, None), (self.board.order(), self.board.slot()))
        self.assertIsNone(self.arranger.dragged())
        self.assertFalse(self.board.is_tracking())

    def test_a_drop_where_the_card_was_changes_nothing(self):
        home = self.over("budget")
        self.arranger.begin("budget", home)
        self.arranger.move_to(self.over("cash_flow"))
        self.assertEqual("budget", self.board.order()[0])
        self.arranger.move_to(home)
        self.arranger.drop()
        self.assertEqual([], self.changes)
        self.assertEqual((tuple(DEFAULT_ORDER), None), (self.board.order(), self.board.slot()))

    def test_a_drag_that_is_given_up_puts_the_card_back(self):
        self.arranger.begin("budget", self.over("budget"))
        self.arranger.move_to(self.over("cash_flow"))
        self.arranger.cancel()
        self.assertEqual([], self.changes)
        self.assertEqual(default_layout(), self.arranger.layout())
        self.assertEqual((tuple(DEFAULT_ORDER), None), (self.board.order(), self.board.slot()))
        self.assertFalse(self.board.is_tracking())
        self.arranger.drop()                                 # nothing in the hand: nothing happens
        self.assertEqual([], self.changes)

    def test_giving_a_drag_up_builds_no_widget(self):
        # The window can be on its way out when the drag is given up (see ``CardArranger.cancel``)
        self.arranger.begin("budget", self.over("budget"))
        self.arranger.move_to(self.over("cash_flow"))
        flush()                                              # the tile that the picture was drawn from goes
        children = len(self.host.findChildren(QWidget))
        with mock.patch.object(self.store, "set_layout") as listed:
            self.arranger.cancel()
            listed.assert_not_called()
        flush()                                              # the picture of the card goes
        self.assertEqual(children - 1, len(self.host.findChildren(QWidget)))

    def test_a_window_that_is_deleted_with_a_card_in_the_hand_takes_the_drag_with_it(self):
        self.arranger.begin("budget", self.over("budget"))
        self.arranger.move_to(self.over("cash_flow"))
        self.host.deleteLater()
        flush()                                              # a redraw of the store here aborted the process
        self.assertIsNone(QWidget.mouseGrabber())
        self.assertEqual([], self.changes)

    def test_a_card_over_the_store_would_go_off_the_dashboard(self):
        self.open_store()
        at = self.store.mapToGlobal(QPoint(40, 200))
        self.arranger.begin("budget", self.over("budget"))
        self.arranger.move_to(at)
        expected = hide(default_layout(), "budget")
        self.assertEqual((expected.shown, None), (self.board.order(), self.board.slot()))
        self.assertEqual("true", self.store.property("dropTarget"))
        self.arranger.move_to(self.over("cash_flow"))        # and back over the board
        self.assertEqual("false", self.store.property("dropTarget"))
        self.assertEqual("budget", self.board.slot())
        self.arranger.move_to(at)
        self.arranger.drop()
        self.assertEqual([expected], self.changes)
        self.assertEqual(["budget"], self.store.entries())
        self.assertEqual("false", self.store.property("dropTarget"))

    def test_a_closed_store_takes_no_card(self):
        at = self.host.mapToGlobal(QPoint(self.host.width() - 5, 200))
        self.arranger.begin("budget", self.over("budget"))
        self.arranger.move_to(at)
        self.assertIn("budget", self.board.order())
        self.arranger.drop()
        self.assertNotIn("budget", self.arranger.layout().hidden)

    def test_a_card_of_the_store_is_dragged_to_a_place_of_the_board(self):
        start = hide(default_layout(), "budget")
        self.arranger.set_layout(start)
        self.open_store()
        self.arranger.begin("budget", self.store.mapToGlobal(QPoint(40, 120)))
        self.assertEqual("false", self.store.property("dropTarget"))      # it is off already: nothing to say
        self.assertEqual(start.shown, self.board.order())
        self.arranger.move_to(self.over("cash_flow"))
        expected = put(start, "budget", 0)
        self.assertEqual((expected.shown, "budget"), (self.board.order(), self.board.slot()))
        self.arranger.drop()
        self.assertEqual([expected], self.changes)
        self.assertEqual([], self.store.entries())

    def test_a_card_of_the_store_that_is_let_go_over_the_store_stays_there(self):
        start = hide(default_layout(), "budget")
        self.arranger.set_layout(start)
        self.open_store()
        self.arranger.begin("budget", self.store.mapToGlobal(QPoint(40, 120)))
        self.arranger.move_to(self.over("cash_flow"))
        self.arranger.move_to(self.store.mapToGlobal(QPoint(40, 200)))
        self.arranger.drop()
        self.assertEqual([], self.changes)
        self.assertEqual(start, self.arranger.layout())

    def test_one_card_at_a_time_and_only_a_card_that_exists(self):
        self.arranger.begin("no_such_card", self.over("budget"))
        self.assertIsNone(self.arranger.dragged())
        self.assertFalse(self.board.is_tracking())
        self.arranger.begin("budget", self.over("budget"))
        self.arranger.begin("cash_flow", self.over("cash_flow"))
        self.assertEqual("budget", self.arranger.dragged())

    def test_another_layout_ends_the_drag(self):
        self.arranger.begin("budget", self.over("budget"))
        self.arranger.move_to(self.over("cash_flow"))
        self.arranger.set_layout(hide(default_layout(), "cash_flow"))
        self.assertIsNone(self.arranger.dragged())
        self.assertFalse(self.board.is_tracking())
        self.assertEqual([], self.changes)
        self.assertIsNone(self.board.slot())

    def test_the_picture_of_the_card_follows_the_pointer_inside_the_window(self):
        self.assertIsNone(self.arranger._ghost)
        at = self.over("budget", dx=60, dy=20)
        self.arranger.begin("budget", at)
        ghost = self.arranger._ghost
        self.assertIs(self.host, ghost.parent())             # a child of the page, never a window of its own
        self.assertFalse(ghost.isWindow())
        self.assertFalse(ghost.isHidden())
        self.assertTrue(ghost.testAttribute(Qt.WA_TransparentForMouseEvents))
        self.assertFalse(ghost.pixmap().isNull())
        self.assertEqual(self.host.mapFromGlobal(at) - QPoint(60, 20), ghost.pos())     # held where it was taken
        there = self.over("cash_flow", dx=200, dy=5)
        self.arranger.move_to(there)
        self.assertEqual(self.host.mapFromGlobal(there) - QPoint(60, 20), ghost.pos())
        self.arranger.drop()
        self.assertIsNone(self.arranger._ghost)
        flush()
        self.assertEqual([], [label for label in self.host.findChildren(QLabel) if label.parent() is self.host])


class TestTheMouseDuringADrag(StoreCase):
    """The board has the mouse while a card is in the hand: the moves and the release come to it."""

    def setUp(self):
        super().setUp()
        self.arranger.begin("budget", self.over("budget"))

    def test_the_board_takes_the_mouse_and_gives_it_back(self):
        self.assertIs(self.board, QWidget.mouseGrabber())
        self.assertIs(self.board, QWidget.keyboardGrabber())
        self.arranger.drop()
        self.assertIsNone(QWidget.mouseGrabber())
        self.assertIsNone(QWidget.keyboardGrabber())

    def test_a_move_and_a_release_on_the_board_move_and_drop_the_card(self):
        at = self.board.target("cash_flow").topLeft() + QPoint(20, 10)
        QTest.mouseMove(self.board, at)
        self.assertEqual("budget", self.board.order()[0])
        QTest.mouseRelease(self.board, Qt.LeftButton, pos=at)
        self.assertEqual([put(default_layout(), "budget", 0)], self.changes)
        self.assertIsNone(self.arranger.dragged())

    def test_escape_gives_the_drag_up(self):
        QTest.mouseMove(self.board, self.board.target("cash_flow").topLeft() + QPoint(20, 10))
        QTest.keyClick(self.board, Qt.Key_Escape)
        self.assertIsNone(self.arranger.dragged())
        self.assertEqual(([], tuple(DEFAULT_ORDER)), (self.changes, self.board.order()))

    def test_another_key_does_nothing(self):
        QTest.keyClick(self.board, Qt.Key_A)
        self.assertEqual("budget", self.arranger.dragged())

    def test_a_board_that_is_hidden_gives_the_drag_up(self):
        self.board.hide()
        self.assertIsNone(self.arranger.dragged())
        self.assertFalse(self.board.is_tracking())
        self.assertEqual([], self.changes)

    def test_a_window_that_loses_the_keyboard_gives_the_drag_up(self):
        QApplication.sendEvent(self.board, QEvent(QEvent.WindowDeactivate))
        self.assertIsNone(self.arranger.dragged())
        self.assertEqual([], self.changes)


class TestADragWithTheMouse(StoreCase):
    """The whole drag as the window gets it: a press on a tile, moves and a release, wherever they land."""

    def at(self, point):
        """A point of the board in the coordinates of the window."""
        return self.board.mapTo(self.host, point)

    def test_press_move_release(self):
        window = self.host.windowHandle()
        start = self.board.target("budget").topLeft() + QPoint(40, 20)
        goal = self.board.target("cash_flow").topLeft() + QPoint(40, 10)
        far = QApplication.startDragDistance() + 2
        QTest.mousePress(window, Qt.LeftButton, Qt.NoModifier, self.at(start))
        QTest.mouseMove(window, self.at(start + QPoint(far, 0)))
        self.assertEqual("budget", self.arranger.dragged())
        # The tile that was pressed is now an empty place; the events still arrive
        QTest.mouseMove(window, self.at(goal))
        self.assertEqual(("budget", "budget"), (self.board.order()[0], self.board.slot()))
        QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, self.at(goal))
        self.assertIsNone(self.arranger.dragged())
        self.assertEqual([put(default_layout(), "budget", 0)], self.changes)
        self.assertIsNone(QWidget.mouseGrabber())
        # And the next press starts a new drag, of another card
        QTest.mousePress(window, Qt.LeftButton, Qt.NoModifier, self.at(self.board.target("cash_flow").center()))
        QTest.mouseMove(window, self.at(self.board.target("cash_flow").center() + QPoint(far, 0)))
        self.assertEqual("cash_flow", self.arranger.dragged())
        QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, self.at(self.board.target("cash_flow").center()))
        self.assertIsNone(self.arranger.dragged())

    def test_a_click_on_a_tile_changes_nothing(self):
        window = self.host.windowHandle()
        at = self.at(self.board.target("budget").topLeft() + QPoint(40, 20))
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, at)
        self.assertIsNone(self.arranger.dragged())
        self.assertEqual([], self.changes)
