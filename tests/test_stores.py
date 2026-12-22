"""Every store of the ledger is in every place that lists the stores, and the unit enums agree.

Adding a store touches a few files (see the diary, F-087's neighbours): the schema (one registration, which gives the state
its store, its index and its diff), the history, the project tables and the exporter. A store missing from one of them fails quietly (a change is not saved, not described, not
exported). These tests turn that into a failure. The units of time are the same kind of check: ``GoalUnit`` lives in
``ledger``, which cannot import ``Period`` from ``analysis``, so only a test can hold them together.
"""
import dataclasses
from unittest import TestCase

from budgie.analysis.aggregate import Period
from budgie.interchange.exporter import ExportCounts
from budgie.ledger.diff import StateDiff
from budgie.ledger.schema import BUDGIE
from budgie.ledger.records.goals import GoalUnit
from budgie.ledger.state import LedgerState
from budgie.project.tables import TABLES
from budgie.session.history import _NOUNS


def store_names() -> set[str]:
    """The names of the Maps that make up a ledger state."""
    return {name for name in LedgerState.__annotations__ if not name.startswith("_")}


class TestEveryStoreIsListed(TestCase):
    def test_the_state_has_stores_to_check(self):
        self.assertGreaterEqual(len(store_names()), 9)
        self.assertIn("goals", store_names())

    def test_the_diff_has_one_part_for_each_store(self):
        self.assertEqual({f.name for f in dataclasses.fields(StateDiff)}, store_names())
        self.assertEqual(set(StateDiff()._parts()), store_names())

    def test_the_history_has_words_for_each_store(self):
        self.assertEqual(set(_NOUNS), store_names())

    def test_the_project_file_has_one_table_for_each_store(self):
        self.assertEqual(sorted(t.store for t in TABLES), sorted(store_names()))

    def test_an_export_counts_each_store(self):
        self.assertEqual({f.name for f in dataclasses.fields(ExportCounts)}, store_names())

    def test_the_schema_registers_one_node_type_for_each_store(self):
        # the kernel keeps the records, the index and the diff of every registered type, so a store the schema lacks has none
        self.assertEqual(len(BUDGIE.types), len(store_names()))
        self.assertEqual({"persons", "accounts", "transactions", "categories", "categorizations", "rules", "groups",
                          "memberships", "goals"}, store_names())


class TestTheUnitsOfTimeAgree(TestCase):
    def test_every_unit_of_a_goal_is_a_period_of_the_same_name(self):
        for unit in GoalUnit:
            self.assertEqual(Period(unit.value).name, unit.name)
