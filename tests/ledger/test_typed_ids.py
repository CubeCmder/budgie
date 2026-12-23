"""Typed ids at run time: a record refuses the id of another kind as its own id, and the ledger refuses it in a reference.

A plain ``UUID`` is still accepted everywhere (it is given the kind of the field), so the old call sites keep working.
The type checker's side of the same rule is in ``test_typed_ids_typing.py``.
"""
import typing
from decimal import Decimal
from unittest import TestCase
from unittest.mock import patch
from uuid import UUID, uuid4

from budgie.ledger.ids import AccountId, Id
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord
from budgie.ledger.records.categorization import Categorization
from budgie.ledger.records.goals import CategoryGoalRecord, GoalUnit, GroupGoalRecord
from budgie.ledger.records.groups import GroupRecord, MembershipRecord
from budgie.ledger.records.person import PersonRecord
from budgie.ledger.records.rules import KeywordSpec, RuleRecord
from budgie.ledger.records.transaction import TransactionRecord
from budgie.graph import ReferenceWrongType
from budgie.ledger.refusals import refusal
from budgie.ledger.violations import LedgerRefused
from budgie.ledger.state import LedgerState
from budgie.utils.timeutil import as_utc
from datetime import datetime


class Ledger:
    """One record of every kind, and a state holding them."""

    def __init__(self) -> None:
        self.person = PersonRecord(Id.new(PersonRecord), "Ann", "#fff")
        self.account = AccountRecord(Id.new(AccountRecord), "Main", AccountType.CHECKING, owner_id=self.person.id)
        self.txn = TransactionRecord(Id.new(TransactionRecord), self.account.id, as_utc(datetime(2026, 1, 2)),
                                     Decimal("-5"), "coffee")
        self.root = CategoryRecord(Id.new(CategoryRecord), "Expense")
        self.rule = RuleRecord(Id.new(RuleRecord), self.root.id, KeywordSpec(("coffee",)))
        self.group = GroupRecord(Id.new(GroupRecord), "Trip")
        self.state = (LedgerState().with_(self.person).with_(self.account)
                      .with_(self.txn).with_(self.root).with_(self.rule)
                      .with_(self.group))
        # The id of each record, said as the id of a kind it is not (same value, so the record exists).
        self.as_person = Id(self.account.id, PersonRecord)
        self.as_account = Id(self.person.id, AccountRecord)
        self.as_category = Id(self.account.id, CategoryRecord)
        self.as_transaction = Id(self.account.id, TransactionRecord)
        self.as_group = Id(self.root.id, GroupRecord)
        self.as_rule = Id(self.root.id, RuleRecord)


class TestIdsOfTheWrongKindAreRefusedAsTheIdOfARecord(TestCase):
    """The id of a record is an id of its own kind; a plain UUID is given that kind."""

    def test_every_record_type_refuses_the_id_of_another_kind(self):
        a = Ledger()
        builders = {
            PersonRecord: lambda i: PersonRecord(i, "Bo", "#000"),
            AccountRecord: lambda i: AccountRecord(i, "Other", AccountType.CASH),
            TransactionRecord: lambda i: TransactionRecord(i, a.account.id, as_utc(datetime(2026, 1, 3)), Decimal(1), "x"),
            CategoryRecord: lambda i: CategoryRecord(i, "Income"),
            RuleRecord: lambda i: RuleRecord(i, a.root.id, KeywordSpec(("x",))),
            GroupRecord: lambda i: GroupRecord(i, "Other"),
            CategoryGoalRecord: lambda i: CategoryGoalRecord(a.root.id, Decimal(5), GoalUnit.MONTH, id=i),
            GroupGoalRecord: lambda i: GroupGoalRecord(a.group.id, Decimal(5), None, id=i),
        }
        for kind, build in builders.items():
            with self.subTest(kind=kind.__name__):
                wrong = Id.new(PersonRecord if kind is not PersonRecord else GroupRecord)
                with self.assertRaisesRegex(TypeError, "id of kind"):
                    build(wrong)
                self.assertIs(build(Id.new(kind)).id.kind, kind)
                plain = build(uuid4())      # a plain UUID is given the kind
                self.assertIs(plain.id.kind, kind)

    def test_a_membership_has_a_derived_id_of_its_own_kind(self):
        a = Ledger()
        membership = MembershipRecord(a.group.id, a.txn.id)
        self.assertIs(membership.id.kind, MembershipRecord)
        with self.assertRaises(TypeError):
            MembershipRecord(a.group.id, a.txn.id, id=Id.new(GroupRecord))

    def test_a_categorization_has_an_id_of_its_own_kind(self):
        a = Ledger()
        state = a.state.with_(Categorization(a.root.id).for_transaction(a.txn.id))
        self.assertIs(state.categorizations[a.txn.id].id.kind, Categorization)


