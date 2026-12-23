"""Updating existing categories from a category file (``budgie.interchange.category_sync``)."""
import dataclasses
import json
import tempfile
from pathlib import Path
from unittest import TestCase

from budgie.interchange import StalePlanError
from budgie.interchange.category_sync import plan_sync
from budgie.interchange.subjects.categories import CategorySubject
from budgie.ledger.records.rules import KeywordSpec, RegexSpec
from budgie.session.session import Session
from budgie.ledger.state import LedgerState

from tests.ledger.test_write_methods import made_in_one_commit
from tests.interchange.test_interchange_categories import SMALL, import_items, item, rules_json


class SyncCase(TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.state = import_items(LedgerState(), SMALL)

    def write(self, tree: dict) -> Path:
        path = Path(self.directory.name) / "categories.json"
        path.write_text(json.dumps(tree), encoding="utf-8")
        return path

    @staticmethod
    def groceries(regex=("GROCER",), keys=("grocery",), description="Supermarkets", extra=None) -> dict:
        """The SMALL tree, with the Groceries node set as given and ``extra`` nodes added beside it."""
        food_subs = {"Groceries": {"description": description, "rules": rules_json(regex, keys)}}
        food_subs.update(extra or {})
        return {"Expense": {"subs": {"Food": {"description": "Eating", "subs": food_subs}}}, "Income": {}}

    def specs_of(self, state: LedgerState, path: tuple[str, ...]) -> set:
        entry = next(e for _, e in CategorySubject().existing(state) if e.path == path)
        return {rule.spec for rule in entry.rules}

    def rule_for(self, state: LedgerState, spec) -> object:
        return next(r for r in state.rules.values() if r.spec == spec)


GROCERIES = ("Expense", "Food", "Groceries")


class TestUpdateExisting(SyncCase):
    def test_a_file_that_agrees_changes_nothing(self):
        sync = plan_sync(self.state, self.write(self.groceries()))
        self.assertTrue(sync.is_empty)
        self.assertIs(self.state, sync(self.state))
        self.assertEqual(4, sync.unchanged)

    def test_rules_the_file_has_and_the_category_lacks_are_added(self):
        sync = plan_sync(self.state, self.write(self.groceries(regex=("GROCER", "IGA"), keys=("grocery", "supermarket"))))
        after = sync(self.state)
        self.assertEqual({RegexSpec("GROCER"), RegexSpec("IGA"), KeywordSpec("grocery"), KeywordSpec("supermarket")},
                         self.specs_of(after, GROCERIES))
        self.assertEqual(2, sync.rules_added)

    def test_existing_rules_keep_their_ids_and_settings(self):
        original = self.rule_for(self.state, RegexSpec("GROCER"))
        tuned = dataclasses.replace(original, priority=7, enabled=False)
        self.state = self.state.with_(tuned)
        after = plan_sync(self.state, self.write(self.groceries(regex=("GROCER", "IGA")))).__call__(self.state)
        kept = after.rules[original.id]
        self.assertEqual((7, False), (kept.priority, kept.enabled))    # same spec: still the same rule, left as tuned
        self.assertEqual(1, sum(1 for r in after.rules.values() if r.spec == RegexSpec("GROCER")))

    def test_extra_rules_stay_unless_removal_is_asked_for(self):
        path = self.write(self.groceries(regex=(), keys=("grocery",)))
        self.assertEqual({RegexSpec("GROCER"), KeywordSpec("grocery")},
                         self.specs_of(plan_sync(self.state, path)(self.state), GROCERIES))

    def test_removal_takes_out_the_rules_the_file_lacks(self):
        path = self.write(self.groceries(regex=(), keys=("grocery",)))
        sync = plan_sync(self.state, path, remove_missing=True)
        after = sync(self.state)
        self.assertEqual({KeywordSpec("grocery")}, self.specs_of(after, GROCERIES))
        self.assertEqual(1, sync.rules_removed)

    def test_removal_is_ignored_when_updating_is_off(self):
        sync = plan_sync(self.state, self.write(self.groceries(regex=())), update_existing=False, remove_missing=True)
        self.assertTrue(sync.is_empty)

    def test_a_changed_description_is_taken_over(self):
        sync = plan_sync(self.state, self.write(self.groceries(description="Food shops")))
        after = sync(self.state)
        record = next(e.record for _, e in CategorySubject().existing(after) if e.path == GROCERIES)
        self.assertEqual("Food shops", record.description)
        self.assertEqual(1, sync.descriptions_changed)

    def test_a_missing_description_does_not_blank_the_stored_one(self):
        sync = plan_sync(self.state, self.write(self.groceries(description="")))
        self.assertTrue(sync.is_empty)

    def test_a_rule_written_twice_in_the_file_is_added_once(self):
        sync = plan_sync(self.state, self.write(self.groceries(regex=("GROCER", "IGA", "IGA"))))
        self.assertEqual(1, sync.rules_added)

    def test_categories_missing_from_the_file_are_never_deleted(self):
        after = plan_sync(self.state, self.write({"Income": {}}), remove_missing=True)(self.state)
        self.assertEqual(4, len(after.categories))
        self.assertEqual(self.specs_of(self.state, GROCERIES), self.specs_of(after, GROCERIES))


class TestOneCommit(SyncCase):
    def test_new_categories_descriptions_added_rules_and_removed_rules_are_one_step(self):
        extra = {"Restaurants": {"description": "Eating out", "rules": rules_json(["CAFE"], [])}}
        tree = self.groceries(regex=("IGA",), keys=("grocery",), description="Food shops", extra=extra)
        sync = plan_sync(self.state, self.write(tree), remove_missing=True)
        self.assertEqual((1, 1, 1), (sync.rules_added, sync.rules_removed, sync.descriptions_changed))
        after = sync(self.state)
        self.assertTrue(made_in_one_commit(self.state, after))
        self.assertEqual({RegexSpec("IGA"), KeywordSpec("grocery")}, self.specs_of(after, GROCERIES))
        self.assertEqual({RegexSpec("CAFE")}, self.specs_of(after, ("Expense", "Food", "Restaurants")))
        self.assertEqual(1, len(Session(self.state).apply(sync, "sync").diff.categories.added))


class TestNewCategories(SyncCase):
    def test_new_categories_come_with_their_rules(self):
        extra = {"Restaurants": {"description": "Eating out", "rules": rules_json(["CAFE"], ["restaurant"])}}
        sync = plan_sync(self.state, self.write(self.groceries(extra=extra)))
        after = sync(self.state)
        self.assertEqual(5, len(after.categories))
        self.assertEqual({RegexSpec("CAFE"), KeywordSpec("restaurant")}, self.specs_of(after, ("Expense", "Food", "Restaurants")))
        self.assertEqual(1, len(sync.new))

    def test_with_updating_off_only_new_categories_are_added(self):
        extra = {"Restaurants": {"rules": rules_json(["CAFE"])}}
        sync = plan_sync(self.state, self.write(self.groceries(regex=("GROCER", "IGA"), extra=extra)), update_existing=False)
        after = sync(self.state)
        self.assertEqual(5, len(after.categories))
        self.assertNotIn(RegexSpec("IGA"), self.specs_of(after, GROCERIES))

    def test_a_new_category_under_a_new_parent(self):
        tree = {"Expense": {"subs": {"Travel": {"subs": {"Hotels": {"rules": rules_json(["HOTEL"])}}}}}}
        after = plan_sync(self.state, self.write(tree))(self.state)
        self.assertEqual({RegexSpec("HOTEL")}, self.specs_of(after, ("Expense", "Travel", "Hotels")))


class TestAsAChange(SyncCase):
    def tree(self) -> dict:
        return self.groceries(regex=("GROCER", "IGA"), description="Food shops")

    def test_it_previews_and_commits_to_the_same_state(self):
        session = Session(self.state)
        sync = plan_sync(session.state, self.write(self.tree()))
        preview = session.preview(sync, "Update categories")
        committed = session.apply(sync, "Update categories")
        self.assertEqual(set(preview.after.rules), set(committed.after.rules))   # ids are fixed at planning time

    def test_it_is_undone_in_one_step(self):
        session = Session(self.state)
        session.apply(plan_sync(session.state, self.write(self.tree())), "Update categories")
        session.undo()
        self.assertIs(self.state, session.state)

    def test_a_plan_is_refused_for_another_state(self):
        sync = plan_sync(self.state, self.write(self.tree()))
        with self.assertRaises(StalePlanError):
            sync(import_items(self.state, [item(("Savings",))]))

    def test_a_plan_is_valid_again_after_the_undo_of_its_own_commit(self):
        session = Session(self.state)
        sync = plan_sync(session.state, self.write(self.tree()))
        session.apply(sync, "Update categories")
        session.undo()
        self.assertIsNot(self.state, sync(self.state))        # applies again without complaint


class TestSummary(SyncCase):
    def test_the_summary_counts_what_would_happen(self):
        extra = {"Restaurants": {"rules": rules_json(["CAFE"])}}
        sync = plan_sync(self.state, self.write(self.groceries(regex=("GROCER", "IGA", "SAQ"), description="Food shops", extra=extra)))
        text = sync.summary()
        self.assertIn("1 new category", text)
        self.assertIn("1 updated (2 rules added, 1 description)", text)

    def test_nothing_to_change_says_so(self):
        self.assertEqual("4 unchanged", plan_sync(self.state, self.write(self.groceries())).summary())

    def test_details_name_each_updated_category(self):
        sync = plan_sync(self.state, self.write(self.groceries(regex=("GROCER", "IGA"))))
        self.assertEqual(["Expense > Food > Groceries: +1 rule"], sync.details())
