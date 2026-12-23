"""The ledger's violations: the translation of every kernel primitive, what each says, and that none leaves the ledger."""
import gc
import typing
import weakref
from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from unittest import TestCase
from uuid import UUID, uuid4

from budgie.graph import (
    CommitRejected, ConflictingWrites, ConstraintBroken, DataCode, DeleteRestricted, DuplicateKey, Graph,
    IdentityMismatch, IdReused, KernelViolation, ReferenceCycle, ReferenceDangling, ReferenceInvalid,
    ReferenceMissing, ReferenceWrongType, RuleBroken, TypeUnknown, Violation as KernelViolationBase, WriteConflict,
)
from budgie.graph.encoding import codec_of
from budgie.ledger.ids import Id
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord
from budgie.ledger.records.goals import GoalRecord, GoalUnit
from budgie.ledger.records.person import PersonRecord
from budgie.ledger.records.rules import AmountConstraint, DateConstraint, Direction, KeywordSpec, RuleRecord
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.refusals import translate
from budgie.ledger.schema import BUDGIE
from budgie.ledger.state import LedgerState
from budgie.ledger.violations import (
    AccountNameTaken, AmountLimitInvalid, AmountProblem, CategoryNameTaken, Dangling, DateLimitInvalid, DateProblem,
    DeleteBlocked, GoalInvalid, GoalProblem, KeyTaken, LedgerRefused, LedgerMisused, LevelInconsistent, RecordInvalid,
    RecordMissing, ReferenceLoop, RootNotAKind, TimestampNotAware,
)
from budgie.utils.errors import Refused, Violation

ANA = PersonRecord(uuid4(), "Ana", "#1D9E75")


def account(name: str, owner: PersonRecord | None = ANA) -> AccountRecord:
    return AccountRecord(uuid4(), name, AccountType.CHECKING, owner_id=owner.id if owner else None)


def root(name: str) -> CategoryRecord:
    return CategoryRecord(uuid4(), name, CategoryLevel.One)


class TestTranslationIsTotal(TestCase):
    """``translate`` has an answer for every class of the kernel's closed union, and none of them is a kernel object."""

    def sample(self, cls: type) -> KernelViolation:
        some, other = UUID(int=1), UUID(int=2)
        return {
            ConstraintBroken: ConstraintBroken(AccountRecord, some, "name", "non_blank", "must not be blank"),
            ReferenceMissing: ReferenceMissing(AccountRecord, some, "owner_id"),
            ReferenceDangling: ReferenceDangling(AccountRecord, some, "owner_id", other),
            ReferenceWrongType: ReferenceWrongType(AccountRecord, some, "owner_id", other, CategoryRecord),
            ReferenceInvalid: ReferenceInvalid(AccountRecord, some, "owner_id", "nope"),
            DuplicateKey: DuplicateKey(RuleRecord, some, ("category_id",), "k", (some,), (other,)),
            ReferenceCycle: ReferenceCycle(CategoryRecord, some, "parent_id", (some, other)),
            DeleteRestricted: DeleteRestricted(AccountRecord, some, "owner_id", other),
            IdentityMismatch: IdentityMismatch(AccountRecord, some, other),
            IdReused: IdReused(AccountRecord, some, CategoryRecord),
            ConflictingWrites: ConflictingWrites(AccountRecord, some, WriteConflict.PUT_AND_DELETE),
            TypeUnknown: TypeUnknown(AccountRecord, some),
            RuleBroken: LevelInconsistent(CategoryRecord, some, 3),
        }[cls]

    def test_every_class_of_the_union_is_translated_into_a_violation_of_the_ledger(self):
        for cls in typing.get_args(KernelViolation):
            with self.subTest(cls=cls.__name__):
                missing: dict[Dangling, set[UUID]] = {}
                if cls.is_misuse:           # a bug, not something to say to a person
                    with self.assertRaises(LedgerMisused):
                        translate(self.sample(cls), Graph.empty(BUDGIE), {}, missing)
                    continue
                said = translate(self.sample(cls), Graph.empty(BUDGIE), {}, missing)
                if said is None:    # a reference to nothing is gathered, to be said together by its kind
                    self.assertIn(cls, (ReferenceDangling, ReferenceWrongType))
                    self.assertEqual(missing, {Dangling.ACCOUNT_OWNER: {UUID(int=2)}})
                    continue
                self.assertIsInstance(said, Violation)
                self.assertIsInstance(said.render(), str)

    def test_a_kernel_violation_never_comes_out_of_a_refusal(self):
        for cls in (ConstraintBroken, ReferenceMissing, ReferenceInvalid, ReferenceCycle, DeleteRestricted,
                    DuplicateKey):
            with self.subTest(cls=cls.__name__):
                said = translate(self.sample(cls), Graph.empty(BUDGIE), {}, {})
                self.assertNotIsInstance(said, KernelViolationBase)

    def test_a_misuse_is_a_bug_and_not_a_refusal(self):
        for cls in (IdentityMismatch, IdReused, ConflictingWrites, TypeUnknown):
            kernel = self.sample(cls)
            with self.subTest(cls=cls.__name__), self.assertRaises(LedgerMisused) as caught:
                translate(kernel, Graph.empty(BUDGIE), {}, {})
            self.assertNotIsInstance(caught.exception, Refused)
            self.assertEqual(str(caught.exception), kernel.render())

    def test_a_record_written_twice_through_the_ledger_is_a_bug_too(self):
        first = PersonRecord(Id.new(PersonRecord), "Ana", "#111111")
        with self.assertRaises(LedgerMisused):
            LedgerState().with_persons([first, replace(first, name="Bo")])

    def test_a_rule_of_another_schema_is_not_translated(self):
        class Stray(RuleBroken):
            def render(self) -> str:
                return "stray"

        with self.assertRaises(TypeError):
            translate(Stray(CategoryRecord, UUID(int=1)), Graph.empty(BUDGIE), {}, {})


