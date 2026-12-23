"""A preview's diff comes from what the commit recorded, equals the structural comparison, and shares its facts."""
import dataclasses
from datetime import datetime, timezone
from decimal import Decimal
from unittest import TestCase

from budgie.graph import diff as graph_diff
from budgie.ledger.ids import Id
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord
from budgie.ledger.records.categorization import Categorization
from budgie.ledger.records.person import PersonRecord
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.state import LedgerState
from budgie.session.session import Session


class TestPreviewDiff(TestCase):
    def setUp(self) -> None:
        pat = PersonRecord(Id.new(PersonRecord), "Pat", "#123456")
        self.account = AccountRecord(Id.new(AccountRecord), "Main", AccountType.CHECKING, owner_id=pat.id)
        when = datetime(2026, 1, 5, tzinfo=timezone.utc)
        self.rows = [TransactionRecord(Id.new(TransactionRecord), self.account.id, when, Decimal(-n), f"row {n}") for n in range(5)]
        self.expense = CategoryRecord(Id.new(CategoryRecord), "Expense", CategoryLevel.One)
        self.state = LedgerState().with_(pat, self.account, *self.rows, self.expense,
                                         Categorization(self.expense.id).for_transaction(self.rows[0].id))

    def test_the_diff_of_a_preview_is_the_structural_one(self):
        session = Session(self.state)
        edited = dataclasses.replace(self.rows[1], notes="n")
        for change in (lambda s: s.with_(edited), lambda s: s.without(self.rows[0].id),
                       lambda s: s.without(self.account.id), lambda s: s.with_()):
            preview = session.preview(change)
            structural = graph_diff(self.state.graph, preview.after.graph)
            self.assertEqual(len(structural), sum(
                len(getattr(preview.diff, name).added) + len(getattr(preview.diff, name).removed)
                + len(getattr(preview.diff, name).changed) for name in
                ("persons", "accounts", "transactions", "categories", "categorizations", "rules", "groups",
                 "memberships", "goals")))
            self.assertEqual(not structural, preview.is_noop)

    def test_the_changed_pairs_are_old_and_new(self):
        edited = dataclasses.replace(self.rows[1], notes="n")
        preview = Session(self.state).preview(lambda s: s.with_(edited))
        self.assertEqual({self.rows[1].id: (self.rows[1], edited)}, dict(preview.diff.transactions.changed))
        self.assertEqual("transactions ~1", preview.diff.summary())

    def test_a_categorization_is_keyed_by_its_transaction(self):
        preview = Session(self.state).preview(lambda s: s.without(*s.categorizations.ids_of([self.rows[0].id])))
        self.assertEqual({self.rows[0].id}, set(preview.diff.categorizations.removed))

    def test_the_diff_shares_the_commits_own_records(self):
        preview = Session(self.state).preview(lambda s: s.with_(dataclasses.replace(self.rows[1], notes="n")))
        recorded = preview.after.graph._made[1].of(TransactionRecord)
        self.assertIs(recorded.changed, preview.diff.transactions.changed._changed)
        gone = Session(self.state).preview(lambda s: s.without(self.rows[0].id))
        self.assertIs(gone.after.graph._made[1].of(TransactionRecord).removed, gone.diff.transactions.removed)
