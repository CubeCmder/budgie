"""The reading half of the conversion tool: a project file of the old format (version 7 or 8) as plain dicts.

This module imports nothing of Budgie, on purpose. The old format is frozen, but the records and the project code that
read it are not: every remodel of the new model would otherwise break the one tool that has to keep reading the old
files. So the old tables, their columns and the rules of each column are written out here, with the Python standard
library only (a test imports this module in a fresh interpreter and checks that no Budgie module came along).

What it promises:

* **The source is never changed.** The file is opened read-only (SQLite's ``mode=ro``), in one read transaction, and a
  file with a journal beside it is refused before it is opened (a journal means a program may be writing, or has
  crashed in the middle of a write; opening the file could roll it back, which is a write).
* **A row that cannot be read is a finding, not a crash.** Every row is decoded alone; the ones that fail are listed
  with what a person can recognise them by, and the others are returned. Nothing is guessed: a value that is not of the
  type its column declares is a finding, not converted.
* **The decoded rows are plain dicts** of ``uuid.UUID``, ``decimal.Decimal``, aware UTC ``datetime`` and the basic types.
  What a row means for the new model (a reference that dangles, a goal without a unit) is for the caller to judge.
"""
from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import urllib.parse
import uuid
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Final

#: ``PRAGMA application_id`` of the old format: "BUDG" read as a big-endian number.
LEGACY_APPLICATION_ID: Final = 0x42554447

#: The same field of the new format ("BDG2"). It is only recognised here, to say "already converted".
NEW_APPLICATION_ID: Final = 0x42444732

#: The version of the old format whose tables are written out in ``TABLE_COLUMNS``.
LEGACY_VERSION: Final = 7

#: Version 8 is version 7 with one more column, last in ``categories``: a label, essential or discretionary. No page ever set
#: one and the new format has no place for it, so an empty label is dropped and a label that is set is a finding.
LABEL_VERSION: Final = 8
LABEL_COLUMN: Final = "necessity"

#: The versions this module reads.
READ_VERSIONS: Final = (LEGACY_VERSION, LABEL_VERSION)

#: What the name of an interface setting starts with in the ``meta`` table.
VIEW_PREFIX: Final = "view."

#: The ``meta`` keys the new file makes for itself, so they are not carried over.
_OWN_META: Final = frozenset({"revision", "created_at", "saved_at"})

#: The tables of the old format, in the order they were loaded, with their columns in order.
TABLE_COLUMNS: Final[dict[str, tuple[str, ...]]] = {
    "persons": ("id", "name", "color"),
    "accounts": ("id", "name", "type", "institution", "account_number_last4", "description", "is_active", "owner_id",
                 "sign_convention"),
    "categories": ("id", "name", "level", "parent_id", "description"),
    "rules": ("id", "category_id", "spec", "confidence", "priority", "enabled", "constraints"),
    "transactions": ("id", "account_id", "date", "amount", "description", "merchant", "notes", "transfer_id",
                     "external_id"),
    "categorizations": ("transaction_id", "target_id", "source", "confidence", "matched_pattern", "matched_rule_id"),
    "groups": ("id", "name", "color", "note"),
    "memberships": ("id", "group_id", "transaction_id", "source"),
    "goals": ("id", "amount", "category_id", "group_id", "per"),
}

#: The other tables the old format had: ``meta(key, value)`` and ``saved_filters(name, body)``.
_OTHER_COLUMNS: Final[dict[str, tuple[str, ...]]] = {"meta": ("key", "value"), "saved_filters": ("name", "body")}

#: Which columns of a row say what it is to a person, for a row that cannot be decoded (columns by index).
_LABEL_COLUMNS: Final[dict[str, tuple[int, ...]]] = {
    "persons": (1,), "accounts": (1,), "categories": (1,), "rules": (1, 2), "transactions": (2, 3, 4),
    "categorizations": (0,), "groups": (1,), "memberships": (1, 2), "goals": (1, 4),
}

