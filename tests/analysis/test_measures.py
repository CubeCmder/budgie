"""The measures behind the dashboard: cash flow, periods, categories and health, as data."""
from datetime import date, datetime
from decimal import Decimal
from unittest import TestCase
from uuid import uuid4

from budgie.analysis.aggregate import Period, by_account, by_merchant, by_period, by_person, by_weekday, group_by
from budgie.analysis.entries import CategoryView, Origin, build_entries
from budgie.analysis.measures import (
    SliceKind, breakdown, categorized_share, drill, flow_totals, health, period_totals, top_categories,
)
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord, CategoryType
from budgie.ledger.records.categorization import Categorization, CategorizationSource
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.state import LedgerState
from budgie.utils.timeutil import as_utc


def cat(name, level, parent=None):
    return CategoryRecord(uuid4(), name, level, parent.id if parent else None)


EXPENSE, INCOME, SAVINGS = (cat(n, CategoryLevel.One) for n in ("Expense", "Income", "Savings"))
FOOD = cat("Food", CategoryLevel.Two, EXPENSE)
HOME = cat("Home", CategoryLevel.Two, EXPENSE)
GROCERIES = cat("Groceries", CategoryLevel.Three, FOOD)
COFFEE = cat("Coffee", CategoryLevel.Three, FOOD)
SALARY_CAT = cat("Employment", CategoryLevel.Two, INCOME)
TFSA = cat("TFSA", CategoryLevel.Two, SAVINGS)
ACCOUNT = AccountRecord(uuid4(), "Main", AccountType.CHECKING)
CATEGORIES = [EXPENSE, INCOME, SAVINGS, FOOD, HOME, GROCERIES, COFFEE, SALARY_CAT, TFSA]


def txn(amount, day=1, month=1, description="X"):
    return TransactionRecord(uuid4(), ACCOUNT.id, as_utc(datetime(2026, month, day)), Decimal(amount), description)


def rows_of(*pairs):
    """Entries for ``(transaction, target category or None[, source])`` triples, and the category view."""
    state = LedgerState().with_categories(CATEGORIES).with_accounts([ACCOUNT])
    state = state.with_transactions([p[0] for p in pairs])
    assignments = {p[0].id: Categorization(p[1].id, p[2] if len(p) > 2 else CategorizationSource.MANUAL)
                   for p in pairs if p[1] is not None}
    state = state.with_categorizations(assignments)
    return build_entries(state), CategoryView(state)


class TestFlow(TestCase):
    def test_a_categorized_entry_uses_the_type_of_its_category(self):
        rows, _ = rows_of((txn("-5"), GROCERIES), (txn("100"), SALARY_CAT), (txn("-50"), TFSA))
        self.assertEqual({CategoryType.Expense, CategoryType.Income, CategoryType.Savings}, {r.flow for r in rows})

    def test_an_uncategorized_entry_follows_the_sign_of_the_amount(self):
        rows, _ = rows_of((txn("-5"), None), (txn("5"), None), (txn("0"), None))
        by_amount = {r.txn.amount: r.flow for r in rows}
        self.assertEqual(CategoryType.Expense, by_amount[Decimal("-5")])
        self.assertEqual(CategoryType.Income, by_amount[Decimal("5")])
        self.assertEqual(CategoryType.Income, by_amount[Decimal("0")])   # zero or more is income

    def test_totals_and_net_leave_savings_and_transfers_out(self):
        rows, _ = rows_of((txn("1000"), SALARY_CAT), (txn("-300"), GROCERIES), (txn("-200"), TFSA), (txn("-20"), None))
        totals = flow_totals(rows)
        self.assertEqual(Decimal("1000"), totals.sums[CategoryType.Income])
        self.assertEqual(Decimal("-320"), totals.sums[CategoryType.Expense])
        self.assertEqual(Decimal("-200"), totals.sums[CategoryType.Savings])
        kinds = (CategoryType.Income, CategoryType.Expense, CategoryType.Savings, CategoryType.Transfer)
        self.assertEqual((1, 2, 1, 0), tuple(totals.counts[t] for t in kinds))
        self.assertEqual(Decimal("680"), totals.net)

    def test_money_is_exact(self):
        rows, _ = rows_of(*[(txn("0.10"), SALARY_CAT) for _ in range(3)])
        self.assertEqual(Decimal("0.30"), flow_totals(rows).sums[CategoryType.Income])    # three tenths of floats are not 0.3

    def test_empty(self):
        totals = flow_totals([])
        self.assertEqual((Decimal(0), 0), (totals.net, sum(totals.counts.values())))


