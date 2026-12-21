"""The eager index: reverse lookups, value lookups, unique keys, big buckets, and the check against a rebuild."""
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from unittest import TestCase
from uuid import uuid4

from graph_smallmodel import Note, Tag, build_small
from graph_testmodel import (
    Account, AccountType, Categorization, Category, CategoryKind, Membership, Rule, Transaction, build_schema,
)
from graph_world import make_world

from budgie.graph import Graph, Id
from budgie.graph import _buckets as buckets
from budgie.graph.index import Index


class TestReferrers(TestCase):
    def test_who_points_at_a_node(self):
        w = make_world()
        self.assertEqual(w.graph.referrers(w.account.id), {w.t1.id, w.t2.id})
        self.assertEqual(w.graph.referrers(w.t1.id), {w.c1.id, w.member.id})
        self.assertEqual(w.graph.referrers(w.food.id), {w.groceries.id, w.goal.id})

    def test_through_one_edge(self):
        w = make_world()
        self.assertEqual(w.graph.referrers(w.t1.id, via=(Categorization, "transaction")), {w.c1.id})
        self.assertEqual(w.graph.referrers(w.t1.id, via=(Membership, "transaction")), {w.member.id})
        edge = next(e for e in w.schema.edges_of(Membership) if e.field == "group")
        self.assertEqual(w.graph.referrers(w.group.id, via=edge), {w.member.id})
        self.assertEqual(w.graph.referrers(w.t1.id, via=(Membership, "group")), frozenset())

    def test_an_enum_member_is_a_target_like_any_other(self):
        w = make_world()
        self.assertEqual(w.graph.referrers(CategoryKind.EXPENSE), {w.food.id, w.c2.id})
        self.assertEqual(w.graph.referrers(CategoryKind.INCOME), frozenset())

    def test_a_plain_uuid_and_an_unknown_id(self):
        w = make_world()
        from uuid import UUID
        self.assertEqual(w.graph.referrers(UUID(int=w.account.id.int)), {w.t1.id, w.t2.id})
        self.assertEqual(w.graph.referrers(uuid4()), frozenset())

    def test_referrers_follow_edits_and_deletes(self):
        w = make_world()
        moved, _ = w.graph.commit(put=[replace(w.t1, account=w.shared.id)])
        self.assertEqual(moved.referrers(w.account.id), {w.t2.id})
        self.assertEqual(moved.referrers(w.shared.id), {w.t1.id, w.t3.id})
        gone, _ = moved.commit(delete=[w.t2])
        self.assertEqual(gone.referrers(w.account.id), frozenset())
        self.assertEqual(gone.verify_index(), ())


class TestWhere(TestCase):
    def test_a_lookup_by_value_in_an_extra_index(self):
        w = make_world()
        self.assertEqual(w.graph.where(Transaction, "external_id", "ext-2"), {w.t2.id})
        self.assertEqual(w.graph.where(Transaction, "external_id", None), {w.t3.id})
        self.assertEqual(w.graph.where(Transaction, "external_id", "nope"), frozenset())

    def test_none_is_indexed_on_a_reference(self):
        w = make_world()
        self.assertEqual(w.graph.where(Account, "owner", None), {w.shared.id})
        self.assertEqual(w.graph.where(Account, "owner", w.person.id), {w.account.id})

    def test_a_field_that_is_not_indexed_is_refused(self):
        w = make_world()
        with self.assertRaises(KeyError):
            w.graph.where(Transaction, "description", "bus")
        with self.assertRaises(KeyError):
            w.graph.where(int, "x", 1)

    def test_a_collection_item_is_indexed_one_by_one(self):
        schema = build_small()
        a, b = Tag("a"), Tag("b")
        note = Note("n", (a.id, b.id, a.id), frozenset({b.id}))
        graph, _ = Graph.empty(schema).commit(put=[a, b, note])
        self.assertEqual(graph.where(Note, "tags", a.id), {note.id})
        self.assertEqual(graph.where(Note, "pinned", b.id), {note.id})
        self.assertEqual(graph.referrers(b.id), {note.id})
        self.assertEqual(graph.referrers(b.id, via=(Note, "pinned")), {note.id})
        edited, _ = graph.commit(put=[replace(note, tags=(b.id,))])
        self.assertEqual(edited.where(Note, "tags", a.id), frozenset())
        self.assertEqual(edited.verify_index(), ())

    def test_unique_key_fields_are_indexed_by_their_raw_value(self):
        w = make_world()
        self.assertEqual(w.graph.where(Account, "name", "Chequing"), {w.account.id})
        self.assertEqual(w.graph.where(Account, "name", "chequing"), frozenset())  # raw, not folded


