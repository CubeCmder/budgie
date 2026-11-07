"""The period chips and stepper of the filter panel: they name the two date boxes and move them."""
from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from PyQt5.QtCore import QDate, QPoint, QPointF, Qt
from PyQt5.QtGui import QWheelEvent
from PyQt5.QtWidgets import QApplication

from budgie.gui.logic.period_choice import Choice
from budgie.ledger.records.transaction import TransactionRecord
from budgie.utils.timeutil import as_utc
from tests.gui.test_gui_smoke import GuiCase, flush

pytestmark = pytest.mark.integration


class PeriodCase(GuiCase):
    """A ledger with data from 20 November 2025 to 20 March 2026 (the seeded statement is in January)."""

    def setUp(self):
        super().setUp()
        self.seed()
        extra = [TransactionRecord(uuid4(), self.account.id, as_utc(datetime(*ymd)), Decimal("-5"), "X")
                 for ymd in ((2025, 11, 20), (2026, 3, 20))]
        self.projects.apply(lambda s: s.with_transactions(extra), "Add data")
        flush()
        self.panel = self.page("Transactions")._panel
        self.bar = self.panel._period
        self.reports = []
        self.panel.changed.connect(lambda: self.reports.append(self.panel.state()))

    def dates(self):
        state = self.panel.state()
        return state.date_from, state.date_to

    def click(self, choice):
        self.bar._chips[choice].click()
        flush()


class TestChipsAndSteps(PeriodCase):
    def test_the_data_span_starts_as_all(self):
        self.assertEqual((date(2025, 11, 20), date(2026, 3, 20)), self.dates())
        self.assertIs(Choice.ALL, self.bar.checked())
        self.assertEqual("All data", self.bar._label.text())

    def test_nothing_to_step_to_when_all_the_data_is_shown(self):
        self.assertFalse(self.bar._back.isEnabled())
        self.assertFalse(self.bar._forward.isEnabled())

    def test_month_shows_the_month_of_the_last_day_of_data(self):
        self.click(Choice.MONTH)
        self.assertEqual((date(2026, 3, 1), date(2026, 3, 31)), self.dates())
        self.assertIs(Choice.MONTH, self.bar.checked())
        self.assertEqual("March 2026", self.bar._label.text())

    def test_a_click_reports_one_change_with_both_dates_set(self):
        self.click(Choice.MONTH)
        self.assertEqual(1, len(self.reports))
        self.assertEqual((date(2026, 3, 1), date(2026, 3, 31)), (self.reports[0].date_from, self.reports[0].date_to))

    def test_quarter_and_year(self):
        self.click(Choice.QUARTER)
        self.assertEqual((date(2026, 1, 1), date(2026, 3, 31)), self.dates())
        self.assertEqual("Q1 2026", self.bar._label.text())
        self.click(Choice.YEAR)
        self.assertEqual((date(2026, 1, 1), date(2026, 12, 31)), self.dates())

    def test_week_is_monday_to_sunday(self):
        self.click(Choice.WEEK)
        self.assertEqual((date(2026, 3, 16), date(2026, 3, 22)), self.dates())

    def test_all_gives_back_the_whole_span(self):
        self.click(Choice.MONTH)
        self.click(Choice.ALL)
        self.assertEqual((date(2025, 11, 20), date(2026, 3, 20)), self.dates())
        self.assertIs(Choice.ALL, self.bar.checked())

    def test_the_stepper_goes_back_a_whole_month_at_a_time(self):
        self.click(Choice.MONTH)
        self.bar._back.click()
        self.assertEqual((date(2026, 2, 1), date(2026, 2, 28)), self.dates())
        self.assertEqual("February 2026", self.bar._label.text())
        self.bar._back.click()
        self.assertEqual((date(2026, 1, 1), date(2026, 1, 31)), self.dates())

    def test_the_stepper_goes_forward(self):
        self.click(Choice.MONTH)
        self.bar._back.click()
        self.bar._forward.click()
        self.assertEqual((date(2026, 3, 1), date(2026, 3, 31)), self.dates())

    def test_the_stepper_stops_where_the_data_stops(self):
        self.click(Choice.MONTH)
        self.assertFalse(self.bar._forward.isEnabled())          # March holds the last day of data
        self.assertTrue(self.bar._back.isEnabled())
        for _ in range(4):
            self.bar._back.click()                               # Feb, Jan, Dec, Nov
        self.assertEqual("November 2025", self.bar._label.text())
        self.assertFalse(self.bar._back.isEnabled())             # nothing before the first day of data
        self.assertTrue(self.bar._forward.isEnabled())

    def test_a_step_reports_one_change(self):
        self.click(Choice.MONTH)
        self.reports.clear()
        self.bar._back.click()
        self.assertEqual(1, len(self.reports))


