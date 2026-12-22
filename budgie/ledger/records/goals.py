"""Goals: an amount that a category or a group is held to.

A goal is data beside the ledger's transactions, like a rule: it is attached to a category (or to a group) and says how
much, in absolute value, for what stretch of time. It does not say whether the amount is a cap or a target: that
follows from the type of the category (an expense is capped, income and savings are targets), which the analysis knows.
How much of a goal is used up is worked out by ``budgie.analysis``; nothing here reads a transaction.
"""
from __future__ import annotations

from decimal import Decimal
from enum import Enum
from typing import Optional

from budgie.graph import Node, OnDelete, node, ref
from budgie.ledger.ids import GoalId
from budgie.ledger.records.categories import CategoryRecord
from budgie.ledger.records.groups import GroupRecord
from budgie.ledger.records.refs import Ref


class GoalUnit(str, Enum):
    """The calendar unit a goal's amount is given per. The values are those of ``budgie.analysis.aggregate.Period``."""

    WEEK = "weekly"
    MONTH = "monthly"
    QUARTER = "quarterly"
    YEAR = "yearly"


@node
class GoalRecord(Node):
    """One goal of the ledger.

    Attributes
    ----------
    id : GoalId
        Identity.
    amount : Decimal
        The size of the goal, in absolute value: a budget of 500 for an expense category is 500, not -500. Positive.
    category_id : CategoryId or None
        The category it is set on, at any level of the tree. A goal on a category counts what is filed under that
        category and under everything below it. Exactly one of ``category_id`` and ``group_id`` is given.
    group_id : GroupId or None
        The group it is set on.
    per : GoalUnit or None
        The unit the amount is given per (500 per month). A goal on a category needs one. A goal on a group may have
        none: its amount is then a total for the whole group, whenever the transactions are.

    Raises
    ------
    ValueError
        When the amount is not a positive number, when it is set on neither a category nor a group (or on both), or when
        a goal on a category has no unit.
    """

    id: GoalId  # type: ignore[assignment]  # Node types its id Id[Any]; a caller passes a plain UUID
    amount: Decimal
    # A goal goes with the category or group it is set on (an undo brings it back), though each is optional.
    category_id: Optional[Ref[CategoryRecord]] = ref(on_delete=OnDelete.CASCADE, default=None)
    group_id: Optional[Ref[GroupRecord]] = ref(on_delete=OnDelete.CASCADE, default=None)
    per: Optional[GoalUnit] = None

    def __post_init__(self) -> None:
        Node.__post_init__(self)   # settles the id (zero-argument super() does not work in a slotted dataclass)
        if not self.amount.is_finite() or self.amount <= 0:
            raise ValueError(f"a goal needs a positive amount, got {self.amount}")
        if (self.category_id is None) == (self.group_id is None):
            raise ValueError("a goal is set on a category or on a group, and on exactly one of them")
        if self.category_id is not None and self.per is None:
            raise ValueError("a goal on a category needs a unit of time (per week, month, quarter or year)")


__all__ = ["GoalRecord", "GoalUnit"]
