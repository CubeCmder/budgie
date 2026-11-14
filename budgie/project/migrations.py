"""Versions of the project file and how to move from one to the next.

The version lives in SQLite's own ``user_version`` header field. To change the schema:

1. add or change a ``Table`` in ``budgie.project.tables`` (the current schema);
2. raise ``SCHEMA_VERSION`` by one;
3. add ``MIGRATIONS[old_version]``, a function that turns a version ``old_version`` database into
   a version ``old_version + 1`` one using plain SQL.

``ProjectFile.open`` runs the missing steps in order inside one transaction, after copying the file
to a backup, so a failed migration leaves the project as it was.
"""
from __future__ import annotations

import sqlite3
from collections.abc import Callable

from budgie.project.tables import TABLES

#: The version this code writes and reads natively.
SCHEMA_VERSION = 8

#: Stored in the file header to tell a Budgie project from any other SQLite file ("BUDG").
APPLICATION_ID = 0x42554447

Migration = Callable[[sqlite3.Connection], None]



def _v1_to_v2(connection: sqlite3.Connection) -> None:
    """Version 2: an account can carry its own sign convention (NULL = follow the account type)."""
    connection.execute("ALTER TABLE accounts ADD COLUMN sign_convention INTEGER")


def _v2_to_v3(connection: sqlite3.Connection) -> None:
    """Version 3: groups, and the memberships of transactions in them."""
    connection.execute(
        "CREATE TABLE groups (id TEXT PRIMARY KEY, name TEXT NOT NULL, color TEXT, note TEXT NOT NULL, "
        "hide_from_totals INTEGER NOT NULL)")
    connection.execute(
        "CREATE TABLE memberships (id TEXT PRIMARY KEY, group_id TEXT NOT NULL, transaction_id TEXT NOT NULL, "
        "source TEXT NOT NULL)")


def _v3_to_v4(connection: sqlite3.Connection) -> None:
    """Version 4: a rule can carry amount and date limits (a JSON list; none for the rules that exist)."""
    connection.execute("ALTER TABLE rules ADD COLUMN constraints TEXT NOT NULL DEFAULT '[]'")


def _v4_to_v5(connection: sqlite3.Connection) -> None:
    """Version 5: a group no longer hides its transactions from totals (the filter panel chooses the groups)."""
    connection.execute("ALTER TABLE groups DROP COLUMN hide_from_totals")


def _v5_to_v6(connection: sqlite3.Connection) -> None:
    """Version 6: filters the user named, kept beside the ledger (they are not part of it, so not in the undo history)."""
    connection.execute(FILTERS_DDL)


def _v6_to_v7(connection: sqlite3.Connection) -> None:
    """Version 7: goals, the amounts that a category or a group is held to (none for the projects that exist)."""
    connection.execute(
        "CREATE TABLE goals (id TEXT PRIMARY KEY, amount TEXT NOT NULL, category_id TEXT, group_id TEXT, per TEXT)")


def _v7_to_v8(connection: sqlite3.Connection) -> None:
    """Version 8: a category can carry a label, essential or discretionary (NULL = follow the category above)."""
    connection.execute("ALTER TABLE categories ADD COLUMN necessity TEXT")


#: ``MIGRATIONS[n]`` upgrades a version ``n`` database to ``n + 1``.
MIGRATIONS: dict[int, Migration] = {1: _v1_to_v2, 2: _v2_to_v3, 3: _v3_to_v4, 4: _v4_to_v5, 5: _v5_to_v6,
                                    6: _v6_to_v7, 7: _v7_to_v8}

#: Named filters: the name and the filter as text. The project file does not read the text; the interface does.
FILTERS_DDL = "CREATE TABLE saved_filters (name TEXT PRIMARY KEY, body TEXT NOT NULL)"

#: The ``meta`` table holds facts about the file itself, not about the ledger.
META_DDL = "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"


def create_schema(connection: sqlite3.Connection) -> None:
    """Create every table of the current version in an empty database.

    Parameters
    ----------
    connection : sqlite3.Connection
        An open connection to an empty database, inside a transaction.
    """
    connection.execute(META_DDL)
    connection.execute(FILTERS_DDL)
    for table in TABLES:
        connection.execute(table.ddl)


def upgrade(connection: sqlite3.Connection, from_version: int) -> None:
    """Run the migrations from ``from_version`` up to ``SCHEMA_VERSION``.

    Parameters
    ----------
    connection : sqlite3.Connection
        An open connection, inside a transaction the caller can roll back.
    from_version : int
        The version of the database.

    Raises
    ------
    LookupError
        If a step is missing: the file is older than the oldest version this code can upgrade.
    """
    for version in range(from_version, SCHEMA_VERSION):
        migration = MIGRATIONS.get(version)
        if migration is None:
            raise LookupError(f"no migration from version {version} to {version + 1}")
        migration(connection)
