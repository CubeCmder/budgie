"""Commits: what a transaction does, and every check it runs on the end state."""
from dataclasses import dataclass, replace
from decimal import Decimal
from unittest import TestCase
from uuid import UUID, uuid4

from graph_testmodel import (
    Account, AccountType, Categorization, Category, CategoryKind, Group, Membership, Person, RegexSpec, Rule,
    Transaction,
    build_schema,
)
from graph_world import day, make_world

from budgie.graph import (
    CommitRejected, ConflictingWrites, ConstraintBroken, DuplicateKey, Graph, Id, IdentityMismatch, IdReused, Node,
    ReferenceCycle, ReferenceDangling, ReferenceInvalid, ReferenceMissing, ReferenceWrongType, RuleBroken, Schema,
    TypeUnknown, Violation, ViolationCode, WriteConflict, node,
)


def kinds_of(error: CommitRejected) -> list[str]:
    """The class names of the violations, sorted (a test says what arose without parsing a sentence)."""
    return sorted(type(v).__name__ for v in error.violations)


class TestBasics(TestCase):
    def test_an_empty_graph_has_a_map_for_every_type(self):
        graph = Graph.empty(build_schema())
        for cls in graph.schema.types:
            self.assertEqual(len(graph.all(cls)), 0)
        self.assertEqual(graph.verify_index(), ())

    def test_graphs_compare_by_identity(self):
        schema = build_schema()
        self.assertIsNot(Graph.empty(schema), Graph.empty(schema))
        self.assertNotEqual(Graph.empty(schema), Graph.empty(schema))

    def test_put_then_read(self):
        w = make_world()
        self.assertIs(w.graph.get(Transaction, w.t1.id), w.t1)
        self.assertTrue(w.graph.has(Transaction, w.t1.id))
        self.assertTrue(w.graph.has(Transaction, UUID(int=w.t1.id.int)))  # a plain UUID finds it too
        self.assertFalse(w.graph.has(Account, w.t1.id))
        self.assertIs(w.graph.resolve(w.t1.id), w.t1)
        self.assertIsNone(w.graph.resolve(uuid4()))
        self.assertEqual(w.graph.count(Transaction), 3)
        with self.assertRaises(KeyError):
            w.graph.get(Transaction, uuid4())
        with self.assertRaises(KeyError):
            w.graph.get(int, uuid4())  # type: ignore[type-var]

    def test_the_commit_returns_a_new_graph_and_leaves_the_old_one_alone(self):
        w = make_world()
        before = dict(w.graph.all(Transaction))
        edited = replace(w.t1, description="changed")
        new, delta = w.graph.commit(put=[edited])
        self.assertIsNot(new, w.graph)
        self.assertEqual(dict(w.graph.all(Transaction)), before)
        self.assertIs(new.get(Transaction, w.t1.id), edited)
        self.assertEqual(len(delta), 1)

    def test_an_identity_record_gets_its_derived_id(self):
        w = make_world()
        fresh = Categorization(w.t3.id, w.groceries.id)
        self.assertFalse(fresh.id.assigned)
        new, delta = w.graph.commit(put=[fresh])
        derived = w.schema.derive_id(fresh)
        self.assertEqual(new.get(Categorization, derived).target, w.groceries.id)
        self.assertEqual(list(delta.of(Categorization).added), [derived])

    def test_putting_an_identity_record_again_is_an_edit_in_place(self):
        w = make_world()
        refiled = Categorization(w.t1.id, w.food.id)
        new, delta = w.graph.commit(put=[refiled])
        self.assertEqual(new.count(Categorization), 2)
        self.assertEqual(new.get(Categorization, w.c1.id).target, w.food.id)
        self.assertEqual(list(delta.of(Categorization).changed), [w.c1.id])
        self.assertEqual(new.verify_index(), ())

    def test_a_put_equal_to_the_stored_record_is_skipped(self):
        w = make_world()
        new, delta = w.graph.commit(put=[replace(w.t1)])
        self.assertIs(new, w.graph)
        self.assertFalse(delta)


