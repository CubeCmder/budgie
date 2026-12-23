"""Baseline benchmark of the ledger core: persistence, bulk writes, the index, auto-categorize, undo memory.

Run it with ``uv run --no-sync python tools/benchmark_ledger.py``; ``--scaling`` prints instead the table of how one edit
through ``Session`` and its save grow with the size of the ledger (``--sizes 5000,20000`` picks the sizes). It builds a synthetic ledger of about 20,000
transactions from a fixed random seed (a few persons and accounts, a 3-level category tree, rules,
categorizations, two groups with memberships and a few goals), loads the scrambled ``samples/``, times the
operations that the planned rewrite of the ledger core must not make slower, and prints one table.

Nothing outside a temporary directory is written and no real setting is read: ``BUDGIE_SETTINGS_FILE`` is
pointed at a scratch file *before* anything of budgie is imported (see "Test Suite" in ``CLAUDE.md``).

Figures are wall-clock seconds, the median of ``REPEATS`` runs where an operation is cheap and a single run
where it is not (the table says which). They depend on the machine, so compare runs of one machine only.
"""
from __future__ import annotations

import os
import tempfile

# Must happen before any budgie import: anything that reads app settings then reads this scratch file.
_SCRATCH = tempfile.TemporaryDirectory(prefix="budgie-bench-")
os.environ["BUDGIE_SETTINGS_FILE"] = os.path.join(_SCRATCH.name, "settings.ini")

import argparse  # noqa: E402
import dataclasses  # noqa: E402
import json  # noqa: E402
import platform  # noqa: E402
import random  # noqa: E402
import statistics  # noqa: E402
import time  # noqa: E402
import tracemalloc  # noqa: E402
from collections.abc import Callable  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from decimal import Decimal  # noqa: E402
from pathlib import Path  # noqa: E402
from typing import Any  # noqa: E402
from uuid import UUID  # noqa: E402

from budgie.interchange import Import  # noqa: E402
from budgie.interchange.formats.csv_format import CsvFormat  # noqa: E402
from budgie.interchange.formats.json_format import JsonCategoryFormat  # noqa: E402
from budgie.interchange.subjects.categories import CategorySubject  # noqa: E402
from budgie.interchange.subjects.transactions import TransactionSubject  # noqa: E402
from budgie.ledger.ids import Id, TransactionId  # noqa: E402
from budgie.ledger.records.account import AccountRecord, AccountType, SignConvention  # noqa: E402
from budgie.ledger.records.categories import CategoryRecord  # noqa: E402
from budgie.ledger.records.categorization import Categorization, CategorizationSource  # noqa: E402
from budgie.ledger.records.goals import CategoryGoalRecord, GoalUnit, GroupGoalRecord  # noqa: E402
from budgie.ledger.records.groups import GroupRecord, MembershipRecord  # noqa: E402
from budgie.ledger.records.person import PersonRecord  # noqa: E402
from budgie.ledger.records.rules import RegexSpec, RuleRecord  # noqa: E402
from budgie.ledger.records.transaction import TransactionRecord  # noqa: E402
from budgie.ledger.state import LedgerState  # noqa: E402
from budgie.matching.categorizer import categorize  # noqa: E402
from budgie.project.file import ProjectFile  # noqa: E402
from budgie.readers.parsed import ColumnMapping  # noqa: E402
from budgie.session.session import Session  # noqa: E402
from budgie.utils.timeutil import UTC  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "samples"

SEED = 20260101
N_TRANSACTIONS = 20_000
N_PERSONS = 3
ACCOUNTS_PER_PERSON = 2
N_MERCHANTS = 90          # distinct merchants, each filed under one leaf category by a rule
REPEATS = 5               # runs of a cheap operation; the median is reported
UNDO_STEPS = 200
SCALING_SIZES = (5_000, 20_000, 80_000, 320_000)   # transactions, for ``--scaling``
SCALING_EDITS = 25                                  # edits timed at each size; the median is reported

Seconds = float


