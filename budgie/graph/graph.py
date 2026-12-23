"""The ``Graph``: one immutable version of the data, and the transaction that makes the next one (design 3.8).

A ``Graph`` holds one persistent ``immutables.Map`` per registered node type and the eager index, bound to a
``Schema``. It never changes. The only way to a new version is a ``Tx``::

    tx = graph.begin()
    tx.put(account, transaction)        # order does not matter: a child may come before its parent
    tx.delete(Group, group_id)
    new_graph, delta = tx.commit()      # or CommitRejected, carrying every violation

All checks run once, at commit, on the end state of the whole transaction. A commit that changes nothing
returns the *same* graph object and an empty delta; a type the commit did not change keeps the same ``Map``
object, so "was this store touched?" is an identity test.
"""
from __future__ import annotations

import dataclasses
import weakref
from collections.abc import Iterable, Mapping
from enum import Enum
from itertools import repeat
from typing import Any, Final, cast
from uuid import UUID

from immutables import Map

from budgie.graph import _checks, _queries
from budgie.graph._plans import Plans, plans_of
from budgie.graph.bulk import build_index, build_maps
from budgie.graph.delete import DeletePlan, plan_deletes
from budgie.graph.delta import Delta, delta_from_pairs
from budgie.graph.edges import Edge, EdgeRef
from budgie.graph.errors import CommitRejected
from budgie.graph.index import Index, IndexBuilder, rebuild
from budgie.graph.nodes import Node
from budgie.graph.schema import IdentityDisagrees, Schema
from budgie.graph.violations import (
    ConflictingWrites, IdentityMismatch, IdReused, TypeUnknown, Violation, WriteConflict,
)


