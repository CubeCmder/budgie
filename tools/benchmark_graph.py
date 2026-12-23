"""Benchmark of the graph kernel on the test schema (design 13): 20,000 transactions and their categorizations.

Run with ``uv run --no-sync python tools/benchmark_graph.py [count]``. It measures a bulk commit, a
one-record commit on the big graph, a structural diff of that change and a cascade delete, and checks that
the incremental index is exact. It also measures the container (phase 2): writing a new file, opening it
(the figure to compare with ``ProjectFile.open``, 0.240 s in the "Phase 0 baselines" table of
``docs/graph-design.md``), the share of ``open`` that each stage takes, and an incremental save of one edited
record. Compare the commits with ``with_`` of 20k transactions (0.03 s) and building the index (0.03 s). It also
migrates the same graph from an older version through one step that renames a field (``Transaction.memo`` to
``description``) and derives the ids of the 16k categorizations again (their identity was ``(transaction, target)``
and is ``(transaction,)``), as data and as a file in place, with the time of each part. It writes only to a
temporary directory.
"""
from __future__ import annotations

import copy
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
from budgie.graph.datacheck import derived_id, validate_data  # noqa: E402
from budgie.graph.encoding import canonical_json, codec_of  # noqa: E402
from budgie.graph.manifest import build_manifest, manifest_hash, manifest_text  # noqa: E402
from budgie.graph.migrate import (  # noqa: E402
    MigrationPlan, RederiveIds, RenameField, Step, graph_from_data, migrate_data,
)
from budgie.graph.operations import Context, apply_transforms  # noqa: E402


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
    migrations(full)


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


def old_version(full: Graph) -> tuple[MigrationPlan, dict[str, dict[str, dict[str, object]]]]:
    """A plan of one step and the data of ``full`` as the older version held it.

    Version 1 called ``Transaction.description`` ``memo`` and identified a categorization by its transaction and its
    target; version 2 (the current schema) uses ``description`` and the transaction alone.
    """
    schema = full.schema
    new = build_manifest(schema, 2)
    old = copy.deepcopy(build_manifest(schema, 1))
    for entry in old["nodes"]["transaction"]["fields"]:
        if entry["name"] == "description":
            entry["name"] = "memo"
    old["nodes"]["categorization"]["identity"] = ["transaction", "target"]
    codec = codec_of(schema)
    data: dict[str, dict[str, dict[str, object]]] = {}
    for cls in schema.types:
        name = schema.name_of(cls)
        rows = {str(r.id): codec.encode_fields(r, full.index.kind_of) for r in full.all(cls).values()}
        if name == "transaction":
            for fields in rows.values():
                fields["memo"] = fields.pop("description")
        if name == "categorization":
            rows = {derived_id(old, name, fields): fields for fields in rows.values()}
        if rows:
            data[name] = rows
    step = Step(2, (RenameField("transaction", "memo", "description"),
                    RederiveIds("categorization", identity=("transaction",))))
    return MigrationPlan([step], {1: old, 2: new}), data


def migrations(full: Graph) -> None:
    """Measure the migration engine: each part of it, the whole run on data and the whole run on a file."""
    plan, data = old_version(full)
    old, step = plan.snapshot(1), plan.chain(1)[0]
    gc.collect()
    seconds, problems = timed(lambda: validate_data(old, data))
    print(f"migration: P2 on the {sum(map(len, data.values()))} old records:  {seconds:7.3f} s ({len(problems)} problems)")
    work = copy.deepcopy(data)
    manifest = old
    for operation in step.operations:
        after = apply_transforms(manifest, [operation])
        context = Context(work, manifest, after)
        seconds, _ = timed(lambda: operation.apply(context))
        print(f"  operation: {operation.describe():40s}{seconds:7.3f} s")
        manifest = after
    seconds, problems = timed(lambda: validate_data(plan.snapshot(2), work))
    print(f"  P2 on the data after the step:           {seconds:7.3f} s ({len(problems)} problems)")
    seconds, _graph = timed(lambda: graph_from_data(full.schema, work))
    print(f"  P4 load of the result:                   {seconds:7.3f} s")
    spare = copy.deepcopy(data)  # the run changes its input in place when it is not asked to copy
    seconds, result = timed(lambda: migrate_data(plan, spare, 1, schema=full.schema, copy_data=False))
    print(f"migration of the data, all checks:         {seconds:7.3f} s "
          f"({len(result.report.rederived_ids())} ids derived again)")
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "old.budgie"
        # A file of the older version: the current classes cannot build it, so write the empty file of version 1
        # and put the old rows and the old manifest in it.
        Container.create(path, ContainerSpec(0x42454E43, full.schema, 1))
        with connect(path) as connection:
            connection.executemany("INSERT INTO nodes (type, id, fields) VALUES (?, ?, ?)",
                                   [(t, i, canonical_json(f)) for t, rows in data.items() for i, f in rows.items()])
            for key, value in (("manifest", manifest_text(old)), ("manifest_hash", manifest_hash(old))):
                connection.execute("UPDATE graph_meta SET value = ? WHERE key = ?", (value, key))
        seconds, (container, graph) = timed(lambda: Container.open(
            path, ContainerSpec(0x42454E43, full.schema, 2), migrations=plan))
        print(f"migration of a file in place (+ open):     {seconds:7.3f} s ({path.stat().st_size // 1024} KiB)")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 20_000)