def _uid[T](rng: random.Random, kind: type[T]) -> Id[T]:
    """A reproducible id of a record kind (``Id.new`` would differ on every run).

    Parameters
    ----------
    rng : random.Random
        The seeded generator.
    kind : type[T]
        The record type the id names.

    Returns
    -------
    Id[T]
        A version 4 UUID built from 128 random bits of ``rng``, that knows its kind.
    """
    return Id(UUID(int=rng.getrandbits(128), version=4), kind)


def build_synthetic(seed: int = SEED, n_transactions: int = N_TRANSACTIONS) -> tuple[LedgerState, dict[TransactionId, Categorization]]:
    """Build the synthetic ledger and, apart, the categorizations to bulk-insert.

    Parameters
    ----------
    seed : int, optional
        Seed of the random generator; one seed always gives the same ledger.
    n_transactions : int, optional
        How many transactions to make.

    Returns
    -------
    tuple[LedgerState, dict[TransactionId, Categorization]]
        The ledger with persons, accounts, categories (4 roots, 6 categories under each, 4 subcategories
        under each of those), rules, groups with memberships, goals and transactions, but no categorization;
        and a categorization for about 80 percent of the transactions, to be inserted as a bulk step.
    """
    rng = random.Random(seed)
    persons = [PersonRecord(_uid(rng, PersonRecord), f"Person {i}", "#1D9E75") for i in range(N_PERSONS)]
    accounts = [
        AccountRecord(_uid(rng, AccountRecord), f"Account {p}-{a}", AccountType.CREDIT_CARD if a else AccountType.CHECKING,
                      owner_id=persons[p].id)
        for p in range(N_PERSONS) for a in range(ACCOUNTS_PER_PERSON)
    ]

    categories: list[CategoryRecord] = []
    leaves: list[CategoryRecord] = []
    mids: list[CategoryRecord] = []   # the level-Two categories (the level is derived, so they are kept as made)
    for kind in ("Income", "Savings", "Expense", "Transfer"):
        root = CategoryRecord(_uid(rng, CategoryRecord), kind)
        categories.append(root)
        for c in range(6):
            mid = CategoryRecord(_uid(rng, CategoryRecord), f"{kind} {c}", root.id)
            categories.append(mid)
            mids.append(mid)
            for s in range(4):
                leaf = CategoryRecord(_uid(rng, CategoryRecord), f"{kind} {c}.{s}", mid.id)
                categories.append(leaf)
                leaves.append(leaf)

    merchants = [f"MERCHANT{m:03d}" for m in range(N_MERCHANTS)]
    merchant_leaf = {name: leaves[i % len(leaves)] for i, name in enumerate(merchants)}
    rules = [RuleRecord(_uid(rng, RuleRecord), merchant_leaf[name].id, RegexSpec(name)) for name in merchants]

    start = datetime(2020, 1, 1, tzinfo=UTC)
    transactions: list[TransactionRecord] = []
    for _ in range(n_transactions):
        name = rng.choice(merchants)
        cents = rng.randint(100, 30000)
        sign = 1 if merchant_leaf[name].name.startswith("Income") else -1
        transactions.append(TransactionRecord(
            _uid(rng, TransactionRecord), rng.choice(accounts).id, start + timedelta(days=rng.randint(0, 2000)),
            Decimal(sign * cents) / 100, f"{name} #{rng.randint(1, 9999)}", merchant=name.title()))

    groups = [GroupRecord(_uid(rng, GroupRecord), "Condo"), GroupRecord(_uid(rng, GroupRecord), "Trip")]
    memberships = [MembershipRecord(groups[i % 2].id, t.id) for i, t in enumerate(transactions[:600])]
    expense_mids = [c for c in mids if c.name.startswith("Expense")]
    goals: list[CategoryGoalRecord | GroupGoalRecord] = [
        *(CategoryGoalRecord(expense_mids[i].id, Decimal(300 + 50 * i), GoalUnit.MONTH) for i in range(3)),
        GroupGoalRecord(groups[0].id, Decimal(5000), None)]

    state = (LedgerState().with_(*persons).with_(*accounts).with_(*categories)
             .with_(*rules).with_(*groups).with_(*transactions)
             .with_(*memberships).with_(*goals))
    categorizations = {
        t.id: Categorization(merchant_leaf[t.merchant.upper()].id, CategorizationSource.AUTO_REGEX, 100.0)
        for t in transactions if rng.random() < 0.8
    }
    return state, categorizations


