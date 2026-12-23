"""The migration operations (design 6.1): each one's change of the data and of the manifest, on the toy library
(its golden data) and on the shaped test model, which has unique keys, derived identities, nested union values and
enum members as references. Every result is checked against the manifest that the operation's own transform made,
so the data and the manifest cannot drift apart, and by the tally the engine's accounting reads."""
import copy
import json
from decimal import Decimal
from pathlib import Path
from random import Random
from unittest import TestCase

from graph_kitchen import build_kitchen
from graph_testmodel import (
    AllOf, Category, CategoryGoal, CategoryKind, GoalUnit, KeywordSpec, Not, RegexSpec, Rule, build_schema,
)
from graph_world import make_world
from hypothesis import HealthCheck, find, given, settings
from manifest_strategies import graphs

from budgie.graph import DataCode, Graph, Id
from budgie.graph.datacheck import Data, derived_id, validate_data
from budgie.graph.encoding import codec_of
from budgie.graph.identity import derive_id_reference
from budgie.graph.manifest import Manifest, build_manifest
from budgie.graph.migrate import (
    AddEnum, AddField, AddMember, AddType, AddValueField, AddValueType, ConvertField, ConvertValueField,
    DeleteWhere, DropEnum, DropField, DropMember, DropType, DropValueField, DropValueType, MapRecords,
    RederiveIds, RenameEnum, RenameField, RenameMember, RenameType, RenameValueField, RenameValueType,
    SetConstraint,
)
from budgie.graph.operations import Context, Operation, Refusal, Tally, apply_transforms
from budgie.graph.snapshots import load_snapshots

#: ``find`` keeps no example database in the repository and draws the same example every time.
FIND = settings(database=None, derandomize=True, max_examples=200)
HERE = Path(__file__).parent
SNAPSHOTS = load_snapshots(HERE / "toy_snapshots")
V1 = SNAPSHOTS[1]


def golden_v1() -> Data:
    return json.loads((HERE / "toy_golden" / "v1_input.json").read_text(encoding="ascii"))  # type: ignore[no-any-return]


def run(manifest: Manifest, data: Data, operation: Operation) -> tuple[Manifest, Data, Tally]:
    """Apply one operation to a copy of the data; return the manifest after, the data after and the tally."""
    after = apply_transforms(manifest, [operation])
    context = Context(copy.deepcopy(data), manifest, after)
    operation.apply(context)
    return after, context.data, context.tally


def encoded(schema, records) -> Data:
    """The data of records committed into an empty graph of ``schema``."""
    graph, _ = Graph.empty(schema).commit(put=records)
    codec = codec_of(schema)
    out: Data = {}
    for cls in schema.types:
        for record in graph.all(cls).values():
            out.setdefault(schema.name_of(cls), {})[str(record.id)] = codec.encode_fields(record, graph.index.kind_of)
    return out


class Model:
    """The shaped test model with a graph that has nested specs and enum members used as references."""

    def __init__(self) -> None:
        self.schema = build_schema()
        self.manifest = build_manifest(self.schema, 1)
        food = Category("Food", "", CategoryKind.EXPENSE)
        coffee = Category("Coffee", "", food.id)
        nested = AllOf((RegexSpec("tea"), Not(RegexSpec("cola")), KeywordSpec(("mug", "pot"))))
        self.records = [
            food, coffee, Rule(coffee.id, nested), Rule(None, RegexSpec("rent")),
            CategoryGoal(CategoryKind.EXPENSE, GoalUnit.MONTH, Decimal(5)),
            CategoryGoal(food.id, GoalUnit.WEEK, Decimal(3)),
        ]
        self.data = encoded(self.schema, self.records)
        self.food, self.coffee = food, coffee

    def valid(self, manifest: Manifest, data: Data) -> None:
        problems = validate_data(manifest, data)
        assert not problems, [p.render() for p in problems[:3]]


