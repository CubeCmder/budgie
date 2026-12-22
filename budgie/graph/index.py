"""The eager, persistent index of a graph (design 3.7).

An ``Index`` is immutable, like the graph that holds it. It keeps, for every node type:

* a **value index** for each indexed field (every reference, every unique-key field, every field named in
  ``Schema(indexes=...)``): ``value -> bucket of ids``. The value is the field's value as stored: an id, an enum
  member, a string, ``None``. Each item of a collection field is indexed on its own.
* a **key index** for each unique key: ``normalized key tuple -> bucket of ids``.
* the **all-ids index** ``id -> node type``, which refuses one UUID in two types and resolves a union reference.

Every index is an ``immutables.Map``, and a commit copies only the paths it changes (structural sharing), so a
commit costs O(changes * log n) and every older graph keeps its own index. ``IndexBuilder`` carries an index
forward by the changes of one commit.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from itertools import repeat
from operator import attrgetter
from typing import Any
from uuid import UUID

from immutables import Map

from budgie.graph import _buckets as buckets
from budgie.graph._buckets import Bucket
from budgie.graph._plans import Plans, Slot, TypePlan, field_values, key_slot
from budgie.graph.nodes import Node


class Index:
    """The index of one graph version. Build it with ``Index.empty`` and ``IndexBuilder``.

    Parameters
    ----------
    ids : Map[UUID, type]
        Every id of the graph and the node type it belongs to.
    slots : Mapping[Slot, Map[Any, Bucket]]
        One map for each indexed field and unique key. The mapping itself is never changed after
        construction.
    """

    __slots__ = ("ids", "slots")

    def __init__(self, ids: Map[UUID, type], slots: Mapping[Slot, Map[Any, Bucket]]) -> None:
        self.ids = ids
        self.slots = slots

    @classmethod
    def empty(cls, plans: Plans) -> Index:
        """The index of an empty graph: an empty map for every slot of the plans."""
        return cls(Map(), {slot: Map() for slot in plans.slots})

    def kind_of(self, id: UUID) -> type | None:
        """The node type an id belongs to, or ``None`` when no record has it."""
        return self.ids.get(id)

    def lookup(self, node_type: type, field: str, value: Any) -> Bucket:
        """The ids of the records of a type that hold ``value`` in an indexed field.

        Parameters
        ----------
        node_type : type
            The node type.
        field : str
            An indexed field (see ``Schema.indexed_fields``).
        value : Any
            The value, ``None`` included; for a collection field, one item.

        Returns
        -------
        Bucket
            A read-only set of ids; empty when none matches. Do not rely on its iteration order.

        Raises
        ------
        KeyError
            When the field is not indexed.
        """
        try:
            slot = self.slots[(node_type, field)]
        except KeyError:
            raise KeyError(f"{node_type.__qualname__}.{field} is not indexed") from None
        return slot.get(value, buckets.EMPTY)

    def lookup_key(self, node_type: type, position: int, key: tuple[Any, ...]) -> Bucket:
        """The ids of the records whose normalized unique key (the ``position``-th of the type) is ``key``."""
        return self.slots[key_slot(node_type, position)].get(key, buckets.EMPTY)

    def snapshot(self) -> dict[Slot, dict[Any, frozenset[UUID]]]:
        """The whole index as plain dicts and frozensets, for comparing two indexes in a test."""
        return {
            slot: {value: buckets.ids_of(bucket) for value, bucket in table.items()}
            for slot, table in self.slots.items()
        }


class IndexBuilder:
    """Carries an ``Index`` forward by the record changes of one commit.

    Changes are gathered per bucket and applied once in ``finish``, so a bulk load into one bucket costs one
    pass and not one copy per record. The builder is single use and not thread safe.

    Parameters
    ----------
    base : Index
        The index to start from. It is never changed.
    plans : Plans
        The plans of the schema.
    """

    def __init__(self, base: Index, plans: Plans) -> None:
        self._base = base
        self._plans = plans
        self._ids: Any = None  # a MapMutation of the all-ids index, opened on first change
        # slot -> value -> (ids to add, ids to remove). An id added then removed (or removed then added) in
        # one commit cancels, so the two sets never hold the same id.
        self._pending: dict[Slot, dict[Any, tuple[set[UUID], set[UUID]]]] = {}
        # slot -> tables of value -> new ids, from ``add_many``; applied before the pending changes in ``finish``.
        self._grouped: dict[Slot, list[dict[Any, list[UUID]]]] = {}

    def replace(self, old: Node | None, new: Node | None) -> None:
        """Record that a record changed: ``None`` for ``old`` is an add, ``None`` for ``new`` a removal.

        Only the values that differ are touched, so a one-field edit costs one removal and one add.

        Parameters
        ----------
        old : Node | None
            The record as the index knows it now.
        new : Node | None
            The record to hold from now on (the same id and type as ``old``).
        """
        if old is None and new is None:
            return
        subject = old if new is None else new
        assert subject is not None
        plan = self._plans.by_type[type(subject)]
        if self._ids is None:
            self._ids = self._base.ids.mutate()
        if old is None:
            self._ids[subject.id] = type(subject)
        elif new is None:
            del self._ids[old.id]
        self._fields(plan, old, new)
        self._keys(plan, old, new)

    def add_many(self, node_type: type, records: Sequence[Node]) -> None:
        """Record that many **new** records of one type were added: the same index as one ``replace`` each, grouped.

        Grouping by value costs one dictionary step for each record instead of one pending entry (two sets) for
        each record and index entry, which is what a bulk write of tens of thousands of records pays for.

        Parameters
        ----------
        node_type : type
            The node type of every record.
        records : Sequence[Node]
            Records whose ids are in neither the base index nor this builder. They must not be changed or
            removed through this builder afterwards (a second builder does that for a later phase).
        """
        if not records:
            return
        plan = self._plans.by_type[node_type]
        id_list = [record.id for record in records]
        if self._ids is None:
            self._ids = self._base.ids.mutate()
        self._ids.update(zip(id_list, repeat(node_type)))
        for spec in plan.indexed:
            if spec.many:
                table: dict[Any, list[UUID]] = {}
                for record in records:
                    held = getattr(record, spec.name)
                    for item in (dict.fromkeys(held) if held is not None else (None,)):
                        table.setdefault(item, []).append(record.id)
            else:
                table = buckets.group(list(map(attrgetter(spec.name), records)), id_list)
            self._grouped.setdefault((node_type, spec.name), []).append(table)
        for position, key in enumerate(plan.keys):
            of = key.of
            self._grouped.setdefault(key_slot(node_type, position), []).append(
                buckets.group([of(record) for record in records], id_list))

    def _fields(self, plan: TypePlan, old: Node | None, new: Node | None) -> None:
        """The value indexes: the values of the old record that the new one lacks go out, the others come in."""
        for spec in plan.indexed:
            slot = (plan.cls, spec.name)
            if old is not None and new is not None and not spec.many:
                before, after = getattr(old, spec.name), getattr(new, spec.name)
                if before == after:  # equal values hash equal, so they are the same bucket
                    continue
                self._remove(slot, before, old.id)
                self._add(slot, after, new.id)
                continue
            if old is None or new is None:
                # A pure add or remove (a bulk load): no need to build and compare two sets.
                if new is not None:
                    for value in (set(field_values(spec, new)) if spec.many else (getattr(new, spec.name),)):
                        self._add(slot, value, new.id)
                else:
                    assert old is not None
                    for value in (set(field_values(spec, old)) if spec.many else (getattr(old, spec.name),)):
                        self._remove(slot, value, old.id)
                continue
            gone = set(field_values(spec, old))
            came = set(field_values(spec, new))
            for value in gone - came:
                assert old is not None
                self._remove(slot, value, old.id)
            for value in came - gone:
                assert new is not None
                self._add(slot, value, new.id)

    def _keys(self, plan: TypePlan, old: Node | None, new: Node | None) -> None:
        """The unique-key indexes, same idea with the normalized key tuple as the value."""
        for position, key in enumerate(plan.keys):
            slot = key_slot(plan.cls, position)
            before = key.of(old) if old is not None else None
            after = key.of(new) if new is not None else None
            if before == after:
                continue
            if old is not None:
                self._remove(slot, before, old.id)
            if new is not None:
                self._add(slot, after, new.id)

    def _entry(self, slot: Slot, value: Any) -> tuple[set[UUID], set[UUID]]:
        """The pending (adds, removes) of one bucket, created on first use."""
        table = self._pending.setdefault(slot, {})
        entry = table.get(value)
        if entry is None:
            entry = table[value] = (set(), set())
        return entry

    def _add(self, slot: Slot, value: Any, id: UUID) -> None:
        adds, removes = self._entry(slot, value)
        if id in removes:
            removes.discard(id)
        else:
            adds.add(id)

    def _remove(self, slot: Slot, value: Any, id: UUID) -> None:
        adds, removes = self._entry(slot, value)
        if id in adds:
            adds.discard(id)
        else:
            removes.add(id)

    def finish(self) -> Index:
        """Apply the gathered changes and return the new index.

        Returns
        -------
        Index
            The new index; the one given to the builder is unchanged. Slots with no change are shared.
        """
        slots = dict(self._base.slots)
        for slot in self._grouped.keys() | self._pending.keys():
            mutation = slots[slot].mutate()
            changed = False
            for table in self._grouped.get(slot, ()):
                for value, found in table.items():
                    held = mutation.get(value)
                    mutation[value] = buckets.new_bucket(found) if held is None else buckets.apply(held, set(found), set())
                    changed = True
            for value, (adds, removes) in self._pending.get(slot, {}).items():
                if not adds and not removes:
                    continue
                changed = True
                bucket = buckets.apply(mutation.get(value), adds, removes)
                if bucket is None:
                    mutation.pop(value, None)
                else:
                    mutation[value] = bucket
            if changed:
                slots[slot] = mutation.finish()
        ids = self._ids.finish() if self._ids is not None else self._base.ids
        return Index(ids, slots)


def rebuild(plans: Plans, records: Iterable[Node]) -> Index:
    """Build an index from nothing out of records (the slow way; used to check an incremental index).

    Parameters
    ----------
    plans : Plans
        The plans of the schema.
    records : Iterable[Node]
        Every record of the graph.

    Returns
    -------
    Index
        The index those records give.
    """
    builder = IndexBuilder(Index.empty(plans), plans)
    for record in records:
        builder.replace(None, record)
    return builder.finish()
