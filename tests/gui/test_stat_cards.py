"""The stat cards of the Overview say how their figure moved against the span before."""
from datetime import datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from budgie.ledger.records.transaction import TransactionRecord
from budgie.utils.timeutil import as_utc
from tests.gui.test_gui_smoke import HAVE_QT, GuiCase

pytestmark = pytest.mark.integration

if HAVE_QT:
    from budgie.gui.app import BudgieApp
    from budgie.gui.logic.period_choice import Choice
    from budgie.gui.logic.stat_changes import StatChange, Tone
    from budgie.gui.widgets.dashboard_cards import StatCard


class TestTheCard(GuiCase):
    def setUp(self):
        super().setUp()
        self.card = StatCard("Income", "#000000")
        self.addCleanup(self.card.deleteLater)
        self.palette = BudgieApp.instance().palette

    def test_a_card_starts_without_a_change(self):
        self.assertTrue(self.card._change.isHidden())

    def test_a_change_reads_with_its_arrow_and_names_the_baseline_in_the_tooltip(self):
        self.card.set_change(StatChange("was $1,000", "▲", "+$100 · +10%", Tone.GOOD), "February 2026")
        self.assertFalse(self.card._change.isHidden())
        self.assertEqual("▲ +$100 · +10%", self.card._change.text())
        self.assertEqual("was $1,000 in February 2026", self.card._change.toolTip())

    def test_good_news_is_green_bad_news_is_coral_and_no_change_is_muted(self):
        for tone, color in ((Tone.GOOD, self.palette.income), (Tone.BAD, self.palette.expense),
                            (Tone.NEUTRAL, self.palette.text_muted)):
            with self.subTest(tone=tone):
                self.card.set_change(StatChange("was $1", "", "no change", tone), "May")
                self.assertIn(f"color: {color};", self.card._change.styleSheet())

    def test_no_change_after_one_hides_the_line_again(self):
        self.card.set_change(StatChange("was $1", "▲", "+$1", Tone.GOOD), "May")
        self.card.set_change(None)
        self.assertTrue(self.card._change.isHidden())

    def test_no_change_without_an_arrow_has_no_stray_space(self):
        self.card.set_change(StatChange("was $1", "", "no change", Tone.NEUTRAL), "May")
        self.assertEqual("no change", self.card._change.text())


class TestOnThePage(GuiCase):
    """February: 100 in. March: 300 in. The seeded statement is in January."""

    def setUp(self):
        super().setUp()
        self.seed()
        extra = [TransactionRecord(uuid4(), self.account.id, as_utc(datetime(2026, m, 10)), Decimal(amount), "X")
                 for m, amount in ((2, "100"), (3, "300"))]
        self.projects.apply(lambda s: s.with_transactions(extra), "Add data")
        self.dash = self.page("Dashboard")

    def lines(self):
        stats = (self.dash._stat_income, self.dash._stat_expenses, self.dash._stat_savings, self.dash._stat_net)
        return [(c._change.isHidden(), c._change.text()) for c in stats]

    def test_all_the_data_has_nothing_before_it_and_the_cards_show_no_change(self):
        self.assertEqual([True] * 4, [hidden for hidden, _ in self.lines()])

    def test_a_month_sets_income_against_the_month_before_whatever_the_dates_cut(self):
        self.dash._panel._period._chips[Choice.MONTH].click()                         # March 2026: the latest month
        self.assertEqual("▲ +$200 · +200%", self.dash._stat_income._change.text())
        self.assertEqual("was $100 in February 2026", self.dash._stat_income._change.toolTip())

    def test_savings_has_no_change(self):
        self.dash._panel._period._chips[Choice.MONTH].click()
        self.assertTrue(self.dash._stat_savings._change.isHidden())

    def test_the_change_goes_when_the_whole_data_is_picked_again(self):
        self.dash._panel._period._chips[Choice.MONTH].click()
        self.dash._panel._period._chips[Choice.ALL].click()
        self.assertEqual([True] * 4, [hidden for hidden, _ in self.lines()])

    def test_a_filter_that_is_not_a_date_narrows_both_months(self):
        self.dash._panel._period._chips[Choice.MONTH].click()
        self.dash._panel._search.setText("no such text")
        self.dash._panel.changed.emit()
        self.assertEqual("no change", self.dash._stat_income._change.text())
