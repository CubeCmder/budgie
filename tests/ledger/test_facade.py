"""``LedgerState`` is a facade over a kernel ``Graph``: what its callers rely on, stated once.

Equality is identity; a no-op returns the same state and an untouched store is the same ``Map`` object; a refused
change raises ``ValueError`` with the words it always had and leaves the state as it was; each ``with_*`` /
``without_*`` call is one kernel commit; ``categorizations`` reads by transaction id without keeping an older graph
alive; and ``index`` answers its questions from the kernel's reverse index.
"""
import dataclasses
import gc
import time
from datetime import datetime, timezone
from decimal import Decimal
from unittest import TestCase
from uuid import uuid4

from immutables import Map

from budgie.graph import Graph
from budgie.ledger.categorization_map import Categorizations
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord
from budgie.ledger.records.categorization import NO_TRANSACTION, Categorization, CategorizationSource
from budgie.ledger.records.groups import GroupRecord, MembershipRecord, membership_id
from budgie.ledger.records.person import PersonRecord
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.schema import BUDGIE
from budgie.ledger.state import LedgerState

STORES = ("persons", "accounts", "transactions", "categories", "categorizations", "rules", "groups", "memberships",
          "goals")


def txn(account: AccountRecord, text: str = "X") -> TransactionRecord:
    return TransactionRecord(uuid4(), account.id, datetime(2026, 1, 5, tzinfo=timezone.utc), Decimal("-5"), text)


class Facade(TestCase):
    """A small ledger: one person, an account, two transactions, Expense > Food, one categorization, one group."""

    def setUp(self) -> None:
        self.pat = PersonRecord(uuid4(), "Pat", "#123456")
        self.account = AccountRecord(uuid4(), "Main", AccountType.CHECKING, owner_id=self.pat.id)
        self.t1, self.t2 = txn(self.account, "one"), txn(self.account, "two")
        self.expense = CategoryRecord(uuid4(), "Expense", CategoryLevel.One)
        self.food = CategoryRecord(uuid4(), "Food", CategoryLevel.Two, self.expense.id)
        self.group = GroupRecord(uuid4(), "Trip")
        self.state = (LedgerState().with_persons([self.pat]).with_accounts([self.account])
                      .with_transactions([self.t1, self.t2]).with_categories([self.expense, self.food])
                      .with_categorizations({self.t1.id: Categorization(self.food.id)}).with_groups([self.group]))


class TestIdentity(Facade):
    def test_a_new_state_is_empty(self):
        empty = LedgerState()
        for name in STORES:
            with self.subTest(name):
                self.assertEqual(0, len(getattr(empty, name)))

    def test_states_compare_by_identity(self):
        self.assertEqual(self.state, self.state)
        self.assertNotEqual(LedgerState(), LedgerState())
        self.assertNotEqual(self.state, self.state.with_persons([dataclasses.replace(self.pat, name="Sam")]))

    def test_a_state_cannot_be_assigned_to(self):
        with self.assertRaises(dataclasses.FrozenInstanceError):
            self.state.persons = Map()
        with self.assertRaises(dataclasses.FrozenInstanceError):
            del self.state.accounts

    def test_every_store_is_an_attribute_keyed_by_id(self):
        self.assertEqual(self.pat, self.state.persons[self.pat.id])
        self.assertEqual(self.t1, self.state.transactions[self.t1.id])
        self.assertEqual(self.food, self.state.categories[self.food.id])

    def test_it_wraps_a_graph_of_the_ledger_schema(self):
        self.assertIsInstance(self.state.graph, Graph)
        self.assertIs(BUDGIE, self.state.graph.schema)

    def test_has_methods_ask_the_stores(self):
        self.assertTrue(self.state.has_person(self.pat))
        self.assertTrue(self.state.has_account(self.account))
        self.assertTrue(self.state.has_transaction(self.t1))
        self.assertFalse(self.state.has_person(PersonRecord(uuid4(), "Ghost", "#000000")))


