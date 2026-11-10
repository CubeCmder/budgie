"""Customize mode of the Overview, on the page: the cards follow the layout, and the layout follows the project."""
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from unittest import mock
from uuid import uuid4

import pytest

from budgie.gui.logic.card_grid import place
from budgie.gui.logic.card_registry import DEFAULT_ORDER
from budgie.gui.logic.dashboard_layout import SETTING, default_layout, encode, hide, put, show, widths
from budgie.ledger.records.transaction import TransactionRecord
from budgie.utils.timeutil import as_utc
from tests.gui.test_gui_smoke import HAVE_QT, GuiCase, flush

pytestmark = pytest.mark.integration

if HAVE_QT:
    from PyQt5.QtCore import QEvent, QObject, QPoint
    from PyQt5.QtWidgets import QWidget

    from budgie.gui.widgets.card_arranger import CardBoard


class CustomizeCase(GuiCase):
    def setUp(self):
        super().setUp()
        self.seed()
        self.overview = self.page("Dashboard")
        self.board, self.store, self.arranger = self.overview._board, self.overview._store, self.overview._arranger
        slide = CardBoard.DURATION_MS
        CardBoard.DURATION_MS = 0                            # a tile is at its place at once
        self.addCleanup(setattr, CardBoard, "DURATION_MS", slide)
        flush()

    def customize(self):
        self.overview._customize_btn.click()

    def done(self):
        self.overview._done_btn.click()

    def take_off(self, card_id):
        """Press the × of a card of the board."""
        self.board.tile(card_id)._remove.click()

    def drag(self, card_id, onto):
        """Pick a card up, hold it over the cell that another card of the board has now, and let it go."""
        start = self.board.mapToGlobal(self.board.target(card_id).topLeft() + QPoint(40, 20))
        goal = self.board.mapToGlobal(self.board.target(onto).topLeft() + QPoint(20, 10))    # before the cards move
        self.arranger.begin(card_id, start)
        self.arranger.move_to(goal)
        self.arranger.drop()

    def kept(self):
        """What the project file keeps of the layout."""
        return self.projects.view_setting(SETTING)

    def shown_ids(self):
        return [card.info.id for card in self.overview._cards]

    def cells(self):
        """The cell of every card of the grid, by id: ``(row, column, row span, column span)``."""
        grid = self.overview._grid
        return {card.info.id: grid.getItemPosition(grid.indexOf(card)) for card in self.overview._cards}

    def add_a_transaction(self):
        extra = TransactionRecord(uuid4(), self.account.id, as_utc(datetime(2026, 2, 3)), Decimal("-7"), "NEW")
        self.projects.apply(lambda s: s.with_transactions([extra]), "Add")
        flush()


