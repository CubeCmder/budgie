"""Every command: what it does to a real ledger, its label (written out here), that it is one commit that one undo
undoes, and its refusals by violation class."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

from budgie.app import commands
from budgie.app.violations import (
    GoalNotAvailable, PersonOwnsAccounts, RecordGone, RecordKind,
)
from budgie.ledger.goals import goal_of, group_goal_of
from budgie.ledger.ids import Id
from budgie.ledger.records.account import AccountRecord, AccountType, SignConvention
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord, CategoryType
from budgie.ledger.records.categorization import CategorizationSource
from budgie.ledger.records.goals import CategoryGoalRecord, GoalUnit, GroupGoalRecord
from budgie.ledger.records.groups import GroupRecord, membership_id
from budgie.ledger.records.person import PersonRecord
from budgie.ledger.records.rules import KeywordSpec, RuleBody, RuleRecord
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.violations import (
    AccountNameTaken, CategoryNameTaken, CategoryTooDeep, GoalInvalid, GroupNameTaken, PersonNameTaken,
    RecordMissing, RootNotAKind,
)
from budgie.session.session import StaleStateError
from budgie.utils.errors import Refused
from tests.app.support import Household


class Refuses(Household):
    """Helpers for the tests that read a refusal."""

    def refusal(self, command_or_build) -> tuple:
        """The violations of the ``Refused`` that building or running raises."""
        with self.assertRaises(Refused) as caught:
            command = command_or_build() if callable(command_or_build) and not isinstance(command_or_build, commands.Command) \
                else command_or_build
            self.workspace.run(command)
        return caught.exception.violations

    def assertRefused(self, command_or_build, kind: type) -> object:
        before, steps = self.workspace.state, len(self.workspace.history().entries)
        (violation,) = self.refusal(command_or_build)
        self.assertIsInstance(violation, kind)
        self.assertIs(before, self.workspace.state, "a refused command must leave the ledger as it was")
        self.assertEqual(steps, len(self.workspace.history().entries), "a refused command is not in the history")
        self.assertFalse(self.workspace.is_dirty)
        return violation


class TestARefusedCommandLeavesTheSessionUsable(Refuses):
    def test_after_a_refusal_the_next_command_works(self):
        self.assertRefused(commands.add_account(" CHEQUING", AccountType.CASH, self.ana.id), AccountNameTaken)
        after = self.run_one(commands.add_account("Cash", AccountType.CASH, self.ana.id), "Add account Cash")
        self.assertEqual(len(self.state.accounts) + 1, len(after.accounts))

    def test_the_same_name_for_another_owner_or_for_none_is_fine(self):
        self.run_one(commands.add_account("Chequing", AccountType.CHECKING), "Add account Chequing")

    def test_a_subcategory_refused_for_its_name_does_not_stop_a_free_one(self):
        self.assertRefused(commands.add_subcategory(self.expense.id, "food"), CategoryNameTaken)
        self.run_one(commands.add_subcategory(self.food.id, "Coffee"), "Add subcategory Coffee")


class TestPersons(Refuses):
    def test_add_a_person(self):
        command = commands.add_person("Cy", "#123456")
        after = self.run_one(command, "Add person Cy")
        (made,) = command.created
        self.assertEqual(("Cy", "#123456"), (after.persons[made].name, after.persons[made].color))

    def test_a_person_name_is_unique_without_case_and_surrounding_spaces(self):
        violation = self.assertRefused(commands.add_person("  ANA ", "#000000"), PersonNameTaken)
        self.assertEqual(("Ana", "  ANA "), (violation.held, violation.asked))
        self.assertIn("There is already a person called", violation.render())

    def test_rename_a_person(self):
        after = self.run_one(commands.rename_person(self.state, self.ana.id, "Anna"), "Rename Ana to Anna")
        self.assertEqual("Anna", after.persons[self.ana.id].name)

    def test_a_person_may_change_the_case_of_their_own_name(self):
        after = self.run_one(commands.rename_person(self.state, self.ana.id, "ANA"), "Rename Ana to ANA")
        self.assertEqual("ANA", after.persons[self.ana.id].name)

    def test_renaming_to_another_persons_name_is_refused(self):
        self.assertRefused(commands.rename_person(self.state, self.ana.id, "ben"), PersonNameTaken)

    def test_renaming_a_person_who_is_gone_is_refused_when_built_and_when_run(self):
        command = commands.rename_person(self.state, self.ben.id, "Bo")
        self.workspace.run(commands.delete_account(self.state, self.bens.id))
        self.workspace.run(commands.delete_person(self.workspace.state, self.ben.id))
        violation = self.assertRefused(command, RecordGone)
        self.assertEqual((RecordKind.PERSON, self.ben.id), (violation.what, violation.id))
        with self.assertRaises(Refused):
            commands.rename_person(self.workspace.state, self.ben.id, "Bo")

    def test_delete_a_person_who_owns_nothing(self):
        self.workspace.run(commands.delete_account(self.state, self.bens.id))
        state = self.workspace.state
        after = self.run_one(commands.delete_person(state, self.ben.id), "Delete person Ben")
        self.assertNotIn(self.ben.id, after.persons)

    def test_a_person_who_owns_accounts_is_not_deleted(self):
        violation = self.assertRefused(commands.delete_person(self.state, self.ana.id), PersonOwnsAccounts)
        self.assertEqual(("Ana", 2), (violation.name, violation.accounts))
        self.assertIn(self.chequing.id, self.workspace.state.accounts)


class TestAccounts(Refuses):
    def test_add_an_account(self):
        command = commands.add_account("Cash", AccountType.CASH, self.ben.id, "Wallet", SignConvention.PositiveIsExpense)
        after = self.run_one(command, "Add account Cash")
        account = after.accounts[command.created[0]]
        self.assertEqual((self.ben.id, "Wallet", SignConvention.PositiveIsExpense), (account.owner_id, account.institution,
                                                                                     account.sign_convention))

    def test_an_account_name_is_unique_for_its_owner_only(self):
        self.run_one(commands.add_account("Visa", AccountType.CREDIT_CARD, self.ben.id), "Add account Visa")
        violation = self.assertRefused(commands.add_account(" visa", AccountType.CASH, self.ana.id), AccountNameTaken)
        self.assertEqual("Ana", violation.owner)

    def test_a_shared_account_name_is_unique_among_the_shared(self):
        self.assertRefused(commands.add_account("JOINT", AccountType.CASH), AccountNameTaken)

    def test_edit_an_account_keeps_what_the_dialog_does_not_show(self):
        self.workspace.run(lambda s: s.with_(replace(s.accounts[self.visa.id], account_number_last4="1234")))
        after = self.run_one(commands.edit_account(self.visa.id, "Card", AccountType.LOAN, "Bank", self.ben.id, None),
                             "Edit account Card")
        edited = after.accounts[self.visa.id]
        self.assertEqual(("Card", AccountType.LOAN, "Bank", self.ben.id, "1234"),
                         (edited.name, edited.type, edited.institution, edited.owner_id, edited.account_number_last4))

    def test_editing_an_account_to_a_taken_name_is_refused(self):
        self.assertRefused(commands.edit_account(self.visa.id, "chequing", AccountType.CHECKING, "", self.ana.id, None),
                           AccountNameTaken)

    def test_an_account_may_change_the_case_of_its_own_name(self):
        after = self.run_one(commands.edit_account(self.visa.id, "VISA", AccountType.CREDIT_CARD, "", self.ana.id, None),
                             "Edit account VISA")
        self.assertEqual("VISA", after.accounts[self.visa.id].name)

    def test_assign_an_account(self):
        after = self.run_one(commands.assign_account(self.state, self.visa.id, self.ben.id), "Assign Visa to Ben")
        self.assertEqual(self.ben.id, after.accounts[self.visa.id].owner_id)

    def test_assigning_to_an_owner_who_has_that_name_is_refused(self):
        self.assertRefused(commands.assign_account(self.state, self.chequing.id, self.ben.id), AccountNameTaken)

    def test_assigning_to_a_person_who_is_not_there_is_refused(self):
        with self.assertRaises(Refused) as caught:
            commands.assign_account(self.state, self.visa.id, Id.new(PersonRecord))
        self.assertIsInstance(caught.exception.violations[0], RecordGone)

    def test_delete_an_account_takes_its_transactions(self):
        after = self.run_one(commands.delete_account(self.state, self.chequing.id), "Delete account Chequing")
        self.assertNotIn(self.chequing.id, after.accounts)
        self.assertEqual({self.t4.id}, set(after.transactions))
        self.assertNotIn(self.t2.id, after.categorizations)
        self.assertEqual(0, len(after.memberships))


class TestTransactions(Refuses):
    def test_add_a_transaction_in_utc(self):
        local = datetime(2026, 2, 1, 23, 30, tzinfo=timezone(timedelta(hours=-5)))
        command = commands.add_transaction(self.chequing.id, local, Decimal("-3.25"), "COFFEE", "Cafe", "note")
        after = self.run_one(command, "Add transaction COFFEE")
        made = after.transactions[command.created[0]]
        self.assertEqual(datetime(2026, 2, 2, 4, 30, tzinfo=timezone.utc), made.date)
        self.assertEqual(("Cafe", "note", Decimal("-3.25")), (made.merchant, made.notes, made.amount))
        self.assertNotIn(made.id, after.categorizations)

    def test_a_naive_date_is_a_utc_calendar_stamp(self):
        command = commands.add_transaction(self.chequing.id, datetime(2026, 2, 1), Decimal(1), "X")
        after = self.run_one(command, "Add transaction X")
        self.assertEqual(datetime(2026, 2, 1, tzinfo=timezone.utc), after.transactions[command.created[0]].date)

    def test_a_transaction_of_an_unknown_account_is_refused(self):
        violation = self.assertRefused(
            commands.add_transaction(Id.new(AccountRecord), datetime(2026, 2, 1), Decimal(1), "X"), RecordMissing)
        self.assertIn("Transactions reference unknown accounts", violation.render())

    def test_edit_a_transaction_keeps_the_category_and_the_bank_id(self):
        self.workspace.run(lambda s: s.with_(replace(s.transactions[self.t2.id], external_id="B-1", transfer_id="T-1")))
        after = self.run_one(
            commands.edit_transaction(self.t2.id, self.visa.id, datetime(2026, 3, 1), Decimal("-7"), "NEW", "m", "n"),
            "Edit transaction NEW")
        edited = after.transactions[self.t2.id]
        self.assertEqual((self.visa.id, "NEW", Decimal("-7"), "B-1", "T-1"),
                         (edited.account_id, edited.description, edited.amount, edited.external_id, edited.transfer_id))
        self.assertEqual(self.groceries.id, after.categorizations[self.t2.id].target_id)

    def test_editing_a_transaction_that_is_gone_is_refused(self):
        self.assertRefused(commands.edit_transaction(Id.new(TransactionRecord), self.visa.id, datetime(2026, 3, 1),
                                                     Decimal(1), "x", "", ""), RecordGone)

    def test_delete_transactions_takes_their_categorizations_and_memberships(self):
        after = self.run_one(commands.delete_transactions([self.t1.id, self.t3.id, self.t1.id]), "Delete 2 transaction(s)")
        self.assertEqual({self.t2.id, self.t4.id}, set(after.transactions))
        self.assertNotIn(self.t1.id, after.categorizations)
        self.assertEqual(0, len(after.memberships))

    def test_categorize_is_manual_and_replaces_whatever_was_there(self):
        after = self.run_one(commands.categorize(self.state, [self.t1.id, self.t3.id], self.salary.id),
                             "Categorize 2 transaction(s) as Salary")
        for each in (self.t1.id, self.t3.id):
            filed = after.categorizations[each]
            self.assertEqual((self.salary.id, CategorizationSource.MANUAL, 100.0, None, None),
                             (filed.target_id, filed.source, filed.confidence, filed.matched_pattern, filed.matched_rule_id))

    def test_categorize_at_any_level_and_a_category_that_is_gone_is_refused(self):
        after = self.run_one(commands.categorize(self.state, [self.t3.id], self.expense.id),
                             "Categorize 1 transaction(s) as Expense")
        self.assertEqual(self.expense.id, after.categorizations[self.t3.id].target_id)
        with self.assertRaises(Refused):
            commands.categorize(self.state, [self.t3.id], Id.new(CategoryRecord))

    def test_categorizing_a_transaction_that_is_not_there_is_refused(self):
        self.assertRefused(commands.categorize(self.state, [Id.new(TransactionRecord)], self.food.id), RecordMissing)

    def test_clear_category_keeps_the_transaction(self):
        """The trap: ``without(transaction.id)`` would delete the transaction."""
        after = self.run_one(commands.clear_category([self.t1.id, self.t2.id, self.t3.id]),
                             "Clear category of 3 transaction(s)")
        self.assertEqual(set(self.state.transactions), set(after.transactions))
        self.assertEqual(0, len(after.categorizations))
        self.assertIn(self.t1.id, after.transactions)
        self.assertEqual(1, len(after.memberships), "the group membership of a cleared transaction stays")

    def test_clear_category_of_nothing_changes_nothing(self):
        before = self.workspace.state
        self.workspace.run(commands.clear_category([self.t3.id]))
        self.assertIs(before, self.workspace.state)


class TestCategories(Refuses):
    def test_add_a_category_below_an_existing_type(self):
        command = commands.add_category(CategoryType.Expense, "Fun")
        after = self.run_one(command, "Add category Fun")
        made = after.categories[command.created[0]]
        self.assertEqual((CategoryLevel.Two, self.expense.id), (after.level_of(made.id), made.parent_id))
        self.assertEqual(len(self.state.categories) + 1, len(after.categories))

    def test_the_first_category_of_a_type_makes_the_root_in_the_same_commit(self):
        self.workspace.run(commands.delete_category(self.state, self.income.id))
        state = self.workspace.state
        self.assertNotIn(self.income.id, state.categories)
        command = commands.add_category(CategoryType.Income, "Gifts")
        after = self.run_one(command, "Add category Gifts")
        made = after.categories[command.created[0]]
        root = after.categories[made.parent_id]
        self.assertEqual(("Income", CategoryLevel.One, None), (root.name, after.level_of(root.id), root.parent_id))

    def test_a_category_name_is_unique_below_its_parent(self):
        violation = self.assertRefused(commands.add_category(CategoryType.Expense, " FOOD"), CategoryNameTaken)
        self.assertEqual("Expense", violation.parent)

    def test_add_a_subcategory(self):
        command = commands.add_subcategory(self.food.id, "Coffee")
        after = self.run_one(command, "Add subcategory Coffee")
        made = after.categories[command.created[0]]
        self.assertEqual((CategoryLevel.Three, self.food.id), (after.level_of(made.id), made.parent_id))

    def test_a_subcategory_name_is_unique_below_its_parent(self):
        self.assertRefused(commands.add_subcategory(self.food.id, "groceries"), CategoryNameTaken)

    def test_nothing_goes_below_the_deepest_level(self):
        violation = self.assertRefused(commands.add_subcategory(self.groceries.id, "Beans"), CategoryTooDeep)
        self.assertEqual("Expense > Food > Groceries > Beans", violation.path)
        self.assertEqual("'Expense > Food > Groceries > Beans' would be at level 4: categories go no deeper than level 3.",
                         violation.render())

    def test_a_subcategory_below_a_category_that_is_gone_is_refused(self):
        self.assertRefused(commands.add_subcategory(Id.new(CategoryRecord), "x"), RecordGone)

    def test_rename_a_category(self):
        after = self.run_one(commands.rename_category(self.state, self.food.id, "Eating"), "Rename Food to Eating")
        self.assertEqual("Eating", after.categories[self.food.id].name)
        self.assertEqual(self.food.id, after.categorizations[self.t1.id].target_id)

    def test_a_category_may_change_the_case_of_its_own_name(self):
        self.run_one(commands.rename_category(self.state, self.food.id, "FOOD"), "Rename Food to FOOD")

    def test_renaming_to_a_sibling_is_refused(self):
        self.assertRefused(commands.rename_category(self.state, self.rent.id, "food"), CategoryNameTaken)

    def test_a_root_cannot_be_renamed_to_something_that_is_not_a_type(self):
        self.assertRefused(commands.rename_category(self.state, self.expense.id, "Spending"), RootNotAKind)

    def test_move_a_subcategory_keeps_its_id_and_its_transactions(self):
        after = self.run_one(commands.move_subcategory(self.state, self.groceries.id, self.rent.id),
                             "Move Groceries to Rent")
        self.assertEqual(self.rent.id, after.categories[self.groceries.id].parent_id)
        self.assertEqual(self.groceries.id, after.categorizations[self.t2.id].target_id)

    def test_moving_below_a_type_makes_a_subcategory_a_category(self):
        after = self.run_one(commands.move_subcategory(self.state, self.groceries.id, self.expense.id),
                             "Move Groceries to Expense")
        self.assertEqual((self.expense.id, CategoryLevel.Two),
                         (after.categories[self.groceries.id].parent_id, after.level_of(self.groceries.id)))
        self.assertEqual(self.groceries.id, after.categorizations[self.t2.id].target_id)

    def test_moving_a_category_with_subcategories_below_a_category_is_refused_for_what_hangs_below_it(self):
        violation = self.assertRefused(commands.move_subcategory(self.state, self.food.id, self.rent.id), CategoryTooDeep)
        self.assertEqual("Expense > Rent > Food > Groceries", violation.path)

    def test_moving_where_the_name_is_taken_is_refused(self):
        self.workspace.run(commands.add_subcategory(self.rent.id, "groceries"))
        self.assertRefused(commands.move_subcategory(self.workspace.state, self.groceries.id, self.rent.id),
                           CategoryNameTaken)

    def test_delete_a_category_takes_its_subtree_and_goals_and_detaches_its_rules(self):
        after = self.run_one(commands.delete_category(self.state, self.food.id), "Delete category Food")
        self.assertEqual({self.groceries.id, self.food.id}, set(self.state.categories) - set(after.categories))
        self.assertEqual(0, len(after.categorizations))
        self.assertEqual(0, len(after.category_goals))
        self.assertIsNone(after.rules[self.rule.id].category_id)

    def test_delete_a_subcategory_says_subcategory(self):
        after = self.run_one(commands.delete_category(self.state, self.groceries.id), "Delete subcategory Groceries")
        self.assertNotIn(self.groceries.id, after.categories)
        self.assertNotIn(self.t2.id, after.categorizations)


class TestRules(Refuses):
    def test_add_a_rule(self):
        command = commands.add_rule(self.state, self.food.id, RuleBody(KeywordSpec("metro")))
        after = self.run_one(command, f"Add rule {_described(KeywordSpec('metro'))} to Food")
        made = after.rules[command.created[0]]
        self.assertEqual((self.food.id, KeywordSpec("metro")), (made.category_id, made.spec))

    def test_a_rule_with_limits_is_described_with_them(self):
        from budgie.ledger.records.rules import AmountConstraint, Direction
        body = RuleBody(KeywordSpec("metro"), 80.0, 2, True, (AmountConstraint(minimum=Decimal(5), direction=Direction.EXPENSE),))
        command = commands.add_rule(self.state, self.food.id, body)
        self.assertIn(" WITH ", command.label)
        after = self.run_one(command, command.label)
        self.assertEqual((80.0, 2), (after.rules[command.created[0]].confidence, after.rules[command.created[0]].priority))

    def test_a_rule_for_a_category_that_is_gone_is_refused(self):
        with self.assertRaises(Refused) as caught:
            commands.add_rule(self.state, Id.new(CategoryRecord), RuleBody(KeywordSpec("x")))
        self.assertIsInstance(caught.exception.violations[0], RecordGone)

    def test_remove_a_rule_keeps_the_categorizations_it_made(self):
        after = self.run_one(commands.remove_rule(self.state, self.rule.id),
                             f"Remove rule {_described(self.rule.spec)}")
        self.assertNotIn(self.rule.id, after.rules)
        kept = after.categorizations[self.t1.id]
        self.assertEqual((self.food.id, None), (kept.target_id, kept.matched_rule_id))

    def test_removing_a_rule_that_is_gone_is_refused(self):
        with self.assertRaises(Refused):
            commands.remove_rule(self.state, Id.new(RuleRecord))


def _described(spec) -> str:
    from budgie.matching.matcher import describe
    return describe(spec)


class TestGroups(Refuses):
    def test_add_a_group(self):
        command = commands.add_group("Holiday", "#BA7517", "note")
        after = self.run_one(command, "New group Holiday")
        made = after.groups[command.created[0]]
        self.assertEqual(("Holiday", "#BA7517", "note"), (made.name, made.color, made.note))

    def test_a_group_name_is_unique_without_case_and_surrounding_spaces(self):
        violation = self.assertRefused(commands.add_group(" TRIP ", None), GroupNameTaken)
        self.assertEqual(("Trip", " TRIP "), (violation.held, violation.asked))

    def test_create_a_group_with_transactions_is_one_commit(self):
        command = commands.create_group_with("Holiday", "#1D9E75", "", [self.t2.id, self.t3.id, self.t2.id])
        after = self.run_one(command, "New group Holiday with 2 transaction(s)")
        group = command.created[0]
        self.assertEqual({self.t2.id, self.t3.id},
                         {m.transaction_id for m in after.memberships.values() if m.group_id == group})

    def test_creating_a_group_with_a_taken_name_changes_nothing(self):
        self.assertRefused(commands.create_group_with("condo", None, "", [self.t2.id]), GroupNameTaken)

    def test_creating_a_group_with_a_transaction_that_is_not_there_is_refused(self):
        self.assertRefused(commands.create_group_with("New", None, "", [Id.new(TransactionRecord)]), RecordMissing)

    def test_edit_a_group_keeps_its_colour_and_members(self):
        after = self.run_one(commands.edit_group(self.trip.id, "Journey", "n"), "Edit group Journey")
        edited = after.groups[self.trip.id]
        self.assertEqual(("Journey", "n", "#BA7517"), (edited.name, edited.note, edited.color))
        self.assertIn(membership_id(self.trip.id, self.t1.id), after.memberships)

    def test_a_group_may_change_the_case_of_its_own_name_but_not_take_another(self):
        self.run_one(commands.edit_group(self.trip.id, "TRIP", ""), "Edit group TRIP")
        self.assertRefused(commands.edit_group(self.trip.id, "condo", ""), GroupNameTaken)

    def test_editing_a_group_that_is_gone_is_refused(self):
        self.assertRefused(commands.edit_group(Id.new(type(self.trip)), "x", ""), RecordGone)

    def test_delete_a_group_keeps_its_transactions(self):
        after = self.run_one(commands.delete_group(self.state, self.trip.id), "Delete group Trip")
        self.assertNotIn(self.trip.id, after.groups)
        self.assertEqual(0, len(after.memberships))
        self.assertEqual(set(self.state.transactions), set(after.transactions))

    def test_add_to_a_group_leaves_those_already_in_it(self):
        after = self.run_one(commands.add_to_group(self.state, self.trip.id, [self.t1.id, self.t2.id]),
                             "Add 2 transaction(s) to Trip")
        self.assertEqual({self.t1.id, self.t2.id},
                         {m.transaction_id for m in after.memberships.values() if m.group_id == self.trip.id})

    def test_adding_to_a_group_a_transaction_that_is_not_there_is_refused(self):
        self.assertRefused(commands.add_to_group(self.state, self.trip.id, [Id.new(TransactionRecord)]), RecordMissing)

    def test_remove_from_a_group(self):
        after = self.run_one(commands.remove_from_group(self.state, self.trip.id, [self.t1.id, self.t3.id]),
                             "Remove 2 transaction(s) from Trip")
        self.assertEqual(0, len(after.memberships))
        self.assertIn(self.t1.id, after.transactions)


class TestGoals(Refuses):
    def test_the_first_goal_of_a_category_is_set(self):
        after = self.run_one(commands.set_category_goal(self.state, self.rent.id, Decimal("1200"), GoalUnit.MONTH),
                             "Set a limit of $1,200 a month on Rent")
        goal = goal_of(after, self.rent.id)
        self.assertEqual((Decimal("1200"), GoalUnit.MONTH), (goal.amount, goal.per))

    def test_an_income_category_gets_a_target(self):
        self.run_one(commands.set_category_goal(self.state, self.salary.id, Decimal("12.5"), GoalUnit.WEEK),
                     "Set a target of $12.50 a week on Salary")

    def test_setting_again_edits_the_goal_and_keeps_its_id(self):
        after = self.run_one(commands.set_category_goal(self.state, self.food.id, Decimal(350), GoalUnit.QUARTER),
                             "Change the limit of Food to $350 a quarter")
        goal = goal_of(after, self.food.id)
        self.assertEqual((self.goal.id, Decimal(350), GoalUnit.QUARTER), (goal.id, goal.amount, goal.per))

    def test_a_goal_amount_must_be_positive(self):
        with self.assertRaises(Refused) as caught:
            commands.set_category_goal(self.state, self.food.id, Decimal(0), GoalUnit.MONTH)
        self.assertIsInstance(caught.exception.violations[0], GoalInvalid)

    def test_a_transfer_takes_no_goal(self):
        with self.assertRaises(Refused) as caught:
            commands.set_category_goal(self.state, self.card.id, Decimal(10), GoalUnit.MONTH)
        (violation,) = caught.exception.violations
        self.assertIsInstance(violation, GoalNotAvailable)
        self.assertEqual("Transfer > Card payment", violation.path)

    def test_a_goal_on_a_category_that_is_gone_is_refused(self):
        with self.assertRaises(Refused):
            commands.set_category_goal(self.state, Id.new(CategoryRecord), Decimal(1), GoalUnit.MONTH)

    def test_remove_a_goal(self):
        after = self.run_one(commands.remove_goal(self.state, self.goal.id), "Remove the limit of $300 a month on Food")
        self.assertEqual(0, len(after.category_goals))

    def test_remove_a_target_and_a_goal_on_a_group(self):
        self.workspace.run(commands.set_category_goal(self.state, self.salary.id, Decimal(900), GoalUnit.YEAR))
        target = goal_of(self.workspace.state, self.salary.id)
        self.run_one(commands.remove_goal(self.workspace.state, target.id), "Remove the target of $900 a year on Salary")
        on_group = GroupGoalRecord(self.trip.id, Decimal(50), None)
        self.workspace.run(lambda s: s.with_(on_group))
        self.run_one(commands.remove_goal(self.workspace.state, on_group.id), "Remove the total limit of $50 on Trip")

    def test_removing_a_goal_that_is_gone_is_refused(self):
        with self.assertRaises(Refused):
            commands.remove_goal(self.state, Id.new(CategoryGoalRecord))
        with self.assertRaises(Refused):
            commands.remove_goal(self.state, Id.new(GroupGoalRecord))


class TestGoalsOnGroups(Refuses):
    """A group has one limit for each unit and one with no unit (a total): the words, the editing and the refusals."""

    def test_the_first_limit_of_a_group_for_a_unit_is_set(self):
        after = self.run_one(commands.set_group_goal(self.state, self.condo.id, Decimal(500), GoalUnit.MONTH),
                             "Set a limit of $500 a month on Condo")
        goal = group_goal_of(after, self.condo.id, GoalUnit.MONTH)
        assert goal is not None
        self.assertEqual((Decimal(500), GoalUnit.MONTH), (goal.amount, goal.per))

    def test_a_total_has_no_unit_and_says_so(self):
        after = self.run_one(commands.set_group_goal(self.state, self.condo.id, Decimal("5000.50")),
                             "Set a total limit of $5,000.50 on Condo")
        total = group_goal_of(after, self.condo.id, None)
        assert total is not None
        self.assertIsNone(total.per)

    def test_setting_the_same_unit_again_edits_the_goal_and_keeps_its_id(self):
        self.workspace.run(commands.set_group_goal(self.state, self.condo.id, Decimal(500), GoalUnit.MONTH))
        first = group_goal_of(self.workspace.state, self.condo.id, GoalUnit.MONTH)
        assert first is not None
        after = self.run_one(commands.set_group_goal(self.workspace.state, self.condo.id, Decimal(650), GoalUnit.MONTH),
                             "Change the limit of Condo to $650 a month")
        again = group_goal_of(after, self.condo.id, GoalUnit.MONTH)
        assert again is not None
        self.assertEqual((first.id, Decimal(650)), (again.id, again.amount))
        self.assertEqual(1, len(after.group_goals))

    def test_changing_a_total_says_total(self):
        self.workspace.run(commands.set_group_goal(self.state, self.condo.id, Decimal(5000)))
        self.run_one(commands.set_group_goal(self.workspace.state, self.condo.id, Decimal(6000)),
                     "Change the total limit of Condo to $6,000")

    def test_another_unit_is_another_goal_beside_the_first(self):
        self.workspace.run(commands.set_group_goal(self.state, self.condo.id, Decimal(500), GoalUnit.MONTH))
        after = self.run_one(commands.set_group_goal(self.workspace.state, self.condo.id, Decimal(6000), GoalUnit.YEAR),
                             "Set a limit of $6,000 a year on Condo")
        self.assertEqual({GoalUnit.MONTH, GoalUnit.YEAR}, {goal.per for goal in after.group_goals.values()})

    def test_an_amount_that_is_not_a_positive_number_is_refused_when_the_command_is_built(self):
        for amount in (Decimal(0), Decimal(-5), Decimal("NaN"), Decimal("Infinity"), Decimal("-Infinity")):
            with self.subTest(amount=amount):
                violation = self.assertRefused(lambda: commands.set_group_goal(self.state, self.condo.id, amount,
                                                                              GoalUnit.MONTH), GoalInvalid)
                self.assertIn("a goal needs a positive amount", violation.render())

    def test_a_group_that_is_gone_is_refused(self):
        with self.assertRaises(Refused):
            commands.set_group_goal(self.state, Id.new(GroupRecord), Decimal(1), GoalUnit.MONTH)

    def test_remove_a_limit_and_a_total_with_their_words(self):
        self.workspace.run(commands.set_group_goal(self.state, self.condo.id, Decimal(500), GoalUnit.MONTH))
        self.workspace.run(commands.set_group_goal(self.workspace.state, self.condo.id, Decimal(9000)))
        monthly = group_goal_of(self.workspace.state, self.condo.id, GoalUnit.MONTH)
        total = group_goal_of(self.workspace.state, self.condo.id, None)
        assert monthly is not None and total is not None
        after = self.run_one(commands.remove_goal(self.workspace.state, monthly.id),
                             "Remove the limit of $500 a month on Condo")
        self.assertEqual({total.id}, set(after.group_goals))
        self.run_one(commands.remove_goal(self.workspace.state, total.id), "Remove the total limit of $9,000 on Condo")

    def test_the_history_counts_a_goal_of_either_type_as_one_noun(self):
        self.workspace.run(commands.set_group_goal(self.state, self.condo.id, Decimal(500), GoalUnit.MONTH))
        self.workspace.run(commands.set_category_goal(self.workspace.state, self.rent.id, Decimal(900), GoalUnit.MONTH))
        self.assertEqual(["+1 goal", "+1 goal"], [entry.summary for entry in self.workspace.history().entries[-2:]])


class TestAuditFixes(Refuses):
    def test_remove_duplicate_lines(self):
        after = self.run_one(commands.remove_duplicate_lines([self.t2.id, self.t3.id], "Chequing (Ana)"),
                             "Remove 2 duplicate line(s) from Chequing (Ana)")
        self.assertEqual({self.t1.id, self.t4.id}, set(after.transactions))

    def test_remove_repeated_lines(self):
        after = self.run_one(commands.remove_repeated_lines([self.t3.id], "Chequing (Ana)"),
                             "Remove 1 repeated line(s) from Chequing (Ana)")
        self.assertNotIn(self.t3.id, after.transactions)


class TestPlansComputedElsewhere(Refuses):
    def test_apply_an_import_carries_its_report_and_label(self):
        from budgie.interchange import Batch, plan_batch
        from budgie.interchange.subjects.categories import CategoryItem, CategorySubject
        items = (CategoryItem(("Savings",)), CategoryItem(("Savings", "Rainy day")))
        resolution = plan_batch(CategorySubject(), self.state, Batch(items)).verdict()
        command = commands.apply_import(resolution, "cats.json")
        self.assertIs(resolution.report, command.report)
        self.assertIs(resolution.report, self.workspace.preview(command).report)
        after = self.run_one(command, "Import cats.json")
        self.assertEqual({"Savings", "Rainy day"}, {c.name for c in after.categories.values()} - {c.name for c in self.state.categories.values()})

    def test_an_import_without_a_file_name_keeps_the_label_of_its_plan(self):
        from budgie.interchange import Batch, plan_batch
        from budgie.interchange.subjects.categories import CategoryItem, CategorySubject
        resolution = plan_batch(CategorySubject(), self.state, Batch((CategoryItem(("Savings",)),))).verdict()
        self.assertEqual(resolution.label, commands.apply_import(resolution).label)
        self.assertEqual("Import cats.json", commands.apply_import(resolution, "cats.json").label)

    def test_an_import_planned_for_another_ledger_is_refused_as_stale(self):
        from budgie.interchange import Batch, StalePlanError, plan_batch
        from budgie.interchange.subjects.categories import CategoryItem, CategorySubject
        resolution = plan_batch(CategorySubject(), self.state, Batch((CategoryItem(("Savings",)),))).verdict()
        self.workspace.run(commands.add_person("Cy", "#000000"))
        with self.assertRaises(StalePlanError) as caught:
            self.workspace.run(commands.apply_import(resolution))
        self.assertIsInstance(caught.exception, Refused)

    def test_sync_categories(self):
        import json
        from budgie.interchange.category_sync import plan_sync
        from budgie.project import specs
        source = self.folder / "cats.json"
        tree = {"Expense": {"subs": {"Food": {"description": "Eating", "rules": [
            {"spec": specs.to_data(KeywordSpec("metro"))}]}}}}
        source.write_text(json.dumps(tree), encoding="utf-8")
        sync = plan_sync(self.state, source)
        self.assertFalse(sync.is_empty)
        self.assertEqual("Import categories", commands.sync_categories(sync, False).label)
        after = self.run_one(commands.sync_categories(sync, True), "Update categories")
        self.assertEqual("Eating", after.categories[self.food.id].description)
        self.assertIn(KeywordSpec("metro"), {r.spec for r in after.rules.values()})

    def test_apply_a_categorization_run(self):
        from budgie.matching.categorizer import categorize
        self.workspace.run(commands.add_rule(self.state, self.rent.id, RuleBody(KeywordSpec("MYSTERY"))))
        run = categorize(self.workspace.state)
        command = commands.apply_categorization(run)             # the run's own label ("Categorize N transactions") is not used
        self.assertIs(run.report, command.report)
        after = self.run_one(command, "Auto-categorize")
        self.assertEqual(self.rent.id, after.categorizations[self.t3.id].target_id)
        self.assertEqual(self.groceries.id, after.categorizations[self.t2.id].target_id, "a manual one is never replaced")

    def test_a_run_for_another_ledger_is_refused_as_stale(self):
        from budgie.matching.categorizer import categorize
        run = categorize(self.state)
        self.workspace.run(commands.add_person("Cy", "#000000"))
        with self.assertRaises(Refused):
            self.workspace.run(commands.apply_categorization(run))

    def test_a_preview_that_went_stale_is_refused_at_commit(self):
        preview = self.workspace.preview(commands.add_person("Cy", "#000000"))
        self.workspace.run(commands.add_person("Di", "#000000"))
        with self.assertRaises(StaleStateError):
            self.workspace.commit(preview)
