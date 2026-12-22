"""Unique names (an account's for one owner, a category's below one parent) on the paths that write a ledger from a file or
from a part of another ledger: the category import, the category sync and the project export.

A path that differs from a stored one, or from another row of its file, only by case or by the spaces around a name is the
same category: it never makes a second record and never makes a commit fail.
"""
import json
import tempfile
from pathlib import Path
from unittest import TestCase
from uuid import uuid4

from budgie.analysis.scope import InAccounts, Scope
from budgie.interchange import Batch, plan_batch
from budgie.interchange.category_sync import plan_sync
from budgie.interchange.exporter import ExportSelection, export_project, extract
from budgie.interchange.formats.json_format import JsonCategoryFormat
from budgie.interchange.subjects.categories import CategoryItem, CategorySubject, merge_repeats, path_key
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord
from budgie.ledger.records.person import PersonRecord
from budgie.ledger.records.rules import KeywordSpec, RegexSpec
from budgie.ledger.state import LedgerState
from budgie.project import ProjectFile

from tests.interchange.test_interchange_categories import SMALL, import_items, item, paths_in, rules_json


def names_of(state: LedgerState) -> list[str]:
    """Every category as ``"Expense > Food"``, sorted."""
    return sorted(" > ".join(path) for path in paths_in(state))


def plan_of(state: LedgerState, *items: CategoryItem):
    return plan_batch(CategorySubject(), state, Batch(tuple(items)))


class TestPathKey(TestCase):
    def test_a_key_ignores_case_and_the_spaces_around_each_name(self):
        self.assertEqual(path_key(("Expense", " FOOD ")), path_key(("Expense", "food")))
        self.assertNotEqual(path_key(("Expense", "Food")), path_key(("Expense", "Foo d")))

    def test_it_folds_case_as_the_ledger_does(self):
        self.assertEqual(path_key(("Expense", "Straße")), path_key(("Expense", "STRASSE")))

    def test_repeats_fold_into_the_first_spelling_in_the_first_place(self):
        merged = merge_repeats([
            item(("Expense", "Food"), "", ("a",)), item(("Expense", "Fun")),
            item(("Expense", " FOOD"), "text", ("b",)), item(("Expense", "food"), "later", ("c",)),
        ])
        self.assertEqual([("Expense", "Food"), ("Expense", "Fun")], [i.path for i in merged])
        self.assertEqual("text", merged[0].description)                 # the first description there is
        self.assertEqual([KeywordSpec(k) for k in "abc"], [r.spec for r in merged[0].rules])


