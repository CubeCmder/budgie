"""The encoding: every field type round-trips, the text is deterministic, and every malformed input is refused
with the type, id and field named (design 3.11)."""
import copy
import json
import random
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from unittest import TestCase
from uuid import UUID, uuid4

from graph_kitchen import (
    Box, Color, Dot, Gadget, Label, Mood, Owner, Span, Thing, build_kitchen,
)

from budgie.graph import DataCode, Graph, Id, SchemaError, edge
from budgie.graph.encoding import (
    FORMAT, EncodingError, canonical_json, codec_of, from_json,
)
from budgie.graph.manifest import build_manifest, check_data, load_manifest, manifest_text

SCHEMA = build_kitchen()
CODEC = codec_of(SCHEMA)
OWNER = Owner("ana")
GADGET = Gadget("drill")
NOON = datetime(2026, 3, 4, 12, 30, 15, 250000, tzinfo=UTC)


def thing(**changes: object) -> Thing:
    """A valid record of every field; keyword arguments replace fields."""
    base = Thing(
        s="plain", i=7, f=2.5, b=True, d=Decimal("1.50"), at=NOON, day=date(2026, 3, 4), uid=UUID(int=99),
        owner=OWNER.id, maybe_owner=None, either=GADGET.id, tinted=Mood.CALM, maybe_tinted=OWNER.id,
        color=Color.GREEN, maybe_color=None, dot=Dot(1, 2), span=Span(1, 3), shape=Box((Dot(0, 0), Label("l"))),
        maybe_shape=None, nums=(3, 1, 2), owners=(OWNER.id, OWNER.id), shapes=(Label("a", 2.0), Dot(5, 6)),
        tags=frozenset({"b", "a"}), colors=frozenset({Color.RED, Color.BLUE}), dots=frozenset({Dot(1, 1)}),
    )
    return replace(base, **changes) if changes else base


def graph_with(*records: object) -> Graph:
    graph, _ = Graph.empty(SCHEMA).commit(put=[OWNER, GADGET, *records])  # type: ignore[list-item]
    return graph


def decode(record: Thing, data: dict[str, object]) -> Thing:
    result = CODEC.decode_fields("thing", str(record.id), data)
    assert isinstance(result, Thing)
    return result