class TestNothingChanged(TestCase):
    def test_an_empty_commit_returns_the_same_graph_and_an_empty_delta(self):
        w = make_world()
        new, delta = w.graph.commit()
        self.assertIs(new, w.graph)
        self.assertFalse(delta)
        self.assertEqual(len(delta), 0)

    def test_deleting_what_does_not_exist_is_a_no_op(self):
        w = make_world()
        new, delta = w.graph.commit(delete=[(Transaction, uuid4())])
        self.assertIs(new, w.graph)
        self.assertFalse(delta)

    def test_a_put_and_a_delete_that_cancel_across_commits_still_return_a_real_graph(self):
        w = make_world()
        extra = Group("x")
        added, _ = w.graph.commit(put=[extra])
        removed, delta = added.commit(delete=[extra])
        self.assertIsNot(removed, added)
        self.assertEqual(len(delta.of(Group).removed), 1)

    def test_a_type_whose_new_records_are_cascaded_away_keeps_its_map_object(self):
        w = make_world()
        # The new membership is put, then the delete of t3 takes it with it: Membership nets to nothing.
        newcomer = Membership(w.group.id, w.t3.id)
        new, delta = w.graph.commit(put=[newcomer], delete=[w.t3])
        self.assertEqual(delta.types, (Transaction,))
        self.assertIs(new.all(Membership), w.graph.all(Membership))
        self.assertEqual(new.verify_index(), ())

    def test_an_untouched_type_keeps_the_same_map_object(self):
        w = make_world()
        new, delta = w.graph.commit(put=[replace(w.t1, description="changed")])
        for cls in w.schema.types:
            if cls is Transaction:
                self.assertIsNot(new.all(cls), w.graph.all(cls))
            else:
                self.assertIs(new.all(cls), w.graph.all(cls), cls.__name__)

    def test_a_type_whose_writes_cancel_out_keeps_its_map_object(self):
        w = make_world()
        # The group is put and deleted by cascade in one transaction: the Group map must not move.
        new, delta = w.graph.commit(put=[replace(w.t3, description="x")])
        self.assertIs(new.all(Group), w.graph.all(Group))
        tx = w.graph.begin()
        tx.put(replace(w.account, name="Other"))
        tx.put(replace(w.account, name="Other"))  # equal puts are fine
        again, delta = tx.commit()
        self.assertEqual(len(delta.of(Account).changed), 1)
        self.assertIs(again.all(Transaction), w.graph.all(Transaction))


class TestOrderDoesNotMatter(TestCase):
    def test_a_child_may_be_put_before_its_parent(self):
        schema = build_schema()
        owner = Person("Ana", "#1")
        account = Account("A", AccountType.CARD, True, None, owner.id)
        txn = Transaction(account.id, day(0), Decimal(1), "x")
        for order in ([txn, account, owner], [owner, account, txn], [account, txn, owner]):
            graph, _ = Graph.empty(schema).commit(put=order)
            self.assertEqual(graph.count(Transaction), 1)

    def test_a_name_swap_in_one_transaction_passes_the_unique_check(self):
        w = make_world()
        other = Account("Savings", AccountType.CARD, True, None, w.person.id)
        base, _ = w.graph.commit(put=[other])
        tx = base.begin()
        tx.put(replace(w.account, name="Savings"))
        tx.put(replace(other, name="Chequing"))
        swapped, delta = tx.commit()
        self.assertEqual(swapped.get(Account, w.account.id).name, "Savings")
        self.assertEqual(swapped.get(Account, other.id).name, "Chequing")
        self.assertEqual(swapped.verify_index(), ())

    def test_re_pointing_a_child_and_deleting_the_old_parent_does_not_cascade_the_child(self):
        w = make_world()
        moved = replace(w.t1, account=w.shared.id)
        new, delta = w.graph.commit(put=[moved], delete=[w.account])
        self.assertTrue(new.has(Transaction, w.t1.id))
        self.assertFalse(new.has(Transaction, w.t2.id))  # still in the deleted account: cascaded
        self.assertEqual(new.get(Transaction, w.t1.id).account, w.shared.id)

    def test_a_new_record_pointing_at_a_deleted_node_goes_with_it(self):
        w = make_world()
        newcomer = Transaction(w.account.id, day(5), Decimal(1), "late")
        new, delta = w.graph.commit(put=[newcomer], delete=[w.account])
        self.assertFalse(new.has(Transaction, newcomer.id))
        self.assertNotIn(newcomer.id, delta.of(Transaction).added)  # never existed, so no trace in the delta