class TestRealRefusals(TestCase):
    def setUp(self):
        self.chequing = account("Chequing")
        self.state = LedgerState().with_persons([ANA]).with_accounts([self.chequing])

    def refused(self, call) -> LedgerRefused:
        with self.assertRaises(LedgerRefused) as caught:
            call()
        return caught.exception

    def test_a_refusal_is_a_value_error_and_a_refused_and_holds_only_the_ledgers_violations(self):
        error = self.refused(lambda: self.state.with_accounts([account("chequing ")]))
        self.assertIsInstance(error, ValueError)
        self.assertIsInstance(error, Refused)
        (violation,) = error.violations
        self.assertIsInstance(violation, AccountNameTaken)

    def test_an_account_clash_carries_the_names_the_owner_and_every_holder(self):
        asked = account("CHEQUING ")
        (violation,) = self.refused(lambda: self.state.with_accounts([asked])).violations
        self.assertEqual((violation.owner, violation.held, violation.asked), ("Ana", "Chequing", "CHEQUING "))
        self.assertEqual(violation.holders, (self.chequing.id, asked.id))

    def test_a_shared_account_has_no_owner_in_its_sentence(self):
        state = self.state.with_accounts([account("Joint", None)])
        (violation,) = self.refused(lambda: state.with_accounts([account("joint", None)])).violations
        self.assertIsNone(violation.owner)
        self.assertEqual(violation.render(), "There is already a shared account called 'Joint' ('joint' is the same "
                                             "name: case and the spaces around a name do not count)")

    def test_two_written_records_and_one_stored_are_one_sentence(self):
        first, second = account("chequing"), account("CHEQUING")
        error = self.refused(lambda: self.state.with_accounts([first, second]))
        self.assertEqual(len(error.violations), 1)
        self.assertEqual(error.violations[0].holders, (self.chequing.id, first.id, second.id))
        self.assertEqual(str(error), "Ana already has an account called 'Chequing' ('chequing' is the same name: case "
                                     "and the spaces around a name do not count)")

    def test_two_records_written_together_name_the_first_as_the_one_held(self):
        first, second = account("Rent"), account("RENT")
        error = self.refused(lambda: self.state.with_accounts([first, second]))
        (violation,) = error.violations
        self.assertEqual((violation.held, violation.asked), ("Rent", "RENT"))

    def test_the_sentence_survives_the_state(self):
        error = self.refused(lambda: self.state.with_accounts([account("chequing")]))
        sentence = str(error)
        reference = weakref.ref(self.state)
        del self.state
        gc.collect()
        self.assertIsNone(reference())
        self.assertEqual(str(error), sentence)
        self.assertIn("Ana", sentence)            # the owner's name was captured when the refusal was made

    def test_a_category_clash_is_said_by_the_path_of_the_parent(self):
        food = root("Expense")
        kid = CategoryRecord(uuid4(), "Food", CategoryLevel.Two, food.id)
        state = LedgerState().with_categories([food, kid])
        leaf = CategoryRecord(uuid4(), "Coffee", CategoryLevel.Three, kid.id)
        state = state.with_categories([leaf])
        (violation,) = self.refused(lambda: state.with_categories(
            [CategoryRecord(uuid4(), " coffee", CategoryLevel.Three, kid.id)])).violations
        self.assertIsInstance(violation, CategoryNameTaken)
        self.assertEqual((violation.parent, violation.held, violation.subcategory), ("Expense > Food", "Coffee", True))
        self.assertTrue(violation.render().startswith("'Expense > Food' already has a subcategory called 'Coffee'"))
        (twice,) = self.refused(lambda: state.with_categories(
            [CategoryRecord(uuid4(), "expense", CategoryLevel.One)])).violations
        self.assertIsNone(twice.parent)
        self.assertTrue(twice.render().startswith("There is already a level-One category called 'Expense'"))

    def test_references_to_nothing_are_said_together_by_the_kind_of_reference(self):
        ghost, other = uuid4(), uuid4()
        error = self.refused(lambda: self.state.with_accounts([
            AccountRecord(uuid4(), "A", AccountType.CHECKING, owner_id=Id(ghost, PersonRecord)),
            AccountRecord(uuid4(), "B", AccountType.CHECKING, owner_id=Id(other, PersonRecord))]))
        (violation,) = error.violations
        self.assertEqual((violation.what, set(violation.ids)), (Dangling.ACCOUNT_OWNER, {ghost, other}))
        self.assertEqual(str(error), f"Accounts reference unknown owners: {sorted([str(ghost), str(other)])}")

    def test_a_reference_to_the_wrong_kind_is_the_same_violation_as_one_to_nothing(self):
        error = self.refused(lambda: self.state.with_accounts([
            AccountRecord(uuid4(), "A", AccountType.CHECKING, owner_id=Id(self.chequing.id, PersonRecord))]))
        self.assertEqual([v.what for v in error.violations], [Dangling.ACCOUNT_OWNER])

    def test_a_level_that_does_not_follow_its_parent(self):
        food = root("Expense")
        state = LedgerState().with_categories([food])
        bad = CategoryRecord(uuid4(), "Food", CategoryLevel.Three, food.id)
        (violation,) = self.refused(lambda: state.with_categories([bad])).violations
        self.assertIsInstance(violation, LevelInconsistent)
        self.assertEqual((violation.id, violation.level), (bad.id, 3))
        self.assertEqual(violation.render(), f"Categories have a level inconsistent with their parent: ['{bad.id}']")

    def test_a_root_that_is_not_a_kind(self):
        (violation,) = self.refused(lambda: LedgerState().with_categories([root("Food")])).violations
        self.assertIsInstance(violation, RootNotAKind)
        self.assertEqual((violation.name, violation.kinds), ("Food", ("Income", "Savings", "Expense", "Transfer")))
        self.assertEqual(violation.render(), "a level-One category is one of Income, Savings, Expense, Transfer, "
                                             "not 'Food'")

    def test_load_says_it_the_same_way(self):
        error = self.refused(lambda: LedgerState.load([ANA, self.chequing, account("CHEQUING")]))
        (violation,) = error.violations
        self.assertIsInstance(violation, AccountNameTaken)

    def test_adding_a_category_through_the_node_api_is_refused_in_the_same_words(self):
        state = LedgerState().with_categories([root("Expense")])
        error = self.refused(lambda: state.ledger.categories.add("expense"))
        (violation,) = error.violations
        self.assertIsInstance(violation, CategoryNameTaken)
        self.assertEqual(violation.render(), "There is already a level-One category called 'Expense'")
        (kind,) = self.refused(lambda: state.ledger.categories.add("Food")).violations
        self.assertIsInstance(kind, RootNotAKind)

    def test_a_child_below_the_deepest_level_is_refused(self):
        food = root("Expense")
        kid = CategoryRecord(uuid4(), "Food", CategoryLevel.Two, food.id)
        leaf = CategoryRecord(uuid4(), "Coffee", CategoryLevel.Three, kid.id)
        state = LedgerState().with_categories([food, kid, leaf])
        error = self.refused(lambda: state.ledger.categories[leaf.id].add_child("Beans"))
        self.assertEqual(str(error), "Cannot add a child below 'Expense > Food > Coffee': level Three is the deepest level.")