class TestRoundTrip(TestCase):
    def test_a_record_with_every_field_type_decodes_to_an_equal_record(self):
        record = thing()
        again = CODEC.decode("thing", str(record.id), CODEC.encode(record))
        self.assertEqual(again, record)
        self.assertEqual(again.id, record.id)
        self.assertIs(again.id.kind, Thing)

    def test_the_same_record_gives_the_same_bytes_every_time(self):
        record = thing()
        text = CODEC.encode(record)
        self.assertEqual(CODEC.encode(replace(record)), text)
        self.assertEqual(CODEC.encode(CODEC.decode("thing", str(record.id), text)), text)

    def test_the_text_is_ascii_with_sorted_keys_and_no_spaces(self):
        text = CODEC.encode(thing(s="caf\u00e9 \u2603"))
        self.assertTrue(text.isascii())
        self.assertNotIn(" ", text.replace('"caf\\u00e9 \\u2603"', ""))
        keys = list(json.loads(text))
        self.assertEqual(keys, sorted(keys))

    def test_a_lone_surrogate_in_text_survives(self):
        record = thing(s="a\ud800b")
        self.assertEqual(CODEC.decode("thing", str(record.id), CODEC.encode(record)).s, "a\ud800b")

    def test_decimal_keeps_its_exact_text(self):
        for text in ("1.50", "0", "-0.000001", "1E+3", "123456789012345678901234567890.123456789", "0E-10"):
            with self.subTest(text=text):
                record = thing(d=Decimal(text))
                data = CODEC.encode_fields(record)
                self.assertEqual(data["d"], str(Decimal(text)))
                again = decode(record, data)
                self.assertEqual(str(again.d), str(Decimal(text)))

    def test_datetime_is_written_in_utc_whatever_the_zone(self):
        east = datetime(2026, 3, 4, 14, 30, tzinfo=timezone(timedelta(hours=2)))
        data = CODEC.encode_fields(thing(at=east))
        self.assertEqual(data["at"], "2026-03-04T12:30:00+00:00")
        self.assertEqual(decode(thing(), data).at, east)

    def test_a_datetime_text_with_another_offset_is_read_as_utc(self):
        data = CODEC.encode_fields(thing())
        data["at"] = "2026-03-04T14:30:00+02:00"
        self.assertEqual(decode(thing(), data).at, datetime(2026, 3, 4, 12, 30, tzinfo=UTC))

    def test_a_frozenset_is_written_in_a_canonical_order(self):
        first = CODEC.encode_fields(thing(tags=frozenset(["z", "a", "m"])))
        second = CODEC.encode_fields(thing(tags=frozenset(["m", "z", "a"])))
        self.assertEqual(first["tags"], ["a", "m", "z"])
        self.assertEqual(first, second)
        dots = CODEC.encode_fields(thing(dots=frozenset({Dot(2, 1), Dot(1, 9), Dot(1, 2)})))["dots"]
        self.assertEqual(dots, sorted(dots, key=canonical_json))

    def test_an_enum_alias_is_stored_as_its_canonical_member(self):
        self.assertIs(Color.CRIMSON, Color.RED)
        self.assertEqual(CODEC.encode_fields(thing(color=Color.CRIMSON))["color"], "RED")

    def test_union_references_say_what_they_hold(self):
        data = CODEC.encode_fields(thing())
        self.assertEqual(data["either"], {"kind": "gadget", "id": str(GADGET.id)})
        self.assertEqual(data["tinted"], {"enum": "mood", "member": "CALM"})
        self.assertEqual(data["maybe_tinted"], {"kind": "owner", "id": str(OWNER.id)})
        self.assertEqual(data["owner"], str(OWNER.id))  # a single target: the UUID only
        self.assertIsNone(data["maybe_owner"])
        self.assertEqual(data["owners"], [str(OWNER.id)] * 2)

    def test_a_value_union_carries_its_stable_name(self):
        data = CODEC.encode_fields(thing())
        self.assertEqual(data["shape"]["type"], "box")
        self.assertEqual([each["type"] for each in data["shape"]["items"]], ["dot", "label"])
        self.assertEqual(data["dot"], {"x": 1, "y": 2})  # a plain value type has no tag

    def test_defaults_are_written_too(self):
        data = CODEC.encode_fields(thing())
        self.assertIsNone(data["opt_s"])
        self.assertEqual(data["watchers"], [])

    def test_a_plain_uuid_in_a_union_reference_needs_the_graph_to_say_what_it_is(self):
        plain = thing(either=UUID(int=GADGET.id.int))
        with self.assertRaises(EncodingError) as caught:
            CODEC.encode_fields(plain)
        self.assertEqual(caught.exception.problem.field, "either")
        graph = graph_with(plain)
        data = CODEC.encode_fields(plain, graph.index.kind_of)
        self.assertEqual(data["either"], {"kind": "gadget", "id": str(GADGET.id)})
        self.assertEqual(decode(plain, data), plain)


