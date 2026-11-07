"""What the "Biggest movers" card says, without Qt: the lists, the words of a row, the tone and the bars."""
from datetime import date, datetime
from decimal import Decimal
from unittest import TestCase
from uuid import uuid4

from budgie.analysis.aggregate import Period
from budgie.analysis.entries import CategoryView, build_entries
from budgie.analysis.span import Span
from budgie.gui.logic.movers_card import COUNTS, FLOWS, mover_lists
from budgie.gui.logic.stat_changes import Tone
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord, CategoryType
from budgie.ledger.records.categorization import Categorization, CategorizationSource
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.state import LedgerState
from budgie.utils.timeutil import as_utc


def d(month, day, year=2026):
    return date(year, month, day)


MARCH = Span.of(Period.MONTH, d(3, 10))
DATA = (d(2, 5), d(3, 25))
AFTER = d(4, 2)


def cat(name, level, parent=None):
    return CategoryRecord(uuid4(), name, level, parent.id if parent else None)


EXPENSE, INCOME = cat("Expense", CategoryLevel.One), cat("Income", CategoryLevel.One)
FOOD, HOME, FUN = (cat(n, CategoryLevel.Two, EXPENSE) for n in ("Food", "Home", "Fun"))
PAY, GIG = (cat(n, CategoryLevel.Two, INCOME) for n in ("Pay", "Gig"))
ACCOUNT = AccountRecord(uuid4(), "Main", AccountType.CHECKING)

#: February: food 100, home 250, pay 1000. March: food 300, home 50, fun 40 (new), pay 1200, gig 100 (new).
LINES = [(2, 5, "-100", FOOD), (2, 6, "-250", HOME), (2, 7, "1000", PAY),
         (3, 5, "-300", FOOD), (3, 6, "-50", HOME), (3, 7, "-40", FUN), (3, 8, "1200", PAY), (3, 9, "100", GIG)]


def world(lines=LINES):
    txns = [TransactionRecord(uuid4(), ACCOUNT.id, as_utc(datetime(2026, m, day)), Decimal(amount), "X")
            for m, day, amount, _ in lines]
    state = (LedgerState().with_categories([EXPENSE, INCOME, FOOD, HOME, FUN, PAY, GIG]).with_accounts([ACCOUNT])
             .with_transactions(txns))
    state = state.with_categorizations(
        {t.id: Categorization(line[3].id, CategorizationSource.MANUAL) for t, line in zip(txns, lines)})
    return build_entries(state), CategoryView(state)


class MoversCase(TestCase):
    def lists(self, flow=CategoryType.Expense, n=5, lines=LINES, span=MARCH, data=DATA, as_of=AFTER, view=True):
        entries, category_view = world(lines)
        return mover_lists(entries, span, data, as_of, flow, category_view if view else None, n)


