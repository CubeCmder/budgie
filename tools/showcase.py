"""Walkthrough of what the immutable ledger can do today.

Run from the project root:

    uv run python tools/showcase.py

Everything goes through the public surface: ``Session``, ``session.ledger`` (nodes and
collections) and the changes that nodes build. Nothing here touches a state's internals.
"""
from __future__ import annotations

import random
import time
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Callable, TypeVar
from uuid import uuid4

from budgie.ledger.records.categorization import Categorization, CategorizationSource
from budgie.ledger.ids import AccountId, TransactionId
from budgie.ledger.graph.node import CreateChange
from budgie.ledger.graph.category_node import CategoryNode
from budgie.ledger.records.account import AccountType
from budgie.ledger.records.transaction import TransactionRecord
from budgie.session.session import Session

T = TypeVar("T")


def section(title: str) -> None:
    """Print a section banner."""
    print(f"\n{'=' * 78}\n{title}\n{'=' * 78}")


def money(amount: Decimal) -> str:
    """Format an amount for column output."""
    return f"{amount:>11,.2f}"


def create(session: Session, change: CreateChange[T]) -> T:
    """Apply a creating change and return the id it generated."""
    session.apply(change)
    return change.new_id


def print_tree(category: CategoryNode, depth: int = 0) -> None:
    """Print a category subtree with direct and rolled-up transaction counts."""
    direct = sum(1 for _ in category.transactions(include_descendants=False))
    rolled = list(category.transactions())
    total = sum((t.amount for t in rolled), Decimal(0))
    label = f"{'  ' * depth}{category.name}"
    print(f"  {label:<26} direct={direct:>3}  subtree={len(rolled):>3}  total={money(total)}")
    for child in category.children:
        print_tree(child, depth + 1)


# ----------------------------------------------------------------------------
# 1. Build a household
# ----------------------------------------------------------------------------


def build_household(session: Session) -> None:
    """Create persons, accounts, a category tree and three months of transactions."""
    section("1. Building a household (every step is one undoable commit)")

    ana = create(session, session.ledger.persons.add("Ana", "#1D9E75"))
    ben = create(session, session.ledger.persons.add("Ben", "#7F77DD"))
    chequing = create(session, session.ledger.accounts.add(
        "Chequing", AccountType.CHECKING, owner=ana, institution="RBC"))
    visa = create(session, session.ledger.accounts.add(
        "Visa", AccountType.CREDIT_CARD, owner=ben, institution="Amex"))
    create(session, session.ledger.accounts.add("Joint savings", AccountType.SAVINGS))  # shared: no owner

    cats = session.ledger.categories
    expense = create(session, cats.add_root("Expense"))
    income = create(session, cats.add_root("Income"))
    food = create(session, session.ledger.categories[expense].add_child("Food"))
    housing = create(session, session.ledger.categories[expense].add_child("Housing"))
    create(session, session.ledger.categories[food].add_child("Groceries"))
    create(session, session.ledger.categories[food].add_child("Eating out"))
    create(session, session.ledger.categories[housing].add_child("Rent"))
    create(session, session.ledger.categories[income].add_child("Salary"))

    rng = random.Random(42)
    rows: list[TransactionRecord] = []

    def add(account: AccountId, when: datetime, amount: str, description: str) -> None:
        rows.append(TransactionRecord(uuid4(), account, when, Decimal(amount), description))

    for month in (1, 2, 3):
        add(chequing, datetime(2025, month, 1), "3200.00", "PAYROLL ACME INC")
        add(chequing, datetime(2025, month, 2), "-1450.00", "LANDLORD E-TRANSFER")
        for week in range(4):
            day = datetime(2025, month, 3 + week * 7)
            add(chequing, day, f"-{rng.randint(40, 140)}.{rng.randint(0, 99):02d}", rng.choice(["LOBLAWS", "METRO", "FARM BOY"]))
            add(visa, day + timedelta(days=1), f"-{rng.randint(12, 60)}.{rng.randint(0, 99):02d}",
                rng.choice(["UBER EATS", "THE KEG", "TIM HORTONS"]))
        add(visa, datetime(2025, month, 20), "-24.99", "MYSTERY CHARGE 4417")  # nothing will match this

    session.apply(lambda s: s.with_(*rows), "Import 3 months of transactions")
    print(f"  {session.ledger}")
    print(f"  history: {len(session._undo)} undoable commits, last = {session.undo_label!r}")


# ----------------------------------------------------------------------------
# 2. Navigate relationships
# ----------------------------------------------------------------------------


