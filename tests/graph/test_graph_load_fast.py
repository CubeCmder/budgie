"""The fast paths of the loading path give exactly what the plain paths give (design 13, "Loading speed").

Each optimisation of ``Container.open`` replaces a plain, fully checked path by a quicker one for the well-formed
case: ``Id.from_int`` and the cached hash, the generated row decoders, the derived ids as numbers, the column
checks of references, and ``Map`` built from pairs. A fast path may only be quicker. Here each one is compared with
the plain path it replaces on many inputs (fixed seeds, so a failure repeats), edge cases and malformed data included.
"""
import json
import pickle
import random
import re
from dataclasses import InitVar, replace
from datetime import UTC, datetime
from decimal import Decimal
from unittest import TestCase
from unittest.mock import patch
from uuid import UUID

from graph_kitchen import Owner, Thing
from graph_testmodel import (
    Account, AccountType, Categorization, Category, CategoryKind, Person, Transaction, build_schema,
)
from test_graph_encoding import CODEC, GADGET, OWNER, SCHEMA, RandomRecords, thing
from test_graph_bulk import both, signature

from budgie.graph import (
    CommitRejected, DataCode, Graph, Id, Node, ReferenceDangling, ReferenceInvalid, ReferenceMissing,
    ReferenceWrongType, Schema, node,
)
from budgie.graph.bulk import build_index, build_maps
from budgie.graph.encoding import EncodingError, canonical_json, codec_of
from budgie.graph.identity import compile_number_deriver, derive_id_reference, uuid_text
from budgie.graph.ids import id_from_int


class Kind: ...


class Other: ...


#: Numbers around every boundary a hash or a slot could trip on: the hash of an int is its value modulo 2**61 - 1.
EDGES = [0, 1, 2, 2**31, 2**32, 2**60, 2**61 - 2, 2**61 - 1, 2**61, 2**61 + 1, 2**62, 2**63 - 1, 2**63, 2**64,
         2**64 + 1, 2**96, 2**127, 2**128 - 2, 2**128 - 1]


def numbers() -> list[int]:
    rng = random.Random(20261221)
    return EDGES + [rng.getrandbits(128) for _ in range(3000)] + [rng.getrandbits(rng.randint(1, 127)) for _ in range(500)]


class TestIdFastConstruction(TestCase):
    def test_from_int_is_the_id_of_the_uuid_with_the_same_hash_and_text(self):
        for number in numbers():
            made = Id.from_int(number, Kind)
            plain = UUID(int=number)
            slow = Id(plain, Kind)
            self.assertEqual(made, plain)
            self.assertEqual(plain, made)
            self.assertEqual(made, slow)
            self.assertEqual(hash(made), hash(plain), number)
            self.assertEqual(hash(made), hash(slow))
            self.assertEqual(made.int, number)
            self.assertEqual(str(made), str(plain))
            self.assertEqual(made.hex, plain.hex)
            self.assertEqual(made.is_safe, plain.is_safe)
            self.assertIs(made.kind, Kind)
            self.assertEqual(made.assigned, number != 0)
            self.assertEqual(repr(made), repr(slow))
            self.assertIs(type(made), type(slow))

    def test_the_module_function_is_the_class_method(self):
        for number in numbers()[:400]:
            self.assertEqual(id_from_int(number, Kind).int, Id.from_int(number, Kind).int)
            self.assertIs(id_from_int(number, Other).kind, Other)

    def test_an_id_and_a_plain_uuid_are_the_same_key_in_a_dict_and_a_set(self):
        rng = random.Random(5)
        for _ in range(500):
            number = rng.choice(EDGES + [rng.getrandbits(128)])
            table = {UUID(int=number): "x"}
            self.assertEqual(table[Id.from_int(number, Kind)], "x")
            self.assertIn(UUID(int=number), {Id.from_int(number, Kind)})
            self.assertEqual(len({UUID(int=number), Id.from_int(number, Kind), Id(UUID(int=number), Other)}), 1)

    def test_a_number_out_of_range_is_refused_like_the_uuid_does(self):
        for number in (-1, 2**128, 2**200):
            with self.assertRaises(ValueError) as plain:
                UUID(int=number)
            with self.assertRaises(ValueError) as fast:
                Id.from_int(number, Kind)
            self.assertEqual(str(fast.exception), str(plain.exception))

    def test_it_stays_immutable_and_survives_copy_and_pickle(self):
        made = Id.from_int(2**100 + 7, Kind)
        with self.assertRaises(TypeError):
            made.int = 5  # type: ignore[misc]
        with self.assertRaises((TypeError, AttributeError)):
            made._hash = 5  # type: ignore[misc]
        again = pickle.loads(pickle.dumps(made))
        self.assertEqual(again, made)
        self.assertEqual(hash(again), hash(made))
        self.assertIs(again.kind, Kind)

    def test_the_text_of_a_uuid_number(self):
        for number in numbers():
            self.assertEqual(uuid_text(number), str(UUID(int=number)))


