"""Walkthrough of what the immutable ledger and the application layer can do today.

Run from the project root:

    uv run python tools/showcase.py

Everything goes through the public surface: a ``Workspace`` (the open project, with undo and events), the commands of
``budgie.app`` that build every edit, and the questions of ``budgie.app.queries``. Nothing here touches a state's internals.
The project file is a scratch file that is removed at the end.
"""
from __future__ import annotations

import random
import tempfile
import time
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Callable

from budgie.app import commands, queries
from budgie.app.events import Event, StateChanged
from budgie.app.settings import MemoryMachineSettings
from budgie.app.workspace import Workspace
from budgie.ledger.ids import Id, TransactionId
from budgie.ledger.state import LedgerState
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.categories import CategoryType
from budgie.ledger.records.rules import KeywordSpec, RuleBody
from budgie.ledger.records.transaction import TransactionRecord
from budgie.utils.errors import Refused
from budgie.utils.timeutil import as_utc

#: How many transactions the scale section writes; large enough for the index and the save to matter.
SCALE_TRANSACTIONS = 50_000


def section(title: str) -> None:
    """Print a section banner."""
    print(f"\n{'=' * 78}\n{title}\n{'=' * 78}")


def current(workspace: Workspace) -> LedgerState:
    """The open project's ledger (the showcase always has one open)."""
    state = workspace.state
    assert state is not None
    return state


def build_household(workspace: Workspace) -> None:
    """Create persons, accounts, a category tree and three months of transactions."""
    section("1. Building a household (every command is one undoable commit)")
    ana, ben = commands.add_person("Ana", "#1D9E75"), commands.add_person("Ben", "#7F77DD")
    chequing = commands.add_account("Chequing", AccountType.CHECKING, ana.created[0], "RBC")
    visa = commands.add_account("Visa", AccountType.CREDIT_CARD, ben.created[0], "TD")
    for command in (ana, ben, chequing, visa, commands.add_account("Joint savings", AccountType.SAVINGS)):
        workspace.run(command)
    food = commands.add_category(CategoryType.Expense, "Food")
    salary = commands.add_category(CategoryType.Income, "Salary")
    workspace.run(food)
    workspace.run(salary)
    workspace.run(commands.add_subcategory(food.created[0], "Groceries"))
    workspace.run(commands.add_rule(current(workspace), food.created[0], RuleBody(KeywordSpec("LOBLAWS"))))

    rng = random.Random(7)
    for month in (1, 2, 3):
        workspace.run(commands.add_transaction(chequing.created[0], datetime(2025, month, 1), Decimal("3200.00"), "PAYROLL"))
        for week in range(4):
            day = datetime(2025, month, 3 + 7 * week)
            workspace.run(commands.add_transaction(
                chequing.created[0], day, -Decimal(f"{rng.randint(40, 140)}.{rng.randint(0, 99):02d}"), "LOBLAWS"))
            workspace.run(commands.add_transaction(
                visa.created[0], day, Decimal(f"{rng.randint(12, 60)}.{rng.randint(0, 99):02d}"), "UBER EATS"))
    print(f"  {len(current(workspace).transactions)} transactions in {len(workspace.history().entries)} commits"
          f", last = {workspace.undo_label!r}")


def preview_and_history(workspace: Workspace) -> None:
    """Show dry-run diffs, what a delete takes, and undo/redo with labels."""
    section("2. Preview before you commit; undo and redo for free")
    state = current(workspace)
    food = next(c for c in state.categories.values() if c.name == "Food")
    command = commands.delete_category(state, food.id)
    preview = workspace.preview(command)
    print(f"  preview: {preview.label}\n    diff: {preview.diff.summary()}")
    print(f"    impact: {queries.impact_of(preview.diff)}")
    print(f"    state untouched while previewing: {len(current(workspace).categories)} categories")
    workspace.commit(preview)
    print(f"  committed; undo_label = {workspace.undo_label!r}, categories = {len(current(workspace).categories)}")
    workspace.undo()
    print(f"  undo -> {len(current(workspace).categories)} categories (the Food tree is back), "
          f"redo_label = {workspace.redo_label!r}")
    stale = workspace.preview(commands.rename_category(current(workspace), food.id, "Eating"))
    workspace.run(commands.add_person("Cy", "#BA7517"))
    try:
        workspace.commit(stale)
    except Refused as error:
        print(f"  a preview computed before another commit is refused:\n    {error}")


