"""Benchmark of the graph kernel on the test schema (design 13): 20,000 transactions and their categorizations.

Run with ``uv run --no-sync python tools/benchmark_graph.py [count]``. It measures a bulk commit, a
one-record commit on the big graph, a structural diff of that change and a cascade delete, and checks that
the incremental index is exact. It also measures the container (phase 2): writing a new file, opening it
(the figure to compare with ``ProjectFile.open``, 0.240 s in the "Phase 0 baselines" table of
``docs/graph-design.md``), the share of ``open`` that each stage takes, and an incremental save of one edited
record. Compare the commits with ``with_transactions`` of 20k (0.03 s) and building the index (0.03 s). It writes
only to a temporary directory.
"""
from __future__ import annotations

import gc
import statistics
import sys
import tempfile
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
from budgie.graph.container import Container, ContainerSpec, connect  # noqa: E402
from budgie.graph.encoding import codec_of  # noqa: E402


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
    containers(full, edited, count)


def containers(full: Graph, edited: Transaction, count: int) -> None:
    """Measure the container on the big graph: create, open (with its stages), and one incremental save."""
    spec = ContainerSpec(0x42454E43, full.schema, 1)
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "bench.budgie"
        seconds, container = timed(lambda: Container.create(path, spec, full, overwrite=True))
        print(f"container: create (encode, write, rename): {seconds:7.3f} s ({path.stat().st_size // 1024} KiB)")
        seconds, opened = timed(lambda: Container.open(path, spec), repeat=5)
        print(f"container: open (decode, load, all checks):{seconds:7.3f} s, equal records: "
              f"{all(dict(opened[1].all(c)) == dict(full.all(c)) for c in full.schema.types)}")
        with connect(path) as connection:
            seconds, rows = timed(lambda: connection.execute("SELECT type, id, fields FROM nodes").fetchall(), 5)
            print(f"  stage: read the rows:                    {seconds:7.3f} s ({len(rows)} rows)")
        codec = codec_of(spec.schema)
        gc.disable()
        try:
            seconds, (records, _problems) = timed(lambda: codec.decode_rows(rows), 5)
            print(f"  stage: decode the rows:                  {seconds:7.3f} s")
            seconds, _graph = timed(lambda: Graph.load(spec.schema, records), 5)
            print(f"  stage: Graph.load (index and checks):    {seconds:7.3f} s")
            seconds, _again = timed(lambda: Graph.empty(spec.schema).commit(put=records), 3)
            print(f"  for comparison: one ordinary commit:     {seconds:7.3f} s")
        finally:
            gc.enable()
        changed, _delta = full.commit(put=[replace(edited, description="saved edit")])
        seconds, result = timed(lambda: container.save(changed))
        print(f"container: save after one edit:            {seconds * 1000:7.1f} ms ({result.written} row written)")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 20_000)