class TestPeriods(TestCase):
    def test_period_starts(self):
        wed = date(2026, 1, 14)   # a Wednesday
        self.assertEqual(date(2026, 1, 14), Period.DAY.start(wed))
        self.assertEqual(date(2026, 1, 12), Period.WEEK.start(wed))   # Monday
        self.assertEqual(date(2026, 1, 1), Period.MONTH.start(wed))

    def test_the_following_period(self):
        self.assertEqual(date(2026, 1, 15), Period.DAY.following(date(2026, 1, 14)))
        self.assertEqual(date(2026, 1, 19), Period.WEEK.following(date(2026, 1, 12)))
        self.assertEqual(date(2026, 2, 1), Period.MONTH.following(date(2026, 1, 1)))
        self.assertEqual(date(2027, 1, 1), Period.MONTH.following(date(2026, 12, 1)))   # across the year

    def test_a_period_is_known_by_its_old_name(self):
        self.assertEqual(Period.MONTH, Period("monthly"))

    def test_income_expenses_and_savings_are_magnitudes_per_period(self):
        rows, _ = rows_of((txn("1000", 5, 1), SALARY_CAT), (txn("-30", 6, 1), GROCERIES), (txn("-20", 7, 1), COFFEE),
                          (txn("-100", 9, 1), TFSA), (txn("-40", 3, 2), GROCERIES))
        self.assertEqual([(date(2026, 1, 1), Decimal(1000), Decimal(50), Decimal(100)),
                          (date(2026, 2, 1), Decimal(0), Decimal(40), Decimal(0))],
                         [(p.start, p.income, p.expenses, p.savings) for p in period_totals(rows, Period.MONTH)])

    def test_empty_periods_between_are_zeros(self):
        rows, _ = rows_of((txn("-10", 1, 1), GROCERIES), (txn("-10", 1, 4), GROCERIES))
        periods = period_totals(rows, Period.MONTH)
        self.assertEqual([date(2026, m, 1) for m in (1, 2, 3, 4)], [p.start for p in periods])
        self.assertEqual((0, 0, 0), (periods[1].income, periods[1].expenses, periods[1].savings))

    def test_weeks_start_on_monday(self):
        rows, _ = rows_of((txn("-10", 12, 1), GROCERIES), (txn("-5", 18, 1), GROCERIES), (txn("-1", 19, 1), GROCERIES))
        self.assertEqual([(date(2026, 1, 12), Decimal(15)), (date(2026, 1, 19), Decimal(1))],
                         [(p.start, p.expenses) for p in period_totals(rows, Period.WEEK)])

    def test_transfers_are_not_counted_but_keep_their_period(self):
        transfer = cat("Transfer", CategoryLevel.One)
        state = LedgerState().with_categories([transfer]).with_accounts([ACCOUNT])
        t = txn("-10")
        state = state.with_transactions([t]).with_categorizations({t.id: Categorization(transfer.id)})
        (only,) = period_totals(build_entries(state), Period.MONTH)
        self.assertEqual((0, 0, 0), (only.income, only.expenses, only.savings))

    def test_no_entries_no_periods(self):
        self.assertEqual([], period_totals([], Period.MONTH))


class TestGroupBy(TestCase):
    def test_a_total_holds_the_signed_sum_the_size_and_the_count(self):
        rows, _ = rows_of((txn("-30"), GROCERIES), (txn("10"), GROCERIES), (txn("-5"), HOME))
        totals = group_by(rows, lambda r: r.target.name)
        groceries = totals["Groceries"]
        self.assertEqual((Decimal(-20), Decimal(40), 2), (groceries.amount, groceries.size, groceries.count))
        self.assertEqual(3, sum(t.count for t in totals.values()))

    def test_no_entries_no_keys(self):
        self.assertEqual({}, group_by([], by_weekday))

    def test_the_named_keys(self):
        rows, _ = rows_of((txn("-1", 5), GROCERIES), (txn("-2", 12), GROCERIES), (txn("-4", 6), GROCERIES))

        def counts(key):
            return {k: t.count for k, t in group_by(rows, key).items()}

        self.assertEqual({0: 2, 1: 1}, counts(by_weekday))                       # Jan 5 and 12 are Mondays
        self.assertEqual({ACCOUNT.id: 3}, counts(by_account))
        self.assertEqual({None: 3}, counts(by_person))                          # the account has no owner
        self.assertEqual({"": 3}, counts(by_merchant))
        self.assertEqual({date(2026, 1, 1): 3}, counts(by_period(Period.MONTH)))


