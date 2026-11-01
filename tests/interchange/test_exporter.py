"""Exporting a part of the ledger: what ``extract`` takes, what it adds and what it leaves out."""
import tempfile
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from unittest import TestCase
from uuid import uuid4

from budgie.analysis.scope import Scope, TextContains
from budgie.interchange.exporter import ExportSelection, export_project, extract
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord
from budgie.ledger.records.categorization import Categorization
from budgie.ledger.records.groups import GroupRecord, MembershipRecord
from budgie.ledger.records.person import PersonRecord
from budgie.ledger.records.rules import KeywordSpec, RuleRecord
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.state import LedgerState
from budgie.project import ProjectError, ProjectFile


def txn(account, day, text, amount="-10", month=7, **extra):
    return TransactionRecord(uuid4(), account.id, datetime(2026, month, day, tzinfo=timezone.utc), Decimal(amount), text,
                             **extra)


class ExportCase(TestCase):
    """Two people with two accounts and one without an owner; a category tree of three levels; one rule; two groups.

    ``self.food_txn`` is filed under Groceries by the rule; ``self.fun_txn`` is filed under Cinema by hand.
    """

    def setUp(self):
        self.ann, self.bob = PersonRecord(uuid4(), "Ann", "#111111"), PersonRecord(uuid4(), "Bob", "#222222")
        self.ann_card = AccountRecord(uuid4(), "Card", AccountType.CREDIT_CARD, owner_id=self.ann.id)
        self.ann_bank = AccountRecord(uuid4(), "Bank", AccountType.CHECKING, owner_id=self.ann.id)
        self.bob_bank = AccountRecord(uuid4(), "Bank", AccountType.CHECKING, owner_id=self.bob.id)
        self.loose = AccountRecord(uuid4(), "Cash", AccountType.CHECKING)

        self.expense = CategoryRecord(uuid4(), "Expense", CategoryLevel.One)
        self.food = CategoryRecord(uuid4(), "Food", CategoryLevel.Two, self.expense.id)
        self.groceries = CategoryRecord(uuid4(), "Groceries", CategoryLevel.Three, self.food.id)
        self.fun = CategoryRecord(uuid4(), "Fun", CategoryLevel.Two, self.expense.id)
        self.cinema = CategoryRecord(uuid4(), "Cinema", CategoryLevel.Three, self.fun.id)
        self.income = CategoryRecord(uuid4(), "Income", CategoryLevel.One)
        self.rule = RuleRecord(uuid4(), self.groceries.id, KeywordSpec("market"))
        self.cinema_rule = RuleRecord(uuid4(), self.cinema.id, KeywordSpec("film"))

        self.food_txn = txn(self.ann_card, 10, "MARKET ONE")
        self.fun_txn = txn(self.ann_card, 20, "FILM NIGHT")
        self.plain_txn = txn(self.ann_bank, 5, "RENT")
        self.bob_txn = txn(self.bob_bank, 12, "MARKET TWO")
        self.cash_txn = txn(self.loose, 1, "COFFEE")
        self.transactions = [self.food_txn, self.fun_txn, self.plain_txn, self.bob_txn, self.cash_txn]

        self.trip, self.empty_group = GroupRecord(uuid4(), "Trip"), GroupRecord(uuid4(), "Nothing yet")
        self.state = (
            LedgerState().with_persons([self.ann, self.bob])
            .with_accounts([self.ann_card, self.ann_bank, self.bob_bank, self.loose])
            .with_transactions(self.transactions)
            .with_categories([self.expense, self.food, self.groceries, self.fun, self.cinema, self.income])
            .with_rules([self.rule, self.cinema_rule])
            .with_categorizations({
                self.food_txn.id: Categorization(self.groceries.id, matched_rule_id=self.rule.id),
                self.fun_txn.id: Categorization(self.cinema.id),
            })
            .with_groups([self.trip, self.empty_group])
            .with_memberships([MembershipRecord(self.trip.id, self.food_txn.id), MembershipRecord(self.trip.id, self.bob_txn.id)])
        )

    def take(self, **choice):
        return extract(self.state, ExportSelection(**choice))

    def txn_ids(self, extraction):
        return {t.id for t in extraction.state.transactions.values()}


