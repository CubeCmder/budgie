"""A test schema shaped like the target schema of the design (section 5), with no Budgie imports.

It exists to prove that the kernel's declarations can express the whole model: optional owner with a policy
override, a tree whose parent is a node or a fixed kind, derived-identity link nodes, a value-union rule
spec, and two goal types. Every node is defined at module level so annotations resolve.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import Enum
from uuid import UUID

from budgie.graph import (
    Node, Normalize, OnDelete, Ref, Schema, field, in_range, node, non_blank, norm, ordered_before, positive, ref,
)


class CategoryKind(Enum):
    INCOME = "income"
    SAVINGS = "savings"
    EXPENSE = "expense"
    TRANSFER = "transfer"


class AccountType(Enum):
    CHEQUING = "chequing"
    CARD = "card"


class SignConvention(Enum):
    NEGATIVE_IS_EXPENSE = "negative"
    POSITIVE_IS_EXPENSE = "positive"


class CategorizationSource(Enum):
    MANUAL = "manual"
    AUTO = "auto"


class MembershipSource(Enum):
    MANUAL = "manual"
    RULE = "rule"


class GoalUnit(Enum):
    WEEK = "week"
    MONTH = "month"


# ---- value types ----------------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class RegexSpec:
    pattern: str = field(check=non_blank)


@dataclass(frozen=True, slots=True)
class KeywordSpec:
    keywords: tuple[str, ...]
    threshold: float = field(check=in_range(0, 100), default=80.0)


@dataclass(frozen=True, slots=True)
class AllOf:
    parts: tuple[Spec, ...]


@dataclass(frozen=True, slots=True)
class AnyOf:
    parts: tuple[Spec, ...]


@dataclass(frozen=True, slots=True)
class Not:
    inner: Spec


type Spec = RegexSpec | KeywordSpec | AllOf | AnyOf | Not


@dataclass(frozen=True, slots=True)
class AmountLimit:
    minimum: Decimal | None = field(check=ordered_before("maximum"), default=None)
    maximum: Decimal | None = None


type Bucket = Ref[Category] | CategoryKind


# ---- node types -----------------------------------------------------------------------------------

@node
class Person(Node):
    name: str
    color: str


@node
class Account(Node, unique=[("owner", norm("name", Normalize.CASEFOLD_STRIP))]):
    name: str
    type: AccountType
    is_active: bool
    sign_convention: SignConvention | None
    owner: Ref[Person] | None = ref(on_delete=OnDelete.CASCADE)


@node
class Category(Node, unique=[("parent", norm("name", Normalize.CASEFOLD_STRIP))]):
    name: str
    description: str
    parent: Bucket


@node
class Transaction(Node):
    account: Ref[Account]
    date: datetime
    amount: Decimal
    description: str
    external_id: str | None = None


@node
class Rule(Node):
    category: Bucket | None
    spec: Spec
    limits: tuple[AmountLimit, ...] = ()
    priority: int = 0


@node
class Categorization(Node, identity=("transaction",)):
    transaction: Ref[Transaction]
    target: Bucket
    matched_rule: Ref[Rule] | None = None
    source: CategorizationSource = CategorizationSource.MANUAL
    confidence: float = 100.0


@node
class Group(Node):
    name: str


@node
class Membership(Node, identity=("group", "transaction")):
    group: Ref[Group]
    transaction: Ref[Transaction]
    source: MembershipSource = MembershipSource.MANUAL


@node
class CategoryGoal(Node, identity=("target",)):
    target: Bucket
    per: GoalUnit
    amount: Decimal = field(check=positive, default=Decimal(1))


@node
class GroupGoal(Node, identity=("group", "per")):
    group: Ref[Group]
    per: GoalUnit | None
    amount: Decimal = field(check=positive, default=Decimal(1))


NAMESPACES = {
    "person": UUID("00000000-0000-4000-8000-000000000001"),
    "account": UUID("00000000-0000-4000-8000-000000000002"),
    "category": UUID("00000000-0000-4000-8000-000000000003"),
    "transaction": UUID("00000000-0000-4000-8000-000000000004"),
    "rule": UUID("00000000-0000-4000-8000-000000000005"),
    "categorization": UUID("00000000-0000-4000-8000-000000000006"),
    "group": UUID("00000000-0000-4000-8000-000000000007"),
    "membership": UUID("00000000-0000-4000-8000-000000000008"),
    "category_goal": UUID("00000000-0000-4000-8000-000000000009"),
    "group_goal": UUID("00000000-0000-4000-8000-00000000000a"),
    "category_kind": UUID("00000000-0000-4000-8000-0000000000b1"),
    "account_type": UUID("00000000-0000-4000-8000-0000000000b2"),
    "sign_convention": UUID("00000000-0000-4000-8000-0000000000b3"),
    "categorization_source": UUID("00000000-0000-4000-8000-0000000000b4"),
    "membership_source": UUID("00000000-0000-4000-8000-0000000000b5"),
    "goal_unit": UUID("00000000-0000-4000-8000-0000000000b6"),
}

NODES = {
    "person": Person, "account": Account, "category": Category, "transaction": Transaction, "rule": Rule,
    "categorization": Categorization, "group": Group, "membership": Membership,
    "category_goal": CategoryGoal, "group_goal": GroupGoal,
}
VALUES = {
    "regex_spec": RegexSpec, "keyword_spec": KeywordSpec, "all_of": AllOf, "any_of": AnyOf, "not": Not,
    "amount_limit": AmountLimit,
}
ENUMS = {
    "category_kind": CategoryKind, "account_type": AccountType, "sign_convention": SignConvention,
    "categorization_source": CategorizationSource, "membership_source": MembershipSource,
    "goal_unit": GoalUnit,
}


def build_schema(**overrides: object) -> Schema:
    """The full test schema; keyword arguments replace the registrations (for the failure tests)."""
    arguments: dict[str, object] = {
        "nodes": NODES, "values": VALUES, "enums": ENUMS, "namespaces": NAMESPACES,
        "indexes": {"transaction": ("external_id",)},
    }
    arguments.update(overrides)
    return Schema(**arguments)  # type: ignore[arg-type]