class TestBreakdown(TestCase):
    def test_slices_group_by_category_and_say_which_can_be_opened(self):
        rows, view = rows_of((txn("-30"), GROCERIES), (txn("-20"), COFFEE), (txn("-100"), HOME), (txn("-5"), None),
                             (txn("500"), SALARY_CAT))
        slices = {(s.kind, s.name): s for s in breakdown(rows, CategoryType.Expense, view)}
        self.assertEqual({(SliceKind.CATEGORY, "Food"), (SliceKind.CATEGORY, "Home"), (SliceKind.UNCATEGORIZED, "")},
                         set(slices))
        food = slices[(SliceKind.CATEGORY, "Food")]
        self.assertEqual((Decimal(-50), 2, True), (food.total.amount, food.total.count, food.has_children))
        self.assertFalse(slices[(SliceKind.CATEGORY, "Home")].has_children)

    def test_only_the_chosen_bucket_is_broken_down(self):
        rows, view = rows_of((txn("-30"), GROCERIES), (txn("500"), SALARY_CAT))
        self.assertEqual(["Employment"], [s.name for s in breakdown(rows, CategoryType.Income, view)])

    def test_an_entry_filed_at_a_type_is_its_own_slice(self):
        rows, view = rows_of((txn("-9"), EXPENSE))
        (only,) = breakdown(rows, CategoryType.Expense, view)
        self.assertEqual((SliceKind.TYPE, "Expense"), (only.kind, only.name))

    def test_a_slice_scope_selects_exactly_the_entries_it_counts(self):
        rows, view = rows_of((txn("-30"), GROCERIES), (txn("-20"), COFFEE), (txn("-100"), HOME), (txn("-5"), None),
                             (txn("5"), None), (txn("-9"), EXPENSE), (txn("500"), SALARY_CAT))
        for s in breakdown(rows, CategoryType.Expense, view) + drill(rows, CategoryType.Expense, FOOD.id, view):
            with self.subTest(s.key):
                chosen = s.scope.select(rows)
                self.assertEqual((s.total.count, s.total.amount), (len(chosen), sum(r.txn.amount for r in chosen)))

    def test_drill_gives_a_slice_per_subcategory_and_one_for_the_category_itself(self):
        rows, view = rows_of((txn("-30"), GROCERIES), (txn("-20"), COFFEE), (txn("-10"), FOOD), (txn("-99"), HOME))
        slices = {(s.kind, s.name): s.total.amount for s in drill(rows, CategoryType.Expense, FOOD.id, view)}
        self.assertEqual({(SliceKind.SUBCATEGORY, "Groceries"): Decimal(-30), (SliceKind.SUBCATEGORY, "Coffee"): Decimal(-20),
                          (SliceKind.DIRECT, ""): Decimal(-10)}, slices)

    def test_drilling_into_an_unknown_category_gives_nothing(self):
        rows, view = rows_of((txn("-30"), GROCERIES))
        self.assertEqual([], drill(rows, CategoryType.Expense, uuid4(), view))

    def test_the_top_categories_rank_how_much_moved_not_the_net(self):
        rows, view = rows_of((txn("-30"), GROCERIES), (txn("10"), GROCERIES), (txn("-25"), HOME), (txn("-5"), None))
        top = top_categories(rows, CategoryType.Expense, 2, view)
        self.assertEqual([("Food", Decimal(40)), ("Home", Decimal(25))], [(s.name, s.total.size) for s in top])


class TestHealth(TestCase):
    def test_counts_by_origin_and_common_unmatched(self):
        rows, _ = rows_of(
            (txn("-1", description="A"), GROCERIES, CategorizationSource.AUTO_REGEX),
            (txn("-1", description="B"), GROCERIES, CategorizationSource.AUTO_KEYWORD),
            (txn("-1", description="B2"), GROCERIES, CategorizationSource.AUTO_KEYWORD),
            (txn("-1", description="C"), GROCERIES, CategorizationSource.MANUAL),
            (txn("-1", description="D"), GROCERIES, CategorizationSource.IMPORTED),
            (txn("-1", description="MYSTERY "), None), (txn("-1", description="MYSTERY"), None),
            (txn("-1", description="OTHER"), None),
        )
        result = health(rows)
        self.assertEqual({Origin.AUTO: 3, Origin.MANUAL: 2, Origin.NONE: 3}, result.counts)
        self.assertEqual([("MYSTERY", 2), ("OTHER", 1)], result.unmatched)   # trimmed, commonest first

    def test_the_unmatched_list_is_limited(self):
        rows, _ = rows_of(*[(txn("-1", description=f"D{i}"), None) for i in range(10)])
        self.assertEqual(4, len(health(rows).unmatched))
        self.assertEqual(2, len(health(rows, top=2).unmatched))

    def test_categorized_share(self):
        rows, _ = rows_of((txn("-1"), GROCERIES), (txn("-1"), None), (txn("-1"), None), (txn("-1"), GROCERIES))
        self.assertEqual((4, 50.0), categorized_share(rows))
        self.assertEqual((0, 0.0), categorized_share([]))