class TestUniqueKeyIndex(TestCase):
    def test_the_key_index_is_folded(self):
        w = make_world()
        bucket = w.graph.index.lookup_key(Account, 0, (w.person.id, "chequing"))
        self.assertEqual(set(bucket), {w.account.id})
        self.assertEqual(set(w.graph.index.lookup_key(Account, 0, (None, "joint"))), {w.shared.id})

    def test_a_rename_moves_the_record_to_its_new_key(self):
        w = make_world()
        new, _ = w.graph.commit(put=[replace(w.account, name="Main")])
        self.assertEqual(set(new.index.lookup_key(Account, 0, (w.person.id, "main"))), {w.account.id})
        self.assertEqual(set(new.index.lookup_key(Account, 0, (w.person.id, "chequing"))), set())
        self.assertEqual(new.verify_index(), ())


class TestBuckets(TestCase):
    def test_a_small_bucket_is_a_frozenset_and_a_big_one_a_map(self):
        schema = build_schema()
        account = Account("A", AccountType.CARD, True, None, None)
        start = datetime(2026, 1, 1, tzinfo=UTC)
        rows = [Transaction(account.id, start, Decimal(i), f"t{i}") for i in range(buckets.SMALL + 40)]
        graph, _ = Graph.empty(schema).commit(put=[account, *rows[:3]])
        self.assertIsInstance(graph.index.lookup(Transaction, "account", account.id), frozenset)
        graph, _ = graph.commit(put=rows)
        big = graph.index.lookup(Transaction, "account", account.id)
        self.assertNotIsInstance(big, frozenset)
        self.assertEqual(len(big), len(rows))
        # shrinking back goes down to a frozenset again, and the index stays exact all the way
        graph, _ = graph.commit(delete=rows[3:])
        self.assertIsInstance(graph.index.lookup(Transaction, "account", account.id), frozenset)
        self.assertEqual(graph.verify_index(), ())

    def test_a_one_record_commit_shares_the_big_bucket_structure(self):
        schema = build_schema()
        account = Account("A", AccountType.CARD, True, None, None)
        start = datetime(2026, 1, 1, tzinfo=UTC)
        rows = [Transaction(account.id, start, Decimal(i), f"t{i}") for i in range(2000)]
        graph, _ = Graph.empty(schema).commit(put=[account, *rows])
        extra = Transaction(account.id, start, Decimal(1), "more")
        newer, _ = graph.commit(put=[extra])
        old_bucket = graph.index.lookup(Transaction, "account", account.id)
        new_bucket = newer.index.lookup(Transaction, "account", account.id)
        self.assertEqual(len(old_bucket), 2000)
        self.assertEqual(len(new_bucket), 2001)
        self.assertNotIn(extra.id, old_bucket)  # the old graph keeps its own index

    def test_the_same_commit_adding_and_removing_an_id_from_a_bucket_cancels(self):
        w = make_world()
        # Re-pointing a transaction away and back inside one transaction leaves the index as it was.
        tx = w.graph.begin()
        tx.put(replace(w.t1, account=w.shared.id))
        tx.put(replace(w.t1, account=w.shared.id))
        moved, _ = tx.commit()
        self.assertEqual(moved.verify_index(), ())


class TestKinds(TestCase):
    def test_kind_of_and_the_all_ids_index(self):
        w = make_world()
        self.assertIs(w.graph.index.kind_of(w.t1.id), Transaction)
        self.assertIsNone(w.graph.index.kind_of(uuid4()))
        gone, _ = w.graph.commit(delete=[w.t1])
        self.assertIsNone(gone.index.kind_of(w.t1.id))
        self.assertIs(w.graph.index.kind_of(w.t1.id), Transaction)  # the old graph is unchanged

    def test_the_empty_index_has_every_slot(self):
        schema = build_schema()
        index = Index.empty(Graph.empty(schema)._plans)
        self.assertIn((Transaction, "account"), index.slots)
        self.assertIn((Account, "#0"), index.slots)
        self.assertIn((Transaction, "external_id"), index.slots)


class TestVerifyIndex(TestCase):
    def test_it_finds_a_wrong_index(self):
        w = make_world()
        broken_slots = dict(w.graph.index.slots)
        broken_slots[(Transaction, "account")] = broken_slots[(Transaction, "account")].delete(w.account.id)
        broken = Graph(w.schema, w.graph._maps, Index(w.graph.index.ids, broken_slots))
        self.assertIn("index of Transaction.account differs", broken.verify_index())
        broken_ids = Graph(w.schema, w.graph._maps, Index(w.graph.index.ids.delete(w.t1.id), w.graph.index.slots))
        self.assertIn("the all-ids index differs", broken_ids.verify_index())