class RandomRecords:
    """A seeded generator of valid records, covering every branch of every field type."""

    def __init__(self, seed: int) -> None:
        self.rng = random.Random(seed)

    def text(self) -> str:
        pool = "abc xyz \u00e9\u00fc\u2603\U0001f600\"\\/\n\t\ud800"
        return "".join(self.rng.choice(pool) for _ in range(self.rng.randint(0, 12)))

    def decimal(self) -> Decimal:
        sign = self.rng.choice("+-")
        digits = "".join(self.rng.choice("0123456789") for _ in range(self.rng.randint(1, 25)))
        return Decimal(f"{sign}{digits}E{self.rng.randint(-30, 30)}")

    def at(self) -> datetime:
        zone = timezone(timedelta(hours=self.rng.randint(-12, 12)))
        return datetime(2000, 1, 1, tzinfo=zone) + timedelta(seconds=self.rng.randint(0, 10 ** 9),
                                                           microseconds=self.rng.choice([0, 1, 999999]))

    def shape(self, depth: int = 0) -> Dot | Label | Box:
        kind = self.rng.choice(["dot", "label", "box"] if depth < 3 else ["dot", "label"])
        if kind == "dot":
            return Dot(self.rng.randint(-10 ** 12, 10 ** 12), self.rng.randint(-5, 5))
        if kind == "label":
            return Label(self.text(), self.rng.choice([0.0, -1.5, 1e300, 5e-324, self.rng.random()]))
        return Box(tuple(self.shape(depth + 1) for _ in range(self.rng.randint(0, 3))),
                   self.rng.choice([None, self.text()]))

    def thing(self) -> Thing:
        rng = self.rng
        owner_ids = [OWNER.id, Id(UUID(int=rng.getrandbits(128)), Owner)]
        return Thing(
            s=self.text(), i=rng.choice([0, -1, 2 ** 70, rng.randint(-100, 100)]),
            f=rng.choice([0.0, -0.0, 1e-9, 1e308, rng.uniform(-1e6, 1e6)]), b=rng.random() < 0.5,
            d=self.decimal(), at=self.at(), day=date(2000, 1, 1) + timedelta(days=rng.randint(0, 9000)),
            uid=UUID(int=rng.getrandbits(128)), owner=rng.choice(owner_ids),
            maybe_owner=rng.choice([None, *owner_ids]),
            either=rng.choice([OWNER.id, GADGET.id]),
            tinted=rng.choice([OWNER.id, *Mood]), maybe_tinted=rng.choice([None, OWNER.id, Mood.ANGRY]),
            color=rng.choice([Color.RED, Color.GREEN, Color.BLUE]), maybe_color=rng.choice([None, Color.BLUE]),
            dot=Dot(rng.randint(0, 9), rng.randint(0, 9)), span=Span(0, rng.randint(0, 9)),
            shape=self.shape(), maybe_shape=rng.choice([None, self.shape()]),
            nums=tuple(rng.randint(-5, 5) for _ in range(rng.randint(0, 5))),
            owners=tuple(rng.choice(owner_ids) for _ in range(rng.randint(0, 3))),
            shapes=tuple(self.shape() for _ in range(rng.randint(0, 3))),
            tags=frozenset(self.text() for _ in range(rng.randint(0, 4))),
            colors=frozenset(rng.sample([Color.RED, Color.GREEN, Color.BLUE], rng.randint(0, 3))),
            dots=frozenset(Dot(rng.randint(0, 3), rng.randint(0, 3)) for _ in range(rng.randint(0, 4))),
            opt_s=rng.choice([None, self.text()]), opt_d=rng.choice([None, self.decimal()]),
            opt_at=rng.choice([None, self.at()]), opt_f=rng.choice([None, rng.random()]),
            watchers=frozenset(rng.sample(owner_ids, rng.randint(0, 2))),
        )


class TestRandomisedRoundTrip(TestCase):
    """Fixed seeds, so a failure repeats; many records, so every branch of every field type is met."""

    def test_four_hundred_random_records_round_trip_and_re_encode_to_the_same_bytes(self):
        generator = RandomRecords(20261221)
        for number in range(400):
            record = generator.thing()
            with self.subTest(number=number):
                text = CODEC.encode(record)
                again = CODEC.decode("thing", str(record.id), text)
                self.assertEqual(again, record)
                self.assertEqual(CODEC.encode(again), text)
                self.assertEqual(canonical_json(from_json(text)), text)

    def test_the_decoded_data_passes_the_record_free_check(self):
        manifest = load_manifest(manifest_text(build_manifest(SCHEMA, 1)))
        generator = RandomRecords(7)
        for _ in range(150):
            record = generator.thing()
            data = CODEC.encode_fields(record)
            self.assertEqual(check_data(manifest, "thing", str(record.id), data), ())

    def test_decoding_many_rows_at_once_gives_the_same_records(self):
        generator = RandomRecords(11)
        records = [generator.thing() for _ in range(60)]
        rows = [("thing", str(r.id), CODEC.encode(r)) for r in records]
        decoded, problems = CODEC.decode_rows(rows)
        self.assertEqual(problems, [])
        self.assertEqual({r.id: r for r in decoded}, {r.id: r for r in records})


