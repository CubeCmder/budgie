"""A domain-agnostic graph kernel: declarations of node types, references, identity and constraints.

This package imports nothing from the rest of ``budgie``. Other packages import from ``budgie.graph`` only,
never from a private module (``budgie.graph._*``).
"""
from budgie.graph import constraints
from budgie.graph.constraints import (
    ClassConstraint, Constraint, FieldConstraint, exactly_one_of, non_blank, non_negative, ordered_before,
    positive,
)
from budgie.graph.constraints import range as in_range
from budgie.graph.edges import Edge, derive_edges
from budgie.graph.errors import SchemaError
from budgie.graph.fieldtypes import (
    EnumType, FieldType, FrozenSetType, OptionalType, RefType, ScalarType, TupleType, ValueType,
    ValueUnionType, parse_type,
)
from budgie.graph.ids import Id
from budgie.graph.nodes import (
    FieldDecl, KeyPart, Node, NodeDecl, UniqueKey, ValueDecl, describe_node, describe_value, field, node,
)
from budgie.graph.normalizers import NORMALIZERS, Norm, Normalizer, get_normalizer, norm
from budgie.graph.refs import OnDelete, Ref, ref
from budgie.graph.schema import Schema
from budgie.graph.validate import check_record
from budgie.graph.violations import Violation

__all__ = [
    "ClassConstraint", "Constraint", "Edge", "EnumType", "FieldConstraint", "FieldDecl", "FieldType",
    "FrozenSetType", "Id", "KeyPart", "NORMALIZERS", "Node", "NodeDecl", "Norm", "Normalizer", "OnDelete",
    "OptionalType", "Ref", "RefType", "ScalarType", "Schema", "SchemaError", "TupleType", "UniqueKey",
    "ValueDecl", "ValueType", "ValueUnionType", "Violation", "check_record", "constraints", "derive_edges",
    "describe_node", "describe_value", "exactly_one_of", "field", "get_normalizer", "in_range", "node",
    "non_blank", "non_negative", "norm", "ordered_before", "parse_type", "positive", "ref",
]