class TestRecordsRefuseWithTypedViolations(TestCase):
    """A record's own check raises a ``LedgerRefused`` (a ``ValueError``, so the decoder still reports it as rejected)."""

    def only(self, build) -> object:
        with self.assertRaises(LedgerRefused) as caught:
            build()
        (violation,) = caught.exception.violations
        self.assertIsInstance(caught.exception, ValueError)
        return violation

    def test_goals(self):
        some = Id.new(CategoryRecord)
        cases = {
            GoalProblem.AMOUNT_NOT_POSITIVE: lambda: GoalRecord(Id.new(GoalRecord), Decimal(0), category_id=some,
                                                                 per=GoalUnit.MONTH),
            GoalProblem.TARGET_NOT_ONE: lambda: GoalRecord(Id.new(GoalRecord), Decimal(5), per=GoalUnit.MONTH),
            GoalProblem.UNIT_MISSING: lambda: GoalRecord(Id.new(GoalRecord), Decimal(5), category_id=some),
        }
        for problem, build in cases.items():
            with self.subTest(problem=problem):
                violation = self.only(build)
                self.assertIsInstance(violation, GoalInvalid)
                self.assertIs(violation.problem, problem)
        self.assertEqual(self.only(cases[GoalProblem.AMOUNT_NOT_POSITIVE]).render(),
                         "a goal needs a positive amount, got 0")

    def test_an_amount_limit(self):
        cases = {
            AmountProblem.NOT_A_NUMBER: lambda: AmountConstraint(Decimal("NaN")),
            AmountProblem.NEGATIVE_MINIMUM: lambda: AmountConstraint(Decimal(-1)),
            AmountProblem.MAXIMUM_BELOW_MINIMUM: lambda: AmountConstraint(Decimal(5), Decimal(1)),
            AmountProblem.LETS_EVERYTHING_THROUGH: lambda: AmountConstraint(),
        }
        for problem, build in cases.items():
            with self.subTest(problem=problem):
                violation = self.only(build)
                self.assertIsInstance(violation, AmountLimitInvalid)
                self.assertIs(violation.problem, problem)
        self.assertEqual(self.only(cases[AmountProblem.MAXIMUM_BELOW_MINIMUM]).render(),
                         "the largest amount (1) is below the smallest (5)")

    def test_a_date_limit(self):
        from datetime import date
        cases = {
            DateProblem.WEEKDAY_OUT_OF_RANGE: lambda: DateConstraint(weekdays=frozenset({7, 9})),
            DateProblem.DAY_OF_MONTH_OUT_OF_RANGE: lambda: DateConstraint(days_of_month=frozenset({0})),
            DateProblem.END_BEFORE_START: lambda: DateConstraint(start=date(2026, 2, 1), end=date(2026, 1, 1)),
            DateProblem.LETS_EVERYTHING_THROUGH: lambda: DateConstraint(),
        }
        for problem, build in cases.items():
            with self.subTest(problem=problem):
                violation = self.only(build)
                self.assertIsInstance(violation, DateLimitInvalid)
                self.assertIs(violation.problem, problem)
        self.assertEqual(self.only(cases[DateProblem.WEEKDAY_OUT_OF_RANGE]).render(),
                         "weekdays must be 0 (Monday) to 6 (Sunday), got [7, 9]")

    def test_a_confidence_and_a_naive_date(self):
        confidence = self.only(lambda: RuleRecord(Id.new(RuleRecord), None, KeywordSpec(("x",)), confidence=120.0))
        self.assertEqual(confidence.render(), "confidence must be between 0 and 100, got 120.0")
        naive = self.only(lambda: TransactionRecord(Id.new(TransactionRecord), Id.new(AccountRecord),
                                                    datetime(2026, 1, 1), Decimal(1), "x"))
        self.assertIsInstance(naive, TimestampNotAware)
        self.assertIn("a transaction date must be timezone-aware", naive.render())

    def test_the_decoder_still_reports_such_a_record_as_rejected(self):
        goal = GoalRecord(Id.new(GoalRecord), Decimal(5), category_id=Id.new(CategoryRecord), per=GoalUnit.MONTH)
        codec = codec_of(BUDGIE)
        data = codec.encode_fields(goal)
        data["amount"] = "0"
        records, problems = codec.decode_rows([("goal", str(goal.id), __import__("json").dumps(data))])
        self.assertEqual(records, [])
        (problem,) = problems
        self.assertIs(problem.code, DataCode.REJECTED)
        self.assertIn("a goal needs a positive amount, got 0", problem.render())