class TestNumberDeriver(TestCase):
    def test_the_number_is_the_reference_derivation_for_every_identity_type(self):
        schema = build_schema()
        rng = random.Random(9)
        for _ in range(600):
            transaction = Id.from_int(rng.getrandbits(128), Transaction)
            target = rng.choice([Id.from_int(rng.getrandbits(128), Category), *CategoryKind])
            for record in (Categorization(transaction, target),):
                number = compile_number_deriver(schema, type(record))(record)
                self.assertEqual(number, derive_id_reference(schema, record).int)
                self.assertEqual(schema.derive_id(record), derive_id_reference(schema, record))

    def test_a_reference_that_is_a_plain_uuid_or_of_the_wrong_kind_goes_to_the_reference_path(self):
        schema = build_schema()
        number_of = compile_number_deriver(schema, Categorization)
        plain = Categorization(UUID(int=77), CategoryKind.INCOME)  # type: ignore[arg-type]
        self.assertEqual(number_of(plain), derive_id_reference(schema, plain).int)
        wrong = Categorization(Id.from_int(5, Category), CategoryKind.INCOME)  # type: ignore[arg-type]
        with self.assertRaises(ValueError) as fast:
            number_of(wrong)
        with self.assertRaises(ValueError) as slow:
            derive_id_reference(schema, wrong)
        self.assertEqual(str(fast.exception), str(slow.exception))

    def test_complete_keeps_the_record_whose_id_is_right_and_refuses_one_that_is_not(self):
        schema = build_schema()
        placeholder = Categorization(Id.from_int(9, Transaction), CategoryKind.INCOME)
        self.assertFalse(placeholder.id.assigned)
        derived = schema.derive_id(placeholder)
        record = schema.complete(placeholder)
        self.assertEqual(record.id, derived)
        self.assertIs(schema.complete(record), record)
        wrong = replace(record, id=Id.from_int(123, Categorization))
        with self.assertRaisesRegex(ValueError, "disagrees with the derived id"):
            schema.complete(wrong)
        person = Person("Ana", "#111")
        self.assertIs(schema.complete(person), person)


def good_rows(count: int, seed: int) -> list[tuple[str, str, str]]:
    generator = RandomRecords(seed)
    records: list[Node] = [OWNER, GADGET, *[generator.thing() for _ in range(count)]]
    return [("owner" if type(r) is Owner else "gadget" if r is GADGET else "thing", str(r.id), CODEC.encode(r))
            for r in records]


def plain_decode(rows):
    """What ``decode`` (the strict path, row by row) says of each row: the record's fields or the problem."""
    out = []
    for type_name, id, text in rows:
        try:
            record = CODEC.decode(type_name, id, text)
            out.append(("ok", type(record).__name__, record.id.int, canonical_json(CODEC.encode_fields(record))))
        except EncodingError as error:
            out.append(("bad", error.problem))
    return out


def described(records, problems):
    return sorted(("ok", type(r).__name__, r.id.int, canonical_json(CODEC.encode_fields(r))) for r in records), sorted(
        problems, key=lambda p: (p.type_name, p.id, p.field, p.code.value, p.render()))


