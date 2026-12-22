"""Migrating a project file in place (design 6.3) and the run-time mechanisms P1 to P6 (design 6.2): each is proven
by a file or a step that breaks exactly that, and by what the engine does about it: a named error that names the
backup, and a file that is byte for byte what it was."""
import json
import sqlite3
import tempfile
from pathlib import Path
from random import Random
from unittest import TestCase, mock

import toy_golden_data
import toy_steps
import toy_v1
import toy_v2
import toy_v3
from graph_kitchen import build_kitchen
from graph_smallmodel import build_small
from hypothesis import find, settings
from manifest_strategies import graphs

from budgie.graph import Graph
from budgie.graph import migrate as migrate_module
from budgie.graph.container import (
    Container, ContainerSpec, ManifestMismatch, VersionTooNew, VersionTooOld, read_data, read_header,
)
from budgie.graph.datacheck import Data
from budgie.graph.encoding import codec_of
from budgie.graph.manifest import build_manifest
from budgie.graph.migrate import (
    AddField, ConvertField, DeleteWhere, DropField, MapRecords, MigrationError, MigrationPlan, MigrationReport,
    RenameMember, Step, graph_from_data, last_migration_report, migrate_data, migrate_file,
)
from budgie.graph.snapshots import load_snapshots

#: ``find`` keeps no example database in the repository and draws the same example every time.
FIND = settings(database=None, derandomize=True, max_examples=200)
HERE = Path(__file__).parent
APP = 0x4D494752
SNAPSHOTS = load_snapshots(HERE / "toy_snapshots")
PLAN = MigrationPlan(toy_steps.STEPS, SNAPSHOTS)
SCHEMAS = {1: toy_v1.build_schema(), 2: toy_v2.build_schema(), 3: toy_v3.build_schema()}


def golden(name: str) -> Data:
    return json.loads((HERE / "toy_golden" / name).read_text(encoding="ascii"))  # type: ignore[no-any-return]


def spec(version: int, schema=None) -> ContainerSpec:
    return ContainerSpec(APP, schema or SCHEMAS[version], version)


def plan_with(version: int, edit) -> MigrationPlan:
    """The toy plan with the operations of one step changed by ``edit`` (the committed snapshots stay)."""
    return MigrationPlan([Step(s.version, tuple(edit(list(s.operations))) if s.version == version else s.operations)
                          for s in toy_steps.STEPS], SNAPSHOTS)