def navigate(session: Session) -> None:
    """Walk the graph through nodes instead of ids and Maps."""
    section("2. Navigating the flat state as if it were an object graph")
    ledger = session.ledger

    for person in ledger.persons.values():
        names = ", ".join(a.name for a in person.accounts) or "-"
        print(f"  {person.name:<6} owns: {names}")
    joint = ledger.accounts.by_name("joint savings")
    assert joint is not None
    print(f"  {joint.name!r} owner = {joint.owner}  (shared account)")

    chequing = ledger.accounts.by_name("chequing")
    assert chequing is not None and chequing.owner is not None
    print(f"\n  {chequing.name} ({chequing.type}) belongs to {chequing.owner.name}")
    print(f"    {chequing.count()} transactions, balance {money(chequing.balance())}")
    feb = (datetime(2025, 2, 1), datetime(2025, 2, 28, 23, 59))
    print(f"    February only: {chequing.count(feb)} transactions, balance {money(chequing.balance(feb))}")
    first = next(iter(chequing.transactions()))
    print(f"    first txn: {first.date:%Y-%m-%d} {first.description!r} -> account {first.account.name!r}")

    groceries = ledger.categories.by_path("expense > food > groceries")  # case-insensitive path lookup
    assert groceries is not None
    print(f"\n  by_path -> {groceries.path!r}  level={groceries.level.name}  type={groceries.type.value if groceries.type else None}")
    print(f"    ancestors: {[a.name for a in groceries.ancestors]}   root: {groceries.root.name}")
    print(f"    siblings under Food: {[c.name for c in groceries.parent.children]}")  # type: ignore[union-attr]


# ----------------------------------------------------------------------------
# 3. Categorize, then roll up through the tree
# ----------------------------------------------------------------------------


def categorize(session: Session) -> None:
    """Assign categories at different levels and show subtree rollups."""
    section("3. Categorizing at any level, then rolling totals up the tree")
    ledger = session.ledger
    path_for = {
        "PAYROLL": "Income > Salary", "LANDLORD": "Expense > Housing > Rent",
        "LOBLAWS": "Expense > Food > Groceries", "METRO": "Expense > Food > Groceries",
        "FARM BOY": "Expense > Food > Groceries", "UBER EATS": "Expense > Food > Eating out",
        "THE KEG": "Expense > Food > Eating out",
    }
    plan: dict[TransactionId, Categorization] = {}
    for txn in ledger.transactions.values():
        for keyword, path in path_for.items():
            if keyword in txn.description:
                category = ledger.categories.by_path(path)
                assert category is not None
                plan[txn.id] = Categorization(category.id, CategorizationSource.AUTO_KEYWORD, 85.0, f"keyword {keyword}")
                break
    # A toy keyword pass standing in for the real engine, which is not ported yet.
    session.apply(lambda s: s.with_(*(filing.for_transaction(transaction_id) for transaction_id, filing in plan.items())), "Toy keyword categorizer")

    # One manual assignment, deliberately at CATEGORY level (not subcategory): "Food", no more precise.
    ledger = session.ledger
    tim = next(t for t in ledger.transactions.values() if "TIM HORTONS" in t.description)
    food = ledger.categories.by_path("Expense > Food")
    assert food is not None
    session.apply(tim.categorize(food))
    print(f"  {tim.description!r} -> {session.ledger.transactions[tim.id].category.path!r} "  # type: ignore[union-attr]
          f"({session.ledger.transactions[tim.id].categorization.source.value})")  # type: ignore[union-attr]

    ledger = session.ledger
    uncategorized = list(ledger.transactions.uncategorized())
    print(f"  uncategorized left: {len(uncategorized)} -> {[t.description for t in uncategorized]}\n")
    for root in ledger.categories.roots:
        print_tree(root)


# ----------------------------------------------------------------------------
# 4. Preview, commit, undo, redo
# ----------------------------------------------------------------------------


def preview_and_history(session: Session) -> None:
    """Show dry-run diffs, cancellation, and undo/redo with labels."""
    section("4. Preview before you commit; undo and redo for free")
    ledger = session.ledger

    food = ledger.categories.by_path("Expense > Food")
    assert food is not None
    preview = session.preview(food.delete())
    print(f"  preview: {preview.label}")
    print(f"    diff:  {preview.diff.summary()}")
    print(f"    state untouched while previewing: {len(session.state.categories)} categories, "
          f"{len(session.state.categorizations)} categorizations")
    print("    (discarding the preview cancels it; nothing to roll back)")

    visa = ledger.accounts.by_name("visa")
    assert visa is not None
    visa_preview = session.preview(visa.delete())
    print(f"\n  preview: {visa_preview.label}\n    diff:  {visa_preview.diff.summary()}")

    print("\n  committing the Food delete, then walking history:")
    before = (len(session.state.categories), len(session.state.categorizations))
    session.commit(preview)
    after = (len(session.state.categories), len(session.state.categorizations))
    print(f"    categories/categorizations {before} -> {after}   undo_label = {session.undo_label!r}")
    undone = session.undo()
    assert undone is not None
    print(f"    undo  -> {(len(session.state.categories), len(session.state.categorizations))}   redo_label = {session.redo_label!r}")
    session.redo()
    print(f"    redo  -> {(len(session.state.categories), len(session.state.categorizations))}")
    session.undo()
    print(f"    undo  -> back to {(len(session.state.categories), len(session.state.categorizations))}  (the Food tree is restored)")

    stale = visa_preview
    session.apply(session.ledger.persons.by_name("ana").rename("Ana M."))  # type: ignore[union-attr]
    try:
        session.commit(stale)
    except Exception as error:  # StaleStateError
        print(f"\n  committing a preview computed before another commit is refused:\n    {type(error).__name__}: {error}")