class TestTakingEverything(ExportCase):
    def test_the_default_selection_holds_every_record_unchanged(self):
        result = self.take()
        for store in ("persons", "accounts", "transactions", "categories", "categorizations", "rules", "groups", "memberships"):
            with self.subTest(store=store):
                self.assertEqual(dict(getattr(self.state, store)), dict(getattr(result.state, store)))
        self.assertEqual((), result.notes)

    def test_taking_everything_hands_back_the_ledger_itself(self):
        self.assertIs(self.state, self.take().state)

    def test_any_narrowing_makes_a_ledger_of_its_own(self):
        for choice in ({"keep_rules": False}, {"keep_groups": False}, {"keep_categorizations": False},
                       {"first": date(2000, 1, 1)}, {"scope": Scope((TextContains(""),))}):
            with self.subTest(choice=choice):
                self.assertIsNot(self.state, self.take(**choice).state)

    def test_the_counts_say_how_many_of_each_kind(self):
        counts = self.take().counts
        self.assertEqual((2, 4, 5, 6, 2, 2, 2, 2),
                         (counts.persons, counts.accounts, counts.transactions, counts.categories, counts.categorizations,
                          counts.rules, counts.groups, counts.memberships))

    def test_the_source_is_not_changed(self):
        before = {s: dict(getattr(self.state, s)) for s in ("accounts", "transactions", "categories", "memberships")}
        self.take(accounts=frozenset({self.ann_card.id}), categories=frozenset({self.income.id}))
        for store, records in before.items():
            self.assertEqual(records, dict(getattr(self.state, store)))

    def test_the_result_is_a_valid_ledger_of_its_own(self):
        result = self.take(accounts=frozenset({self.ann_card.id}), categories=frozenset({self.cinema.id}))
        result.state.verify_index()


class TestAccounts(ExportCase):
    def test_only_the_chosen_accounts_and_their_transactions_come(self):
        result = self.take(accounts=frozenset({self.ann_card.id, self.loose.id}))
        self.assertEqual({self.ann_card.id, self.loose.id}, set(result.state.accounts))
        self.assertEqual({self.food_txn.id, self.fun_txn.id, self.cash_txn.id}, self.txn_ids(result))

    def test_the_owner_of_a_chosen_account_comes_and_nobody_else(self):
        result = self.take(accounts=frozenset({self.bob_bank.id}))
        self.assertEqual({self.bob.id}, set(result.state.persons))

    def test_without_a_limit_on_the_accounts_a_person_with_no_account_comes_too(self):
        lonely = PersonRecord(uuid4(), "Cy", "#333333")
        state = self.state.with_persons([lonely])
        for choice in ({}, {"keep_rules": False}):
            with self.subTest(choice=choice):
                self.assertIn(lonely.id, extract(state, ExportSelection(**choice)).state.persons)

    def test_with_a_limit_on_the_accounts_only_their_owners_come(self):
        lonely = PersonRecord(uuid4(), "Cy", "#333333")
        state = self.state.with_persons([lonely])
        result = extract(state, ExportSelection(accounts=frozenset({self.bob_bank.id, self.ann_card.id})))
        self.assertEqual({self.ann.id, self.bob.id}, set(result.state.persons))

    def test_an_account_without_an_owner_needs_no_person(self):
        self.assertEqual({}, dict(self.take(accounts=frozenset({self.loose.id})).state.persons))

    def test_no_account_chosen_takes_no_transaction(self):
        result = self.take(accounts=frozenset())
        self.assertEqual((0, 0, 0), (result.counts.accounts, result.counts.transactions, result.counts.persons))

    def test_an_account_stays_when_the_dates_leave_it_no_transaction(self):
        result = self.take(first=date(2026, 12, 1))
        self.assertEqual(4, result.counts.accounts)
        self.assertEqual(0, result.counts.transactions)


class TestDates(ExportCase):
    def test_both_ends_of_the_range_are_included(self):
        result = self.take(first=date(2026, 7, 5), last=date(2026, 7, 12))
        self.assertEqual({self.plain_txn.id, self.food_txn.id, self.bob_txn.id}, self.txn_ids(result))

    def test_a_range_can_be_open_on_one_side(self):
        self.assertEqual({self.fun_txn.id}, self.txn_ids(self.take(first=date(2026, 7, 13))))
        self.assertEqual({self.cash_txn.id}, self.txn_ids(self.take(last=date(2026, 7, 4))))

    def test_the_day_is_the_utc_day(self):
        late = TransactionRecord(uuid4(), self.loose.id, datetime(2026, 8, 3, 23, 59, 59, tzinfo=timezone.utc),
                                 Decimal("-1"), "LATE")
        state = self.state.with_transactions([late])
        result = extract(state, ExportSelection(last=date(2026, 8, 3)))
        self.assertIn(late.id, result.state.transactions)
        self.assertNotIn(late.id, extract(state, ExportSelection(last=date(2026, 8, 2))).state.transactions)

    def test_the_scope_narrows_it_further(self):
        result = self.take(first=date(2026, 7, 1), scope=Scope((TextContains("market"),)))
        self.assertEqual({self.food_txn.id, self.bob_txn.id}, self.txn_ids(result))