class TestNoOps(Facade):
    def test_rewriting_what_is_stored_returns_the_same_state(self):
        for label, same in (
            ("persons", self.state.with_persons([self.pat])),
            ("accounts", self.state.with_accounts([self.account])),
            ("transactions", self.state.with_transactions([self.t1, self.t2])),
            ("categories", self.state.with_categories([self.food])),
            ("categorizations", self.state.with_categorizations({self.t1.id: self.state.categorizations[self.t1.id]})),
            ("groups", self.state.with_groups([self.group])),
            ("nothing", self.state.with_transactions([])),
        ):
            with self.subTest(label):
                self.assertIs(self.state, same)

    def test_deleting_what_is_not_there_returns_the_same_state(self):
        for label, same in (
            ("persons", self.state.without_persons([uuid4()])),
            ("transactions", self.state.without_transactions([uuid4()])),
            ("categorizations", self.state.without_categorizations([self.t2.id])),
            ("categories", self.state.without_categories([uuid4()])),
            ("groups", self.state.without_groups([uuid4()])),
        ):
            with self.subTest(label):
                self.assertIs(self.state, same)

    def test_an_id_of_another_store_is_not_deleted(self):
        # The kernel finds a record by id alone; the store the caller names must decide what is deleted.
        self.assertIs(self.state, self.state.without_persons([self.account.id]))
        self.assertIs(self.state, self.state.without_transactions([self.account.id]))
        self.assertIs(self.state, self.state.without_categories([self.t1.id]))

    def test_an_untouched_store_is_the_same_map_object(self):
        after = self.state.with_persons([dataclasses.replace(self.pat, name="Sam")])
        for name in STORES:
            with self.subTest(name):
                if name == "persons":
                    self.assertIsNot(getattr(self.state, name), getattr(after, name))
                else:
                    self.assertIs(getattr(self.state, name), getattr(after, name))

    def test_a_store_that_cascades_changes_and_the_others_do_not(self):
        after = self.state.without_transactions([self.t1.id])
        self.assertIsNot(self.state.transactions, after.transactions)
        self.assertIsNot(self.state.categorizations, after.categorizations)
        self.assertIs(self.state.accounts, after.accounts)
        self.assertIs(self.state.categories, after.categories)


class TestRefusals(Facade):
    def test_a_refusal_is_a_value_error_with_the_old_words(self):
        ghost = uuid4()
        with self.assertRaises(ValueError) as caught:
            self.state.with_accounts([AccountRecord(uuid4(), "Orphan", AccountType.CASH, owner_id=ghost)])
        self.assertEqual(f"Accounts reference unknown owners: ['{ghost}']", str(caught.exception))

    def test_a_refusal_changes_nothing(self):
        before = {name: getattr(self.state, name) for name in STORES}
        with self.assertRaises(ValueError):
            self.state.with_transactions([txn(self.account), txn(AccountRecord(uuid4(), "Nope", AccountType.CASH))])
        for name, store in before.items():
            self.assertIs(store, getattr(self.state, name))
        self.assertEqual(2, len(self.state.transactions))
        self.state.verify_index()

    def test_the_refused_batch_is_not_partly_kept_by_a_later_write(self):
        with self.assertRaises(ValueError):
            self.state.with_transactions([txn(self.account, "kept?"), txn(AccountRecord(uuid4(), "Nope", AccountType.CASH))])
        self.assertEqual(2, len(self.state.with_persons([]).transactions))

    def test_a_placeholder_transaction_is_never_stored(self):
        # ``with_categorizations`` fills the transaction in from its key; the kernel itself refuses the placeholder.
        bare = Categorization(self.food.id)
        self.assertEqual(NO_TRANSACTION, bare.transaction_id)
        stored = self.state.with_categorizations({self.t2.id: bare}).categorizations[self.t2.id]
        self.assertEqual(self.t2.id, stored.transaction_id)
        with self.assertRaises(Exception):
            self.state.graph.commit(put=[bare])