class Graph:
    """An immutable version of the data. Make one with ``Graph.empty`` and change it with ``begin()``.

    Equality is identity, like the ledger state it replaces: two graphs with the same content are two
    graphs, and "is it saved?" is ``graph is saved_graph``.

    Parameters
    ----------
    schema : Schema
        The schema the graph is bound to.
    maps : Mapping[type, Map[UUID, Node]]
        One map of records for each registered node type. Private to the kernel: use ``Graph.empty``.
    index : Index
        The index of those records.
    """

    __slots__ = ("schema", "_maps", "_index", "_plans", "_made", "__weakref__")

    #: The longest run of commits ``changes_since`` composes. Composing costs the sum of the sizes of the deltas, the
    #: structural ``diff`` one pass over each store that differs, whatever lies between. The bound keeps a walk that
    #: finds nothing (a graph that is no ancestor) short; it is well above the 200 steps a session keeps for undo.
    MAX_CHAIN: Final = 512

    def __init__(self, schema: Schema, maps: Mapping[type, Map[UUID, Node]], index: Index) -> None:
        self.schema = schema
        self._maps: dict[type, Map[UUID, Node]] = dict(maps)
        self._index = index
        self._plans: Plans = plans_of(schema)
        # How this graph was made: a weak reference to the graph a commit started from, and that commit's delta.
        # ``None`` for an empty or loaded graph. Weak, so a graph never keeps an older version alive.
        self._made: tuple[weakref.ReferenceType[Graph], Delta] | None = None

    @classmethod
    def empty(cls, schema: Schema) -> Graph:
        """The graph with no records.

        Parameters
        ----------
        schema : Schema
            The schema to bind it to.

        Returns
        -------
        Graph
            A new empty graph (every call makes a new one).
        """
        return cls(schema, {each: Map() for each in schema.types}, Index.empty(plans_of(schema)))

    @classmethod
    def load(cls, schema: Schema, records: Iterable[Node]) -> Graph:
        """The graph that holds exactly these records: a commit of all of them into the empty graph, made fast.

        This is the path for loading a file. It resolves ids and runs every check of ``Tx.commit`` (shape,
        references, constraints, unique keys, cycles and the schema's rules) with the same code, and builds the
        maps and the index by grouping (see ``budgie.graph.bulk``) instead of one change at a time. A record of a
        type with ``identity=`` may have its id unassigned or right, as in a commit.

        Parameters
        ----------
        schema : Schema
            The schema to bind the graph to.
        records : Iterable[Node]
            Every record of the graph, in any order.

        Returns
        -------
        Graph
            The graph, equal in content to ``Graph.empty(schema).commit(put=records)[0]``.

        Raises
        ------
        CommitRejected
            With every violation found, exactly as the commit would report them.
        """
        base = cls.empty(schema)
        plans = base._plans
        found: list[Violation] = []
        puts, _ = _resolve(base, records, found)
        if found:
            raise CommitRejected(_ordered(found))
        by_type: dict[type, list[Node]] = {each: [] for each in schema.types}
        for record in puts.values():
            by_type[type(record)].append(record)
        maps, id_lists = build_maps(by_type)
        graph = cls(schema, maps, build_index(plans, by_type, id_lists))
        loaded = [record for each in by_type.values() for record in each]
        _checks.check_references(graph, loaded, plans, found)
        _checks.check_constraints(graph, loaded, plans, found)
        _checks.check_unique(graph, loaded, plans, found, puts)
        _checks.check_cycles(graph, loaded, plans, found)
        if not found and schema.rules and loaded:
            delta = delta_from_pairs({each: {record.id: (None, record) for record in recs}
                                      for each, recs in by_type.items() if recs})
            for rule in schema.rules:
                for violation in rule(base, graph, delta):
                    if not isinstance(violation, Violation):
                        raise TypeError(f"a rule must return Violations, not {violation!r}")
                    found.append(violation)
        if found:
            raise CommitRejected(_ordered(found))
        return graph

    # ---- reading ----------------------------------------------------------------------------------

    def _map(self, node_type: type) -> Map[UUID, Node]:
        """The map of one type, with a clear error for a type the schema does not know."""
        try:
            return self._maps[node_type]
        except KeyError:
            raise KeyError(f"{getattr(node_type, '__qualname__', node_type)} is not a node type of this "
                           f"graph's schema") from None

    @property
    def index(self) -> Index:
        """The eager index (see ``budgie.graph.index``)."""
        return self._index

    def get[N: Node](self, node_type: type[N], id: UUID) -> N:
        """The record of a type with an id.

        Parameters
        ----------
        node_type : type[N]
            A registered node type.
        id : UUID
            The id (an ``Id`` or a plain ``UUID``).

        Returns
        -------
        N
            The stored record.

        Raises
        ------
        KeyError
            When there is no such record.
        """
        found = self._map(node_type).get(id)
        if found is None:
            raise KeyError(f"no {node_type.__qualname__} with id {id}")
        return cast(N, found)

    def has(self, node_type: type, id: UUID) -> bool:
        """True when a record of that type has that id."""
        return id in self._map(node_type)

    def all[N: Node](self, node_type: type[N]) -> Map[UUID, N]:
        """Every record of a type, as the store's own persistent map.

        The same object is returned until a commit changes the type, so a caller may keep it as a cache key.
        Do not rely on its iteration order.
        """
        return cast("Map[UUID, N]", self._map(node_type))

    def count(self, node_type: type) -> int:
        """The number of records of a type."""
        return len(self._map(node_type))

    def resolve(self, id: UUID) -> Node | None:
        """The record with an id, of whatever type (through the all-ids index), or ``None``."""
        kind = self._index.kind_of(id)
        return None if kind is None else self._maps[kind][id]

    def where(self, node_type: type, field: str, value: Any) -> frozenset[UUID]:
        """The ids of the records of a type that hold a value in an indexed field.

        Parameters
        ----------
        node_type : type
            A registered node type.
        field : str
            An indexed field: a reference, a field of a unique key, or one named in ``Schema(indexes=)``.
        value : Any
            The value; ``None`` is a value (``where(Account, "owner", None)``); for a collection field, one item.

        Returns
        -------
        frozenset[UUID]
            The ids; empty when none.

        Raises
        ------
        KeyError
            When the type or the field is unknown or not indexed.
        """
        self._map(node_type)
        return frozenset(self._index.lookup(node_type, field, value))

    def find[N: Node](self, node_type: type[N], /, **key: Any) -> N | None:
        """The one record that holds a unique key, or ``None``.

        Cost: one probe of the key index, O(log n). The values are normalized as the key declares, so
        ``find(Account, owner=ana.id, name=" CHEQUING")`` finds ``"Chequing"``; ``None`` is a value
        (``owner=None`` finds the account with no owner).

        Parameters
        ----------
        node_type : type[N]
            A registered node type with a ``unique=`` key.
        **key : Any
            One value for each field of one unique key, by field name.

        Returns
        -------
        N | None
            The record, or ``None`` when no record holds that key.

        Raises
        ------
        TypeError
            When the names are not exactly the fields of one unique key of the type.
        """
        return cast("N | None", _queries.find_by_key(self, node_type, key))

    def ancestors(self, item: UUID | Node, via: EdgeRef) -> tuple[UUID, ...]:
        """The nodes above a record along a self-referencing edge, nearest first.

        Cost: O(depth * log n); only the records on the way up are read.

        Parameters
        ----------
        item : UUID | Node
            A record, or the id of one, of the edge's source type (``KeyError`` when it does not exist).
        via : EdgeRef
            The edge, as ``edge(Category, "parent")``, an ``Edge`` or ``(Category, "parent")``. It must lead from
            a type to itself (``ValueError`` otherwise).

        Returns
        -------
        tuple[UUID, ...]
            The parent, its parent, and so on, each once. A parent that is an enum member (a root under a kind)
            ends the list and is not in it. For a collection edge the order is breadth first.
        """
        return _queries.ancestors(self, item, via)

    def descendants(self, item: UUID | Node | Enum, via: EdgeRef) -> tuple[UUID, ...]:
        """Every record below a node along a self-referencing edge, by the reverse index (no scan).

        Cost: O(k log n + k log k) for the k records returned.

        Parameters
        ----------
        item : UUID | Node | Enum
            A record or an id of the edge's source type, or a member of an enum that the edge may hold
            (``descendants(CategoryKind.EXPENSE, via=PARENT)`` is every category under Expense).
        via : EdgeRef
            The edge, as for ``ancestors``.

        Returns
        -------
        tuple[UUID, ...]
            The children, then theirs, each once, level by level; within a level ordered by id number.
            ``item`` itself is not in it.
        """
        return _queries.descendants(self, item, via)

    def referrers(self, target: UUID | Enum, via: EdgeRef | None = None) -> frozenset[UUID]:
        """The ids of the records that point at a node or an enum member.

        Parameters
        ----------
        target : UUID | Enum
            A node id, or a member of an enum that some reference field may hold.
        via : EdgeRef | None
            Restrict to one edge, given as the ``Edge``, a handle (``edge(T, "field")``) or ``(source type,
            field)``; ``None`` for all. A name that is no edge of the schema raises ``KeyError``.

        Returns
        -------
        frozenset[UUID]
            The ids of the referring records (of every type when ``via`` is ``None``).
        """
        if isinstance(target, Enum):
            kind: type | None = type(target)
        else:
            kind = self._index.kind_of(target)
        if kind is None:
            return frozenset()
        chosen = None if via is None else self.schema.edge(via)
        wanted = None if chosen is None else (chosen.source, chosen.field)
        found: set[UUID] = set()
        for edge in self.schema.edges_into(kind):
            if wanted is None or (edge.source, edge.field) == wanted:
                found.update(self._index.lookup(edge.source, edge.field, target))
        return frozenset(found)

    def plan_delete(self, node_type: type, id: UUID) -> DeletePlan:
        """What deleting one record would take, unlink and be blocked by, without deleting anything.

        Parameters
        ----------
        node_type : type
            The record's node type.
        id : UUID
            Its id. A record that does not exist gives an empty plan.

        Returns
        -------
        DeletePlan
            The cascade (with which records are silent: a part of their target), the unlinked references
            and the blockers.
        """
        return self.plan_deletes([(node_type, id)])

    def plan_deletes(self, targets: Iterable[tuple[type, UUID]]) -> DeletePlan:
        """The same for several records at once, as one delete.

        Parameters
        ----------
        targets : Iterable[tuple[type, UUID]]
            ``(node type, id)`` pairs; a pair whose record does not exist is ignored.
        """
        return plan_deletes(self, [id for cls, id in targets if cls in self._maps and id in self._maps[cls]])

    def verify_index(self) -> tuple[str, ...]:
        """Rebuild the index from the records and compare it with the carried one (for tests).

        Returns
        -------
        tuple[str, ...]
            One line for each difference; empty when the incremental index is exactly right.
        """
        fresh = rebuild(self._plans, (record for each in self._maps.values() for record in each.values()))
        problems: list[str] = []
        if dict(fresh.ids) != dict(self._index.ids):
            problems.append("the all-ids index differs")
        mine, theirs = self._index.snapshot(), fresh.snapshot()
        for slot in sorted(set(mine) | set(theirs), key=lambda s: (s[0].__qualname__, s[1])):
            if mine.get(slot) != theirs.get(slot):
                problems.append(f"index of {slot[0].__qualname__}.{slot[1]} differs")
        return tuple(problems)

    # ---- writing ----------------------------------------------------------------------------------

    def begin(self) -> Tx:
        """Start a transaction on this graph (see ``Tx``)."""
        return Tx(self)

    def commit(self, put: Iterable[Node] = (), delete: Iterable[Node | tuple[type, UUID]] = ()
               ) -> tuple[Graph, Delta]:
        """A transaction of one batch: put some records, delete some, commit.

        Parameters
        ----------
        put : Iterable[Node]
            Records to add or replace.
        delete : Iterable[Node | tuple[type, UUID]]
            Records (or ``(type, id)`` pairs) to delete.

        Returns
        -------
        tuple[Graph, Delta]
            The new graph and what changed (see ``Tx.commit``).
        """
        tx = Tx(self)
        tx.put(*put)
        for each in delete:
            if isinstance(each, Node):
                tx.delete(each)
            else:
                tx.delete(*each)
        return tx.commit()

    def changes_since(self, base: Graph) -> Delta:
        """What separates ``base`` from this graph, found from what the commits recorded when it can be.

        The answer always equals ``diff(base, self)``; only the cost differs. In the order tried: the same graph
        gives an empty delta; when ``base`` is an ancestor (a graph this one was made from, through commits whose
        graphs are all still alive, at most ``MAX_CHAIN`` back) the recorded deltas are composed with
        ``Delta.then``; when this graph is an ancestor of ``base`` (an undo) the inverse of that composition;
        otherwise the structural ``diff``.

        Parameters
        ----------
        base : Graph
            The graph to compare with, of the same schema.

        Returns
        -------
        Delta
            The changes that turn ``base`` into this graph, in the shape of ``diff``.

        Raises
        ------
        ValueError
            When the graphs are bound to different schemas (as ``diff`` does).
        """
        from budgie.graph.diff import diff  # local import: diff imports this module
        if base is self:
            return Delta()
        if base.schema is not self.schema:
            return diff(base, self)
        forward = self._since(base)
        if forward is not None:
            return forward
        backward = base._since(self)
        if backward is not None:
            return backward.inverted()
        return diff(base, self)

    def _since(self, base: Graph) -> Delta | None:
        """The composed deltas from ``base`` to this graph, or ``None`` when ``base`` is not a reachable ancestor.

        Parameters
        ----------
        base : Graph
            The candidate ancestor.

        Returns
        -------
        Delta | None
            ``None`` when the walk ends (a loaded graph, a collected graph, or ``MAX_CHAIN`` steps) before ``base``.
        """
        deltas: list[Delta] = []
        here = self
        while here is not base:
            if here._made is None or len(deltas) >= self.MAX_CHAIN:
                return None
            parent, delta = here._made
            older = parent()
            if older is None:
                return None
            deltas.append(delta)
            here = older
        if len(deltas) == 1:
            return deltas[0]  # the very delta the commit recorded: nothing to compose, nothing to copy
        return Delta.compose(reversed(deltas))

    def _with_maps(self, replaced: Mapping[type, Map[UUID, Node]]) -> Graph:
        """A copy that holds other maps for some types (same index); used to restore untouched types."""
        maps = dict(self._maps)
        maps.update(replaced)
        return Graph(self.schema, maps, self._index)

    def __repr__(self) -> str:
        sizes = ", ".join(f"{cls.__qualname__}={len(each)}" for cls, each in self._maps.items() if each)
        return f"Graph({sizes})"


