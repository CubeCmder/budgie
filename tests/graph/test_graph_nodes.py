"""Node declarations: construction, class keywords, and what describe_node reads."""
import dataclasses
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from unittest import TestCase
from uuid import uuid4

from graph_testmodel import (
    Account, AccountType, Category, CategoryKind, Group, Membership, Person, Transaction,
)

from budgie.graph import (
    Id, Node, Ref, SchemaError, UniqueKey, describe_node, describe_value, field, node, norm, positive,
)
from budgie.graph import fieldtypes as ft


class TestConstruction(TestCase):
    def test_positional_construction(self):
        owner = Person("Ann", "#fff")
        self.assertEqual((owner.name, owner.color), ("Ann", "#fff"))
        account = Account("Main", AccountType.CHEQUING, True, None, owner.id)
        self.assertEqual(account.owner, owner.id)

    def test_a_random_id_is_made_and_has_the_kind(self):
        person = Person("Ann", "#fff")
        self.assertIsInstance(person.id, Id)
        self.assertIs(person.id.kind, Person)
        self.assertTrue(person.id.assigned)
        self.assertNotEqual(person.id, Person("Ann", "#fff").id)

    def test_an_explicit_id_is_kept_and_a_plain_uuid_is_given_its_kind(self):
        raw = uuid4()
        person = Person("Ann", "#fff", id=raw)
        self.assertEqual(person.id, raw)
        self.assertIs(person.id.kind, Person)

    def test_an_id_of_another_kind_is_refused(self):
        with self.assertRaises(TypeError):
            Person("Ann", "#fff", id=Id.new(Account))
        with self.assertRaises(TypeError):
            Person("Ann", "#fff", id="not an id")  # type: ignore[arg-type]

    def test_the_record_is_frozen_and_slotted(self):
        person = Person("Ann", "#fff")
        with self.assertRaises(dataclasses.FrozenInstanceError):
            person.name = "Bo"  # type: ignore[misc]
        self.assertFalse(hasattr(person, "__dict__"))

    def test_replace_keeps_the_id(self):
        person = Person("Ann", "#fff")
        self.assertEqual(dataclasses.replace(person, name="Bo").id, person.id)

    def test_an_identity_type_starts_unassigned(self):
        membership = Membership(Id.new(Group), Id.new(Transaction))
        self.assertFalse(membership.id.assigned)
        self.assertIs(membership.id.kind, Membership)

    def test_equal_fields_and_ids_are_equal_records(self):
        raw = uuid4()
        self.assertEqual(Person("A", "b", id=raw), Person("A", "b", id=raw))
        self.assertEqual(hash(Person("A", "b", id=raw)), hash(Person("A", "b", id=raw)))


class TestDeclaration(TestCase):
    def test_fields_exclude_the_id_and_keep_the_order(self):
        self.assertEqual([f.name for f in describe_node(Transaction).fields],
                         ["account", "date", "amount", "description", "external_id"])

    def test_it_reads_identity_unique_and_defaults(self):
        decl = describe_node(Account)
        self.assertEqual(decl.identity, ())
        (key,) = decl.unique
        self.assertEqual(key.fields, ("owner", "name"))
        self.assertEqual(key.parts[1].normalizer.key, "casefold_strip.v1")
        self.assertIsNone(key.parts[0].normalizer)
        self.assertEqual(describe_node(Membership).identity, ("group", "transaction"))
        self.assertTrue(decl.field("owner").on_delete is not None)
        self.assertFalse(describe_node(Transaction).field("amount").has_default)
        self.assertTrue(describe_node(Transaction).field("external_id").has_default)

    def test_the_unique_key_normalizes_and_keeps_none(self):
        (key,) = describe_node(Account).unique
        a = Account("  MAIN ", AccountType.CARD, True, None, None)
        b = Account("main", AccountType.CHEQUING, False, None, None)
        self.assertEqual(key.of(a), key.of(b))
        self.assertEqual(key.of(a), (None, "main"))
        owner = Id.new(Person)
        self.assertNotEqual(key.of(Account("main", AccountType.CARD, True, None, owner)), key.of(b))

    def test_the_bucket_union_is_read(self):
        parent = describe_node(Category).field("parent").type
        self.assertEqual(parent, ft.RefType((Category,), (CategoryKind,)))

    def test_the_decl_is_cached(self):
        self.assertIs(describe_node(Person), describe_node(Person))

    def test_a_value_type_is_read(self):
        from graph_testmodel import AmountLimit
        self.assertEqual([f.name for f in describe_value(AmountLimit).fields], ["minimum", "maximum"])


