"""What a Budgie project file is: its identity in SQLite, its schema version, and which store each record type fills.

The file is a kernel container (``budgie.graph.container``) of the ledger schema ``budgie.ledger.schema.BUDGIE``. Its
own signature keeps it apart from the file of the builds before the kernel:

* a new ``application_id``, so that those builds, which refuse a file that is not theirs, refuse a new file without
  reading further (they would otherwise run their SQL migrations on it);
* versions that start again at 1, with no offset: the number is this format's own and tells nothing about the old one.

**The format is a draft** (design 6.4) until the conversion of the real project, so there are no snapshots, no lock
and no migration steps: a file whose manifest differs from this code's is refused, and the project is converted again
from the original.
"""
from __future__ import annotations

from typing import Final

from budgie.graph.container import ContainerSpec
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

#: The schema version this code writes and reads. A draft: it stays 1 until the format is frozen (design phase 8).
SCHEMA_VERSION: Final = 1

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
    "APPLICATION_ID", "LEGACY_APPLICATION_ID", "SCHEMA_VERSION", "SPEC", "STORES", "UI_OWNER", "UI_TABLES", "UI_VERSION",
]