class TestWhatABucketCountsFor(TestCase):
    """One rule for the stat cards, the set line and the bars of the cash flow chart: ``flow_amount``."""

    def setUp(self):
        # Spending of 100 with a refund of 30, savings out 200 and back in 200 (a transfer pair), a salary of 1000
        self.rows, _ = rows_of((txn("-100", 3, 1), GROCERIES), (txn("30", 9, 1), GROCERIES),
                               (txn("-200", 4, 1), TFSA), (txn("200", 5, 1), TFSA), (txn("1000", 1, 1), SALARY_CAT))

    def test_an_expense_is_the_money_out_net_of_refunds(self):
        self.assertEqual(Decimal(70), flow_totals(self.rows).counted(CategoryType.Expense))

    def test_savings_are_the_money_that_moved_either_way(self):
        totals = flow_totals(self.rows)
        self.assertEqual(Decimal(0), totals.sums[CategoryType.Savings])               # the signed sum cancels out
        self.assertEqual(Decimal(400), totals.counted(CategoryType.Savings))

    def test_income_and_net_follow(self):
        totals = flow_totals(self.rows)
        self.assertEqual(Decimal(1000), totals.counted(CategoryType.Income))
        self.assertEqual(Decimal(930), totals.net)

    def test_a_bucket_that_nothing_is_filed_in_counts_for_nothing(self):
        self.assertEqual(Decimal(0), flow_totals([]).counted(CategoryType.Expense))
        self.assertEqual(Decimal(0), flow_totals([]).net)

    def test_the_bars_of_the_chart_add_up_to_the_figures_of_the_cards(self):
        totals = flow_totals(self.rows)
        bars = period_totals(self.rows, Period.MONTH)
        self.assertEqual(totals.counted(CategoryType.Expense), sum(p.expenses for p in bars))
        self.assertEqual(totals.counted(CategoryType.Savings), sum(p.savings for p in bars))
        self.assertEqual(totals.counted(CategoryType.Income), sum(p.income for p in bars))

    def test_they_add_up_over_several_periods_too(self):
        rows, _ = rows_of(*[(txn("-100", 3, m), GROCERIES) for m in (1, 2, 3)], (txn("40", 5, 2), GROCERIES),
                          (txn("-50", 6, 3), TFSA), (txn("50", 7, 3), TFSA))
        totals = flow_totals(rows)
        bars = period_totals(rows, Period.MONTH)
        self.assertEqual(totals.counted(CategoryType.Expense), sum(p.expenses for p in bars))
        self.assertEqual(totals.counted(CategoryType.Savings), sum(p.savings for p in bars))
        # Savings count whatever the sign, so they add up at any length of period
        for period in (Period.DAY, Period.WEEK):
            self.assertEqual(totals.counted(CategoryType.Savings), sum(p.savings for p in period_totals(rows, period)), period)

    def test_a_refund_on_a_day_of_its_own_is_the_one_thing_the_bars_cannot_show(self):
        # A bar cannot be negative: the refund of 40 lands on a day with no spending, so that day's bar is zero and the
        # bars of days add up to the 40 more that the card, which nets across the whole range, leaves out
        rows, _ = rows_of(*[(txn("-100", 3, m), GROCERIES) for m in (1, 2, 3)], (txn("40", 5, 2), GROCERIES))
        counted = flow_totals(rows).counted(CategoryType.Expense)
        self.assertEqual(Decimal(260), counted)
        self.assertEqual(Decimal(300), sum(p.expenses for p in period_totals(rows, Period.DAY)))
        self.assertEqual(Decimal(260), sum(p.expenses for p in period_totals(rows, Period.MONTH)))     # same month: nets

    def test_a_period_whose_refunds_exceed_its_spending_counts_for_zero_not_less(self):
        # The one place the bars and the card can differ, and the card is the one that nets across periods
        rows, _ = rows_of((txn("-100", 3, 1), GROCERIES), (txn("150", 3, 2), GROCERIES))
        bars = period_totals(rows, Period.MONTH)
        self.assertEqual([Decimal(100), Decimal(0)], [p.expenses for p in bars])
        self.assertEqual(Decimal(0), flow_totals(rows).counted(CategoryType.Expense))

    def test_net_is_the_income_less_the_expenses_that_are_counted(self):
        # Refunds of 150 against spending of 100: the expenses count for 0 (never less), so the net is the income,
        # not the income plus the 50 that the signed sum would add
        rows, _ = rows_of((txn("-100", 3, 1), GROCERIES), (txn("150", 4, 1), GROCERIES), (txn("1000", 1, 1), SALARY_CAT))
        totals = flow_totals(rows)
        self.assertEqual(Decimal(0), totals.counted(CategoryType.Expense))
        self.assertEqual(Decimal(1000), totals.net)
