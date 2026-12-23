"""Derived identity: ``uuid5(namespace of the type, canonical JSON of the identity fields)``."""
import json
from unittest import TestCase
from uuid import UUID, uuid5

from graph_testmodel import (
    NAMESPACES, Categorization, Category, CategoryGoal, CategoryKind, Group, GroupGoal, GoalUnit, Membership,
    Person, Transaction, build_schema,
)

from budgie.graph import Id, IdentityMismatch, Node, Ref, Schema, node


@node
class Pair(Node, identity=("first", "second")):
    first: str
    second: str


@node
class Maybe(Node, identity=("label", "owner")):
    label: str | None
    owner: Ref[Thing] | None


@node
class Thing(Node):
    name: str


@node
class Link(Node, identity=("thing", "other")):
    thing: Ref[Thing]
    other: Ref[Thing] | Ref[Gadget] | CategoryKind


@node
class Gadget(Node):
    name: str


PAIR_NS, MAYBE_NS, THING_NS, LINK_NS, GADGET_NS, KIND_NS = (UUID(int=n) for n in range(101, 107))

NODES = {"pair": Pair, "maybe": Maybe, "thing": Thing, "link": Link, "gadget": Gadget}
SPACES = {"pair": PAIR_NS, "maybe": MAYBE_NS, "thing": THING_NS, "link": LINK_NS, "gadget": GADGET_NS,
          "kind": KIND_NS}
SCHEMA = Schema(nodes=NODES, enums={"kind": CategoryKind}, namespaces=SPACES)

G = UUID("11111111-1111-4111-8111-111111111111")
T = UUID("22222222-2222-4222-8222-222222222222")


def expected(namespace: UUID, elements: list) -> UUID:
    return uuid5(namespace, json.dumps(elements, separators=(",", ":"), ensure_ascii=False))


class TestCanonicalForm(TestCase):
    def setUp(self):
        self.schema = build_schema()

    def test_two_references_are_an_array_of_namespace_and_uuid_pairs(self):
        record = Membership(Id(G, Group), Id(T, Transaction))
        text = self.schema.canonical_identity(record)
        self.assertEqual(text, f'[["{NAMESPACES["group"]}","{G}"],["{NAMESPACES["transaction"]}","{T}"]]')
        self.assertEqual(self.schema.derive_id(record),
                         uuid5(NAMESPACES["membership"], text))

    def test_the_id_has_the_kind_of_the_record(self):
        derived = self.schema.derive_id(Membership(Id(G, Group), Id(T, Transaction)))
        self.assertIs(derived.kind, Membership)
        self.assertTrue(derived.assigned)

    def test_an_enum_member_is_the_namespace_of_the_enum_and_the_member_name(self):
        record = CategoryGoal(CategoryKind.EXPENSE, GoalUnit.MONTH)
        self.assertEqual(
            self.schema.canonical_identity(record),
            f'[["{NAMESPACES["category_kind"]}","EXPENSE"]]')  # `per` is not part of the identity

    def test_a_category_target_and_a_kind_target_differ_but_are_stable(self):
        category = Id(T, Category)
        as_category = CategoryGoal(category, GoalUnit.WEEK)
        as_kind = CategoryGoal(CategoryKind.INCOME, GoalUnit.WEEK)
        self.assertEqual(self.schema.canonical_identity(as_category),
                         f'[["{NAMESPACES["category"]}","{T}"]]')
        self.assertNotEqual(self.schema.derive_id(as_category), self.schema.derive_id(as_kind))

    def test_none_is_null(self):
        record = GroupGoal(Id(G, Group), None)
        self.assertEqual(self.schema.canonical_identity(record), f'[["{NAMESPACES["group"]}","{G}"],null]')
        self.assertNotEqual(self.schema.derive_id(record),
                            self.schema.derive_id(GroupGoal(Id(G, Group), GoalUnit.WEEK)))

    def test_it_does_not_depend_on_the_other_fields_or_the_record_id(self):
        a = Categorization(Id(T, Transaction), CategoryKind.EXPENSE, confidence=3.0)
        b = Categorization(Id(T, Transaction), Id(G, Category), source=a.source, id=Id.new(Categorization))
        self.assertEqual(self.schema.derive_id(a), self.schema.derive_id(b))

    def test_a_random_type_has_no_canonical_form(self):
        with self.assertRaisesRegex(ValueError, "no identity"):
            self.schema.derive_id(Person("a", "b"))