def filed(categorizations: dict[TransactionId, Categorization]) -> list[Categorization]:
    """The categorizations written for the transactions they are keyed by, ready for ``LedgerState.with_``.

    Parameters
    ----------
    categorizations : dict[TransactionId, Categorization]
        A categorization for each transaction id.

    Returns
    -------
    list[Categorization]
        Each one with its transaction filled in.
    """
    return [filing.for_transaction(transaction_id) for transaction_id, filing in categorizations.items()]


def load_samples() -> LedgerState:
    """Import the scrambled ``samples/`` as ``tests/test_samples.py`` does.

    Returns
    -------
    LedgerState
        The sample categories, two persons, their accounts and every imported transaction (not categorized).
    """
    manifest = json.loads((SAMPLES / "manifest.json").read_text(encoding="utf-8"))
    state = LedgerState()
    state = Import(CategorySubject(), JsonCategoryFormat()).prepare(state, SAMPLES / manifest["categories"]).verdict()(state)
    people = {p["name"]: PersonRecord(Id.new(PersonRecord), p["name"], p["color"]) for p in manifest["people"]}
    state = state.with_(*people.values())
    for entry in manifest["accounts"]:
        convention = SignConvention[entry["sign"]] if entry["sign"] else None
        account = AccountRecord(Id.new(AccountRecord), entry["name"], AccountType[entry["type"]], institution=entry["institution"],
                                owner_id=people[entry["person"]].id, sign_convention=convention)
        state = state.with_(account)
        skip = [s.upper() for s in entry["skip"]]
        csv_format = CsvFormat(ColumnMapping(**entry["columns"]))
        batch = csv_format.read(SAMPLES / entry["file"])
        keep = [i for i, row in enumerate(batch.items) if not any(s in row.description.upper() for s in skip)]
        batch = dataclasses.replace(batch, items=tuple(batch.items[i] for i in keep),
                                    origins=tuple(batch.origins[i] for i in keep))
        plan = Import(TransactionSubject(account.id), csv_format).prepare_batch(state, batch)
        state = plan.verdict()(state)
    return state


def timed(operation: Callable[[], Any]) -> tuple[Seconds, Any]:
    """Run ``operation`` once and time it.

    Parameters
    ----------
    operation : Callable[[], Any]
        The work to time.

    Returns
    -------
    tuple[float, Any]
        Elapsed wall-clock seconds and whatever ``operation`` returned.
    """
    began = time.perf_counter()
    result = operation()
    return time.perf_counter() - began, result


def median_of(operation: Callable[[], Any], repeats: int = REPEATS) -> Seconds:
    """Median wall-clock time of several runs of ``operation``.

    Parameters
    ----------
    operation : Callable[[], Any]
        The work to time; it must be repeatable (each run starts from the same inputs).
    repeats : int, optional
        Number of runs.

    Returns
    -------
    float
        Median seconds.
    """
    return statistics.median(timed(operation)[0] for _ in range(repeats))


def _writer(record: TransactionRecord) -> Callable[[LedgerState], LedgerState]:
    """A change that writes one transaction.

    Parameters
    ----------
    record : TransactionRecord
        The record to upsert.

    Returns
    -------
    Callable[[LedgerState], LedgerState]
        A pure change for ``Session.apply``.
    """
    def change(state: LedgerState) -> LedgerState:
        return state.with_(record)
    return change


def undo_memory(state: LedgerState, steps: int = UNDO_STEPS) -> tuple[int, int]:
    """Memory retained by ``steps`` small edits kept in a ``Session``'s undo history.

    Parameters
    ----------
    state : LedgerState
        The ledger to start from; its index is built first so edits maintain it, as in the app.
    steps : int, optional
        Number of committed edits (each rewrites the notes of one transaction).

    Returns
    -------
    tuple[int, int]
        Bytes retained by the history in all, and per step, measured with ``tracemalloc`` as the growth of
        the traced memory across the edits (the state and its index existed before and are not counted;
        the old versions that the history keeps alive are).
    """
    _ = state.index
    session = Session(state, max_history=steps)
    ids = sorted(state.transactions.keys())[:steps]
    tracemalloc.start()
    try:
        before = tracemalloc.get_traced_memory()[0]
        for n, txn_id in enumerate(ids):
            record = session.state.transactions[txn_id]
            edited = dataclasses.replace(record, notes=f"edit {n}")
            session.apply(_writer(edited), label=f"Edit {n}")
        retained = tracemalloc.get_traced_memory()[0] - before
    finally:
        tracemalloc.stop()
    return retained, retained // max(len(ids), 1)


