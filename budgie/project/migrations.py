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
SCHEMA_VERSION = 2

#: Stored in the file header to tell a Budgie project from any other SQLite file ("BUDG").
APPLICATION_ID = 0x42554447

Migration = Callable[[sqlite3.Connection], None]



def _v1_to_v2(connection: sqlite3.Connection) -> None:
    """Version 2: an account can carry its own sign convention (NULL = follow the account type)."""
    connection.execute("ALTER TABLE accounts ADD COLUMN sign_convention INTEGER")


#: ``MIGRATIONS[n]`` upgrades a version ``n`` database to ``n + 1``.
MIGRATIONS: dict[int, Migration] = {1: _v1_to_v2}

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
