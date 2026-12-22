"""The checks that run before any user data is touched: T1 snapshots, T2 generated tests, T3 golden files, T4 the
lock (design 6.2). Each is proven by breaking exactly the thing it guards and seeing it fail in its own way."""
import copy
import itertools
import json
import tempfile
from pathlib import Path
from unittest import TestCase

import toy_steps
import toy_v1
import toy_v2
import toy_v3
from hypothesis import HealthCheck, given, settings
from manifest_strategies import graphs
from migration_checks import check_migration

from budgie.graph.datacheck import validate_data
from budgie.graph.encoding import canonical_json
from budgie.graph.manifest import hash_projection, manifest_hash
from budgie.graph.migrate import (
    ConvertField, MigrationPlan, Operation, Step, migrate_data, step_manifest,
)
from budgie.graph.operations import Context, apply_transforms
from budgie.graph.snapshots import (
    check_lock, check_snapshots, load_snapshots, write_lock, write_snapshot,
)

HERE = Path(__file__).parent
SNAPSHOTS = load_snapshots(HERE / "toy_snapshots")
PLAN = MigrationPlan(toy_steps.STEPS, SNAPSHOTS)
SCHEMAS = {1: toy_v1.build_schema(), 2: toy_v2.build_schema(), 3: toy_v3.build_schema()}
CURRENT = toy_v3.build_schema()

PROFILE = settings(max_examples=40, deadline=None, database=None, derandomize=True,
                   suppress_health_check=list(HealthCheck))


def with_step(version: int, edit) -> MigrationPlan:
    """The toy plan with one step's operations changed by ``edit`` (the snapshots stay the committed ones)."""
    steps = [Step(s.version, tuple(edit(list(s.operations))) if s.version == version else s.operations)
             for s in toy_steps.STEPS]
    return MigrationPlan(steps, SNAPSHOTS)


def replace_op(operations: list[Operation], kind: type, new: Operation) -> list[Operation]:
    return [new if isinstance(op, kind) and (not isinstance(new, ConvertField) or op.name == new.name) else op
            for op in operations]


