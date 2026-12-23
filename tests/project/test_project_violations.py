"""Why a project file is refused: each refusal carries a typed violation with the facts of its sentence."""
import sqlite3
import tempfile
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from budgie.graph import Schema
from budgie.graph.container import Container, ContainerSpec
from budgie.interchange.exporter import ExportSelection, export_project
from budgie.ledger.records.person import PersonRecord
from budgie.ledger.schema import NAMESPACES
from budgie.ledger.state import LedgerState
from budgie.project import ProjectError, ProjectFile, SCHEMA_VERSION
from budgie.project.format import APPLICATION_ID, LEGACY_APPLICATION_ID
from budgie.project.violations import (
    ChangedOutside, DraftFromAnotherBuild, FileRefused, InterfaceTablesTooNew, NotAProjectFile,
    OldFormat, ProjectCode, WouldOverwriteOpenProject,
)
from budgie.utils.errors import Refused
from uuid import uuid4


class ProjectViolations(TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "ledger.budgie"

    def sql(self, statement: str) -> None:
        with closing(sqlite3.connect(self.path)) as connection:
            connection.execute(statement)
            connection.commit()

    def only(self, call) -> object:
        """The one violation of a refusal that must happen."""
        with self.assertRaises(ProjectError) as caught:
            call()
        self.assertIsInstance(caught.exception, Refused)
        (violation,) = caught.exception.violations
        self.assertEqual(str(caught.exception), violation.render())
        return violation

    def test_a_missing_file_and_a_foreign_database_are_not_a_project_file(self):
        missing = self.only(lambda: ProjectFile.open(self.path))
        self.assertIsInstance(missing, NotAProjectFile)
        self.assertEqual(missing.path, self.path)
        self.assertIs(missing.code, ProjectCode.NOT_A_PROJECT_FILE)
        self.sql("CREATE TABLE other (x)")
        foreign = self.only(lambda: ProjectFile.open(self.path))
        self.assertIsInstance(foreign, NotAProjectFile)
        self.assertIn("not a Budgie project", foreign.render())

    def test_a_file_of_the_format_before_names_the_file_and_the_way_to_convert_it(self):
        self.sql(f"PRAGMA application_id = {LEGACY_APPLICATION_ID}")
        violation = self.only(lambda: ProjectFile.open(self.path))
        self.assertEqual(violation, OldFormat(self.path))
        self.assertIn("tools/convert_legacy_project.py", violation.render())
        self.assertIn(str(self.path), violation.render())

    def test_a_draft_of_another_build_says_what_differs(self):
        other = ContainerSpec(APPLICATION_ID, Schema(nodes={"person": PersonRecord},
                                                    namespaces={"person": NAMESPACES["person"]}), SCHEMA_VERSION)
        Container.create(self.path, other)
        violation = self.only(lambda: ProjectFile.open(self.path))
        self.assertIsInstance(violation, DraftFromAnotherBuild)
        self.assertTrue(any("account" in line for line in violation.differences))
        self.assertIn("draft", violation.render())

    def test_a_file_changed_behind_the_back_is_a_change_from_outside(self):
        project = ProjectFile.create(self.path, LedgerState().with_persons([PersonRecord(uuid4(), "Ana", "#111111")]))
        other, state = ProjectFile.open(self.path)
        person = next(iter(state.persons.values()))
        other.save(state.with_persons([replace(person, name="Theirs")]))
        violation = self.only(lambda: project.save(project.saved_state.with_persons([replace(person, name="Mine")])))
        self.assertIsInstance(violation, ChangedOutside)
        self.assertIn("changed by something else", violation.render())

    def test_a_database_error_while_saving_is_the_generic_file_refusal(self):
        project = ProjectFile.create(self.path)
        state = project.saved_state.with_persons([PersonRecord(uuid4(), "Ana", "#111111")])
        with patch("budgie.graph.container._set_meta", side_effect=sqlite3.OperationalError("database is locked")):
            violation = self.only(lambda: project.save(state))
        self.assertIsInstance(violation, FileRefused)
        self.assertIn("locked", violation.render())

    def test_a_file_whose_pages_are_damaged_is_one_that_cannot_be_read(self):
        project = ProjectFile.create(self.path)
        for number in range(40):
            project.save_filter(f"filter {number}", "FILLER " * 100)
        content = bytearray(self.path.read_bytes())
        size = int.from_bytes(content[16:18], "big")
        page = content.index(b"FILLER", size) // size
        content[page * size:page * size + 8] = b"\xff" * 8
        self.path.write_bytes(content)
        violation = self.only(lambda: ProjectFile.open(self.path))
        self.assertIsInstance(violation, FileRefused)
        self.assertIn("damaged", violation.render())

    def test_filters_of_a_newer_interface_say_which_versions(self):
        project = ProjectFile.create(self.path)
        project.save_filter("A", "x")
        self.sql("UPDATE graph_owners SET version = 2 WHERE owner = 'ui'")
        fresh, _ = ProjectFile.open(self.path)
        violation = self.only(fresh.saved_filters)
        self.assertIsInstance(violation, InterfaceTablesTooNew)
        self.assertEqual((violation.owner, violation.stored), ("ui", 2))
        self.assertIn("version 2", violation.render())

    def test_an_export_never_writes_over_the_open_project(self):
        ProjectFile.create(self.path)
        violation = self.only(lambda: export_project(LedgerState(), ExportSelection(), self.path,
                                                      overwrite=True, protect=[self.path]))
        self.assertEqual(violation, WouldOverwriteOpenProject(self.path))
        self.assertEqual(violation.code, ProjectCode.WOULD_OVERWRITE_OPEN_PROJECT)
