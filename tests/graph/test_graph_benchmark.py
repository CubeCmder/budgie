"""The benchmark script of ``tools/`` keeps working, and a one-record commit does not grow with the graph."""
import sys
import time
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from unittest import TestCase

from graph_testmodel import Account, AccountType, Transaction, build_schema

from budgie.graph import Graph

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

import benchmark_graph  # noqa: E402


class TestBenchmarkScript(TestCase):
    def test_it_runs_on_a_small_graph(self):
        benchmark_graph.main(400)


class TestCommitsStayProportional(TestCase):
    def one_edit(self, size):
        schema = build_schema()
        account = Account("A", AccountType.CARD, True, None, None)
        start = datetime(2026, 1, 1, tzinfo=UTC)
        rows = [Transaction(account.id, start, Decimal(i), f"t{i}") for i in range(size)]
        graph, _ = Graph.empty(schema).commit(put=[account, *rows])
        edited = [replace(rows[size // 2], description=f"e{n}") for n in range(200)]
        started = time.perf_counter()
        for record in edited:
            graph.commit(put=[record])
        return (time.perf_counter() - started) / len(edited)

    def test_a_one_record_commit_costs_about_the_same_on_a_big_graph_as_on_a_small_one(self):
        small, big = self.one_edit(500), self.one_edit(20_000)
        # 40 times the records: a linear commit would be 40 times slower; a log-time one a few times at most.
        self.assertLess(big, small * 8 + 0.0005)
