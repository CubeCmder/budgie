"""A domain-agnostic graph kernel: declarations, the immutable graph, transactions, deltas and the index.

This package imports nothing from the rest of ``budgie``. Other packages import from ``budgie.graph`` only,
never from a private module (``budgie.graph._*``).

``__all__`` is the public API and nothing else. The public submodules (``index``, ``delete``, ``delta``,
``fieldtypes``, ``identity`` ...) also hold helpers for the kernel's own use and for the encoding and migration
code of phase 2 that lives inside this package (``IndexBuilder``, ``rebuild``, ``plan_deletes``,
``delta_from_pairs``, ``walk``, ``compile_deriver`` ...); code outside the package does not use them.
"""
from budgie.graph import constraints
from budgie.graph.constraints import (
    ClassConstraint, Constraint, FieldConstraint, exactly_one_of, non_blank, non_negative, ordered_before,
    positive,
)
from budgie.graph.constraints import range as in_range
from budgie.graph.edges import Edge, EdgeHandle, EdgeRef, derive_edges, edge
from budgie.graph.delete import Blocker, DeletePlan, Removal, Unlink
from budgie.graph.derived import CacheInfo, Derived, derived
from budgie.graph.delta import Change, Delta, TypeDelta
from budgie.graph.diff import diff
from budgie.graph.errors import CommitRejected, SchemaError
from budgie.graph.fieldtypes import (
    EnumType, FieldType, FrozenSetType, OptionalType, RefType, ScalarType, TupleType, ValueType,
    ValueUnionType, parse_type,
)
from budgie.graph.graph import Graph, Tx
from budgie.graph.ids import Id
from budgie.graph.index import Index
from budgie.graph.nodes import (
    FieldDecl, KeyPart, Node, NodeDecl, UniqueKey, ValueDecl, describe_node, describe_value, field, node,
)
from budgie.graph.normalizers import NORMALIZERS, Norm, Normalize, Normalizer, get_normalizer, norm
from budgie.graph.refs import OnDelete, Ref, ref
from budgie.graph.schema import Schema
from budgie.graph.validate import check_record
from budgie.graph.violations import (
    ConflictingWrites, ConstraintBroken, DataCode, DeleteRestricted, DuplicateKey, IdentityMismatch, IdReused,
    KernelViolation, ReferenceCycle, ReferenceDangling, ReferenceInvalid, ReferenceMissing, ReferenceWrongType,
    RuleBroken, TypeUnknown, Violation, ViolationCode, WriteConflict,
)

__all__ = [
    "Blocker", "CacheInfo", "Change", "ClassConstraint", "CommitRejected", "ConflictingWrites",
    "ConstraintBroken", "Constraint", "DataCode", "DeletePlan", "DeleteRestricted", "Delta", "Derived",
    "DuplicateKey", "Edge", "EdgeHandle", "EdgeRef", "EnumType", "FieldConstraint", "FieldDecl",
    "FieldType", "FrozenSetType", "Graph", "Id", "IdentityMismatch", "IdReused", "Index", "KernelViolation",
    "KeyPart", "NORMALIZERS", "Node", "NodeDecl",
    "Norm", "Normalize", "Normalizer", "OnDelete", "OptionalType", "Ref", "ReferenceCycle", "ReferenceDangling",
    "ReferenceInvalid", "ReferenceMissing", "ReferenceWrongType", "RefType", "Removal", "RuleBroken",
    "ScalarType", "Schema", "SchemaError", "TupleType", "Tx", "TypeDelta", "TypeUnknown", "UniqueKey", "Unlink",
    "ValueDecl", "ValueType", "ValueUnionType", "Violation", "ViolationCode", "WriteConflict", "check_record", "constraints", "derive_edges", "derived",
    "describe_node", "describe_value", "diff", "edge", "exactly_one_of", "field", "get_normalizer",
    "in_range", "node", "non_blank", "non_negative", "norm", "ordered_before", "parse_type", "positive",
    "ref",
]
