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
from budgie.ledger.records.goals import GoalRecord, GoalUnit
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
        self.root = CategoryRecord(Id.new(CategoryRecord), "Expense", CategoryLevel.One)
        self.rule = RuleRecord(Id.new(RuleRecord), self.root.id, KeywordSpec(("coffee",)))
        self.group = GroupRecord(Id.new(GroupRecord), "Trip")
        self.state = (LedgerState().with_persons([self.person]).with_accounts([self.account])
                      .with_transactions([self.txn]).with_categories([self.root]).with_rules([self.rule])
                      .with_groups([self.group]))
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
            CategoryRecord: lambda i: CategoryRecord(i, "Income", CategoryLevel.One),
            RuleRecord: lambda i: RuleRecord(i, a.root.id, KeywordSpec(("x",))),
            GroupRecord: lambda i: GroupRecord(i, "Other"),
            GoalRecord: lambda i: GoalRecord(i, Decimal(5), category_id=a.root.id, per=GoalUnit.MONTH),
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
        state = a.state.with_categorizations({a.txn.id: Categorization(a.root.id)})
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
            "AccountRecord.owner_id": lambda: s.with_accounts([AccountRecord(
                Id.new(AccountRecord), "N", AccountType.CASH, owner_id=a.as_person)]),
            "TransactionRecord.account_id": lambda: s.with_transactions([TransactionRecord(
                Id.new(TransactionRecord), Id(a.person.id, AccountRecord), as_utc(d), Decimal(1), "x")]),
            "CategoryRecord.parent_id": lambda: s.with_categories([CategoryRecord(
                Id.new(CategoryRecord), "Food", CategoryLevel.Two, a.as_category)]),
            "RuleRecord.category_id": lambda: s.with_rules([RuleRecord(
                Id.new(RuleRecord), Id(a.account.id, CategoryRecord), KeywordSpec(("x",)))]),
            "GoalRecord.category_id": lambda: s.with_goals([GoalRecord(
                Id.new(GoalRecord), Decimal(3), category_id=Id(a.group.id, CategoryRecord), per=GoalUnit.MONTH)]),
            "GoalRecord.group_id": lambda: s.with_goals([GoalRecord(
                Id.new(GoalRecord), Decimal(3), group_id=a.as_group)]),
            "MembershipRecord.group_id": lambda: s.with_memberships([MembershipRecord(
                Id(a.root.id, GroupRecord), a.txn.id)]),
            "MembershipRecord.transaction_id": lambda: s.with_memberships([MembershipRecord(
                a.group.id, a.as_transaction)]),
            "Categorization.target_id": lambda: s.with_categorizations({a.txn.id: Categorization(
                Id(a.group.id, CategoryRecord))}),
            "Categorization.matched_rule_id": lambda: s.with_categorizations({a.txn.id: Categorization(
                a.root.id, matched_rule_id=Id(a.group.id, RuleRecord))}),
        }
        for name, write in cases.items():
            with self.subTest(reference=name):
                self.refused(write)

    def test_a_reference_of_the_right_kind_or_a_plain_uuid_is_accepted(self):
        a = Ledger()
        owner: UUID = UUID(int=a.person.id.int)            # a plain UUID, as old call sites and decoded texts hold
        record = AccountRecord(Id.new(AccountRecord), "N", AccountType.CASH, owner_id=owner)
        self.assertEqual(a.state.with_accounts([record]).accounts[record.id].owner_id, a.person.id)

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
                       GoalRecord, MembershipRecord):
            with self.subTest(record=record.__name__):
                hints = typing.get_type_hints(record)
                self.assertIn("id", hints)
