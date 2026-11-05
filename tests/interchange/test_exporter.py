"""Exporting a part of the ledger: what ``extract`` takes, what it adds and what it leaves out."""
import tempfile
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from unittest import TestCase
from uuid import uuid4

from budgie.analysis.scope import DateRange, InAccounts, InCategories, Scope, TextContains, UnderCategory
from budgie.interchange.exporter import ExportSelection, categories_named_by, export_project, extract
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord
from budgie.ledger.records.categorization import Categorization
from budgie.ledger.records.goals import GoalRecord, GoalUnit
from budgie.ledger.records.groups import GroupRecord, MembershipRecord
from budgie.ledger.records.person import PersonRecord
from budgie.ledger.records.rules import KeywordSpec, RuleRecord
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.state import LedgerState
from budgie.project import ProjectError, ProjectFile

STORES = ("persons", "accounts", "transactions", "categories", "categorizations", "rules", "groups", "memberships", "goals")


def txn(account, day, text, amount="-10", month=7, **extra):
    return TransactionRecord(uuid4(), account.id, datetime(2026, month, day, tzinfo=timezone.utc), Decimal(amount), text,
                             **extra)


def scope(*criteria):
    return Scope(tuple(criteria))


class ExportCase(TestCase):
    """Two people with two accounts and one without an owner; a category tree of three levels; two rules; two groups.

    ``self.food_txn`` is filed under Groceries by the rule; ``self.fun_txn`` is filed under Cinema by hand; the others
    are not filed. Goals: a month for Food, Groceries, Fun and Cinema, a year for Expense, a total for the group Trip and
    a month for the group that has no member.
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
        M = GoalUnit.MONTH
        self.goals = {
            "food": GoalRecord(uuid4(), Decimal("500"), category_id=self.food.id, per=M),
            "groceries": GoalRecord(uuid4(), Decimal("300"), category_id=self.groceries.id, per=M),
            "fun": GoalRecord(uuid4(), Decimal("100"), category_id=self.fun.id, per=M),
            "cinema": GoalRecord(uuid4(), Decimal("60"), category_id=self.cinema.id, per=M),
            "expense": GoalRecord(uuid4(), Decimal("12000"), category_id=self.expense.id, per=GoalUnit.YEAR),
            "trip": GoalRecord(uuid4(), Decimal("3000"), group_id=self.trip.id),
            "empty": GoalRecord(uuid4(), Decimal("50"), group_id=self.empty_group.id, per=M),
        }
        self.state = self.state.with_goals(self.goals.values())

    def take(self, *criteria, **switches):
        return extract(self.state, ExportSelection(scope(*criteria), **switches))

    def txn_ids(self, extraction):
        return {t.id for t in extraction.state.transactions.values()}


class TestTakingEverything(ExportCase):
    def test_the_default_selection_holds_every_record_unchanged(self):
        result = self.take()
        for store in STORES:
            with self.subTest(store=store):
                self.assertEqual(dict(getattr(self.state, store)), dict(getattr(result.state, store)))
        self.assertEqual((), result.notes)

    def test_taking_everything_hands_back_the_ledger_itself(self):
        self.assertIs(self.state, self.take().state)

    def test_any_narrowing_makes_a_ledger_of_its_own(self):
        for criteria, switches in (((), {"keep_rules": False}), ((), {"keep_groups": False}),
                                   ((), {"keep_categorizations": False}), ((), {"keep_transactions": False}),
                                   ((DateRange(date(2000, 1, 1)),), {}), ((TextContains(""),), {})):
            with self.subTest(criteria=criteria, switches=switches):
                self.assertIsNot(self.state, self.take(*criteria, **switches).state)

    def test_the_counts_say_how_many_of_each_kind(self):
        counts = self.take().counts
        self.assertEqual((2, 4, 5, 6, 2, 2, 2, 2),
                         (counts.persons, counts.accounts, counts.transactions, counts.categories, counts.categorizations,
                          counts.rules, counts.groups, counts.memberships))

    def test_the_source_is_not_changed(self):
        before = {s: dict(getattr(self.state, s)) for s in STORES}
        self.take(InAccounts(frozenset({self.ann_card.id})), InCategories(frozenset({("sub", self.cinema.id)})))
        for store, records in before.items():
            self.assertEqual(records, dict(getattr(self.state, store)))

    def test_the_result_is_a_valid_ledger_of_its_own(self):
        result = self.take(InAccounts(frozenset({self.ann_card.id})), InCategories(frozenset({("sub", self.cinema.id)})))
        result.state.verify_index()


class TestAccounts(ExportCase):
    def test_only_the_named_accounts_and_their_transactions_come(self):
        result = self.take(InAccounts(frozenset({self.ann_card.id, self.loose.id})))
        self.assertEqual({self.ann_card.id, self.loose.id}, set(result.state.accounts))
        self.assertEqual({self.food_txn.id, self.fun_txn.id, self.cash_txn.id}, self.txn_ids(result))

    def test_the_owner_of_a_named_account_comes_and_nobody_else(self):
        self.assertEqual({self.bob.id}, set(self.take(InAccounts(frozenset({self.bob_bank.id}))).state.persons))

    def test_an_account_without_an_owner_needs_no_person(self):
        self.assertEqual({}, dict(self.take(InAccounts(frozenset({self.loose.id}))).state.persons))

    def test_without_a_criterion_on_accounts_a_person_with_no_account_comes_too(self):
        lonely = PersonRecord(uuid4(), "Cy", "#333333")
        state = self.state.with_persons([lonely])
        for switches in ({}, {"keep_rules": False}):
            with self.subTest(switches=switches):
                self.assertIn(lonely.id, extract(state, ExportSelection(**switches)).state.persons)

    def test_with_a_criterion_on_accounts_only_their_owners_come(self):
        lonely = PersonRecord(uuid4(), "Cy", "#333333")
        state = self.state.with_persons([lonely])
        result = extract(state, ExportSelection(scope(InAccounts(frozenset({self.bob_bank.id, self.ann_card.id})))))
        self.assertEqual({self.ann.id, self.bob.id}, set(result.state.persons))

    def test_no_account_named_takes_no_account_and_no_transaction(self):
        result = self.take(InAccounts(frozenset()))
        self.assertEqual((0, 0, 0), (result.counts.accounts, result.counts.transactions, result.counts.persons))

    def test_an_account_stays_when_the_other_conditions_leave_it_no_transaction(self):
        result = self.take(InAccounts(frozenset({self.ann_bank.id})), DateRange(date(2026, 12, 1)))
        self.assertEqual({self.ann_bank.id}, set(result.state.accounts))
        self.assertEqual(0, result.counts.transactions)

    def test_every_account_stays_when_no_criterion_names_accounts(self):
        result = self.take(DateRange(date(2026, 12, 1)))
        self.assertEqual(4, result.counts.accounts)
        self.assertEqual(0, result.counts.transactions)

    def test_two_criteria_on_accounts_take_the_accounts_they_share(self):
        result = self.take(InAccounts(frozenset({self.ann_card.id, self.ann_bank.id})),
                           InAccounts(frozenset({self.ann_bank.id, self.loose.id})))
        self.assertEqual({self.ann_bank.id}, set(result.state.accounts))


class TestDates(ExportCase):
    def test_both_ends_of_the_range_are_included(self):
        result = self.take(DateRange(date(2026, 7, 5), date(2026, 7, 12)))
        self.assertEqual({self.plain_txn.id, self.food_txn.id, self.bob_txn.id}, self.txn_ids(result))

    def test_a_range_can_be_open_on_one_side(self):
        self.assertEqual({self.fun_txn.id}, self.txn_ids(self.take(DateRange(first=date(2026, 7, 13)))))
        self.assertEqual({self.cash_txn.id}, self.txn_ids(self.take(DateRange(last=date(2026, 7, 4)))))

    def test_the_day_is_the_utc_day(self):
        late = TransactionRecord(uuid4(), self.loose.id, datetime(2026, 8, 3, 23, 59, 59, tzinfo=timezone.utc),
                                 Decimal("-1"), "LATE")
        state = self.state.with_transactions([late])
        self.assertIn(late.id, extract(state, ExportSelection(scope(DateRange(last=date(2026, 8, 3))))).state.transactions)
        self.assertNotIn(late.id, extract(state, ExportSelection(scope(DateRange(last=date(2026, 8, 2))))).state.transactions)

    def test_every_condition_must_hold(self):
        result = self.take(DateRange(first=date(2026, 7, 1)), TextContains("market"))
        self.assertEqual({self.food_txn.id, self.bob_txn.id}, self.txn_ids(result))


class TestCategories(ExportCase):
    def named(self, *criteria):
        return categories_named_by(self.state, scope(*criteria))

    def test_a_subcategory_filter_names_the_subcategory_and_its_parents_come_with_it(self):
        result = self.take(InCategories(frozenset({("sub", self.cinema.id)})))
        self.assertEqual({self.expense.id, self.fun.id, self.cinema.id}, set(result.state.categories))
        self.assertEqual(1, sum("2 categories came with" in note for note in result.notes))

    def test_only_the_transactions_of_the_named_categories_come(self):
        result = self.take(InCategories(frozenset({("sub", self.cinema.id)})))
        self.assertEqual({self.fun_txn.id}, self.txn_ids(result))
        self.assertEqual({self.fun_txn.id}, set(result.state.categorizations))

    def test_a_category_key_names_that_category_and_not_the_ones_below_it(self):
        result = self.take(InCategories(frozenset({("cat", self.food.id)})))
        self.assertEqual({self.expense.id, self.food.id}, set(result.state.categories))
        self.assertEqual(set(), self.txn_ids(result))        # nothing is filed straight at Food

    def test_a_type_key_names_the_root_of_that_type(self):
        filed = txn(self.loose, 2, "UNSORTED SPEND")
        state = self.state.with_transactions([filed]).with_categorizations({filed.id: Categorization(self.expense.id)})
        result = extract(state, ExportSelection(scope(InCategories(frozenset({("type", "Expense")})))))
        self.assertEqual({self.expense.id}, set(result.state.categories))
        self.assertEqual({filed.id}, {t.id for t in result.state.transactions.values()})

    def test_uncategorized_names_no_category_at_all(self):
        result = self.take(InCategories(frozenset({"uncat"})))
        self.assertEqual((0, 0, 0), (result.counts.categories, result.counts.rules, result.counts.categorizations))
        self.assertEqual({self.plain_txn.id, self.bob_txn.id, self.cash_txn.id}, self.txn_ids(result))

    def test_under_a_category_names_it_and_its_subcategories(self):
        self.assertEqual({self.food.id, self.groceries.id}, self.named(UnderCategory(("cat", self.food.id))))

    def test_two_category_criteria_take_what_both_name(self):
        both = self.named(InCategories(frozenset({("sub", self.cinema.id), ("sub", self.groceries.id)})),
                          InCategories(frozenset({("sub", self.cinema.id), ("cat", self.fun.id)})))
        self.assertEqual({self.cinema.id}, both)

    def test_a_scope_without_a_category_criterion_names_none_and_every_category_comes(self):
        self.assertIsNone(self.named(DateRange(date(2026, 1, 1))))
        self.assertEqual(6, self.take(DateRange(date(2026, 1, 1))).counts.categories)

    def test_a_key_of_a_category_that_is_not_in_the_ledger_is_ignored(self):
        self.assertEqual({self.income.id}, self.named(InCategories(frozenset({("cat", uuid4()), ("type", "Income")}))))

    def test_a_choice_that_holds_its_parents_adds_nothing(self):
        result = self.take(InCategories(frozenset({("type", "Expense"), ("cat", self.fun.id)})))
        self.assertFalse(any("came with" in note for note in result.notes))

    def test_every_exported_transaction_keeps_its_category_in_the_export(self):
        result = self.take(InCategories(frozenset({("sub", self.groceries.id), ("sub", self.cinema.id)})))
        for categorization in result.state.categorizations.values():
            self.assertIn(categorization.target_id, result.state.categories)
        self.assertEqual({self.food_txn.id, self.fun_txn.id}, set(result.state.categorizations))

    def test_only_the_rules_of_the_categories_in_the_export_come(self):
        result = self.take(InCategories(frozenset({("sub", self.groceries.id)})))
        self.assertEqual({self.rule.id}, set(result.state.rules))


class TestSwitches(ExportCase):
    def test_without_transactions_the_definitions_come_alone(self):
        result = self.take(keep_transactions=False)
        self.assertEqual((0, 0, 0), (result.counts.transactions, result.counts.categorizations, result.counts.memberships))
        self.assertEqual((2, 4, 6, 2), (result.counts.persons, result.counts.accounts, result.counts.categories,
                                        result.counts.rules))

    def test_without_transactions_the_scope_still_says_which_accounts_and_categories(self):
        result = self.take(InAccounts(frozenset({self.bob_bank.id})), InCategories(frozenset({("sub", self.cinema.id)})),
                           keep_transactions=False)
        self.assertEqual({self.bob_bank.id}, set(result.state.accounts))
        self.assertEqual({self.cinema.id, self.fun.id, self.expense.id}, set(result.state.categories))
        self.assertEqual({self.cinema_rule.id}, set(result.state.rules))
        self.assertEqual(0, result.counts.transactions)

    def test_without_categorizations_every_transaction_is_uncategorized(self):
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
        self.assertEqual(self.rule.id, self.take().state.categorizations[self.food_txn.id].matched_rule_id)

    def test_a_rule_that_was_pointed_at_another_category_is_left_out_with_its_link(self):
        moved = RuleRecord(uuid4(), self.cinema.id, KeywordSpec("market"))
        state = self.state.with_rules([moved]).with_categorizations(
            {self.food_txn.id: Categorization(self.groceries.id, matched_rule_id=moved.id)})
        result = extract(state, ExportSelection(scope(InCategories(frozenset({("sub", self.groceries.id)})))))
        self.assertNotIn(moved.id, result.state.rules)
        self.assertIsNone(result.state.categorizations[self.food_txn.id].matched_rule_id)

    def test_without_groups_there_are_no_groups_and_no_memberships(self):
        result = self.take(keep_groups=False)
        self.assertEqual((0, 0), (result.counts.groups, result.counts.memberships))


class TestGroups(ExportCase):
    def test_a_membership_comes_only_with_its_transaction(self):
        result = self.take(InAccounts(frozenset({self.ann_card.id})))
        self.assertEqual({MembershipRecord(self.trip.id, self.food_txn.id).id}, set(result.state.memberships))

    def test_a_group_with_no_member_left_is_left_out(self):
        self.assertNotIn(self.trip.id, self.take(InAccounts(frozenset({self.ann_bank.id}))).state.groups)

    def test_a_group_that_never_had_a_member_stays(self):
        self.assertIn(self.empty_group.id, self.take(InAccounts(frozenset({self.ann_bank.id}))).state.groups)


class TestTransfers(ExportCase):
    def setUp(self):
        super().setUp()
        self.out = txn(self.ann_bank, 3, "MOVE", "-50", transfer_id="t1")
        self.into = txn(self.bob_bank, 3, "MOVE", "50", transfer_id="t1")
        self.state = self.state.with_transactions([self.out, self.into])

    def test_a_transfer_with_one_side_out_is_reported(self):
        result = extract(self.state, ExportSelection(scope(InAccounts(frozenset({self.ann_bank.id})))))
        self.assertEqual(1, sum("1 transfers have only one side" in note for note in result.notes))

    def test_a_transfer_with_both_sides_in_is_not(self):
        result = extract(self.state, ExportSelection(scope(InAccounts(frozenset({self.ann_bank.id, self.bob_bank.id})))))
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
        selection = ExportSelection(scope(InAccounts(frozenset({self.ann_card.id})),
                                          InCategories(frozenset({("sub", self.cinema.id)}))))
        done = self.write(selection)
        _, opened = ProjectFile.open(self.sink)
        expected = extract(self.state, selection).state
        for store in STORES:
            with self.subTest(store=store):
                self.assertEqual(dict(getattr(expected, store)), dict(getattr(opened, store)))
        self.assertEqual(self.sink, done.path)
        self.assertEqual(1, done.counts.transactions)

    def test_the_notes_come_back_with_the_file(self):
        done = self.write(ExportSelection(scope(InCategories(frozenset({("sub", self.cinema.id)})))))
        self.assertTrue(any("came with" in note for note in done.notes))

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


class TestGoals(ExportCase):
    def exported(self, result):
        """The goals of a result by the name this test gave them."""
        names = {goal.id: name for name, goal in self.goals.items()}
        return {names[gid] for gid in result.state.goals}

    def test_everything_brings_every_goal_with_its_id(self):
        result = self.take()
        self.assertEqual(set(self.goals), self.exported(result))
        self.assertEqual(7, result.counts.goals)

    def test_the_goals_can_be_left_out(self):
        result = self.take(keep_goals=False)
        self.assertEqual({}, dict(result.state.goals))
        self.assertEqual(0, result.counts.goals)
        self.assertEqual(len(self.state.categories), len(result.state.categories))

    def test_a_category_choice_takes_the_goals_of_those_categories_and_of_the_parents_that_come(self):
        result = self.take(InCategories(frozenset({("sub", self.cinema.id)})))
        # Trip has no member among the exported transactions, so its goal stays behind; the empty group stays
        self.assertEqual({"cinema", "fun", "expense", "empty"}, self.exported(result))

    def test_a_goal_of_a_category_that_is_not_exported_stays_behind(self):
        result = self.take(InCategories(frozenset({("sub", self.cinema.id)})))
        self.assertTrue({"food", "groceries"}.isdisjoint(self.exported(result)))

    def test_a_goal_never_points_at_a_category_that_is_not_in_the_export(self):
        result = self.take(InCategories(frozenset({("sub", self.groceries.id)})))
        for goal in result.state.goals.values():
            if goal.category_id is not None:
                self.assertIn(goal.category_id, result.state.categories)

    def test_a_group_goal_comes_with_its_group(self):
        result = self.take()
        self.assertIn("trip", self.exported(result))

    def test_a_group_goal_of_a_group_with_no_member_left_is_left_out_with_a_note(self):
        result = self.take(InAccounts(frozenset({self.ann_bank.id})))                 # no member of Trip is in it
        self.assertNotIn("trip", self.exported(result))
        self.assertIn("empty", self.exported(result))                                   # it never had a member: it stays
        self.assertTrue(any("1 goal on groups that are not in the export was left out" in n for n in result.notes))

    def test_without_the_groups_their_goals_cannot_come(self):
        result = self.take(keep_groups=False)
        self.assertEqual(set(self.goals) - {"trip", "empty"}, self.exported(result))
        self.assertTrue(any("2 goals on groups that are not in the export were left out" in n for n in result.notes))

    def test_goals_with_no_group_to_leave_out_make_no_note(self):
        result = self.take(keep_groups=False, keep_goals=False)
        self.assertFalse(any("goal" in n for n in result.notes))

    def test_without_the_transactions_the_categories_still_bring_their_goals(self):
        result = self.take(keep_transactions=False)
        self.assertTrue({"food", "groceries", "fun", "cinema", "expense"} <= self.exported(result))
        self.assertNotIn("trip", self.exported(result))               # its members are gone, so is the group

    def test_the_result_with_goals_is_a_valid_ledger(self):
        self.take(InCategories(frozenset({("sub", self.cinema.id)}))).state.verify_index()

    def test_the_written_project_holds_the_goals(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        sink = Path(folder.name) / "part.budgie"
        selection = ExportSelection(scope(InCategories(frozenset({("sub", self.cinema.id)}))))
        done = export_project(self.state, selection, sink)
        _, opened = ProjectFile.open(sink)
        self.assertEqual(dict(extract(self.state, selection).state.goals), dict(opened.goals))
        self.assertEqual(len(opened.goals), done.counts.goals)
