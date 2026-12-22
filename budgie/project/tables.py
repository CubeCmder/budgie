"""The tables of a project file, one per store of the ledger, declared in one place.

A ``Table`` says how a record becomes a row and back. ``TABLES`` lists them in the order a project
loads (a store is loaded after the stores its records point at). Adding a store to the ledger means
adding one ``Table`` here, a migration that creates it, and nothing in the save or load code.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Optional
from uuid import UUID

from budgie.ledger.records.categorization import Categorization, CategorizationSource
from budgie.project import specs
from budgie.ledger.records.account import AccountRecord, AccountType, SignConvention
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord
from budgie.ledger.records.goals import GoalRecord, GoalUnit
from budgie.ledger.records.groups import GroupRecord, MembershipRecord, MembershipSource, membership_id
from budgie.ledger.records.person import PersonRecord
from budgie.ledger.records.rules import RuleRecord
from budgie.ledger.records.transaction import TransactionRecord

Row = tuple[Any, ...]


@dataclass(frozen=True)
class Table:
    """How one store of the ledger is kept in the project file.

    Attributes
    ----------
    name : str
        The SQL table.
    store : str
        The ``LedgerState`` attribute (and ``StateDiff`` attribute) it holds.
    columns : tuple[str, ...]
        Column names in row order; the first is the primary key.
    ddl : str
        ``CREATE TABLE`` statement of the current schema version.
    encode : callable
        ``(key, record) -> row``.
    decode : callable
        ``row -> (key, record)``; raises ``ValueError`` for a row that cannot be a record.
    """

    name: str
    store: str
    columns: tuple[str, ...]
    ddl: str
    encode: Callable[[Any, Any], Row]
    decode: Callable[[Row], tuple[Any, Any]]

    @property
    def key(self) -> str:
        """The primary key column."""
        return self.columns[0]

    @property
    def upsert(self) -> str:
        """SQL that inserts a row or replaces the row with the same key."""
        marks = ", ".join("?" for _ in self.columns)
        return f"INSERT OR REPLACE INTO {self.name} ({', '.join(self.columns)}) VALUES ({marks})"

    @property
    def delete(self) -> str:
        """SQL that deletes the row with a given key."""
        return f"DELETE FROM {self.name} WHERE {self.key} = ?"

    @property
    def select(self) -> str:
        """SQL that reads every row, with the columns in order."""
        return f"SELECT {', '.join(self.columns)} FROM {self.name}"


def _optional(value: Optional[UUID]) -> Optional[str]:
    """A UUID as text, keeping ``None``."""
    return None if value is None else str(value)


def _uuid(value: Optional[str]) -> Optional[UUID]:
    """Text as a UUID, keeping ``None``."""
    return None if value is None else UUID(value)


def _person(key: Any, p: PersonRecord) -> Row:
    return (str(p.id), p.name, p.color)


def _person_back(r: Row) -> tuple[Any, Any]:
    record = PersonRecord(UUID(r[0]), r[1], r[2])
    return record.id, record


def _account(key: Any, a: AccountRecord) -> Row:
    return (str(a.id), a.name, a.type.value, a.institution, a.account_number_last4, a.description,
            int(a.is_active), _optional(a.owner_id),
            None if a.sign_convention is None else int(a.sign_convention))


def _account_back(r: Row) -> tuple[Any, Any]:
    record = AccountRecord(UUID(r[0]), r[1], AccountType(r[2]), r[3], r[4], r[5], bool(r[6]), _uuid(r[7]),
                           None if r[8] is None else SignConvention(r[8]))
    return record.id, record


def _category(key: Any, c: CategoryRecord) -> Row:
    return (str(c.id), c.name, int(c.level), _optional(c.parent_id), c.description)


def _category_back(r: Row) -> tuple[Any, Any]:
    record = CategoryRecord(UUID(r[0]), r[1], CategoryLevel(r[2]), _uuid(r[3]), r[4])
    return record.id, record


#: SHIM, deleted by step 2 of phase 3 (the file moves to the kernel container). A rule whose category was deleted is
#: detached (``category_id`` is ``None``), but this format's column is ``NOT NULL``, so it keeps the nil id there, which
#: no category has, and reading turns it back into ``None``.
_DETACHED = str(UUID(int=0))


def _rule(key: Any, rule: RuleRecord) -> Row:
    return (str(rule.id), _DETACHED if rule.category_id is None else str(rule.category_id), specs.dumps(rule.spec), rule.confidence, rule.priority, int(rule.enabled),
            specs.dumps_constraints(rule.constraints))


def _rule_back(r: Row) -> tuple[Any, Any]:
    record = RuleRecord(UUID(r[0]), None if r[1] == _DETACHED else UUID(r[1]), specs.loads(r[2]), float(r[3]), int(r[4]), bool(r[5]),
                        specs.loads_constraints(r[6]))
    return record.id, record


def _transaction(key: Any, t: TransactionRecord) -> Row:
    # ISO 8601 with the UTC offset: sorts as text, and carries its zone.
    return (str(t.id), str(t.account_id), t.date.isoformat(), str(t.amount), t.description, t.merchant, t.notes,
            t.transfer_id, t.external_id)


def _transaction_back(r: Row) -> tuple[Any, Any]:
    record = TransactionRecord(UUID(r[0]), UUID(r[1]), datetime.fromisoformat(r[2]), Decimal(r[3]), r[4], r[5], r[6], r[7], r[8])
    return record.id, record


def _categorization(key: Any, z: Categorization) -> Row:
    return (str(key), str(z.target_id), z.source.value, z.confidence, z.matched_pattern, _optional(z.matched_rule_id))


def _categorization_back(r: Row) -> tuple[Any, Any]:
    record = Categorization(UUID(r[1]), CategorizationSource(r[2]), float(r[3]), r[4], _uuid(r[5]), UUID(r[0]))
    return UUID(r[0]), record


def _group(key: Any, g: GroupRecord) -> Row:
    return (str(g.id), g.name, g.color, g.note)


def _group_back(r: Row) -> tuple[Any, Any]:
    record = GroupRecord(UUID(r[0]), r[1], r[2], r[3])
    return record.id, record


def _membership(key: Any, m: MembershipRecord) -> Row:
    return (str(m.id), str(m.group_id), str(m.transaction_id), m.source.value)


def _membership_back(r: Row) -> tuple[Any, Any]:
    record = MembershipRecord(UUID(r[1]), UUID(r[2]), MembershipSource(r[3]))
    if str(record.id) != r[0]:
        raise ValueError("a membership row whose id is not the one of its group and transaction")
    return record.id, record


def _goal(key: Any, g: GoalRecord) -> Row:
    return (str(g.id), str(g.amount), _optional(g.category_id), _optional(g.group_id),
            None if g.per is None else g.per.value)


def _goal_back(r: Row) -> tuple[Any, Any]:
    record = GoalRecord(UUID(r[0]), Decimal(r[1]), _uuid(r[2]), _uuid(r[3]), None if r[4] is None else GoalUnit(r[4]))
    return record.id, record


#: Every table, in the order a project is loaded. Rules come before categorizations, which may cite them.
#: Goals come last: they point at categories and groups.
TABLES: tuple[Table, ...] = (
    Table("persons", "persons", ("id", "name", "color"),
          "CREATE TABLE persons (id TEXT PRIMARY KEY, name TEXT NOT NULL, color TEXT NOT NULL)",
          _person, _person_back),
    Table("accounts", "accounts",
          ("id", "name", "type", "institution", "account_number_last4", "description", "is_active", "owner_id",
           "sign_convention"),
          "CREATE TABLE accounts (id TEXT PRIMARY KEY, name TEXT NOT NULL, type TEXT NOT NULL, institution TEXT NOT NULL, "
          "account_number_last4 TEXT NOT NULL, description TEXT NOT NULL, is_active INTEGER NOT NULL, owner_id TEXT, "
          "sign_convention INTEGER)",
          _account, _account_back),
    Table("categories", "categories", ("id", "name", "level", "parent_id", "description"),
          "CREATE TABLE categories (id TEXT PRIMARY KEY, name TEXT NOT NULL, level INTEGER NOT NULL, parent_id TEXT, "
          "description TEXT NOT NULL)",
          _category, _category_back),
    Table("rules", "rules", ("id", "category_id", "spec", "confidence", "priority", "enabled", "constraints"),
          "CREATE TABLE rules (id TEXT PRIMARY KEY, category_id TEXT NOT NULL, spec TEXT NOT NULL, confidence REAL NOT NULL, "
          "priority INTEGER NOT NULL, enabled INTEGER NOT NULL, constraints TEXT NOT NULL DEFAULT '[]')",
          _rule, _rule_back),
    Table("transactions", "transactions",
          ("id", "account_id", "date", "amount", "description", "merchant", "notes", "transfer_id", "external_id"),
          "CREATE TABLE transactions (id TEXT PRIMARY KEY, account_id TEXT NOT NULL, date TEXT NOT NULL, amount TEXT NOT NULL, "
          "description TEXT NOT NULL, merchant TEXT NOT NULL, notes TEXT NOT NULL, transfer_id TEXT, external_id TEXT)",
          _transaction, _transaction_back),
    Table("categorizations", "categorizations",
          ("transaction_id", "target_id", "source", "confidence", "matched_pattern", "matched_rule_id"),
          "CREATE TABLE categorizations (transaction_id TEXT PRIMARY KEY, target_id TEXT NOT NULL, source TEXT NOT NULL, "
          "confidence REAL NOT NULL, matched_pattern TEXT, matched_rule_id TEXT)",
          _categorization, _categorization_back),
    Table("groups", "groups", ("id", "name", "color", "note"),
          "CREATE TABLE groups (id TEXT PRIMARY KEY, name TEXT NOT NULL, color TEXT, note TEXT NOT NULL)",
          _group, _group_back),
    Table("memberships", "memberships", ("id", "group_id", "transaction_id", "source"),
          "CREATE TABLE memberships (id TEXT PRIMARY KEY, group_id TEXT NOT NULL, transaction_id TEXT NOT NULL, "
          "source TEXT NOT NULL)",
          _membership, _membership_back),
    # The amount is text, like a transaction's: a Decimal that no float has touched.
    Table("goals", "goals", ("id", "amount", "category_id", "group_id", "per"),
          "CREATE TABLE goals (id TEXT PRIMARY KEY, amount TEXT NOT NULL, category_id TEXT, group_id TEXT, per TEXT)",
          _goal, _goal_back),
)