class TestErrors(TestCase):
    def test_unannotated_or_undecorated_classes(self):
        class Plain(Node):
            a: int = 0

        with self.assertRaises(SchemaError):
            describe_node(Plain)  # never passed through @node: not a dataclass

    def test_a_node_cannot_subclass_a_node(self):
        with self.assertRaisesRegex(TypeError, "flat"):
            class Child(Person):
                pass

    def test_id_is_reserved(self):
        with self.assertRaises(TypeError):
            @node
            class Bad(Node):
                id: int = 0

    def test_identity_must_name_fields_of_the_allowed_kinds(self):
        @node
        class Num(Node, identity=("number",)):
            number: int

        @node
        class Missing(Node, identity=("nope",)):
            a: str

        @node
        class Twice(Node, identity=("a", "a")):
            a: str

        @node
        class Dec(Node, identity=("a",)):
            a: Decimal

        for cls, text in ((Num, "Num.number: an identity field must be"), (Missing, "'nope'"),
                          (Twice, "twice"), (Dec, "Dec.a: an identity field must be")):
            with self.subTest(cls=cls.__name__), self.assertRaisesRegex(SchemaError, text):
                describe_node(cls)

    def test_identity_accepts_refs_enums_str_and_none(self):
        @node
        class Fine(Node, identity=("a", "b", "c", "d")):
            a: Ref[Person]
            b: AccountType
            c: str
            d: AccountType | None

        self.assertEqual(describe_node(Fine).identity, ("a", "b", "c", "d"))

    def test_unique_errors(self):
        @node
        class NoField(Node, unique=[("nope",)]):
            a: str

        @node
        class NormOnInt(Node, unique=[(norm("n", "casefold_strip"),)]):
            n: int

        @node
        class UnknownNorm(Node, unique=[(norm("a", "shout"),)]):
            a: str

        for cls, text in ((NoField, "'nope'"), (NormOnInt, "NormOnInt.n: a normalizer applies to str"),
                          (UnknownNorm, "unknown normalizer 'shout'")):
            with self.subTest(cls=cls.__name__), self.assertRaisesRegex(SchemaError, text):
                describe_node(cls)

    def test_keywords_are_checked_when_the_class_is_written(self):
        for keyword in ({"identity": "name"}, {"unique": ["name"]}, {"unique": [(lambda r: r.name,)]},
                        {"unique": [()]}):
            with self.subTest(keyword=keyword), self.assertRaises(TypeError):
                type("Bad", (Node,), {}, **keyword)

    def test_an_unresolvable_annotation_names_the_class(self):
        @node
        class Dangling(Node):
            a: Nonexistent  # type: ignore[name-defined]  # noqa: F821

        with self.assertRaisesRegex(SchemaError, "Dangling"):
            describe_node(Dangling)

    def test_ref_override_on_a_plain_field_is_refused(self):
        from budgie.graph import OnDelete, ref

        @node
        class Odd(Node):
            a: str = ref(on_delete=OnDelete.CASCADE, default="")

        with self.assertRaisesRegex(SchemaError, "Odd.a: ref"):
            describe_node(Odd)

    def test_a_value_type_with_a_reference_is_refused(self):
        @dataclass(frozen=True)
        class Holds:
            owner: Ref[Person]

        with self.assertRaisesRegex(SchemaError, "holds no references"):
            describe_value(Holds)

    def test_the_default_is_still_a_dataclass_default(self):
        @node
        class WithDefault(Node):
            amount: Decimal = field(check=positive, default=Decimal(3))

        self.assertEqual(WithDefault().amount, Decimal(3))
        self.assertEqual(Transaction(Id.new(Account), datetime(2026, 1, 1), Decimal(1), "x").external_id, None)
