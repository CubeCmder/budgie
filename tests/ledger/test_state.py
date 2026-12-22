"""Behaviour of ``LedgerState``: integrity checks on write, cascades on delete, identity when nothing changes."""
from datetime import datetime, timezone
from decimal import Decimal
from unittest import TestCase
from uuid import uuid4

from budgie.ledger.records.categorization import Categorization, CategorizationSource
from budgie.ledger.diff import diff
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord
from budgie.ledger.records.person import PersonRecord
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.state import LedgerState


def person(name: str = "Pat") -> PersonRecord:
    return PersonRecord(uuid4(), name, "#000000")


def account(owner=None, name: str = "Main") -> AccountRecord:
    return AccountRecord(uuid4(), name, AccountType.CHECKING, owner_id=owner)


def txn(acct: AccountRecord, description: str = "X") -> TransactionRecord:
    return TransactionRecord(uuid4(), acct.id, datetime(2025, 3, 1, tzinfo=timezone.utc), Decimal("-1"), description)


def category(name: str, parent: CategoryRecord | None = None) -> CategoryRecord:
    level = CategoryLevel.One if parent is None else CategoryLevel(parent.level + 1)
    return CategoryRecord(uuid4(), name, level, parent.id if parent else None)


class World:
    """A small ledger: two persons, three accounts (one shared), transactions, a category tree, categorizations."""

    def __init__(self) -> None:
        self.pat, self.sam = person("Pat"), person("Sam")
        self.pat_acct, self.sam_acct, self.shared = account(self.pat.id, "Pat"), account(self.sam.id, "Sam"), account(None, "Shared")
        self.t1, self.t2, self.t3, self.t4 = (txn(self.pat_acct, "1"), txn(self.pat_acct, "2"), txn(self.sam_acct, "3"), txn(self.shared, "4"))
        self.expense = category("Expense")
        self.food = category("Food", self.expense)
        self.groceries = category("Groceries", self.food)
        self.income = category("Income")
        state = LedgerState().with_persons([self.pat, self.sam]).with_accounts([self.pat_acct, self.sam_acct, self.shared])
        state = state.with_transactions([self.t1, self.t2, self.t3, self.t4])
        state = state.with_categories([self.expense, self.food, self.groceries, self.income])
        self.state = state.with_categorizations({
            self.t1.id: Categorization(self.groceries.id, CategorizationSource.AUTO_REGEX),
            self.t2.id: Categorization(self.food.id, CategorizationSource.MANUAL),
            self.t3.id: Categorization(self.income.id),
            self.t4.id: Categorization(self.groceries.id),
        })
        self.state.index  # build the index now so every later mutation must keep it correct


class StateTestCase(TestCase):
    def setUp(self) -> None:
        self.w = World()

    def assertConsistent(self, state: LedgerState) -> None:
        state.verify_index()
        # no orphan anywhere: every reference resolves
        for a in state.accounts.values():
            self.assertTrue(a.owner_id is None or a.owner_id in state.persons)
        for t in state.transactions.values():
            self.assertIn(t.account_id, state.accounts)
        for c in state.categories.values():
            self.assertTrue(c.parent_id is None or c.parent_id in state.categories)
        for txn_id, z in state.categorizations.items():
            self.assertIn(txn_id, state.transactions)
            self.assertIn(z.target_id, state.categories)


