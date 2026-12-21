"""The compiled id derivation gives exactly the reference derivation's ids and errors (design 3.2, phase 1 part 3)."""
import random
from unittest import TestCase
from uuid import UUID, uuid5

from graph_testmodel import (
    NAMESPACES, Categorization, CategoryKind, CategoryGoal, GoalUnit, Group, GroupGoal, Membership, Transaction,
    Category, build_schema,
)
from test_graph_identity import (
    G, SCHEMA, T, Gadget, Link, Maybe, Pair, Thing,
)

from budgie.graph import Id
from budgie.graph.identity import derive_id_reference

#: Characters that json escapes or that could trip a hand-written encoder.
ALPHABET = ['"', "\\", "/", "'", "\n", "\r", "\t", "\b", "\f", "\x00", "\x01", "\x1f", "\x7f", " ", "a", "Z", "0",
            "\u00e9", "\u00df", "\u0130", "\u2028", "\u2029", "\u4e2d", "\U0001f426", "\ufeff", "\u200b", "\\u0041"]


def text(rng: random.Random) -> str:
    return "".join(rng.choice(ALPHABET) for _ in range(rng.randint(0, 12)))


class TestFastEqualsReference(TestCase):
    def same(self, schema, record):
        fast, slow = schema.derive_id(record), derive_id_reference(schema, record)
        self.assertEqual(fast, slow, schema.canonical_identity(record))
        self.assertIs(fast.kind, slow.kind)
        self.assertEqual(fast.int, slow.int)
        self.assertIsInstance(fast, Id)

    def test_strings_with_quotes_backslashes_non_ascii_and_control_characters(self):
        rng = random.Random(20261221)
        for _ in range(3000):
            self.same(SCHEMA, Pair(text(rng), text(rng)))

    def test_optional_text_and_references_of_every_kind(self):
        rng = random.Random(7)
        for _ in range(1500):
            owner = rng.choice([None, Id(UUID(int=rng.getrandbits(128)), Thing), UUID(int=rng.getrandbits(128))])
            self.same(SCHEMA, Maybe(rng.choice([None, text(rng)]), owner))

    def test_union_references_and_enum_members(self):
        rng = random.Random(11)
        for _ in range(1500):
            thing = Id(UUID(int=rng.getrandbits(128)), Thing)
            other = rng.choice([Id(UUID(int=rng.getrandbits(128)), Thing), Id(UUID(int=rng.getrandbits(128)), Gadget),
                                rng.choice(list(CategoryKind))])
            self.same(SCHEMA, Link(thing, other))

    def test_the_test_schema_types(self):
        schema = build_schema()
        rng = random.Random(3)
        for _ in range(1000):
            group = Id(UUID(int=rng.getrandbits(128)), Group)
            transaction = Id(UUID(int=rng.getrandbits(128)), Transaction)
            category = Id(UUID(int=rng.getrandbits(128)), Category)
            target = rng.choice([category, *CategoryKind])
            for record in (Membership(group, transaction), Categorization(transaction, target),
                           CategoryGoal(target, rng.choice(list(GoalUnit))),
                           GroupGoal(group, rng.choice([None, *GoalUnit]))):
                self.same(schema, record)

    def test_the_hash_matches_uuid5_in_its_version_and_variant_bits(self):
        text_form = SCHEMA.canonical_identity(Pair("x", "y"))
        derived = SCHEMA.derive_id(Pair("x", "y"))
        self.assertEqual(derived, uuid5(UUID(int=101), text_form))
        self.assertEqual((derived.version, derived.variant), (5, "specified in RFC 4122"))

    def test_the_other_fields_and_the_record_id_do_not_matter(self):
        a = Categorization(Id(T, Transaction), CategoryKind.EXPENSE, confidence=3.0)
        b = Categorization(Id(T, Transaction), Id(G, Category), id=Id.new(Categorization))
        self.assertEqual(build_schema().derive_id(a), build_schema().derive_id(b))

    def test_a_bad_record_raises_the_same_error_as_the_reference(self):
        schema = build_schema()
        bad = [
            Membership(Id(G, Transaction), Id(T, Transaction)),            # wrong kind
            Membership(Id(G, Group), CategoryKind.INCOME),                  # an enum where only a node may go
            CategoryGoal(GoalUnit.WEEK, GoalUnit.MONTH),                    # an enum the field cannot hold
            CategoryGoal(UUID(int=5), GoalUnit.MONTH),                      # a plain UUID in a union field
            GroupGoal(Id(G, Group), "week"),                                # not an enum member
        ]
        for record in bad:
            with self.subTest(record=record):
                with self.assertRaises(ValueError) as slow:
                    derive_id_reference(schema, record)
                with self.assertRaises(ValueError) as fast:
                    schema.derive_id(record)
                self.assertEqual(str(fast.exception), str(slow.exception))
        for record in (Pair(1, "x"), Pair("\ud800", "x")):  # type: ignore[arg-type]
            with self.subTest(record=record):
                with self.assertRaises(ValueError) as slow:
                    derive_id_reference(SCHEMA, record)
                with self.assertRaises(ValueError) as fast:
                    SCHEMA.derive_id(record)
                self.assertEqual(str(fast.exception), str(slow.exception))

    def test_the_golden_id_comes_out_of_the_fast_path(self):
        # ``Schema.derive_id`` is the fast path; the reference gives the same locked value.
        self.assertEqual(str(derive_id_reference(SCHEMA, Pair("ab", "c"))), "aad9572b-6de9-5d0c-a76f-f1c53177a82b")
        self.assertEqual(str(SCHEMA.derive_id(Pair("ab", "c"))), "aad9572b-6de9-5d0c-a76f-f1c53177a82b")


class TestIdFromInt(TestCase):
    def test_it_equals_the_slow_constructor_and_carries_the_kind(self):
        rng = random.Random(5)
        for _ in range(200):
            number = rng.getrandbits(128)
            fast = Id.from_int(number, Thing)
            self.assertEqual(fast, Id(UUID(int=number), Thing))
            self.assertIs(fast.kind, Thing)
            self.assertEqual(hash(fast), hash(UUID(int=number)))
            self.assertEqual(str(fast), str(UUID(int=number)))

    def test_it_refuses_a_number_out_of_range(self):
        with self.assertRaises(ValueError):
            Id.from_int(1 << 128, Thing)
        with self.assertRaises(ValueError):
            Id.from_int(-1, Thing)