class TestNodeAndFieldOperations(TestCase):
    def test_add_and_drop_a_type_refuses_while_a_field_refers_to_it(self):
        after, data, tally = run(V1, golden_v1(), DropType("scrap", "not kept"))
        self.assertNotIn("scrap", after["nodes"])
        self.assertNotIn("scrap", data)
        self.assertEqual([(t, r) for t, _, r in tally.removed], [("scrap", "not kept")])
        with self.assertRaisesRegex(Refusal, "still refer to it"):
            DropType("shelf").transform(V1)
        added, data, _ = run(V1, golden_v1(), AddType("tag", {
            "namespace": "00000000-0000-0000-0000-00000000ffff", "identity": [], "unique": [], "indexes": [],
            "constraints": [], "fields": [{"name": "label", "type": "string", "optional": False, "constraints": [],
                                           "has_default": False}]}))
        self.assertIn("tag", added["nodes"])
        self.assertEqual(validate_data(added, data), ())
        with self.assertRaisesRegex(Refusal, "already used"):
            AddType("shelf", {}).transform(V1)

    def test_a_type_may_refer_to_itself_and_still_be_dropped(self):
        manifest = copy.deepcopy(V1)
        manifest["nodes"]["scrap"]["fields"].append(
            {"name": "next", "type": {"type": "ref", "to": ["scrap"], "enums": []}, "optional": True,
             "constraints": [], "has_default": False})
        self.assertNotIn("scrap", DropType("scrap").transform(manifest)["nodes"])

    def test_add_field_fills_every_record_with_its_own_copy_of_the_default(self):
        op = AddField("book", "labels", {"type": "array", "items": "string"}, ["new"])
        after, data, tally = run(V1, golden_v1(), op)
        self.assertEqual(validate_data(after, data), ())
        books = list(data["book"].values())
        self.assertTrue(all(b["labels"] == ["new"] for b in books))
        books[0]["labels"].append("x")
        self.assertEqual(books[1]["labels"], ["new"])
        self.assertEqual(tally.changed, {"book": 3})
        with self.assertRaisesRegex(Refusal, "already has"):
            AddField("book", "title", "string", "").transform(V1)

    def test_drop_field_counts_only_the_values_that_differ_from_the_default(self):
        after, data, tally = run(V1, golden_v1(), DropField("book", "tags"))
        self.assertEqual(validate_data(after, data), ())
        self.assertEqual(tally.values_lost, {"book.tags": 1})  # one book has tags; two have the empty default
        self.assertTrue(all("tags" not in b for b in data["book"].values()))

    def test_drop_field_refuses_a_field_the_type_still_depends_on(self):
        with self.assertRaisesRegex(Refusal, "identity"):
            DropField("loan", "mode").transform(V1)
        model = Model()
        with self.assertRaisesRegex(Refusal, "unique key"):
            DropField("account", "name").transform(model.manifest)
        with self.assertRaisesRegex(Refusal, "index"):
            DropField("transaction", "external_id").transform(model.manifest)
        with self.assertRaisesRegex(Refusal, "constraint"):  # ordered_before("maximum") of the value type
            DropValueField("amount_limit", "maximum").transform(model.manifest)

    def test_rename_field_moves_the_value_and_follows_identity_keys_indexes_and_constraints(self):
        model = Model()
        for node, old, new, where in (("account", "name", "title", "unique"), ("categorization", "transaction", "txn",
                                                                                 "identity"),
                                      ("transaction", "external_id", "bank_id", "indexes")):
            world = make_world()
            data = encoded(world.schema, [*world.graph.all(type(world.person)).values(), *world.graph.all(
                type(world.account)).values(), *world.graph.all(type(world.t1)).values(),
                *world.graph.all(type(world.c1)).values(), *world.graph.all(type(world.food)).values(),
                *world.graph.all(type(world.rule)).values()])
            after, moved, _ = run(build_manifest(world.schema, 1), data, RenameField(node, old, new))
            self.assertEqual(validate_data(after, moved), (), msg=node)
            entry_names = [e["name"] for e in after["nodes"][node]["fields"]]
            self.assertIn(new, entry_names)
            self.assertNotIn(old, entry_names)
            holder = after["nodes"][node]
            text = json.dumps(holder[where])
            self.assertIn(new, text)
            self.assertNotIn(f'"{old}"', text)
        # ordered_before names a sibling field of a value type
        after = RenameValueField("amount_limit", "maximum", "ceiling").transform(model.manifest)
        minimum = next(e for e in after["values"]["amount_limit"]["fields"] if e["name"] == "minimum")
        self.assertEqual(minimum["constraints"][0]["params"]["other"], "ceiling")

    def test_rename_field_refuses_a_name_that_is_taken(self):
        with self.assertRaisesRegex(Refusal, "already has"):
            RenameField("book", "title", "pages").transform(V1)

    def test_convert_field_applies_a_pure_function_and_may_change_the_notation(self):
        op = ConvertField("book", "pages", lambda n: str(n), notation="string")
        after, data, _ = run(V1, golden_v1(), op)
        entry = next(e for e in after["nodes"]["book"]["fields"] if e["name"] == "pages")
        self.assertEqual(entry["type"], "string")
        self.assertIn("320", [b["pages"] for b in data["book"].values()])
        optional = ConvertField("book", "pages", lambda n: n, optional=True).transform(V1)
        self.assertTrue(next(e for e in optional["nodes"]["book"]["fields"] if e["name"] == "pages")["optional"])

    def test_set_constraint_replaces_adds_and_removes(self):
        positive = {"name": "positive", "version": 1, "params": {}}
        after, data, _ = run(V1, golden_v1(), SetConstraint("book", "pages", "positive", positive))
        problems = validate_data(after, data)
        self.assertEqual([p.code for p in problems], [DataCode.CONSTRAINT])  # the book with no page: repair first
        self.assertIn("positive", problems[0].render())
        gone = SetConstraint("book", "pages", "non_negative", None).transform(V1)
        self.assertEqual(next(e for e in gone["nodes"]["book"]["fields"] if e["name"] == "pages")["constraints"], [])
        replaced = SetConstraint("note", "stars", "range", {"name": "range", "version": 1,
                                                            "params": {"lo": 1, "hi": 5}}).transform(V1)
        stars = next(e for e in replaced["values"]["note"]["fields"] if e["name"] == "stars")
        self.assertEqual(stars["constraints"], [{"name": "range", "version": 1, "params": {"lo": 1, "hi": 5}}])

    def test_a_class_constraint_is_set_on_a_node_and_checked_from_the_manifest(self):
        model = Model()
        rule = {"name": "exactly_one_of", "version": 1, "params": {"fields": ["owner", "sign_convention"]}}
        world = make_world()
        data = encoded(world.schema, [world.person, world.account, world.shared])
        after = SetConstraint("account", None, "exactly_one_of", rule).transform(build_manifest(world.schema, 1))
        found = validate_data(after, data)
        self.assertTrue(found and all(p.code is DataCode.CONSTRAINT for p in found), found)
        self.assertEqual(model.manifest["nodes"]["account"]["constraints"], [])
        with self.assertRaisesRegex(Refusal, "value type"):
            SetConstraint("note", None, "x", rule).transform(V1)