def scaling(sizes: tuple[int, ...] = SCALING_SIZES) -> None:
    """Print how one edit through ``Session`` and its save grow with the size of the ledger.

    For each size a synthetic ledger (80 percent categorized) is made, written to a project file and opened. Then
    ``SCALING_EDITS`` single-transaction edits are made through a ``Session``, each followed by the project's save, and
    the median time of each part is taken. Undo and the save after it are timed the same way.

    Parameters
    ----------
    sizes : tuple[int, ...]
        Numbers of transactions to try, smallest first.
    """
    columns: dict[int, dict[str, Seconds]] = {}
    for size in sizes:
        state, categorizations = build_synthetic(n_transactions=size)
        full = state.with_(*filed(categorizations))
        with tempfile.TemporaryDirectory(prefix="budgie-bench-scale-") as folder:
            path = Path(folder) / "scale.budgie"
            ProjectFile.create(path, full)
            project, loaded = ProjectFile.open(path)
            session = Session(loaded)
            ids = sorted(loaded.transactions.keys())[:SCALING_EDITS * 2]
            apply_times: list[float] = []
            save_times: list[float] = []
            undo_times: list[float] = []
            undo_save_times: list[float] = []
            for n, txn_id in enumerate(ids[:SCALING_EDITS]):
                record = session.state.transactions[txn_id]
                edited = dataclasses.replace(record, notes=f"edit {n}")
                took, _ = timed(lambda: session.apply(_writer(edited), label=f"Edit {n}"))
                apply_times.append(took)
                took, _ = timed(lambda: project.save(session.state))
                save_times.append(took)
            for _ in range(SCALING_EDITS):
                took, _ = timed(session.undo)
                undo_times.append(took)
                took, _ = timed(lambda: project.save(session.state))
                undo_save_times.append(took)
        columns[size] = {
            "One edit through Session": statistics.median(apply_times),
            "Its save": statistics.median(save_times),
            "One undo": statistics.median(undo_times),
            "The save after it": statistics.median(undo_save_times),
        }
        del state, categorizations, full, loaded, session, project
    names = list(next(iter(columns.values())))
    print(f"Budgie scaling, seed {SEED}, {platform.system()} {platform.machine()}, Python {platform.python_version()}; "
          f"median of {SCALING_EDITS}, milliseconds")
    print("| Operation | " + " | ".join(f"{size:,}" for size in columns) + " |")
    print("|---|" + "---|" * len(columns))
    for name in names:
        print(f"| {name} | " + " | ".join(f"{columns[size][name] * 1000:.3f}" for size in columns) + " |")


