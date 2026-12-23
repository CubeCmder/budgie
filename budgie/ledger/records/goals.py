"""Goals: an amount that a category or a group is held to.

A goal is data beside the ledger's transactions, like a rule: it is attached to a category (or to a group) and says how
much, in absolute value, for what stretch of time. It does not say whether the amount is a cap or a target: that
follows from the type of the category (an expense is capped, income and savings are targets), which the analysis knows.
How much of a goal is used up is worked out by ``budgie.analysis``; nothing here reads a transaction.

There are two types, because the two targets have different rules. A **category** has at most one goal (it always has a
unit), a **group** has at most one goal for each unit, or none for a total. Each type derives its id from what it is
set on, so "one goal for it" holds by construction, in every way a record can arrive (a change, a file, an import).
"""
from __future__ import annotations

from decimal import Decimal
from enum import Enum
from typing import Optional

from budgie.graph import Node, Ref, field, node, positive
from budgie.ledger.records.categories import CategoryRecord
from budgie.ledger.records.groups import GroupRecord


class GoalUnit(str, Enum):
    """The calendar unit a goal's amount is given per. The values are those of ``budgie.analysis.aggregate.Period``."""

    WEEK = "weekly"
    MONTH = "monthly"
    QUARTER = "quarterly"
    YEAR = "yearly"


def _settle_id(record: Node) -> None:
    """Give a record whose id derives from its identity the id its fields make, unless it arrived with one.

    Parameters
    ----------
    record : Node
        A record of a type with ``identity=``, just built (its ``Node.__post_init__`` has run).
    """
    if not record.id.assigned:   # a record that arrives with its id (a file) is left for the kernel to check
        from budgie.ledger.schema import BUDGIE  # local: the schema imports this module
        object.__setattr__(record, "id", BUDGIE.derive_id(record))


@node
class CategoryGoalRecord(Node, identity=("category_id",)):
    """The goal of one category: at most one, by its id.

    The id is derived from the category by the kernel and set when the record is built, so it can be read before the
    record is stored. Setting the goal again with another amount or unit is the same record with other contents, which
    keeps its id.

    Attributes
    ----------
    category_id : CategoryId
        The category it is set on, at any level of the tree. A goal on a category counts what is filed under that
        category and under everything below it. The goal goes with the category (an undo brings it back).
    amount : Decimal
        The size of the goal, in absolute value: a budget of 500 for an expense category is 500, not -500. Positive
        and finite: the commit refuses anything else.
    per : GoalUnit
        The unit the amount is given per (500 per month).
    """

    category_id: Ref[CategoryRecord]
    amount: Decimal = field(check=positive)
    per: GoalUnit

    def __post_init__(self) -> None:
        Node.__post_init__(self)   # settles the id (zero-argument super() does not work in a slotted dataclass)
        _settle_id(self)


@node
class GroupGoalRecord(Node, identity=("group_id", "per")):
    """The goal of one group for one unit: at most one for each, by its id.

    The unit is part of what the goal is. A group may have a goal of 500 a month and another of 6,000 a year, and one
    total with no unit; changing the unit of a goal is therefore another goal (another id), a removal and an addition
    for the history. The amount of the goal for a unit is the same record with other contents, which keeps its id.

    Attributes
    ----------
    group_id : GroupId
        The group it is set on. The goal goes with the group (an undo brings it back).
    amount : Decimal
        The size of the goal, in absolute value. Positive and finite: the commit refuses anything else.
    per : GoalUnit or None
        The unit the amount is given per. ``None`` is a total for the whole group, whenever its transactions are.
    """

    group_id: Ref[GroupRecord]
    amount: Decimal = field(check=positive)
    per: Optional[GoalUnit]

    def __post_init__(self) -> None:
        Node.__post_init__(self)   # settles the id (zero-argument super() does not work in a slotted dataclass)
        _settle_id(self)


#: A goal of either type, for the code that truly handles both (the analysis, the export, the history of a project).
type AnyGoal = CategoryGoalRecord | GroupGoalRecord

__all__ = ["AnyGoal", "CategoryGoalRecord", "GoalUnit", "GroupGoalRecord"]