_ACCOUNT_TYPES: Final = frozenset({"credit_card", "checking", "savings", "investment", "loan", "cash"})
_CATEGORIZATION_SOURCES: Final = frozenset({"manual", "auto_regex", "auto_keyword", "imported"})
_MEMBERSHIP_SOURCES: Final = frozenset({"manual", "rule"})
_GOAL_UNITS: Final = frozenset({"weekly", "monthly", "quarterly", "yearly"})
_MATCH_FIELDS: Final = frozenset({"any", "description", "merchant"})
_DIRECTIONS: Final = frozenset({"any", "expense", "income"})

#: How deep a rule spec may nest; a file that nests more is not one Budgie wrote.
_MAX_SPEC_DEPTH: Final = 100

Row = dict[str, Any]


class Refusal(Exception):
    """The file is not one this tool can read, or cannot be read safely. The message says what to do."""


@dataclass(frozen=True)
class DecodeProblem:
    """One row (or setting) that cannot be read.

    Attributes
    ----------
    table : str
        The old table.
    key : str
        The row's key as stored (an id as text), so the row can be found in the file.
    label : str
        What a person can recognise the row by, from the columns that could be read as text.
    message : str
        Why the row cannot be read.
    """

    table: str
    key: str
    label: str
    message: str


@dataclass
class LegacyData:
    """Everything in an old project file, as plain data.

    Attributes
    ----------
    rows : dict[str, list[Row]]
        The decoded rows of each ledger table, in the order of the file's primary key (SQLite's rowid order).
    problems : list[DecodeProblem]
        The rows that could not be decoded, or that repeat the id of another row. They are not in ``rows``.
    bad_keys : dict[str, set[str]]
        The ids (as lower-case text) of the rows in ``problems``, per table, so a caller can tell a reference to a
        row that is there but unreadable from one that points at nothing.
    saved_filters : list[tuple[str, str]]
        Name and body of each named filter, in the order they were first saved.
    last_filter : str or None
        The filter in use when the project was closed.
    view_settings : dict[str, str]
        The interface's settings (``meta`` keys that start with ``view.``), by name without the prefix, in key order.
    ignored_meta : list[str]
        ``meta`` keys that are neither the file's own facts nor the interface's (not carried over).
    extra_tables : list[str]
        Tables that the old format does not have (not carried over).
    digest : str
        SHA-256 of the file as it was read.
    """

    rows: dict[str, list[Row]] = field(default_factory=dict)
    problems: list[DecodeProblem] = field(default_factory=list)
    bad_keys: dict[str, set[str]] = field(default_factory=dict)
    saved_filters: list[tuple[str, str]] = field(default_factory=list)
    last_filter: str | None = None
    view_settings: dict[str, str] = field(default_factory=dict)
    ignored_meta: list[str] = field(default_factory=list)
    extra_tables: list[str] = field(default_factory=list)
    digest: str = ""


def file_digest(path: Path) -> str:
    """The SHA-256 of a file's bytes.

    Parameters
    ----------
    path : Path
        The file to read (it is only read).

    Returns
    -------
    str
        The digest as 64 hex digits.
    """
    sha = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            sha.update(block)
    return sha.hexdigest()


# ---- the rules of each column ----------------------------------------------------------------------------------------

def _text(value: Any, what: str) -> str:
    """A value that must be text (the column is declared ``TEXT``)."""
    if not isinstance(value, str):
        raise ValueError(f"{what} must be text, found {type(value).__name__}")
    return value


def _opt_text(value: Any, what: str) -> str | None:
    return None if value is None else _text(value, what)


def _uuid(value: Any, what: str) -> uuid.UUID:
    """An id: text that reads as a UUID."""
    try:
        return uuid.UUID(_text(value, what))
    except ValueError:
        raise ValueError(f"{what} is not an id: {value!r}") from None


def _opt_uuid(value: Any, what: str) -> uuid.UUID | None:
    return None if value is None else _uuid(value, what)


def _flag(value: Any, what: str) -> bool:
    """A yes/no column: the integer 0 or 1."""
    if type(value) is not int or value not in (0, 1):
        raise ValueError(f"{what} must be 0 or 1, found {value!r}")
    return bool(value)


def _integer(value: Any, what: str) -> int:
    if type(value) is not int:
        raise ValueError(f"{what} must be a whole number, found {value!r}")
    return value


