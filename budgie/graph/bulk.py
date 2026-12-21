"""Building a graph from a complete set of records in one pass (the loading path of the container).

``Graph.load`` is a commit of every record into the empty graph, with the same checks, written for speed: a commit
carries a graph forward by changes (one mutation and one pending set per record and per index entry), which a load
of everything does not need. This module builds the per-type maps and the index by grouping; ``Graph.load`` runs
the very same shape resolution (``graph._resolve``: derived ids, id collisions, duplicate puts) and the very same
checks (``_checks``: references, constraints, unique keys, cycles, then the schema's rules) as ``Tx.commit``.
So only the construction of maps and index differs, and the tests prove that: ``verify_index`` rebuilds the index
the slow way and compares, and the same invalid data is fed to both paths and the violations are compared.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Any
from uuid import UUID

from immutables import Map

from budgie.graph import _buckets as buckets
from budgie.graph._buckets import Bucket
from budgie.graph._plans import Plans, Slot, key_slot
from budgie.graph.index import Index
from budgie.graph.nodes import Node


def _bucket(ids: Sequence[UUID]) -> Bucket:
    """The bucket for a list of distinct ids, as ``buckets.apply`` would make it from nothing."""
    if len(ids) <= buckets.SMALL:
        return frozenset(ids)
    return Map(dict.fromkeys(ids))


def build_index(plans: Plans, by_type: Mapping[type, Sequence[Node]]) -> Index:
    """The index of a complete set of records, built by grouping instead of by changes.

    Parameters
    ----------
    plans : Plans
        The plans of the schema.
    by_type : Mapping[type, Sequence[Node]]
        Every record of the graph, grouped by node type (a type with no records may be missing). Ids are
        distinct across the whole set.

    Returns
    -------
    Index
        The same index that ``IndexBuilder`` gives for adding these records to an empty graph: every slot of the
        plans is present (empty when it has no value), a bucket holds the ids of one value, and ``ids`` maps
        every id to its type.
    """
    ids: dict[UUID, type] = {}
    slots: dict[Slot, Map[Any, Bucket]] = {}
    for cls, plan in plans.by_type.items():
        records = by_type.get(cls, ())
        for record in records:
            ids[record.id] = cls
        for spec in plan.indexed:
            table: defaultdict[Any, list[UUID]] = defaultdict(list)
            if spec.many:
                for record in records:
                    held = getattr(record, spec.name)
                    # A collection indexes each distinct item once; ``None`` stands for an unset collection.
                    for item in (dict.fromkeys(held) if held is not None else (None,)):
                        table[item].append(record.id)
            else:
                name = spec.name
                for record in records:
                    table[getattr(record, name)].append(record.id)
            slots[(cls, spec.name)] = Map({value: _bucket(found) for value, found in table.items()})
        for position, key in enumerate(plan.keys):
            grouped: defaultdict[Any, list[UUID]] = defaultdict(list)
            for record in records:
                grouped[key.of(record)].append(record.id)
            slots[key_slot(cls, position)] = Map({value: _bucket(found) for value, found in grouped.items()})
    return Index(Map(ids), slots)