def integrity(workspace: Workspace) -> None:
    """Show that a command the ledger would break is refused, in words, and changes nothing."""
    section("3. Refusals are typed, and say why")
    state = current(workspace)
    cases: list[tuple[str, Callable[[], object]]] = [
        ("an account name an owner already has", lambda: workspace.run(commands.add_account(
            " CHEQUING", AccountType.CASH, next(p.id for p in state.persons.values() if p.name == "Ana")))),
        ("a transaction for an account that is not there", lambda: workspace.run(commands.add_transaction(
            Id.new(AccountRecord), datetime(2025, 1, 1), Decimal(1), "x"))),
        ("a subcategory below the deepest level", lambda: workspace.run(commands.add_subcategory(
            next(c.id for c in state.categories.values() if c.name == "Groceries"), "Beans"))),
    ]
    for label, attempt in cases:
        try:
            attempt()
            print(f"  NOT REFUSED: {label}")
        except Refused as error:
            print(f"  refused {label}:\n      {[type(v).__name__ for v in error.violations]}: {error}")


def scale(folder: Path) -> None:
    """Time the common operations at ``SCALE_TRANSACTIONS`` transactions."""
    section(f"4. At scale: {SCALE_TRANSACTIONS:,} transactions, incremental index and save")
    big = Workspace(MemoryMachineSettings())
    big.create(folder / "big")
    account = commands.add_account("Account", AccountType.CHECKING)
    big.run(account)
    rows = [TransactionRecord(Id.new(TransactionRecord), account.created[0],
                              as_utc(datetime(2020, 1, 1) + timedelta(minutes=i)), Decimal("1.00"), f"txn {i}")
            for i in range(SCALE_TRANSACTIONS)]
    # A bulk write is a change of its own, not a command of a person (an import does the same through its plan).
    big.run(lambda state: state.with_(*rows))

    def timed(label: str, fn: Callable[[], object]) -> object:
        start = time.perf_counter()
        result = fn()
        print(f"  {label:<52}{(time.perf_counter() - start) * 1000:8.1f} ms")
        return result

    victim: TransactionId = rows[SCALE_TRANSACTIONS // 2].id
    timed("edit one transaction (saved by the workspace)", lambda: big.run(commands.edit_transaction(
        victim, account.created[0], datetime(2021, 1, 1), Decimal("2.00"), "edited", "", "")))
    timed("preview deleting the account (cascade + diff)", lambda: big.preview(commands.delete_account(current(big), account.created[0])))
    timed("undo", big.undo)
    current(big).verify_index()
    print("  incremental index == index rebuilt from scratch: verified")
    big.close()


def main() -> None:
    """Run every section in order."""
    with tempfile.TemporaryDirectory() as directory:
        folder = Path(directory)
        workspace = Workspace(MemoryMachineSettings())
        heard: list[Event] = []
        workspace.subscribe(heard.append)
        workspace.create(folder / "household")
        build_household(workspace)
        preview_and_history(workspace)
        integrity(workspace)
        current(workspace).verify_index()
        section("Workspace summary")
        print(f"  {workspace.name}: {len(current(workspace).transactions)} transactions, saved: {not workspace.is_dirty}")
        print(f"  listeners heard {sum(isinstance(e, StateChanged) for e in heard)} changes of the state")
        workspace.close()
        scale(folder)


if __name__ == "__main__":
    main()
