"""Benchmark of the graph kernel on the test schema (design 13): 20,000 transactions and their categorizations.

Run with ``uv run --no-sync python tools/benchmark_graph.py [count]``. It measures a bulk commit, a
one-record commit on the big graph, a structural diff of that change and a cascade delete, and checks that
the incremental index is exact. Compare with the "Phase 0 baselines" table of ``docs/graph-design.md``
(``with_transactions`` of 20k took 0.03 s and building the index 0.03 s). It writes nothing.
"""
from __future__ import annotations

import statistics
import sys
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests" / "graph"))

from graph_testmodel import (  # noqa: E402
    Account, AccountType, Categorization, Category, CategoryKind, Person, Transaction, build_schema,
)

from budgie.graph import Graph, diff, edge  # noqa: E402


def timed[T](function: "callable[[], T]", repeat: int = 1) -> tuple[float, T]:  # type: ignore[valid-type]
    """Median wall-clock seconds of ``repeat`` runs, and the last result."""
    spans: list[float] = []
    result = None
    for _ in range(repeat):
        start = time.perf_counter()
        result = function()
        spans.append(time.perf_counter() - start)
    return statistics.median(spans), result  # type: ignore[return-value]


def build(count: int) -> tuple[Graph, Graph, list[Transaction], list[Category]]:
    """A graph of ``count`` transactions and ``0.8 * count`` categorizations, and the graph before the bulk."""
    schema = build_schema()
    people = [Person(f"P{i}", "#000") for i in range(3)]
    accounts = [Account(f"A{i}", AccountType.CARD, True, None, people[i % 3].id) for i in range(6)]
    kinds = list(CategoryKind)
    roots = [Category(f"C{i}", "", kinds[i % 4]) for i in range(24)]
    subs = [Category(f"S{i}", "", roots[i % 24].id) for i in range(96)]
    categories = roots + subs
    start = datetime(2026, 1, 1, tzinfo=UTC)
    transactions = [
        Transaction(accounts[i % 6].id, start + timedelta(hours=i), Decimal(i % 97), f"shop {i % 500}",
                    f"ext{i}" if i % 3 else None)
        for i in range(count)
    ]
    base, _ = Graph.empty(schema).commit(put=[*people, *accounts, *categories])
    return base, base, transactions, categories


def main(count: int) -> None:
    base, _, transactions, categories = build(count)
    targets = [categories[i % len(categories)].id for i in range(count)]
    filed = [Categorization(t.id, targets[i]) for i, t in enumerate(transactions) if i % 5]
    seconds, (loaded, _delta) = timed(lambda: base.commit(put=transactions))
    print(f"bulk commit of {count} transactions:        {seconds:7.3f} s")
    seconds, (full, _delta) = timed(lambda: loaded.commit(put=filed))
    print(f"bulk commit of {len(filed)} categorizations:  {seconds:7.3f} s")
    seconds, (both, _delta) = timed(lambda: base.commit(put=[*transactions, *filed]))
    print(f"one commit of both:                        {seconds:7.3f} s")
    edited = replace(transactions[count // 2], description="edited")
    seconds, (after, delta) = timed(lambda: full.commit(put=[edited]), repeat=21)
    print(f"one-record commit on the big graph:        {seconds * 1000:7.3f} ms")
    seconds, changes = timed(lambda: diff(full, after), repeat=3)
    print(f"diff of that change:                       {seconds * 1000:7.1f} ms ({len(changes)} record)")
    victim = transactions[count // 3]
    seconds, (_gone, removed) = timed(lambda: full.commit(delete=[victim]), repeat=11)
    print(f"delete one transaction (cascade):          {seconds * 1000:7.3f} ms ({len(removed)} records)")
    account = full.get(Account, transactions[0].account)
    seconds, (_gone, removed) = timed(lambda: full.commit(delete=[account]))
    print(f"delete an account (cascades a sixth):      {seconds:7.3f} s ({len(removed)} records)")
    seconds, found = timed(lambda: full.find(Account, owner=full.get(Account, transactions[0].account).owner, name="a0"))
    print(f"find an account by its unique key:         {seconds * 1000000:7.1f} us ({found is not None})")
    parent = edge(Category, "parent")
    seconds, below = timed(lambda: full.descendants(CategoryKind.EXPENSE, parent), repeat=5)
    print(f"descendants of a kind (the tree):          {seconds * 1000:7.3f} ms ({len(below)} categories)")
    seconds, problems = timed(full.verify_index)
    print(f"verify_index (rebuild and compare):        {seconds:7.3f} s, problems: {list(problems)}")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 20_000)
