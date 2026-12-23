"""The ``Schema``: the registration of every node type, value type and enum, validated when it is built.

Everything the kernel knows about a model is derived from it once, at construction: the fields and their
type trees, the edges with their delete policy, the unique keys, the strongly connected components of the type
graph, and the namespaces that derived ids need. A mistake raises ``SchemaError`` naming the class and field
right there, never later at the first commit.
"""
from __future__ import annotations

import dataclasses
import re
from collections.abc import Callable, Mapping, Sequence
from enum import Enum
from types import MappingProxyType
from typing import Any, Final
from uuid import UUID

from budgie.graph import fieldtypes as ft
from budgie.graph._components import strongly_connected
from budgie.graph.edges import Edge, EdgeRef, derive_edges
from budgie.graph.errors import SchemaError
from budgie.graph.identity import (
    canonical_identity, compile_deriver, compile_number_deriver, derive_id_reference,
)
from budgie.graph.ids import Id
from budgie.graph.nodes import (
    FieldDecl, Node, NodeDecl, UniqueKey, ValueDecl, describe_node, describe_value,
)
from budgie.graph.validate import check_record
from budgie.graph.violations import ConstraintBroken, IdentityMismatch

#: What a stable name may look like: it ends up in files, so it is plain and lower case.
STABLE_NAME: Final = re.compile(r"^[a-z][a-z0-9_]*$")


class IdentityDisagrees(ValueError):
    """A record has an id, and the identity of its type gives another (``Schema.complete``).

    Parameters
    ----------
    message : str
        The sentence.
    expected : UUID
        The id the identity gives.
    """

    def __init__(self, message: str, expected: UUID) -> None:
        super().__init__(message)
        self.expected = expected


