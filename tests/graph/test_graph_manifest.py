"""The manifest: deterministic text, a hash that covers exactly what decides encoding and validity, a reader that
needs no classes, a structured comparison, and the record-free check agreeing with the decoder (design 4.2)."""
import json
import random
from dataclasses import dataclass
from decimal import Decimal
from enum import Enum
from unittest import TestCase
from uuid import UUID

from graph_kitchen import build_kitchen
from graph_testmodel import build_schema
from test_graph_encoding import RandomRecords

from budgie.graph import (
    DataCode, Node, Normalize, OnDelete, Ref, Schema, field, in_range, node, non_negative, norm, positive, ref,
)
from budgie.graph.encoding import FORMAT, EncodingError, codec_of
from budgie.graph.manifest import (
    ChangeKind, ManifestError, build_manifest, check_data, diff_manifests, hash_projection, load_manifest, manifest_hash,
    manifest_text, validate_manifest,
)

KITCHEN = build_kitchen()
TEST_MODEL = build_schema()


def shop(*, swap=False, default=1, index=False, enum_value="a", alias=False, member=False, optional=False,
         check="positive", normalizer=Normalize.CASEFOLD_STRIP, identity=("owner", "tag"), namespace=1, b_type="str",
         union=("one", "two"), target="owner", version_note="", on_delete=False, mood_value="m") -> Schema:
    """A schema made from options, one option per kind of change, for the hash and diff tests."""
    members = {"A": enum_value, "B": "b"}
    if member:
        members["C"] = "c"
    if alias:
        members["ALIASED"] = enum_value
    Kind = Enum("Kind", members)  # noqa: N806 - made here so each variant has its own enum
    Mood = Enum("Mood", {"M": mood_value})  # noqa: N806

    @dataclass(frozen=True, slots=True)
    class One:
        text: str

    @dataclass(frozen=True, slots=True)
    class Two:
        number: int

    @node
    class Owner(Node):
        name: str

    @node
    class Other(Node):
        name: str

    spec_types = {"one": One, "two": Two}
    Spec = One | Two if union == ("one", "two") else One  # noqa: N806
    Target = Owner if target == "owner" else Other  # noqa: N806
    checks = {"positive": positive, "non_negative": non_negative, "range": in_range(0, 10), "none": None}
    qty_check = checks[check]
    qty_field = field(check=qty_check, default=default) if qty_check is not None else field(default=default)
    BType = str if b_type == "str" else int  # noqa: N806
    price_type = Decimal | None if optional else Decimal
    delete = ref(on_delete=OnDelete.CASCADE) if on_delete else ref()

    if swap:
        @node
        class Item(Node, identity=identity, unique=[("owner", norm("tag", normalizer) if normalizer else "tag")]):
            tag: str
            b: BType
            price: price_type
            kind: Kind
            mood: Mood
            spec: Spec
            owner: Ref[Target] | None = delete
            qty: int = qty_field
    else:
        @node
        class Item(Node, identity=identity, unique=[("owner", norm("tag", normalizer) if normalizer else "tag")]):
            owner: Ref[Target] | None = delete
            tag: str
            b: BType
            price: price_type
            kind: Kind
            mood: Mood
            spec: Spec
            qty: int = qty_field

    nodes = {"item": Item, "owner": Owner, "other": Other}
    namespaces = {"item": UUID(int=10), "owner": UUID(int=namespace), "other": UUID(int=12),
                  "kind": UUID(int=13), "mood": UUID(int=14)}
    return Schema(nodes=nodes, values=spec_types if union == ("one", "two") else {"one": One},
                  enums={"kind": Kind, "mood": Mood}, namespaces=namespaces,
                  indexes={"item": ("b",)} if index else None)


def hash_of(**options) -> str:
    return manifest_hash(build_manifest(shop(**options), 1))


