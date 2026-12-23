"""The public surface of ``budgie.graph``: exactly ``__all__``, nothing private in it, private helpers private."""
import pkgutil
from unittest import TestCase

import budgie.graph as kernel

#: The public API. Adding or removing a name is a decision: change this list in the same commit.
PUBLIC = frozenset("""
Blocker CacheInfo Change ClassConstraint CommitRejected ConflictingWrites Constraint ConstraintBroken DataCode
DeletePlan DeleteRestricted Delta Derived DuplicateKey Edge EdgeHandle EdgeRef EnumType FieldConstraint FieldDecl
FieldType FrozenSetType Graph Id IdentityMismatch IdReused Index KernelViolation KeyPart NORMALIZERS Node NodeDecl
Norm Normalize Normalizer OnDelete OptionalType Ref ReferenceCycle ReferenceDangling ReferenceInvalid
ReferenceMissing ReferenceWrongType RefType Removal RuleBroken ScalarType Schema SchemaError TupleType Tx TypeDelta
TypeUnknown UniqueKey Unlink ValueDecl ValueType ValueUnionType Violation ViolationCode WriteConflict check_record constraints derive_edges derived describe_node
describe_value diff edge exactly_one_of field get_normalizer in_range node non_blank non_negative norm
ordered_before parse_type positive ref
""".split())


class TestPublicSurface(TestCase):
    def test_all_is_exactly_the_documented_api(self):
        self.assertEqual(set(kernel.__all__), PUBLIC)
        self.assertEqual(len(kernel.__all__), len(set(kernel.__all__)), "a name is listed twice")

    def test_every_name_resolves_and_none_is_private(self):
        for name in kernel.__all__:
            with self.subTest(name=name):
                self.assertFalse(name.startswith("_"))
                self.assertTrue(hasattr(kernel, name))

    def test_nothing_exported_is_defined_in_a_private_module(self):
        for name in kernel.__all__:
            origin = getattr(getattr(kernel, name), "__module__", "") or ""
            with self.subTest(name=name):
                self.assertNotIn("._", origin)

    def test_the_helper_modules_are_private_by_name(self):
        private = {m.name for m in pkgutil.iter_modules(kernel.__path__) if m.name.startswith("_")}
        self.assertEqual(private, {"_buckets", "_checks", "_components", "_plans", "_queries"})

    def test_the_graph_has_every_primitive_of_the_design(self):
        graph_methods = [n for n in vars(kernel.Graph) if not n.startswith("_")]
        for name in ("find", "ancestors", "descendants", "referrers", "where", "get", "has", "all", "count",
                     "resolve", "plan_delete", "plan_deletes", "begin", "commit", "verify_index", "index"):
            self.assertIn(name, graph_methods)