def _real(value: Any, what: str) -> float:
    """A ``REAL`` column: a finite number (SQLite hands an integer written there back as a float)."""
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError(f"{what} must be a finite number, found {value!r}")
    return float(value)


def _decimal(value: Any, what: str) -> Decimal:
    """Money or a goal's amount: text that reads as a finite decimal number (kept as written, ``10.50`` stays so)."""
    text = _text(value, what)
    try:
        number = Decimal(text)
    except InvalidOperation:
        raise ValueError(f"{what} is not a number: {text!r}") from None
    if not number.is_finite():
        raise ValueError(f"{what} is not a finite number: {text!r}")
    return number


def _choice(value: Any, allowed: frozenset[str], what: str) -> str:
    text = _text(value, what)
    if text not in allowed:
        raise ValueError(f"{what} is {text!r}, which is none of {', '.join(sorted(allowed))}")
    return text


def _moment(value: Any, what: str) -> datetime:
    """A date of a transaction: ISO 8601 text with a UTC offset, returned in UTC (the same instant)."""
    text = _text(value, what)
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        raise ValueError(f"{what} is not a date: {text!r}") from None
    if moment.utcoffset() is None:
        raise ValueError(f"{what} has no time zone: {text!r}")
    return moment.astimezone(timezone.utc)


def _spec(data: Any, depth: int = 0) -> Row:
    """A rule spec: the JSON object of the old ``rules.spec`` column, checked and returned in one canonical shape.

    Parameters
    ----------
    data : Any
        The parsed JSON.
    depth : int
        How deep the spec nests already.

    Returns
    -------
    Row
        ``{"kind": "regex", "pattern", "field"}``, ``{"kind": "keyword", "keyword", "threshold"}``,
        ``{"kind": "all_of" | "any_of", "specs": [...]}`` or ``{"kind": "not", "spec": {...}}``.

    Raises
    ------
    ValueError
        If the data is not a spec of one of these kinds.
    """
    if depth > _MAX_SPEC_DEPTH:
        raise ValueError("the rule spec nests too deeply")
    if not isinstance(data, dict):
        raise ValueError("a rule spec must be a JSON object")
    kind = data.get("kind")
    if kind == "regex":
        return {"kind": "regex", "pattern": _text(data.get("pattern"), "the pattern of a regex"),
                "field": _choice(data.get("field"), _MATCH_FIELDS, "the field of a regex")}
    if kind == "keyword":
        threshold = data.get("threshold")
        if type(threshold) not in (int, float):
            raise ValueError(f"the threshold of a keyword must be a number, found {threshold!r}")
        return {"kind": "keyword", "keyword": _text(data.get("keyword"), "the word of a keyword"),
                "threshold": _real(threshold, "the threshold of a keyword")}
    if kind in ("all_of", "any_of"):
        children = data.get("specs")
        if not isinstance(children, list):
            raise ValueError(f"the children of {kind} must be a list")
        return {"kind": kind, "specs": [_spec(child, depth + 1) for child in children]}
    if kind == "not":
        return {"kind": "not", "spec": _spec(data.get("spec"), depth + 1)}
    raise ValueError(f"unknown rule kind {kind!r}")


def _constraints(data: Any) -> list[Row]:
    """The limits of a rule: the JSON list of the old ``rules.constraints`` column, checked for shape.

    Only the shape is checked here (the kind, the type of each part). Whether the limits make sense (the largest amount
    below the smallest) is for the new model to say.

    Raises
    ------
    ValueError
        If the data is not a list of amount and date limits.
    """
    if not isinstance(data, list):
        raise ValueError("the limits of a rule must be a list")
    found: list[Row] = []
    for item in data:
        kind = item.get("kind") if isinstance(item, dict) else None
        if kind == "amount":
            maximum = item.get("maximum")
            found.append({"kind": "amount", "minimum": str(_decimal(item.get("minimum"), "the smallest amount")),
                          "maximum": None if maximum is None else str(_decimal(maximum, "the largest amount")),
                          "direction": _choice(item.get("direction"), _DIRECTIONS, "the direction of an amount limit")})
        elif kind == "date":
            parts: Row = {"kind": "date"}
            for name in ("weekdays", "days_of_month"):
                values = item.get(name)
                if not isinstance(values, list) or any(type(v) is not int for v in values):
                    raise ValueError(f"{name} of a date limit must be a list of whole numbers")
                parts[name] = sorted(set(values))
            for name in ("start", "end"):
                day = item.get(name)
                if day is not None:
                    try:
                        day = date.fromisoformat(_text(day, f"the {name} of a date limit")).isoformat()
                    except ValueError:
                        raise ValueError(f"the {name} of a date limit is not a date: {day!r}") from None
                parts[name] = day
            found.append(parts)
        else:
            raise ValueError(f"unknown rule limit {kind!r}")
    return found