class TestStrings(TestCase):
    def test_tuples_cannot_run_together(self):
        self.assertNotEqual(SCHEMA.derive_id(Pair("ab", "c")), SCHEMA.derive_id(Pair("a", "bc")))
        self.assertNotEqual(SCHEMA.derive_id(Pair("a", "")), SCHEMA.derive_id(Pair("", "a")))

    def test_text_is_exact(self):
        self.assertEqual(SCHEMA.canonical_identity(Pair('a"b', "caf\u00e9 ")), '["a\\"b","caf\u00e9 "]')
        self.assertNotEqual(SCHEMA.derive_id(Pair("a", "b")), SCHEMA.derive_id(Pair("A", "b")))
        self.assertNotEqual(SCHEMA.derive_id(Pair("a", "b")), SCHEMA.derive_id(Pair("a ", "b")))

    def test_the_golden_value_is_locked(self):
        # If this changes, every stored derived id changes: that is a migration, never a refactor.
        self.assertEqual(SCHEMA.derive_id(Pair("ab", "c")), expected(PAIR_NS, ["ab", "c"]))
        self.assertEqual(str(SCHEMA.derive_id(Pair("ab", "c"))), "aad9572b-6de9-5d0c-a76f-f1c53177a82b")

    def test_none_and_the_word_null_differ(self):
        thing = Id(T, Thing)
        a = SCHEMA.derive_id(Maybe(None, thing))
        b = SCHEMA.derive_id(Maybe("null", thing))
        c = SCHEMA.derive_id(Maybe(None, None))
        self.assertEqual(len({a, b, c}), 3)
        self.assertEqual(SCHEMA.canonical_identity(Maybe(None, None)), "[null,null]")

    def test_a_lone_surrogate_is_a_clear_error(self):
        with self.assertRaisesRegex(ValueError, "valid Unicode"):
            SCHEMA.derive_id(Pair("\ud800", "x"))


class TestReferenceForms(TestCase):
    def test_a_plain_uuid_in_a_single_target_field_means_the_declared_target(self):
        a = SCHEMA.derive_id(Maybe("x", Id(T, Thing)))
        b = SCHEMA.derive_id(Maybe("x", T))  # type: ignore[arg-type]
        self.assertEqual(a, b)

    def test_a_union_reference_needs_the_kind(self):
        with self.assertRaisesRegex(ValueError, "needs an Id that carries its kind"):
            SCHEMA.derive_id(Link(Id(T, Thing), T))  # type: ignore[arg-type]

    def test_the_kind_in_a_union_changes_the_id_with_the_same_uuid(self):
        as_thing = SCHEMA.derive_id(Link(Id(G, Thing), Id(T, Thing)))
        as_gadget = SCHEMA.derive_id(Link(Id(G, Thing), Id(T, Gadget)))
        self.assertNotEqual(as_thing, as_gadget)

    def test_a_kind_the_field_cannot_hold_is_refused(self):
        with self.assertRaisesRegex(ValueError, "cannot hold"):
            SCHEMA.derive_id(Link(Id(T, Gadget), Id(T, Thing)))  # first field is Ref[Thing] only

    def test_an_enum_member_in_a_union_reference(self):
        text = SCHEMA.canonical_identity(Link(Id(G, Thing), CategoryKind.SAVINGS))
        self.assertEqual(text, f'[["{THING_NS}","{G}"],["{KIND_NS}","SAVINGS"]]')

    def test_a_wrong_enum_is_refused(self):
        with self.assertRaisesRegex(ValueError, "not one of the enums"):
            SCHEMA.derive_id(Link(Id(G, Thing), GoalUnit.WEEK))  # type: ignore[arg-type]

    def test_a_wrong_value_for_a_field(self):
        with self.assertRaisesRegex(ValueError, "expected str"):
            SCHEMA.derive_id(Pair(1, "x"))  # type: ignore[arg-type]