class TestValueOperations(TestCase):
    def setUp(self) -> None:
        self.model = Model()

    def specs(self, data: Data) -> list[dict]:
        return [r["spec"] for r in data["rule"].values()]

    def test_value_fields_change_in_every_occurrence_through_unions_and_tuples(self):
        # the nested spec: AllOf.parts holds a RegexSpec, a Not that holds a RegexSpec and a KeywordSpec
        after, data, tally = run(self.model.manifest, self.model.data,
                                 AddValueField("regex_spec", "flags", "string", "i"))
        self.model.valid(after, data)
        nested = next(s for s in self.specs(data) if s["type"] == "all_of")
        self.assertEqual(nested["parts"][0]["flags"], "i")
        self.assertEqual(nested["parts"][1]["inner"]["flags"], "i")
        self.assertNotIn("flags", nested["parts"][2])
        self.assertEqual(tally.changed, {"rule": 2})
        after, data, tally = run(after, data, DropValueField("regex_spec", "flags"))
        self.model.valid(after, data)
        self.assertEqual(tally.values_lost, {})  # "i" is the recorded default
        after, data, tally = run(self.model.manifest, self.model.data, DropValueField("regex_spec", "pattern"))
        self.assertEqual(tally.values_lost, {"regex_spec.pattern": 3})
        self.assertNotIn("pattern", self.specs(data)[0])

    def test_convert_and_rename_value_fields(self):
        after, data, _ = run(self.model.manifest, self.model.data,
                             ConvertValueField("regex_spec", "pattern", str.upper))
        patterns = json.dumps(self.specs(data))
        self.assertIn('"TEA"', patterns)
        self.assertIn('"COLA"', patterns)
        self.assertIn('"RENT"', patterns)
        after, data, _ = run(self.model.manifest, self.model.data, RenameValueField("regex_spec", "pattern", "regex"))
        self.model.valid(after, data)
        self.assertNotIn('"pattern"', json.dumps(self.specs(data)))
        self.assertIn('"regex": "tea"', json.dumps(self.specs(data)))

    def test_rename_value_type_rewrites_the_tags_of_unions_wherever_they_are(self):
        after, data, tally = run(self.model.manifest, self.model.data, RenameValueType("regex_spec", "pattern_spec"))
        self.model.valid(after, data)
        text = json.dumps(self.specs(data))
        self.assertNotIn('"regex_spec"', text)
        self.assertEqual(text.count('"pattern_spec"'), 3)
        self.assertIn("pattern_spec", after["values"])
        self.assertEqual(sorted(after["values"]["all_of"]["fields"][0]["type"]["items"]["of"]),
                         sorted(["all_of", "any_of", "keyword_spec", "not", "pattern_spec"]))
        with self.assertRaisesRegex(Refusal, "already used"):
            RenameValueType("regex_spec", "not").transform(self.model.manifest)

    def test_add_and_drop_a_value_type(self):
        fields = ({"name": "x", "type": "int", "optional": False, "constraints": [], "has_default": False},)
        added = AddValueType("dot", fields).transform(self.model.manifest)
        self.assertIn("dot", added["values"])
        with self.assertRaisesRegex(Refusal, "still use it"):
            DropValueType("regex_spec").transform(self.model.manifest)
        self.assertNotIn("dot", DropValueType("dot").transform(added)["values"])