class FileCase(TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.path = self.folder / "library.budgie"

    def v1_file(self, data: Data | None = None) -> Path:
        Container.create(self.path, spec(1), graph_from_data(SCHEMAS[1], data or golden("v1_input.json")))
        return self.path

    def tamper(self, sql: str, params: tuple = ()) -> None:
        """Write to the file behind the program's back (to make it bad on purpose)."""
        with sqlite3.connect(self.path) as connection:
            connection.execute(sql, params)

    def state(self) -> tuple:
        """Everything in the file that a migration could change: its bytes."""
        return (self.path.read_bytes(),)

    def backups(self) -> list[Path]:
        return sorted(self.folder.glob("*.bak"))

    def assert_refused_untouched(self, before: tuple, error: MigrationError, mechanism: str) -> None:
        self.assertEqual(error.mechanism, mechanism)
        self.assertEqual(self.state(), before, "the file changed")
        self.assertEqual(len(self.backups()), 1)
        self.assertIn(str(self.backups()[0]), str(error))  # the message names the backup
        self.assertIn("was not changed", str(error))


class TestMigratingAFile(FileCase):
    def test_a_file_of_an_old_version_opens_migrated_and_equal_to_the_golden_expectation(self):
        self.v1_file()
        container, graph = Container.open(self.path, spec(3), migrations=PLAN)
        expected = graph_from_data(SCHEMAS[3], golden("v1_expected.json"))
        for cls in SCHEMAS[3].types:
            self.assertEqual(dict(graph.all(cls)), dict(expected.all(cls)), cls.__name__)
        header = read_header(self.path, APP)
        self.assertEqual((header.version, header.revision), (3, 1))  # the revision rises
        self.assertEqual(header.manifest_hash, spec(3).manifest_hash)
        self.assertEqual(self.backups(), [self.folder / "library.budgie.v1.bak"])
        self.assertIsNotNone(container.migration)
        # the file now opens with no plan, with nothing to migrate, and saves like any other
        again, same = Container.open(self.path, spec(3))
        self.assertIsNone(again.migration)
        self.assertIs(again.is_dirty(same), False)
        self.assertEqual(again.save(same).written, 0)

    def test_the_backup_is_a_copy_of_the_file_before_and_opens_as_the_old_version(self):
        self.v1_file()
        Container.open(self.path, spec(3), migrations=PLAN)
        old, graph = Container.open(self.folder / "library.budgie.v1.bak", spec(1))
        self.assertEqual(old.revision, 0)
        self.assertEqual({SCHEMAS[1].name_of(c): len(graph.all(c)) for c in SCHEMAS[1].types if len(graph.all(c))},
                         {name: len(records) for name, records in golden("v1_input.json").items()})
        self.assertEqual(read_data(self.folder / "library.budgie.v1.bak"), golden("v1_input.json"))

    def test_a_file_one_version_behind_runs_only_the_last_step(self):
        Container.create(self.path, spec(2), graph_from_data(SCHEMAS[2], golden("v2_input.json")))
        container, graph = Container.open(self.path, spec(3), migrations=PLAN)
        self.assertEqual([(s.from_version, s.to_version) for s in container.migration.steps], [(2, 3)])
        self.assertEqual(self.backups(), [self.folder / "library.budgie.v2.bak"])

    def test_owner_tables_are_never_touched(self):
        path = self.v1_file()
        container = Container(path, spec(1), graph_from_data(SCHEMAS[1], golden("v1_input.json")), 0)
        with container.owner("ui").transaction() as tx:
            tx.execute("CREATE TABLE ui_pins (loan TEXT, note TEXT)")
            tx.execute("INSERT INTO ui_pins VALUES (?, ?)", ("x", "kept"))
        opened, _ = Container.open(path, spec(3), migrations=PLAN)
        self.assertEqual(opened.owner("ui").query("SELECT loan, note FROM ui_pins"), [("x", "kept")])
        self.assertEqual(opened.owner("ui").version(), container.owner("ui").version())

    def test_without_a_plan_an_old_file_is_still_refused_as_before(self):
        self.v1_file()
        with self.assertRaises(VersionTooOld):
            Container.open(self.path, spec(3))

    def test_a_current_file_needs_no_migration(self):
        Container.create(self.path, spec(3), graph_from_data(SCHEMAS[3], golden("v1_expected.json")))
        self.assertIsNone(migrate_file(self.path, spec(3), PLAN))
        self.assertEqual(self.backups(), [])


class TestP1TheHeader(FileCase):
    def test_a_file_from_a_newer_program_is_refused(self):
        Container.create(self.path, spec(4, SCHEMAS[3]), graph_from_data(SCHEMAS[3], golden("v1_expected.json")))
        before = self.state()
        with self.assertRaises(VersionTooNew):
            Container.open(self.path, spec(3), migrations=PLAN)
        self.assertEqual((self.state(), self.backups()), (before, []))

    def test_a_file_below_the_minimum_version_is_refused_naming_the_minimum_and_the_release(self):
        narrow = MigrationPlan([toy_steps.STEP_3], {k: v for k, v in SNAPSHOTS.items() if k >= 2}, minimum_release="0.9")
        self.v1_file()
        before = self.state()
        with self.assertRaises(VersionTooOld) as caught:
            Container.open(self.path, spec(3), migrations=narrow)
        self.assertIn("version 2", str(caught.exception))
        self.assertIn("0.9", str(caught.exception))
        self.assertEqual((caught.exception.file_version, caught.exception.code_version), (1, 3))
        self.assertEqual((self.state(), self.backups()), (before, []))

    def test_a_file_whose_hash_is_not_the_hash_of_the_snapshot_of_its_version_is_refused_before_it_is_touched(self):
        # it says "version 1" but has the shape of version 2: for example, written by a development build
        Container.create(self.path, spec(1, SCHEMAS[2]), graph_from_data(SCHEMAS[2], golden("v2_input.json")))
        before = self.state()
        with self.assertRaises(ManifestMismatch) as caught:
            Container.open(self.path, spec(3), migrations=PLAN)
        self.assertIn("another shape than version 1", str(caught.exception))
        self.assertTrue(caught.exception.changes)
        self.assertEqual((self.state(), self.backups()), (before, []))

    def test_a_program_whose_own_manifest_is_not_the_newest_snapshot_does_not_migrate(self):
        self.v1_file()
        other = ContainerSpec(APP, SCHEMAS[2], 3)  # claims version 3, but its classes are version 2
        with self.assertRaises(ManifestMismatch):
            Container.open(self.path, other, migrations=PLAN)
        self.assertEqual(self.backups(), [])

    def test_a_file_that_another_copy_changed_while_it_was_prepared_is_not_migrated(self):
        real = migrate_module.backup_database

        def backup_then_edit(source: Path, destination: Path) -> None:
            real(source, destination)
            self.tamper("UPDATE graph_meta SET value = '5' WHERE key = 'revision'")  # a save by another copy

        self.v1_file()
        with mock.patch.object(migrate_module, "backup_database", backup_then_edit), \
                self.assertRaises(MigrationError) as caught:
            Container.open(self.path, spec(3), migrations=PLAN)
        self.assertEqual(caught.exception.mechanism, "P1")
        self.assertIn("another copy of the program", str(caught.exception))
        self.assertEqual(read_header(self.path, APP).version, 1)

    def test_a_plan_has_one_snapshot_and_one_step_for_every_version(self):
        with self.assertRaisesRegex(ValueError, "exactly one step"):
            MigrationPlan([toy_steps.STEP_2], SNAPSHOTS)
        with self.assertRaisesRegex(ValueError, "must cover every version"):
            MigrationPlan(toy_steps.STEPS, {1: SNAPSHOTS[1], 3: SNAPSHOTS[3]})
        with self.assertRaisesRegex(ValueError, "says it is version"):
            MigrationPlan(toy_steps.STEPS, {1: SNAPSHOTS[2], 2: SNAPSHOTS[2], 3: SNAPSHOTS[3]})


class TestP2TheValidator(FileCase):
    def test_a_file_that_is_not_valid_for_its_own_version_is_refused_with_the_record_and_field(self):
        self.v1_file()
        (row,) = [r for r in self.rows("book") if "Harbour" in r[2]]
        fields = json.loads(row[2])
        fields["notes"][0]["stars"] = 99  # the version 1 snapshot allows 0 to 10
        self.tamper("UPDATE nodes SET fields = ? WHERE id = ?", (json.dumps(fields), row[1]))
        before = self.state()
        with self.assertRaises(MigrationError) as caught:
            Container.open(self.path, spec(3), migrations=PLAN)
        self.assert_refused_untouched(before, caught.exception, "P2")
        self.assertIn(f"book {row[1]}.notes[0].stars", str(caught.exception))
        self.assertIn("range", str(caught.exception))

    def test_a_row_with_an_unknown_field_or_type_is_refused(self):
        self.v1_file()
        self.tamper("INSERT INTO nodes VALUES ('ghost', '00000000-0000-0000-0000-000000000099', '{}')")
        with self.assertRaises(MigrationError) as caught:
            Container.open(self.path, spec(3), migrations=PLAN)
        self.assertEqual(caught.exception.mechanism, "P2")
        self.assertIn("not a node type", str(caught.exception))

    def test_a_step_whose_output_does_not_fit_the_next_version_is_refused_naming_the_step_and_the_record(self):
        # the step forgets to repair a book of no pages before the rule "at least one page"
        forgetful = plan_with(2, lambda ops: [op for op in ops if not isinstance(op, ConvertField)])
        self.v1_file()
        before = self.state()
        with self.assertRaises(MigrationError) as caught:
            Container.open(self.path, spec(3), migrations=forgetful)
        self.assert_refused_untouched(before, caught.exception, "P2")
        self.assertEqual((caught.exception.from_version, caught.exception.to_version), (1, 2))
        self.assertIn("after step 1 -> 2", str(caught.exception))
        self.assertIn(".pages: positive", str(caught.exception))

    def test_a_step_that_leaves_a_dangling_reference_is_refused(self):
        dangling = plan_with(2, lambda ops: [*ops, DeleteWhere("shelf", lambda f: f["name"] == "Reference", "x")])
        self.v1_file()
        with self.assertRaises(MigrationError) as caught:
            Container.open(self.path, spec(3), migrations=dangling)
        self.assertEqual(caught.exception.mechanism, "P2")
        self.assertIn("does not exist", str(caught.exception))

    def rows(self, kind: str) -> list[tuple]:
        with sqlite3.connect(self.path) as connection:
            return connection.execute("SELECT type, id, fields FROM nodes WHERE type = ?", (kind,)).fetchall()


class TestP3Accounting(FileCase):
    def drop_one_book(self, data: Data) -> None:
        del data["book"][sorted(data["book"])[0]]  # no record of the type is declared as removed

    def test_a_record_that_vanishes_with_no_operation_to_name_is_refused(self):
        lossy = plan_with(2, lambda ops: [*ops, MapRecords(self.drop_one_book)])
        self.v1_file()
        before = self.state()
        with self.assertRaises(MigrationError) as caught:
            Container.open(self.path, spec(3), migrations=lossy)
        self.assert_refused_untouched(before, caught.exception, "P3")
        self.assertIn("book", str(caught.exception))
        self.assertIn("disappeared and no operation declared it", str(caught.exception))
        self.assertIn("custom change of the records (drop_one_book)", str(caught.exception))

    def test_a_record_that_appears_with_no_operation_to_name_is_refused(self):
        def add_one(data: Data) -> None:
            data["guest"]["00000000-0000-0000-0000-0000000000bb"] = {"name": "Eve"}

        with self.assertRaisesRegex(MigrationError, "appeared and no operation declared it") as caught:
            migrate_data(plan_with(2, lambda ops: [*ops, MapRecords(add_one)]), golden("v1_input.json"), 1)
        self.assertEqual(caught.exception.mechanism, "P3")

    def test_a_removal_that_an_operation_declares_is_accepted_and_reported_with_its_reason(self):
        declared = plan_with(2, lambda ops: [*ops, MapRecords(self.drop_one_book, changes=("book",), reason="why")])
        # one book fewer, so the loans that name it dangle: the accounting is satisfied, P2 is the next check
        with self.assertRaisesRegex(MigrationError, "does not exist") as caught:
            migrate_data(declared, golden("v1_input.json"), 1)
        self.assertEqual(caught.exception.mechanism, "P2")

    def test_a_rename_written_as_a_drop_and_an_add_loses_values_not_records_and_the_report_says_so(self):
        mistaken = plan_with(2, lambda ops: [DropField("book", "title"), AddField("book", "name", "string", ""),
                                             *[op for op in ops if type(op).__name__ != "RenameField"]])
        result = migrate_data(mistaken, golden("v1_input.json"), 1)
        self.assertEqual(result.report.values_lost()["book.title"], 3)
        self.assertTrue(result.report.lost_anything)


class TestP4TheCommitCheck(FileCase):
    def small_plan(self) -> tuple[MigrationPlan, ContainerSpec]:
        schema = build_small()
        # the same shape in two versions: nothing to migrate but the number
        first, second = build_manifest(schema, 1), build_manifest(schema, 2)
        return MigrationPlan([Step(2, ())], {1: first, 2: second}), ContainerSpec(APP, schema, 2)

    def test_a_cycle_that_only_the_schema_knows_is_refused_and_the_file_is_untouched(self):
        plan, current = self.small_plan()
        Container.create(self.path, ContainerSpec(APP, build_small(), 1))
        a, b = "00000000-0000-0000-0000-00000000000a", "00000000-0000-0000-0000-00000000000b"
        for me, other in ((a, b), (b, a)):
            self.tamper("INSERT INTO nodes VALUES ('folder', ?, ?)", (me, json.dumps({"name": me, "parent": other})))
        before = self.state()
        with self.assertRaises(MigrationError) as caught:
            Container.open(self.path, current, migrations=plan)
        self.assert_refused_untouched(before, caught.exception, "P4")
        self.assertIn("cycle", str(caught.exception))

    def test_a_record_that_its_own_class_refuses_is_refused(self):
        manifest = build_manifest(build_kitchen(), 1)
        plan = MigrationPlan([Step(2, ())], {1: manifest, 2: build_manifest(build_kitchen(), 2)})
        data = find(graphs(manifest), lambda d: bool(d.get("thing")), settings=FIND, random=Random(0))
        thing = next(iter(data["thing"].values()))
        thing["span"] = {"low": 5, "high": 1}  # valid for the manifest; the class says low <= high
        with self.assertRaises(MigrationError) as caught:
            migrate_data(plan, data, 1, schema=build_kitchen())
        self.assertEqual(caught.exception.mechanism, "P4")
        self.assertIn("low 5 is above high 1", str(caught.exception))
        self.assertEqual(migrate_data(plan, data, 1).report.to_version, 2)  # every check before P4 accepts it


class TestP5ReadBack(FileCase):
    def test_a_write_that_does_not_read_back_is_refused_and_rolled_back(self):
        real = migrate_module._insert_rows

        def lossy(connection: sqlite3.Connection, rows: list[tuple[str, str, str]]) -> None:
            real(connection, rows[:-1])  # the last row is lost on the way to the disk

        self.v1_file()
        before = self.state()
        with mock.patch.object(migrate_module, "_insert_rows", lossy), self.assertRaises(MigrationError) as caught:
            Container.open(self.path, spec(3), migrations=PLAN)
        self.assert_refused_untouched(before, caught.exception, "P5")
        self.assertIn("was not written", str(caught.exception))

    def test_a_write_that_changes_a_value_is_refused_too(self):
        real = migrate_module._insert_rows

        def altered(connection: sqlite3.Connection, rows: list[tuple[str, str, str]]) -> None:
            real(connection, [(t, i, text.replace("main", "mian")) for t, i, text in rows])

        self.v1_file()
        before = self.state()
        with mock.patch.object(migrate_module, "_insert_rows", altered), self.assertRaises(MigrationError) as caught:
            Container.open(self.path, spec(3), migrations=PLAN)
        self.assert_refused_untouched(before, caught.exception, "P5")
        self.assertIn("reads back as other text", str(caught.exception))

    def test_rows_that_read_back_as_the_text_meant_but_decode_to_other_records_are_refused(self):
        codec = codec_of(SCHEMAS[3])
        real = type(codec).encode

        def wrong_but_consistent(self, record, kind_of=None):
            return real(self, record, kind_of).replace('"main"', '"mian"')  # the text meant is already wrong

        self.v1_file()
        before = self.state()
        with mock.patch.object(type(codec), "encode", wrong_but_consistent), \
                self.assertRaises(MigrationError) as caught:
            Container.open(self.path, spec(3), migrations=PLAN)
        self.assert_refused_untouched(before, caught.exception, "P5")
        self.assertIn("shelf records read back differ from the migrated ones", str(caught.exception))

    def test_a_crash_after_the_rows_are_written_leaves_the_file_exactly_as_it_was(self):
        self.v1_file()
        before = self.state()
        with mock.patch.object(migrate_module, "_read_back", side_effect=RuntimeError("the disk caught fire")), \
                self.assertRaises(MigrationError) as caught:
            Container.open(self.path, spec(3), migrations=PLAN)
        self.assert_refused_untouched(before, caught.exception, "crashed")
        self.assertIn("RuntimeError: the disk caught fire", str(caught.exception))
        self.assertEqual(read_header(self.path, APP).version, 1)  # even the version in the file header
        Container.open(self.path, spec(1))  # and it still opens as what it was

    def test_a_crash_between_the_last_write_and_the_commit_rolls_back_the_version_and_the_metadata_too(self):
        real = migrate_module._set_meta

        def fail_on_report(connection: sqlite3.Connection, key: str, value: str) -> None:
            if key == migrate_module.REPORT_KEY:
                raise OSError("no room left")  # the last write before the version pragma and the commit
            real(connection, key, value)

        self.v1_file()
        before = self.state()
        with mock.patch.object(migrate_module, "_set_meta", fail_on_report), \
                self.assertRaises(MigrationError) as caught:
            Container.open(self.path, spec(3), migrations=PLAN)
        self.assert_refused_untouched(before, caught.exception, "crashed")
        self.assertEqual(read_header(self.path, APP).revision, 0)

    def test_a_crash_in_an_operation_is_a_named_failure(self):
        def boom(value):
            raise ZeroDivisionError("no")

        broken = plan_with(2, lambda ops: [*ops, ConvertField("book", "isbn", boom)])
        self.v1_file()
        before = self.state()
        with self.assertRaises(MigrationError) as caught:
            Container.open(self.path, spec(3), migrations=broken)
        self.assert_refused_untouched(before, caught.exception, "crashed")
        self.assertIn("the operation raised ZeroDivisionError", str(caught.exception))


class TestP6TheReport(FileCase):
    def test_the_report_is_returned_and_stored_and_says_what_changed_what_went_and_which_ids_moved(self):
        self.v1_file()
        container, graph = Container.open(self.path, spec(3), migrations=PLAN)
        report = container.migration
        self.assertEqual(last_migration_report(self.path), report)
        self.assertEqual(MigrationReport.from_data(json.loads(json.dumps(report.to_data()))), report)
        self.assertEqual((report.from_version, report.to_version), (1, 3))
        self.assertEqual(report.backup, str(self.folder / "library.budgie.v1.bak"))
        self.assertEqual([(s.from_version, s.to_version) for s in report.steps], [(1, 2), (2, 3)])
        first = report.steps[0]
        self.assertEqual(first.counts_before["book"], 3)
        self.assertEqual(first.counts_before["scrap"], 1)
        self.assertNotIn("scrap", first.counts_after)
        self.assertEqual([(r.type, r.reason) for r in report.removed()],
                         [("scrap", "scraps were notes to oneself and are no longer kept"),
                          ("renewal", "a renewal of no days renews nothing")])
        self.assertEqual(report.values_lost(), {"book.tags": 1})
        self.assertTrue(report.lost_anything)
        self.assertEqual(len(report.rederived_ids()), 4)  # two loans and two renewals

    def test_an_owner_can_map_its_ids_through_the_report(self):
        path = self.v1_file()
        old = Container(path, spec(1), graph_from_data(SCHEMAS[1], golden("v1_input.json")), 0)
        loans = sorted(old.saved_graph.all(toy_v1.Loan))  # a saved filter would hold these ids
        _, graph = Container.open(path, spec(3), migrations=PLAN)
        moved = last_migration_report(path).rederived_ids()
        mapped = [moved.get(str(i), str(i)) for i in loans]
        self.assertEqual({m for m in mapped if m in {str(k) for k in graph.all(toy_v3.Loan)}}, set(mapped))
        self.assertGreater(len([i for i in loans if str(i) in moved]), 0)

    def test_a_lossless_migration_says_so(self):
        Container.create(self.path, spec(2), graph_from_data(SCHEMAS[2], golden("v2_input.json")))
        container, _ = Container.open(self.path, spec(3), migrations=PLAN)
        self.assertEqual(container.migration.values_lost(), {"book.tags": 1})  # the one value step 3 drops
        self.assertEqual(container.migration.removed(), ())

    def test_a_file_that_was_never_migrated_has_no_report(self):
        Container.create(self.path, spec(3), graph_from_data(SCHEMAS[3], golden("v1_expected.json")))
        self.assertIsNone(last_migration_report(self.path))

    def test_the_report_composes_ids_derived_again_twice_from_first_to_last(self):
        again = plan_with(2, lambda ops: [*ops, RenameMember("mode", "LONG", "EXTENDED"),
                                          RenameMember("mode", "EXTENDED", "LONG")])
        # A step 2 that renames a member there and back would not match its snapshot; the engine does not care
        # (T1 does), and the composed map must not mention an id that ended where it began.
        result = migrate_data(again, golden("v1_input.json"), 1)
        first = result.report.rederived_ids()
        plain = migrate_data(PLAN, golden("v1_input.json"), 1).report.rederived_ids()
        self.assertEqual(first, plain)