# ---- the transaction ----------------------------------------------------------------------------------

@dataclasses.dataclass(frozen=True, slots=True)
class _Put:
    """A pending put."""

    record: Node


@dataclasses.dataclass(frozen=True, slots=True)
class _Delete:
    """A pending delete."""

    node_type: type
    id: UUID


class Tx:
    """A batch of writes on one graph, checked and applied together by ``commit``.

    Order of calls does not matter. A put of a record with the id of a stored one replaces it (an edit); a
    put equal to what is stored is skipped; a delete of something that does not exist is a no-op. A record
    of a type with ``identity=`` may be put with its id unassigned (it is derived) but not with a wrong id.
    Putting and deleting the same id in one transaction is refused, and so are two different puts of one id.
    A transaction is used once.

    Parameters
    ----------
    base : Graph
        The graph the writes apply to.
    """

    def __init__(self, base: Graph) -> None:
        self._base = base
        self._ops: list[_Put | _Delete] = []
        self._view: tuple[int, dict[UUID, Node], dict[UUID, type]] | None = None
        self._pending: tuple[int, Graph] | None = None
        self._done = False

    @property
    def base(self) -> Graph:
        """The graph this transaction started from (unchanged by anything done here)."""
        return self._base

    def _open(self) -> None:
        if self._done:
            raise RuntimeError("this transaction is finished; start another with graph.begin()")

    def put(self, *records: Node) -> Tx:
        """Add or replace records.

        Parameters
        ----------
        *records : Node
            Any number of records. A record of an unregistered type is refused at commit.

        Returns
        -------
        Tx
            This transaction, for chaining.
        """
        self._open()
        for record in records:
            if not isinstance(record, Node):
                raise TypeError(f"put takes records, not {record!r}")
            self._ops.append(_Put(record))
        return self

    def delete(self, target: type | Node, id: UUID | None = None) -> Tx:
        """Delete a record, and with it whatever the delete policies take.

        Parameters
        ----------
        target : type | Node
            The record to delete, or its node type (then ``id`` is needed).
        id : UUID | None
            The id, when ``target`` is a type.

        Returns
        -------
        Tx
            This transaction, for chaining.
        """
        self._open()
        if isinstance(target, Node):
            node_type, node_id = type(target), UUID(int=target.id.int)
        elif id is None:
            raise TypeError("delete(node_type, id) needs the id")
        else:
            node_type, node_id = target, id
        self._ops.append(_Delete(node_type, node_id))
        return self

    def get[N: Node](self, node_type: type[N], id: UUID) -> N:
        """Read a record as this transaction would leave it (puts seen, explicit deletes seen).

        Cascades and unlinks are not applied here; ``pending()`` gives the graph with them.

        Raises
        ------
        KeyError
            When the record is deleted or does not exist.
        """
        if self._view is None or self._view[0] != len(self._ops):
            puts, deletes = _resolve(self._base, self._ops, [])  # problems are the commit's to report
            self._view = (len(self._ops), puts, deletes)
        _, puts, deletes = self._view
        seen = puts.get(id)
        if seen is not None:
            if type(seen) is not node_type or id in deletes:
                raise KeyError(f"no {node_type.__qualname__} with id {id}")
            return seen
        if id in deletes:
            raise KeyError(f"no {node_type.__qualname__} with id {id}")
        return self._base.get(node_type, id)

    def has(self, node_type: type, id: UUID) -> bool:
        """True when ``get`` would find the record."""
        try:
            self.get(node_type, id)
        except KeyError:
            return False
        return True

    def pending(self) -> Graph:
        """The graph this transaction would produce, **unchecked** (cascades and unlinks applied).

        For reads that need the index (``referrers``, ``where``) in the middle of building a change. It is not
        validated: it may hold a dangling reference that ``commit`` would refuse. It is cached until the
        next write.

        Returns
        -------
        Graph
            The unchecked end state.

        Raises
        ------
        CommitRejected
            When a record cannot be placed at all (an unregistered type, a wrong id, a clash of ids).
        """
        self._open()
        if self._pending is None or self._pending[0] != len(self._ops):
            found: list[Violation] = []
            built = _build(self._base, self._ops, found)
            shape = [v for v in found if v.is_misuse]
            if shape:
                raise CommitRejected(_ordered(shape))
            self._pending = (len(self._ops), built[0])
        return self._pending[1]

    def plan_delete(self, node_type: type, id: UUID) -> DeletePlan:
        """What deleting a record would do, seen from the state this transaction has built so far."""
        return self.pending().plan_delete(node_type, id)

    def commit(self) -> tuple[Graph, Delta]:
        """Check the end state and, when it is valid, make the new graph.

        Returns
        -------
        tuple[Graph, Delta]
            The new graph and exactly what changed. When nothing changed, the **same** graph object and an
            empty delta. A type the commit did not change keeps the same ``Map`` object.

        Raises
        ------
        CommitRejected
            With every violation found (sorted deterministically), when any check fails. The base graph is
            unchanged. Records that cannot be placed (unregistered type, wrong id, clashing ids) are reported
            alone, because the other checks need them placed; everything else is reported together.
        """
        self._open()
        self._done = True
        found: list[Violation] = []
        graph, delta, written = _build(self._base, self._ops, found)
        if not any(v.is_misuse for v in found) and delta:
            plans = self._base._plans
            records = [new for part in delta.parts.values()
                       for new in (*part.added.values(), *(c.new for c in part.changed.values()))]
            _checks.check_references(graph, records, plans, found)
            _checks.check_constraints(graph, records, plans, found)
            _checks.check_unique(graph, records, plans, found, written)
            _checks.check_cycles(graph, records, plans, found)
            if not found:
                for rule in self._base.schema.rules:
                    for violation in rule(self._base, graph, delta):
                        if not isinstance(violation, Violation):
                            raise TypeError(f"a rule must return Violations, not {violation!r}")
                        found.append(violation)
        if found:
            raise CommitRejected(_ordered(found))
        if graph is not self._base:
            graph._made = (weakref.ref(self._base), delta)
        return graph, delta


