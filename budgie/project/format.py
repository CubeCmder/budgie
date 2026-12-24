"""What a Budgie project file is: its identity in SQLite, its schema version, and which store each record type fills.

The file is a kernel container (``budgie.graph.container``) of the ledger schema ``budgie.ledger.schema.BUDGIE``. Its
own signature keeps it apart from the file of the builds before the kernel:

* a new ``application_id``, so that those builds, which refuse a file that is not theirs, refuse a new file without
  reading further (they would otherwise run their SQL migrations on it);
* versions that start again at 1, with no offset: the number is this format's own and tells nothing about the old one.

**The format is frozen** (design 6.4, version 1 on 2026-12-24). ``schema_versions/v{N}.json`` says what version ``N`` is and
``lock.json`` keeps a released one from being edited. A change of a record is a new version: raise ``SCHEMA_VERSION``, add a
``Step`` to ``STEPS``, run ``tools/write_schema_version.py``, and add a golden file (``tests/project/test_format_frozen.py``
fails until all of it is done). The first step also has to hand a ``MigrationPlan`` to ``Container.open`` in ``file.py``.
"""
from __future__ import annotations

from pathlib import Path
from typing import Final

from budgie.graph.container import ContainerSpec
from budgie.graph.migrate import Step
from budgie.ledger.records.account import AccountRecord
from budgie.ledger.records.categories import CategoryRecord
from budgie.ledger.records.categorization import Categorization
from budgie.ledger.records.goals import CategoryGoalRecord, GroupGoalRecord
from budgie.ledger.records.groups import GroupRecord, MembershipRecord
from budgie.ledger.records.person import PersonRecord
from budgie.ledger.records.rules import RuleRecord
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.schema import BUDGIE

#: ``PRAGMA application_id`` of a project file of this format: the four letters "BDG2" read as a big-endian number.
APPLICATION_ID: Final = 0x42444732

#: ``PRAGMA application_id`` of the project files made before the kernel ("BUDG"). The old builds read it and nothing
#: else of the header to know a file is theirs, so it is also how this code recognises one and sends the person to the
#: conversion tool.
LEGACY_APPLICATION_ID: Final = 0x42554447

#: The schema version this code writes and reads.
SCHEMA_VERSION: Final = 1

#: The migration steps, one for each version above the first. None yet.
STEPS: Final[tuple[Step, ...]] = ()

#: The snapshot of every version and their checksums.
SNAPSHOT_FOLDER: Final = Path(__file__).parent / "schema_versions"
SNAPSHOT_LOCK: Final = SNAPSHOT_FOLDER / "lock.json"

#: What the file holds: the container's header is checked against this.
SPEC: Final = ContainerSpec(APPLICATION_ID, BUDGIE, SCHEMA_VERSION)

#: The owner of the interface's own tables in the file (``ui_saved_filters``, ``ui_settings``) and the version of those
#: tables. The version changes with them, never with the ledger's schema.
UI_OWNER: Final = "ui"
UI_VERSION: Final = 1

#: The tables of the owner ``ui``, as ``Owner.ensure_tables`` takes them: name, then the text after ``CREATE TABLE name``.
UI_TABLES: Final = {
    "saved_filters": "(name TEXT PRIMARY KEY, body TEXT NOT NULL)",
    "settings": "(key TEXT PRIMARY KEY, value TEXT NOT NULL)",
}

#: The store of ``LedgerState`` (and the key of ``ProjectInfo.counts``) that each record type fills, in the order the
#: stores are listed everywhere.
STORES: Final[dict[type, str]] = {
    PersonRecord: "persons",
    AccountRecord: "accounts",
    TransactionRecord: "transactions",
    CategoryRecord: "categories",
    Categorization: "categorizations",
    RuleRecord: "rules",
    GroupRecord: "groups",
    MembershipRecord: "memberships",
    CategoryGoalRecord: "category_goals",
    GroupGoalRecord: "group_goals",
}

__all__ = [
    "APPLICATION_ID", "LEGACY_APPLICATION_ID", "SCHEMA_VERSION", "SNAPSHOT_FOLDER",
    "SNAPSHOT_LOCK", "SPEC", "STEPS", "STORES", "UI_OWNER", "UI_TABLES", "UI_VERSION",
]