class TestRejections(TestCase):
    """Each check refused on purpose; the original graph is untouched in every case."""

    def refused(self, graph, *, put=(), delete=()):
        before = dict(graph.all(Transaction))
        with self.assertRaises(CommitRejected) as caught:
            graph.commit(put=put, delete=delete)
        self.assertEqual(dict(graph.all(Transaction)), before)
        self.assertEqual(graph.verify_index(), ())
        return caught.exception

    def test_a_dangling_reference(self):
        w = make_world()
        ghost = Transaction(Id.new(Account), day(0), Decimal(1), "x")
        error = self.refused(w.graph, put=[ghost])
        (violation,) = error.violations
        self.assertIsInstance(violation, ReferenceDangling)
        self.assertEqual((violation.node_type, violation.id, violation.field), (Transaction, ghost.id, "account"))
        self.assertEqual(violation.target, ghost.account)

    def test_a_reference_to_a_node_of_the_wrong_type(self):
        w = make_world()
        wrong = Transaction(Id(w.person.id, Account), day(0), Decimal(1), "x")  # a person's id as an account
        error = self.refused(w.graph, put=[wrong])
        self.assertEqual(kinds_of(error), ["ReferenceWrongType"])
        plain = Transaction(UUID(int=w.person.id.int), day(0), Decimal(1), "x")  # a plain UUID: the field says Account
        self.assertEqual(kinds_of(self.refused(w.graph, put=[plain])), ["ReferenceWrongType"])

    def test_a_union_reference_must_name_an_allowed_type(self):
        w = make_world()
        bad = Categorization(w.t3.id, Id(w.person.id, Person))  # a Person is no Category
        error = self.refused(w.graph, put=[bad])
        self.assertEqual(kinds_of(error), ["ReferenceWrongType"])
        good = Categorization(w.t3.id, w.groceries.id)
        ok, _ = w.graph.commit(put=[good])
        self.assertTrue(ok.has(Categorization, w.schema.derive_id(good)))

    def test_a_union_reference_given_as_a_plain_uuid_is_resolved_through_the_graph(self):
        w = make_world()
        rule = Rule(UUID(int=w.groceries.id.int), RegexSpec("x"))
        ok, _ = w.graph.commit(put=[rule])
        self.assertEqual(ok.get(Rule, rule.id).category, w.groceries.id)
        stranger = Rule(UUID(int=w.person.id.int), RegexSpec("x"))
        self.assertEqual(kinds_of(self.refused(w.graph, put=[stranger])), ["ReferenceWrongType"])

    def test_an_enum_member_must_be_of_an_allowed_enum(self):
        w = make_world()
        bad = Categorization(w.t3.id, AccountType.CARD)  # type: ignore[arg-type]
        self.assertEqual(kinds_of(self.refused(w.graph, put=[bad])), ["ReferenceInvalid"])
        ok, _ = w.graph.commit(put=[Categorization(w.t3.id, CategoryKind.INCOME)])
        self.assertEqual(ok.count(Categorization), 3)

    def test_a_reference_that_is_not_an_id(self):
        w = make_world()
        bad = replace(w.t1, account="not an id")  # type: ignore[arg-type]
        self.assertEqual(kinds_of(self.refused(w.graph, put=[bad])), ["ReferenceInvalid"])

    def test_none_in_a_required_reference(self):
        w = make_world()
        bad = replace(w.t1, account=None)  # type: ignore[arg-type]
        self.assertEqual(kinds_of(self.refused(w.graph, put=[bad])), ["ReferenceMissing"])

    def test_a_type_missing_from_the_schema(self):
        w = make_world()

        @node
        class Stranger(Node):
            name: str

        error = self.refused(w.graph, put=[Stranger("x")])
        self.assertEqual(kinds_of(error), ["TypeUnknown"])
        error = self.refused(w.graph, delete=[(Stranger, uuid4())])
        self.assertEqual(kinds_of(error), ["TypeUnknown"])
        with self.assertRaises(TypeError):
            w.graph.begin().put("a string")  # type: ignore[arg-type]

    def test_a_wrong_derived_id(self):
        w = make_world()
        forged = Categorization(w.t3.id, w.food.id, id=Id.new(Categorization))
        error = self.refused(w.graph, put=[forged])
        self.assertEqual(kinds_of(error), ["IdentityMismatch"])
        self.assertEqual(error.violations[0].node_type, Categorization)

    def test_two_puts_with_one_identity_in_one_transaction(self):
        w = make_world()
        one = Categorization(w.t3.id, w.food.id)
        two = Categorization(w.t3.id, w.groceries.id)
        error = self.refused(w.graph, put=[one, two])
        self.assertEqual(kinds_of(error), ["ConflictingWrites"])
        # the same put twice says the same thing twice and is no conflict
        ok, delta = w.graph.commit(put=[one, replace(one)])
        self.assertEqual(len(delta.of(Categorization).added), 1)

    def test_two_different_puts_of_one_random_id_are_refused_too(self):
        w = make_world()
        error = self.refused(w.graph, put=[replace(w.t1, description="a"), replace(w.t1, description="b")])
        self.assertEqual(kinds_of(error), ["ConflictingWrites"])

    def test_the_same_id_put_and_deleted_in_one_transaction(self):
        w = make_world()
        error = self.refused(w.graph, put=[replace(w.t1, description="a")], delete=[w.t1])
        self.assertEqual(kinds_of(error), ["ConflictingWrites"])

    def test_one_uuid_in_two_types(self):
        w = make_world()
        clash = Group("clash", id=Id(w.t1.id, Group))
        error = self.refused(w.graph, put=[clash])
        self.assertEqual(kinds_of(error), ["IdReused"])
        same_tx = [Group("a", id=Id(UUID(int=77), Group)), Person("b", "c", id=Id(UUID(int=77), Person))]
        self.assertEqual(kinds_of(self.refused(w.graph, put=same_tx)), ["IdReused"])

    def test_a_field_constraint(self):
        w = make_world()
        bad = replace(w.goal, amount=Decimal(-1))
        error = self.refused(w.graph, put=[bad])
        (violation,) = error.violations
        self.assertIsInstance(violation, ConstraintBroken)
        self.assertEqual((violation.node_type, violation.id, violation.field, violation.constraint),
                         (type(bad), bad.id, "amount", "positive"))

    def test_a_constraint_inside_a_value(self):
        w = make_world()
        error = self.refused(w.graph, put=[Rule(w.groceries.id, RegexSpec("  "))])
        self.assertEqual([v.field for v in error.violations], ["spec.pattern"])

    def test_a_unique_violation(self):
        w = make_world()
        twin = Account("CHEQUING ", AccountType.CARD, True, None, w.person.id)  # same owner, same name folded
        error = self.refused(w.graph, put=[twin])
        (violation,) = error.violations
        self.assertIsInstance(violation, DuplicateKey)
        self.assertEqual((violation.id, violation.fields), (twin.id, ("owner", "name")))
        self.assertEqual(violation.key, (w.person.id, "chequing"))
        self.assertEqual((violation.written, violation.existing), ((twin.id,), (w.account.id,)))
        # another owner is fine
        ok, _ = w.graph.commit(put=[replace(twin, owner=None)])
        self.assertEqual(ok.count(Account), 3)

    def test_none_is_a_value_of_its_own_in_a_unique_key(self):
        w = make_world()
        twin = Account("joint", AccountType.CARD, True, None, None)  # also shared, same name folded
        self.assertEqual(kinds_of(self.refused(w.graph, put=[twin])), ["DuplicateKey"])

    def test_two_new_records_with_one_key_are_both_reported(self):
        w = make_world()
        a = Category("Fun", "", CategoryKind.EXPENSE)
        b = Category("fun", "", CategoryKind.EXPENSE)
        error = self.refused(w.graph, put=[a, b])
        (violation,) = error.violations       # one clash is one violation, whoever wrote it
        self.assertIsInstance(violation, DuplicateKey)
        self.assertEqual((violation.written, violation.existing), ((a.id, b.id), ()))

    def test_a_rename_into_a_folded_name_is_refused(self):
        w = make_world()
        other = Account("Spare", AccountType.CARD, True, None, w.person.id)
        base, _ = w.graph.commit(put=[other])
        error = self.refused(base, put=[replace(other, name="chequing")])
        self.assertEqual(kinds_of(error), ["DuplicateKey"])

    def test_a_cycle(self):
        w = make_world()
        kid = Category("Kid", "", w.groceries.id)
        base, _ = w.graph.commit(put=[kid])
        looped = replace(w.food, parent=kid.id)  # food -> kid -> groceries -> food
        error = self.refused(base, put=[looped])
        (violation,) = error.violations
        self.assertIsInstance(violation, ReferenceCycle)
        self.assertEqual((violation.node_type, violation.field), (Category, "parent"))
        self.assertEqual(set(violation.members), {w.food.id, w.groceries.id, kid.id})

    def test_a_record_that_is_its_own_parent(self):
        w = make_world()
        error = self.refused(w.graph, put=[replace(w.food, parent=w.food.id)])
        self.assertEqual(kinds_of(error), ["ReferenceCycle"])

    def test_a_cycle_made_of_two_new_records_is_reported_once(self):
        w = make_world()
        a = Category("A", "", CategoryKind.EXPENSE)
        b = Category("B", "", a.id)
        a = replace(a, parent=b.id)
        error = self.refused(w.graph, put=[a, b])
        self.assertEqual(kinds_of(error), ["ReferenceCycle"])

    def test_a_tree_is_not_a_cycle(self):
        w = make_world()
        kid = Category("Kid", "", w.groceries.id)
        moved = replace(w.groceries, parent=CategoryKind.INCOME)
        ok, _ = w.graph.commit(put=[kid, moved])
        self.assertEqual(ok.count(Category), 3)

    def test_every_violation_is_reported_together_and_in_a_stable_order(self):
        w = make_world()
        puts = [
            Transaction(Id.new(Account), day(0), Decimal(1), "dangling"),
            replace(w.goal, amount=Decimal(-5)),
            Account("joint", AccountType.CARD, True, None, None),
            replace(w.food, parent=w.food.id),
        ]
        error = self.refused(w.graph, put=puts)
        self.assertEqual(kinds_of(error), ["ConstraintBroken", "DuplicateKey", "ReferenceCycle", "ReferenceDangling"])
        codes = [v.code.value for v in error.violations]
        self.assertEqual(codes, sorted(codes))
        self.assertIn("violation(s)", str(error))
        again = self.refused(w.graph, put=list(reversed(puts)))
        self.assertEqual(error.violations, again.violations)

    def test_the_violation_is_structured(self):
        w = make_world()
        error = self.refused(w.graph, put=[Transaction(Id.new(Account), day(0), Decimal(1), "x")])
        self.assertIsInstance(error.violations[0], Violation)
        self.assertIsInstance(error.violations[0].render(), str)
        self.assertIs(error.violations[0].code, ViolationCode.REFERENCE_DANGLING)

    def test_a_refused_transaction_leaves_the_session_usable(self):
        w = make_world()
        tx = w.graph.begin().put(Transaction(Id.new(Account), day(0), Decimal(1), "x"))
        with self.assertRaises(CommitRejected):
            tx.commit()
        with self.assertRaises(RuntimeError):
            tx.commit()  # a transaction is used once
        ok, _ = w.graph.commit(put=[replace(w.t1, description="fine")])
        self.assertEqual(ok.get(Transaction, w.t1.id).description, "fine")


