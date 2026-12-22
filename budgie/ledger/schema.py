"""The kernel schema of today's ledger: every record type registered once, with its stable name.

This mirrors the model as it stands (design 10, phase 3): the category levels and the root records stay, and a goal is
one type with two optional references. Nothing here is a persistence hint except the **stable names** and the
**namespaces**: a name is what a file will hold, a namespace is what derived ids are made from, and neither may ever
change, so a class or an enum can be renamed or moved without touching a stored id.

The delete policies are not written here. They come from the fields of the records (a required reference
cascades, an optional one unlinks, a part of an ``identity=`` cascades), and the four fields that cascade although
they are optional carry the override on the field itself (``AccountRecord.owner_id``, ``CategoryRecord.parent_id``,
``GoalRecord.category_id`` and ``GoalRecord.group_id``).

``BUDGIE`` is the schema. ``category_rules`` is its one graph-level rule: the shape of the category tree that the
field vocabulary cannot say.
"""
from __future__ import annotations

from collections.abc import Iterator
from typing import Final
from uuid import UUID

from budgie.graph import Delta, Graph, Schema, Violation
from budgie.ledger.records.account import AccountRecord, AccountType, SignConvention
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord, CategoryType, refuse_root_name
from budgie.ledger.records.categorization import Categorization, CategorizationSource
from budgie.ledger.records.goals import GoalRecord, GoalUnit
from budgie.ledger.records.groups import GroupRecord, MembershipRecord, MembershipSource
from budgie.ledger.records.person import PersonRecord
from budgie.ledger.records.rules import (
    AllOf, AmountConstraint, AnyOf, DateConstraint, Direction, KeywordSpec, MatchField, Not, RegexSpec, RuleRecord,
)
from budgie.ledger.records.transaction import TransactionRecord

#: The namespaces of the node types and the enums, written once and never changed (see the module note).
NAMESPACES: Final[dict[str, UUID]] = {
    "person": UUID("9735b3fc-4ae9-43c3-b75f-7fc0c515c9e5"),
    "account": UUID("b254b09c-cc57-4afe-b8c3-223fd9a20243"),
    "transaction": UUID("cecbbb45-cd4b-4718-a697-b5dcff3b8ae1"),
    "category": UUID("5bc30f47-5d61-4c06-8ef8-e24df0ef3965"),
    "categorization": UUID("6e8757b6-884a-45f4-b330-97cd5f5b4843"),
    "rule": UUID("27e9e481-77f0-4fc4-8c84-954f1122ec3b"),
    "group": UUID("f31fbd17-b5ee-47d5-97ee-122b7c13ad7d"),
    "membership": UUID("b4c0340a-5141-4a20-a95b-1158098e95df"),
    "goal": UUID("e3e546b2-fb0b-45a6-8486-1709e0e378b0"),
    "account_type": UUID("509d7b9b-35fe-4154-aa40-7b761be99c94"),
    "sign_convention": UUID("7ffdf575-eeb0-4008-a026-37880a26e4a8"),
    "category_level": UUID("04a1acca-1922-48f7-8af8-74babf7ac509"),
    "categorization_source": UUID("375a5407-1615-430e-a9d8-29179a31cc64"),
    "goal_unit": UUID("a41fb753-6676-4cb5-8bd1-a4322fa54910"),
    "match_field": UUID("4c445e8c-269a-4e7e-95de-4f3d35fd15e7"),
    "direction": UUID("99b97673-df1b-4d63-84b1-d99661bb53b7"),
    "membership_source": UUID("1757461b-b80c-40d0-86f3-7a9551e11da7"),
}

#: The four names a level-One category may have, in the form that is stored.
KIND_NAMES: Final[frozenset[str]] = frozenset(kind.value for kind in CategoryType)

#: What the ``target`` of a violation of ``category_rules`` says, so a caller can tell the refusals apart.
LEVEL_INCONSISTENT: Final = "category_level"
ROOT_NAME_NOT_A_KIND: Final = "root_name"
ROOT_NAME_TWICE: Final = "root_twice"


def category_rules(before: Graph, after: Graph, delta: Delta) -> Iterator[Violation]:
    """The shape of the category tree: levels that follow the parent, and the four fixed kinds.

    Only the categories the commit added or changed are looked at, and the roots only when one of them is a root.

    Parameters
    ----------
    before : Graph
        The graph the commit started from (unused: the checks read the end state).
    after : Graph
        The graph the commit would make.
    delta : Delta
        What the commit changed.

    Yields
    ------
    Violation
        ``kind="rule"`` with ``target`` one of ``LEVEL_INCONSISTENT`` (a level that is not the parent's plus one, or
        not One for a root), ``ROOT_NAME_NOT_A_KIND`` (a root that is not named after one of the four kinds) or
        ``ROOT_NAME_TWICE`` (two roots of one kind). A ledger may hold fewer than four kinds.
    """
    part = delta.of(CategoryRecord)
    touched = [*part.added.values(), *(change.new for change in part.changed.values())]
    roots_touched = False
    for each in touched:
        if not isinstance(each, CategoryRecord):  # pragma: no cover - the delta of a type holds that type
            continue
        if each.parent_id is None:
            roots_touched = True
            expected: int = CategoryLevel.One
            if each.name not in KIND_NAMES:
                yield Violation("rule", CategoryRecord, each.id, "name", ROOT_NAME_NOT_A_KIND,
                                refuse_root_name(each.name))
        else:
            parent = after.all(CategoryRecord).get(each.parent_id)
            if parent is None:  # a dangling parent is the reference check's to report, and it ran first
                continue
            expected = parent.level + 1
        if each.level != expected:
            yield Violation("rule", CategoryRecord, each.id, "level", LEVEL_INCONSISTENT,
                            f"category {each.id} has level {each.level!r}, which does not follow its parent")
    if roots_touched:
        seen: dict[str, UUID] = {}
        roots = after.all(CategoryRecord)
        for id in sorted(after.where(CategoryRecord, "parent_id", None), key=lambda each: each.int):
            name = roots[id].name
            if name in KIND_NAMES and name in seen:
                yield Violation("rule", CategoryRecord, id, "name", ROOT_NAME_TWICE,
                                f"there are two level-One categories called {name!r}: {seen[name]} and {id}")
            seen.setdefault(name, id)


BUDGIE: Final[Schema] = Schema(
    nodes={
        "person": PersonRecord,
        "account": AccountRecord,
        "transaction": TransactionRecord,
        "category": CategoryRecord,
        "categorization": Categorization,
        "rule": RuleRecord,
        "group": GroupRecord,
        "membership": MembershipRecord,
        "goal": GoalRecord,
    },
    values={
        "regex_spec": RegexSpec,
        "keyword_spec": KeywordSpec,
        "all_of": AllOf,
        "any_of": AnyOf,
        "not_spec": Not,
        "amount_constraint": AmountConstraint,
        "date_constraint": DateConstraint,
    },
    enums={
        "account_type": AccountType,
        "sign_convention": SignConvention,
        "category_level": CategoryLevel,
        "categorization_source": CategorizationSource,
        "goal_unit": GoalUnit,
        "match_field": MatchField,
        "direction": Direction,
        "membership_source": MembershipSource,
    },
    namespaces=NAMESPACES,
    rules=(category_rules,),
)

__all__ = [
    "BUDGIE", "KIND_NAMES", "LEVEL_INCONSISTENT", "NAMESPACES", "ROOT_NAME_NOT_A_KIND", "ROOT_NAME_TWICE",
    "category_rules",
]