class TestTextAndDeterminism(TestCase):
    def test_the_same_schema_gives_the_same_manifest_and_text_every_time(self):
        first, second = build_manifest(KITCHEN, 3), build_manifest(KITCHEN, 3)
        self.assertEqual(first, second)
        self.assertEqual(manifest_text(first), manifest_text(second))
        self.assertEqual(manifest_hash(first), manifest_hash(second))

    def test_the_text_does_not_depend_on_how_the_dict_was_built(self):
        manifest = build_manifest(KITCHEN, 1)
        shuffled = json.loads(json.dumps(manifest))
        rng = random.Random(5)

        def shuffle(value):
            if isinstance(value, dict):
                items = list(value.items())
                rng.shuffle(items)
                return {k: shuffle(v) for k, v in items}
            return [shuffle(v) for v in value] if isinstance(value, list) else value

        self.assertEqual(manifest_text(shuffle(shuffled)), manifest_text(manifest))

    def test_the_text_is_ascii_ends_in_a_newline_and_reads_back_unchanged(self):
        manifest = build_manifest(KITCHEN, 1)
        text = manifest_text(manifest)
        self.assertTrue(text.isascii())
        self.assertTrue(text.endswith("}\n"))
        self.assertEqual(load_manifest(text), manifest)
        self.assertEqual(manifest_text(load_manifest(text)), text)

    def test_a_snapshot_reads_like_a_document(self):
        text = manifest_text(build_manifest(TEST_MODEL, 1))
        lines = text.splitlines()
        self.assertEqual(lines[:3], ["{", '  "format": 1,', '  "version": 1,'])
        self.assertLess(max(len(line) for line in lines), 125)
        self.assertGreater(len(lines), 100)

    def test_a_node_lists_its_namespace_identity_unique_keys_indexes_and_fields_in_order(self):
        node = build_manifest(TEST_MODEL, 1)["nodes"]
        account = node["account"]
        self.assertEqual(account["namespace"], "00000000-0000-4000-8000-000000000002")
        self.assertEqual([f["name"] for f in account["fields"]],
                         ["name", "type", "is_active", "sign_convention", "owner"])  # declaration order
        self.assertEqual(account["unique"], [[{"field": "owner", "normalizer": None},
                                              {"field": "name", "normalizer": "casefold_strip.v1"}]])
        self.assertEqual(node["transaction"]["indexes"], ["external_id"])
        self.assertEqual(node["account"]["indexes"], [])  # references and key fields are always indexed
        self.assertEqual(node["membership"]["identity"], ["group", "transaction"])
        owner = next(f for f in account["fields"] if f["name"] == "owner")
        self.assertEqual((owner["optional"], owner["on_delete"]), (True, "cascade"))
        self.assertEqual(owner["type"], {"type": "ref", "to": ["person"], "enums": []})

    def test_types_constraints_defaults_and_enums_are_described(self):
        manifest = build_manifest(TEST_MODEL, 2)
        self.assertEqual(manifest["version"], 2)
        goal = {f["name"]: f for f in manifest["nodes"]["category_goal"]["fields"]}
        self.assertEqual(goal["amount"]["constraints"], [{"name": "positive", "version": 1, "params": {}}])
        self.assertEqual((goal["amount"]["has_default"], goal["amount"]["default"]), (True, "1"))
        self.assertEqual(goal["amount"]["type"], {"type": "string", "logicalType": "decimal"})
        target = goal["target"]["type"]
        self.assertEqual(target, {"type": "ref", "to": ["category"], "enums": ["category_kind"]})
        limit = {f["name"]: f for f in manifest["values"]["amount_limit"]["fields"]}
        self.assertEqual(limit["minimum"]["constraints"][0]["params"], {"other": "maximum"})
        self.assertEqual(manifest["enums"]["goal_unit"]["members"], [{"name": "WEEK", "value": "week"},
                                                                       {"name": "MONTH", "value": "month"}])
        rule = {f["name"]: f for f in manifest["nodes"]["rule"]["fields"]}
        self.assertEqual(rule["spec"]["type"], {"type": "union", "of": ["all_of", "any_of", "keyword_spec",
                                                                         "not", "regex_spec"]})
        self.assertEqual(rule["limits"]["type"], {"type": "array", "items": {"type": "record", "name": "amount_limit"}})

    def test_a_default_the_encoding_cannot_express_is_left_out_but_still_flagged(self):
        manifest = build_manifest(KITCHEN, 1)
        watchers = next(f for f in manifest["nodes"]["thing"]["fields"] if f["name"] == "watchers")
        self.assertEqual((watchers["has_default"], watchers["default"]), (True, []))

    def test_the_version_must_start_at_one(self):
        with self.assertRaises(ValueError):
            build_manifest(KITCHEN, 0)