class TestWriteChecks(StateTestCase):
    def test_account_needs_an_existing_owner_or_none(self):
        with self.assertRaises(ValueError):
            self.w.state.with_accounts([account(uuid4())])
        extra = account(None, "Shared 2")
        self.assertIn(extra.id, self.w.state.with_accounts([extra]).accounts)

    def test_transaction_needs_an_existing_account(self):
        with self.assertRaises(ValueError):
            self.w.state.with_transactions([txn(account())])

    def test_category_needs_an_existing_parent(self):
        orphan = CategoryRecord(uuid4(), "Orphan", CategoryLevel.Two, uuid4())
        with self.assertRaises(ValueError):
            self.w.state.with_categories([orphan])

    def test_category_level_must_follow_the_parent(self):
        wrong = CategoryRecord(uuid4(), "Wrong", CategoryLevel.Three, self.w.expense.id)
        with self.assertRaises(ValueError):
            self.w.state.with_categories([wrong])
        with self.assertRaises(ValueError):
            self.w.state.with_categories([CategoryRecord(uuid4(), "Root", CategoryLevel.Two)])

    def test_a_parent_may_arrive_in_the_same_batch(self):
        parent = category("New", self.w.expense)
        child = category("Child", parent)
        state = self.w.state.with_categories([child, parent])
        self.assertIn(child.id, state.categories)
        self.assertConsistent(state)

    def test_categorization_needs_an_existing_transaction_and_category(self):
        with self.assertRaises(ValueError):
            self.w.state.with_categorizations({uuid4(): Categorization(self.w.food.id)})
        with self.assertRaises(ValueError):
            self.w.state.with_categorizations({self.w.t1.id: Categorization(uuid4())})

    def test_a_failed_write_changes_nothing(self):
        before = self.w.state
        with self.assertRaises(ValueError):
            before.with_transactions([txn(self.w.pat_acct), txn(account())])
        self.assertEqual(4, len(before.transactions))


class TestIdentityWhenNothingChanges(StateTestCase):
    def test_rewriting_the_same_records_returns_the_same_state(self):
        w = self.w
        for rewritten in (
            w.state.with_persons([w.pat]),
            w.state.with_accounts([w.pat_acct]),
            w.state.with_transactions([w.t1]),
            w.state.with_categories([w.food]),
            w.state.with_categorizations({w.t1.id: w.state.categorizations[w.t1.id]}),
            w.state.with_persons([]),
        ):
            self.assertIs(w.state, rewritten)

    def test_deleting_unknown_ids_returns_the_same_state(self):
        w = self.w
        for deleted in (
            w.state.without_persons([uuid4()]), w.state.without_accounts([uuid4()]),
            w.state.without_transactions([uuid4()]), w.state.without_categories([uuid4()]),
            w.state.without_categorizations([uuid4()]), w.state.without_persons([]),
        ):
            self.assertIs(w.state, deleted)

    def test_deleting_twice_is_the_same_as_once(self):
        once = self.w.state.without_accounts([self.w.pat_acct.id])
        self.assertIs(once, once.without_accounts([self.w.pat_acct.id]))