def _ordered(found: list[Violation]) -> list[Violation]:
    """Sort violations so the error does not depend on set or map iteration order.

    The order is the code (its enum, then its stable name), the type, the id and last the sentence, which holds
    every other fact. It is computed only when a commit fails.
    """
    return sorted(found, key=lambda v: (type(v.code).__name__, str(v.code.value),
                                        getattr(v.node_type, "__qualname__", ""), v.id.int, v.render()))


# ---- building the end state ---------------------------------------------------------------------------

class _Builder:
    """Applies record writes to a graph with one mutation per touched type and an ``IndexBuilder``."""

    def __init__(self, base: Graph) -> None:
        self.base = base
        self.touched: dict[UUID, type] = {}
        self._mutations: dict[type, Any] = {}
        self._index = IndexBuilder(base.index, base._plans)

    def current(self, node_type: type, id: UUID) -> Node | None:
        """The record as it stands in the work in progress."""
        mutation = self._mutations.get(node_type)
        return (mutation if mutation is not None else self.base._maps[node_type]).get(id)

    def _mutation(self, node_type: type) -> Any:
        mutation = self._mutations.get(node_type)
        if mutation is None:
            mutation = self._mutations[node_type] = self.base._maps[node_type].mutate()
        return mutation

    def put(self, record: Node) -> None:
        """Write a record; skipped when it equals the stored one (so an untouched type is never mutated)."""
        cls = type(record)
        old = self.current(cls, record.id)
        if old is record or (old is not None and old == record):
            return
        self._mutation(cls)[record.id] = record
        self._index.replace(old, record)
        self.touched[record.id] = cls

    def remove(self, node_type: type, id: UUID) -> None:
        """Delete a record; a record that is not there is ignored."""
        old = self.current(node_type, id)
        if old is None:
            return
        del self._mutation(node_type)[id]
        self._index.replace(old, None)
        self.touched[id] = node_type

    def add_new(self, node_type: type, records: list[Node]) -> None:
        """Write records of one type whose ids are not in the graph at all: one grouped step, not one for each.

        Parameters
        ----------
        node_type : type
            The node type of every record.
        records : list[Node]
            Records with distinct ids that the base graph does not hold.
        """
        if not records:
            return
        ids = [record.id for record in records]
        self._mutation(node_type).update(zip(ids, records))
        self._index.add_many(node_type, records)
        self.touched.update(zip(ids, repeat(node_type)))

    def finish(self) -> Graph:
        """The graph the writes give."""
        maps = dict(self.base._maps)
        for cls, mutation in self._mutations.items():
            maps[cls] = mutation.finish()
        return Graph(self.base.schema, maps, self._index.finish())


