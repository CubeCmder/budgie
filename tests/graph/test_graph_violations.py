"""The kernel's violations: each class arises from a real commit or load with the right facts, a clash is one violation
with every holder, and a sentence is made from the violation's own fields (never from a graph)."""
import gc
import typing
import weakref
from dataclasses import FrozenInstanceError, replace
from decimal import Decimal
from unittest import TestCase
from uuid import UUID, uuid4

from graph_testmodel import (
    Account, AccountType, Categorization, Category, CategoryGoal, CategoryKind, Group, GoalUnit, Person, Transaction,
)
from graph_world import day, make_world

from budgie.graph import (
    CommitRejected, ConflictingWrites, ConstraintBroken, DataCode, DeleteRestricted, DuplicateKey, Graph, Id,
    IdentityMismatch, IdReused, KernelViolation, Node, ReferenceCycle, ReferenceDangling, ReferenceInvalid,
    ReferenceMissing, ReferenceWrongType, RuleBroken, TypeUnknown, Violation, ViolationCode, WriteConflict, node,
)
from budgie.graph import violations as kernel_violations
from budgie.graph.encoding import DataProblem
from budgie.utils.errors import Violation as ViolationProtocol


def refused(graph: Graph, *, put=(), delete=()) -> CommitRejected:
    """The refusal of a commit that must be refused."""
    with TestCase().assertRaises(CommitRejected) as caught:
        graph.commit(put=put, delete=delete)
    return caught.exception


class TestEveryClassArisesWithItsFacts(TestCase):
    def test_reference_missing(self):
        w = make_world()
        bad = replace(w.t1, account=None)  # type: ignore[arg-type]
        (violation,) = refused(w.graph, put=[bad]).violations
        self.assertEqual(violation, ReferenceMissing(Transaction, w.t1.id, "account"))
        self.assertEqual(violation.render(), "Transaction.account is required and holds None")

    def test_reference_dangling(self):
        w = make_world()
        ghost = Transaction(Id.new(Account), day(0), Decimal(1), "x")
        (violation,) = refused(w.graph, put=[ghost]).violations
        self.assertEqual(violation, ReferenceDangling(Transaction, ghost.id, "account", ghost.account))
        self.assertEqual(violation.render(), f"Transaction.account points at {ghost.account}, which does not exist")

    def test_reference_wrong_type_names_the_type_found(self):
        w = make_world()
        wrong = Transaction(Id(w.person.id, Account), day(0), Decimal(1), "x")
        (violation,) = refused(w.graph, put=[wrong]).violations
        self.assertEqual(violation, ReferenceWrongType(Transaction, wrong.id, "account", wrong.account, Person))
        self.assertIn("a Person", violation.render())

    def test_reference_invalid_for_a_value_that_is_no_id_and_for_a_member_not_allowed(self):
        w = make_world()
        (text,) = refused(w.graph, put=[replace(w.t1, account="nope")]).violations  # type: ignore[arg-type]
        self.assertEqual(text, ReferenceInvalid(Transaction, w.t1.id, "account", "nope"))
        self.assertIn("'nope', which is not an id", text.render())
        bad = Categorization(w.t3.id, AccountType.CARD)  # type: ignore[arg-type]
        (member,) = refused(w.graph, put=[bad]).violations
        self.assertEqual(member.value, AccountType.CARD)
        self.assertIn("cannot hold the member", member.render())

    def test_constraint_broken_with_and_without_a_field(self):
        w = make_world()
        bad = replace(w.goal, amount=Decimal(-1))
        (violation,) = refused(w.graph, put=[bad]).violations
        self.assertEqual((violation.field, violation.constraint, violation.node_type, violation.id),
                         ("amount", "positive", CategoryGoal, bad.id))
        self.assertTrue(violation.render().startswith("CategoryGoal.amount "))

    def test_reference_cycle_names_the_record_that_closes_it_and_every_member(self):
        w = make_world()
        (violation,) = refused(w.graph, put=[replace(w.food, parent=w.groceries.id)]).violations
        self.assertIsInstance(violation, ReferenceCycle)
        self.assertEqual((violation.node_type, violation.field), (Category, "parent"))
        self.assertEqual(set(violation.members), {w.food.id, w.groceries.id})
        self.assertIn("closes a cycle through 2 record(s)", violation.render())

    def test_delete_restricted_names_the_referrer_the_field_and_the_target(self):
        from graph_smallmodel import Book, Shelf, build_small
        shelf = Shelf("s")
        book = Book("b", shelf.id)
        graph, _ = Graph.empty(build_small()).commit(put=[shelf, book])
        (violation,) = refused(graph, delete=[shelf]).violations
        self.assertEqual(violation, DeleteRestricted(Book, book.id, "shelf", shelf.id))
        self.assertIn("forbids deleting it", violation.render())

    def test_identity_mismatch_says_what_it_expected(self):
        w = make_world()
        forged = Categorization(w.t3.id, w.food.id, id=Id.new(Categorization))
        (violation,) = refused(w.graph, put=[forged]).violations
        self.assertEqual(violation, IdentityMismatch(Categorization, forged.id, w.schema.derive_id(forged)))
        self.assertTrue(violation.is_misuse)

    def test_id_reused_names_the_other_type_stored_or_written(self):
        w = make_world()
        stored = Group("clash", id=Id(w.t1.id, Group))
        (violation,) = refused(w.graph, put=[stored]).violations
        self.assertEqual(violation, IdReused(Group, stored.id, Transaction))
        same_tx = [Group("a", id=Id(UUID(int=77), Group)), Person("b", "c", id=Id(UUID(int=77), Person))]
        (violation,) = refused(w.graph, put=same_tx).violations
        self.assertEqual((violation.node_type, violation.other_type), (Person, Group))

    def test_conflicting_writes_says_which_of_the_two(self):
        w = make_world()
        (twice,) = refused(w.graph, put=[replace(w.t1, description="a"), replace(w.t1, description="b")]).violations
        self.assertEqual(twice, ConflictingWrites(Transaction, w.t1.id, WriteConflict.DIFFERENT_PUTS))
        (both,) = refused(w.graph, put=[replace(w.t1, description="a")], delete=[w.t1]).violations
        self.assertEqual(both, ConflictingWrites(Transaction, w.t1.id, WriteConflict.PUT_AND_DELETE))
        self.assertNotEqual(twice.render(), both.render())

    def test_type_unknown(self):
        w = make_world()

        @node
        class Stranger(Node):
            name: str

        stranger = Stranger("x")
        (violation,) = refused(w.graph, put=[stranger]).violations
        self.assertEqual(violation, TypeUnknown(Stranger, stranger.id))
        self.assertIn("Stranger is not a node type", violation.render())

    def test_the_same_violations_come_from_a_load(self):
        w = make_world()
        records = [r for cls in w.schema.types for r in w.graph.all(cls).values()]
        records.append(Transaction(Id.new(Account), day(0), Decimal(1), "lost"))
        with self.assertRaises(CommitRejected) as caught:
            Graph.load(w.schema, records)
        self.assertEqual({type(v) for v in caught.exception.violations}, {ReferenceDangling})