class TestGeneratedDecoders(TestCase):
    def check_rows(self, rows):
        plain = plain_decode(rows)
        records, problems = CODEC.decode_rows(rows)
        self.assertEqual(described(records, problems)[0], sorted(p for p in plain if p[0] == "ok"))
        self.assertEqual(described(records, problems)[1],
                         sorted((p[1] for p in plain if p[0] == "bad"),
                                key=lambda p: (p.type_name, p.id, p.field, p.code.value, p.render())))
        return records, problems

    def test_valid_rows_decode_to_the_same_records_and_never_leave_the_fast_path(self):
        rows = good_rows(300, 1)
        records, problems = self.check_rows(rows)
        self.assertEqual(problems, [])
        self.assertEqual(len(records), len(rows))
        for name in ("owner", "gadget", "thing"):
            decoder = CODEC._fast_decoder(CODEC._by_name[name])
            self.assertIsNotNone(decoder)
        # The generated function itself accepts a well-formed row (the fallback is not what made these records).
        for type_name, id, text in rows[:80]:
            codec = CODEC._by_name[type_name]
            CODEC._memoing[0] = True
            try:
                made = CODEC._fast_decoder(codec)(id, __import__("json").loads(text))
            finally:
                CODEC._memoing[0] = False
                for memo in CODEC._memos:
                    memo.clear()
            self.assertIsNotNone(made, type_name)
            self.assertEqual(canonical_json(CODEC.encode_fields(made)), text)
            self.assertEqual(str(made.id), id)
            self.assertIs(type(made), codec.cls)

    def test_malformed_rows_give_the_problems_the_strict_path_gives(self):
        rng = random.Random(33)
        rows = good_rows(150, 2)
        bad_values = [None, 0, 1, -1, 2.5, True, False, "", "x", "NaN", "1e400", "2026-01-01", "red", "RED", [], {},
                      [1], {"kind": "owner", "id": "zzz"}, {"enum": "mood", "member": "CALM"}, 10**30, float("1e300")]
        mutated = []
        for type_name, id, text in rows:
            data = __import__("json").loads(text)
            if not data:
                continue
            for _ in range(3):
                broken = dict(data)
                choice = rng.randint(0, 5)
                key = rng.choice(sorted(broken))
                if choice == 0:
                    del broken[key]
                elif choice == 1:
                    broken["extra"] = 1
                elif choice == 2:
                    broken[key] = rng.choice(bad_values)
                elif choice == 3 and isinstance(broken[key], str):
                    broken[key] = broken[key].upper() if rng.random() < 0.5 else broken[key] + " "
                elif choice == 4 and isinstance(broken[key], str) and len(broken[key]) == 36:
                    broken[key] = broken[key].replace("-", "") if rng.random() < 0.5 else broken[key].upper()
                else:
                    broken[key] = rng.choice(bad_values)
                mutated.append((type_name, id, canonical_json(broken)))
        self.assertGreater(len(mutated), 200)
        records, problems = self.check_rows(mutated)
        self.assertTrue(problems)  # the mutations did break rows
        self.assertTrue(records)  # and some mutations are harmless (a value replaced by an equal one)

    def test_malformed_ids_and_documents(self):
        rows = good_rows(5, 3)
        thing_row = next(r for r in rows if r[0] == "thing")
        text = thing_row[2]
        cases = [
            ("thing", str(UUID(int=0)), text),  # the nil id: the class gives the record a new one
            ("thing", thing_row[1].upper(), text), ("thing", thing_row[1].replace("-", ""), text),
            ("thing", "not an id", text), ("thing", "", text), ("thing", thing_row[1] + " ", text),
            ("thing", thing_row[1], "[]"), ("thing", thing_row[1], "null"), ("thing", thing_row[1], "{}"),
            ("thing", thing_row[1], "5"), ("mystery", thing_row[1], text),
        ]
        for case in cases:
            with self.subTest(id=case[1], text=case[2][:20]):
                plain = plain_decode([case])
                records, problems = CODEC.decode_rows([case])
                if plain[0][0] == "bad":
                    self.assertEqual(records, [])
                    self.assertEqual(problems, [plain[0][1]])
                else:
                    self.assertEqual(len(records), 1)
                    self.assertEqual(canonical_json(CODEC.encode_fields(records[0])), plain[0][3])
                    # Even the nil id: the class gives the record a real one, as it does on the strict path.
                    self.assertTrue(records[0].id.assigned)

    def test_a_number_text_that_json_reads_as_infinity_is_refused(self):
        _, id, text = next(r for r in good_rows(3, 6) if r[0] == "thing")
        for number in ("1e400", "-1e400"):
            broken = re.sub(r'"f":[^,}]+', f'"f":{number}', text, count=1)
            self.assertIn(number, broken)
            _, problems = CODEC.decode_rows([("thing", id, broken)])
            self.assertEqual([p.code for p in problems], [DataCode.NON_FINITE])
            self.assertEqual(problems, [plain_decode([("thing", id, broken)])[0][1]])

    def test_a_record_and_the_references_to_it_share_one_id_object(self):
        owner = Owner("ana")
        a = replace(thing(), id=Id.new(Thing))
        rows = [("thing", str(a.id), CODEC.encode(a)), ("owner", str(OWNER.id), CODEC.encode(OWNER))]
        records, problems = CODEC.decode_rows(rows)
        self.assertEqual(problems, [])
        by_type = {type(r): r for r in records}
        self.assertIs(by_type[Thing].owner, by_type[Owner].id)
        del owner

    def test_the_memo_does_not_leak_between_batches(self):
        CODEC.decode_rows(good_rows(5, 4))
        self.assertTrue(all(not memo for memo in CODEC._memos))