class TestCategories(ExportCase):
    def test_a_chosen_category_comes_with_its_parents_and_not_its_children(self):
        result = self.take(categories=frozenset({self.food.id}))
        self.assertEqual({self.expense.id, self.food.id}, set(result.state.categories))

    def test_the_note_says_how_many_parents_were_added(self):
        result = self.take(categories=frozenset({self.cinema.id}))
        self.assertEqual({self.expense.id, self.fun.id, self.cinema.id}, set(result.state.categories))
        self.assertEqual(1, sum("2 categories came with" in note for note in result.notes))

    def test_a_choice_that_holds_its_parents_adds_nothing(self):
        result = self.take(categories=frozenset({self.expense.id, self.fun.id}))
        self.assertFalse(any("came with" in note for note in result.notes))

    def test_a_transaction_under_a_category_that_is_left_out_stays_without_one(self):
        result = self.take(categories=frozenset({self.income.id}))
        self.assertIn(self.food_txn.id, result.state.transactions)
        self.assertEqual({}, dict(result.state.categorizations))
        self.assertEqual(1, sum("2 transactions lose their category" in note for note in result.notes))

    def test_a_transaction_keeps_its_category_when_it_is_in_the_export(self):
        result = self.take(categories=frozenset({self.groceries.id}))
        self.assertEqual({self.food_txn.id}, set(result.state.categorizations))
        self.assertEqual(self.groceries.id, result.state.categorizations[self.food_txn.id].target_id)

    def test_only_the_rules_of_the_categories_in_the_export_come(self):
        result = self.take(categories=frozenset({self.groceries.id}))
        self.assertEqual({self.rule.id}, set(result.state.rules))

    def test_no_category_chosen_takes_no_category_and_no_rule(self):
        result = self.take(categories=frozenset())
        self.assertEqual((0, 0, 0), (result.counts.categories, result.counts.rules, result.counts.categorizations))

    def test_a_category_that_is_not_in_the_ledger_is_ignored(self):
        result = self.take(categories=frozenset({uuid4(), self.income.id}))
        self.assertEqual({self.income.id}, set(result.state.categories))


class TestSwitches(ExportCase):
    def test_without_categorizations_every_transaction_is_uncategorized_and_no_note_is_made_of_it(self):
        result = self.take(keep_categorizations=False)
        self.assertEqual(0, result.counts.categorizations)
        self.assertEqual(5, result.counts.transactions)
        self.assertEqual((), result.notes)

    def test_without_rules_none_come_and_the_link_to_them_is_cleared(self):
        result = self.take(keep_rules=False)
        self.assertEqual(0, result.counts.rules)
        self.assertIsNone(result.state.categorizations[self.food_txn.id].matched_rule_id)
        self.assertEqual(self.groceries.id, result.state.categorizations[self.food_txn.id].target_id)
        self.assertEqual(1, sum("lose the link" in note for note in result.notes))

    def test_the_link_to_a_rule_stays_when_the_rule_comes(self):
        result = self.take()
        self.assertEqual(self.rule.id, result.state.categorizations[self.food_txn.id].matched_rule_id)

    def test_without_groups_there_are_no_groups_and_no_memberships(self):
        result = self.take(keep_groups=False)
        self.assertEqual((0, 0), (result.counts.groups, result.counts.memberships))


class TestGroups(ExportCase):
    def test_a_membership_comes_only_with_its_transaction(self):
        result = self.take(accounts=frozenset({self.ann_card.id}))
        self.assertEqual({MembershipRecord(self.trip.id, self.food_txn.id).id}, set(result.state.memberships))

    def test_a_group_with_no_member_left_is_left_out(self):
        result = self.take(accounts=frozenset({self.ann_bank.id}))
        self.assertNotIn(self.trip.id, result.state.groups)

    def test_a_group_that_never_had_a_member_stays(self):
        result = self.take(accounts=frozenset({self.ann_bank.id}))
        self.assertIn(self.empty_group.id, result.state.groups)