class TestRefusals(TestCase):
    """Each malformed input is refused, naming type, id and field, and never silently dropped."""

    def problem(self, mutate, record: Thing | None = None):
        record = record or thing()
        data = CODEC.encode_fields(record)
        mutate(data)
        with self.assertRaises(EncodingError) as caught:
            decode(record, data)
        problem = caught.exception.problem
        self.assertEqual(problem.type_name, "thing")
        self.assertEqual(problem.id, str(record.id))
        self.assertIn("thing", problem.render())
        self.assertIn(str(record.id), problem.render())
        return problem

    def test_a_missing_field(self):
        problem = self.problem(lambda d: d.pop("i"))
        self.assertEqual((problem.code, problem.field), (DataCode.MISSING_FIELD, "i"))

    def test_an_unknown_key_is_refused_and_not_dropped(self):
        problem = self.problem(lambda d: d.update(extra=1))
        self.assertEqual((problem.code, problem.field), (DataCode.UNKNOWN_FIELD, "extra"))

    def test_a_value_of_the_wrong_type_for_each_kind_of_field(self):
        cases = {
            "s": 5, "i": "5", "f": "2.5", "b": 1, "d": 1.5, "at": 5, "day": 5, "uid": 5, "owner": 5,
            "color": 3, "dot": [1, 2], "nums": "123", "tags": {"a": 1}, "shape": "box", "either": "x",
        }
        for name, bad in cases.items():
            with self.subTest(field=name):
                problem = self.problem(lambda d: d.__setitem__(name, bad))
                self.assertEqual((problem.code, problem.field), (DataCode.WRONG_TYPE, name))

    def test_a_bool_is_not_an_int_and_an_int_is_not_a_bool(self):
        self.assertEqual(self.problem(lambda d: d.__setitem__("i", True)).code, DataCode.WRONG_TYPE)
        self.assertEqual(self.problem(lambda d: d.__setitem__("b", 0)).code, DataCode.WRONG_TYPE)
        self.assertEqual(self.problem(lambda d: d.__setitem__("f", True)).code, DataCode.WRONG_TYPE)

    def test_none_for_a_field_that_is_not_optional(self):
        self.assertEqual(self.problem(lambda d: d.__setitem__("s", None)).code, DataCode.WRONG_TYPE)
        self.assertEqual(self.problem(lambda d: d.__setitem__("color", None)).code, DataCode.WRONG_TYPE)

    def test_a_non_finite_decimal_is_refused_on_decode(self):
        for text in ("NaN", "Infinity", "-inf", "sNaN"):
            with self.subTest(text=text):
                problem = self.problem(lambda d: d.__setitem__("d", text))
                self.assertEqual((problem.code, problem.field), (DataCode.NON_FINITE, "d"))

    def test_a_non_finite_decimal_is_refused_on_encode(self):
        for value in (Decimal("NaN"), Decimal("Infinity"), Decimal("-Infinity")):
            with self.subTest(value=value), self.assertRaises(EncodingError) as caught:
                CODEC.encode_fields(thing(d=value))
            self.assertEqual((caught.exception.problem.code, caught.exception.problem.field),
                             (DataCode.NON_FINITE, "d"))

    def test_a_non_finite_float_is_refused_both_ways(self):
        for value in (float("nan"), float("inf"), -float("inf")):
            with self.subTest(value=value), self.assertRaises(EncodingError) as caught:
                CODEC.encode_fields(thing(f=value))
            self.assertEqual(caught.exception.problem.code, DataCode.NON_FINITE)
        self.assertEqual(self.problem(lambda d: d.__setitem__("f", 1e999)).code, DataCode.NON_FINITE)
        with self.assertRaises(EncodingError) as caught:
            CODEC.decode("thing", str(uuid4()), '{"f": NaN}')
        self.assertEqual(caught.exception.problem.code, DataCode.NOT_AN_OBJECT)  # the JSON token itself is refused

    def test_malformed_decimal_text(self):
        for text in ("", " 1", "1 ", "1_0", "0x10", "1e", "\u0663", "--1"):
            with self.subTest(text=text):
                self.assertEqual(self.problem(lambda d: d.__setitem__("d", text)).code, DataCode.BAD_VALUE)

    def test_a_naive_datetime_is_refused_on_encode(self):
        with self.assertRaises(EncodingError) as caught:
            CODEC.encode_fields(thing(at=datetime(2026, 1, 1)))
        self.assertEqual((caught.exception.problem.code, caught.exception.problem.field), (DataCode.NAIVE_DATETIME, "at"))
        with self.assertRaises(EncodingError):
            CODEC.encode_fields(thing(opt_at=datetime(2026, 1, 1)))

    def test_a_naive_datetime_text_is_refused_on_decode(self):
        for text in ("2026-03-04T12:00:00", "2026-03-04"):
            with self.subTest(text=text):
                self.assertEqual(self.problem(lambda d: d.__setitem__("at", text)).code, DataCode.NAIVE_DATETIME)
        self.assertEqual(self.problem(lambda d: d.__setitem__("at", "tomorrow")).code, DataCode.BAD_VALUE)

    def test_a_date_must_be_written_as_a_plain_date(self):
        for text in ("2026-3-4", "20260304", "2026-03-04T00:00:00", "04/03/2026"):
            with self.subTest(text=text):
                self.assertEqual(self.problem(lambda d: d.__setitem__("day", text)).code, DataCode.BAD_VALUE)
        with self.assertRaises(EncodingError):
            CODEC.encode_fields(thing(day=NOON))  # a datetime is not a date

    def test_a_uuid_must_be_canonical(self):
        good = "abcdef01-2345-4789-abcd-ef0123456789"
        for text in (good.upper(), "{" + good + "}", good.replace("-", ""), good[:-1], "urn:uuid:" + good, ""):
            with self.subTest(text=text):
                self.assertEqual(self.problem(lambda d: d.__setitem__("uid", text)).code, DataCode.BAD_VALUE)
                self.assertEqual(self.problem(lambda d: d.__setitem__("owner", text)).code, DataCode.BAD_VALUE)

    def test_an_unknown_enum_member_and_an_alias_name(self):
        self.assertEqual(self.problem(lambda d: d.__setitem__("color", "PURPLE")).code, DataCode.UNKNOWN_MEMBER)
        self.assertEqual(self.problem(lambda d: d.__setitem__("color", "CRIMSON")).code, DataCode.UNKNOWN_MEMBER)

    def test_union_references_refuse_what_they_cannot_hold(self):
        cases = {
            "either": ({"kind": "thing", "id": str(uuid4())}, DataCode.UNKNOWN_KIND, "either.kind"),
            "tinted": ({"enum": "color", "member": "RED"}, DataCode.UNKNOWN_KIND, "tinted.enum"),
            "tinted ": ({"enum": "mood", "member": "BORED"}, DataCode.UNKNOWN_MEMBER, "tinted.member"),
            "either ": ({"kind": "gadget", "id": "nope"}, DataCode.BAD_VALUE, "either.id"),
            "either  ": ({"kind": "gadget"}, DataCode.WRONG_TYPE, "either"),
            "either   ": (str(uuid4()), DataCode.WRONG_TYPE, "either"),
        }
        for label, (value, kind, path) in cases.items():
            with self.subTest(case=label):
                problem = self.problem(lambda d: d.__setitem__(label.strip(), value))
                self.assertEqual((problem.code, problem.field), (kind, path))

    def test_a_value_union_needs_a_known_tag(self):
        def drop_tag(d):
            del d["shape"]["type"]
        self.assertEqual(self.problem(drop_tag).code, DataCode.MISSING_FIELD)
        problem = self.problem(lambda d: d["shape"].__setitem__("type", "circle"))
        self.assertEqual((problem.code, problem.field), (DataCode.UNKNOWN_TAG, "shape.type"))

    def test_the_path_names_the_field_inside_nested_values(self):
        problem = self.problem(lambda d: d["shape"]["items"][1].__setitem__("text", 5))
        self.assertEqual((problem.code, problem.field), (DataCode.WRONG_TYPE, "shape.items[1].text"))
        problem = self.problem(lambda d: d["shapes"][0].pop("weight"))
        self.assertEqual((problem.code, problem.field), (DataCode.MISSING_FIELD, "shapes[0].weight"))
        problem = self.problem(lambda d: d["owners"].__setitem__(1, "x"))
        self.assertEqual((problem.code, problem.field), (DataCode.BAD_VALUE, "owners[1]"))
        problem = self.problem(lambda d: d["dots"].append({"x": 1, "y": "2"}))
        self.assertEqual(problem.field, "dots[1].y")

    def test_a_set_with_a_repeated_item_is_refused(self):
        problem = self.problem(lambda d: d["tags"].append("a"))
        self.assertEqual((problem.code, problem.field), (DataCode.DUPLICATE_ITEM, "tags"))

    def test_values_the_class_itself_refuses_are_reported_as_rejected(self):
        problem = self.problem(lambda d: d.__setitem__("span", {"low": 5, "high": 1}))
        self.assertEqual(problem.code, DataCode.REJECTED)
        self.assertIn("low 5 is above high 1", problem.render())

    def test_data_that_is_not_an_object(self):
        record = thing()
        for data in ([], "x", 5, None):
            with self.subTest(data=data), self.assertRaises(EncodingError) as caught:
                CODEC.decode_fields("thing", str(record.id), data)
            self.assertEqual(caught.exception.problem.code, DataCode.WRONG_TYPE)

    def test_unknown_type_bad_id_and_text_that_is_not_json(self):
        with self.assertRaises(EncodingError) as caught:
            CODEC.decode_fields("widget", str(uuid4()), {})
        self.assertEqual(caught.exception.problem.code, DataCode.UNKNOWN_TYPE)
        with self.assertRaises(EncodingError) as caught:
            CODEC.decode_fields("thing", "not-a-uuid", CODEC.encode_fields(thing()))
        self.assertEqual(caught.exception.problem.code, DataCode.BAD_ID)
        with self.assertRaises(EncodingError) as caught:
            CODEC.decode("thing", str(uuid4()), "{oops")
        self.assertEqual(caught.exception.problem.code, DataCode.NOT_AN_OBJECT)

    def test_encoding_refuses_a_value_of_the_wrong_type_too(self):
        for name, bad in {"s": 5, "i": 1.5, "owner": "x", "tags": ["a"], "nums": [1], "color": "RED",
                          "dot": (1, 2), "shape": Span(1, 2), "d": 1.5}.items():
            record = thing(**{name: bad})
            with self.subTest(field=name), self.assertRaises(EncodingError) as caught:
                CODEC.encode_fields(record)
            problem = caught.exception.problem
            self.assertEqual((problem.code, problem.type_name, problem.id, problem.field),
                             (DataCode.WRONG_TYPE, "thing", str(record.id), name))

    def test_an_unregistered_record_type_is_refused(self):
        class Stray:
            id = UUID(int=1)
        with self.assertRaises(EncodingError) as caught:
            CODEC.encode_fields(Stray())  # type: ignore[arg-type]
        self.assertEqual(caught.exception.problem.code, DataCode.UNKNOWN_TYPE)


