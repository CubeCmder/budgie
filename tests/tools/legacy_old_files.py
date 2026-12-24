"""Old-format project files (version 7, before the graph kernel), made for the tests of the conversion tool.

The tables are the DDL of the old format, **frozen here**: the code that wrote them is gone, and a test that took the
schema from the current code would move with it. ``OldBuilder`` writes rows by hand (so a test can write a row the old
app would never have made: a dangling reference, a goal twice, a root called "Misc"); ``rows_from_state`` turns a
current ``LedgerState`` into the rows the old app would have written for it (a mirror of the old ``tables.py``), so the
imported ``samples/`` can be made into an old file.
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

OLD_APPLICATION_ID = 0x42554447
OLD_VERSION = 7

#: Version 8: a label on a category, in a column added at the end (branch ``wip/budget-plan``, commit 41ce070).
LABEL_VERSION = 8
LABEL_DDL = "ALTER TABLE categories ADD COLUMN necessity TEXT"

#: The DDL of version 7, as the old ``create_schema`` ran it.
OLD_DDL = (
    "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    "CREATE TABLE saved_filters (name TEXT PRIMARY KEY, body TEXT NOT NULL)",
    "CREATE TABLE persons (id TEXT PRIMARY KEY, name TEXT NOT NULL, color TEXT NOT NULL)",
    "CREATE TABLE accounts (id TEXT PRIMARY KEY, name TEXT NOT NULL, type TEXT NOT NULL, institution TEXT NOT NULL, "
    "account_number_last4 TEXT NOT NULL, description TEXT NOT NULL, is_active INTEGER NOT NULL, owner_id TEXT, "
    "sign_convention INTEGER)",
    "CREATE TABLE categories (id TEXT PRIMARY KEY, name TEXT NOT NULL, level INTEGER NOT NULL, parent_id TEXT, "
    "description TEXT NOT NULL)",
    "CREATE TABLE rules (id TEXT PRIMARY KEY, category_id TEXT NOT NULL, spec TEXT NOT NULL, confidence REAL NOT NULL, "
    "priority INTEGER NOT NULL, enabled INTEGER NOT NULL, constraints TEXT NOT NULL DEFAULT '[]')",
    "CREATE TABLE transactions (id TEXT PRIMARY KEY, account_id TEXT NOT NULL, date TEXT NOT NULL, amount TEXT NOT NULL, "
    "description TEXT NOT NULL, merchant TEXT NOT NULL, notes TEXT NOT NULL, transfer_id TEXT, external_id TEXT)",
    "CREATE TABLE categorizations (transaction_id TEXT PRIMARY KEY, target_id TEXT NOT NULL, source TEXT NOT NULL, "
    "confidence REAL NOT NULL, matched_pattern TEXT, matched_rule_id TEXT)",
    "CREATE TABLE groups (id TEXT PRIMARY KEY, name TEXT NOT NULL, color TEXT, note TEXT NOT NULL)",
    "CREATE TABLE memberships (id TEXT PRIMARY KEY, group_id TEXT NOT NULL, transaction_id TEXT NOT NULL, "
    "source TEXT NOT NULL)",
    "CREATE TABLE goals (id TEXT PRIMARY KEY, amount TEXT NOT NULL, category_id TEXT, group_id TEXT, per TEXT)",
)

#: Column count of each ledger table, so ``OldBuilder.insert`` can check a row.
TABLES = ("persons", "accounts", "categories", "rules", "transactions", "categorizations", "groups", "memberships",
          "goals")


def new_id() -> str:
    """A fresh id as text."""
    return str(uuid.uuid4())


def membership_row_id(group: str, transaction: str) -> str:
    """The id the old app gave "this transaction in this group"."""
    return str(uuid.uuid5(uuid.UUID(group), transaction))


def make_old_file(path: Path, rows: dict[str, list[tuple[Any, ...]]] | None = None, *,
                  filters: list[tuple[str, str]] = (), meta: dict[str, str] | None = None,  # type: ignore[assignment]
                  version: int = OLD_VERSION, application_id: int = OLD_APPLICATION_ID,
                  labels: dict[str, str] | None = None) -> Path:
    """Write an old-format project file.

    Parameters
    ----------
    path : Path
        Where to write it (must not exist).
    rows : dict[str, list[tuple]], optional
        The rows of each ledger table, in column order, written as they are (no check).
    filters : list[tuple[str, str]]
        Named filters, in the order to save them.
    meta : dict[str, str], optional
        The ``meta`` table; ``revision``, ``created_at`` and ``saved_at`` are added when missing.
    version, application_id : int
        The header; the defaults are the old format's.

    labels : dict[str, str], optional
        For a file of version 8: the label of each category that has one, by its id.

    Returns
    -------
    Path
        ``path``.
    """
    with closing(sqlite3.connect(path, isolation_level=None)) as connection:
        connection.execute(f"PRAGMA application_id = {application_id}")
        connection.execute(f"PRAGMA user_version = {version}")
        connection.execute("BEGIN")
        for statement in OLD_DDL:
            connection.execute(statement)
        for table, part in (rows or {}).items():
            for row in part:
                connection.execute(f"INSERT INTO {table} VALUES ({', '.join('?' for _ in row)})", row)
        if version == LABEL_VERSION:
            connection.execute(LABEL_DDL)
            for category, label in (labels or {}).items():
                connection.execute("UPDATE categories SET necessity = ? WHERE id = ?", (label, category))
        stamps = {"revision": "3", "created_at": "2026-01-01T00:00:00+00:00", "saved_at": "2026-02-01T00:00:00+00:00"}
        for key, value in {**stamps, **(meta or {})}.items():
            connection.execute("INSERT INTO meta VALUES (?, ?)", (key, value))
        for name, body in filters:
            connection.execute("INSERT INTO saved_filters VALUES (?, ?)", (name, body))
        connection.execute("COMMIT")
    return path


class OldBuilder:
    """Builds the rows of an old file, each add method returning the id of the row it made.

    Every row is written as the old app wrote it; a method takes ``**odd`` overrides of a column by name so a test can
    break exactly one thing.
    """

    def __init__(self) -> None:
        self.rows: dict[str, list[tuple[Any, ...]]] = {table: [] for table in TABLES}

    def person(self, name: str = "Alex", color: str = "#1D9E75", *, id: str | None = None) -> str:
        id = id or new_id()
        self.rows["persons"].append((id, name, color))
        return id

    def account(self, name: str = "Chequing", owner: str | None = None, *, type: str = "checking", institution: str = "",
                last4: str = "", description: str = "", active: int = 1, sign: int | None = None,
                id: str | None = None) -> str:
        id = id or new_id()
        self.rows["accounts"].append((id, name, type, institution, last4, description, active, owner, sign))
        return id

    def category(self, name: str, parent: str | None = None, level: int | None = None, *, description: str = "",
                 id: str | None = None) -> str:
        id = id or new_id()
        if level is None:
            level = 1 if parent is None else 1 + next(r[2] for r in self.rows["categories"] if r[0] == parent)
        self.rows["categories"].append((id, name, level, parent, description))
        return id

    def rule(self, category: str, spec: dict[str, Any] | None = None, *, confidence: float = 100.0, priority: int = 0,
             enabled: int = 1, constraints: Any = (), id: str | None = None) -> str:
        id = id or new_id()
        spec = spec or {"kind": "regex", "pattern": "COFFEE", "field": "any"}
        self.rows["rules"].append((id, category, json.dumps(spec, sort_keys=True), confidence, priority, enabled,
                                   json.dumps(list(constraints), sort_keys=True)))
        return id

    def transaction(self, account: str, date: str = "2026-03-02T00:00:00+00:00", amount: str = "-45.10",
                    description: str = "COFFEE SHOP", merchant: str = "", notes: str = "", transfer: str | None = None,
                    external: str | None = None, *, id: str | None = None) -> str:
        id = id or new_id()
        self.rows["transactions"].append((id, account, date, amount, description, merchant, notes, transfer, external))
        return id

    def categorize(self, transaction: str, target: str, source: str = "manual", confidence: float = 100.0,
                   pattern: str | None = None, rule: str | None = None) -> None:
        self.rows["categorizations"].append((transaction, target, source, confidence, pattern, rule))

    def group(self, name: str = "Condo", color: str | None = None, note: str = "", *, id: str | None = None) -> str:
        id = id or new_id()
        self.rows["groups"].append((id, name, color, note))
        return id

    def member(self, group: str, transaction: str, source: str = "manual") -> str:
        id = membership_row_id(group, transaction)
        self.rows["memberships"].append((id, group, transaction, source))
        return id

    def goal(self, amount: str = "500", category: str | None = None, group: str | None = None,
             per: str | None = "monthly", *, id: str | None = None) -> str:
        id = id or new_id()
        self.rows["goals"].append((id, amount, category, group, per))
        return id

    def write(self, path: Path, **options: Any) -> Path:
        """Write the file (see ``make_old_file``)."""
        return make_old_file(path, self.rows, **options)


# ---- from a current ledger state -------------------------------------------------------------------------------------

def _spec_data(spec: Any) -> dict[str, Any]:
    """A current rule spec in the old JSON shape (written here, not taken from the project code)."""
    name = type(spec).__name__
    if name == "RegexSpec":
        return {"kind": "regex", "pattern": spec.pattern, "field": spec.field.value}
    if name == "KeywordSpec":
        return {"kind": "keyword", "keyword": spec.keyword, "threshold": spec.threshold}
    if name in ("AllOf", "AnyOf"):
        return {"kind": "all_of" if name == "AllOf" else "any_of", "specs": [_spec_data(s) for s in spec.specs]}
    return {"kind": "not", "spec": _spec_data(spec.spec)}


def _limit_data(limit: Any) -> dict[str, Any]:
    """A current rule limit in the old JSON shape."""
    if type(limit).__name__ == "AmountConstraint":
        return {"kind": "amount", "minimum": str(limit.minimum),
                "maximum": None if limit.maximum is None else str(limit.maximum), "direction": limit.direction.value}
    return {"kind": "date", "weekdays": sorted(limit.weekdays), "days_of_month": sorted(limit.days_of_month),
            "start": None if limit.start is None else limit.start.isoformat(),
            "end": None if limit.end is None else limit.end.isoformat()}


def _text(value: Any) -> str | None:
    return None if value is None else str(value)


def rows_from_state(state: Any) -> dict[str, list[tuple[Any, ...]]]:
    """The rows the old app would have written for a current ledger state (a mirror of the old ``tables.py``).

    Parameters
    ----------
    state : LedgerState
        Any current ledger state.

    Returns
    -------
    dict[str, list[tuple]]
        For each old table, its rows in column order, ready for ``make_old_file``.
    """
    rows: dict[str, list[tuple[Any, ...]]] = {table: [] for table in TABLES}
    for p in state.persons.values():
        rows["persons"].append((str(p.id), p.name, p.color))
    for a in state.accounts.values():
        rows["accounts"].append((str(a.id), a.name, a.type.value, a.institution, a.account_number_last4, a.description,
                                 int(a.is_active), _text(a.owner_id),
                                 None if a.sign_convention is None else int(a.sign_convention)))
    for c in state.categories.values():
        rows["categories"].append((str(c.id), c.name, int(state.level_of(c.id)), _text(c.parent_id), c.description))
    for r in state.rules.values():
        rows["rules"].append((str(r.id), str(r.category_id) if r.category_id else str(uuid.uuid4()),
                              json.dumps(_spec_data(r.spec), separators=(",", ":"), sort_keys=True, ensure_ascii=False),
                              r.confidence, r.priority, int(r.enabled),
                              json.dumps([_limit_data(x) for x in r.constraints], separators=(",", ":"), sort_keys=True)))
    for t in state.transactions.values():
        rows["transactions"].append((str(t.id), str(t.account_id), t.date.isoformat(), str(t.amount), t.description,
                                     t.merchant, t.notes, t.transfer_id, t.external_id))
    for txn, z in state.categorizations.items():
        rows["categorizations"].append((str(txn), str(z.target_id), z.source.value, z.confidence, z.matched_pattern,
                                        _text(z.matched_rule_id)))
    for g in state.groups.values():
        rows["groups"].append((str(g.id), g.name, g.color, g.note))
    for m in state.memberships.values():
        rows["memberships"].append((membership_row_id(str(m.group_id), str(m.transaction_id)), str(m.group_id),
                                    str(m.transaction_id), m.source.value))
    for goal in state.category_goals.values():
        rows["goals"].append((str(goal.id), str(goal.amount), str(goal.category_id), None, goal.per.value))
    for group_goal in state.group_goals.values():
        rows["goals"].append((str(group_goal.id), str(group_goal.amount), None, str(group_goal.group_id),
                              None if group_goal.per is None else group_goal.per.value))
    return rows


def utc(day: str) -> str:
    """The text the old app stored for midnight UTC of a day (``2026-03-02``)."""
    return datetime.fromisoformat(day).replace(tzinfo=timezone.utc).isoformat()


def samples_state() -> Any:
    """The committed ``samples/`` imported into a ledger state with the importers of today, then auto-categorized.

    The same steps as ``tests/test_samples.py``: categories, two persons, their accounts, every statement, then the
    categorization engine. Ids are random, so each call makes a different ledger of the same content.

    Returns
    -------
    LedgerState
        The state, with categories, rules, transactions and categorizations.
    """
    import dataclasses

    from budgie.interchange import Import
    from budgie.interchange.formats.csv_format import CsvFormat
    from budgie.interchange.formats.json_format import JsonCategoryFormat
    from budgie.interchange.subjects.categories import CategorySubject
    from budgie.interchange.subjects.transactions import TransactionSubject
    from budgie.ledger.records.account import AccountRecord, AccountType, SignConvention
    from budgie.ledger.records.person import PersonRecord
    from budgie.ledger.state import LedgerState
    from budgie.matching.categorizer import categorize
    from budgie.readers.parsed import ColumnMapping

    samples = Path(__file__).resolve().parents[2] / "samples"
    manifest = json.loads((samples / "manifest.json").read_text(encoding="utf-8"))
    state = LedgerState()
    state = Import(CategorySubject(), JsonCategoryFormat()).prepare(state, samples / manifest["categories"]).verdict()(state)
    people = {p["name"]: PersonRecord(uuid.uuid4(), p["name"], p["color"]) for p in manifest["people"]}
    state = state.with_(*people.values())
    for entry in manifest["accounts"]:
        convention = SignConvention[entry["sign"]] if entry["sign"] else None
        account = AccountRecord(uuid.uuid4(), entry["name"], AccountType[entry["type"]], institution=entry["institution"],
                                owner_id=people[entry["person"]].id, sign_convention=convention)
        state = state.with_(account)
        skip = [word.upper() for word in entry["skip"]]
        csv_format = CsvFormat(ColumnMapping(**entry["columns"]))
        batch = csv_format.read(samples / entry["file"])
        keep = [i for i, row in enumerate(batch.items) if not any(word in row.description.upper() for word in skip)]
        batch = dataclasses.replace(batch, items=tuple(batch.items[i] for i in keep),
                                    origins=tuple(batch.origins[i] for i in keep))
        state = Import(TransactionSubject(account.id), csv_format).prepare_batch(state, batch).verdict()(state)
    return categorize(state)(state)


__all__ = ["OLD_APPLICATION_ID", "OLD_VERSION", "OldBuilder", "make_old_file", "membership_row_id", "new_id",
           "rows_from_state", "samples_state", "utc"]