# ----------------------------------------------------------------------------
# 5. Nodes are snapshots; changes are stale-safe
# ----------------------------------------------------------------------------


def stale_nodes(session: Session) -> None:
    """Show that nodes are snapshots and that changes built from them still apply correctly."""
    section("5. Nodes are snapshots, but the changes they build are stale-safe")
    ledger = session.ledger
    txn = next(iter(ledger.transactions.uncategorized()))
    account = txn.account  # rename the account this very transaction belongs to

    session.apply(account.rename(f"{account.name} (renamed)"))
    print(f"  the live ledger calls the account {session.ledger.accounts[account.id].name!r}")
    print(f"  the old node still reads      {txn.account.name!r}  (snapshot; same state object? {txn.state is session.state})")

    session.apply(txn.edit(notes="reviewed"))  # built from the stale node, applied to the current state
    fresh = session.ledger.transactions[txn.id]
    print(f"  edit built from the stale node still applied: notes = {fresh.raw.notes!r}")
    print(f"  re-fetch by id from the new state: {fresh.account.name!r}")


# ----------------------------------------------------------------------------
# 6. Integrity is enforced centrally
# ----------------------------------------------------------------------------


def integrity(session: Session) -> None:
    """Show that invalid references and levels are rejected by the state itself."""
    section("6. Referential integrity (an orphan cannot be represented)")
    state = session.state
    cases: list[tuple[str, Callable[[], object]]] = [
        ("transaction for an unknown account", lambda: state.with_(
            TransactionRecord(uuid4(), uuid4(), datetime.now(), Decimal(1), "x"))),
        ("categorization pointing at a missing category", lambda: state.with_(
            Categorization(uuid4()).for_transaction(next(iter(state.transactions.keys()))))),
        ("a sub-sub-sub category (levels stop at three)", lambda: session.ledger.categories.by_path(
            "Expense > Food > Groceries").add_child("nope")),  # type: ignore[union-attr]
    ]
    for label, attempt in cases:
        try:
            attempt()
            print(f"  NOT REJECTED: {label}")
        except (ValueError, KeyError) as error:
            print(f"  rejected {label}:\n      {type(error).__name__}: {str(error)[:90]}")


# ----------------------------------------------------------------------------
# 7. Scale and the incremental index
# ----------------------------------------------------------------------------


def scale() -> None:
    """Time the common operations at 50,000 transactions."""
    section("7. At scale: 50,000 transactions, incremental index")
    big = Session()
    ids = [create(big, big.ledger.accounts.add(f"Account {i}", AccountType.CHECKING)) for i in range(5)]
    rng = random.Random(1)
    rows = [TransactionRecord(uuid4(), rng.choice(ids), datetime(2020, 1, 1) + timedelta(minutes=i),
                              Decimal("1.00"), f"txn {i}") for i in range(50_000)]
    big.apply(lambda s: s.with_(*rows), "Import 50k")

    def timed(label: str, fn: Callable[[], object]) -> object:
        start = time.perf_counter()
        result = fn()
        print(f"  {label:<52}{(time.perf_counter() - start) * 1000:8.1f} ms")
        return result

    account = big.ledger.accounts[ids[0]]
    timed("first query (builds the index once, no sorting)", lambda: big.state.index)
    timed("balance of one account", account.balance)
    timed("first ordered listing of that account (sorts once)", lambda: next(account.transactions()))
    timed("same listing again (cached for this state)", lambda: next(account.transactions()))
    victim = next(account.transactions())
    timed("edit one txn via Session (index untouched; diff scans)", lambda: big.apply(victim.edit(notes="x")))
    timed("preview deleting an account (cascade + diff)", lambda: big.preview(big.ledger.accounts[ids[1]].delete()))
    timed("undo", big.undo)
    big.state.verify_index()
    print("  incremental index == index rebuilt from scratch: verified")


def main() -> None:
    """Run every section in order."""
    session = Session()
    notifications: list[str] = []
    session.subscribe(lambda state: notifications.append(f"{len(state.transactions)} txns"))

    build_household(session)
    navigate(session)
    categorize(session)
    preview_and_history(session)
    stale_nodes(session)
    integrity(session)
    session.state.verify_index()
    section("Session summary")
    print(f"  {session.ledger}")
    print(f"  subscribers were notified {len(notifications)} times (commits, undos, redos)")
    scale()


if __name__ == "__main__":
    main()