# ---- one decoder per table -------------------------------------------------------------------------------------------

def _person(r: tuple[Any, ...]) -> Row:
    return {"id": _uuid(r[0], "id"), "name": _text(r[1], "name"), "color": _text(r[2], "color")}


def _account(r: tuple[Any, ...]) -> Row:
    sign = r[8]
    if sign is not None and (type(sign) is not int or sign not in (-1, 1)):
        raise ValueError(f"sign_convention must be -1, 1 or empty, found {sign!r}")
    return {"id": _uuid(r[0], "id"), "name": _text(r[1], "name"), "type": _choice(r[2], _ACCOUNT_TYPES, "type"),
            "institution": _text(r[3], "institution"), "account_number_last4": _text(r[4], "account_number_last4"),
            "description": _text(r[5], "description"), "is_active": _flag(r[6], "is_active"),
            "owner_id": _opt_uuid(r[7], "owner_id"), "sign_convention": sign}


def _category(r: tuple[Any, ...]) -> Row:
    level = _integer(r[2], "level")
    if level not in (1, 2, 3):
        raise ValueError(f"level must be 1, 2 or 3, found {level}")
    return {"id": _uuid(r[0], "id"), "name": _text(r[1], "name"), "level": level,
            "parent_id": _opt_uuid(r[3], "parent_id"), "description": _text(r[4], "description")}


def _rule(r: tuple[Any, ...]) -> Row:
    try:
        spec_data = json.loads(_text(r[2], "spec"))
        limit_data = json.loads(_text(r[6], "constraints"))
    except json.JSONDecodeError as error:
        raise ValueError(f"the spec or the limits are not JSON: {error}") from None
    return {"id": _uuid(r[0], "id"), "category_id": _uuid(r[1], "category_id"), "spec": _spec(spec_data),
            "confidence": _real(r[3], "confidence"), "priority": _integer(r[4], "priority"),
            "enabled": _flag(r[5], "enabled"), "constraints": _constraints(limit_data)}


def _transaction(r: tuple[Any, ...]) -> Row:
    return {"id": _uuid(r[0], "id"), "account_id": _uuid(r[1], "account_id"), "date": _moment(r[2], "date"),
            "amount": _decimal(r[3], "amount"), "description": _text(r[4], "description"),
            "merchant": _text(r[5], "merchant"), "notes": _text(r[6], "notes"),
            "transfer_id": _opt_text(r[7], "transfer_id"), "external_id": _opt_text(r[8], "external_id")}


def _categorization(r: tuple[Any, ...]) -> Row:
    return {"transaction_id": _uuid(r[0], "transaction_id"), "target_id": _uuid(r[1], "target_id"),
            "source": _choice(r[2], _CATEGORIZATION_SOURCES, "source"), "confidence": _real(r[3], "confidence"),
            "matched_pattern": _opt_text(r[4], "matched_pattern"), "matched_rule_id": _opt_uuid(r[5], "matched_rule_id")}


def _group(r: tuple[Any, ...]) -> Row:
    return {"id": _uuid(r[0], "id"), "name": _text(r[1], "name"), "color": _opt_text(r[2], "color"),
            "note": _text(r[3], "note")}


def _membership(r: tuple[Any, ...]) -> Row:
    group, transaction = _uuid(r[1], "group_id"), _uuid(r[2], "transaction_id")
    row = {"id": _uuid(r[0], "id"), "group_id": group, "transaction_id": transaction,
           "source": _choice(r[3], _MEMBERSHIP_SOURCES, "source")}
    if row["id"] != uuid.uuid5(group, str(transaction)):     # the old rule for the id of "this transaction in this group"
        raise ValueError("the id is not the one of its group and transaction")
    return row