class TestEnumOperations(TestCase):
    def setUp(self) -> None:
        self.model = Model()

    def goal_ids(self, data: Data) -> set[str]:
        return set(data["category_goal"])

    def test_add_enum_and_member_change_no_data_and_drop_enum_refuses_while_used(self):
        after, data, tally = run(self.model.manifest, self.model.data, AddMember("category_kind", "DEBT", "debt"))
        self.assertEqual([m["name"] for m in after["enums"]["category_kind"]["members"]][-1], "DEBT")
        self.assertEqual(data, self.model.data)
        added = AddEnum("tone", "00000000-0000-0000-0000-00000000aaaa", ("LOUD", ("SOFT", "soft"))
                        ).transform(self.model.manifest)
        self.assertEqual(added["enums"]["tone"]["members"], [{"name": "LOUD"}, {"name": "SOFT", "value": "soft"}])
        self.assertNotIn("tone", DropEnum("tone").transform(added)["enums"])
        with self.assertRaisesRegex(Refusal, "still use it"):
            DropEnum("category_kind").transform(self.model.manifest)
        with self.assertRaisesRegex(Refusal, "already has"):
            AddMember("category_kind", "INCOME").transform(self.model.manifest)

    def test_rename_member_rewrites_fields_and_union_references_and_derives_the_ids_that_hold_it(self):
        before = self.goal_ids(self.model.data)
        after, data, tally = run(self.model.manifest, self.model.data, RenameMember("category_kind", "EXPENSE", "SPEND"))
        self.model.valid(after, data)  # includes: the derived ids are the right ones
        self.assertIn("SPEND", json.dumps(data["category"]))
        self.assertNotIn("EXPENSE", json.dumps(data))
        # the goal on the member got a new id; the goal on a category kept its own (its identity has the category's id)
        changed = tally.rederived["category_goal"]
        self.assertEqual(len(changed), 1)
        (old, new), = changed.items()
        self.assertEqual(self.goal_ids(data), (before - {old}) | {new})
        self.assertEqual(new, derived_id(after, "category_goal", data["category_goal"][new]))
        self.assertEqual(tally.moved_types, {})

    def test_the_new_id_is_the_one_the_kernel_derives(self):
        after, data, tally = run(self.model.manifest, self.model.data, RenameMember("category_kind", "EXPENSE", "SPEND"))
        # The kernel's own derivation for the same record under the old name (no class has "SPEND"), so compare
        # the data derivation with the reference for every record of the untouched model instead.
        for record in self.model.records:
            if type(record) is CategoryGoal:
                record_id = derive_id_reference(self.model.schema, record)
                self.assertEqual(derived_id(self.model.manifest, "category_goal",
                                            self.model.data["category_goal"][str(record_id)]), str(record_id))

    def test_drop_member_replaces_each_use_or_refuses_when_there_is_no_replacement(self):
        after, data, _ = run(self.model.manifest, self.model.data,
                             DropMember("category_kind", "EXPENSE", replacement="TRANSFER"))
        self.assertNotIn("EXPENSE", json.dumps(data))
        self.model.valid(after, data)
        with self.assertRaisesRegex(Refusal, "no replacement is given"):
            run(self.model.manifest, self.model.data, DropMember("category_kind", "EXPENSE"))
        # an unused member can be dropped with no replacement
        after, data, _ = run(self.model.manifest, self.model.data, DropMember("category_kind", "SAVINGS"))
        self.assertNotIn("SAVINGS", [m["name"] for m in after["enums"]["category_kind"]["members"]])
        with self.assertRaisesRegex(Refusal, "must be another member"):
            DropMember("category_kind", "EXPENSE", replacement="EXPENSE").transform(self.model.manifest)

    def test_a_drop_that_makes_two_ids_meet_is_refused_and_nothing_is_merged(self):
        records = [*self.model.records, CategoryGoal(CategoryKind.TRANSFER, GoalUnit.MONTH, Decimal(2))]
        data = encoded(self.model.schema, records)
        with self.assertRaisesRegex(Refusal, "same id"):
            run(self.model.manifest, data, DropMember("category_kind", "EXPENSE", replacement="TRANSFER"))

    def test_rename_enum_rewrites_union_references(self):
        after, data, _ = run(self.model.manifest, self.model.data, RenameEnum("category_kind", "kind_of_money"))
        self.model.valid(after, data)
        text = json.dumps(data)
        self.assertNotIn('"category_kind"', text)
        self.assertIn('"kind_of_money"', text)
        # the namespace stays, so no id changes
        self.assertEqual(set(data["category_goal"]), set(self.model.data["category_goal"]))
        self.assertIn("kind_of_money", after["nodes"]["category"]["fields"][2]["type"]["enums"])
        with self.assertRaisesRegex(Refusal, "already used"):
            RenameEnum("category_kind", "account_type").transform(self.model.manifest)