class TestTheMode(CustomizeCase):
    def test_the_dashboard_starts_as_the_registry_orders_it_and_the_project_keeps_nothing(self):
        self.assertEqual(default_layout(), self.overview.card_layout())
        self.assertEqual(list(DEFAULT_ORDER), self.shown_ids())
        self.assertIsNone(self.kept())
        self.assertFalse(self.overview.is_arranging())
        self.assertFalse(self.store.is_open())

    def test_customize_folds_the_cards_and_done_brings_the_dashboard_back(self):
        page = self.overview
        self.customize()
        self.assertTrue(page.is_arranging())
        self.assertTrue(page._grid_host.isHidden())
        self.assertFalse(page._arrange_host.isHidden())
        self.assertEqual(tuple(DEFAULT_ORDER), self.board.order())
        for button in (page._auto_btn, page._rerun_btn, page._customize_btn):
            self.assertTrue(button.isHidden(), button.text())
        self.assertFalse(page._done_btn.isHidden())
        self.assertFalse(page._store_toggle.isHidden())
        self.assertTrue(self.store.is_open())
        self.assertTrue(page._store_toggle.isChecked())

        self.done()
        self.assertFalse(page.is_arranging())
        self.assertFalse(page._grid_host.isHidden())
        self.assertTrue(page._arrange_host.isHidden())
        for button in (page._auto_btn, page._rerun_btn, page._customize_btn):
            self.assertFalse(button.isHidden(), button.text())
        self.assertTrue(page._done_btn.isHidden())
        self.assertTrue(page._store_toggle.isHidden())
        self.assertFalse(self.store.is_open())

    def test_the_stat_cards_stay_where_they_are(self):
        page = self.overview
        stats = (page._stat_income, page._stat_expenses, page._stat_savings, page._stat_net)
        self.customize()
        self.assertFalse(any(card.isHidden() for card in stats))
        self.assertNotIn(page._stat_income, page._arrange_host.findChildren(QWidget))
        self.take_off("budget")
        self.assertFalse(any(card.isHidden() for card in stats))

    def test_the_filter_panel_gives_its_room_and_comes_back(self):
        page = self.overview
        self.assertTrue(page._panel.is_open())
        self.customize()
        self.assertFalse(page._panel.is_open())
        self.assertFalse(page._filter_toggle.isChecked())
        self.done()
        self.assertTrue(page._panel.is_open())
        self.assertTrue(page._filter_toggle.isChecked())

    def test_a_filter_panel_that_was_folded_before_stays_folded(self):
        page = self.overview
        page._filter_toggle.setChecked(False)
        self.customize()
        self.done()
        self.assertFalse(page._panel.is_open())

    def test_the_store_can_be_folded_away_while_arranging_and_opens_again_the_next_time(self):
        page = self.overview
        self.customize()
        page._store_toggle.setChecked(False)
        self.assertFalse(self.store.is_open())
        self.assertTrue(page.is_arranging())
        self.done()
        self.customize()
        self.assertTrue(self.store.is_open())

    def test_done_with_a_card_in_the_hand_puts_it_back(self):
        self.customize()
        home = self.board.mapToGlobal(self.board.target("budget").topLeft() + QPoint(40, 20))
        self.arranger.begin("budget", home)
        self.arranger.move_to(self.board.mapToGlobal(QPoint(40, 5)))
        self.assertEqual("budget", self.board.order()[0])
        self.done()
        self.assertIsNone(self.arranger.dragged())
        self.assertEqual(default_layout(), self.overview.card_layout())
        self.assertIsNone(self.kept())

    def test_only_an_open_project_can_be_customized(self):
        self.assertTrue(self.overview._customize_btn.isEnabled())
        self.projects.close_project()
        flush()
        self.assertFalse(self.overview._customize_btn.isEnabled())

    def test_another_project_ends_the_mode(self):
        self.customize()
        self.projects.close_project()
        flush()
        self.assertFalse(self.overview.is_arranging())
        self.assertFalse(self.overview._grid_host.isHidden())
        self.assertFalse(self.overview._customize_btn.isHidden())
        self.assertFalse(self.store.is_open())


class TestTheCardsFollowTheLayout(CustomizeCase):
    def test_a_card_that_is_taken_off_leaves_the_grid_and_the_rows_stay_full(self):
        self.customize()
        self.take_off("recent_transactions")
        expected = hide(default_layout(), "recent_transactions")
        self.assertEqual(expected, self.overview.card_layout())
        self.assertEqual(list(expected.shown), self.shown_ids())
        self.assertTrue(self.overview._built["recent_transactions"].isHidden())
        self.assertEqual(-1, self.overview._grid.indexOf(self.overview._built["recent_transactions"]))
        cells = self.cells()
        # The half card that is left alone takes the whole row
        self.assertEqual((4, 0, 1, 2), cells["top_expenses"])
        self.assertEqual((5, 0, 1, 2), cells["categorization_health"])
        self.assertEqual(["recent_transactions"], self.store.entries())

    def test_the_grid_is_the_one_that_place_gives_for_the_order(self):
        self.customize()
        self.drag("top_expenses", onto="cash_flow")
        self.drag("categorization_health", onto="top_expenses")
        order = self.overview.card_layout().shown
        self.assertNotEqual(tuple(DEFAULT_ORDER), order)
        self.assertEqual(list(order), self.shown_ids())
        expected = {order[cell.index]: (cell.row, cell.column, 1, cell.span) for cell in place(widths(order))}
        self.assertEqual(expected, self.cells())

    def test_a_card_that_is_dragged_takes_the_place_it_is_dropped_at(self):
        self.customize()
        self.drag("budget", onto="cash_flow")
        self.assertEqual(put(default_layout(), "budget", 0), self.overview.card_layout())
        self.assertEqual("budget", self.shown_ids()[0])
        self.assertEqual((0, 0, 1, 2), self.cells()["budget"])
        self.assertEqual((1, 0, 1, 2), self.cells()["cash_flow"])

    def test_a_card_comes_back_as_the_card_it_was(self):
        card = self.overview._built["top_expenses"]
        self.customize()
        self.take_off("top_expenses")
        self.store.addAsked.emit("top_expenses")
        self.assertIs(card, self.overview._built["top_expenses"])
        self.assertFalse(card.isHidden())
        self.assertEqual(show(hide(default_layout(), "top_expenses"), "top_expenses"), self.overview.card_layout())
        # After the others, which is beside the other half card: the whole card after them waits for the row to fill
        self.assertEqual((4, 0, 1, 1), self.cells()["recent_transactions"])
        self.assertEqual((4, 1, 1, 1), self.cells()["top_expenses"])
        self.assertEqual((5, 0, 1, 2), self.cells()["categorization_health"])

    def test_a_card_that_came_back_asks_for_transactions_once(self):
        asked = []
        self.overview.showTransactionsFor.connect(asked.append)
        self.customize()
        self.take_off("top_expenses")
        self.store.addAsked.emit("top_expenses")
        self.overview._built["top_expenses"].showCategories.emit({("cat", "x")})
        self.assertEqual([{("cat", "x")}], asked)

    def test_with_no_card_the_dashboard_says_where_to_get_some(self):
        page = self.overview
        self.assertTrue(page._empty.isHidden())
        self.customize()
        for card_id in DEFAULT_ORDER:
            self.take_off(card_id)
        self.assertEqual([], self.shown_ids())
        self.assertTrue(page._empty.isHidden())              # the board says it while arranging
        self.done()
        self.assertFalse(page._empty.isHidden())
        self.assertIn("Customize", page._empty.text())
        self.customize()
        self.store._reset.click()
        self.done()
        self.assertTrue(page._empty.isHidden())
        self.assertEqual(list(DEFAULT_ORDER), self.shown_ids())