class TestT1Snapshots(TestCase):
    def test_the_committed_snapshots_are_the_generated_manifests_and_the_steps_lead_between_them(self):
        found = check_snapshots(toy_steps.STEPS, SNAPSHOTS, CURRENT, 3)
        self.assertTrue(found.ok, found.report())

    def test_a_class_change_with_no_step_fails_and_suggests_operations_without_guessing_a_rename(self):
        # The classes say `room`; the snapshot says `place`: a schema change that no step and no snapshot covers.
        stale = copy.deepcopy(SNAPSHOTS)
        for entry in stale[3]["nodes"]["shelf"]["fields"]:
            if entry["name"] == "room":
                entry["name"] = "place"
        found = check_snapshots(toy_steps.STEPS, stale, CURRENT, 3)
        self.assertFalse(found.ok)
        self.assertIn("no longer match the snapshot of version 3", found.problems[0])
        suggestions = "\n".join(found.suggestions)
        self.assertIn("drop_field('shelf', 'place')", suggestions)
        self.assertIn("add_field('shelf', 'room'", suggestions)
        self.assertIn("possible rename in shelf: 'place' -> 'room'", suggestions)
        self.assertIn("must be confirmed by hand", suggestions)
        # the rename is only a note: no line proposes rename_field as the one suggestion
        self.assertTrue(all(line.startswith("possible rename") or "rename_field" not in line
                            for line in found.suggestions))
        self.assertIn("Suggested operations", found.report())

    def test_a_new_class_with_no_snapshot_of_its_version_fails(self):
        found = check_snapshots(toy_steps.STEPS, {k: v for k, v in SNAPSHOTS.items() if k != 3}, CURRENT, 3)
        self.assertFalse(found.ok)
        self.assertIn("no snapshot of it", found.problems[0])
        self.assertTrue(any("add_type('summary'" in s for s in found.suggestions), found.suggestions)

    def test_a_step_whose_transform_is_wrong_for_a_type_with_no_records_fails(self):
        class Wrong(Operation):
            """Declares in the manifest that a field of ``guest`` is renamed; the snapshot says it is not."""

            def describe(self) -> str:
                return "declares a rename that the next snapshot does not have"

            def transform(self, manifest):
                out = copy.deepcopy(manifest)
                next(e for e in out["nodes"]["guest"]["fields"] if e["name"] == "name")["name"] = "title"
                return out

            def apply(self, context: Context) -> None:
                for fields in context.data.get("guest", {}).values():
                    fields["title"] = fields.pop("name")

        wrong = Step(2, (Wrong(), *toy_steps.STEP_2.operations))
        found = check_snapshots([wrong, toy_steps.STEP_3], SNAPSHOTS, CURRENT, 3)
        self.assertFalse(found.ok)
        self.assertIn("does not lead from snapshot 1 to snapshot 2", found.problems[0])
        self.assertTrue(any("guest" in line for line in found.problems), found.problems)
        # No guest exists in this run, so the data is valid before and after: the engine sees nothing wrong.
        self.assertEqual(migrate_data(MigrationPlan([wrong, toy_steps.STEP_3], SNAPSHOTS), {}, 1).data, {})

    def test_a_step_that_leaves_out_what_the_snapshot_has_fails(self):
        found = check_snapshots([toy_steps.STEP_2, Step(3, toy_steps.STEP_3.operations[:-1])], SNAPSHOTS, CURRENT, 3)
        self.assertFalse(found.ok)
        self.assertIn("step to version 3 does not lead", found.problems[0])

    def test_a_missing_step_fails(self):
        found = check_snapshots([toy_steps.STEP_2], SNAPSHOTS, CURRENT, 3)
        self.assertIn("there is no step to version 3", found.problems)

    def test_the_tool_writes_the_snapshot_that_the_loader_reads_back(self):
        with tempfile.TemporaryDirectory() as folder:
            for module in (toy_v1, toy_v2, toy_v3):
                write_snapshot(folder, module.build_schema(), module.VERSION)
            written = load_snapshots(folder)
            self.assertEqual({v: manifest_hash(m) for v, m in written.items()},
                             {v: manifest_hash(m) for v, m in SNAPSHOTS.items()})
            self.assertEqual((Path(folder) / "v2.json").read_text(), (HERE / "toy_snapshots" / "v2.json").read_text())

    def test_a_difference_that_the_hash_does_not_cover_is_a_note_and_not_a_failure(self):
        soft = copy.deepcopy(SNAPSHOTS)
        for entry in soft[3]["nodes"]["shelf"]["fields"]:
            if entry["name"] == "room":
                entry["default"] = "elsewhere"
        found = check_snapshots(toy_steps.STEPS, soft, CURRENT, 3)
        self.assertTrue(found.ok)
        self.assertEqual(len(found.notes), 1)
        self.assertIn("not cover", found.notes[0])