class TestTheHashCoversExactlyWhatDecidesTheData(TestCase):
    """The hash is the same for what needs no new file version, and different for what does (finding J)."""

    CHANGES_NOTHING = {
        "the order of the fields": {"swap": True},
        "a default value": {"default": 5},
        "an extra index": {"index": True},
        "an enum member's value": {"enum_value": "other"},
        "an alias in an enum": {"alias": True},
    }
    CHANGES_DATA = {
        "an enum member added": {"member": True},
        "a field made optional": {"optional": True},
        "a constraint tightened": {"check": "range"},
        "a constraint removed": {"check": "none"},
        "a different constraint": {"check": "non_negative"},
        "a normalizer removed from a key": {"normalizer": None},
        "the order of the identity fields": {"identity": ("tag", "owner")},
        "no identity": {"identity": ()},
        "a namespace": {"namespace": 2},
        "a field's type": {"b_type": "int"},
        "a union with fewer members": {"union": ("one",)},
        "a reference target": {"target": "other"},
    }

    def test_what_changes_nothing_leaves_the_hash_alone(self):
        base = hash_of()
        for label, options in self.CHANGES_NOTHING.items():
            with self.subTest(change=label):
                self.assertEqual(hash_of(**options), base)

    def test_what_changes_the_data_changes_the_hash(self):
        base = hash_of()
        seen = {base}
        for label, options in self.CHANGES_DATA.items():
            with self.subTest(change=label):
                changed = hash_of(**options)
                self.assertNotEqual(changed, base)
                seen.add(changed)

    def test_the_version_number_and_the_delete_policy_are_not_in_the_hash_but_are_in_the_text(self):
        one, two = build_manifest(shop(), 1), build_manifest(shop(), 9)
        self.assertEqual(manifest_hash(one), manifest_hash(two))
        self.assertNotEqual(manifest_text(one), manifest_text(two))
        overridden = build_manifest(shop(on_delete=True), 1)
        self.assertEqual(manifest_hash(overridden), manifest_hash(one))
        self.assertNotEqual(manifest_text(overridden), manifest_text(one))

    def test_the_manifest_difference_says_which_changes_touch_the_data(self):
        """The diff's ``affects_data`` and the hash must agree, for every kind of change above."""
        base = build_manifest(shop(), 1)
        for table, expected in ((self.CHANGES_NOTHING, False), (self.CHANGES_DATA, True)):
            for label, options in table.items():
                with self.subTest(change=label):
                    changes = diff_manifests(base, build_manifest(shop(**options), 1))
                    if label in ("the order of the fields", "an alias in an enum"):
                        self.assertEqual(changes, ())  # not a difference of meaning: the manifest does not see it
                        continue
                    self.assertTrue(changes, label)
                    self.assertEqual(any(c.affects_data for c in changes), expected, [c.describe() for c in changes])

    def test_the_projection_leaves_out_defaults_indexes_and_enum_values(self):
        projection = hash_projection(build_manifest(shop(index=True), 1))
        self.assertNotIn("indexes", json.dumps(projection))
        self.assertNotIn("default", json.dumps(projection))
        self.assertEqual(projection["format"], FORMAT)
        self.assertNotIn("version", projection)

    def test_the_hash_is_stable_across_runs_for_the_kitchen_schema(self):
        # Pinned so that an accidental change of the encoding or of the notation is noticed. If this fails on
        # purpose (a new FORMAT, a new notation), update the number in the same commit and say why.
        self.assertEqual(manifest_hash(build_manifest(KITCHEN, 1)), EXPECTED_KITCHEN_HASH)