class TestTheLists(MoversCase):
    def test_what_grew_and_what_shrank_each_largest_first(self):
        found = self.lists()
        self.assertEqual(["Food", "Fun"], [r.name for r in found.rose])
        self.assertEqual(["Home"], [r.name for r in found.fell])

    def test_the_headings_follow_the_bucket(self):
        self.assertEqual(("Spending rose", "Spending fell"), (self.lists().rose_heading, self.lists().fell_heading))
        income = self.lists(CategoryType.Income)
        self.assertEqual(("Income rose", "Income fell"), (income.rose_heading, income.fell_heading))

    def test_it_says_what_the_span_is_compared_with(self):
        self.assertEqual("February 2026", self.lists().against)
        self.assertEqual("the first 7 days of February 2026", self.lists(as_of=d(3, 7)).against)

    def test_the_change_and_the_figures_of_a_row(self):
        food, fun = self.lists().rose
        self.assertEqual(("+$200", "$300 vs $100 · +200%"), (food.change, food.detail))
        home = self.lists().fell[0]
        self.assertEqual(("-$200", "$50 vs $250 · -80%"), (home.change, home.detail))

    def test_a_category_with_nothing_before_is_new(self):
        fun = self.lists().rose[1]
        self.assertEqual(("+$40", "$40 · new"), (fun.change, fun.detail))

    def test_a_category_that_went_to_zero_reads_minus_a_hundred_percent(self):
        found = self.lists(lines=[(2, 5, "-100", FOOD), (3, 5, "-30", HOME)])
        self.assertEqual("$0 vs $100 · -100%", found.fell[0].detail)

    def test_the_bars_are_sized_against_the_largest_change_of_both_lists(self):
        found = self.lists()
        self.assertEqual([1.0, 0.2], [r.fraction for r in found.rose])
        self.assertEqual([1.0], [r.fraction for r in found.fell])

    def test_a_fall_larger_than_every_rise_sets_the_scale_of_both_lists(self):
        found = self.lists(lines=[(2, 5, "-100", FOOD), (3, 5, "-150", FOOD), (2, 6, "-250", HOME), (3, 6, "-20", HOME)])
        self.assertAlmostEqual(50 / 230, found.rose[0].fraction)
        self.assertEqual([1.0], [r.fraction for r in found.fell])

    def test_a_click_sends_the_filter_key_of_the_category(self):
        entries, _ = world()
        food_entry = next(e for e in entries if e.txn.amount == Decimal(-300))
        self.assertEqual(frozenset({food_entry.category_key}), self.lists().rose[0].keys)

    def test_each_list_has_the_most_n_rows(self):
        found = self.lists(n=1)
        self.assertEqual((["Food"], ["Home"]), ([r.name for r in found.rose], [r.name for r in found.fell]))

    def test_a_list_can_be_empty(self):
        found = self.lists(lines=[(2, 5, "-100", FOOD), (3, 5, "-300", FOOD)])
        self.assertEqual((["Food"], []), ([r.name for r in found.rose], [r.name for r in found.fell]))

    def test_nothing_changed(self):
        found = self.lists(lines=[(2, 5, "-100", FOOD), (3, 5, "-100", FOOD)])
        self.assertEqual(([], []), (found.rose, found.fell))

    def test_the_counts_and_the_buckets_the_menu_offers(self):
        self.assertEqual((3, 5, 8), COUNTS)
        self.assertEqual([CategoryType.Expense, CategoryType.Income], [flow for flow, _ in FLOWS])


class TestTone(MoversCase):
    def test_more_spending_is_bad_news_and_less_is_good(self):
        found = self.lists()
        self.assertEqual({Tone.BAD}, {r.tone for r in found.rose})
        self.assertEqual({Tone.GOOD}, {r.tone for r in found.fell})

    def test_more_income_is_good_news_and_less_is_bad(self):
        found = self.lists(CategoryType.Income, lines=[*LINES, (3, 12, "-20", FOOD)])
        self.assertEqual(["Pay", "Gig"], [r.name for r in found.rose])
        self.assertEqual({Tone.GOOD}, {r.tone for r in found.rose})
        lower = self.lists(CategoryType.Income, lines=[(2, 5, "1000", PAY), (3, 5, "400", PAY)])
        self.assertEqual(([], ["Pay"]), ([r.name for r in lower.rose], [r.name for r in lower.fell]))
        self.assertEqual({Tone.BAD}, {r.tone for r in lower.fell})


class TestWhenThereIsNothingToCompare(MoversCase):
    def test_no_project(self):
        self.assertIsNone(self.lists(view=False))

    def test_no_span_or_no_data(self):
        self.assertIsNone(self.lists(span=None))
        self.assertIsNone(self.lists(data=None))

    def test_the_whole_data(self):
        self.assertIsNone(self.lists(span=Span.between(*DATA)))

    def test_a_period_with_nothing_before_it(self):
        self.assertIsNone(self.lists(span=Span.of(Period.MONTH, d(2, 10))))

    def test_a_period_that_has_not_begun(self):
        self.assertIsNone(self.lists(as_of=d(2, 20)))