class TestT2Generated(TestCase):
    def test_every_supported_version_migrates_or_is_refused_by_name_and_always_the_same(self):
        for version in (1, 2):
            with self.subTest(version=version):
                seen: set[str] = set()

                @PROFILE
                @given(graphs(SNAPSHOTS[version]))
                def run(data):
                    seen.add(check_migration(PLAN, CURRENT, version, data))

                run()
                self.assertEqual(seen, {"migrated"})

    def test_the_generator_makes_valid_data_of_every_type_and_the_steps_see_ids_derived_again(self):
        counts: dict[str, int] = {}
        ids = 0

        @PROFILE
        @given(graphs(SNAPSHOTS[1]))
        def run(data):
            nonlocal ids
            self.assertEqual(validate_data(SNAPSHOTS[1], data), ())
            for name, records in data.items():
                counts[name] = counts.get(name, 0) + len(records)
            ids += len(migrate_data(PLAN, data, 1).report.rederived_ids())

        run()
        for name in SNAPSHOTS[1]["nodes"]:
            self.assertGreater(counts.get(name, 0), 0, name)
        self.assertGreater(ids, 0)

    def test_a_step_that_corrupts_only_some_data_is_found_by_the_generated_tests(self):
        # `pages` become 0 for long books, against the new rule that a book has a page; no golden file has one
        # (the golden pages are 320, 0 and 210), so only a generated graph can find it.
        broken = with_step(2, lambda ops: replace_op(ops, ConvertField, ConvertField(
            "book", "pages", lambda n: 0 if n > 12 else max(n, 1))))

        @PROFILE
        @given(graphs(SNAPSHOTS[1]))
        def run(data):
            check_migration(broken, CURRENT, 1, data)

        with self.assertRaisesRegex(AssertionError, "failed in P2.*positive"):
            run()

    def test_a_step_that_is_not_deterministic_is_found(self):
        counter = itertools.count()
        broken = with_step(2, lambda ops: replace_op(ops, ConvertField, ConvertField(
            "book", "pages", lambda n: max(n, 1) + next(counter) % 2)))

        @PROFILE
        @given(graphs(SNAPSHOTS[1]))
        def run(data):
            check_migration(broken, CURRENT, 1, data)

        with self.assertRaisesRegex(AssertionError, "different results"):
            run()


GOLDEN = HERE / "toy_golden"


def golden(name: str) -> dict:
    return json.loads((GOLDEN / name).read_text(encoding="ascii"))  # type: ignore[no-any-return]


class TestT3GoldenFiles(TestCase):
    def test_each_old_version_migrates_to_the_expected_graph(self):
        for version in (1, 2):
            with self.subTest(version=version):
                result = migrate_data(PLAN, golden(f"v{version}_input.json"), version, schema=CURRENT)
                self.assertEqual(canonical_json(result.data), canonical_json(golden(f"v{version}_expected.json")))

    def test_the_expected_files_mean_what_they_should(self):
        """Read by hand when the files were made, and kept as sentences so the meaning is checked, not just the bytes."""
        data = migrate_data(PLAN, golden("v1_input.json"), 1, schema=CURRENT).data
        books = {b["name"]: b for b in data["book"].values()}
        self.assertEqual(books["A Field Guide to Moss"]["pages"], 1)  # 0 pages became the least allowed
        self.assertEqual(books["A Field Guide to Moss"]["genre"], "NONFICTION")  # FACT, replaced
        self.assertEqual(books["The Quiet Harbour"]["genre"], "FICTION")  # NOVEL, renamed
        self.assertEqual(books["The Quiet Harbour"]["binding"], {"type": "hardback", "jacket": "blue cloth"})
        self.assertEqual(books["Salt and Ink"]["binding"], {"type": "softback", "glue": "hot melt"})
        self.assertEqual([(n["stars"], n["private"]) for n in books["The Quiet Harbour"]["notes"]],
                         [(5, False), (1, False)])  # 9 -> 5 and 0 -> 1 on the new scale
        self.assertEqual(sorted(s["name"] for s in data["shelf"].values()), ["Fiction wall", "Reference"])
        self.assertEqual(sorted(s["books"] for s in data["summary"].values()), [1, 2])
        self.assertNotIn("scrap", data)
        self.assertEqual(sorted(r["extra_days"] for r in data["renewal"].values()), [3, 7])  # the 0-day one is gone
        for loan_id, loan in data["loan"].items():
            self.assertEqual(sorted(r["loan"] for r in data["renewal"].values() if r["loan"] == loan_id),
                             [loan_id] if loan["days"] in (3, 7) else [])
        self.assertEqual(sorted(l["mode"] for l in data["loan"].values()), ["BRIEF", "BRIEF", "LONG"])
        self.assertEqual({k["kind"] for k in (l["who"] for l in data["loan"].values())}, {"reader", "guest"})

    def test_a_step_that_is_valid_but_wrong_in_meaning_is_found_only_by_the_golden_file(self):
        # every book gets one page: valid, deterministic, nothing refused, and wrong
        wrong = with_step(2, lambda ops: replace_op(ops, ConvertField, ConvertField("book", "pages", lambda n: 1)))

        @PROFILE
        @given(graphs(SNAPSHOTS[1]))
        def generated(data):
            check_migration(wrong, CURRENT, 1, data)

        generated()  # the generated tests have no oracle for meaning and pass
        found = migrate_data(wrong, golden("v1_input.json"), 1, schema=CURRENT).data
        self.assertNotEqual(canonical_json(found), canonical_json(golden("v1_expected.json")))


