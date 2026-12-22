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
from itertools import repeat
from collections.abc import Mapping, Sequence
from operator import attrgetter
from typing import Any
from uuid import UUID

from immutables import Map

from budgie.graph import _buckets as buckets
from budgie.graph._buckets import Bucket
from budgie.graph._plans import Plans, Slot, key_slot
from budgie.graph.index import Index
from budgie.graph.nodes import Node


def _bucket(ids: Sequence[UUID], small: int = buckets.SMALL) -> Bucket:
    """The bucket for a list of distinct ids, as ``buckets.apply`` would make it from nothing."""
    if len(ids) <= small:
        return frozenset(ids)
    return Map(zip(ids, repeat(None)))


def build_maps(by_type: Mapping[type, Sequence[Node]]) -> tuple[dict[type, Map[UUID, Node]], dict[type, list[UUID]]]:
    """The map of records of each type, and the ids of each type in the order of the records.

    ``Map`` takes pairs straight from ``zip``: building a ``dict`` first would hash every id once more.

    Parameters
    ----------
    by_type : Mapping[type, Sequence[Node]]
        Every record of the graph, grouped by node type. Ids are distinct.

    Returns
    -------
    tuple[dict[type, Map[UUID, Node]], dict[type, list[UUID]]]
        The id-to-record map of each type, and the list of ids of each type (what ``build_index`` takes as
        ``id_lists``, so the ids are read once).
    """
    id_lists: dict[type, list[UUID]] = {cls: [record.id for record in records] for cls, records in by_type.items()}
    return {cls: Map(zip(id_lists[cls], records)) for cls, records in by_type.items()}, id_lists


def build_index(plans: Plans, by_type: Mapping[type, Sequence[Node]],
                id_lists: Mapping[type, list[UUID]] | None = None) -> Index:
    """The index of a complete set of records, built by grouping instead of by changes.

    Parameters
    ----------
    plans : Plans
        The plans of the schema.
    by_type : Mapping[type, Sequence[Node]]
        Every record of the graph, grouped by node type (a type with no records may be missing). Ids are
        distinct across the whole set.
    id_lists : Mapping[type, list[UUID]] | None
        The ids of each type in the order of its records, when ``build_maps`` has read them already.

    Returns
    -------
    Index
        The same index that ``IndexBuilder`` gives for adding these records to an empty graph: every slot of the
        plans is present (empty when it has no value), a bucket holds the ids of one value, and ``ids`` maps
        every id to its type.
    """
    ids: Any = Map().mutate()
    slots: dict[Slot, Map[Any, Bucket]] = {}
    small = buckets.SMALL
    for cls, plan in plans.by_type.items():
        records = by_type.get(cls, ())
        id_list: list[UUID] = id_lists[cls] if id_lists is not None and cls in id_lists else [
            record.id for record in records]
        ids.update(zip(id_list, repeat(cls)))
        for spec in plan.indexed:
            if spec.many:
                table: dict[Any, list[UUID]] = defaultdict(list)
                for record in records:
                    held = getattr(record, spec.name)
                    # A collection indexes each distinct item once; ``None`` stands for an unset collection.
                    for item in (dict.fromkeys(held) if held is not None else (None,)):
                        table[item].append(record.id)
            else:
                table = _group(list(map(attrgetter(spec.name), records)), id_list)
            slots[(cls, spec.name)] = Map(zip(table, [_bucket(found, small) for found in table.values()]))
        for position, key in enumerate(plan.keys):
            of = key.of
            grouped = _group([of(record) for record in records], id_list)
            slots[key_slot(cls, position)] = Map(zip(grouped, [_bucket(found, small) for found in grouped.values()]))
    return Index(ids.finish(), slots)


def _group(values: list[Any], id_list: list[UUID]) -> dict[Any, list[UUID]]:
    """The ids that hold each value: ``values[i]`` is the value of ``id_list[i]``.

    Parameters
    ----------
    values : list[Any]
        One value for each record, hashable.
    id_list : list[UUID]
        The ids of the records, in the same order.

    Returns
    -------
    dict[Any, list[UUID]]
        For each distinct value, the ids that hold it (in the order of the records).
    """
    table: dict[Any, list[UUID]] = {}
    for value, id in zip(values, id_list):
        found = table.get(value)
        if found is None:
            table[value] = [id]
        else:
            found.append(id)
    return table
