"""The kernel schema of today's ledger: every record type registered once, with its stable name.

This mirrors the model as it stands (design 10, phase 7): the root records stay (the level of a category is derived, not stored), and a goal is
two types, one for a category and one for a group. Nothing here is a persistence hint except the **stable names** and the
**namespaces**: a name is what a file will hold, a namespace is what derived ids are made from, and neither may ever
change, so a class or an enum can be renamed or moved without touching a stored id.

The delete policies are not written here. They come from the fields of the records (a required reference
cascades, an optional one unlinks, a part of an ``identity=`` cascades), and the two fields that cascade although
they are optional carry the override on the field itself (``AccountRecord.owner_id`` and ``CategoryRecord.parent_id``).
A goal needs none: the reference of each of the two goal types is required.

``BUDGIE`` is the schema. ``category_rules`` is its one graph-level rule: the shape of the category tree that the
field vocabulary cannot say.
"""
from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import Final
from uuid import UUID

from budgie.graph import Delta, Graph, Schema, Violation
from budgie.ledger.records.account import AccountRecord, AccountType, SignConvention
from budgie.ledger.records.categories import DEEPEST_LEVEL, CategoryRecord, CategoryType
from budgie.ledger.records.categorization import Categorization, CategorizationSource
from budgie.ledger.records.goals import CategoryGoalRecord, GoalUnit, GroupGoalRecord
from budgie.ledger.records.groups import GroupRecord, MembershipRecord, MembershipSource
from budgie.ledger.records.person import PersonRecord
from budgie.ledger.records.rules import (
    AllOf, AmountConstraint, AnyOf, DateConstraint, Direction, KeywordSpec, MatchField, Not, RegexSpec, RuleRecord,
)
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.violations import CategoryTooDeep, RootNotAKind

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
    "category_goal": UUID("0809d823-5470-4690-916a-f5ce18532222"),
    "group_goal": UUID("a7666346-cd7a-4738-a013-4faa0e62b1b1"),
    "account_type": UUID("509d7b9b-35fe-4154-aa40-7b761be99c94"),
    "sign_convention": UUID("7ffdf575-eeb0-4008-a026-37880a26e4a8"),
    "categorization_source": UUID("375a5407-1615-430e-a9d8-29179a31cc64"),
    "goal_unit": UUID("a41fb753-6676-4cb5-8bd1-a4322fa54910"),
    "match_field": UUID("4c445e8c-269a-4e7e-95de-4f3d35fd15e7"),
    "direction": UUID("99b97673-df1b-4d63-84b1-d99661bb53b7"),
    "membership_source": UUID("1757461b-b80c-40d0-86f3-7a9551e11da7"),
}

#: The four names a level-One category may have, in the form that is stored.
KIND_NAMES: Final[frozenset[str]] = frozenset(kind.value for kind in CategoryType)

#: The four names of a level-One category, in the order of ``CategoryType`` (what ``RootNotAKind`` lists).
ROOT_KINDS: Final[tuple[str, ...]] = tuple(kind.value for kind in CategoryType)


def category_rules(before: Graph, after: Graph, delta: Delta) -> Iterator[Violation]:
    """The shape of the category tree: a root is one of the four kinds, and the tree is at most three deep.

    Only the categories the commit added, or moved to another parent, are walked; a change of a name or a
    description cannot change a depth. That two roots cannot be of one kind is not checked here: it follows from the
    unique key of ``CategoryRecord`` (``(parent_id, name)``, with the roots as the group whose parent is ``None``) and
    from the roots being named after a kind.

    The depth of a moved category counts what hangs below it, and the depth of what it hangs below. For each such
    category the rule climbs to its root (at most the depth of the tree, and never twice through one record), and when
    the category is not already too deep it descends through the kernel's index of children as far as one level below
    the deepest, and no further. So the cost of an edit is the size of the moved branch (a few records), whatever the
    size of the ledger, and a walk ends even on a tree with a cycle (the kernel has refused one before any rule runs,
    but the walks do not rely on it).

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
        ``RootNotAKind`` (a root that is not named after one of the four kinds; a ledger may hold fewer than four) or
        ``CategoryTooDeep`` (a category that would sit at the first level below the deepest; the ones below it are
        the same fact, so each is told once however many records of the commit lead to it).
    """
    part = delta.of(CategoryRecord)
    categories = after.all(CategoryRecord)
    moved: list[CategoryRecord] = []
    for each in (*part.added.values(), *(change.new for change in part.changed.values())):
        if not isinstance(each, CategoryRecord):  # pragma: no cover - the delta of a type holds that type
            continue
        if each.parent_id is None and each.name not in KIND_NAMES:
            yield RootNotAKind(CategoryRecord, each.id, each.name, ROOT_KINDS)
        change = part.changed.get(each.id)
        if change is None or getattr(change.old, "parent_id", None) != each.parent_id:
            moved.append(each)
    first_too_deep = DEEPEST_LEVEL + 1
    too_deep: set[UUID] = set()
    for each in moved:
        chain = _chain_up(categories, each)  # the record first, the root last
        if len(chain) >= first_too_deep:
            too_deep.add(chain[len(chain) - first_too_deep].id)
            continue
        below: list[UUID] = [each.id]
        for _ in range(first_too_deep - len(chain)):
            below = [child for parent in below for child in after.index.lookup(CategoryRecord, "parent_id", parent)]
        too_deep.update(below)
    for found in too_deep:
        chain = _chain_up(categories, categories[found])
        yield CategoryTooDeep(CategoryRecord, found, " > ".join(each.name for each in reversed(chain)), len(chain),
                              DEEPEST_LEVEL)


def _chain_up(categories: Mapping[UUID, CategoryRecord], start: CategoryRecord) -> list[CategoryRecord]:
    """A category and its ancestors, the category first and the root last.

    Parameters
    ----------
    categories : Mapping[UUID, CategoryRecord]
        The categories of the graph that the commit would make.
    start : CategoryRecord
        The category to climb from.

    Returns
    -------
    list[CategoryRecord]
        The chain. It stops at a parent that is not there and at a record seen before, so it ends on any input.
    """
    chain = [start]
    seen = {start.id}
    parent_id = start.parent_id
    while parent_id is not None and parent_id not in seen:
        parent = categories.get(parent_id)
        if parent is None:
            break
        chain.append(parent)
        seen.add(parent_id)
        parent_id = parent.parent_id
    return chain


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
        "category_goal": CategoryGoalRecord,
        "group_goal": GroupGoalRecord,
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
    "BUDGIE", "KIND_NAMES", "NAMESPACES", "ROOT_KINDS",
    "category_rules",
]