class TestT4Lock(TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.lock = self.folder / "lock.json"
        write_lock(self.lock, SNAPSHOTS, toy_steps.STEPS)

    def test_the_committed_lock_holds_for_the_committed_snapshots_and_steps(self):
        self.assertEqual(check_lock(HERE / "toy_snapshots" / "lock.json", SNAPSHOTS, toy_steps.STEPS), ())

    def test_an_edited_released_snapshot_fails_with_a_clear_message(self):
        edited = copy.deepcopy(SNAPSHOTS)
        edited[2]["nodes"]["book"]["fields"][0]["optional"] = True
        found = check_lock(self.lock, edited, toy_steps.STEPS)
        self.assertEqual(len(found), 1)
        self.assertIn("the locked snapshot of version 2 was edited after it was locked", found[0])
        self.assertIn("write_lock", found[0])

    def test_an_edited_released_step_fails(self):
        edited = [toy_steps.STEP_2, Step(3, (*toy_steps.STEP_3.operations[:-1], ConvertField(
            "shelf", "room", lambda v: v.upper())))]
        found = check_lock(self.lock, SNAPSHOTS, edited)
        self.assertEqual(len(found), 1)
        self.assertIn("the locked step of version 3 was edited", found[0])

    def test_editing_the_source_of_a_function_of_a_step_fails(self):
        def at_least_one(pages):
            return max(pages, 1)

        def at_least_one_too(pages):
            return max(pages, 1)

        def at_least_two(pages):
            return max(pages, 2)

        def step_with(fn):
            ops = list(toy_steps.STEP_2.operations)
            ops[7] = ConvertField("book", "pages", fn)
            return Step(2, tuple(ops))

        self.assertEqual(step_with(at_least_one).fingerprint(), step_with(at_least_one).fingerprint())
        self.assertNotEqual(step_with(at_least_one).fingerprint(), step_with(at_least_two).fingerprint())
        # the name of a function is part of its source, so a renamed function is an edit too
        self.assertNotEqual(step_with(at_least_one).fingerprint(), step_with(at_least_one_too).fingerprint())

    def test_a_removed_released_file_fails_until_the_lock_is_approved_again(self):
        found = check_lock(self.lock, {k: v for k, v in SNAPSHOTS.items() if k != 1}, toy_steps.STEPS[1:])
        self.assertEqual(len(found), 2)
        self.assertTrue(all("is missing" in line for line in found))

    def test_a_new_version_does_not_fail_the_lock(self):
        extra = copy.deepcopy(SNAPSHOTS[3])
        extra["version"] = 4
        extra["nodes"]["shelf"]["fields"].append({"name": "x", "type": "int", "optional": False, "constraints": [],
                                                  "has_default": False})
        newer = {**SNAPSHOTS, 4: extra}
        step = Step(4, ())
        self.assertEqual(check_lock(self.lock, newer, [*toy_steps.STEPS, step]), ())
        write_lock(self.lock, newer, [*toy_steps.STEPS, step])  # approving it is a deliberate act
        self.assertEqual(check_lock(self.lock, newer, [*toy_steps.STEPS, step]), ())

    def test_the_steps_transforms_and_the_lock_agree_on_what_a_step_is(self):
        self.assertEqual(hash_projection(step_manifest(SNAPSHOTS[1], toy_steps.STEP_2)),
                         hash_projection(SNAPSHOTS[2]))
        self.assertEqual(apply_transforms(SNAPSHOTS[2], toy_steps.STEP_3.operations)["nodes"].keys(),
                         SNAPSHOTS[3]["nodes"].keys())
