"""A small ledger in an open workspace, and a walker that proves a snapshot holds nothing of the domain."""
from __future__ import annotations

import dataclasses
import tempfile
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest import TestCase
from uuid import UUID

from budgie.app import commands
from budgie.app.settings import MemoryMachineSettings
from budgie.app.workspace import Workspace
from budgie.ledger.ids import Id
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.person import PersonRecord
from budgie.ledger.records.transaction import TransactionRecord

START = datetime(2026, 1, 1, tzinfo=timezone.utc)
COLORS = ("#111111", "#222222", "#333333")


def leaks(value: Any, path: str = "state") -> list[str]:
    """Where a value holds something of Budgie outside ``budgie.viewmodels``, or a ``Decimal`` or a ``UUID`` (an id)."""
    kind = type(value)
    found = []
    if (kind.__module__.startswith("budgie") and not kind.__module__.startswith("budgie.viewmodels")) \
            or isinstance(value, (Decimal, UUID)):
        found.append(f"{path}: {kind.__module__}.{kind.__qualname__}")
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        for field in dataclasses.fields(value):
            found += leaks(getattr(value, field.name), f"{path}.{field.name}")
    elif isinstance(value, (tuple, list, set, frozenset)):
        for index, item in enumerate(value):
            found += leaks(item, f"{path}[{index}]")
    elif isinstance(value, dict):
        for key, item in value.items():
            found += leaks(key, f"{path}.key") + leaks(item, f"{path}[{key!r}]")
    return found


class Ledger(TestCase):
    """Two accounts and ``count`` transactions, on distinct days (newest last), in an open workspace."""

    count = 6

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.workspace = Workspace(MemoryMachineSettings())
        self.workspace.create(Path(folder.name) / "test.budgie")
        self.addCleanup(self.workspace.close)
        self.person = PersonRecord(Id.new(PersonRecord), "Robin", "#1D9E75")
        self.main = AccountRecord(Id.new(AccountRecord), "Main", AccountType.CHECKING, owner_id=self.person.id)
        self.txns = [TransactionRecord(Id.new(TransactionRecord), self.main.id, START + timedelta(days=n),
                                       Decimal(f"-{n + 1}.50"), f"SHOP {n}", "") for n in range(self.count)]
        self.workspace.run(commands.Command("Seed", lambda s: s.with_(self.person, self.main, *self.txns)))

    def make_group(self, name: str, *members: TransactionRecord) -> Id[Any]:
        """Make a group through the commands (as a person would) and return its id."""
        command = commands.create_group_with(name, "#7F77DD", "", [t.id for t in members])
        self.workspace.run(command)
        return command.created[0]
