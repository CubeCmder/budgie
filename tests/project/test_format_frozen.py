"""The project file's format is frozen: what guards the files people already have (design 6.2: T1, T3, T4).

* the records of the code are those of the newest snapshot (a change of one needs a new version and a migration step);
* no released snapshot or step is edited;
* for each version there is a **golden file**, written when the version was frozen, that still opens and means the same.

The golden file of a version is made once, by ``python tests/project/test_format_frozen.py``, and never again. What it means is in
``v{N}.expected.json`` in plain text, written from the records and not from the file's own encoding.
"""
from __future__ import annotations

import dataclasses
import json
import shutil
import sys
import tempfile
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from pathlib import Path
from typing import Any
from unittest import TestCase
from uuid import UUID

ROOT = Path(__file__).resolve().parents[2]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from budgie.graph import Schema  # noqa: E402
from budgie.graph.snapshots import check_lock, check_snapshots, load_snapshots  # noqa: E402
from budgie.ledger.records.person import PersonRecord  # noqa: E402
from budgie.ledger.schema import BUDGIE, NAMESPACES  # noqa: E402
from budgie.ledger.state import LedgerState  # noqa: E402
from budgie.project import ProjectFile  # noqa: E402
from budgie.project.format import SCHEMA_VERSION, SNAPSHOT_FOLDER, SNAPSHOT_LOCK, STEPS  # noqa: E402

GOLDEN = Path(__file__).parent / "golden"


def plain(value: Any) -> Any:
    """A value of a record as JSON that a person can read: numbers and dates as text, a value object with its class name."""
    if isinstance(value, Enum):
        return f"{type(value).__name__}.{value.name}"
    if isinstance(value, UUID | Decimal):
        return str(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, frozenset):
        return sorted(plain(each) for each in value)
    if isinstance(value, tuple):
        return [plain(each) for each in value]
    if dataclasses.is_dataclass(value):
        return {"": type(value).__name__, **{f.name: plain(getattr(value, f.name)) for f in dataclasses.fields(value)}}
    return value


def meaning(state: LedgerState) -> dict[str, dict[str, Any]]:
    """Every record of a state by its type's stable name and its id, in plain values."""
    return {BUDGIE.name_of(kind): {str(id): plain(record) for id, record in state.graph.all(kind).items()}
            for kind in BUDGIE.types}


class TestTheFormatIsFrozen(TestCase):
    def test_the_records_are_those_of_the_newest_snapshot(self):
        found = check_snapshots(STEPS, load_snapshots(SNAPSHOT_FOLDER), BUDGIE, SCHEMA_VERSION)
        self.assertEqual(((), ()), (found.problems, found.notes), found.suggestions)

    def test_no_released_version_was_edited_and_the_newest_is_locked(self):
        self.assertEqual((), check_lock(SNAPSHOT_LOCK, load_snapshots(SNAPSHOT_FOLDER), STEPS))
        self.assertIn(str(SCHEMA_VERSION), json.loads(SNAPSHOT_LOCK.read_text(encoding="ascii"))["snapshots"])

    def test_a_changed_record_is_noticed(self):
        smaller = Schema(nodes={"person": PersonRecord}, namespaces={"person": NAMESPACES["person"]})
        self.assertTrue(check_snapshots(STEPS, load_snapshots(SNAPSHOT_FOLDER), smaller, SCHEMA_VERSION).problems)


class TestTheGoldenFiles(TestCase):
    def test_every_version_has_one_and_it_still_opens_and_means_the_same(self):
        for version in load_snapshots(SNAPSHOT_FOLDER):
            with self.subTest(version=version), tempfile.TemporaryDirectory() as folder:
                copy = Path(shutil.copy(GOLDEN / f"v{version}.budgie", folder))      # opening may migrate it
                _, state = ProjectFile.open(copy)
                expected = json.loads((GOLDEN / f"v{version}.expected.json").read_text(encoding="utf-8"))
                self.assertEqual(expected, meaning(state))

    def test_the_golden_file_holds_every_type_of_record_and_of_value(self):
        text = (GOLDEN / f"v{SCHEMA_VERSION}.expected.json").read_text(encoding="utf-8")
        for name, records in json.loads(text).items():
            self.assertTrue(records, name)
        for value in BUDGIE.values:
            cls = value if isinstance(value, type) else BUDGIE.values[value]
            self.assertIn(f'"{cls.__name__}"', text)


def make_golden() -> None:
    """Write the golden file of the current version (once; an existing one is never replaced)."""
    from tests.project.test_project import rich_state
    state = rich_state()
    ProjectFile.create(GOLDEN / f"v{SCHEMA_VERSION}.budgie", state)
    (GOLDEN / f"v{SCHEMA_VERSION}.expected.json").write_text(
        json.dumps(meaning(state), indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    make_golden()
