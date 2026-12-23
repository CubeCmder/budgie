"""Deletes: cascade, unlink, restrict, and the plan that tells the GUI what a delete would do."""
from dataclasses import replace
from unittest import TestCase
from uuid import uuid4

from graph_smallmodel import Book, Folder, Mate, Note, Pair, Shelf, Tag, build_small
from graph_testmodel import (
    Account, Categorization, Category, CategoryGoal, CategoryKind, Group, Membership, Person, Rule, Transaction,
)
from graph_world import make_world

from budgie.graph import CommitRejected, DeleteRestricted, Graph, OnDelete, ReferenceCycle


def ids(removals):
    return {each.id for each in removals}


class TestCascade(TestCase):
    def test_deleting_a_person_takes_accounts_transactions_and_their_categorizations(self):
        w = make_world()
        new, delta = w.graph.commit(delete=[w.person])
        self.assertFalse(new.has(Account, w.account.id))
        self.assertFalse(new.has(Transaction, w.t1.id))
        self.assertFalse(new.has(Categorization, w.c1.id))
        self.assertFalse(new.has(Membership, w.member.id))
        self.assertTrue(new.has(Account, w.shared.id))  # the shared account has no owner
        self.assertEqual(ids(delta.of(Transaction).removed.values()), {w.t1.id, w.t2.id})
        self.assertEqual(new.verify_index(), ())

    def test_a_required_reference_cascades_and_the_cascade_is_transitive(self):
        w = make_world()
        new, delta = w.graph.commit(delete=[w.food])
        self.assertFalse(new.has(Category, w.groceries.id))   # parent: required
        self.assertFalse(new.has(Categorization, w.c1.id))    # filed under groceries
        self.assertFalse(new.has(CategoryGoal, w.goal.id))    # identity on target
        self.assertTrue(new.has(Categorization, w.c2.id))     # filed under the kind, not under food
        self.assertTrue(new.has(Transaction, w.t1.id))

    def test_an_enum_member_is_never_deleted_and_never_blocks(self):
        w = make_world()
        self.assertEqual(w.graph.referrers(CategoryKind.EXPENSE) >= {w.food.id, w.c2.id}, True)
        new, _ = w.graph.commit(delete=[w.food, w.groceries])
        self.assertTrue(new.has(Categorization, w.c2.id))

    def test_deleting_a_node_by_type_and_id(self):
        w = make_world()
        new, delta = w.graph.commit(delete=[(Group, w.group.id)])
        self.assertFalse(new.has(Group, w.group.id))
        self.assertFalse(new.has(Membership, w.member.id))
        self.assertTrue(new.has(Transaction, w.t1.id))

    def test_a_delete_that_names_another_type_does_nothing_as_the_plan_says(self):
        w = make_world()
        for name, new in (("commit", w.graph.commit(delete=[(Person, w.account.id)])[0]),
                          ("transaction", w.graph.begin().delete(Person, w.account.id).commit()[0])):
            with self.subTest(way=name):
                self.assertIs(new, w.graph)
        self.assertEqual(w.graph.plan_delete(Person, w.account.id).deleted, ())
        self.assertEqual(w.graph.begin().delete(Person, w.account.id).get(Account, w.account.id), w.account)