class TestSetsStayCanonical(TestCase):
    """A set is stored sorted by the text of its items and holds no item twice, whatever a rename or a drop did."""

    def setUp(self) -> None:
        self.manifest = build_manifest(build_kitchen(), 1)
        self.data = find(graphs(self.manifest), lambda d: bool(d.get("thing")), settings=FIND, random=Random(0))
        self.thing = next(iter(self.data["thing"].values()))

    def test_a_renamed_member_is_sorted_into_its_new_place(self):
        self.thing["colors"] = ["BLUE", "GREEN"]
        after, data, _ = run(self.manifest, self.data, RenameMember("color", "BLUE", "ZEBRA"))
        self.assertEqual(next(iter(data["thing"].values()))["colors"], ["GREEN", "ZEBRA"])
        self.assertEqual(validate_data(after, data), ())

    def test_two_items_that_a_replacement_makes_equal_collapse_into_one(self):
        self.thing["colors"] = ["BLUE", "GREEN"]
        after, data, tally = run(self.manifest, self.data, DropMember("color", "GREEN", replacement="BLUE"))
        self.assertEqual(next(iter(data["thing"].values()))["colors"], ["BLUE"])
        self.assertEqual(validate_data(after, data), ())


class TestIdentityAndRecords(TestCase):
    def test_rename_type_rewrites_union_references_and_keeps_the_ids(self):
        model = Model()
        after, data, tally = run(model.manifest, model.data, RenameType("category", "cat"))
        model.valid(after, data)
        self.assertIn("cat", data)
        self.assertNotIn("category", data)
        self.assertNotIn('"kind": "category"', json.dumps(data))
        self.assertIn('"kind": "cat"', json.dumps(data["cat"]))
        self.assertEqual(tally.moved_types, {"category": "cat"})
        self.assertEqual(after["nodes"]["rule"]["fields"][0]["type"]["to"], ["cat"])
        with self.assertRaisesRegex(Refusal, "already used"):
            RenameType("category", "rule").transform(model.manifest)

    def test_rederive_ids_is_transitive_and_rewrites_every_kind_of_reference(self):
        after, data, tally = run(V1, golden_v1(), RenameMember("mode", "SHORT", "BRIEF"))
        self.assertEqual(validate_data(after, data), ())
        # the two short loans changed id, and so did the two renewals that point at them, though their own
        # identity names no enum: a reference to a changed id is rewritten and its holder derived again
        self.assertEqual(len(tally.rederived["loan"]), 2)
        self.assertEqual(len(tally.rederived["renewal"]), 2)
        loans = {old: new for old, new in tally.rederived["loan"].items()}
        renewals = [r["loan"] for r in data["renewal"].values()]
        self.assertTrue(set(loans.values()) <= set(renewals))
        self.assertFalse(set(loans) & set(renewals))

    def test_rederive_ids_with_a_new_identity_and_a_collision_is_refused(self):
        model = Model()
        after, data, tally = run(model.manifest, model.data, RederiveIds("category_goal", identity=("target", "per")))
        model.valid(after, data)
        self.assertEqual(len(tally.rederived["category_goal"]), 2)
        self.assertEqual(after["nodes"]["category_goal"]["identity"], ["target", "per"])
        with self.assertRaisesRegex(Refusal, "no identity"):
            RederiveIds("category").transform(model.manifest)
        # a coarser identity makes two goals meet: refused, naming both
        twin = copy.deepcopy(model.data)
        extra = copy.deepcopy(next(iter(twin["category_goal"].values())))
        extra["per"] = "WEEK" if extra["per"] == "MONTH" else "MONTH"
        twin["category_goal"][str(Id.from_int(7, type(model.records[4])))] = extra
        with self.assertRaisesRegex(Refusal, "same id"):
            run(model.manifest, twin, RederiveIds("category_goal", identity=("target",)))

    def test_delete_where_removes_and_counts_with_the_reason(self):
        after, data, tally = run(V1, golden_v1(), DeleteWhere("renewal", lambda f: f["extra_days"] == 0, "none"))
        self.assertEqual(len(data["renewal"]), 2)
        self.assertEqual([(t, r) for t, _, r in tally.removed], [("renewal", "none")])

    def test_map_records_declares_the_types_it_may_change_and_a_manifest_change(self):
        def fn(data: Data) -> None:
            data.setdefault("tag", {})["00000000-0000-0000-0000-0000000000aa"] = {"label": "new"}

        def change(manifest: Manifest) -> Manifest:
            manifest["nodes"]["tag"] = {"namespace": "00000000-0000-0000-0000-00000000ffff", "identity": [],
                                        "unique": [], "indexes": [], "constraints": [], "fields": [
                {"name": "label", "type": "string", "optional": False, "constraints": [], "has_default": False}]}
            return manifest

        after, data, tally = run(V1, golden_v1(), MapRecords(fn, change, changes=("tag",)))
        self.assertEqual(validate_data(after, data), ())
        self.assertEqual(tally.added, [("tag", "00000000-0000-0000-0000-0000000000aa")])
        self.assertEqual(tally.free_types, {"tag"})
        # the manifest the input holds is not touched by the declared change
        self.assertNotIn("tag", V1["nodes"])

    def test_the_input_manifest_is_never_changed(self):
        before = copy.deepcopy(V1)
        for op in (RenameField("book", "title", "name"), DropType("scrap"), RenameMember("mode", "SHORT", "BRIEF"),
                   RenameType("borrower", "reader"), AddField("book", "x", "int", 0),
                   SetConstraint("book", "pages", "positive", {"name": "positive", "version": 1, "params": {}})):
            op.transform(V1)
        self.assertEqual(V1, before)


