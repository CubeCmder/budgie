"""``queries``: names that are free, and what a delete takes with it."""
from __future__ import annotations

from budgie.app import commands, queries
from budgie.app.queries import DeleteImpact
from budgie.app.violations import RecordKind
from budgie.ledger.ids import Id
from budgie.ledger.records.account import AccountRecord
from budgie.ledger.records.categories import CategoryRecord
from tests.app.support import Household


class TestNamesAreFree(Household):
    def test_an_account_name_is_taken_for_its_owner_only(self):
        s = self.state
        self.assertFalse(queries.account_name_free(s, " chequing", self.ana.id))
        self.assertFalse(queries.account_name_free(s, "JOINT", None))
        self.assertTrue(queries.account_name_free(s, "Joint", self.ana.id))
        self.assertTrue(queries.account_name_free(s, "Cash", self.ana.id))
        self.assertTrue(queries.account_name_free(s, "Chequing", self.ana.id, keep=self.chequing.id))
        self.assertTrue(queries.account_name_free(s, "chequing", self.ana.id, keep=self.chequing.id))

    def test_a_category_name_is_taken_below_its_parent_only(self):
        s = self.state
        self.assertFalse(queries.category_name_free(s, self.expense.id, " FOOD "))
        self.assertTrue(queries.category_name_free(s, self.income.id, "Food"))
        self.assertTrue(queries.category_name_free(s, self.expense.id, "Food", keep=self.food.id))
        self.assertFalse(queries.category_name_free(s, self.food.id, "groceries"))

    def test_a_root_name_is_taken_among_the_roots(self):
        self.assertFalse(queries.category_name_free(self.state, None, "expense"))
        self.assertTrue(queries.category_name_free(self.state, None, "Savings"))

    def test_the_answer_agrees_with_what_the_commands_refuse(self):
        from budgie.utils.errors import Refused
        for parent, name in ((self.expense.id, "food"), (self.food.id, "Coffee"), (self.food.id, "GROCERIES")):
            with self.subTest(name):
                free = queries.category_name_free(self.state, parent, name)
                refused = False
                try:
                    self.workspace.preview(commands.add_subcategory(parent, name))
                except Refused:
                    refused = True
                self.assertNotEqual(free, refused)

    def test_a_group_name_is_taken_without_case_and_spaces(self):
        s = self.state
        self.assertEqual(self.trip, queries.group_named(s, " trip "))
        self.assertIsNone(queries.group_named(s, "Trip", keep=self.trip.id))
        self.assertIsNone(queries.group_named(s, "Holiday"))

    def test_a_person_name_is_taken_without_case_and_spaces(self):
        s = self.state
        self.assertIsNotNone(queries.person_named(s, "BEN"))
        self.assertIsNone(queries.person_named(s, "Ben", keep=self.ben.id))
        self.assertIsNone(queries.person_named(s, "Cy"))


class TestWhatADeleteTakes(Household):
    def test_an_account_takes_its_transactions_and_what_hangs_on_them(self):
        impact = queries.delete_impact(self.state, [self.chequing.id])
        self.assertEqual({RecordKind.ACCOUNT: 1, RecordKind.TRANSACTION: 3, RecordKind.CATEGORIZATION: 2,
                          RecordKind.MEMBERSHIP: 1}, impact.removed)
        self.assertEqual({}, impact.unlinked)

    def test_a_category_takes_its_subtree_goals_and_categorizations_and_unlinks_its_rules(self):
        impact = queries.delete_impact(self.state, [self.food.id])
        self.assertEqual({RecordKind.CATEGORY: 2, RecordKind.CATEGORIZATION: 2, RecordKind.GOAL: 1}, impact.removed)
        self.assertEqual({RecordKind.RULE: 1}, impact.unlinked)

    def test_a_rule_unlinks_the_categorizations_it_made(self):
        impact = queries.delete_impact(self.state, [self.rule.id])
        self.assertEqual(DeleteImpact({RecordKind.RULE: 1}, {RecordKind.CATEGORIZATION: 1}), impact)

    def test_it_is_what_the_commands_preview_says(self):
        for record, command in ((self.food, commands.delete_category(self.state, self.food.id)),
                                (self.chequing, commands.delete_account(self.state, self.chequing.id))):
            with self.subTest(record.name):
                self.assertEqual(queries.delete_impact(self.state, [record.id]),
                                 queries.impact_of(self.workspace.preview(command).diff))

    def test_nothing_is_deleted_by_asking(self):
        before = self.workspace.state
        queries.delete_impact(before, [self.chequing.id])
        self.assertIs(before, self.workspace.state)

    def test_ids_that_are_not_there_take_nothing(self):
        self.assertEqual(DeleteImpact({}, {}), queries.delete_impact(self.state, [Id.new(AccountRecord), Id.new(CategoryRecord)]))