EXPECTED_KITCHEN_HASH = "de7c20628a2ad33b3e50fc64a0739f47159f328ba19d6bb06ac92df281028050"


class TestTheDifference(TestCase):
    def test_a_new_field_is_one_added_entry(self):
        old = build_manifest(shop(), 1)
        new = json.loads(json.dumps(old))
        new["nodes"]["owner"]["fields"].append({"name": "email", "type": "string", "optional": False,
                                                "constraints": [], "has_default": False})
        (change,) = diff_manifests(old, new)
        self.assertEqual((change.kind, change.path), (ChangeKind.ADDED, ("nodes", "owner", "fields", "email")))
        self.assertTrue(change.affects_data)
        self.assertEqual(change.new["type"], "string")
        self.assertIsNone(change.old)

    def test_a_removed_enum_member_and_a_changed_type_are_listed_each_with_its_path(self):
        old = build_manifest(shop(member=True), 1)
        new = build_manifest(shop(b_type="int"), 1)
        paths = {(c.kind, c.path) for c in diff_manifests(old, new)}
        self.assertIn((ChangeKind.REMOVED, ("enums", "kind", "members", "C")), paths)
        self.assertIn((ChangeKind.CHANGED, ("nodes", "item", "fields", "b", "type")), paths)

    def test_nothing_differs_from_itself_and_the_description_reads_as_a_line(self):
        manifest = build_manifest(KITCHEN, 1)
        self.assertEqual(diff_manifests(manifest, manifest), ())
        (change,) = [c for c in diff_manifests(build_manifest(shop(), 1), build_manifest(shop(optional=True), 1))
                     if c.path[-1] == "optional"]
        self.assertEqual(change.describe(), "nodes.item.fields.price.optional: false -> true")

    def test_a_type_that_only_one_has_is_one_entry_for_the_whole_type(self):
        old = build_manifest(shop(), 1)
        new = json.loads(json.dumps(old))
        del new["nodes"]["other"]
        (change,) = diff_manifests(old, new)
        self.assertEqual((change.kind, change.path), (ChangeKind.REMOVED, ("nodes", "other")))
        self.assertEqual(change.old["namespace"], str(UUID(int=12)))


class TestReadingWithoutTheClasses(TestCase):
    def test_a_manifest_loaded_from_text_is_plain_data(self):
        loaded = load_manifest(manifest_text(build_manifest(KITCHEN, 4)))
        self.assertIs(type(loaded), dict)
        self.assertEqual(sorted(loaded), ["enums", "format", "nodes", "values", "version"])
        self.assertEqual(manifest_hash(loaded), manifest_hash(build_manifest(KITCHEN, 4)))

    def test_it_is_refused_when_malformed(self):
        good = build_manifest(shop(), 1)

        def broken(edit):
            data = json.loads(json.dumps(good))
            edit(data)
            return data

        cases = {
            "not an object": lambda d: None,
            "a newer format": lambda d: d.__setitem__("format", FORMAT + 1),
            "no nodes": lambda d: d.pop("nodes"),
            "a version of zero": lambda d: d.__setitem__("version", 0),
            "an unknown enum": lambda d: d["nodes"]["item"]["fields"][2].__setitem__("type", {"type": "enum", "name": "zzz"}),
            "an unknown reference": lambda d: d["nodes"]["item"]["fields"][0]["type"].__setitem__("to", ["zzz"]),
            "an unknown type name": lambda d: d["nodes"]["item"]["fields"][1].__setitem__("type", "number"),
            "identity on a missing field": lambda d: d["nodes"]["item"].__setitem__("identity", ["nope"]),
            "a field with no name": lambda d: d["nodes"]["owner"]["fields"][0].pop("name"),
            "a constraint without params": lambda d: d["nodes"]["item"]["fields"][-1]["constraints"].append({"name": "x"}),
        }
        for label, edit in cases.items():
            with self.subTest(case=label), self.assertRaises(ManifestError):
                if label == "not an object":
                    validate_manifest([])
                else:
                    validate_manifest(broken(edit))
        with self.assertRaises(ManifestError):
            load_manifest("{not json")
        with self.assertRaises(ManifestError) as caught:
            validate_manifest(broken(cases["a newer format"]))
        self.assertIn("newer", str(caught.exception))