class TestFollowingTheBoxes(PeriodCase):
    def test_a_typed_whole_month_lights_the_month_chip(self):
        self.panel._date_from.setDate(QDate(2026, 2, 1))
        self.panel._date_to.setDate(QDate(2026, 2, 28))
        self.assertIs(Choice.MONTH, self.bar.checked())
        self.assertEqual("February 2026", self.bar._label.text())

    def test_any_other_typed_range_is_custom_and_the_stepper_uses_its_length(self):
        self.panel._date_from.setDate(QDate(2026, 2, 1))
        self.panel._date_to.setDate(QDate(2026, 2, 10))
        self.assertIs(Choice.CUSTOM, self.bar.checked())
        self.assertEqual("Feb 1 – 10, 2026", self.bar._label.text())
        self.bar._back.click()
        self.assertEqual((date(2026, 1, 22), date(2026, 1, 31)), self.dates())

    def test_custom_stays_lit_while_the_person_types_dates_that_happen_to_fit_a_unit(self):
        self.click(Choice.CUSTOM)
        self.assertIs(Choice.CUSTOM, self.bar.checked())
        self.panel._date_from.setDate(QDate(2026, 2, 1))
        self.panel._date_to.setDate(QDate(2026, 2, 28))
        self.assertIs(Choice.CUSTOM, self.bar.checked())

    def test_custom_changes_no_date_and_asks_for_the_boxes(self):
        asked = []
        self.bar.customRequested.connect(lambda: asked.append(True))
        self.click(Choice.CUSTOM)
        self.assertEqual([True], asked)
        self.assertEqual((date(2025, 11, 20), date(2026, 3, 20)), self.dates())
        self.assertEqual([], self.reports)

    def test_another_chip_ends_custom(self):
        self.click(Choice.CUSTOM)
        self.click(Choice.MONTH)
        self.assertIs(Choice.MONTH, self.bar.checked())

    def test_a_step_ends_custom(self):
        self.panel._date_from.setDate(QDate(2026, 2, 1))
        self.panel._date_to.setDate(QDate(2026, 2, 28))
        self.click(Choice.CUSTOM)
        self.bar._back.click()
        self.assertIs(Choice.MONTH, self.bar.checked())

    def test_reset_goes_back_to_all(self):
        self.click(Choice.MONTH)
        self.panel.reset()
        flush()
        self.assertIs(Choice.ALL, self.bar.checked())
        self.assertEqual("All data", self.bar._label.text())

    def test_a_state_from_the_other_panel_is_named_too(self):
        self.click(Choice.MONTH)
        other = self.page("Dashboard")._panel
        flush()
        self.assertIs(Choice.MONTH, other._period.checked())
        self.assertEqual("March 2026", other._period._label.text())

    def test_a_state_applied_to_a_panel_is_named(self):
        # On a panel that no hub feeds and no page redraws, so only apply_state itself can update the chips
        self.click(Choice.MONTH)
        alone = self.page("Export")._panel
        self.assertIs(Choice.ALL, alone._period.checked())
        alone.apply_state(self.panel.state())
        self.assertIs(Choice.MONTH, alone._period.checked())
        self.assertEqual("March 2026", alone._period._label.text())

    def test_a_range_that_a_saved_filter_brings_is_named(self):
        self.click(Choice.QUARTER)
        text = self.panel.saved_text()
        self.click(Choice.ALL)
        self.assertTrue(self.panel.apply_saved_text(text))
        self.assertIs(Choice.QUARTER, self.bar.checked())


