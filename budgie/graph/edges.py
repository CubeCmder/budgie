"""References as edges, with the delete policy derived from the field (design 3.4)."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from budgie.graph import fieldtypes as ft
from budgie.graph.errors import SchemaError
from budgie.graph.nodes import NodeDecl
from budgie.graph.refs import OnDelete


@dataclass(frozen=True, slots=True)
class Edge:
    """One reference field of a node type, with what happens to it when its target is deleted.

    Attributes
    ----------
    source : type
        The node type that holds the field.
    field : str
        The field name.
    targets : tuple[type, ...]
        The node types the field may point at.
    enums : tuple[type[Enum], ...]
        Enums whose members the field may hold in place of a node (they are never deleted).
    optional : bool
        The field may be ``None``.
    many : bool
        The field is a collection of references (``tuple`` or ``frozenset``).
    in_identity : bool
        The field is part of the source's ``identity=``: the node *is* partly its target.
    policy : OnDelete
        What a delete of a target does to the source record.
    overridden : bool
        The policy came from ``ref(on_delete=...)`` and not from the derivation.
    """

    source: type
    field: str
    targets: tuple[type, ...]
    enums: tuple[type[Enum], ...]
    optional: bool
    many: bool
    in_identity: bool
    policy: OnDelete
    overridden: bool

    @property
    def silent(self) -> bool:
        """True when the delete question does not list the source: it is a part of the target."""
        return self.in_identity

    @property
    def is_union(self) -> bool:
        """True when the stored reference must say its kind."""
        return len(self.targets) + len(self.enums) > 1


def derive_edges(decl: NodeDecl) -> tuple[Edge, ...]:
    """Find the reference fields of a node type and derive each one's delete policy.

    The rule: part of ``identity=`` cascades (silently); a required field cascades; an optional field or
    a collection unlinks. ``ref(on_delete=...)`` overrides it with ``CASCADE`` or ``RESTRICT``; ``UNLINK``
    is accepted only where it is already the derived policy (an optional field or a collection).

    Parameters
    ----------
    decl : NodeDecl
        The declaration of the node type.

    Returns
    -------
    tuple[Edge, ...]
        One edge per field that holds a reference, in declaration order.

    Raises
    ------
    SchemaError
        When an override is invalid: ``UNLINK`` on a required field, or anything but ``CASCADE`` on an
        identity field.
    """
    edges: list[Edge] = []
    for each in decl.fields:
        outer, optional = ft.unwrap_optional(each.type)
        many = isinstance(outer, ft.TupleType | ft.FrozenSetType)
        target = outer.item if isinstance(outer, ft.TupleType | ft.FrozenSetType) else outer
        if not isinstance(target, ft.RefType):
            continue
        where = f"{decl.cls.__qualname__}.{each.name}"
        in_identity = each.name in decl.identity
        policy = _derived_policy(in_identity, optional or many)
        declared = each.on_delete
        if declared is not None:
            if in_identity and declared is not OnDelete.CASCADE:
                raise SchemaError(f"{where}: an identity field always cascades; {declared.name} is not allowed")
            if declared is OnDelete.UNLINK and not (optional or many):
                raise SchemaError(f"{where}: UNLINK needs an optional field or a collection; a required "
                                  f"reference cannot be unlinked")
            policy = declared
        edges.append(Edge(decl.cls, each.name, target.nodes, target.enums, optional, many, in_identity,
                          policy, declared is not None))
    return tuple(edges)


def _derived_policy(in_identity: bool, optional_or_many: bool) -> OnDelete:
    """The policy that follows from the field alone."""
    if in_identity:
        return OnDelete.CASCADE
    return OnDelete.UNLINK if optional_or_many else OnDelete.CASCADE
