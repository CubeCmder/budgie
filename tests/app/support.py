"""A small household in an open workspace, and the checks every command test makes."""
from __future__ import annotations

import tempfile
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from unittest import TestCase

from budgie.app.commands import Command
from budgie.app.settings import MemoryMachineSettings
from budgie.app.workspace import ListenersFailed, Workspace
from budgie.ledger.ids import Id
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord
from budgie.ledger.records.categorization import Categorization, CategorizationSource
from budgie.ledger.records.goals import GoalRecord, GoalUnit
from budgie.ledger.records.groups import GroupRecord, MembershipRecord
from budgie.ledger.records.person import PersonRecord
from budgie.ledger.records.rules import RegexSpec, RuleRecord
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.state import LedgerState
from budgie.project import ProjectFile
from tests.ledger.test_write_methods import made_in_one_commit

WHEN = datetime(2026, 1, 5, tzinfo=timezone.utc)


def txn(account: AccountRecord, description: str, amount: str, day: int = 5) -> TransactionRecord:
    """A transaction of ``account`` on a day of January 2026."""
    return TransactionRecord(Id.new(TransactionRecord), account.id, WHEN.replace(day=day), Decimal(amount), description)


class Household(TestCase):
    """Two people, four accounts, a category tree, four transactions, a rule, two groups and a goal, in an open workspace."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.ana = PersonRecord(Id.new(PersonRecord), "Ana", "#1D9E75")
        self.ben = PersonRecord(Id.new(PersonRecord), "Ben", "#7F77DD")
        self.chequing = AccountRecord(Id.new(AccountRecord), "Chequing", AccountType.CHECKING, owner_id=self.ana.id)
        self.visa = AccountRecord(Id.new(AccountRecord), "Visa", AccountType.CREDIT_CARD, owner_id=self.ana.id)
        self.bens = AccountRecord(Id.new(AccountRecord), "Chequing", AccountType.CHECKING, owner_id=self.ben.id)
        self.joint = AccountRecord(Id.new(AccountRecord), "Joint", AccountType.SAVINGS)
        self.expense = CategoryRecord(Id.new(CategoryRecord), "Expense", CategoryLevel.One)
        self.income = CategoryRecord(Id.new(CategoryRecord), "Income", CategoryLevel.One)
        self.transfer = CategoryRecord(Id.new(CategoryRecord), "Transfer", CategoryLevel.One)
        self.food = CategoryRecord(Id.new(CategoryRecord), "Food", CategoryLevel.Two, self.expense.id)
        self.rent = CategoryRecord(Id.new(CategoryRecord), "Rent", CategoryLevel.Two, self.expense.id)
        self.groceries = CategoryRecord(Id.new(CategoryRecord), "Groceries", CategoryLevel.Three, self.food.id)
        self.salary = CategoryRecord(Id.new(CategoryRecord), "Salary", CategoryLevel.Two, self.income.id)
        self.card = CategoryRecord(Id.new(CategoryRecord), "Card payment", CategoryLevel.Two, self.transfer.id)
        self.t1 = txn(self.chequing, "LOBLAWS 12", "-40.00", 5)
        self.t2 = txn(self.chequing, "METRO", "-25.50", 6)
        self.t3 = txn(self.chequing, "MYSTERY", "-9.99", 7)
        self.t4 = txn(self.bens, "PAYROLL", "1000.00", 8)
        self.rule = RuleRecord(Id.new(RuleRecord), self.food.id, RegexSpec("LOBLAWS"))
        self.trip = GroupRecord(Id.new(GroupRecord), "Trip", "#BA7517")
        self.condo = GroupRecord(Id.new(GroupRecord), "Condo")
        self.goal = GoalRecord(Id.new(GoalRecord), Decimal(300), category_id=self.food.id, per=GoalUnit.MONTH)
        self.seed = LedgerState().with_(
            self.ana, self.ben, self.chequing, self.visa, self.bens, self.joint,
            self.expense, self.income, self.transfer, self.food, self.rent, self.groceries, self.salary, self.card,
            self.t1, self.t2, self.t3, self.t4, self.rule,
            Categorization(self.food.id, CategorizationSource.AUTO_REGEX, 90.0, "LOBLAWS", self.rule.id).for_transaction(self.t1.id),
            Categorization(self.groceries.id).for_transaction(self.t2.id),
            self.trip, self.condo, MembershipRecord(self.trip.id, self.t1.id), self.goal)
        self.path = self.folder / "home.budgie"
        ProjectFile.create(self.path, self.seed)
        self.machine = MemoryMachineSettings()
        self.workspace = Workspace(self.machine)
        self.workspace.open(self.path)
        self.state = self.workspace.state
        assert self.state is not None
        self.addCleanup(self.close_quietly)

    def close_quietly(self) -> None:
        """Close the workspace at the end of a test, whatever the listeners of the test do."""
        try:
            self.workspace.close()
        except ListenersFailed:
            pass

    def run_one(self, command: Command, label: str) -> LedgerState:
        """Run a command and check what every command owes: its label, one history step, one commit, one undo.

        Parameters
        ----------
        command : Command
            The command.
        label : str
            The label it must have, written out in the test (the words of the undo history).

        Returns
        -------
        LedgerState
            The state after.
        """
        before = self.workspace.state
        assert before is not None
        steps = len(self.workspace.history().entries)
        self.assertEqual(label, command.label)
        preview = self.workspace.run(command)
        after = self.workspace.state
        assert after is not None
        self.assertEqual(label, preview.label)
        self.assertEqual(label, self.workspace.undo_label)
        self.assertEqual(steps + 1, len(self.workspace.history().entries))
        self.assertTrue(made_in_one_commit(before, after), "the command was not one commit")
        self.workspace.undo()
        self.assertIs(before, self.workspace.state, "one undo must bring back the very state object")
        self.workspace.redo()
        self.assertIs(after, self.workspace.state)
        return after