class TestADuplicateKeyIsOneViolationWithEveryHolder(TestCase):
    def setUp(self):
        self.w = make_world()

    def test_one_clash_with_two_written_and_one_existing_holder(self):
        w = self.w
        first = Account("CHEQUING ", AccountType.CARD, True, None, w.person.id)
        second = Account(" chequing", AccountType.CARD, True, None, w.person.id)
        (violation,) = refused(w.graph, put=[first, second]).violations
        self.assertIsInstance(violation, DuplicateKey)
        self.assertEqual(violation.written, (first.id, second.id))    # in the order the commit wrote them
        self.assertEqual(violation.existing, (w.account.id,))
        self.assertEqual(violation.holders, (w.account.id, first.id, second.id))
        self.assertEqual(violation.id, first.id)
        self.assertEqual((violation.fields, violation.key), (("owner", "name"), (w.person.id, "chequing")))

    def test_the_order_written_is_the_order_given_not_an_order_of_ids(self):
        w = self.w
        records = [Account("x", AccountType.CARD, True, None, w.person.id) for _ in range(6)]
        for order in (records, list(reversed(records))):
            (violation,) = refused(w.graph, put=order).violations
            self.assertEqual(violation.written, tuple(r.id for r in order))

    def test_two_clashes_are_two_violations(self):
        w = self.w
        puts = [Account("Spare", AccountType.CARD, True, None, w.person.id),
                Account("SPARE", AccountType.CARD, True, None, w.person.id),
                Category("Fun", "", CategoryKind.EXPENSE), Category("fun", "", CategoryKind.EXPENSE)]
        violations = refused(w.graph, put=puts).violations
        self.assertEqual(sorted(v.node_type.__name__ for v in violations), ["Account", "Category"])
        self.assertTrue(all(isinstance(v, DuplicateKey) and len(v.written) == 2 for v in violations))

    def test_a_put_equal_to_the_stored_record_is_not_a_write(self):
        w = self.w
        twin = Account("chequing", AccountType.CARD, True, None, w.person.id)
        (violation,) = refused(w.graph, put=[w.account, twin]).violations     # the first changes nothing
        self.assertEqual((violation.written, violation.existing), ((twin.id,), (w.account.id,)))

    def test_a_rename_into_a_name_that_another_record_is_given_up_in_the_same_commit_is_no_clash(self):
        w = self.w
        other = Account("Spare", AccountType.CARD, True, None, w.person.id)
        base, _ = w.graph.commit(put=[other])
        swapped, _ = base.commit(put=[replace(other, name="Chequing"), replace(w.account, name="Spare")])
        self.assertEqual(swapped.get(Account, other.id).name, "Chequing")

    def test_the_sentence_names_up_to_three_other_holders(self):
        w = self.w
        records = [Account("x", AccountType.CARD, True, None, w.person.id) for _ in range(6)]
        (violation,) = refused(w.graph, put=records).violations
        text = violation.render()
        self.assertIn("is already held by", text)
        self.assertTrue(text.endswith("and more"))
        others = [each for each in violation.holders if each != violation.id]
        self.assertEqual([str(each) in text for each in others], [True, True, True, False, False])