class TestImportingCategories(TestCase):
    def setUp(self) -> None:
        self.state = import_items(LedgerState(), SMALL)

    def apply(self, *items: CategoryItem) -> tuple[LedgerState, object]:
        plan = plan_of(self.state, *items)
        return plan.verdict()(self.state), plan

    def test_a_path_that_differs_only_by_case_or_spaces_is_the_stored_category_and_is_not_imported(self):
        for path in (("expense", "food"), ("Expense", " FOOD "), (" EXPENSE", "Food", "GROCERIES"), ("Expense", "Food ", "groceries")):
            with self.subTest(path=path):
                state, plan = self.apply(item(path))
                self.assertIs(self.state.categories, state.categories)
                self.assertEqual(1, len(plan.known))
                self.assertEqual((), plan.fresh)

    def test_the_children_of_a_loosely_spelt_parent_go_below_the_stored_parent(self):
        state, plan = self.apply(item(("Expense", "FOOD", "Coffee")))
        food = next(c for c in self.state.categories.values() if c.name == "Food")
        coffee = next(c for c in state.categories.values() if c.name == "Coffee")
        self.assertEqual(food.id, coffee.parent_id)
        self.assertEqual(len(self.state.categories) + 1, len(state.categories))

    def test_a_row_of_the_same_file_that_differs_by_case_is_a_reported_repeat_not_a_second_category(self):
        state, plan = self.apply(item(("Expense", "Rent")), item(("Expense", "rent ")), item(("expense", "RENT", "Flat")))
        self.assertEqual(["Expense", "Expense > Food", "Expense > Food > Groceries", "Expense > Rent",
                          "Expense > Rent > Flat", "Income"], names_of(state))
        self.assertEqual(1, len(plan.problems))        # the second row; the third is a node below the first one
        self.assertIn("more than once", plan.problems[0].message)
        self.assertEqual("Expense > rent ", plan.problems[0].value)           # said as the file wrote it, not folded
        rent = next(c for c in state.categories.values() if c.name == "Rent")
        flat = next(c for c in state.categories.values() if c.name == "Flat")
        self.assertEqual(rent.id, flat.parent_id)

    def test_non_ascii_names_meet_by_case_folding(self):
        state, plan = self.apply(item(("Expense", "Straße")), item(("Expense", "STRASSE")))
        self.assertEqual(1, len(plan.problems))
        state = state.with_categories([])
        again, plan = (state, plan_of(state, item(("Expense", "strasse"))))
        self.assertEqual(1, len(plan.known))
        self.assertEqual(0, len(plan.fresh))

    def test_the_same_name_below_other_parents_imports_fine(self):
        state, plan = self.apply(item(("Expense", "Fun")), item(("Expense", "Fun", "Groceries")), item(("Income", "Food")))
        self.assertEqual((), plan.problems)
        self.assertEqual(len(self.state.categories) + 3, len(state.categories))

    def test_an_import_never_fails_whatever_the_spelling(self):
        # The same file spelt every way, over and over: the second import adds nothing and raises nothing.
        loose = [item(("EXPENSE", "FOOD", "GROCERIES")), item(("expense", "food", "groceries")), item(("Expense", "Fun"))]
        once, _ = self.apply(*loose)
        again = plan_of(once, *loose).verdict()(once)
        self.assertIs(once.categories, again.categories)
        self.assertEqual(len(self.state.categories) + 1, len(once.categories))

    def test_a_json_file_with_two_keys_of_one_name_in_two_cases(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "tree.json"
            path.write_text(json.dumps({"Expense": {"subs": {"Rent": {}, "RENT": {"subs": {"Flat": {}}}}}, "expense": {}}))
            plan = plan_batch(CategorySubject(), self.state, JsonCategoryFormat().read(path))
        state = plan.verdict()(self.state)
        self.assertEqual(2, len(plan.problems))        # the second "Rent" and the second "Expense", and no more
        self.assertEqual(["Expense", "Expense > Food", "Expense > Food > Groceries", "Expense > Rent",
                          "Expense > Rent > Flat", "Income"], names_of(state))


class TestSyncingCategories(TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.state = import_items(LedgerState(), SMALL)

    def write(self, tree: dict) -> Path:
        path = Path(self.directory.name) / "categories.json"
        path.write_text(json.dumps(tree), encoding="utf-8")
        return path

    def test_a_node_spelt_otherwise_updates_the_stored_category_and_adds_none(self):
        tree = {"EXPENSE": {"subs": {" food": {"description": "Eating out", "subs": {
            "GROCERIES": {"rules": rules_json(regex=("IGA",))}}}}}}
        sync = plan_sync(self.state, self.write(tree))
        after = sync(self.state)
        self.assertEqual((), sync.new)
        self.assertEqual(names_of(self.state), names_of(after))
        self.assertEqual(2, len(sync.diffs))
        food = next(c for c in after.categories.values() if c.name == "Food")
        self.assertEqual("Eating out", food.description)
        self.assertIn(RegexSpec("IGA"), {r.spec for r in after.rules.values()})

    def test_a_new_child_of_a_loosely_spelt_parent_goes_below_the_stored_parent(self):
        sync = plan_sync(self.state, self.write({"expense": {"subs": {"FOOD": {"subs": {"Coffee": {}}}}}}))
        after = sync(self.state)
        coffee = next(c for c in after.categories.values() if c.name == "Coffee")
        self.assertEqual("Food", after.categories[coffee.parent_id].name)
        self.assertEqual(1, len(sync.new))

    def test_two_nodes_of_the_file_for_one_new_category_are_one_category_with_both_rules(self):
        tree = {"Expense": {"subs": {"Rent": {"rules": rules_json(keys=("flat",))},
                                     "RENT ": {"description": "Home", "rules": rules_json(keys=("lease",))}}}}
        sync = plan_sync(self.state, self.write(tree))
        after = sync(self.state)
        rents = [c for c in after.categories.values() if c.name.strip().lower() == "rent"]
        self.assertEqual(1, len(rents))
        self.assertEqual("Rent", rents[0].name)
        self.assertEqual("Home", rents[0].description)
        specs = {r.spec for r in after.rules.values() if r.category_id == rents[0].id}
        self.assertEqual({KeywordSpec("flat"), KeywordSpec("lease")}, specs)
        self.assertEqual(1, len(sync.problems))     # the fold is told; no description was lost by it
        self.assertNotIn("was not used", str(sync.problems[0]))

    def test_two_nodes_of_the_file_for_one_stored_category_change_it_once(self):
        tree = {"Expense": {"subs": {"Food": {"description": "One", "subs": {}}, "FOOD": {"description": "Two"}}}}
        sync = plan_sync(self.state, self.write(tree))
        after = sync(self.state)                    # used to write one record twice, which the kernel refuses
        food = next(c for c in after.categories.values() if c.name == "Food")
        self.assertEqual("One", food.description)
        self.assertEqual(1, sync.descriptions_changed)
        (problem,) = sync.problems                  # the text that is not used is said, not dropped in silence
        self.assertIn("'Expense > Food'", str(problem))
        self.assertIn("'Two' was not used", str(problem))

    def test_a_sync_with_every_spelling_of_the_stored_names_changes_nothing(self):
        tree = {"EXPENSE": {"subs": {"FOOD": {"description": "Eating", "subs": {"groceries": {
            "description": "Supermarkets", "rules": rules_json(("GROCER",), ("grocery",))}}}}}, "income": {}}
        sync = plan_sync(self.state, self.write(tree))
        self.assertTrue(sync.is_empty)
        self.assertEqual((), sync.problems)         # another spelling of a stored name is no repeat


class TestExportingNames(TestCase):
    """A part of a ledger that holds the same name under other owners and parents is a ledger the kernel accepts."""

    def setUp(self) -> None:
        self.ann, self.bob = PersonRecord(uuid4(), "Ann", "#111111"), PersonRecord(uuid4(), "Bob", "#222222")
        self.ann_bank = AccountRecord(uuid4(), "Bank", AccountType.CHECKING, owner_id=self.ann.id)
        self.bob_bank = AccountRecord(uuid4(), "bank ", AccountType.CHECKING, owner_id=self.bob.id)
        self.shared = AccountRecord(uuid4(), "BANK", AccountType.CHECKING)
        self.expense, self.income = (CategoryRecord(uuid4(), name, CategoryLevel.One) for name in ("Expense", "Income"))
        self.fun_e = CategoryRecord(uuid4(), "Fun", CategoryLevel.Two, self.expense.id)
        self.fun_i = CategoryRecord(uuid4(), "fun", CategoryLevel.Two, self.income.id)
        self.state = (LedgerState().with_persons([self.ann, self.bob])
                      .with_accounts([self.ann_bank, self.bob_bank, self.shared])
                      .with_categories([self.expense, self.income, self.fun_e, self.fun_i]))

    def test_the_whole_ledger_and_every_part_of_it_exports_and_opens_again(self):
        with tempfile.TemporaryDirectory() as directory:
            for number, scope in enumerate((Scope(), Scope((InAccounts(frozenset({self.ann_bank.id, self.shared.id})),)))):
                with self.subTest(scope=number):
                    target = Path(directory) / f"part{number}.budgie"
                    export_project(self.state, ExportSelection(scope=scope), target)
                    _, opened = ProjectFile.open(target)
                    wanted = extract(self.state, ExportSelection(scope=scope)).state
                    self.assertEqual(sorted(a.id for a in wanted.accounts.values()), sorted(a.id for a in opened.accounts.values()))
                    self.assertEqual(4, len(opened.categories))

    def test_an_export_keeps_the_names_as_they_are(self):
        part = extract(self.state, ExportSelection(scope=Scope((InAccounts(frozenset({self.bob_bank.id})),)))).state
        self.assertEqual(["bank "], [a.name for a in part.accounts.values()])
        self.assertEqual({"Fun", "fun"}, {c.name for c in part.categories.values() if c.level == CategoryLevel.Two})
