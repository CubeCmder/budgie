"""Scopes: which entries are in play, and how a filter snapshot becomes one."""
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from unittest import TestCase
from uuid import uuid4

from budgie.analysis.entries import Status, build_entries
from budgie.analysis.scope import (
    AmountBetween, DateRange, HasStatus, InAccounts, InCategories, OwnedBy, Scope, TextContains,
)
from budgie.gui.logic.filter_state import FilterState, scope_of
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord
from budgie.ledger.records.categorization import Categorization
from budgie.ledger.records.person import PersonRecord
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.state import LedgerState
from budgie.utils.timeutil import as_utc

ANA = PersonRecord(uuid4(), "Ana", "#111111")
EXPENSE = CategoryRecord(uuid4(), "Expense", CategoryLevel.One, None)
FOOD = CategoryRecord(uuid4(), "Food", CategoryLevel.Two, EXPENSE.id)
# Two accounts that share a name: a filter by name could not tell them apart.
OWNED = AccountRecord(uuid4(), "Chequing", AccountType.CHECKING, owner_id=ANA.id)
SHARED = AccountRecord(uuid4(), "Chequing", AccountType.CHECKING)


def txn(account, description, amount, month=1, day=5, merchant=""):
    return TransactionRecord(uuid4(), account.id, as_utc(datetime(2026, month, day)), Decimal(amount), description, merchant)


class ScopeCase(TestCase):
    def setUp(self) -> None:
        self.coffee = txn(OWNED, "TIM HORTONS", "-4.50", 1, 5)
        self.rent = txn(OWNED, "LANDLORD", "-1200.00", 1, 31)
        self.pay = txn(SHARED, "PAYROLL", "3000.00", 2, 1, merchant="ACME")
        state = LedgerState().with_persons([ANA]).with_accounts([OWNED, SHARED]).with_categories([EXPENSE, FOOD])
        state = state.with_transactions([self.coffee, self.rent, self.pay])
        state = state.with_categorizations({self.coffee.id: Categorization(FOOD.id)})
        self.entries = build_entries(state)

    def names(self, scope):
        return sorted(e.txn.description for e in scope.select(self.entries))


class TestCriteria(ScopeCase):
    def test_the_empty_scope_lets_everything_through(self):
        self.assertEqual(3, len(Scope().select(self.entries)))

    def test_text_looks_at_the_description_and_the_merchant_without_case(self):
        self.assertEqual(["TIM HORTONS"], self.names(Scope((TextContains("tim"),))))
        self.assertEqual(["PAYROLL"], self.names(Scope((TextContains("acme"),))))

    def test_a_date_range_includes_both_ends_and_may_be_open(self):
        self.assertEqual(["LANDLORD", "TIM HORTONS"], self.names(Scope((DateRange(date(2026, 1, 5), date(2026, 1, 31)),))))
        self.assertEqual(["PAYROLL"], self.names(Scope((DateRange(first=date(2026, 2, 1)),))))
        self.assertEqual(["LANDLORD", "TIM HORTONS"], self.names(Scope((DateRange(last=date(2026, 1, 31)),))))

    def test_owners_include_the_accounts_that_have_none(self):
        self.assertEqual(["LANDLORD", "TIM HORTONS"], self.names(Scope((OwnedBy(frozenset({ANA.id})),))))
        self.assertEqual(["PAYROLL"], self.names(Scope((OwnedBy(frozenset({None})),))))

    def test_accounts_are_told_apart_by_id_not_by_name(self):
        self.assertEqual(["PAYROLL"], self.names(Scope((InAccounts(frozenset({SHARED.id})),))))

    def test_an_amount_range_is_on_the_signed_amount(self):
        self.assertEqual(["TIM HORTONS"], self.names(Scope((AmountBetween(Decimal("-10"), Decimal("0")),))))
        self.assertEqual(["TIM HORTONS"], self.names(Scope((AmountBetween(Decimal("-4.50"), Decimal("-4.50")),))))

    def test_status_and_category_buckets(self):
        self.assertEqual(["TIM HORTONS"], self.names(Scope((HasStatus(frozenset({Status.MANUAL})),))))
        self.assertEqual(["LANDLORD", "PAYROLL"], self.names(Scope((HasStatus(frozenset({Status.REVIEW})),))))
        self.assertEqual(["TIM HORTONS"], self.names(Scope((InCategories(frozenset({("cat", FOOD.id)})),))))
        self.assertEqual(["LANDLORD", "PAYROLL"], self.names(Scope((InCategories(frozenset({"uncat"})),))))

    def test_every_criterion_must_hold(self):
        scope = Scope((OwnedBy(frozenset({ANA.id})),)).and_(TextContains("rent"), DateRange(first=date(2026, 1, 1)))
        self.assertEqual([], self.names(scope))
        self.assertEqual(["LANDLORD"], self.names(Scope((OwnedBy(frozenset({ANA.id})), TextContains("land")))))


class TestFilterState(ScopeCase):
    def test_a_default_snapshot_filters_nothing(self):
        self.assertEqual(Scope(), scope_of(FilterState()))

    def test_each_dimension_becomes_a_criterion(self):
        state = FilterState(
            search="tim", date_from=date(2026, 1, 1), date_to=date(2026, 1, 31), accounts={OWNED.id},
            statuses={"manual"}, amount=(-10.0, 0.0), categories={("cat", FOOD.id)})
        scope = scope_of(state)
        self.assertEqual(6, len(scope.criteria))
        self.assertEqual(["TIM HORTONS"], self.names(scope))

    def test_a_dimension_that_is_off_is_left_out(self):
        self.assertEqual(1, len(scope_of(FilterState(accounts={OWNED.id})).criteria))
        self.assertEqual(0, len(scope_of(replace(FilterState(accounts={OWNED.id}), accounts=None)).criteria))

    def test_a_slider_bound_in_floats_keeps_its_cents(self):
        # float("-4.50") and float("-12.34") are not exact in binary; the bound must still reach the amount.
        for amount, text in ((-4.5, "-4.50"), (-12.34, "-12.34")):
            with self.subTest(text):
                entry = replace(self.entries[0], txn=replace(self.entries[0].txn, amount=Decimal(text)))
                self.assertTrue(scope_of(FilterState(amount=(amount, amount))).matches(entry))


class TestNamedAccounts(TestCase):
    def test_a_scope_that_names_no_account_names_none(self):
        self.assertIsNone(Scope().named_accounts())
        self.assertIsNone(Scope((TextContains("x"), DateRange(date(2026, 1, 1)))).named_accounts())

    def test_the_accounts_of_a_criterion_are_named(self):
        self.assertEqual(frozenset({OWNED.id}), Scope((InAccounts(frozenset({OWNED.id})),)).named_accounts())

    def test_an_empty_set_of_accounts_names_none_of_them_and_is_not_the_same_as_no_criterion(self):
        self.assertEqual(frozenset(), Scope((InAccounts(frozenset()),)).named_accounts())

    def test_two_criteria_name_the_accounts_they_share(self):
        scope = Scope((InAccounts(frozenset({OWNED.id, SHARED.id})), InAccounts(frozenset({SHARED.id}))))
        self.assertEqual(frozenset({SHARED.id}), scope.named_accounts())