class TestCascades(StateTestCase):
    def test_deleting_a_transaction_clears_its_categorization(self):
        after = self.w.state.without_transactions([self.w.t1.id])
        self.assertNotIn(self.w.t1.id, after.transactions)
        self.assertNotIn(self.w.t1.id, after.categorizations)
        self.assertEqual(3, len(after.categorizations))
        self.assertConsistent(after)

    def test_clearing_a_categorization_keeps_the_transaction(self):
        after = self.w.state.without_categorizations([self.w.t1.id])
        self.assertIn(self.w.t1.id, after.transactions)
        self.assertNotIn(self.w.t1.id, after.categorizations)
        self.assertConsistent(after)

    def test_deleting_an_account_takes_its_transactions_and_categorizations(self):
        after = self.w.state.without_accounts([self.w.pat_acct.id])
        self.assertEqual({self.w.t3.id, self.w.t4.id}, set(after.transactions))
        self.assertEqual({self.w.t3.id, self.w.t4.id}, set(after.categorizations))
        self.assertEqual(2, len(after.accounts))
        self.assertConsistent(after)

    def test_deleting_a_person_takes_their_accounts_but_not_shared_ones(self):
        after = self.w.state.without_persons([self.w.pat.id])
        self.assertEqual({self.w.sam_acct.id, self.w.shared.id}, set(after.accounts))
        self.assertEqual({self.w.t3.id, self.w.t4.id}, set(after.transactions))
        self.assertEqual({self.w.sam.id}, set(after.persons))
        self.assertConsistent(after)

    def test_deleting_a_category_takes_its_subtree_and_every_categorization_under_it(self):
        after = self.w.state.without_categories([self.w.expense.id])
        self.assertEqual({self.w.income.id}, set(after.categories))
        self.assertEqual({self.w.t3.id}, set(after.categorizations))  # manual ones included
        self.assertEqual(4, len(after.transactions))  # transactions stay, merely uncategorized
        self.assertConsistent(after)

    def test_deleting_a_leaf_category_leaves_its_parent(self):
        after = self.w.state.without_categories([self.w.groceries.id])
        self.assertEqual({self.w.expense.id, self.w.food.id, self.w.income.id}, set(after.categories))
        self.assertEqual({self.w.t2.id, self.w.t3.id}, set(after.categorizations))
        self.assertConsistent(after)

    def test_deleting_several_at_once(self):
        after = self.w.state.without_categories([self.w.food.id, self.w.income.id])
        self.assertEqual({self.w.expense.id}, set(after.categories))
        self.assertEqual(0, len(after.categorizations))
        self.assertConsistent(after)

    def test_a_cascade_shows_in_the_diff(self):
        removed = diff(self.w.state, self.w.state.without_accounts([self.w.pat_acct.id]))
        self.assertEqual(1, len(removed.accounts.removed))
        self.assertEqual(2, len(removed.transactions.removed))
        self.assertEqual(2, len(removed.categorizations.removed))

    def test_the_original_state_is_untouched(self):
        before = (len(self.w.state.accounts), len(self.w.state.transactions), len(self.w.state.categories))
        self.w.state.without_persons([self.w.pat.id, self.w.sam.id])
        self.assertEqual(before, (len(self.w.state.accounts), len(self.w.state.transactions), len(self.w.state.categories)))


class TestIndexAfterMutations(StateTestCase):
    def test_queries_follow_the_data(self):
        index = self.w.state.index
        self.assertEqual({self.w.t1.id, self.w.t2.id}, set(index.txns_for_account(self.w.pat_acct.id)))
        self.assertEqual({self.w.pat_acct.id}, set(index.accounts_for_person(self.w.pat.id)))
        self.assertEqual({self.w.shared.id}, set(index.accounts_for_person(None)))
        self.assertEqual({self.w.food.id}, set(index.sub_categories_of(self.w.expense.id)))
        self.assertEqual({self.w.expense.id, self.w.income.id}, set(index.sub_categories_of(None)))
        self.assertEqual({self.w.t1.id, self.w.t4.id}, set(index.txns_for_category(self.w.groceries.id)))

    def test_moving_a_transaction_updates_the_index(self):
        moved = TransactionRecord(self.w.t1.id, self.w.sam_acct.id, self.w.t1.date, self.w.t1.amount, "1")
        after = self.w.state.with_transactions([moved])
        self.assertIn(self.w.t1.id, set(after.index.txns_for_account(self.w.sam_acct.id)))
        self.assertNotIn(self.w.t1.id, set(after.index.txns_for_account(self.w.pat_acct.id)))
        self.assertConsistent(after)

    def test_recategorizing_updates_the_index(self):
        after = self.w.state.with_categorizations({self.w.t1.id: Categorization(self.w.income.id)})
        self.assertIn(self.w.t1.id, set(after.index.txns_for_category(self.w.income.id)))
        self.assertNotIn(self.w.t1.id, set(after.index.txns_for_category(self.w.groceries.id)))
        self.assertConsistent(after)

    def test_an_index_built_by_a_load_agrees_with_one_carried_forward(self):
        carried = self.w.state.without_accounts([self.w.pat_acct.id]).with_transactions([txn(self.w.sam_acct)])
        records = [*carried.persons.values(), *carried.accounts.values(), *carried.transactions.values(),
                   *carried.categories.values(), *carried.categorizations.values()]
        fresh = LedgerState.load(records)
        self.assertEqual(fresh.graph.index.snapshot(), carried.graph.index.snapshot())