class TestCategorizations(Facade):
    def test_it_reads_like_a_map_keyed_by_transaction(self):
        z = self.state.categorizations
        self.assertIsInstance(z, Categorizations)
        self.assertEqual(1, len(z))
        self.assertIn(self.t1.id, z)
        self.assertNotIn(self.t2.id, z)
        self.assertEqual(self.food.id, z[self.t1.id].target_id)
        self.assertIsNone(z.get(self.t2.id))
        self.assertEqual("fallback", z.get(self.t2.id, "fallback"))
        self.assertEqual([self.t1.id], list(z))
        self.assertEqual([self.t1.id], list(z.keys()))
        self.assertEqual([self.t1.id], [key for key, _ in z.items()])
        self.assertEqual([self.food.id], [value.target_id for value in z.values()])
        with self.assertRaises(KeyError):
            z[self.t2.id]

    def test_it_is_read_only(self):
        with self.assertRaises(TypeError):
            self.state.categorizations[self.t2.id] = Categorization(self.food.id)  # type: ignore[index]

    def test_a_stored_categorization_knows_its_transaction(self):
        self.assertEqual(self.t1.id, self.state.categorizations[self.t1.id].transaction_id)

    def test_it_equals_a_plain_mapping_of_the_same_pairs(self):
        z = self.state.categorizations
        self.assertEqual({self.t1.id: Categorization(self.food.id)}, z)
        self.assertNotEqual({self.t1.id: Categorization(self.expense.id)}, z)
        self.assertNotEqual({}, z)

    def test_a_categorization_equals_the_one_a_caller_builds(self):
        built = Categorization(self.food.id, CategorizationSource.AUTO_REGEX, 90.0, "X")
        stored = self.state.with_categorizations({self.t2.id: built}).categorizations[self.t2.id]
        self.assertEqual(built, stored)
        self.assertNotEqual(built, dataclasses.replace(stored, confidence=10.0))

    def test_the_same_object_is_kept_while_the_store_is_untouched(self):
        after = self.state.with_groups([GroupRecord(uuid4(), "Other")])
        self.assertIs(self.state.categorizations, after.categorizations)
        changed = after.with_categorizations({self.t2.id: Categorization(self.food.id)})
        self.assertIsNot(after.categorizations, changed.categorizations)
        self.assertEqual(2, len(changed.categorizations))
        self.assertEqual(1, len(after.categorizations))

    def test_it_does_not_hold_a_graph_alive(self):
        # Reached through its references, the mapping must hold records and index tables, never a ``Graph`` (which
        # would keep every store of an old version in memory for as long as any state kept the mapping).
        seen: set[int] = set()
        found: list[type] = []

        def walk(thing: object, depth: int) -> None:
            if depth == 0 or id(thing) in seen:
                return
            seen.add(id(thing))
            found.append(type(thing))
            for each in gc.get_referents(thing):
                if not isinstance(each, (type, type(walk))):
                    walk(each, depth - 1)

        walk(self.state.categorizations, 4)
        self.assertNotIn(Graph, found)
        self.assertNotIn(LedgerState, found)

    def test_lookup_cost_does_not_grow_with_the_size(self):
        account = AccountRecord(uuid4(), "Big", AccountType.CASH)
        rows = [txn(account, str(i)) for i in range(4000)]
        big = (self.state.with_accounts([account]).with_transactions(rows)
               .with_categorizations({row.id: Categorization(self.food.id) for row in rows}))
        small = self.state
        probe_big, probe_small = [row.id for row in rows[:500]], [self.t1.id] * 500

        def best(z, probes):
            runs = []
            for _ in range(5):
                start = time.perf_counter()
                for key in probes:
                    z.get(key)
                runs.append(time.perf_counter() - start)
            return min(runs)

        # A scan would make the big one about 4000 times slower; allow noise, not a scan.
        self.assertLess(best(big.categorizations, probe_big), best(small.categorizations, probe_small) * 20 + 0.01)


class TestOneCommitEach(Facade):
    def test_a_with_call_is_one_kernel_commit(self):
        calls = []
        original = Graph.commit

        def counting(self, *args, **kwargs):
            calls.append(1)
            return original(self, *args, **kwargs)

        Graph.commit = counting  # type: ignore[method-assign]
        try:
            self.state.with_transactions([txn(self.account, "a"), txn(self.account, "b")])
            self.state.without_accounts([self.account.id])
            self.state.with_categorizations({self.t2.id: Categorization(self.food.id)})
        finally:
            Graph.commit = original  # type: ignore[method-assign]
        self.assertEqual(3, len(calls))


class TestIndex(Facade):
    def test_it_answers_its_questions_from_the_kernel(self):
        index = self.state.index
        self.assertEqual({self.account.id}, set(index.accounts_for_person(self.pat.id)))
        self.assertEqual({self.t1.id, self.t2.id}, set(index.txns_for_account(self.account.id)))
        self.assertEqual({self.food.id}, set(index.sub_categories_of(self.expense.id)))
        self.assertEqual({self.expense.id}, set(index.sub_categories_of(None)))
        self.assertEqual({self.t1.id}, set(index.txns_for_category(self.food.id)))
        self.assertEqual(set(), set(index.txns_for_category(self.expense.id)))

    def test_it_is_the_state_s_own(self):
        after = self.state.without_transactions([self.t1.id])
        self.assertEqual({self.t2.id}, set(after.index.txns_for_account(self.account.id)))
        self.assertEqual({self.t1.id, self.t2.id}, set(self.state.index.txns_for_account(self.account.id)))

    def test_verify_index_passes_after_edits_and_fails_when_the_index_is_wrong(self):
        self.state.verify_index()
        self.state.without_categories([self.food.id]).verify_index()

        broken_index = Graph(self.state.graph.schema, dict(self.state.graph._maps),
                             self.state.graph.index.__class__(self.state.graph.index.ids, {}))
        with self.assertRaises(Exception):
            LedgerState(broken_index).verify_index()


class TestMemberships(Facade):
    def test_the_id_helper_equals_the_id_of_the_record(self):
        member = MembershipRecord(self.group.id, self.t1.id)
        self.assertEqual(member.id, membership_id(self.group.id, self.t1.id))
        stored = self.state.with_memberships([member]).memberships
        self.assertEqual([membership_id(self.group.id, self.t1.id)], list(stored))

    def test_the_same_pair_is_one_membership(self):
        once = self.state.with_memberships([MembershipRecord(self.group.id, self.t1.id)])
        twice = once.with_memberships([MembershipRecord(self.group.id, self.t1.id)])
        self.assertIs(once, twice)
        self.assertEqual(1, len(twice.memberships))