def _goal(r: tuple[Any, ...]) -> Row:
    per = r[4]
    return {"id": _uuid(r[0], "id"), "amount": _decimal(r[1], "amount"), "category_id": _opt_uuid(r[2], "category_id"),
            "group_id": _opt_uuid(r[3], "group_id"), "per": None if per is None else _choice(per, _GOAL_UNITS, "per")}


_DECODERS: Final[dict[str, Callable[[tuple[Any, ...]], Row]]] = {
    "persons": _person, "accounts": _account, "categories": _category, "rules": _rule, "transactions": _transaction,
    "categorizations": _categorization, "groups": _group, "memberships": _membership, "goals": _goal,
}


# ---- opening the file ------------------------------------------------------------------------------------------------

def _readonly_uri(path: Path) -> str:
    """The SQLite URI that opens ``path`` read-only (a ``?`` or ``#`` in the path is quoted, not taken as syntax)."""
    return "file:" + urllib.parse.quote(str(path.resolve()), safe="/") + "?mode=ro"


def _check_beside(path: Path) -> None:
    """Refuse a file with a journal beside it: a program may be writing it, or a write was cut short.

    Raises
    ------
    Refusal
        If ``<name>-journal``, ``<name>-wal`` or ``<name>-shm`` exists.
    """
    for suffix in ("-journal", "-wal", "-shm"):
        beside = path.with_name(path.name + suffix)
        if beside.exists():
            raise Refusal(
                f"{path} has {beside.name} beside it. A program may be writing to the project, or it was closed in the "
                f"middle of a save. Close Budgie, open the project once in the build of Budgie that made it (which "
                f"completes or undoes the save), close it again, and run this tool again. Nothing was changed.")


def _check_header(connection: sqlite3.Connection, path: Path) -> None:
    """Refuse a database that is not an old-format project of version 7 or 8, saying what to do.

    Raises
    ------
    Refusal
        If it is a project of the new format, another application's file, older than version 7, newer than 8, or it
        does not have the tables and columns of its version.
    """
    application = int(connection.execute("PRAGMA application_id").fetchone()[0])
    version = int(connection.execute("PRAGMA user_version").fetchone()[0])
    if application == NEW_APPLICATION_ID:
        raise Refusal(f"{path} is already a project of the new format. There is nothing to convert; open it in Budgie.")
    if application != LEGACY_APPLICATION_ID:
        raise Refusal(f"{path} is not a Budgie project file.")
    if version < LEGACY_VERSION:
        raise Refusal(
            f"{path} is a project of version {version} of the old format; this tool reads versions {LEGACY_VERSION} and {LABEL_VERSION}. "
            f"Open it once in the build of Budgie that made it, which brings it up to date (it makes a "
            f"backup first), close that build, and run this tool again.")
    if version not in READ_VERSIONS:
        raise Refusal(f"{path} is version {version}, newer than the old format this tool reads ({LABEL_VERSION}).")
    expected = {**TABLE_COLUMNS, **_OTHER_COLUMNS}
    if version == LABEL_VERSION:
        expected["categories"] = (*TABLE_COLUMNS["categories"], LABEL_COLUMN)
    found = {name: [c[1] for c in connection.execute(f"PRAGMA table_info({name})")]
             for name in {*TABLE_COLUMNS, *_OTHER_COLUMNS}}
    for name, columns in expected.items():
        if found[name] != list(columns):
            raise Refusal(f"{path} says it is version {version}, but its table {name!r} does not have the "
                          f"columns of that version. It was not read.")


def _check_labels(connection: sqlite3.Connection, data: LegacyData) -> None:
    """List every category of a version 8 file that has a label (see ``LABEL_VERSION``): dropping it would lose a choice."""
    if int(connection.execute("PRAGMA user_version").fetchone()[0]) != LABEL_VERSION:
        return
    for key, name, label in connection.execute(
            f"SELECT id, name, {LABEL_COLUMN} FROM categories WHERE {LABEL_COLUMN} IS NOT NULL ORDER BY rowid"):
        data.problems.append(DecodeProblem("categories", str(key), str(name),
                                           f"it has the label {label!r}, and the new format has no place for labels yet"))