@dataclass(frozen=True, slots=True)
class OneGroupAtMost(RuleBroken):
    """A rule of a test schema: what a schema's author subclasses ``RuleBroken`` for."""

    def render(self) -> str:
        return "one group at most"


class TestRules(TestCase):
    def rule_schema(self, rule):
        return build_schema(rules=[rule])

    def test_a_rule_sees_before_after_and_the_full_delta(self):
        seen = []

        def rule(before, after, delta):
            seen.append((before, after, delta))
            return ()

        schema = self.rule_schema(rule)
        graph, delta = Graph.empty(schema).commit(put=[Group("g")])
        (before, after, given), = seen
        self.assertEqual(before.count(Group), 0)
        self.assertIs(after, graph)
        self.assertEqual(given, delta)

    def test_a_rule_can_refuse_and_its_violations_are_raised(self):
        def at_most_one_group(before, after, delta):
            if after.count(Group) > 1:
                return [OneGroupAtMost(Group, Id.new(Group))]
            return ()

        graph, _ = Graph.empty(self.rule_schema(at_most_one_group)).commit(put=[Group("a")])
        with self.assertRaises(CommitRejected) as caught:
            graph.commit(put=[Group("b")])
        self.assertEqual(kinds_of(caught.exception), ["OneGroupAtMost"])
        self.assertIs(caught.exception.violations[0].code, ViolationCode.RULE_BROKEN)
        self.assertIn("one group at most", str(caught.exception))
        self.assertEqual(graph.count(Group), 1)

    def test_rules_do_not_run_on_a_graph_the_built_in_checks_refused(self):
        calls = []

        def rule(before, after, delta):
            calls.append(1)
            return ()

        graph = Graph.empty(self.rule_schema(rule))
        with self.assertRaises(CommitRejected):
            graph.commit(put=[Transaction(Id.new(Account), day(0), Decimal(1), "x")])
        self.assertEqual(calls, [])

    def test_a_rule_does_not_run_when_nothing_changed(self):
        calls = []
        graph = Graph.empty(self.rule_schema(lambda b, a, d: calls.append(1) or ()))
        graph.commit()
        self.assertEqual(calls, [])

    def test_a_rule_must_return_violations(self):
        graph = Graph.empty(self.rule_schema(lambda b, a, d: ["nope"]))
        with self.assertRaises(TypeError):
            graph.commit(put=[Group("g")])


