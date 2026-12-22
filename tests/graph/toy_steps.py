"""The migration steps of the toy library, as Budgie's will be written (design 8): data and small pure functions.

This module imports nothing of the schema, the domain or the toy classes (a layout test checks it): only the
operations of ``budgie.graph.migrate``. A step that needs code of an old version carries a frozen copy of it here.
"""
from __future__ import annotations

from typing import Any
from uuid import NAMESPACE_OID, uuid5

from budgie.graph.migrate import (
    AddField, AddMember, AddValueField, ConvertField, ConvertValueField, DeleteWhere, DropField, DropMember,
    DropType, MapRecords, RenameEnum, RenameField, RenameMember, RenameType, RenameValueField, RenameValueType,
    SetConstraint, Step,
)

NON_NEGATIVE = {"name": "non_negative", "version": 1, "params": {}}
POSITIVE = {"name": "positive", "version": 1, "params": {}}
STARS = {"name": "range", "version": 1, "params": {"lo": 1, "hi": 5}}
#: The namespace of the ``summary`` type of version 3 (a namespace never changes).
SUMMARY_NAMESPACE = "00000000-0000-0000-0000-000000009009"


# ---- version 1 to 2 ----

def _at_least_one(pages: int) -> int:
    """A book of no pages had no page count: it now has one page, the least the new rule allows."""
    return max(pages, 1)


def _stars_from_one_to_five(stars: int) -> int:
    """The old scale was 0 to 10; the new one is 1 to 5, and a value outside it is moved to the nearest end."""
    return min(max(stars, 1), 5)


def _renewal_of_no_days(fields: dict[str, Any]) -> bool:
    """A renewal of no days renews nothing."""
    return bool(fields["extra_days"] == 0)


STEP_2 = Step(2, (
    DropType("scrap", reason="scraps were notes to oneself and are no longer kept"),
    RenameField("book", "title", "name"),
    AddField("book", "isbn", "string", None, optional=True),
    RenameMember("genre", "NOVEL", "FICTION"),
    AddValueField("note", "private", "boolean", False),
    ConvertValueField("note", "stars", _stars_from_one_to_five),
    SetConstraint("note", "stars", "range", STARS),
    ConvertField("book", "pages", _at_least_one),
    SetConstraint("book", "pages", "non_negative", None),
    SetConstraint("book", "pages", "positive", POSITIVE),
    DeleteWhere("renewal", _renewal_of_no_days, "a renewal of no days renews nothing"),
    SetConstraint("renewal", "extra_days", "non_negative", None),
    SetConstraint("renewal", "extra_days", "positive", POSITIVE),
), "scraps go, books are named, genres and notes are tightened")


# ---- version 2 to 3 ----

def _summaries(data: dict[str, dict[str, dict[str, Any]]]) -> None:
    """One summary for each shelf: how many books stand on it. The id is made from the shelf's, so it never varies."""
    books: dict[str, int] = {}
    for fields in data.get("book", {}).values():
        books[fields["shelf"]] = books.get(fields["shelf"], 0) + 1
    data["summary"] = {str(uuid5(NAMESPACE_OID, f"summary:{shelf}")): {"shelf": shelf, "books": books.get(shelf, 0)}
                       for shelf in data.get("shelf", {})}


def _add_summary_type(manifest: dict[str, Any]) -> dict[str, Any]:
    """The declared manifest change of ``_summaries``: the new ``summary`` type."""
    manifest["nodes"]["summary"] = {
        "namespace": SUMMARY_NAMESPACE, "identity": [], "unique": [], "indexes": [], "constraints": [],
        "fields": [
            {"name": "shelf", "type": {"type": "ref", "to": ["shelf"], "enums": []}, "optional": False,
             "constraints": [], "has_default": False},
            {"name": "books", "type": "int", "optional": False, "constraints": [NON_NEGATIVE],
             "has_default": False},
        ]}
    return manifest


STEP_3 = Step(3, (
    RenameType("borrower", "reader"),
    RenameValueType("paperback", "softback"),
    RenameValueField("hardback", "cover", "jacket"),
    AddMember("genre", "NONFICTION", "nonfiction"),
    DropMember("genre", "FACT", replacement="NONFICTION"),
    RenameMember("mode", "SHORT", "BRIEF"),
    RenameEnum("mode", "loan_mode"),
    DropField("book", "tags"),
    AddField("shelf", "room", "string", "main"),
    MapRecords(_summaries, _add_summary_type, changes=("summary",), reason="never"),
), "readers, softbacks, loan modes, summaries")

STEPS = (STEP_2, STEP_3)
