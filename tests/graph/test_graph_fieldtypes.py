"""The closed type model: annotation -> tree, and what is refused."""
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from unittest import TestCase
from uuid import UUID

from budgie.graph import (
    EnumType, FrozenSetType, Node, OptionalType, Ref, RefType, ScalarType, SchemaError, TupleType, ValueType,
    ValueUnionType, parse_type,
)
from budgie.graph import fieldtypes as ft
from budgie.graph.fieldtypes import ScalarKind


class Color(Enum):
    RED = 1


class Other(Enum):
    BLUE = 1


class A(Node): ...
class B(Node): ...


@dataclass(frozen=True)
class V:
    x: int


@dataclass(frozen=True)
class W:
    y: str


@dataclass
class Mutable:
    x: int


type Bucket = Ref[A] | Color
type Pair = V | W


def parse(hint, **kwargs):
    return parse_type(hint, "T.f", **kwargs)


class TestParse(TestCase):
    def test_scalars(self):
        for hint, kind in ((str, ScalarKind.STR), (int, ScalarKind.INT), (float, ScalarKind.FLOAT),
                           (bool, ScalarKind.BOOL), (Decimal, ScalarKind.DECIMAL), (datetime, ScalarKind.DATETIME),
                           (date, ScalarKind.DATE), (UUID, ScalarKind.UUID), (None, ScalarKind.NONE)):
            with self.subTest(kind=kind):
                self.assertEqual(parse(hint), ScalarType(kind))

    def test_bool_is_not_int_and_datetime_is_not_date(self):
        self.assertNotEqual(parse(bool), parse(int))
        self.assertNotEqual(parse(datetime), parse(date))

    def test_references(self):
        self.assertEqual(parse(Ref[A]), RefType((A,), ()))
        self.assertFalse(parse(Ref[A]).is_union)
        self.assertEqual(parse(Ref[A] | Ref[B]), RefType((A, B), ()))
        self.assertTrue(parse(Ref[A] | Ref[B]).is_union)
        self.assertEqual(parse(Ref[A] | Color), RefType((A,), (Color,)))
        self.assertTrue(parse(Ref[A] | Color).is_union)
        self.assertEqual(parse(Ref[A] | Ref[B] | Color), RefType((A, B), (Color,)))

    def test_a_type_alias_for_a_union_is_expanded(self):
        self.assertEqual(parse(Bucket), RefType((A,), (Color,)))
        self.assertEqual(parse(Bucket | None), OptionalType(RefType((A,), (Color,))))

    def test_optional(self):
        self.assertEqual(parse(Ref[A] | None), OptionalType(RefType((A,), ())))
        self.assertEqual(parse(str | None), OptionalType(ScalarType(ScalarKind.STR)))
        self.assertEqual(parse(Color | None), OptionalType(EnumType(Color)))
        self.assertEqual(parse(None | int), OptionalType(ScalarType(ScalarKind.INT)))

    def test_enum_and_values(self):
        self.assertEqual(parse(Color), EnumType(Color))
        self.assertEqual(parse(V), ValueType(V))
        self.assertEqual(parse(V | W), ValueUnionType((V, W)))
        self.assertEqual(parse(Pair), ValueUnionType((V, W)))
        self.assertEqual(parse(Pair | None), OptionalType(ValueUnionType((V, W))))

    def test_collections(self):
        self.assertEqual(parse(tuple[str, ...]), TupleType(ScalarType(ScalarKind.STR)))
        self.assertEqual(parse(tuple[Ref[A], ...]), TupleType(RefType((A,), ())))
        self.assertEqual(parse(frozenset[Ref[A]]), FrozenSetType(RefType((A,), ())))
        self.assertEqual(parse(tuple[Pair, ...]), TupleType(ValueUnionType((V, W))))
        self.assertEqual(parse(tuple[Ref[A], ...] | None), OptionalType(TupleType(RefType((A,), ()))))
        self.assertEqual(parse(frozenset[Ref[A] | Ref[B]]), FrozenSetType(RefType((A, B), ())))

    def test_helpers_find_what_a_type_uses(self):
        tree = parse(tuple[Ref[A] | Color, ...] | None)
        self.assertEqual(ft.nodes_in(tree), (A,))
        self.assertEqual(ft.enums_in(tree), (Color,))
        self.assertTrue(ft.contains_ref(tree))
        self.assertEqual(ft.values_in(parse(tuple[Pair, ...])), (V, W))
        self.assertFalse(ft.contains_ref(parse(tuple[str, ...])))
        self.assertEqual(ft.unwrap_optional(parse(int | None)), (ScalarType(ScalarKind.INT), True))
        self.assertEqual(ft.unwrap_optional(parse(int)), (ScalarType(ScalarKind.INT), False))


class TestRefusals(TestCase):
    def refused(self, hint, text, **kwargs):
        with self.assertRaises(SchemaError) as caught:
            parse(hint, **kwargs)
        self.assertIn("T.f", str(caught.exception))  # names the class and field
        self.assertRegex(str(caught.exception), text)

    def test_open_or_mutable_types(self):
        for hint in (list[int], set[int], dict[str, int], bytes, object, complex, int | str, str | float):
            with self.subTest(hint=hint):
                with self.assertRaises(SchemaError):
                    parse(hint)

    def test_bare_or_fixed_collections(self):
        self.refused(tuple, "tuple")
        self.refused(tuple[int, str], "tuple")
        self.refused(tuple[int], "tuple")
        self.refused(frozenset, "frozenset")

    def test_collections_of_optional_or_collections(self):
        self.refused(tuple[int | None, ...], "optional")
        self.refused(tuple[tuple[int, ...], ...], "collection of collections")

    def test_a_mutable_value_type(self):
        self.refused(Mutable, "frozen")

    def test_a_node_class_must_be_held_by_reference(self):
        self.refused(A, r"Ref\[A\]")

    def test_mixed_unions(self):
        self.refused(Ref[A] | int, "combined only")
        self.refused(Ref[A] | V, "combined only")
        self.refused(V | int, "cannot be combined")
        self.refused(Color | Other, "cannot be combined")
        self.refused(Color | int, "cannot be combined")

    def test_a_reference_is_refused_inside_a_value_type(self):
        self.refused(Ref[A], "holds no references", allow_refs=False)
        self.refused(tuple[Ref[A], ...], "holds no references", allow_refs=False)
        self.assertEqual(parse(tuple[str, ...], allow_refs=False), TupleType(ScalarType(ScalarKind.STR)))

    def test_ref_needs_a_class(self):
        self.refused(Ref["A"], "node class")