def _decode_table(connection: sqlite3.Connection, table: str, data: LegacyData) -> None:
    """Decode every row of one ledger table into ``data``, each row alone."""
    columns = TABLE_COLUMNS[table]
    rows: list[Row] = []
    seen: set[uuid.UUID] = set()
    key_name = columns[0]
    bad = data.bad_keys.setdefault(table, set())
    for raw in connection.execute(f"SELECT {', '.join(columns)} FROM {table} ORDER BY rowid"):
        raw = tuple(raw)
        shown = ", ".join(str(raw[i]) for i in _LABEL_COLUMNS[table])
        key = str(raw[0])
        try:
            row = _DECODERS[table](raw)
        except (ValueError, TypeError, AttributeError, ArithmeticError) as error:
            data.problems.append(DecodeProblem(table, key, shown, str(error)))
            bad.add(key.lower())
            continue
        if row[key_name] in seen:
            data.problems.append(DecodeProblem(table, key, shown, "another row has the same id"))
            continue
        seen.add(row[key_name])
        rows.append(row)
    data.rows[table] = rows


def open_legacy(path: Path) -> LegacyData:
    """Read an old project file, without changing it.

    Parameters
    ----------
    path : Path
        The old project file.

    Returns
    -------
    LegacyData
        Every ledger row that could be decoded, the rows that could not, and the interface's data. Reading is one
        transaction, so the data is one version of the file.

    Raises
    ------
    Refusal
        If the file is missing, not a SQLite database, not an old project of version 7 or 8, has a journal beside it, fails
        SQLite's own check, or changes while it is being read.
    """
    if not path.is_file():
        raise Refusal(f"{path} does not exist or is not a file.")
    _check_beside(path)
    with open(path, "rb") as handle:
        if handle.read(16) != b"SQLite format 3\x00":
            raise Refusal(f"{path} is not a SQLite database, so it is not a Budgie project file.")
    before = path.stat()
    data = LegacyData(digest=file_digest(path))
    try:
        with closing(sqlite3.connect(_readonly_uri(path), uri=True, isolation_level=None, timeout=1.0)) as connection:
            connection.execute("BEGIN")        # one read transaction: every table is read from the same version
            _check_header(connection, path)
            answer = connection.execute("PRAGMA quick_check").fetchone()[0]
            if answer != "ok":
                raise Refusal(f"{path} is damaged: SQLite's own check says {answer!r}. Restore a backup copy; nothing "
                              f"was changed.")
            for table in TABLE_COLUMNS:
                _decode_table(connection, table, data)
            _check_labels(connection, data)
            _read_interface_data(connection, data)
            names = {str(n) for (n,) in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            data.extra_tables = sorted(n for n in names if n not in TABLE_COLUMNS and n not in _OTHER_COLUMNS
                                       and not n.startswith("sqlite_"))
            connection.execute("COMMIT")
    except sqlite3.Error as error:
        raise Refusal(f"{path} cannot be read: {error}. Nothing was changed.") from None
    after = path.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise Refusal(f"{path} changed while it was being read. Close the program that uses it and run this tool again.")
    return data


def _read_interface_data(connection: sqlite3.Connection, data: LegacyData) -> None:
    """Read the named filters and the ``meta`` table into ``data`` (text only; the tool never reads what a filter says)."""
    for raw in connection.execute("SELECT name, body FROM saved_filters ORDER BY rowid"):
        name, body = raw
        if isinstance(name, str) and isinstance(body, str):
            data.saved_filters.append((name, body))
        else:
            data.problems.append(DecodeProblem("saved_filters", str(name), str(name), "the name and the body must be text"))
    for key, value in connection.execute("SELECT key, value FROM meta ORDER BY key"):
        if not isinstance(key, str) or not isinstance(value, str):
            data.problems.append(DecodeProblem("meta", str(key), str(key), "the key and the value must be text"))
        elif key == "last_filter":
            data.last_filter = value
        elif key.startswith(VIEW_PREFIX):
            data.view_settings[key[len(VIEW_PREFIX):]] = value
        elif key not in _OWN_META:
            data.ignored_meta.append(key)