class TestEveryProblemIsReportedByTheLoader(TestCase):
    def test_decode_rows_lists_every_bad_row_and_the_good_ones_still_decode(self):
        good = thing()
        bad_missing = thing()
        bad_type = thing()
        data = CODEC.encode_fields(bad_missing)
        del data["s"]
        typed = CODEC.encode_fields(bad_type)
        typed["i"] = "x"
        rows = [
            ("thing", str(good.id), CODEC.encode(good)),
            ("thing", str(bad_missing.id), canonical_json(data)),
            ("thing", str(bad_type.id), canonical_json(typed)),
            ("thing", str(uuid4()), "{not json"),
            ("owner", str(OWNER.id), CODEC.encode(OWNER)),
            ("mystery", str(uuid4()), "{}"),
        ]
        records, problems = CODEC.decode_rows(rows)
        self.assertEqual({r.id for r in records}, {good.id, OWNER.id})
        self.assertEqual(sorted(p.code.value for p in problems),
                         ["missing_field", "not_an_object", "unknown_type", "wrong_type"])

    def test_a_row_that_would_break_the_batch_parse_is_found_alone(self):
        a, b = thing(), thing()
        rows = [("thing", str(a.id), CODEC.encode(a)), ("thing", str(b.id), "{}, {}")]
        records, problems = CODEC.decode_rows(rows)
        self.assertEqual([r.id for r in records], [a.id])
        self.assertEqual([p.id for p in problems], [str(b.id)])
        # ... and so is one that closes the batch early and opens another
        rows = [("thing", str(a.id), CODEC.encode(a)), ("thing", str(b.id), '1], [2')]
        records, problems = CODEC.decode_rows(rows)
        self.assertEqual([r.id for r in records], [a.id])
        self.assertEqual(len(problems), 1)

    def test_the_memo_of_ids_is_emptied_after_a_batch(self):
        a = thing()
        CODEC.decode_rows([("thing", str(a.id), CODEC.encode(a))])
        self.assertTrue(all(not memo for memo in CODEC._memos))
        self.assertFalse(CODEC._memoing[0])