class TestARenderUsesOnlyItsOwnFields(TestCase):
    def test_a_sentence_is_the_same_after_the_graph_is_gone(self):
        w = make_world()
        ghost = Transaction(Id.new(Account), day(0), Decimal(1), "x")
        twin = Account("chequing", AccountType.CARD, True, None, w.person.id)
        error = refused(w.graph, put=[ghost, twin])
        sentences = [v.render() for v in error.violations]
        text = str(error)
        reference = weakref.ref(w.graph)
        del w
        gc.collect()
        self.assertIsNone(reference())          # nothing the violations hold keeps the graph alive
        self.assertEqual([v.render() for v in error.violations], sentences)
        self.assertEqual(str(error), text)

    def test_a_violation_built_by_hand_renders_with_no_graph_at_all(self):
        some = UUID(int=5)
        self.assertEqual(ReferenceDangling(Group, some, "owner", UUID(int=6)).render(),
                         f"Group.owner points at {UUID(int=6)}, which does not exist")
        self.assertEqual(IdentityMismatch(Group, some, None).render(), "Group: the record has no id")
        self.assertEqual(TypeUnknown(Group, some).render(), "Group is not a node type of this schema")

    def test_violations_are_frozen_and_hold_no_reference_to_a_record(self):
        w = make_world()
        (violation,) = refused(w.graph, put=[Transaction(Id.new(Account), day(0), Decimal(1), "x")]).violations
        with self.assertRaises(FrozenInstanceError):
            violation.field = "other"  # type: ignore[misc]
        for value in (violation.node_type, violation.id, violation.field, violation.target):
            self.assertNotIsInstance(value, Node)


class TestTheProtocol(TestCase):
    def concrete(self) -> list[type]:
        """Every class a commit can raise, taken from the closed union (so a new one is covered at once)."""
        return list(typing.get_args(KernelViolation))

    def test_every_class_has_a_code_of_its_own_and_every_code_has_a_class(self):
        classes = [cls for cls in self.concrete() if cls is not RuleBroken]
        self.assertEqual({cls.code for cls in classes} | {RuleBroken.code}, set(ViolationCode))
        self.assertEqual(len({cls.code for cls in classes}), len(classes))

    def test_the_union_lists_every_violation_class_of_the_module(self):
        defined = {obj for obj in vars(kernel_violations).values()
                   if isinstance(obj, type) and issubclass(obj, Violation) and obj is not Violation}
        self.assertEqual(set(self.concrete()), defined)

    def test_only_what_cannot_be_placed_is_a_misuse(self):
        misuse = {cls for cls in self.concrete() if cls.is_misuse}
        self.assertEqual(misuse, {IdentityMismatch, IdReused, ConflictingWrites, TypeUnknown})

    def test_instances_satisfy_the_protocol_of_the_layer_above_without_importing_it(self):
        import ast
        import inspect
        source = inspect.getsource(kernel_violations)
        imported = {node.module for node in ast.walk(ast.parse(source)) if isinstance(node, ast.ImportFrom)}
        self.assertFalse({m for m in imported if m and m.startswith("budgie.utils")})
        w = make_world()
        (violation,) = refused(w.graph, put=[Transaction(Id.new(Account), day(0), Decimal(1), "x")]).violations
        self.assertIsInstance(violation, ViolationProtocol)

    def test_a_raw_data_problem_follows_the_same_protocol(self):
        problem = DataProblem(DataCode.MISSING_FIELD, "thing", "abc", "i", "the field 'i' is missing")
        self.assertIsInstance(problem, ViolationProtocol)
        self.assertIs(problem.code, DataCode.MISSING_FIELD)
        self.assertEqual(problem.render(), "thing abc.i: the field 'i' is missing")
        self.assertEqual(str(problem), problem.render())

    def test_a_rule_that_yields_something_that_is_not_a_violation_is_a_bug(self):
        from graph_testmodel import build_schema
        graph = Graph.empty(build_schema(rules=[lambda before, after, delta: ["a sentence"]]))
        with self.assertRaises(TypeError):
            graph.commit(put=[Group("g")])

    def test_an_abstract_violation_cannot_be_made(self):
        with self.assertRaises(TypeError):
            Violation(Group, uuid4())  # type: ignore[abstract]
        with self.assertRaises(TypeError):
            RuleBroken(Group, uuid4())  # type: ignore[abstract]