class TestIdsOfTheWrongKindAreRefusedAsAReference(TestCase):
    """A reference holds the id of a record of the field's kind; the ledger refuses another kind, whatever it names."""

    def refused(self, write):
        """Run ``write``: it must raise ``LedgerRefused``, and the kernel's reason must be the wrong kind."""
        reasons: list[type] = []

        def note(error, graph, records):
            reasons.extend(type(violation) for violation in error.violations)
            return refusal(error, graph, records)

        with patch("budgie.ledger.state.refusal", note), self.assertRaises(LedgerRefused):
            write()
        self.assertEqual(reasons, [ReferenceWrongType])

    def test_each_reference_of_each_record_type(self):
        a = Ledger()
        s = a.state
        d = datetime(2026, 1, 3)
        cases = {
            "AccountRecord.owner_id": lambda: s.with_(AccountRecord(
                Id.new(AccountRecord), "N", AccountType.CASH, owner_id=a.as_person)),
            "TransactionRecord.account_id": lambda: s.with_(TransactionRecord(
                Id.new(TransactionRecord), Id(a.person.id, AccountRecord), as_utc(d), Decimal(1), "x")),
            "CategoryRecord.parent_id": lambda: s.with_(CategoryRecord(
                Id.new(CategoryRecord), "Food", a.as_category)),
            "RuleRecord.category_id": lambda: s.with_(RuleRecord(
                Id.new(RuleRecord), Id(a.account.id, CategoryRecord), KeywordSpec(("x",)))),
            "CategoryGoalRecord.category_id": lambda: s.with_(CategoryGoalRecord(Id(a.group.id, CategoryRecord), Decimal(3), GoalUnit.MONTH)),
            "GroupGoalRecord.group_id": lambda: s.with_(GroupGoalRecord(a.as_group, Decimal(3), None)),
            "MembershipRecord.group_id": lambda: s.with_(MembershipRecord(
                Id(a.root.id, GroupRecord), a.txn.id)),
            "MembershipRecord.transaction_id": lambda: s.with_(MembershipRecord(
                a.group.id, a.as_transaction)),
            "Categorization.target_id": lambda: s.with_(Categorization(
                Id(a.group.id, CategoryRecord)).for_transaction(a.txn.id)),
            "Categorization.matched_rule_id": lambda: s.with_(Categorization(
                a.root.id, matched_rule_id=Id(a.group.id, RuleRecord)).for_transaction(a.txn.id)),
        }
        for name, write in cases.items():
            with self.subTest(reference=name):
                self.refused(write)

    def test_a_reference_of_the_right_kind_or_a_plain_uuid_is_accepted(self):
        a = Ledger()
        owner: UUID = UUID(int=a.person.id.int)            # a plain UUID, as old call sites and decoded texts hold
        record = AccountRecord(Id.new(AccountRecord), "N", AccountType.CASH, owner_id=owner)
        self.assertEqual(a.state.with_(record).accounts[record.id].owner_id, a.person.id)

    def test_an_id_and_the_plain_uuid_of_the_same_value_are_the_same_key(self):
        a = Ledger()
        account_id: AccountId = a.account.id
        plain = UUID(int=account_id.int)
        self.assertIn(plain, a.state.accounts)
        self.assertEqual(hash(plain), hash(account_id))
        self.assertEqual(a.state.accounts[plain], a.account)


class TestTheAliasesNameTheirRecord(TestCase):
    def test_a_record_class_still_reads_its_hints_at_run_time(self):
        # The kernel reads the hints of every record; the alias of the id must not break that.
        for record in (PersonRecord, AccountRecord, TransactionRecord, CategoryRecord, RuleRecord, GroupRecord,
                       CategoryGoalRecord, GroupGoalRecord, MembershipRecord):
            with self.subTest(record=record.__name__):
                hints = typing.get_type_hints(record)
                self.assertIn("id", hints)