class TestOnlyTheCardsOfTheDashboardDraw(CustomizeCase):
    def test_a_card_that_is_off_is_not_drawn_and_draws_once_when_it_comes_back(self):
        card = self.overview._built["budget"]
        other = self.overview._built["cash_flow"]
        self.customize()
        self.take_off("budget")
        with mock.patch.object(card, "refresh", wraps=card.refresh) as drawn, \
                mock.patch.object(other, "refresh", wraps=other.refresh) as other_drawn:
            self.add_a_transaction()
            drawn.assert_not_called()
            other_drawn.assert_called_once()
            self.store.addAsked.emit("budget")
            drawn.assert_called_once_with(self.overview._context)
            other_drawn.assert_called_once()                 # it had drawn this set already
            self.drag("budget", onto="cash_flow")            # a new order is no new set
            drawn.assert_called_once()

    def test_a_card_that_was_off_when_the_project_opened_is_made_when_it_comes(self):
        self.customize()
        self.take_off("budget")
        self.done()
        path = self.projects.path
        self.projects.close_project()
        self.assertTrue(self.projects.open_project(path), self.projects.last_error)
        # A window that starts with the project, as the app does: it has made no card but the ones of the layout
        from budgie.gui.app import MainWindow
        second = MainWindow()
        self.addCleanup(flush)
        self.addCleanup(second.deleteLater)
        self.addCleanup(second.close)
        flush()
        page = second._pages["Dashboard"]
        self.assertNotIn("budget", page._built)
        self.assertEqual(hide(default_layout(), "budget"), page.card_layout())
        page._customize_btn.click()
        page._store.addAsked.emit("budget")
        self.assertIn("budget", page._built)
        self.assertFalse(page._built["budget"].isHidden())
        self.assertIn("budget", page._fresh)                 # drawn with the set the others show


