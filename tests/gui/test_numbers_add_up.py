"""The figures of the Overview agree: the stat cards, the set line and the bars of the cash flow chart."""
from datetime import datetime
from unittest import TestCase
from decimal import Decimal
from uuid import uuid4

import pytest

from budgie.ledger.records.categories import CategoryLevel, CategoryRecord
from budgie.ledger.records.categorization import Categorization, CategorizationSource
from budgie.ledger.records.transaction import TransactionRecord
from budgie.utils.timeutil import as_utc
from tests.gui.test_gui_smoke import HAVE_QT, GuiCase

pytestmark = pytest.mark.integration

if HAVE_QT:
    from budgie.gui.logic import dashboard_data as data
    from budgie.gui.logic.money import fmt_money


class TestTheOverviewAddsUp(GuiCase):
    def setUp(self):
        super().setUp()
        self.seed()
        savings = CategoryRecord(uuid4(), "Savings", CategoryLevel.One)
        tfsa = CategoryRecord(uuid4(), "TFSA", CategoryLevel.Two, savings.id)
        self.projects.apply(lambda s: s.with_categories([savings, tfsa]), "Savings categories")
        self.before = self.shown()
        lines = [(self.food, "-100", 3, 1), (self.food, "30", 9, 1),               # spending and a refund
                 (tfsa, "-200", 4, 1), (tfsa, "200", 5, 1),                         # money into savings and back out
                 (self.pay, "1000", 1, 1), (self.food, "-60", 12, 2), (tfsa, "-80", 14, 2)]
        txns = [TransactionRecord(uuid4(), self.account.id, as_utc(datetime(2027, month, day)), Decimal(amount), "NEW")
                for _, amount, day, month in lines]
        self.projects.apply(lambda s: s.with_transactions(txns).with_categorizations(
            {t.id: Categorization(cat.id, CategorizationSource.MANUAL) for t, (cat, *_rest) in zip(txns, lines)}), "More")
        self.page_ = self.page("Dashboard")

    def shown(self):
        """The three figures of the stat cards as numbers: income, expenses, savings."""
        page = self.page("Dashboard")
        return tuple(Decimal(card._value.text().replace("$", "").replace(",", ""))
                     for card in (page._stat_income, page._stat_expenses, page._stat_savings))

    def bars(self):
        """What the cash flow chart plots, summed over the periods: income, expenses, savings as text."""
        rows = data.periodize(self.page_._visible, "monthly")
        return tuple(fmt_money(sum(values[i] for _, values in rows)) for i in range(3))

    def test_the_stat_cards_say_what_the_bars_add_up_to(self):
        income, expenses, savings = self.bars()
        self.assertEqual(income, self.page_._stat_income._value.text())
        self.assertEqual(expenses, self.page_._stat_expenses._value.text())
        self.assertEqual(savings, self.page_._stat_savings._value.text())

    def test_the_figures_are_the_ones_of_the_rule_not_a_sum_of_signs(self):
        # The new lines: spending 100 + 60 less a refund of 30 is 130 (the bars used to add the refund and show 190, and
        # a signed sum is -130); savings moved 200 + 200 + 80, and their signed sum is -80; income is 1000
        income, expenses, savings = (now - was for now, was in zip(self.shown(), self.before))
        self.assertEqual((Decimal(1000), Decimal(130), Decimal(480)), (income, expenses, savings))

    def test_net_is_the_income_less_the_expenses_shown(self):
        income, expenses, _ = self.shown()
        self.assertEqual(fmt_money(income - expenses, signed=True), self.page_._stat_net._value.text())

    def test_the_line_under_the_title_says_the_same(self):
        income, expenses, savings = self.shown()
        text = self.page_._set_line.text()
        for fragment in (f"Income {fmt_money(income)}", f"Expenses {fmt_money(expenses)}",
                         f"Savings {fmt_money(savings)}", f"Net {fmt_money(income - expenses, signed=True)}".replace("-", "−")):
            self.assertIn(fragment, text)


class TestTheSetLineSummary(TestCase):
    def test_the_summary_holds_the_counted_magnitudes_not_signed_sums(self):
        from budgie.gui.logic.set_summary import summarize_set
        from tests.analysis.test_measures import GROCERIES, SALARY_CAT, TFSA, rows_of, txn
        rows, _ = rows_of((txn("-100", 3, 1), GROCERIES), (txn("30", 9, 1), GROCERIES), (txn("-200", 4, 1), TFSA),
                          (txn("200", 5, 1), TFSA), (txn("1000", 1, 1), SALARY_CAT))
        summary = summarize_set(rows, len(rows))
        self.assertEqual((Decimal(1000), Decimal(70), Decimal(400), Decimal(930)),
                         (summary.income, summary.expenses, summary.savings, summary.net))
