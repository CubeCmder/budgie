"""The violations of the application layer follow the one protocol, and say their facts."""
from __future__ import annotations

from dataclasses import fields, is_dataclass
from enum import Enum
from pathlib import Path
from unittest import TestCase
from uuid import uuid4

from budgie.app import violations
from budgie.app.violations import (
    ALL, AppCode, FileUnusable, GoalNotAvailable, GroupNameTaken, NoProjectOpen, PersonNameTaken, PersonOwnsAccounts,
    RecordGone, RecordKind,
)
from budgie.utils.errors import Refused, Violation

SAMPLES = (
    NoProjectOpen(), FileUnusable(Path("/x/p.budgie"), "denied"), PersonNameTaken("Ana", " ANA"),
    GroupNameTaken("Trip", "trip"), RecordGone(RecordKind.GROUP, uuid4()), PersonOwnsAccounts("Ana", 2),
    GoalNotAvailable("Transfer > Card payment"),
)


class TestProtocol(TestCase):
    def test_every_violation_of_the_module_is_sampled(self):
        self.assertEqual(set(ALL), {type(each) for each in SAMPLES})
        declared = {cls for cls in vars(violations).values()
                    if isinstance(cls, type) and is_dataclass(cls) and cls.__module__ == violations.__name__}
        self.assertEqual(declared, set(ALL))

    def test_each_one_follows_the_protocol_with_a_code_of_its_own(self):
        codes = []
        for each in SAMPLES:
            with self.subTest(type(each).__name__):
                self.assertIsInstance(each, Violation)
                self.assertIsInstance(each.code, AppCode)
                self.assertIsInstance(each.render(), str)
                codes.append(each.code)
        self.assertEqual(len(codes), len(set(codes)))
        self.assertEqual(set(AppCode), set(codes))

    def test_a_sentence_is_made_of_the_fields_alone(self):
        """``render`` reads only the violation's own fields: the same facts give the same sentence, whatever else exists."""
        for each in SAMPLES:
            with self.subTest(type(each).__name__):
                again = type(each)(*(getattr(each, f.name) for f in fields(each)))
                self.assertEqual(each, again)
                self.assertEqual(each.render(), again.render())

    def test_the_sentences(self):
        self.assertEqual("No project is open", NoProjectOpen().render())
        self.assertEqual("There is already a person called 'Ana' ('  ANA' is the same name: case and the spaces around a "
                         "name do not count)", PersonNameTaken("Ana", "  ANA").render())
        self.assertEqual("There is already a group called 'Trip'", GroupNameTaken("Trip", "Trip").render())
        self.assertEqual("'Ana' still owns 1 account; reassign or delete them first", PersonOwnsAccounts("Ana", 1).render())
        self.assertIn("2 accounts", PersonOwnsAccounts("Ana", 2).render())
        self.assertEqual("'Transfer > Card payment' takes no goal: only expense, income and savings categories do",
                         GoalNotAvailable("Transfer > Card payment").render())

    def test_a_refusal_renders_its_violations_for_the_one_handler_at_the_top(self):
        error = Refused([NoProjectOpen(), RecordGone(RecordKind.RULE, uuid4())])
        self.assertEqual("No project is open; This rule no longer exists", str(error))
        self.assertIsInstance(AppCode.NO_PROJECT_OPEN, Enum)