class TestTransfers(ExportCase):
    def test_a_transfer_with_one_side_out_is_reported(self):
        out, into = txn(self.ann_bank, 3, "MOVE", "-50", transfer_id="t1"), txn(self.bob_bank, 3, "MOVE", "50", transfer_id="t1")
        state = self.state.with_transactions([out, into])
        result = extract(state, ExportSelection(accounts=frozenset({self.ann_bank.id})))
        self.assertEqual(1, sum("1 transfers have only one side" in note for note in result.notes))

    def test_a_transfer_with_both_sides_in_is_not(self):
        out, into = txn(self.ann_bank, 3, "MOVE", "-50", transfer_id="t1"), txn(self.bob_bank, 3, "MOVE", "50", transfer_id="t1")
        state = self.state.with_transactions([out, into])
        result = extract(state, ExportSelection(accounts=frozenset({self.ann_bank.id, self.bob_bank.id})))
        self.assertFalse(any("transfers" in note for note in result.notes))


class TestWritingAProject(ExportCase):
    def setUp(self):
        super().setUp()
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.sink = Path(self.folder.name) / "part.budgie"

    def write(self, selection=ExportSelection(), **kwargs):
        return export_project(self.state, selection, self.sink, **kwargs)

    def test_the_file_opens_as_a_project_and_holds_what_was_extracted(self):
        selection = ExportSelection(accounts=frozenset({self.ann_card.id}), categories=frozenset({self.cinema.id}))
        done = self.write(selection)
        _, opened = ProjectFile.open(self.sink)
        expected = extract(self.state, selection).state
        for store in ("persons", "accounts", "transactions", "categories", "categorizations", "rules", "groups", "memberships"):
            with self.subTest(store=store):
                self.assertEqual(dict(getattr(expected, store)), dict(getattr(opened, store)))
        self.assertEqual(self.sink, done.path)
        self.assertEqual(2, done.counts.transactions)

    def test_the_notes_come_back_with_the_file(self):
        done = self.write(ExportSelection(categories=frozenset({self.income.id})))
        self.assertTrue(any("lose their category" in note for note in done.notes))

    def test_the_saved_filters_of_the_source_stay_behind(self):
        project = ProjectFile.create(Path(self.folder.name) / "source.budgie", self.state)
        project.save_filter("mine", "{}")
        self.write()
        self.assertEqual({}, ProjectFile.open(self.sink)[0].saved_filters())

    def test_an_existing_file_is_an_error_and_is_left_as_it_was(self):
        self.sink.write_bytes(b"older")
        with self.assertRaises(ProjectError):
            self.write()
        self.assertEqual(b"older", self.sink.read_bytes())

    def test_overwrite_replaces_it(self):
        self.sink.write_bytes(b"older")
        self.write(overwrite=True)
        self.assertEqual(5, len(ProjectFile.open(self.sink)[1].transactions))

    def test_the_open_project_is_never_written(self):
        self.sink.write_bytes(b"mine")
        with self.assertRaises(ProjectError):
            self.write(overwrite=True, protect=[self.sink])
        self.assertEqual(b"mine", self.sink.read_bytes())

    def test_the_open_project_is_found_under_another_spelling(self):
        self.sink.write_bytes(b"mine")
        with self.assertRaises(ProjectError):
            self.write(overwrite=True, protect=[Path(self.folder.name) / "." / "PART.budgie"])
        self.assertEqual(b"mine", self.sink.read_bytes())

    def test_a_project_that_does_not_exist_yet_is_found_under_another_spelling_too(self):
        spelled_otherwise = Path(self.folder.name) / "sub" / ".." / "part.budgie"
        with self.assertRaises(ProjectError):
            self.write(protect=[spelled_otherwise])
        self.assertFalse(self.sink.exists())

    def test_a_file_that_is_not_the_open_project_is_written(self):
        self.write(protect=[Path(self.folder.name) / "other.budgie"])
        self.assertTrue(self.sink.exists())

    def test_a_missing_folder_is_an_error_and_leaves_nothing_behind(self):
        with self.assertRaises(ProjectError):
            export_project(self.state, ExportSelection(), Path(self.folder.name) / "nowhere" / "x.budgie")
        self.assertEqual([], list(Path(self.folder.name).iterdir()))