def main() -> None:
    """Run every measurement and print the table."""
    rows: list[tuple[str, str, str]] = []  # (operation, seconds or size, note)

    def add(name: str, value: str, note: str = "") -> None:
        rows.append((name, value, note))

    def sec(value: Seconds) -> str:
        return f"{value:.3f} s"

    build_time, (state, categorizations) = timed(build_synthetic)
    add("build synthetic ledger (not a benchmark)", sec(build_time),
        f"{len(state.transactions)} txns, {len(state.accounts)} accounts, {len(state.categories)} categories, "
        f"{len(state.rules)} rules, {len(state.memberships)} memberships, {len(state.category_goals) + len(state.group_goals)} goals")

    samples_time, samples = timed(load_samples)
    add("import the scrambled samples", sec(samples_time), f"{len(samples.transactions)} txns, {len(samples.accounts)} accounts")

    with tempfile.TemporaryDirectory(prefix="budgie-bench-files-") as folder:
        full = state.with_(*filed(categorizations))
        directory = Path(folder)

        counter = iter(range(10_000))
        add("save new project (ProjectFile.create)",
            sec(median_of(lambda: ProjectFile.create(directory / f"c{next(counter)}.budgie", full))),
            f"median of {REPEATS}; {len(full.transactions)} txns, {len(full.categorizations)} categorizations")

        path = directory / "main.budgie"
        ProjectFile.create(path, full)
        add("load project (ProjectFile.open)", sec(median_of(lambda: ProjectFile.open(path))), f"median of {REPEATS}")

        project, loaded = ProjectFile.open(path)
        edits = iter(sorted(loaded.transactions.keys()))
        current = [loaded]

        def edit_and_save() -> None:
            record = current[0].transactions[next(edits)]
            current[0] = current[0].with_(dataclasses.replace(record, notes="edited"))
            project.save(current[0])

        add("incremental save after a one-transaction edit", sec(median_of(edit_and_save)), f"median of {REPEATS}")

        sample_path = directory / "samples.budgie"
        sample_save, _ = timed(lambda: ProjectFile.create(sample_path, samples))
        sample_load, _ = timed(lambda: ProjectFile.open(sample_path))
        add("samples: save, then load", f"{sample_save:.3f} s, {sample_load:.3f} s", "one run each")

    empty = LedgerState().with_(*state.persons.values()).with_(*state.accounts.values())
    transactions = list(state.transactions.values())
    add("bulk insert of the transactions (with_)",
        sec(median_of(lambda: empty.with_(*transactions))), f"median of {REPEATS}; into a ledger with accounts only")

    with_txns = empty.with_(*state.categories.values()).with_(*transactions)
    add("bulk insert of the categorizations (with_)",
        sec(median_of(lambda: with_txns.with_(*filed(categorizations)))),
        f"median of {REPEATS}; {len(categorizations)} categorizations, index not yet built")

    def fresh_index() -> None:
        # The kernel keeps the reverse index with the records, so it is built with them: this times a whole state
        # (records, index and checks) made from its records in one pass (the old row timed the lazy index alone).
        LedgerState.load(records_for_index)

    full_state_for_index = state.with_(*filed(categorizations))
    records_for_index = [record for store in (
        full_state_for_index.persons, full_state_for_index.accounts, full_state_for_index.transactions,
        full_state_for_index.categories, full_state_for_index.categorizations, full_state_for_index.rules,
        full_state_for_index.groups, full_state_for_index.memberships, full_state_for_index.category_goals,
        full_state_for_index.group_goals)
        for record in store.values()]
    add("build a state and its index from records (LedgerState.load)", sec(median_of(fresh_index)),
        f"median of {REPEATS}")

    def run_categorize() -> int:
        run = categorize(state)
        return len(run.decisions)

    run_time, decided = timed(run_categorize)
    add("auto-categorize, decide only (categorize)", sec(run_time), f"one run; {decided} decisions, {len(state.rules)} rules")
    apply_time, _ = timed(lambda: categorize(state)(state))
    add("auto-categorize, decide and apply", sec(apply_time), "one run")

    retained, per_step = undo_memory(state.with_(*filed(categorizations)))
    add(f"memory retained by {UNDO_STEPS} undo steps", f"{retained / 1024:.0f} KiB", f"{per_step / 1024:.2f} KiB per step (tracemalloc)")

    machine = f"{platform.system()} {platform.machine()}, Python {platform.python_version()}"
    width = max(len(name) for name, _, _ in rows)
    value_width = max(len(value) for _, value, _ in rows)
    print(f"Budgie ledger benchmark, seed {SEED}, {machine}")
    print("-" * (width + value_width + 6))
    for name, value, note in rows:
        print(f"{name.ljust(width)}  {value.rjust(value_width)}  {note}")


if __name__ == "__main__":
    arguments = argparse.ArgumentParser(description=__doc__.split("\n")[0] if __doc__ else None)
    arguments.add_argument("--scaling", action="store_true", help="time one edit and its save at several ledger sizes")
    arguments.add_argument("--sizes", default="", help="comma-separated numbers of transactions for --scaling")
    chosen = arguments.parse_args()
    if chosen.scaling:
        scaling(tuple(int(each) for each in chosen.sizes.split(",")) if chosen.sizes else SCALING_SIZES)
    else:
        main()
    _SCRATCH.cleanup()