def _resolve(base: Graph, ops: Iterable[_Put | _Delete | Node], found: list[Violation]
             ) -> tuple[dict[UUID, Node], dict[UUID, type]]:
    """Turn the operations into the records to put (ids completed) and the ids to delete.

    An operation may be a bare record, which is a put (a load has nothing else, and a wrapper made for each of
    tens of thousands of records would only be thrown away).

    Problems that stop a record from being placed are appended to ``found``: an unregistered type, a wrong
    derived id, one id in two types, two different puts of one id, one id both put and deleted.
    """
    schema, plans = base.schema, base._plans
    puts: dict[UUID, Node] = {}
    deletes: dict[UUID, type] = {}
    for op in ops:
        if not isinstance(op, _Delete):
            record = op.record if isinstance(op, _Put) else op
            cls = type(record)
            plan = plans.by_type.get(cls)
            if plan is None:
                found.append(TypeUnknown(cls, record.id))
                continue
            if plan.has_identity:
                try:
                    record = schema.complete(record)
                except IdentityDisagrees as error:
                    found.append(IdentityMismatch(cls, record.id, error.expected))
                    continue
                except ValueError as error:
                    found.append(IdentityMismatch(cls, record.id, None, str(error)))
                    continue
            earlier = puts.setdefault(record.id, record)  # one hash for the lookup and the store
            if earlier is record:
                continue
            if type(earlier) is not cls:
                found.append(IdReused(cls, record.id, type(earlier)))
            elif earlier != record:
                found.append(ConflictingWrites(cls, record.id, WriteConflict.DIFFERENT_PUTS))
        else:
            if op.node_type not in plans.by_type:
                found.append(TypeUnknown(op.node_type, op.id))
                continue
            held = base.index.kind_of(op.id)
            if held is not None and held is not op.node_type:
                continue  # there is no such record of that type: a no-op, as ``plan_delete`` says
            deletes[op.id] = op.node_type
    # An empty base (a load) has nothing for an id to collide with, and a transaction that deletes nothing has
    # nothing to conflict with: both loops over every put are skipped then.
    check_stored = bool(base.index.ids)
    for id, record in puts.items() if (check_stored or deletes) else ():
        stored = base.index.kind_of(id) if check_stored else None
        if stored is not None and stored is not type(record):
            found.append(IdReused(type(record), id, stored))
        if deletes and id in deletes:
            found.append(ConflictingWrites(type(record), id, WriteConflict.PUT_AND_DELETE))
    return puts, deletes