# ---- the same model under other class names: ids must not move -----------------------------------------

@node
class Mug(Node):
    name: str


@node
class Handle(Node, identity=("mug", "label")):
    mug: Ref[Mug]
    label: str


@node
class Cup(Node):  # was "Mug" under another name
    name: str


@node
class Grip(Node, identity=("cup", "label")):  # was "Handle"
    cup: Ref[Cup]
    label: str


class TestRenames(TestCase):
    def schemas(self):
        spaces = {"mug": UUID(int=201), "handle": UUID(int=202)}
        before = Schema(nodes={"mug": Mug, "handle": Handle}, namespaces=spaces)
        after = Schema(nodes={"mug": Cup, "handle": Grip}, namespaces=spaces)
        return before, after

    def test_renaming_classes_keeps_every_derived_id(self):
        before, after = self.schemas()
        raw = UUID(int=5)
        self.assertEqual(before.derive_id(Handle(Id(raw, Mug), "left")), after.derive_id(Grip(Id(raw, Cup), "left")))

    def test_changing_a_namespace_changes_the_id(self):
        before, _ = self.schemas()
        moved = Schema(nodes={"mug": Mug, "handle": Handle}, namespaces={"mug": UUID(int=201), "handle": UUID(int=299)})
        handle = Handle(Id(UUID(int=5), Mug), "left")
        self.assertNotEqual(before.derive_id(handle), moved.derive_id(handle))
        other_target = Schema(nodes={"mug": Mug, "handle": Handle},
                              namespaces={"mug": UUID(int=298), "handle": UUID(int=202)})
        self.assertNotEqual(before.derive_id(handle), other_target.derive_id(handle))

    def test_changing_the_stable_name_does_not_change_the_id(self):
        before, _ = self.schemas()
        renamed = Schema(nodes={"cup": Mug, "grip": Handle}, namespaces={"cup": UUID(int=201), "grip": UUID(int=202)})
        handle = Handle(Id(UUID(int=5), Mug), "left")
        self.assertEqual(before.derive_id(handle), renamed.derive_id(handle))


class TestCompleteAndCheck(TestCase):
    def setUp(self):
        self.schema = build_schema()
        self.record = Membership(Id(G, Group), Id(T, Transaction))

    def test_complete_fills_in_the_derived_id(self):
        done = self.schema.complete(self.record)
        self.assertTrue(done.id.assigned)
        self.assertEqual(done.id, self.schema.derive_id(self.record))
        self.assertEqual((done.group, done.transaction), (self.record.group, self.record.transaction))
        self.assertIs(self.schema.complete(done), done)

    def test_complete_refuses_an_id_that_disagrees(self):
        wrong = Membership(Id(G, Group), Id(T, Transaction), id=Id.new(Membership))
        with self.assertRaisesRegex(ValueError, "disagrees"):
            self.schema.complete(wrong)

    def test_complete_leaves_a_random_id_type_alone(self):
        person = Person("a", "b")
        self.assertIs(self.schema.complete(person), person)

    def test_check_id_reports_a_wrong_or_missing_id(self):
        self.assertIsNone(self.schema.check_id(self.schema.complete(self.record)))
        unassigned = self.schema.check_id(self.record)
        self.assertIsInstance(unassigned, IdentityMismatch)
        self.assertEqual((unassigned.node_type, unassigned.expected), (Membership, self.schema.derive_id(self.record)))
        wrong = Membership(Id(G, Group), Id(T, Transaction), id=Id.new(Membership))
        self.assertEqual(self.schema.check_id(wrong).expected, self.schema.derive_id(self.record))
        self.assertIsNone(self.schema.check_id(Person("a", "b")))