class TestTheStrip(PeriodCase):
    def setUp(self):
        super().setUp()
        self.strip = self.bar._strip
        self.bar_ = self.strip._scroll.horizontalScrollBar()

    def test_the_chips_do_not_fit_and_scroll(self):
        self.assertGreater(self.bar_.maximum(), 0)

    def test_the_edge_with_more_chips_behind_it_fades(self):
        self.bar_.setValue(0)
        self.assertEqual((False, True), self.strip.fades())
        self.bar_.setValue(self.bar_.maximum())
        self.assertEqual((True, False), self.strip.fades())
        self.bar_.setValue(self.bar_.maximum() // 2)
        self.assertEqual((True, True), self.strip.fades())

    def test_the_chip_that_is_on_is_scrolled_into_view(self):
        # Scrolling needs the geometry that a visible page has; a hidden one has not been laid out
        self.window.show()
        self.window._switch_page(self.window._page_index["Transactions"])
        flush()
        self.bar_.setValue(self.bar_.maximum())
        self.click(Choice.WEEK)          # the first chip, far from where the strip is scrolled to
        chip = self.bar._chips[Choice.WEEK]
        viewport = self.strip._scroll.viewport()
        left = chip.mapTo(viewport, QPoint(0, 0)).x()
        self.assertGreaterEqual(left, 0)
        self.assertLessEqual(left + chip.width(), viewport.width())

    def test_the_wheel_scrolls_sideways(self):
        self.bar_.setValue(0)
        event = QWheelEvent(QPointF(20, 5), QPointF(20, 5), QPoint(0, 0), QPoint(0, -120), Qt.NoButton,
                            Qt.NoModifier, Qt.NoScrollPhase, False)
        QApplication.sendEvent(self.strip._scroll.viewport(), event)       # where a real wheel arrives
        self.assertGreater(self.bar_.value(), 0)

    def test_a_click_on_a_chip_under_a_fade_still_reaches_it(self):
        self.assertTrue(self.strip._right.testAttribute(Qt.WA_TransparentForMouseEvents))
        self.assertTrue(self.strip._left.testAttribute(Qt.WA_TransparentForMouseEvents))


class TestOnTheExportPage(PeriodCase):
    def test_the_export_panel_has_the_chips_and_keeps_its_own_dates(self):
        panel = self.page("Export")._panel
        panel._period._chips[Choice.MONTH].click()
        flush()
        self.assertEqual((date(2026, 3, 1), date(2026, 3, 31)), (panel.state().date_from, panel.state().date_to))
        self.assertEqual((date(2025, 11, 20), date(2026, 3, 20)), self.dates())          # the Ledger's did not move

    def test_the_chosen_month_limits_the_export(self):
        page = self.page("Export")
        page._panel._period._chips[Choice.MONTH].click()
        flush()
        page._refresh_summary()
        self.assertEqual(1, page._extraction.counts.transactions)


class TestWhatItIsComparedWith(PeriodCase):
    def test_all_the_data_has_no_line(self):
        self.assertTrue(self.bar._hint.isHidden())

    def test_a_month_names_the_month_before(self):
        self.click(Choice.MONTH)
        self.assertFalse(self.bar._hint.isHidden())
        self.assertEqual("Compared with February 2026", self.bar._hint.text())

    def test_a_step_moves_the_line(self):
        self.click(Choice.MONTH)
        self.bar._back.click()
        flush()
        self.assertEqual("Compared with January 2026", self.bar._hint.text())

    def test_a_month_that_is_not_over_says_how_many_days_are_set_against_each_other(self):
        self.bar.show_range(date(2026, 3, 1), date(2026, 3, 31), (date(2025, 11, 20), date(2026, 3, 20)),
                            as_of=date(2026, 3, 12))
        self.assertEqual("Compared with the first 12 days of February 2026", self.bar._hint.text())

    def test_the_line_goes_when_the_range_is_all_again(self):
        self.click(Choice.MONTH)
        self.click(Choice.ALL)
        self.assertTrue(self.bar._hint.isHidden())

    def test_the_export_page_has_no_comparison_to_show(self):
        export_bar = self.window._pages["Export"]._panel._period
        export_bar.show_range(date(2026, 3, 1), date(2026, 3, 31), (date(2025, 11, 20), date(2026, 3, 20)),
                              as_of=date(2026, 4, 2))
        self.assertTrue(export_bar._hint.isHidden())