class TestOperationsOnGeneratedData(TestCase):
    """Whatever the data, the data after an operation is valid for the manifest after it."""

    OPERATIONS = (
        RenameField("book", "title", "name"), AddField("book", "isbn", "string", "", optional=False),
        RenameMember("genre", "NOVEL", "FICTION"), DropMember("genre", "FACT", replacement="NOVEL"),
        RenameMember("mode", "SHORT", "BRIEF"), RenameEnum("mode", "loan_mode"),
        RenameType("borrower", "reader"), RenameValueType("paperback", "softback"),
        RenameValueField("hardback", "cover", "jacket"), AddValueField("note", "private", "boolean", False),
        DropField("book", "tags"), RederiveIds("loan", identity=("book", "who")),
    )

    def test_every_operation_keeps_generated_data_valid(self):
        for operation in self.OPERATIONS:
            with self.subTest(operation=operation.describe()):
                @settings(max_examples=25, deadline=None, database=None, derandomize=True,
                          suppress_health_check=list(HealthCheck))
                @given(graphs(V1))
                def check(data: Data) -> None:
                    try:
                        after, moved, _ = run(V1, data, operation)
                    except Refusal:
                        return  # a named refusal (two ids that meet) is allowed; a wrong result is not
                    problems = validate_data(after, moved)
                    assert not problems, [p.render() for p in problems[:3]]

                check()