class Schema:
    """The validated registration of a model.

    Parameters
    ----------
    nodes : Mapping[str, type[Node]]
        Stable name -> node type. The stable name is what is stored; the class may be renamed or moved.
    values : Mapping[str, type] | None
        Stable name -> value type (a frozen dataclass), for every value type used in a field, including
        those inside other value types. Union members are tagged by these names.
    enums : Mapping[str, type[Enum]] | None
        Stable name -> enum, for every enum used in a field or as a reference target.
    namespaces : Mapping[str, UUID] | None
        Stable name -> a UUID, for **every** node type and **every** enum. It never changes: derived ids and
        the type of a reference are built from it, so renaming a class or an enum changes no id.
    indexes : Mapping[str, Sequence[str]] | None
        Node stable name -> extra fields to index by value (references and unique-key fields are always
        indexed). A field that holds a collection or a value type cannot be indexed.
    rules : Sequence[Callable[..., Any]]
        Graph-level rules, run after the built-in checks (part 2). Only validated as callable here.

    Raises
    ------
    SchemaError
        On the first mistake found, naming the class and field.
    """

    def __init__(
        self,
        *,
        nodes: Mapping[str, type[Node]],
        values: Mapping[str, type] | None = None,
        enums: Mapping[str, type[Enum]] | None = None,
        namespaces: Mapping[str, UUID] | None = None,
        indexes: Mapping[str, Sequence[str]] | None = None,
        rules: Sequence[Callable[..., Any]] = (),
    ) -> None:
        values = dict(values or {})
        enums = dict(enums or {})
        namespaces = dict(namespaces or {})
        indexes = {name: tuple(fields) for name, fields in (indexes or {}).items()}
        self._check_names(nodes, values, enums)
        self._nodes: dict[str, type[Node]] = dict(nodes)
        self._values: dict[str, type] = values
        self._enums: dict[str, type[Enum]] = enums
        self._names: dict[type, str] = {
            **{cls: name for name, cls in self._nodes.items()},
            **{cls: name for name, cls in values.items()},
            **{cls: name for name, cls in enums.items()},
        }
        self._check_kinds()
        self._decls: dict[type[Node], NodeDecl] = {cls: describe_node(cls) for cls in self._nodes.values()}
        self._value_decls: dict[type, ValueDecl] = {cls: describe_value(cls) for cls in self._values.values()}
        self._check_registered()
        self._namespaces: dict[type, UUID] = self._check_namespaces(namespaces)
        self._edges: dict[type[Node], tuple[Edge, ...]] = {
            cls: derive_edges(decl) for cls, decl in self._decls.items()
        }
        self._into: dict[type, tuple[Edge, ...]] = self._edges_into()
        self._edge_slots: dict[tuple[type, str], Edge] = {
            (each.source, each.field): each for edges in self._edges.values() for each in edges
        }
        self._indexed: dict[type[Node], tuple[str, ...]] = self._check_indexes(indexes)
        self._components: tuple[tuple[type[Node], ...], ...] = ()
        self._cyclic_edges: frozenset[Edge] = frozenset()
        self._find_cycles()
        for rule in rules:
            if not callable(rule):
                raise SchemaError(f"rules must be callables, not {rule!r}")
        self._rules: tuple[Callable[..., Any], ...] = tuple(rules)
        # A cheap "same record, other id" copy for the types that derive ids (see ``_id_copier``).
        self._copiers: dict[type, Callable[[Any, Id[Any]], Any]] = {
            cls: copier for cls, decl in self._decls.items()
            if decl.identity and (copier := _id_copier(cls)) is not None
        }
        # One fast id function for each type with an identity, built once (see ``identity.compile_deriver``).
        self._derivers: dict[type, Callable[[Node], Id[Any]]] = {
            cls: compile_deriver(self, cls) for cls, decl in self._decls.items() if decl.identity
        }
        # The same, as numbers: ``complete`` compares ids and only makes an ``Id`` when it must give one.
        self._number_derivers: dict[type, Callable[[Node], int]] = {
            cls: compile_number_deriver(self, cls) for cls, decl in self._decls.items() if decl.identity
        }

    # ---- validation -------------------------------------------------------------------------------

    @staticmethod
    def _check_names(nodes: Mapping[str, type], values: Mapping[str, type], enums: Mapping[str, type]) -> None:
        """Stable names are well formed, unique across the three registries, and name one class each."""
        seen: dict[str, str] = {}
        classes: dict[type, str] = {}
        for label, registry in (("node", nodes), ("value", values), ("enum", enums)):
            for name, cls in registry.items():
                if not isinstance(name, str) or not STABLE_NAME.match(name):
                    raise SchemaError(f"{label} stable name {name!r} must be lower case letters, digits and "
                                      f"underscores, starting with a letter")
                if name in seen:
                    raise SchemaError(f"stable name {name!r} is used twice (as {seen[name]} and as {label})")
                seen[name] = label
                if cls in classes:
                    raise SchemaError(f"{cls.__qualname__} is registered twice ({classes[cls]!r} and {name!r})")
                classes[cls] = name

    def _check_kinds(self) -> None:
        """Each registry holds the right kind of class."""
        for name, cls in self._nodes.items():
            if not (isinstance(cls, type) and issubclass(cls, Node)):
                raise SchemaError(f"node {name!r}: {cls!r} is not a subclass of Node")
        for name, cls in self._values.items():
            if not isinstance(cls, type) or issubclass(cls, Node) or issubclass(cls, Enum):
                raise SchemaError(f"value {name!r}: {cls!r} must be a frozen dataclass that is neither a "
                                  f"node nor an enum")
        for name, enum in self._enums.items():
            if not (isinstance(enum, type) and issubclass(enum, Enum)):
                raise SchemaError(f"enum {name!r}: {enum!r} is not an Enum")

    def _check_registered(self) -> None:
        """Every reference target, enum and value type used in a field is registered."""
        owners: list[tuple[str, tuple[FieldDecl, ...]]] = [
            (cls.__qualname__, decl.fields) for cls, decl in self._decls.items()
        ] + [(cls.__qualname__, decl.fields) for cls, decl in self._value_decls.items()]
        for owner, fields in owners:
            for each in fields:
                where = f"{owner}.{each.name}"
                for target in ft.nodes_in(each.type):
                    if target not in self._nodes.values():
                        raise SchemaError(f"{where}: references {target.__qualname__}, which is not a "
                                          f"registered node type")
                for enum in ft.enums_in(each.type):
                    if enum not in self._enums.values():
                        raise SchemaError(f"{where}: uses enum {enum.__qualname__}, which is not registered")
                for value in ft.values_in(each.type):
                    if value not in self._values.values():
                        raise SchemaError(f"{where}: uses value type {value.__qualname__}, which is not "
                                          f"registered")

    def _check_namespaces(self, namespaces: dict[str, UUID]) -> dict[type, UUID]:
        """Every node type and every enum has a namespace, and no namespace is shared or stray."""
        needed = {**self._nodes, **self._enums}
        missing = sorted(set(needed) - set(namespaces))
        if missing:
            raise SchemaError(f"no namespace for {', '.join(missing)}: every node type and every enum needs "
                              f"one (a fixed UUID that is never changed)")
        stray = sorted(set(namespaces) - set(needed))
        if stray:
            raise SchemaError(f"namespace given for {', '.join(stray)}, which is not a registered node type "
                              f"or enum")
        by_value: dict[UUID, str] = {}
        for name, value in namespaces.items():
            if not isinstance(value, UUID):
                raise SchemaError(f"namespace of {name!r} must be a UUID, not {value!r}")
            plain = UUID(int=value.int)
            if plain in by_value:
                raise SchemaError(f"{name!r} and {by_value[plain]!r} have the same namespace")
            by_value[plain] = name
        return {needed[name]: UUID(int=value.int) for name, value in namespaces.items()}

    def _check_indexes(self, indexes: dict[str, tuple[str, ...]]) -> dict[type[Node], tuple[str, ...]]:
        """Resolve the extra indexes, then add the references and unique-key fields that are always indexed."""
        extra: dict[type[Node], tuple[str, ...]] = {}
        for name, fields in indexes.items():
            cls = self._nodes.get(name)
            if cls is None:
                raise SchemaError(f"indexes: {name!r} is not a registered node type")
            decl = self._decls[cls]
            for each in fields:
                found = next((f for f in decl.fields if f.name == each), None)
                if found is None:
                    raise SchemaError(f"indexes: {cls.__qualname__} has no field {each!r}")
                base, _ = ft.unwrap_optional(found.type)
                if isinstance(base, ft.TupleType | ft.FrozenSetType | ft.ValueType | ft.ValueUnionType):
                    raise SchemaError(f"indexes: {cls.__qualname__}.{each} holds a collection or a value; "
                                      f"only scalars, enums and references can be indexed")
            extra[cls] = fields
        out: dict[type[Node], tuple[str, ...]] = {}
        for cls, decl in self._decls.items():
            wanted = [edge.field for edge in self._edges[cls]]
            wanted += [name for key in decl.unique for name in key.fields]
            wanted += extra.get(cls, ())
            out[cls] = tuple(dict.fromkeys(wanted))
        return out

    def _edges_into(self) -> dict[type, tuple[Edge, ...]]:
        """Group every edge under each node type or enum it may point at."""
        into: dict[type, list[Edge]] = {cls: [] for cls in (*self._nodes.values(), *self._enums.values())}
        for edges in self._edges.values():
            for edge in edges:
                for target in (*edge.targets, *edge.enums):
                    into[target].append(edge)
        return {target: tuple(edges) for target, edges in into.items()}

    def _find_cycles(self) -> None:
        """Strongly connected components of the type graph; only edges inside one can close a cycle."""
        order = list(self._nodes.values())
        successors = {cls: [t for edge in edges for t in edge.targets] for cls, edges in self._edges.items()}
        position = {cls: i for i, cls in enumerate(order)}
        cyclic: list[tuple[type[Node], ...]] = []
        for component in strongly_connected(order, successors):
            members = sorted(component, key=position.__getitem__)
            looped = len(members) > 1 or members[0] in successors[members[0]]
            if looped:
                cyclic.append(tuple(members))
        cyclic.sort(key=lambda component: position[component[0]])
        self._components = tuple(cyclic)
        in_component = {cls: i for i, component in enumerate(cyclic) for cls in component}
        self._cyclic_edges = frozenset(
            edge for edges in self._edges.values() for edge in edges
            if edge.source in in_component and any(in_component.get(t) == in_component[edge.source]
                                                   for t in edge.targets)
        )

    # ---- introspection ----------------------------------------------------------------------------

    @property
    def nodes(self) -> Mapping[str, type[Node]]:
        """Stable name -> node type (read-only)."""
        return MappingProxyType(self._nodes)

    @property
    def values(self) -> Mapping[str, type]:
        """Stable name -> value type (read-only)."""
        return MappingProxyType(self._values)

    @property
    def enums(self) -> Mapping[str, type[Enum]]:
        """Stable name -> enum (read-only)."""
        return MappingProxyType(self._enums)

    @property
    def types(self) -> tuple[type[Node], ...]:
        """The node types in registration order."""
        return tuple(self._nodes.values())

    @property
    def rules(self) -> tuple[Callable[..., Any], ...]:
        """The graph-level rules, as given."""
        return self._rules

    @property
    def cyclic_components(self) -> tuple[tuple[type[Node], ...], ...]:
        """The groups of node types that lie on a reference cycle (several types, or one that points at
        itself), each in registration order. Empty when the type graph is acyclic."""
        return self._components

    @property
    def cyclic_edges(self) -> frozenset[Edge]:
        """The edges inside such a group: the only ones whose writes need a run-time cycle check."""
        return self._cyclic_edges

    def needs_cycle_check(self, edge: Edge) -> bool:
        """True when a write of this edge could close a cycle and must be searched at commit."""
        return edge in self._cyclic_edges

    def name_of(self, cls: type) -> str:
        """The stable name of a registered node type, value type or enum (``KeyError`` if unregistered)."""
        try:
            return self._names[cls]
        except KeyError:
            raise KeyError(f"{getattr(cls, '__qualname__', cls)} is not registered in this schema") from None

    def node_type(self, name: str) -> type[Node]:
        """The node type with a stable name (``KeyError`` if there is none)."""
        return self._nodes[name]

    def value_type(self, name: str) -> type:
        """The value type with a stable name (``KeyError`` if there is none)."""
        return self._values[name]

    def enum_type(self, name: str) -> type[Enum]:
        """The enum with a stable name (``KeyError`` if there is none)."""
        return self._enums[name]

    def namespace_of(self, cls: type) -> UUID:
        """The namespace UUID of a registered node type or enum (``KeyError`` if it has none)."""
        try:
            return self._namespaces[cls]
        except KeyError:
            raise KeyError(f"{getattr(cls, '__qualname__', cls)} has no namespace in this schema") from None

    def decl(self, cls: type[Node]) -> NodeDecl:
        """The full declaration of a registered node type."""
        try:
            return self._decls[cls]
        except KeyError:
            raise KeyError(f"{getattr(cls, '__qualname__', cls)} is not a registered node type") from None

    def value_decl(self, cls: type) -> ValueDecl:
        """The full declaration of a registered value type."""
        try:
            return self._value_decls[cls]
        except KeyError:
            raise KeyError(f"{getattr(cls, '__qualname__', cls)} is not a registered value type") from None

    def fields(self, cls: type[Node]) -> tuple[FieldDecl, ...]:
        """The declared fields of a node type in declaration order (``id`` is not one of them)."""
        return self.decl(cls).fields

    def edges_of(self, cls: type[Node]) -> tuple[Edge, ...]:
        """The reference fields of a node type, with their derived delete policy."""
        self.decl(cls)
        return self._edges[cls]

    def edges_into(self, target: type) -> tuple[Edge, ...]:
        """The edges that may point at a node type or an enum (``KeyError`` if it is not registered)."""
        try:
            return self._into[target]
        except KeyError:
            raise KeyError(f"{getattr(target, '__qualname__', target)} is not a registered node type or "
                           f"enum") from None

    def edge(self, ref: EdgeRef) -> Edge:
        """The edge that an ``Edge``, an ``EdgeHandle`` or a ``(type, field)`` pair names in this schema.

        Cost: O(1).

        Parameters
        ----------
        ref : EdgeRef
            The edge, a handle made by ``edge(T, "field")`` or a ``(source type, field name)`` pair.

        Returns
        -------
        Edge
            This schema's edge for that field.

        Raises
        ------
        KeyError
            When the type is not registered, has no such field, or the field holds no reference.
        """
        key = (ref.source, ref.field) if isinstance(ref, Edge) else (ref[0], ref[1])
        found = self._edge_slots.get(key)
        if found is not None:
            return found
        source, name = key
        decl = self._decls.get(source)
        if decl is None:
            raise KeyError(f"{getattr(source, '__qualname__', source)} is not a registered node type")
        if not any(each.name == name for each in decl.fields):
            raise KeyError(f"{source.__qualname__} has no field {name!r}")
        raise KeyError(f"{source.__qualname__}.{name} holds no reference, so it is not an edge")

    def key_fields(self, cls: type[Node]) -> tuple[tuple[str, ...], ...]:
        """The field names of each unique key of a node type, in key order (what ``Graph.find`` accepts)."""
        return tuple(key.fields for key in self.unique(cls))

    def identity(self, cls: type[Node]) -> tuple[str, ...]:
        """The identity fields of a node type; empty when its ids are random."""
        return self.decl(cls).identity

    def unique(self, cls: type[Node]) -> tuple[UniqueKey, ...]:
        """The unique keys of a node type."""
        return self.decl(cls).unique

    def indexed_fields(self, cls: type[Node]) -> tuple[str, ...]:
        """The fields the graph indexes by value: every reference, every unique-key field and the extra
        ``indexes=``, without repeats, in that order."""
        self.decl(cls)
        return self._indexed[cls]

    # ---- identity and checks on a record ----------------------------------------------------------

    def canonical_identity(self, record: Node) -> str:
        """The canonical JSON text the record's derived id is made from (see ``identity``)."""
        return canonical_identity(self, record)

    def derive_id(self, record: Node) -> Id[Any]:
        """The derived id a record of an ``identity=`` type must have (the compiled fast path).

        Raises
        ------
        ValueError
            When the type has no identity or a value is not what its field declares (the message comes from the
            reference path, ``identity.derive_id_reference``, which the fast path hands such a record to).
        """
        deriver = self._derivers.get(type(record))
        return deriver(record) if deriver is not None else derive_id_reference(self, record)

    def complete(self, record: Node) -> Node:
        """Give a record its id: derive it for an ``identity=`` type; a random-id record is returned as is.

        Parameters
        ----------
        record : Node
            A record of a registered type.

        Returns
        -------
        Node
            The same record, or a copy with the derived id filled in.

        Raises
        ------
        IdentityDisagrees
            (a ``ValueError``) When the record already has an id that disagrees with the derived one.
        """
        number_of = self._number_derivers.get(type(record))
        if number_of is None:
            self.decl(type(record))  # the clear error for a type that is not registered
            return record
        number = number_of(record)
        current = record.id
        if current.int == number:  # the usual case (a record read from a file): nothing is made
            return record
        derived = Id.from_int(number, type(record))
        if current.assigned:
            raise IdentityDisagrees(f"{type(record).__qualname__}: id {current} disagrees with the derived id "
                                    f"{derived}", derived)
        copier = self._copiers.get(type(record))
        return copier(record, derived) if copier is not None else dataclasses.replace(record, id=derived)

    def check_id(self, record: Node) -> IdentityMismatch | None:
        """Check that a record's id is the one it must have.

        Returns
        -------
        IdentityMismatch | None
            A violation when an ``identity=`` type's id is not the derived one (including when it is
            unassigned) or a random-id type has no id; ``None`` when it is right.
        """
        decl = self.decl(type(record))
        if decl.identity:
            derived = self.derive_id(record)
            if record.id == derived:
                return None
            return IdentityMismatch(type(record), record.id, derived)
        if record.id.assigned:
            return None
        return IdentityMismatch(type(record), record.id, None)

    def check(self, record: Node) -> tuple[ConstraintBroken, ...]:
        """Check a registered record against its declared constraints (see ``check_record``)."""
        self.decl(type(record))
        return check_record(record)


def _id_copier(cls: type[Node]) -> Callable[[Any, Id[Any]], Any] | None:
    """A function that copies a record of ``cls`` with a new id, without running ``__init__`` again.

    ``dataclasses.replace`` builds the record again through ``__init__`` and ``__post_init__``, about twice as
    slow as copying the slots, and the copy only changes the id, which the record already checked. A type that
    defines its own ``__post_init__`` keeps ``replace`` (``None`` here), because that hook may mean to see
    every new record.

    Parameters
    ----------
    cls : type[Node]
        A node type.

    Returns
    -------
    Callable[[Any, Id[Any]], Any] | None
        ``copy(record, id)``, or ``None`` when ``replace`` must be used.
    """
    if cls.__post_init__ is not Node.__post_init__:
        return None
    names = tuple(each.name for each in dataclasses.fields(cls) if each.name != "id")

    def copy(record: Any, id: Id[Any]) -> Any:
        made = object.__new__(cls)
        for name in names:
            object.__setattr__(made, name, getattr(record, name))
        object.__setattr__(made, "id", id)
        return made

    return copy
