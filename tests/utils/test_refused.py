"""``Refused``: the one exception of everything the application declines to do, and the protocol of its violations."""
import dataclasses
import typing
from enum import Enum
from unittest import TestCase

from budgie.ledger import violations as ledger_violations
from budgie.ledger.violations import Dangling, LedgerRefused, RecordMissing
from budgie.project import violations as project_violations
from budgie.project.file import ProjectError
from budgie.session.session import PreviewStale, StaleStateError
from budgie.utils.errors import PlanStale, PlannedWork, Refused, StaleCode, StalePlanError, Violation
from uuid import UUID


def sample(cls: type) -> object:
    """An instance of a violation class, with every field given something of its type."""
    given: dict[str, object] = {}
    hints = typing.get_type_hints(cls)
    for field in dataclasses.fields(cls):
        hint = hints[field.name]
        origin = typing.get_origin(hint)
        if field.default is not dataclasses.MISSING:
            continue
        if origin is tuple or hint is tuple:
            given[field.name] = ()
        elif hint is str:
            given[field.name] = "x"
        elif hint is int:
            given[field.name] = 1
        elif hint is UUID or hint is type:
            given[field.name] = UUID(int=1) if hint is UUID else object
        elif hint is bool:
            given[field.name] = False
        elif isinstance(hint, type) and issubclass(hint, Enum):
            given[field.name] = next(iter(hint))
        else:
            given[field.name] = None
    return cls(**given)


class TestTheProtocol(TestCase):
    def test_every_violation_of_the_application_has_a_code_and_a_sentence(self):
        every = [*(getattr(ledger_violations, name) for name in ("AccountNameTaken", "CategoryNameTaken",
                  "RecordMissing", "CategoryTooDeep", "RecordInvalid", "KeyTaken", "ReferenceLoop", "DeleteBlocked",
                  "GoalInvalid", "AmountLimitInvalid", "DateLimitInvalid", "ConfidenceOutOfRange",
                  "TimestampNotAware")),
                 *(getattr(project_violations, name) for name in project_violations.__all__ if name != "ProjectCode"),
                 PlanStale, PreviewStale]
        for cls in every:
            with self.subTest(cls=cls.__name__):
                made = sample(cls)
                self.assertIsInstance(made, Violation)
                self.assertIsInstance(made.code, Enum)
                self.assertIsInstance(made.render(), str)
                self.assertTrue(made.render())

    def test_codes_of_one_layer_are_unique(self):
        for module, code in ((ledger_violations, ledger_violations.LedgerCode),
                             (project_violations, project_violations.ProjectCode)):
            classes = [obj for obj in vars(module).values()
                       if dataclasses.is_dataclass(obj) and obj.__module__ == module.__name__]
            codes = [obj.code for obj in classes]
            with self.subTest(module=module.__name__):
                self.assertEqual(len(codes), len(set(codes)))
                self.assertTrue(set(codes) <= set(code))


class TestRefused(TestCase):
    def test_the_text_is_the_sentences_joined(self):
        error = Refused([PlanStale(PlannedWork.IMPORT), PreviewStale()])
        self.assertEqual(str(error), "the ledger changed since this import was planned; plan it again; "
                                     "State changed since this preview was computed; preview again.")
        self.assertEqual([v.code for v in error.violations], [StaleCode.PLAN_STALE, PreviewStale.code])

    def test_a_refusal_with_nothing_to_say_is_a_bug(self):
        with self.assertRaises(ValueError):
            Refused([])

    def test_every_kind_of_refusal_is_one_except_clause(self):
        refusals = [
            LedgerRefused([RecordMissing(Dangling.ACCOUNT_OWNER, ())]),
            StalePlanError(PlannedWork.CATEGORIZATION),
            StaleStateError(),
            ProjectError([project_violations.FileRefused("locked")]),
        ]
        for error in refusals:
            with self.subTest(error=type(error).__name__):
                with self.assertRaises(Refused) as caught:
                    raise error
                self.assertEqual(str(caught.exception), "; ".join(v.render() for v in error.violations))

    def test_the_old_classes_are_still_what_their_callers_catch(self):
        self.assertTrue(issubclass(LedgerRefused, ValueError))
        self.assertTrue(issubclass(StalePlanError, RuntimeError))
        self.assertTrue(issubclass(StaleStateError, RuntimeError))
        self.assertFalse(issubclass(ProjectError, (ValueError, RuntimeError)))

    def test_the_words_of_a_stale_plan_are_the_words_it_always_had(self):
        self.assertEqual(str(StalePlanError(PlannedWork.IMPORT)),
                         "the ledger changed since this import was planned; plan it again")
        self.assertEqual(str(StalePlanError(PlannedWork.CATEGORY_UPDATE)),
                         "the ledger changed since this update was planned; plan it again")
        self.assertEqual(str(StalePlanError(PlannedWork.CATEGORIZATION)),
                         "the ledger changed since this categorization run was computed; run it again")
        self.assertEqual(str(StaleStateError()), "State changed since this preview was computed; preview again.")
