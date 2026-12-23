"""The container: header checks, loading with every kernel check, incremental saves, outside changes, owner tables,
save_as and backup (design 4.1)."""
import json
import sqlite3
import tempfile
from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from unittest import TestCase

from graph_testmodel import (
    ENUMS, NAMESPACES, NODES, Account, AccountType, Categorization, Group, Person, Transaction, build_schema,
)
from graph_world import day, make_world

from budgie.graph import (
    ConstraintBroken, DataCode, DuplicateKey, Graph, Id, IdentityMismatch, ReferenceDangling,
)
from budgie.graph.container import (
    Container, ContainerError, ContainerSpec, LoadRefused, ManifestMismatch, NotAProject, Owner, OwnerError,
    RevisionConflict, VersionChanged, VersionTooNew, VersionTooOld, backup_path, read_data, read_header,
)
from budgie.graph.encoding import EncodingError, canonical_json, codec_of
from budgie.graph.manifest import load_manifest, manifest_hash

APP = 0x42554447


class FileCase(TestCase):
    """A temporary folder and a small world to keep in it."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.w = make_world()
        self.spec = ContainerSpec(APP, self.w.schema, 1)
        self.path = self.folder / "project.budgie"

    def create(self, graph: Graph | None = None) -> Container:
        return Container.create(self.path, self.spec, graph or self.w.graph)

    def raw(self, sql: str, params: tuple = ()) -> list[tuple]:
        with sqlite3.connect(self.path) as connection:
            return connection.execute(sql, params).fetchall()

    def raw_write(self, sql: str, params: tuple = ()) -> None:
        connection = sqlite3.connect(self.path)
        try:
            connection.execute(sql, params)
            connection.commit()
        finally:
            connection.close()

    def rows(self) -> dict:
        return {(t, i): f for t, i, f in self.raw("SELECT type, id, fields FROM nodes")}

    def arm_write_log(self) -> None:
        """Make SQLite itself record every row written to ``nodes``, to count what a save really wrote."""
        connection = sqlite3.connect(self.path)
        try:
            connection.executescript("""
                CREATE TABLE write_log (op TEXT, type TEXT);
                CREATE TRIGGER log_insert AFTER INSERT ON nodes BEGIN INSERT INTO write_log VALUES ('insert', new.type); END;
                CREATE TRIGGER log_update AFTER UPDATE ON nodes BEGIN INSERT INTO write_log VALUES ('update', new.type); END;
                CREATE TRIGGER log_delete AFTER DELETE ON nodes BEGIN INSERT INTO write_log VALUES ('delete', old.type); END;
            """)
            connection.commit()
        finally:
            connection.close()

    def write_log(self) -> list[tuple[str, str]]:
        return sorted(self.raw("SELECT op, type FROM write_log"))

    def clear_write_log(self) -> None:
        self.raw_write("DELETE FROM write_log")

    def same_content(self, left: Graph, right: Graph) -> None:
        for cls in left.schema.types:
            self.assertEqual(dict(left.all(cls)), dict(right.all(cls)), cls.__name__)


class TestCreateAndOpen(FileCase):
    def test_a_graph_survives_a_round_trip_through_the_file(self):
        self.create()
        container, graph = Container.open(self.path, self.spec)
        self.same_content(graph, self.w.graph)
        self.assertEqual(graph.verify_index(), ())
        self.assertIs(container.saved_graph, graph)
        self.assertEqual(container.revision, 0)
        self.assertFalse(container.is_dirty(graph))

    def test_the_default_content_is_an_empty_graph(self):
        container = Container.create(self.path, self.spec)
        _, graph = Container.open(self.path, self.spec)
        self.assertEqual(sum(graph.count(c) for c in graph.schema.types), 0)
        self.assertEqual(container.revision, 0)

    def test_open_leaves_the_file_exactly_as_it_was(self):
        self.create()
        before = self.path.read_bytes()
        Container.open(self.path, self.spec)
        self.assertEqual(self.path.read_bytes(), before)

    def test_the_layout_is_the_documented_one_and_the_header_is_filled_in(self):
        self.create()
        tables = {name for (name,) in self.raw("SELECT name FROM sqlite_master WHERE type = 'table'")}
        self.assertEqual(tables, {"nodes", "graph_meta", "graph_owners"})
        self.assertEqual(self.raw("PRAGMA application_id"), [(APP,)])
        self.assertEqual(self.raw("PRAGMA user_version"), [(1,)])
        meta = dict(self.raw("SELECT key, value FROM graph_meta"))
        self.assertEqual(meta["manifest_hash"], self.spec.manifest_hash)
        self.assertEqual((meta["format"], meta["version"], meta["revision"]), ("1", "1", "0"))
        self.assertEqual(load_manifest(meta["manifest"]), self.spec.manifest)
        self.assertEqual(len(self.rows()), 14)
        header = Container.info(self.path, self.spec)
        self.assertEqual((header.version, header.revision, header.manifest_hash),
                         (1, 0, self.spec.manifest_hash))

    def test_fields_are_stored_as_canonical_json(self):
        self.create()
        text = self.rows()[("transaction", str(self.w.t1.id))]
        self.assertEqual(canonical_json(json.loads(text)), text)

    def test_create_refuses_an_existing_file_and_a_missing_folder(self):
        self.create()
        with self.assertRaises(ContainerError):
            self.create()
        Container.create(self.path, self.spec, overwrite=True)
        with self.assertRaises(ContainerError):
            Container.create(self.folder / "nope" / "x.budgie", self.spec)

    def test_a_graph_of_another_schema_is_refused(self):
        other = Graph.empty(build_schema())
        with self.assertRaises(ValueError):
            Container.create(self.path, self.spec, other)
        container = self.create()
        with self.assertRaises(ValueError):
            container.save(other)

    def test_nothing_is_left_behind_when_creating_fails(self):
        bad = replace(self.w.t1, date=datetime(2026, 1, 1))  # naive: the encoding refuses it
        graph, _ = self.w.graph.commit(put=[bad])
        with self.assertRaises(EncodingError) as caught:
            self.create(graph)
        self.assertEqual((caught.exception.problem.type_name, caught.exception.problem.field),
                         ("transaction", "date"))
        self.assertEqual(list(self.folder.iterdir()), [])


class TestTheHeaderIsChecked(FileCase):
    def test_a_file_that_is_not_a_database(self):
        self.path.write_text("this is not a project")
        with self.assertRaises(NotAProject):
            Container.open(self.path, self.spec)

    def test_a_file_that_does_not_exist_is_not_created(self):
        with self.assertRaises(NotAProject):
            Container.open(self.path, self.spec)
        self.assertFalse(self.path.exists())

    def test_a_database_of_another_application(self):
        self.create()
        other = ContainerSpec(APP + 1, self.w.schema, 1)
        with self.assertRaises(NotAProject) as caught:
            Container.open(self.path, other)
        self.assertIn("not a project file of this application", str(caught.exception))

    def test_a_database_with_no_application_at_all(self):
        connection = sqlite3.connect(self.path)
        connection.execute("CREATE TABLE t (x)")
        connection.commit()
        connection.close()
        with self.assertRaises(NotAProject):
            Container.open(self.path, self.spec)

    def test_a_newer_schema_version_is_refused_with_a_clear_message(self):
        Container.create(self.path, ContainerSpec(APP, self.w.schema, 3), self.w.graph)
        with self.assertRaises(VersionTooNew) as caught:
            Container.open(self.path, self.spec)
        message = str(caught.exception)
        self.assertIn("newer version of the program", message)
        self.assertIn("file version 3", message)
        self.assertIn("up to version 1", message)

    def test_a_newer_encoding_format_is_refused(self):
        self.create()
        self.raw_write("UPDATE graph_meta SET value = '2' WHERE key = 'format'")
        with self.assertRaises(VersionTooNew) as caught:
            Container.open(self.path, self.spec)
        self.assertIn("format 2", str(caught.exception))

    def test_an_older_version_must_be_migrated_first(self):
        Container.create(self.path, self.spec, self.w.graph)
        newer = ContainerSpec(APP, self.w.schema, 2)
        with self.assertRaises(VersionTooOld) as caught:
            Container.open(self.path, newer)
        self.assertEqual((caught.exception.file_version, caught.exception.code_version), (1, 2))
        self.assertIn("migrated", str(caught.exception))

    def test_the_right_version_with_another_shape_is_refused_and_says_what_differs(self):
        self.create()
        # An extra index is not part of the data's shape: the same hash, the file opens.
        Container.open(self.path, ContainerSpec(APP, build_schema(indexes={}), 1))
        dropped = ("category_goal", "group_goal")
        smaller = build_schema(nodes={k: v for k, v in NODES.items() if k not in dropped},
                               namespaces={k: v for k, v in NAMESPACES.items() if k not in (*dropped, "goal_unit")},
                               enums={k: v for k, v in ENUMS.items() if k != "goal_unit"})
        with self.assertRaises(ManifestMismatch) as caught:
            Container.open(self.path, ContainerSpec(APP, smaller, 1))
        self.assertTrue(any("category_goal" in change.place for change in caught.exception.changes), caught.exception.changes)
        self.assertIn("another shape", str(caught.exception))

    def test_a_hash_that_does_not_match_its_own_manifest_is_a_damaged_header(self):
        self.create()
        self.raw_write("UPDATE graph_meta SET value = ? WHERE key = 'manifest_hash'", ("0" * 64,))
        with self.assertRaises(NotAProject) as caught:
            Container.open(self.path, self.spec)
        self.assertIn("damaged", str(caught.exception))

    def test_a_file_without_a_manifest_is_still_checked_by_its_hash(self):
        self.create()
        self.raw_write("DELETE FROM graph_meta WHERE key = 'manifest'")
        Container.open(self.path, self.spec)  # same hash: fine
        self.raw_write("UPDATE graph_meta SET value = ? WHERE key = 'manifest_hash'", ("0" * 64,))
        with self.assertRaises(ManifestMismatch) as caught:
            Container.open(self.path, self.spec)
        self.assertEqual(caught.exception.changes, ())

    def test_the_two_places_that_hold_the_version_must_agree(self):
        self.create()
        self.raw_write("UPDATE graph_meta SET value = '5' WHERE key = 'version'")
        with self.assertRaises(NotAProject):
            Container.open(self.path, self.spec)

    def test_the_version_offset_keeps_an_older_numbering_out(self):
        spec = ContainerSpec(APP, self.w.schema, 1, version_offset=100)
        Container.create(self.path, spec, self.w.graph)
        self.assertEqual(self.raw("PRAGMA user_version"), [(101,)])
        Container.open(self.path, spec)
        with self.assertRaises(NotAProject):  # the offset is part of the reading: the file is not version 1 here
            Container.open(self.path, self.spec)

    def test_the_hash_a_file_records_is_the_hash_of_its_manifest(self):
        self.create()
        header = read_header(self.path, APP)
        assert header.manifest is not None
        self.assertEqual(manifest_hash(header.manifest), header.manifest_hash)


class TestALoadIsRefusedWithTheBadRecordNamed(FileCase):
    def setUp(self) -> None:
        super().setUp()
        self.create()

    def refused(self) -> LoadRefused:
        with self.assertRaises(LoadRefused) as caught:
            Container.open(self.path, self.spec)
        return caught.exception

    def test_a_row_with_a_missing_field_names_type_id_and_field(self):
        text = json.loads(self.rows()[("transaction", str(self.w.t1.id))])
        del text["amount"]
        self.raw_write("UPDATE nodes SET fields = ? WHERE id = ?", (canonical_json(text), str(self.w.t1.id)))
        error = self.refused()
        (problem,) = error.problems
        self.assertEqual((problem.code, problem.type_name, problem.id, problem.field),
                         (DataCode.MISSING_FIELD, "transaction", str(self.w.t1.id), "amount"))
        self.assertIn(str(self.w.t1.id), str(error))
        self.assertIn("amount", str(error))

    def test_every_bad_row_is_listed_not_just_the_first(self):
        for record in (self.w.t1, self.w.t2, self.w.t3):
            self.raw_write("UPDATE nodes SET fields = ? WHERE id = ?", ('{"x": 1}', str(record.id)))
        self.raw_write("INSERT INTO nodes VALUES ('mystery', ?, '{}')", (str(Id.new(Person)),))
        self.raw_write("INSERT INTO nodes VALUES ('person', ?, '{oops')", (str(Id.new(Person)),))
        error = self.refused()
        self.assertEqual(len(error.problems), 3 * 1 + 2)
        self.assertEqual({p.code for p in error.problems},
                         {DataCode.MISSING_FIELD, DataCode.UNKNOWN_TYPE, DataCode.NOT_AN_OBJECT})
        self.assertIn(str(self.w.t1.id), str(error))

    def test_a_value_of_the_wrong_type_in_a_stored_row(self):
        text = json.loads(self.rows()[("transaction", str(self.w.t2.id))])
        text["amount"] = 12
        self.raw_write("UPDATE nodes SET fields = ? WHERE id = ?", (canonical_json(text), str(self.w.t2.id)))
        (problem,) = self.refused().problems
        self.assertEqual((problem.code, problem.field), (DataCode.WRONG_TYPE, "amount"))

    def test_a_dangling_reference_is_found_by_the_kernel_checks_and_names_the_record(self):
        text = json.loads(self.rows()[("transaction", str(self.w.t1.id))])
        text["account"] = str(Id.new(Account))
        self.raw_write("UPDATE nodes SET fields = ? WHERE id = ?", (canonical_json(text), str(self.w.t1.id)))
        error = self.refused()
        self.assertEqual(error.problems, ())
        self.assertEqual({type(v) for v in error.violations}, {ReferenceDangling})
        self.assertEqual(error.violations[0].id, self.w.t1.id)
        self.assertIn("Transaction.account", str(error))

    def test_a_derived_id_that_is_not_the_derived_one(self):
        wrong = str(Id.new(Categorization))
        self.raw_write("UPDATE nodes SET id = ? WHERE id = ?", (wrong, str(self.w.c1.id)))
        error = self.refused()
        self.assertEqual({type(v) for v in error.violations}, {IdentityMismatch})

    def test_a_uniqueness_clash_in_the_stored_data(self):
        twin = replace(self.w.account, id=Id.new(Account))
        self.raw_write("INSERT INTO nodes VALUES ('account', ?, ?)",
                       (str(twin.id), codec_of(self.w.schema).encode(twin)))
        self.assertEqual({type(v) for v in self.refused().violations}, {DuplicateKey})

    def test_a_constraint_that_fails_in_the_stored_data(self):
        goal = self.w.goal
        text = json.loads(self.rows()[("category_goal", str(goal.id))])
        text["amount"] = "-5"
        self.raw_write("UPDATE nodes SET fields = ? WHERE id = ?", (canonical_json(text), str(goal.id)))
        self.assertEqual({type(v) for v in self.refused().violations}, {ConstraintBroken})

    def test_a_refused_file_is_not_changed(self):
        self.raw_write("UPDATE nodes SET fields = '{}' WHERE type = 'person'")
        before = self.path.read_bytes()
        self.refused()
        self.assertEqual(self.path.read_bytes(), before)


class TestSaving(FileCase):
    def setUp(self) -> None:
        super().setUp()
        self.container = self.create()
        self.arm_write_log()

    def test_an_edit_writes_exactly_the_changed_row(self):
        edited, _ = self.w.graph.commit(put=[replace(self.w.t1, description="changed")])
        result = self.container.save(edited)
        self.assertEqual((result.inserted, result.updated, result.deleted), (0, 1, 0))
        self.assertEqual(self.write_log(), [("update", "transaction")])  # SQLite itself counted the rows
        _, back = Container.open(self.path, self.spec)
        self.assertEqual(back.get(Transaction, self.w.t1.id).description, "changed")

    def test_an_added_record_is_one_insert_and_a_removed_one_is_one_delete(self):
        group2 = Group("Other")
        added, _ = self.w.graph.commit(put=[group2])
        self.assertEqual(self.container.save(added).written, 1)
        self.assertEqual(self.write_log(), [("insert", "group")])
        self.clear_write_log()
        removed, _ = added.commit(delete=[group2])
        self.assertEqual(self.container.save(removed).deleted, 1)
        self.assertEqual(self.write_log(), [("delete", "group")])

    def test_a_cascade_deletes_exactly_what_it_took(self):
        gone, delta = self.w.graph.commit(delete=[self.w.account])
        result = self.container.save(gone)
        self.assertEqual(result.deleted, len(delta))
        self.assertEqual(len(self.write_log()), len(delta))
        self.assertTrue(all(op == "delete" for op, _ in self.write_log()))
        _, back = Container.open(self.path, self.spec)
        self.same_content(back, gone)

    def test_nothing_is_written_when_nothing_changed(self):
        self.assertEqual(self.container.save(self.w.graph).written, 0)
        same, _ = self.w.graph.commit(put=[replace(self.w.t1)])
        self.assertIs(same, self.w.graph)
        self.assertEqual(self.write_log(), [])
        self.assertEqual(self.container.revision, 0)

    def test_a_graph_with_the_same_content_is_not_written_either(self):
        edited, _ = self.w.graph.commit(put=[replace(self.w.t1, description="x")])
        back, _ = edited.commit(put=[self.w.t1])
        self.assertIsNot(back, self.w.graph)
        self.assertEqual(self.container.save(back).written, 0)
        self.assertEqual(self.write_log(), [])
        self.assertEqual(self.container.revision, 0)

    def test_a_save_that_changes_the_ledger_raises_the_revision_by_one(self):
        edited, _ = self.w.graph.commit(put=[replace(self.w.t1, description="a")])
        self.container.save(edited)
        again, _ = edited.commit(put=[replace(self.w.t1, description="b")])
        self.container.save(again)
        self.assertEqual(self.container.revision, 2)
        self.assertEqual(Container.info(self.path, self.spec).revision, 2)
        self.assertGreaterEqual(Container.info(self.path, self.spec).saved_at, Container.info(self.path, self.spec).created_at)

    def test_saving_an_older_graph_after_a_newer_one_is_correct(self):
        """Undo, redo and jumps save graphs out of order: the file must always equal the graph saved."""
        a = self.w.graph
        b, _ = a.commit(put=[replace(self.w.t1, description="b")], delete=[self.w.group])
        c, _ = b.commit(put=[Group("Later"), replace(self.w.t2, description="c")])
        for order in (b, c, a, c, a, b):
            self.container.save(order)
            _, loaded = Container.open(self.path, self.spec)
            self.same_content(loaded, order)

    def test_a_record_that_cannot_be_encoded_stops_the_save_before_anything_is_written(self):
        bad, _ = self.w.graph.commit(put=[replace(self.w.t1, date=datetime(2026, 5, 5)),
                                          replace(self.w.t2, description="fine")])
        with self.assertRaises(EncodingError):
            self.container.save(bad)
        self.assertEqual(self.write_log(), [])
        self.assertEqual(self.container.revision, 0)
        self.assertIs(self.container.saved_graph, self.w.graph)

    def test_a_save_after_the_file_was_deleted_says_so_and_does_not_make_a_new_one(self):
        self.path.unlink()
        edited, _ = self.w.graph.commit(put=[replace(self.w.t1, description="x")])
        with self.assertRaises(ContainerError):
            self.container.save(edited)
        self.assertFalse(self.path.exists())


class TestChangesFromOutside(FileCase):
    def test_a_second_copy_that_saved_first_wins_and_the_other_is_refused(self):
        self.create()
        first, graph1 = Container.open(self.path, self.spec)
        second, graph2 = Container.open(self.path, self.spec)
        edit1, _ = graph1.commit(put=[replace(self.w.t1, description="first")])
        first.save(edit1)
        after_first = self.rows()
        edit2, _ = graph2.commit(put=[replace(self.w.t2, description="second")])
        with self.assertRaises(RevisionConflict) as caught:
            second.save(edit2)
        self.assertIn("changed by something else", str(caught.exception))
        self.assertEqual(self.rows(), after_first)  # nothing of the second was written
        self.assertEqual(second.revision, 0)
        # save_as is the way out: it writes the second copy's graph to a new file
        second.save_as(self.folder / "mine.budgie", edit2)

    def test_a_revision_raised_by_hand_is_noticed(self):
        container = self.create()
        self.raw_write("UPDATE graph_meta SET value = '7' WHERE key = 'revision'")
        edited, _ = self.w.graph.commit(put=[replace(self.w.t1, description="x")])
        with self.assertRaises(RevisionConflict):
            container.save(edited)

    def test_a_migration_by_another_copy_is_noticed_by_the_version(self):
        container = self.create()
        self.raw_write("PRAGMA user_version = 2")
        edited, _ = self.w.graph.commit(put=[replace(self.w.t1, description="x")])
        with self.assertRaises(VersionChanged):
            container.save(edited)
        self.raw_write("PRAGMA user_version = 1")
        container.save(edited)  # and once it is as it was, it goes through

    def test_the_failed_save_leaves_the_container_as_it_was(self):
        container = self.create()
        self.raw_write("UPDATE graph_meta SET value = '7' WHERE key = 'revision'")
        edited, _ = self.w.graph.commit(put=[replace(self.w.t1, description="x")])
        with self.assertRaises(RevisionConflict):
            container.save(edited)
        self.assertIs(container.saved_graph, self.w.graph)
        self.assertTrue(container.is_dirty(edited))


class TestOwnerTables(FileCase):
    def setUp(self) -> None:
        super().setUp()
        self.container = self.create()
        self.ui = self.container.owner("ui")
        self.tables = {"settings": "(key TEXT PRIMARY KEY, body TEXT NOT NULL)",
                       "filters": "(name TEXT PRIMARY KEY, body TEXT NOT NULL)"}

    def test_an_owner_declares_tables_and_a_version_and_uses_them(self):
        self.assertIsNone(self.ui.version())
        self.assertIsNone(self.ui.ensure_tables(1, self.tables))  # new: nothing stored before
        self.assertEqual(self.ui.version(), 1)
        self.ui.execute("INSERT INTO ui_settings VALUES (?, ?)", ("layout", "wide"))
        self.assertEqual(self.ui.query("SELECT key, body FROM ui_settings"), [("layout", "wide")])
        self.assertEqual(self.ui.ensure_tables(1, self.tables), 1)  # again: the same, nothing lost
        self.assertEqual(self.ui.query("SELECT body FROM ui_settings WHERE key = ?", ("layout",)), [("wide",)])
        self.assertEqual(self.ui.table("filters"), "ui_filters")

    def test_a_newer_version_in_the_file_is_refused_and_an_older_one_is_reported(self):
        self.ui.ensure_tables(3, self.tables)
        with self.assertRaises(OwnerError):
            self.ui.ensure_tables(2, self.tables)
        self.assertEqual(self.ui.ensure_tables(4, self.tables), 3)  # the owner has a migration to run
        self.assertEqual(self.ui.version(), 3)  # the kernel does not run it, nor change the number
        self.ui.set_version(4)
        self.assertEqual(self.ui.version(), 4)

    def test_writes_never_change_the_revision_or_the_ledger(self):
        self.ui.ensure_tables(1, self.tables)
        before = self.rows()
        self.ui.execute("INSERT INTO ui_settings VALUES ('a', 'b')")
        self.assertEqual(Container.info(self.path, self.spec).revision, 0)
        self.assertEqual(self.rows(), before)
        edited, _ = self.w.graph.commit(put=[replace(self.w.t1, description="x")])
        self.container.save(edited)  # no RevisionConflict: the owner's write was not a change of the ledger
        self.assertEqual(self.container.revision, 1)

    def test_owner_tables_survive_kernel_saves(self):
        self.ui.ensure_tables(1, self.tables)
        self.ui.execute("INSERT INTO ui_settings VALUES ('a', 'b')")
        for note in ("one", "two"):
            edited, _ = self.container.saved_graph.commit(put=[replace(self.w.t1, description=note)])
            self.container.save(edited)
        self.assertEqual(self.ui.query("SELECT * FROM ui_settings"), [("a", "b")])
        removed, _ = self.container.saved_graph.commit(delete=[self.w.account])
        self.container.save(removed)
        self.assertEqual(self.ui.query("SELECT * FROM ui_settings"), [("a", "b")])

    def test_the_kernel_never_reads_them_so_damaged_ones_cannot_stop_a_load(self):
        self.ui.ensure_tables(1, self.tables)
        self.ui.execute("INSERT INTO ui_settings VALUES ('a', 'not json { at all')")
        self.raw_write("CREATE TABLE ui_junk (x)")
        Container.open(self.path, self.spec)

    def test_a_transaction_is_all_or_nothing(self):
        self.ui.ensure_tables(1, self.tables)
        with self.assertRaises(RuntimeError), self.ui.transaction() as tx:
            tx.execute("INSERT INTO ui_settings VALUES ('kept?', 'no')")
            raise RuntimeError("stop")
        self.assertEqual(self.ui.query("SELECT * FROM ui_settings"), [])
        with self.ui.transaction() as tx:
            tx.executemany("INSERT INTO ui_settings VALUES (?, ?)", [("a", "1"), ("b", "2")])
            self.assertEqual(len(tx.query("SELECT * FROM ui_settings")), 2)
        self.assertEqual(len(self.ui.query("SELECT * FROM ui_settings")), 2)

    def test_an_owner_cannot_touch_anything_that_is_not_its_own(self):
        self.ui.ensure_tables(1, self.tables)
        other = self.container.owner("ux")
        other.ensure_tables(1, {"things": "(x TEXT)"})
        before = self.rows()
        for sql in ("SELECT * FROM nodes", "SELECT * FROM graph_meta", "DELETE FROM nodes",
                    "UPDATE graph_meta SET value = '9' WHERE key = 'revision'", "DROP TABLE nodes",
                    "INSERT INTO ui_settings SELECT type, id FROM nodes", "SELECT * FROM ux_things",
                    "PRAGMA user_version = 9", "CREATE TABLE other_thing (x)", "CREATE TABLE nodes2 (x)",
                    "ATTACH DATABASE ':memory:' AS evil", "DROP TABLE ux_things", "ALTER TABLE graph_owners RENAME TO x",
                    "CREATE TRIGGER t AFTER INSERT ON ui_settings BEGIN DELETE FROM nodes; END",
                    "CREATE VIEW ui_v AS SELECT * FROM nodes",
                    "CREATE INDEX i ON nodes (id)", "DELETE FROM graph_owners"):
            with self.subTest(sql=sql), self.assertRaises(OwnerError):
                self.ui.execute(sql)
        self.assertEqual(self.rows(), before)
        self.assertEqual(Container.info(self.path, self.spec).revision, 0)
        self.assertEqual(self.raw("PRAGMA user_version"), [(1,)])
        self.assertEqual(other.query("SELECT * FROM ux_things"), [])

    def test_an_owner_can_make_and_drop_its_own_indexes_and_tables(self):
        self.ui.ensure_tables(1, self.tables)
        self.ui.execute("CREATE INDEX ui_settings_body ON ui_settings (body)")
        self.ui.execute("CREATE TABLE ui_scratch (x)")
        self.ui.execute("DROP TABLE ui_scratch")
        self.assertEqual(self.ui.query("SELECT count(*) FROM ui_settings"), [(0,)])

    def test_owner_names_are_checked(self):
        for name in ("", "graph", "nodes", "sqlite", "Ui", "u_i", "1ui", "ui ", "ü"):
            with self.subTest(name=name), self.assertRaises(OwnerError):
                Owner(self.path, name)
        with self.assertRaises(OwnerError):
            self.ui.table("Bad Name")
        with self.assertRaises(OwnerError):
            self.ui.ensure_tables(1, {"bad-name": "(x)"})

    def test_one_owner_does_not_see_the_tables_of_a_longer_named_one(self):
        owner_u, owner_ui = self.container.owner("u"), self.ui
        owner_ui.ensure_tables(1, self.tables)
        with self.assertRaises(OwnerError):
            owner_u.query("SELECT * FROM ui_settings")  # "u_" is its prefix, not "ui"


class TestSaveAs(FileCase):
    def test_a_whole_new_file_with_the_owner_tables_copied_by_name(self):
        container = self.create()
        ui = container.owner("ui")
        ui.ensure_tables(2, {"settings": "(key TEXT PRIMARY KEY, body TEXT)"})
        ui.execute("CREATE INDEX ui_settings_body ON ui_settings (body)")
        ui.execute("INSERT INTO ui_settings VALUES ('k', 'v')")
        container.owner("ux").ensure_tables(1, {"t": "(x)"})
        edited, _ = self.w.graph.commit(put=[replace(self.w.t1, description="saved as")])
        target = self.folder / "copy.budgie"
        result = container.save_as(target, edited)
        self.assertEqual(result.owner_tables, ("ui_settings", "ux_t"))
        copy, graph = Container.open(target, self.spec)
        self.same_content(graph, edited)
        self.assertEqual(copy.revision, 0)
        self.assertEqual(copy.owner("ui").version(), 2)
        self.assertEqual(copy.owner("ui").query("SELECT * FROM ui_settings"), [("k", "v")])
        indexes = [n for (n,) in sqlite3.connect(target).execute("SELECT name FROM sqlite_master WHERE type='index'")]
        self.assertIn("ui_settings_body", indexes)
        # the first file is untouched, and its container still works
        self.assertEqual(Container.open(self.path, self.spec)[1].get(Transaction, self.w.t1.id).description, "market")
        container.save(edited)
        self.assertEqual([p.name for p in self.folder.iterdir() if p.name.endswith(".new")], [])

    def test_it_never_overwrites_by_default_and_refuses_the_open_file(self):
        container = self.create()
        target = self.folder / "copy.budgie"
        container.save_as(target, self.w.graph)
        with self.assertRaises(ContainerError):
            container.save_as(target, self.w.graph)
        container.save_as(target, self.w.graph, overwrite=True)
        with self.assertRaises(ContainerError):
            container.save_as(self.path, self.w.graph, overwrite=True)

    def test_it_is_the_way_out_when_the_file_is_gone(self):
        container = self.create()
        container.owner("ui").ensure_tables(1, {"s": "(x)"})
        self.path.unlink()
        result = container.save_as(self.folder / "rescued.budgie", self.w.graph)
        self.assertEqual(result.owner_tables, ())  # the old file cannot be read now: the new one starts without
        _, graph = Container.open(self.folder / "rescued.budgie", self.spec)
        self.same_content(graph, self.w.graph)

    def test_the_new_container_continues_from_revision_zero_and_saves_incrementally(self):
        container = self.create()
        copy = container.save_as(self.folder / "copy.budgie", self.w.graph).container
        edited, _ = self.w.graph.commit(put=[replace(self.w.t1, description="x")])
        self.assertEqual(copy.save(edited).written, 1)
        self.assertEqual(copy.revision, 1)


class TestBackupAndRawAccess(FileCase):
    def test_a_backup_is_a_complete_openable_copy_of_the_file_on_disk(self):
        container = self.create()
        container.owner("ui").ensure_tables(1, {"s": "(x)"})
        copy = container.backup(self.folder / "backup.budgie")
        self.assertEqual(copy, self.folder / "backup.budgie")
        other, graph = Container.open(copy, self.spec)
        self.same_content(graph, self.w.graph)
        self.assertEqual(other.owner("ui").version(), 1)

    def test_a_backup_replaces_an_older_copy_and_ignores_unsaved_changes(self):
        container = self.create()
        target = self.folder / "backup.budgie"
        target.write_text("old")
        container.backup(target)
        _, graph = Container.open(target, self.spec)
        self.same_content(graph, self.w.graph)

    def test_backup_names_do_not_collide(self):
        first = backup_path(self.path, 3)
        self.assertEqual(first.name, "project.budgie.v3.bak")
        first.write_text("x")
        second = backup_path(self.path, 3)
        self.assertEqual(second.name, "project.budgie.v3.2.bak")
        second.write_text("x")
        self.assertEqual(backup_path(self.path, 3).name, "project.budgie.v3.3.bak")

    def test_the_data_level_of_a_file_is_readable_without_a_schema(self):
        self.create()
        data = read_data(self.path)
        self.assertEqual(set(data), {"person", "account", "category", "transaction", "rule", "categorization",
                                     "group", "membership", "category_goal"})
        fields = data["transaction"][str(self.w.t1.id)]
        self.assertEqual(fields["amount"], "-10")
        self.assertEqual(fields["date"], day(0).isoformat())
        self.assertEqual(fields["description"], "market")
        self.assertEqual(Decimal(fields["amount"]), self.w.t1.amount)

    def test_what_decides_a_shape_is_the_manifest_hash_and_not_the_schema_object(self):
        other = ContainerSpec(APP, build_schema(), 1)  # a second, equal schema
        self.create()
        Container.open(self.path, other)  # same shape, same hash: opens
        self.assertEqual(other.manifest_hash, self.spec.manifest_hash)
