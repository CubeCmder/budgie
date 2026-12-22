"""``budgie.project.specs``: the codec of rule specs and limits in the category JSON interchange format."""
import json
from datetime import date
from decimal import Decimal
from unittest import TestCase

from budgie.ledger.records.rules import (
    AllOf, AmountConstraint, AnyOf, DateConstraint, Direction, KeywordSpec, MatchField, Not, RegexSpec,
)
from budgie.project import specs


def dumps(spec) -> str:
    """A spec as text, the way a file of the interchange format holds it."""
    return json.dumps(specs.to_data(spec), sort_keys=True)


def loads(text: str):
    """The spec a text describes (a ``ValueError`` when it describes none)."""
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("a rule spec must be a JSON object")
    return specs.from_data(data)


def dumps_constraints(constraints) -> str:
    """The limits of a rule as text, the way a file of the interchange format holds them."""
    return json.dumps(specs.constraints_to_data(constraints), sort_keys=True)


def loads_constraints(text: str):
    """The limits a text describes (a ``ValueError`` when it describes none)."""
    return specs.constraints_from_data(json.loads(text))


class TestSpecCodec(TestCase):
    specs = [
        RegexSpec("x"), RegexSpec("x", MatchField.DESCRIPTION), KeywordSpec("k"), KeywordSpec("k", 12.5),
        AllOf((RegexSpec("a"), KeywordSpec("b"))), AnyOf((RegexSpec("a"),)), Not(RegexSpec("a")), AllOf(()),
        AllOf((Not(AnyOf((KeywordSpec("deep"), AllOf((RegexSpec("deeper"),))))), RegexSpec("é"))),
    ]

    def test_every_kind_round_trips(self):
        for spec in self.specs:
            with self.subTest(spec):
                self.assertEqual(spec, loads(dumps(spec)))

    def test_all_of_and_any_of_are_not_confused(self):
        children = (RegexSpec("a"), RegexSpec("b"))
        self.assertIsInstance(loads(dumps(AllOf(children))), AllOf)
        self.assertIsInstance(loads(dumps(AnyOf(children))), AnyOf)
        self.assertNotEqual(dumps(AllOf(children)), dumps(AnyOf(children)))

    def test_equal_specs_give_equal_text(self):
        self.assertEqual(dumps(KeywordSpec("k", 5.0)), dumps(KeywordSpec("k", 5.0)))

    def test_every_written_spec_names_its_kind(self):
        self.assertEqual({"regex", "keyword", "all_of", "any_of", "not"}, {specs.to_data(s)["kind"] for s in self.specs})

    def test_bad_input_is_a_value_error(self):
        for text in ("[]", '{"kind": "nope"}', '{"pattern": "x"}', '{"kind": "regex"}', '{"kind": "all_of", "specs": 5}',
                     '{"kind": "regex", "pattern": "x", "field": "nowhere"}', "{oops"):
            with self.subTest(text):
                with self.assertRaises(ValueError):
                    loads(text)

    def test_a_spec_of_an_unknown_type_cannot_be_written(self):
        with self.assertRaises(TypeError):
            specs.to_data(object())      # type: ignore[arg-type]


class TestConstraintCodec(TestCase):
    limits = (
        (), (AmountConstraint(Decimal("788.42"), Decimal("788.42")),),
        (AmountConstraint(maximum=Decimal("0.10"), direction=Direction.INCOME), DateConstraint(weekdays=frozenset({6}))),
        (DateConstraint(days_of_month=frozenset({31}), start=date(2026, 1, 1)), DateConstraint(end=date(2026, 2, 28))),
    )

    def test_every_kind_round_trips(self):
        for limits in self.limits:
            with self.subTest(limits):
                self.assertEqual(limits, loads_constraints(dumps_constraints(limits)))

    def test_money_is_written_as_text_and_sets_in_sorted_order(self):
        data = specs.constraints_to_data((AmountConstraint(Decimal("788.42"), None, Direction.EXPENSE),
                                          DateConstraint(frozenset({4, 0}), frozenset({15, 1}))))
        self.assertEqual({"kind": "amount", "minimum": "788.42", "maximum": None, "direction": "expense"}, data[0])
        self.assertEqual([0, 4], data[1]["weekdays"])
        self.assertEqual([1, 15], data[1]["days_of_month"])

    def test_equal_limits_give_equal_text_whatever_the_set_order(self):
        a, b = DateConstraint(weekdays=frozenset({1, 2, 3})), DateConstraint(weekdays=frozenset({3, 2, 1}))
        self.assertEqual(dumps_constraints((a,)), dumps_constraints((b,)))

    def test_values_that_make_no_sense_are_value_errors(self):
        amount = {"kind": "amount", "minimum": "1", "maximum": None, "direction": "any"}
        date_limit = {"kind": "date", "weekdays": [], "days_of_month": [], "start": None, "end": None}
        broken = [
            "{oops", "{}", '"text"', "[5]", "[{}]",
            json.dumps([{"kind": "weather"}]),
            json.dumps([{"kind": "amount"}]),
            json.dumps([{**amount, "minimum": "abc"}]),
            json.dumps([{**amount, "maximum": "0.5"}]),
            json.dumps([{**amount, "direction": "sideways"}]),
            json.dumps([{**date_limit, "start": "yesterday"}]),
            json.dumps([{**date_limit, "weekdays": [9]}]),
            json.dumps([date_limit]),                     # a date limit that limits nothing
        ]
        self.assertEqual((AmountConstraint(Decimal(1)),), loads_constraints(json.dumps([amount])))   # the base case is sound
        for text in broken:
            with self.subTest(text), self.assertRaises(ValueError):
                loads_constraints(text)

    def test_a_limit_is_refused_where_a_spec_belongs(self):
        """Limits are not specs: written as a spec, or inside a combination, they are an unknown kind."""
        amount = {"kind": "amount", "minimum": "1", "maximum": None, "direction": "any"}
        for data in (amount, {"kind": "all_of", "specs": [amount]}, {"kind": "not", "spec": amount}):
            with self.subTest(data), self.assertRaises(ValueError):
                loads(json.dumps(data))

    def test_a_limit_of_an_unknown_type_cannot_be_written(self):
        with self.assertRaises(TypeError):
            specs.constraints_to_data((object(),))      # type: ignore[arg-type]