def _unlinked(record: Node, edge: Edge, target: UUID) -> Node:
    """The record with one reference to a deleted node cleared: ``None``, or the id left out of the collection."""
    value = getattr(record, edge.field)
    if edge.many and value is not None:
        kept = [each for each in value if each != target]
        changes: dict[str, Any] = {edge.field: type(value)(kept)}
    else:
        changes = {edge.field: None}
    return dataclasses.replace(record, **changes)


def _build(base: Graph, ops: list[_Put | _Delete], found: list[Violation]) -> tuple[Graph, Delta, dict[UUID, Node]]:
    """Apply the operations to ``base`` without checking the result, and say what changed.

    Puts are applied first, then the delete closure is computed on that state (so a record re-pointed away
    from a deleted node is not cascaded, and a new record pointing at one is), then removals and unlinks.
    Blockers of the closure and the problems of ``_resolve`` go to ``found``; when either exists, deletes are
    not applied.

    Returns
    -------
    tuple[Graph, Delta, dict[UUID, Node]]
        The end state, the delta against ``base`` (``(base, empty)`` when nothing changed) and the records the
        operations put, by id, in the order they were written.
    """
    puts, deletes = _resolve(base, ops, found)
    if found:
        return base, Delta(), puts
    touched: dict[UUID, type] = {}
    current = base
    if puts:
        builder = _Builder(base)
        held_ids = base.index.ids
        fresh: dict[type, list[Node]] = {}
        for record in puts.values():
            # An id the graph does not hold is new whatever the type (``_resolve`` refused an id of another type),
            # so it needs no comparison with a stored record and joins the grouped write.
            if record.id in held_ids:
                builder.put(record)
            else:
                fresh.setdefault(type(record), []).append(record)
        for node_type, records in fresh.items():
            builder.add_new(node_type, records)
        touched.update(builder.touched)
        current = builder.finish() if builder.touched else base
    if deletes:
        plan = plan_deletes(current, deletes)
        found.extend(plan.violations())
        if plan.allowed and (plan.deleted or plan.unlinked):
            builder = _Builder(current)
            holders: dict[UUID, tuple[type, list[tuple[str, UUID]]]] = {}
            for link in plan.unlinked:
                holders.setdefault(link.id, (link.node_type, []))[1].append((link.field, link.target))
            for id, (cls, links) in holders.items():
                stored = builder.current(cls, id)
                assert stored is not None
                edited: Node = stored
                edges = {edge.field: edge for edge in base._plans.by_type[cls].edges}
                for field, target in links:
                    edited = _unlinked(edited, edges[field], target)
                builder.put(edited)
            for gone in plan.deleted:
                builder.remove(gone.node_type, gone.id)
            touched.update(builder.touched)
            current = builder.finish()
    pairs: dict[type, dict[UUID, tuple[Node | None, Node | None]]] = {}
    for id, cls in touched.items():
        pairs.setdefault(cls, {})[id] = (base._maps[cls].get(id), current._maps[cls].get(id))
    delta = delta_from_pairs(pairs)
    if not delta:
        return base, delta, puts
    # A type whose writes cancelled out keeps the base's own map object.
    restore = {cls: base._maps[cls] for cls in pairs if not delta.of(cls) and current._maps[cls] is not base._maps[cls]}
    return (current._with_maps(restore) if restore else current), delta, puts