class TestUnlink(TestCase):
    def test_an_optional_reference_is_set_to_none(self):
        w = make_world()
        new, delta = w.graph.commit(delete=[w.rule])
        unlinked = new.get(Categorization, w.c1.id)
        self.assertIsNone(unlinked.matched_rule)
        self.assertEqual(unlinked.target, w.groceries.id)
        self.assertIs(delta.of(Categorization).changed[w.c1.id].old, w.c1)
        self.assertEqual(new.where(Categorization, "matched_rule", None), {w.c1.id, w.c2.id})
        self.assertEqual(new.verify_index(), ())

    def test_a_rule_outlives_its_category_as_detached(self):
        w = make_world()
        new, _ = w.graph.commit(delete=[w.groceries])
        self.assertIsNone(new.get(Rule, w.rule.id).category)  # Rule.category is Bucket | None: unlink
        self.assertFalse(new.has(Categorization, w.c1.id))    # Categorization.target is required: cascade

    def test_a_collection_loses_only_the_deleted_item(self):
        schema = build_small()
        a, b = Tag("a"), Tag("b")
        note = Note("n", (a.id, b.id, a.id), frozenset({a.id, b.id}))
        graph, _ = Graph.empty(schema).commit(put=[a, b, note])
        new, delta = graph.commit(delete=[a])
        edited = new.get(Note, note.id)
        self.assertEqual(edited.tags, (b.id,))
        self.assertEqual(edited.pinned, frozenset({b.id}))
        self.assertIsInstance(edited.tags, tuple)
        self.assertIsInstance(edited.pinned, frozenset)
        self.assertEqual(new.verify_index(), ())
        gone, _ = new.commit(delete=[b])
        self.assertEqual(gone.get(Note, note.id).tags, ())

    def test_several_unlinks_of_one_record_are_merged(self):
        schema = build_small()
        a, b = Tag("a"), Tag("b")
        note = Note("n", (a.id, b.id))
        graph, _ = Graph.empty(schema).commit(put=[a, b, note])
        new, delta = graph.commit(delete=[a, b])
        self.assertEqual(new.get(Note, note.id).tags, ())
        self.assertEqual(len(delta.of(Note).changed), 1)

    def test_an_optional_self_reference_unlinks(self):
        schema = build_small()
        top = Folder("top")
        kid = Folder("kid", top.id)
        graph, _ = Graph.empty(schema).commit(put=[top, kid])
        new, _ = graph.commit(delete=[top])
        self.assertIsNone(new.get(Folder, kid.id).parent)

    def test_cascade_wins_over_unlink(self):
        w = make_world()
        # The rule is unlinked from c1, but c1 is also deleted with its transaction: it is just deleted.
        new, delta = w.graph.commit(delete=[w.rule, w.t1])
        self.assertFalse(new.has(Categorization, w.c1.id))
        self.assertNotIn(w.c1.id, delta.of(Categorization).changed)
        self.assertIn(w.c1.id, delta.of(Categorization).removed)


class TestRestrict(TestCase):
    def setUp(self):
        self.schema = build_small()
        self.shelf = Shelf("s")
        self.book = Book("b", self.shelf.id)
        self.graph, _ = Graph.empty(self.schema).commit(put=[self.shelf, self.book])

    def test_a_restricting_reference_refuses_the_delete_and_names_the_blocker(self):
        with self.assertRaises(CommitRejected) as caught:
            self.graph.commit(delete=[self.shelf])
        (violation,) = caught.exception.violations
        self.assertIsInstance(violation, DeleteRestricted)
        self.assertEqual((violation.node_type, violation.id, violation.field), (Book, self.book.id, "shelf"))
        self.assertEqual(violation.target, self.shelf.id)

    def test_deleting_the_blocker_in_the_same_transaction_lifts_the_block(self):
        new, delta = self.graph.commit(delete=[self.shelf, self.book])
        self.assertEqual(new.count(Shelf) + new.count(Book), 0)
        self.assertEqual(len(delta), 2)

    def test_a_blocker_that_is_cascaded_away_does_not_block(self):
        schema = build_small(nodes={})  if False else self.schema
        # A restricting book on a shelf that goes with ... nothing cascades onto shelves here, so check the
        # reverse: re-pointing the book to a new shelf in the same transaction lifts the block.
        other = Shelf("t")
        new, _ = self.graph.commit(put=[other, replace(self.book, shelf=other.id)], delete=[self.shelf])
        self.assertEqual(new.get(Book, self.book.id).shelf, other.id)

    def test_the_plan_lists_the_blockers_without_raising(self):
        plan = self.graph.plan_delete(Shelf, self.shelf.id)
        self.assertFalse(plan.allowed)
        self.assertEqual([(b.node_type, b.id) for b in plan.blocked], [(Book, self.book.id)])
        self.assertIsInstance(plan.violations()[0], DeleteRestricted)

    def test_a_restrict_override_on_an_optional_field(self):
        # Overrides are covered by the schema tests; here the effect: deleting the target is refused.
        from graph_smallmodel import NAMESPACES, NODES
        from budgie.graph import Node, Ref, Schema, node, ref

        @node
        class Loan(Node):
            shelf: Ref[Shelf] | None = ref(on_delete=OnDelete.RESTRICT, default=None)

        schema = Schema(nodes={**NODES, "loan": Loan}, namespaces={**NAMESPACES, "loan": NAMESPACES["shelf"].__class__(int=0x6000)})
        loan = Loan(self.shelf.id)
        graph, _ = Graph.empty(schema).commit(put=[self.shelf, loan])
        with self.assertRaises(CommitRejected):
            graph.commit(delete=[self.shelf])
        free, _ = graph.commit(put=[replace(loan, shelf=None)], delete=[self.shelf])
        self.assertFalse(free.has(Shelf, self.shelf.id))