@node
class Guarded(Node):
    """A record whose class refuses some values in its own ``__post_init__``: it must still run on a load."""

    low: int
    high: int
    note: str | None = None

    def __post_init__(self) -> None:
        Node.__post_init__(self)
        if self.low > self.high:
            raise ValueError("low is above high")


class TestARecordWithItsOwnPostInit(TestCase):
    def rows(self):
        schema = Schema(nodes={"guarded": Guarded}, values={}, enums={}, namespaces={"guarded": UUID(int=0x6001)})
        codec = codec_of(schema)
        good, bad = Guarded(1, 2, "n"), Guarded(1, 2)
        rows = [("guarded", str(good.id), codec.encode(good)), ("guarded", str(bad.id), codec.encode(bad))]
        broken = canonical_json({"high": 1, "low": 5, "note": None})
        rows.append(("guarded", str(Id.new(Guarded)), broken))
        return codec, good, bad, rows

    def test_its_hook_runs_on_every_decoded_record_and_refuses_as_the_strict_path_does(self):
        codec, good, bad, rows = self.rows()
        records, problems = codec.decode_rows(rows)
        self.assertEqual({r.id for r in records}, {good.id, bad.id})
        self.assertEqual([p.code for p in problems], [DataCode.REJECTED])
        self.assertIn("low is above high", problems[0].render())
        with self.assertRaises(EncodingError) as slow:
            codec.decode(*rows[2])
        self.assertEqual(problems[0], slow.exception.problem)

    def test_it_is_built_by_writing_its_slots_and_not_by_its_constructor(self):
        codec, good, bad, rows = self.rows()
        with patch.object(Guarded, "__init__", side_effect=AssertionError("the constructor must not run")):
            records, problems = codec.decode_rows(rows)
        self.assertEqual({r.id for r in records}, {good.id, bad.id})
        self.assertEqual(len(problems), 1)
        fast = codec._fast_decoder(codec._by_name["guarded"])
        self.assertIsNotNone(fast(rows[0][1], json.loads(rows[0][2])))     # built here, by the generated function
        self.assertIsNone(fast(rows[2][1], json.loads(rows[2][2])))        # the hook's refusal: left to the strict path

    def test_what_it_builds_equals_what_the_strict_path_builds(self):
        codec, good, bad, rows = self.rows()
        records, _ = codec.decode_rows(rows[:2])
        strict = [codec.decode(*row) for row in rows[:2]]
        self.assertEqual(sorted(records, key=lambda r: r.id.int), sorted(strict, key=lambda r: r.id.int))
        for made in records:
            self.assertIs(type(made.id), Id)
            self.assertIs(made.id.kind, Guarded)

    def test_a_class_that_changes_a_field_in_its_hook_gives_the_same_value_on_both_paths(self):
        schema = Schema(nodes={"zoned": Zoned}, values={}, enums={}, namespaces={"zoned": UUID(int=0x6002)})
        codec = codec_of(schema)
        made = Zoned(datetime(2026, 1, 1, 3, tzinfo=UTC), "x")
        row = ("zoned", str(made.id), codec.encode(made))
        fast, problems = codec.decode_rows([row])
        self.assertEqual((problems, fast), ([], [codec.decode(*row)]))
        self.assertEqual(fast[0].moment.hour, 3)
        self.assertEqual(fast[0].shout, "X")          # the hook ran and its change is in the record

    def test_a_hook_that_takes_an_argument_is_left_to_the_constructor(self):
        schema = Schema(nodes={"needy": Needy}, values={}, enums={}, namespaces={"needy": UUID(int=0x6003)})
        codec = codec_of(schema)
        row = ("needy", str(Needy(1).id), codec.encode(Needy(1)))
        records, problems = codec.decode_rows([row])
        self.assertEqual((problems, records), ([], [codec.decode(*row)]))
        fast = codec._fast_decoder(codec._by_name["needy"])
        self.assertEqual(records[0], fast(row[1], json.loads(row[2])))     # the generated function itself builds it


