"""The one validator (P2): it runs from a manifest alone, and it must agree with what the kernel's own commit says
about the same data (the constraints of the vocabulary, derived ids, references and unique keys)."""
import copy
import json
from unittest import TestCase

import toy_v1
from graph_testmodel import build_schema
from graph_world import make_world
from hypothesis import HealthCheck, given, settings
from manifest_strategies import graphs
from toy_golden_data import make_v1

from budgie.graph import CommitRejected, DataCode, Graph
from budgie.graph.datacheck import derived_id, validate_data
from budgie.graph.encoding import codec_of
from budgie.graph.identity import derive_id_reference
from budgie.graph.manifest import build_manifest
from budgie.graph.migrate import graph_from_data


def world_data():
    world = make_world()
    codec = codec_of(world.schema)
    data = {}
    for cls in world.schema.types:
        for record in world.graph.all(cls).values():
            data.setdefault(world.schema.name_of(cls), {})[str(record.id)] = codec.encode_fields(
                record, world.graph.index.kind_of)
    return world, data


MANIFEST = build_manifest(build_schema(), 1)


def kinds(data) -> set[DataCode]:
    return {p.code for p in validate_data(MANIFEST, data)}


class TestValidateData(TestCase):
    def test_the_world_is_valid_and_the_kernel_agrees(self):
        world, data = world_data()
        self.assertEqual(validate_data(MANIFEST, data), ())
        graph_from_data(world.schema, data)

    def test_the_derived_id_is_the_kernels_for_every_record_with_an_identity(self):
        world, data = world_data()
        found = 0
        for cls in world.schema.types:
            if not world.schema.decl(cls).identity:
                continue
            for record in world.graph.all(cls).values():
                name = world.schema.name_of(cls)
                self.assertEqual(derived_id(MANIFEST, name, data[name][str(record.id)]),
                                 str(derive_id_reference(world.schema, record)))
                found += 1
        self.assertGreaterEqual(found, 3)

    def test_the_identity_order_is_the_declared_order_not_alphabetical(self):
        # Loan is identified by (book, who, mode); sorted, it would be (book, mode, who) and every id would differ.
        data = make_v1()
        schema = toy_v1.build_schema()
        manifest = build_manifest(schema, 1)
        self.assertEqual(validate_data(manifest, data), ())
        graph = graph_from_data(schema, data)
        for loan in graph.all(toy_v1.Loan).values():
            self.assertEqual(derived_id(manifest, "loan", data["loan"][str(loan.id)]),
                             str(derive_id_reference(schema, loan)))

    def test_each_kind_of_fault_is_found_and_the_kernel_refuses_the_same_data(self):
        world, data = world_data()
        account = next(i for i, f in data["account"].items() if f["name"] == "Chequing")
        txn = next(iter(data["transaction"]))
        person = next(iter(data["person"]))
        cases = {}

        bad = copy.deepcopy(data)
        bad["transaction"][txn]["account"] = "00000000-0000-0000-0000-000000000abc"
        cases[DataCode.DANGLING] = bad
        bad = copy.deepcopy(data)
        bad["transaction"][txn]["account"] = person  # a person where an account is expected
        cases[DataCode.WRONG_KIND] = bad
        bad = copy.deepcopy(data)
        bad["transaction"][txn]["amount"] = "twelve"
        cases[DataCode.BAD_VALUE] = bad
        bad = copy.deepcopy(data)
        copy_id = "00000000-0000-0000-0000-0000000000f1"
        bad["account"][copy_id] = {**bad["account"][account], "name": "  CHEQUING "}  # the same name, same owner
        cases[DataCode.UNIQUE] = bad
        bad = copy.deepcopy(data)
        key = next(iter(bad["categorization"]))
        bad["categorization"]["00000000-0000-0000-0000-0000000000f2"] = bad["categorization"].pop(key)
        cases[DataCode.IDENTITY] = bad
        bad = copy.deepcopy(data)
        bad["person"][txn] = {"name": "x", "color": "y"}  # an id that is already a transaction's
        cases[DataCode.ID_COLLISION] = bad
        bad = copy.deepcopy(data)
        bad["rule"][next(iter(bad["rule"]))]["spec"]["pattern"] = "   "  # non_blank
        cases[DataCode.CONSTRAINT] = bad
        bad = copy.deepcopy(data)
        bad["ghost"] = {txn.replace("0", "1", 1): {}}
        cases[DataCode.UNKNOWN_TYPE] = bad
        for expected, broken in cases.items():
            with self.subTest(expected=expected):
                self.assertIn(expected, kinds(broken))
        for expected in (DataCode.DANGLING, DataCode.WRONG_KIND, DataCode.UNIQUE, DataCode.IDENTITY, DataCode.CONSTRAINT):
            with self.subTest(kernel=expected), self.assertRaises(CommitRejected):
                records, problems = codec_of(world.schema).decode_rows(
                    (t, i, json.dumps(f)) for t, rows in cases[expected].items() for i, f in rows.items())
                self.assertEqual(problems, [])
                Graph.load(world.schema, records)

    def test_a_pair_that_the_constraint_orders_wrongly_is_found(self):
        world, data = world_data()
        data["rule"][next(iter(data["rule"]))]["limits"] = [{"minimum": "5", "maximum": "2"}]
        self.assertEqual({p.code for p in validate_data(MANIFEST, data)}, {DataCode.CONSTRAINT})

    def test_a_constraint_the_manifest_names_but_this_code_does_not_have_is_reported(self):
        manifest = copy.deepcopy(MANIFEST)
        manifest["nodes"]["transaction"]["fields"][2]["constraints"].append(
            {"name": "palindrome", "version": 1, "params": {}})
        self.assertIn(DataCode.UNKNOWN_CONSTRAINT, {p.code for p in validate_data(manifest, {})})

    def test_data_that_passes_is_data_the_kernel_loads(self):
        schema = build_schema()

        @settings(max_examples=60, deadline=None, database=None, derandomize=True,
                  suppress_health_check=list(HealthCheck))
        @given(graphs(MANIFEST))
        def check(data):
            self.assertEqual(validate_data(MANIFEST, data), ())
            graph_from_data(schema, data)

        check()