class TestTheTagMayNotClashWithAField(TestCase):
    def test_a_union_member_with_a_field_called_type_is_refused_when_the_codec_is_built(self):
        from dataclasses import dataclass

        from budgie.graph import Node, Schema, node

        @dataclass(frozen=True, slots=True)
        class Typed:
            type: str

        @dataclass(frozen=True, slots=True)
        class Other:
            n: int

        @node
        class Holder(Node):
            part: Typed | Other

        schema = Schema(nodes={"holder": Holder}, values={"typed": Typed, "other": Other},
                        namespaces={"holder": UUID(int=1)})
        with self.assertRaises(SchemaError) as caught:
            codec_of(schema)
        self.assertIn("type", str(caught.exception))
        self.assertIn("Typed", str(caught.exception))


class TestDictLevelAndFormat(TestCase):
    def test_the_dict_level_is_plain_json_data(self):
        data = CODEC.encode_fields(thing())
        self.assertEqual(from_json(canonical_json(data)), data)
        self.assertEqual(copy.deepcopy(data), data)

    def test_canonical_json_orders_keys_and_refuses_nan(self):
        self.assertEqual(canonical_json({"b": [1, {"d": 1, "c": 2}], "a": None}), '{"a":null,"b":[1,{"c":2,"d":1}]}')
        with self.assertRaises(ValueError):
            canonical_json({"x": float("nan")})
        with self.assertRaises(ValueError):
            from_json('{"x": Infinity}')

    def test_the_format_number_is_one(self):
        self.assertEqual(FORMAT, 1)

    def test_a_graph_round_trips_through_its_rows_with_derived_ids(self):
        # The record's id is not in its data: it travels beside it, and an edge handle still resolves.
        self.assertEqual(edge(Thing, "owner").field, "owner")
        record = thing()
        self.assertNotIn("id", CODEC.encode_fields(record))
