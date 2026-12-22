"""A node class may restate ``id`` as its first, required, positional field, so existing constructors keep their shape.

``Account(account_id, name)`` is how the ledger's records have always been built; the kernel's own convention is a
keyword-only ``id``. Restating it is allowed only in the first place and without a default, because anything else
would hide the record's identifier or change what ``Account(x)`` means. The encoder and decoder must follow the
restated field: the decoder builds a record with ``cls(*values, id=...)``, which would clash with a positional id.
"""
from dataclasses import fields
from typing import Any
from unittest import TestCase
from uuid import UUID, uuid4

from budgie.graph import Graph, Id, Node, Ref, Schema, node
from budgie.graph.encoding import codec_of


@node
class Shop(Node):
    """A record that restates ``id`` first (a positional field), as the ledger's records do."""

    id: Any  # type: ignore[assignment]
    name: str


@node
class Visit(Node, identity=("shop", "day")):
    """A derived-id record with the restated id first, and the other fields positional after it."""

    id: Any  # type: ignore[assignment]
    shop: Ref[Shop]
    day: str


SCHEMA = Schema(nodes={"shop": Shop, "visit": Visit},
                namespaces={"shop": UUID(int=0x51), "visit": UUID(int=0x52)})


class TestDeclaring(TestCase):
    def test_id_may_be_the_first_positional_field(self):
        shop = Shop(uuid4(), "corner")
        self.assertIsInstance(shop.id, Id)
        self.assertIs(shop.id.kind, Shop)
        self.assertEqual("id", fields(Shop)[0].name)
        self.assertFalse(fields(Shop)[0].kw_only)

    def test_the_id_may_still_be_given_by_keyword(self):
        known = uuid4()
        self.assertEqual(known, Shop(id=known, name="x").id)

    def test_a_record_built_without_a_meaningful_id_gets_one(self):
        # The placeholder a caller passes for "no id yet" is replaced like the keyword-only default would be.
        shop = Shop(Id.unassigned(Shop), "corner")
        self.assertTrue(shop.id.assigned)

    def test_id_must_come_first(self):
        with self.assertRaisesRegex(TypeError, "'id' is reserved"):
            @node
            class Late(Node):
                name: str
                id: Any  # type: ignore[assignment]

    def test_id_may_not_have_a_default(self):
        with self.assertRaisesRegex(TypeError, "'id' is reserved"):
            @node
            class Defaulted(Node):
                id: Any = None  # type: ignore[assignment]
                name: str = ""

    def test_the_keyword_only_id_is_still_the_default(self):
        @node
        class Plain(Node):
            name: str

        self.assertTrue(fields(Plain)[0].kw_only)
        self.assertEqual("plain", Plain("plain").name)


class TestInAGraph(TestCase):
    def test_commit_and_read_back(self):
        shop = Shop(uuid4(), "corner")
        graph, _ = Graph.empty(SCHEMA).commit(put=[shop])
        self.assertEqual(shop, graph.get(Shop, shop.id))

    def test_a_derived_id_type_with_the_restated_id_is_completed(self):
        shop = Shop(uuid4(), "corner")
        visit = Visit(Id.unassigned(Visit), shop.id, "mon")
        graph, _ = Graph.empty(SCHEMA).commit(put=[shop, visit])
        (stored,) = [graph.get(Visit, each) for each in graph.all(Visit)]
        self.assertEqual(SCHEMA.derive_id(stored), stored.id)
        self.assertEqual(("mon",), (stored.day,))

    def test_load_and_commit_agree(self):
        shop = Shop(uuid4(), "corner")
        visits = [Visit(Id.unassigned(Visit), shop.id, day) for day in ("mon", "tue")]
        loaded = Graph.load(SCHEMA, [shop, *visits])
        committed, _ = Graph.empty(SCHEMA).commit(put=[shop, *visits])
        self.assertEqual(loaded.index.snapshot(), committed.index.snapshot())
        loaded.verify_index()


class TestEncoding(TestCase):
    def test_the_decoder_does_not_pass_the_id_twice(self):
        codec = codec_of(SCHEMA)
        shop = Shop(uuid4(), "corner")
        again = codec.decode("shop", str(shop.id), codec.encode(shop))
        self.assertEqual(shop, again)
        self.assertEqual(shop.id, again.id)

    def test_a_derived_record_round_trips(self):
        codec = codec_of(SCHEMA)
        shop = Shop(uuid4(), "corner")
        graph, _ = Graph.empty(SCHEMA).commit(put=[shop, Visit(Id.unassigned(Visit), shop.id, "mon")])
        (visit,) = [graph.get(Visit, each) for each in graph.all(Visit)]
        self.assertEqual(visit, codec.decode("visit", str(visit.id), codec.encode(visit)))


class TestSettlingTheId(TestCase):
    """``Node.__post_init__`` returns early for an id that is already settled; every other case is as before."""

    def test_an_assigned_id_of_the_kind_is_kept_as_the_very_same_object(self):
        given = Id.new(Shop)
        self.assertIs(given, Shop(given, "a").id)

    def test_a_plain_uuid_is_given_the_kind(self):
        plain = uuid4()
        made = Shop(plain, "a")
        self.assertIsInstance(made.id, Id)
        self.assertEqual((plain.int, Shop), (made.id.int, made.id.kind))

    def test_an_id_of_another_kind_is_refused(self):
        with self.assertRaises(TypeError):
            Shop(Id.new(Visit), "a")

    def test_the_placeholder_of_a_derived_type_stays_unassigned_until_the_schema_fills_it_in(self):
        shop = Shop(uuid4(), "a")
        visit = Visit(Id.unassigned(Visit), shop.id, "mon")
        self.assertFalse(visit.id.assigned)
        self.assertTrue(SCHEMA.complete(visit).id.assigned)

    def test_what_is_not_an_id_is_refused(self):
        with self.assertRaises(TypeError):
            Shop("not an id", "a")
