"""``Id[T]``: a UUID that carries its kind."""
import copy
import pickle
from unittest import TestCase
from uuid import UUID, uuid4

from budgie.graph import Id


class Account: ...
class Person: ...


class TestId(TestCase):
    def test_equality_and_hash_are_the_uuids(self):
        raw = uuid4()
        made = Id(raw, Account)
        self.assertEqual(made, raw)
        self.assertEqual(raw, made)
        self.assertEqual(hash(made), hash(raw))
        # Another kind with the same UUID is the same key: kinds are metadata, never part of equality.
        self.assertEqual(made, Id(raw, Person))

    def test_it_is_a_key_of_a_uuid_keyed_map(self):
        raw = uuid4()
        table = {raw: "x"}
        self.assertEqual(table[Id(raw, Account)], "x")
        self.assertIn(raw, {Id(raw, Account): 1})

    def test_it_carries_its_kind(self):
        self.assertIs(Id.new(Account).kind, Account)
        self.assertIsInstance(Id.new(Account), UUID)

    def test_new_ids_are_random(self):
        self.assertNotEqual(Id.new(Account), Id.new(Account))

    def test_it_can_be_built_from_text(self):
        raw = uuid4()
        self.assertEqual(Id(str(raw), Account), raw)

    def test_it_is_immutable(self):
        made = Id.new(Account)
        with self.assertRaises(TypeError):
            made.int = 5  # type: ignore[misc]
        with self.assertRaises((TypeError, AttributeError)):
            made._kind = Person  # type: ignore[misc]
        self.assertIs(made.kind, Account)

    def test_the_repr_names_the_kind_and_the_uuid(self):
        raw = UUID("12345678-1234-4234-8234-123456789abc")
        self.assertEqual(repr(Id(raw, Account)), "Id[Account](12345678-1234-4234-8234-123456789abc)")

    def test_unassigned_is_the_nil_uuid(self):
        placeholder = Id.unassigned(Account)
        self.assertFalse(placeholder.assigned)
        self.assertTrue(Id.new(Account).assigned)
        self.assertIs(placeholder.kind, Account)

    def test_pickle_and_copy_keep_the_kind(self):
        made = Id.new(Account)
        for clone in (pickle.loads(pickle.dumps(made)), copy.copy(made), copy.deepcopy(made)):
            self.assertEqual(clone, made)
            self.assertIs(clone.kind, Account)
