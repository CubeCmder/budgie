"""An optional enum in an identity (``GroupGoal(group, per)``, where ``per`` may be none) works in every path that
derives or checks an id: the plain derivation, the compiled one, the check of data from a manifest alone (P2), a commit
and a bulk load. ``None`` is a member of the identity like any other value: a total is a goal of its own."""
import copy
import random
from decimal import Decimal
from unittest import TestCase

from graph_testmodel import Group, GroupGoal, GoalUnit, build_schema
from hypothesis import given, settings
from hypothesis import strategies as st

from budgie.graph import CommitRejected, DataCode, Graph, IdentityMismatch
from budgie.graph.datacheck import derived_id, validate_data
from budgie.graph.encoding import codec_of
from budgie.graph.identity import compile_deriver, derive_id_reference
from budgie.graph.manifest import build_manifest

SCHEMA = build_schema()
MANIFEST = build_manifest(SCHEMA, 1)
UNITS = [None, *GoalUnit]


def data_of(graph: Graph) -> dict:
    codec = codec_of(SCHEMA)
    out: dict = {}
    for cls in SCHEMA.types:
        for record in graph.all(cls).values():
            out.setdefault(SCHEMA.name_of(cls), {})[str(record.id)] = codec.encode_fields(record, graph.index.kind_of)
    return out


class TestOptionalEnumInAnIdentity(TestCase):
    def setUp(self):
        self.group = Group("Trip")
        self.goals = [GroupGoal(self.group.id, unit, Decimal(10 + i)) for i, unit in enumerate(UNITS)]
        self.graph, _ = Graph.empty(SCHEMA).commit(put=[self.group, *self.goals])

    def stored(self):
        return list(self.graph.all(GroupGoal).values())

    def test_every_unit_and_none_are_different_ids_and_all_are_stored(self):
        self.assertEqual(len(UNITS), len({goal.id for goal in self.stored()}))
        self.assertEqual({None, *GoalUnit}, {goal.per for goal in self.stored()})

    def test_the_plain_the_compiled_and_the_data_derivations_agree_for_none_and_for_each_member(self):
        compiled = compile_deriver(SCHEMA, GroupGoal)
        data = data_of(self.graph)["group_goal"]
        for goal in self.stored():
            with self.subTest(per=goal.per):
                reference = derive_id_reference(SCHEMA, goal)
                self.assertEqual(reference, goal.id)
                self.assertEqual(reference, compiled(goal))
                self.assertEqual(reference, SCHEMA.derive_id(goal))
                self.assertEqual(str(reference), derived_id(MANIFEST, "group_goal", data[str(goal.id)]))

    def test_the_validator_of_data_accepts_the_ids_and_names_a_wrong_one(self):
        data = data_of(self.graph)
        self.assertEqual((), validate_data(MANIFEST, data))
        broken = copy.deepcopy(data)
        total = next(i for i, f in broken["group_goal"].items() if f["per"] is None)
        broken["group_goal"][total]["per"] = "WEEK"          # a total made a weekly goal, and its id left as it was
        self.assertIn(DataCode.IDENTITY, {p.code for p in validate_data(MANIFEST, broken)})

    def test_a_total_and_a_unit_are_two_goals_but_two_totals_are_one(self):
        again = GroupGoal(self.group.id, None, Decimal(99))
        graph, _ = self.graph.commit(put=[again])
        self.assertEqual(len(UNITS), len(graph.all(GroupGoal)))                    # the total was replaced, not added
        with self.assertRaises(CommitRejected) as caught:
            Graph.empty(SCHEMA).commit(put=[self.group, again, GroupGoal(self.group.id, None, Decimal(5))])
        self.assertTrue(caught.exception.violations)

    def test_a_bulk_load_checks_the_id_of_a_total_like_a_commit_does(self):
        weekly = next(goal for goal in self.stored() if goal.per is GoalUnit.WEEK)
        forged = GroupGoal(self.group.id, None, Decimal(1), id=weekly.id)       # a total that holds the id of the weekly goal
        for build in (lambda: Graph.load(SCHEMA, [self.group, forged]),
                      lambda: Graph.empty(SCHEMA).commit(put=[self.group, forged])):
            with self.assertRaises(CommitRejected) as caught:
                build()
            self.assertTrue(any(isinstance(v, IdentityMismatch) for v in caught.exception.violations))

    @settings(max_examples=60, deadline=None)
    @given(st.lists(st.sampled_from(UNITS), unique=True, min_size=1, max_size=len(UNITS)), st.integers(0, 2 ** 31))
    def test_any_set_of_units_loads_as_it_commits_and_passes_the_validator(self, units, seed):
        rng = random.Random(seed)
        goals = [GroupGoal(self.group.id, unit, Decimal(rng.randint(1, 99))) for unit in units]
        committed, _ = Graph.empty(SCHEMA).commit(put=[self.group, *goals])
        loaded = Graph.load(SCHEMA, [self.group, *goals])
        self.assertEqual(dict(committed.all(GroupGoal)), dict(loaded.all(GroupGoal)))
        self.assertEqual(len(units), len(loaded.all(GroupGoal)))
        self.assertEqual((), validate_data(MANIFEST, data_of(loaded)))