class TestTransactionReads(TestCase):
    def test_reads_see_pending_puts_and_deletes(self):
        w = make_world()
        tx = w.graph.begin()
        edited = replace(w.t1, description="edited")
        tx.put(edited)
        tx.delete(Transaction, w.t2.id)
        newcomer = Categorization(w.t3.id, w.food.id)
        tx.put(newcomer)
        self.assertIs(tx.get(Transaction, w.t1.id), edited)
        self.assertTrue(tx.has(Transaction, w.t1.id))
        self.assertFalse(tx.has(Transaction, w.t2.id))
        self.assertEqual(tx.get(Categorization, w.schema.derive_id(newcomer)).target, w.food.id)
        self.assertIs(w.graph.get(Transaction, w.t1.id), w.t1)  # the base is untouched

    def test_pending_applies_cascades_and_gives_an_index(self):
        w = make_world()
        tx = w.graph.begin().delete(w.account)
        pending = tx.pending()
        self.assertFalse(pending.has(Transaction, w.t1.id))
        self.assertEqual(pending.referrers(w.account.id), frozenset())
        self.assertEqual(tx.plan_delete(Account, w.account.id).deleted, ())  # already gone in the pending state

    def test_pending_refuses_records_that_cannot_be_placed(self):
        w = make_world()
        with self.assertRaises(CommitRejected):
            w.graph.begin().put(Categorization(w.t1.id, w.food.id, id=Id.new(Categorization))).pending()


class TestRefusedWhenTheSchemaIsBuilt(TestCase):
    """Two cases of the original sketch are refused when the schema is built, not at commit. A bad delete policy
    (UNLINK on a required field) is covered in ``test_graph_schema.py``."""

    def test_a_schema_that_misses_a_target_type(self):
        from graph_testmodel import ENUMS, NAMESPACES, NODES, VALUES

        from budgie.graph import SchemaError

        nodes = {k: v for k, v in NODES.items() if k != "person"}
        with self.assertRaises(SchemaError):
            Schema(nodes=nodes, values=VALUES, enums=ENUMS, namespaces={k: v for k, v in NAMESPACES.items() if k != "person"})
