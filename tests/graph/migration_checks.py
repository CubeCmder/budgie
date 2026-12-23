"""The contract of T2 as a function: what must hold for any graph that is valid for an old version.

``check_migration`` runs a plan over data twice (the second time with the records in another order) and demands
either a valid current graph or a named refusal, the same result both times, to the byte. A refusal that an
operation declares (``mechanism == "refused"``: a member still in use, two ids that would meet) is allowed; a failure
of P2, P3 or P4, or an operation that raises, means the step is wrong for data that is valid for its version, which is
what the generated tests exist to find.
"""
from __future__ import annotations

import random
from typing import Any

from budgie.graph.datacheck import Data, validate_data
from budgie.graph.encoding import canonical_json
from budgie.graph.migrate import MigrationError, MigrationPlan, migrate_data
from budgie.graph.schema import Schema


def shuffled(data: Data, seed: int = 7) -> Data:
    """The same data with the types and records in another order (a migration must not depend on it)."""
    rng = random.Random(seed)
    out: Data = {}
    for name in rng.sample(sorted(data), len(data)):
        ids = rng.sample(sorted(data[name]), len(data[name]))
        out[name] = {id: data[name][id] for id in ids}
    return out


def outcome(plan: MigrationPlan, schema: Schema, version: int, data: Data) -> tuple[str, str]:
    """``("migrated", text of the result)`` or ``("refused", message)``; any other failure is an ``AssertionError``."""
    try:
        result = migrate_data(plan, data, version, schema=schema)
    except MigrationError as error:
        if error.mechanism == "refused":
            return "refused", str(error)
        raise AssertionError(f"the migration failed in {error.mechanism}, which a valid graph must not meet: "
                             f"{error}") from error
    problems = validate_data(plan.snapshot(plan.latest), result.data)
    assert not problems, f"the result is not valid for the newest snapshot: {[p.render() for p in problems[:3]]}"
    assert result.graph is not None
    return "migrated", canonical_json(result.data)


def check_migration(plan: MigrationPlan, schema: Schema, version: int, data: Data) -> str:
    """Assert the T2 contract for one graph of ``version``; return what happened (``"migrated"`` or ``"refused"``)."""
    assert not validate_data(plan.snapshot(version), data), "the generated data is not valid for its own version"
    first = outcome(plan, schema, version, data)
    second = outcome(plan, schema, version, shuffled(data))
    third = outcome(plan, schema, version, data)
    assert first == second == third, "the same input gave different results"
    return first[0]


def result_of(plan: MigrationPlan, version: int, data: Data, schema: Schema | None = None) -> Any:
    """The migrated data of a graph, for the tests that compare it with an expected file."""
    return migrate_data(plan, data, version, schema=schema).data