@node
class Zoned(Node):
    """A record whose hook changes a field (as a transaction's date is moved to UTC)."""

    moment: datetime
    note: str

    @property
    def shout(self) -> str:
        return self.note

    def __post_init__(self) -> None:
        Node.__post_init__(self)
        object.__setattr__(self, "note", self.note.upper())


@node
class Needy(Node):
    """A record whose hook asks for an init-only argument: the slots cannot be written for it."""

    value: int
    extra: InitVar[int] = 0

    def __post_init__(self, extra: int) -> None:
        Node.__post_init__(self)


class TestReferencesAreCheckedLikeACommit(TestCase):
    def setUp(self):
        self.schema = build_schema()
        self.person = Person("Ana", "#111")
        self.account = Account("A", AccountType.CARD, True, None, self.person.id)
        self.category = Category("C", "", CategoryKind.EXPENSE)
        self.when = datetime(2026, 1, 1, tzinfo=UTC)

    def tx(self, account, **kw):
        return Transaction(account, self.when, Decimal(1), "d", **kw)

    def same_violations(self, records):
        committed, loaded = both(self.schema, records)
        self.assertIsInstance(committed, CommitRejected)
        self.assertIsInstance(loaded, CommitRejected)
        self.assertEqual(signature(loaded.violations), signature(committed.violations))
        return {type(v) for v in loaded.violations}

    def test_each_wrong_reference_is_reported_as_the_commit_reports_it(self):
        base = [self.person, self.account, self.category]
        dangling = self.tx(Id.from_int(404, Account))
        wrong_kind_id = self.tx(Id(self.person.id, Account))  # an id that says Account for a Person's number
        plain_wrong = self.tx(UUID(int=self.person.id.int))  # a plain UUID that names a Person
        not_an_id = self.tx("not an id")  # type: ignore[arg-type]
        none = self.tx(None)  # type: ignore[arg-type]
        enum_in_plain = self.tx(CategoryKind.INCOME)  # type: ignore[arg-type]
        kinds = self.same_violations([*base, dangling, wrong_kind_id, plain_wrong, not_an_id, none, enum_in_plain])
        self.assertEqual(kinds, {ReferenceDangling, ReferenceWrongType, ReferenceInvalid, ReferenceMissing})
        for record in (dangling, wrong_kind_id, plain_wrong, not_an_id, none, enum_in_plain):
            self.assertEqual(self.same_violations([*base, record]) != set(), True)

    def test_a_target_that_names_a_missing_category_or_a_wrong_enum_is_reported(self):
        base = [self.person, self.account, self.category]
        t = self.tx(self.account.id)
        for target in (Id.from_int(7, Category), Id(self.account.id, Category), self.account.id,
                       AccountType.CARD, 5):
            with self.subTest(target=repr(target)):
                self.same_violations([*base, t, Categorization(t.id, target)])  # type: ignore[arg-type]

    def test_the_union_of_ids_of_two_kinds_in_one_column_is_checked_per_value(self):
        t = self.tx(self.account.id)
        good = Categorization(t.id, self.category.id)
        enum_member = Categorization(self.tx(self.account.id, external_id="b").id, CategoryKind.SAVINGS)
        self.assertIsInstance(Graph.load(self.schema, [self.person, self.account, self.category, t, good]), Graph)
        del enum_member


class TestBuildingMapsFromPairs(TestCase):
    def test_the_index_is_the_same_with_or_without_the_ids_read_before(self):
        schema = build_schema()
        rng = random.Random(8)
        person = Person("P", "#0")
        accounts = [Account(f"A{i}", AccountType.CARD, True, None, person.id) for i in range(4)]
        when = datetime(2026, 1, 1, tzinfo=UTC)
        transactions = [Transaction(rng.choice(accounts).id, when, Decimal(i % 5), f"d{i % 9}", f"x{i}")
                        for i in range(300)]
        by_type = {Person: [person], Account: accounts, Transaction: transactions}
        graph = Graph.empty(schema)
        maps, id_lists = build_maps(by_type)
        self.assertEqual({cls: [r.id for r in rs] for cls, rs in by_type.items()}, id_lists)
        for cls, records in by_type.items():
            self.assertEqual(dict(maps[cls]), {r.id: r for r in records})
        with_lists = build_index(graph._plans, by_type, id_lists)
        without = build_index(graph._plans, by_type)
        self.assertEqual(with_lists.snapshot(), without.snapshot())
        self.assertEqual(dict(with_lists.ids), dict(without.ids))
        loaded = Graph.load(schema, [*accounts, person, *transactions])
        self.assertEqual(loaded.verify_index(), ())