class TestTheLayoutFollowsTheProject(CustomizeCase):
    def arrange(self):
        """Take a card off and move another; returns the layout that this gives."""
        self.customize()
        self.take_off("categorization_health")
        self.drag("budget", onto="cash_flow")
        self.done()
        return put(hide(default_layout(), "categorization_health"), "budget", 0)

    def test_every_change_is_kept_at_once(self):
        self.customize()
        self.take_off("categorization_health")
        self.assertEqual(encode(hide(default_layout(), "categorization_health")), self.kept())
        self.drag("budget", onto="cash_flow")
        self.assertEqual(encode(self.overview.card_layout()), self.kept())
        self.assertIn('"budget"', self.kept())

    def test_the_layout_is_there_when_the_project_opens_again(self):
        expected = self.arrange()
        path = self.projects.path
        self.projects.close_project()
        flush()
        self.assertEqual(default_layout(), self.overview.card_layout())      # no project: the default
        self.assertEqual(list(DEFAULT_ORDER), self.shown_ids())
        self.assertTrue(self.projects.open_project(path), self.projects.last_error)
        flush()
        self.assertEqual(expected, self.overview.card_layout())
        self.assertEqual(list(expected.shown), self.shown_ids())
        self.assertTrue(self.overview._built["categorization_health"].isHidden())
        self.assertEqual((0, 0, 1, 2), self.cells()["budget"])
        # And customize mode starts from it
        self.customize()
        self.assertEqual(expected.shown, self.board.order())
        self.assertEqual(["categorization_health"], self.store.entries())

    def test_another_project_has_its_own_layout(self):
        self.arrange()
        self.assertTrue(self.projects.new_project(Path(self.folder.name) / "other.budgie"), self.projects.last_error)
        flush()
        self.assertEqual(default_layout(), self.overview.card_layout())
        self.assertEqual(list(DEFAULT_ORDER), self.shown_ids())
        self.assertFalse(self.overview._built["categorization_health"].isHidden())
        self.assertIsNone(self.kept())

    def test_the_default_layout_is_kept_as_nothing(self):
        self.arrange()
        self.assertIsNotNone(self.kept())
        self.customize()
        self.store._reset.click()
        self.assertIsNone(self.kept())
        self.assertEqual(default_layout(), self.overview.card_layout())

    def test_the_layout_is_no_part_of_the_ledger(self):
        state, steps = self.projects.state, len(self.projects.history())
        self.arrange()
        self.assertIs(state, self.projects.state)
        self.assertEqual(steps, len(self.projects.history()))

    def test_an_edit_of_the_ledger_leaves_the_layout(self):
        expected = self.arrange()
        self.add_a_transaction()
        self.assertEqual(expected, self.overview.card_layout())
        self.assertEqual(list(expected.shown), self.shown_ids())
        self.assertEqual(encode(expected), self.kept())


class TestNoWindowOfItsOwn(CustomizeCase):
    """Nothing of customize mode is shown before it has a parent: not a card, not the picture of the dragged card."""

    def setUp(self):
        super().setUp()
        self.window.show()
        flush()
        self.strays = []
        self.windows = [self.window]                         # the ones that are meant to be windows
        outer = self

        class Watch(QObject):
            def eventFilter(self, obj, event):
                if event.type() == QEvent.Show and isinstance(obj, QWidget) and obj.isWindow()                         and obj not in outer.windows:
                    outer.strays.append(type(obj).__name__)
                return False

        self.watch = Watch()
        self.app.installEventFilter(self.watch)
        self.addCleanup(self.app.removeEventFilter, self.watch)

    def test_a_whole_session_of_arranging(self):
        self.customize()
        flush()
        self.take_off("budget")
        self.take_off("top_expenses")
        flush()
        self.drag("biggest_movers", onto="cash_flow")
        flush()
        self.arranger.begin("budget", self.store.mapToGlobal(QPoint(40, 120)))      # from the store
        self.arranger.move_to(self.board.mapToGlobal(QPoint(40, 5)))
        flush()
        self.arranger.cancel()
        self.store.addAsked.emit("budget")
        flush()
        self.store._reset.click()
        flush()
        self.done()
        flush()
        self.assertEqual([], self.strays)
        self.assertEqual(default_layout(), self.overview.card_layout())

    def test_a_card_that_is_made_when_it_comes_to_the_dashboard(self):
        # The cards of this window exist already. A window that starts with a card off has not made that card.
        self.customize()
        self.take_off("budget")
        self.done()
        from budgie.gui.app import MainWindow
        second = MainWindow()
        self.windows.append(second)
        self.addCleanup(flush)
        self.addCleanup(second.deleteLater)
        self.addCleanup(second.close)
        second.show()
        second._switch_page(second._page_index["Dashboard"])
        flush()
        page = second._pages["Dashboard"]
        self.assertNotIn("budget", page._built)
        self.assertEqual([], self.strays)
        page._customize_btn.click()
        page._store.addAsked.emit("budget")
        page._done_btn.click()
        flush()
        self.assertFalse(page._built["budget"].isHidden())
        self.assertEqual([], self.strays)


class TestTheStatCardsKeepTheirHeight(CustomizeCase):
    """The stat cards above the grid are as tall as they need, whatever the grid holds and however tall the window is."""

    def test_with_no_card_on_the_dashboard_the_room_is_not_theirs(self):
        page = self.overview
        self.window.resize(1300, 1200)
        self.window.show()
        self.window._switch_page(self.window._page_index["Dashboard"])
        flush()
        wanted = page._stat_income.sizeHint().height()
        self.assertEqual(wanted, page._stat_income.height())
        self.customize()
        for card_id in DEFAULT_ORDER:
            self.take_off(card_id)
        flush()
        self.assertEqual(wanted, page._stat_income.height())
        self.done()
        flush()
        self.assertFalse(page._empty.isHidden())
        self.assertEqual(wanted, page._stat_income.height())