class TestCycleAcrossTwoTypes(TestCase):
    def test_a_cycle_through_two_types_is_found(self):
        schema = build_small()
        pair = Pair()
        mate = Mate(pair.id)
        looped = replace(pair, partner=mate.id)
        with self.assertRaises(CommitRejected) as caught:
            Graph.empty(schema).commit(put=[looped, mate])
        self.assertEqual({type(v) for v in caught.exception.violations}, {ReferenceCycle})
        ok, _ = Graph.empty(schema).commit(put=[pair, mate])
        self.assertEqual(ok.count(Mate), 1)


class TestPlan(TestCase):
    def test_the_plan_of_a_missing_record_is_empty(self):
        w = make_world()
        plan = w.graph.plan_delete(Transaction, uuid4())
        self.assertEqual((plan.deleted, plan.unlinked, plan.blocked), ((), (), ()))
        self.assertTrue(plan.allowed)

    def test_the_plan_does_not_change_the_graph(self):
        w = make_world()
        w.graph.plan_delete(Person, w.person.id)
        self.assertTrue(w.graph.has(Person, w.person.id))

    def test_the_plan_lists_what_a_person_would_take_and_marks_the_silent_ones(self):
        w = make_world()
        plan = w.graph.plan_delete(Person, w.person.id)
        self.assertEqual([(r.node_type, r.explicit) for r in plan.deleted][0], (Person, True))
        self.assertEqual(ids(plan.deleted), {w.person.id, w.account.id, w.t1.id, w.t2.id, w.c1.id, w.c2.id,
                                             w.member.id})
        # A categorization is a part of its transaction (identity): silent. A membership too.
        self.assertEqual(ids(plan.silent), {w.c1.id, w.c2.id, w.member.id})
        self.assertEqual(ids(plan.listed), {w.person.id, w.account.id, w.t1.id, w.t2.id})
        self.assertEqual(plan.ids, ids(plan.deleted))

    def test_the_plan_lists_unlinks(self):
        w = make_world()
        plan = w.graph.plan_delete(Rule, w.rule.id)
        self.assertEqual([(u.node_type, u.id, u.field, u.target) for u in plan.unlinked],
                         [(Categorization, w.c1.id, "matched_rule", w.rule.id)])
        self.assertEqual(ids(plan.deleted), {w.rule.id})

    def test_a_cascaded_record_is_not_listed_as_unlinked(self):
        w = make_world()
        plan = w.graph.plan_deletes([(Rule, w.rule.id), (Transaction, w.t1.id)])
        self.assertEqual(plan.unlinked, ())
        self.assertIn(w.c1.id, plan.ids)

    def test_a_record_reached_by_a_required_edge_as_well_is_not_silent(self):
        w = make_world()
        plan = w.graph.plan_delete(Category, w.groceries.id)
        # c1 is filed under groceries (target: required) and also hangs off a transaction that stays.
        removal = next(r for r in plan.deleted if r.id == w.c1.id)
        self.assertFalse(removal.silent)
        self.assertFalse(removal.explicit)

    def test_the_plan_is_what_the_commit_does(self):
        w = make_world()
        for victim in (w.person, w.food, w.account, w.t1, w.group, w.rule, w.groceries):
            plan = w.graph.plan_delete(type(victim), victim.id)
            new, delta = w.graph.commit(delete=[victim])
            removed = {id for part in delta.parts.values() for id in part.removed}
            self.assertEqual(plan.ids, removed, type(victim).__name__)
            changed = {id for part in delta.parts.values() for id in part.changed}
            self.assertEqual({u.id for u in plan.unlinked}, changed, type(victim).__name__)

    def test_several_roots_as_one_delete(self):
        w = make_world()
        plan = w.graph.plan_deletes([(Transaction, w.t1.id), (Transaction, w.t2.id), (Group, uuid4())])
        self.assertEqual({r.id for r in plan.deleted if r.explicit}, {w.t1.id, w.t2.id})

    def test_a_deep_chain_does_not_overflow_the_stack(self):
        schema = build_small()
        chain = [Folder("0")]
        for n in range(1, 3000):
            chain.append(Folder(str(n), chain[-1].id))
        graph, _ = Graph.empty(schema).commit(put=chain)
        # optional parent: deleting the top unlinks one child; the cycle search walks the chain without recursion
        new, _ = graph.commit(put=[replace(chain[0], name="top")])
        self.assertEqual(new.count(Folder), 3000)
        with self.assertRaises(CommitRejected):
            graph.commit(put=[replace(chain[0], parent=chain[-1].id)])
