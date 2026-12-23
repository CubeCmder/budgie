"""The closed vocabulary of constraints and the record check."""
from datetime import date
from decimal import Decimal
from unittest import TestCase

from budgie.graph import (
    ConstraintBroken,
    Node, SchemaError, check_record, constraints, describe_node, exactly_one_of, field, in_range, node,
    non_blank, non_negative, ordered_before, positive,
)
from budgie.graph.constraints import constraint_from_data
from graph_testmodel import AmountLimit, RegexSpec, Rule, build_schema


@node
class Priced(Node):
    amount: Decimal = field(check=positive, default=Decimal(1))
    tip: Decimal | None = field(check=non_negative, default=None)
    label: str = field(check=non_blank, default="x")
    stars: int = field(check=in_range(1, 5), default=3)
    start: date | None = field(check=ordered_before("stop"), default=None)
    stop: date | None = None


@node
class Either(Node, checks=[exactly_one_of("category_id", "group_id")]):
    category_id: int | None = None
    group_id: int | None = None


def failed(record) -> set[tuple[str | None, str]]:
    """(field, constraint name) of every violation."""
    return {(v.field, v.constraint) for v in check_record(record)}


class TestFieldConstraints(TestCase):
    def test_a_valid_record_has_no_violation(self):
        self.assertEqual(check_record(Priced()), ())

    def test_positive_refuses_zero_negative_and_nan(self):
        for bad in (Decimal(0), Decimal(-1), Decimal("NaN")):
            with self.subTest(bad=bad):
                self.assertEqual(failed(Priced(amount=bad)), {("amount", "positive")})

    def test_non_negative_allows_zero_and_ignores_none(self):
        self.assertEqual(check_record(Priced(tip=Decimal(0))), ())
        self.assertEqual(failed(Priced(tip=Decimal(-1))), {("tip", "non_negative")})

    def test_non_blank_refuses_spaces_only(self):
        self.assertEqual(failed(Priced(label="   ")), {("label", "non_blank")})
        self.assertEqual(failed(Priced(label="")), {("label", "non_blank")})
        self.assertEqual(check_record(Priced(label=" a ")), ())

    def test_range_is_inclusive(self):
        for good in (1, 5):
            self.assertEqual(check_record(Priced(stars=good)), ())
        for bad in (0, 6):
            self.assertEqual(failed(Priced(stars=bad)), {("stars", "range")})

    def test_ordered_before_compares_when_both_are_set(self):
        self.assertEqual(check_record(Priced(start=date(2026, 1, 2), stop=date(2026, 1, 2))), ())
        self.assertEqual(check_record(Priced(start=date(2026, 1, 2))), ())
        self.assertEqual(failed(Priced(start=date(2026, 1, 3), stop=date(2026, 1, 2))),
                         {("start", "ordered_before")})

    def test_a_violation_is_structured(self):
        record = Priced(amount=Decimal(-2))
        (violation,) = check_record(record)
        self.assertIsInstance(violation, ConstraintBroken)
        self.assertEqual((violation.node_type, violation.id, violation.field, violation.constraint),
                         (Priced, record.id, "amount", "positive"))
        self.assertIn("-2", violation.detail)
        self.assertEqual(violation.render(), f"Priced.amount {violation.detail}")

    def test_several_violations_come_in_a_stable_order(self):
        record = Priced(amount=Decimal(0), label=" ", stars=9)
        self.assertEqual([v.field for v in check_record(record)], ["amount", "label", "stars"])

    def test_the_value_types_inside_a_record_are_checked_with_a_path(self):
        rule = Rule(None, RegexSpec("  "), (AmountLimit(Decimal(1), Decimal(2)),
                                           AmountLimit(Decimal(5), Decimal(2))))
        self.assertEqual(failed(rule), {("spec.pattern", "non_blank"), ("limits[1].minimum", "ordered_before")})

    def test_a_clean_value_union_record_passes(self):
        self.assertEqual(check_record(Rule(None, RegexSpec("a"))), ())


class TestClassConstraint(TestCase):
    def test_exactly_one_of(self):
        self.assertEqual(check_record(Either(category_id=1)), ())
        self.assertEqual(check_record(Either(group_id=1)), ())
        for bad in (Either(), Either(category_id=1, group_id=2)):
            with self.subTest(bad=bad):
                (violation,) = check_record(bad)
                self.assertEqual((violation.field, violation.constraint), (None, "exactly_one_of"))

    def test_it_needs_two_distinct_names(self):
        for names in (("a",), ("a", "a")):
            with self.subTest(names=names), self.assertRaises(ValueError):
                exactly_one_of(*names)


class TestDeclarationErrors(TestCase):
    def test_a_numeric_constraint_on_text_names_the_class_and_field(self):
        @node
        class Bad(Node):
            label: str = field(check=positive)

        with self.assertRaisesRegex(SchemaError, r"Bad.label: positive applies to"):
            describe_node(Bad)

    def test_ordered_before_needs_a_sibling_of_the_same_type(self):
        @node
        class Missing(Node):
            low: int = field(check=ordered_before("high"), default=0)

        @node
        class Mixed(Node):
            low: int = field(check=ordered_before("high"), default=0)
            high: str = ""

        for cls, text in ((Missing, "names a field the class lacks"), (Mixed, "different types")):
            with self.subTest(cls=cls.__name__), self.assertRaisesRegex(SchemaError, text):
                describe_node(cls)

    def test_a_class_constraint_must_name_fields(self):
        @node
        class Bad(Node, checks=[exactly_one_of("a", "nope")]):
            a: int | None = None

        with self.assertRaisesRegex(SchemaError, "'nope'"):
            describe_node(Bad)

    def test_a_class_constraint_is_not_a_field_check(self):
        with self.assertRaises(TypeError):
            field(check=exactly_one_of("a", "b"))  # type: ignore[arg-type]

    def test_only_constraints_are_accepted(self):
        with self.assertRaises(TypeError):
            field(check=lambda value: True)  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            @node
            class Bad(Node, checks=[lambda record: True]):  # type: ignore[list-item]
                a: int = 0

    def test_range_bounds(self):
        with self.assertRaises(ValueError):
            in_range(5, 1)
        with self.assertRaises(TypeError):
            in_range("a", 1)  # type: ignore[arg-type]


class TestVocabularyData(TestCase):
    def test_every_constraint_has_a_stable_name_and_version(self):
        for each in (positive, non_negative, non_blank, in_range(1, 2), ordered_before("b"),
                     exactly_one_of("a", "b")):
            with self.subTest(name=each.name):
                data = each.to_data()
                self.assertEqual((data["name"], data["version"]), (each.name, 1))
                self.assertEqual(constraint_from_data(data), each)

    def test_decimal_bounds_survive_the_manifest_form(self):
        each = in_range(Decimal("0.10"), Decimal("9.99"))
        self.assertEqual(each.to_data()["params"], {"lo": "0.10", "hi": "9.99"})
        self.assertEqual(constraint_from_data(each.to_data()), each)

    def test_an_unknown_name_or_version_is_refused(self):
        with self.assertRaises(ValueError):
            constraint_from_data({"name": "nope", "version": 1, "params": {}})
        with self.assertRaises(ValueError):
            constraint_from_data({"name": "positive", "version": 2, "params": {}})

    def test_the_schema_reports_a_record_through_check(self):
        schema = build_schema()
        record = Rule(None, RegexSpec(" "))
        self.assertEqual({(v.field, v.constraint) for v in schema.check(record)}, {("spec.pattern", "non_blank")})