class TestTheRecordFreeCheckAgreesWithTheDecoder(TestCase):
    """The same malformed data must be refused, with the same first problem, by the decoder (which builds
    classes) and by ``check_data`` (which reads only the manifest). Mutations are made at random, with a fixed
    seed, over every position of the data of random records."""

    JUNK = (None, 0, 1, -3, 1.5, 1e999, True, "", "x", "NaN", "2026-01-01", "RED", [], [1], {}, {"kind": "owner"},
            {"type": "dot"}, {"x": 1}, str(UUID(int=7)))

    def positions(self, data, path=()):
        yield path
        if isinstance(data, dict):
            for key in data:
                yield from self.positions(data[key], (*path, key))
        elif isinstance(data, list):
            for index, item in enumerate(data):
                yield from self.positions(item, (*path, index))

    def mutated(self, data, rng):
        copy = json.loads(json.dumps(data))
        spots = [p for p in self.positions(copy) if p]
        spot = rng.choice(spots)
        parent = copy
        for step in spot[:-1]:
            parent = parent[step]
        action = rng.choice(["replace", "replace", "delete", "add"])
        if action == "delete" and isinstance(parent, dict):
            del parent[spot[-1]]
        elif action == "add" and isinstance(parent, dict):
            parent["zz_extra"] = rng.choice(self.JUNK)
        elif isinstance(parent, list) and rng.random() < 0.3:
            parent.append(rng.choice(self.JUNK))
        else:
            parent[spot[-1]] = rng.choice(self.JUNK)
        return copy

    def test_agreement_on_ten_thousand_random_mutations(self):
        manifest = load_manifest(manifest_text(build_manifest(KITCHEN, 1)))
        codec = codec_of(KITCHEN)
        generator = RandomRecords(3)
        rng = random.Random(20261221)
        compared = refused = 0
        for _ in range(250):
            record = generator.thing()
            data = codec.encode_fields(record)
            for _ in range(40):
                bad = self.mutated(data, rng)
                free = check_data(manifest, "thing", str(record.id), bad)
                try:
                    codec.decode_fields("thing", str(record.id), bad)
                    refusal = None
                except EncodingError as error:
                    refusal = error.problem
                compared += 1
                if refusal is not None and refusal.code is DataCode.REJECTED:
                    continue  # the class's own check: the manifest cannot know it
                if refusal is None and free and all(p.code is DataCode.DUPLICATE_ITEM for p in free):
                    continue
                if refusal is None:
                    self.assertEqual(free, (), bad)
                else:
                    refused += 1
                    self.assertTrue(free, (refusal, bad))
                    self.assertEqual((free[0].code, free[0].field), (refusal.code, refusal.field), bad)
        self.assertEqual(compared, 10_000)
        self.assertGreater(refused, 4000)  # the mutations do refuse a good share, so the comparison means something

    def test_the_check_lists_every_problem_where_the_decoder_stops_at_the_first(self):
        manifest = build_manifest(KITCHEN, 1)
        record = RandomRecords(1).thing()
        data = codec_of(KITCHEN).encode_fields(record)
        data["i"] = "x"
        data["s"] = 5
        data["dot"]["y"] = None
        found = check_data(manifest, "thing", str(record.id), data)
        self.assertEqual([p.field for p in found], ["s", "i", "dot.y"])

    def test_unknown_type_and_bad_id(self):
        manifest = build_manifest(KITCHEN, 1)
        self.assertEqual(check_data(manifest, "widget", str(UUID(int=1)), {})[0].code, DataCode.UNKNOWN_TYPE)
        self.assertEqual(check_data(manifest, "owner", "nope", {"name": "x"})[0].code, DataCode.BAD_ID)
        self.assertEqual(check_data(manifest, "owner", str(UUID(int=1)), {"name": "x"}), ())
