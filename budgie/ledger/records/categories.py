from dataclasses import dataclass
from enum import Enum, IntEnum
from typing import Optional

from budgie.ledger.ids import CategoryId

class CategoryLevel(IntEnum):
    One = 1
    Two = 2
    Three = 3



class CategoryType(str, Enum):
    Income = "Income"
    Savings = "Savings"
    Expense = "Expense"
    Transfer = "Transfer"

class Necessity(str, Enum):
    """How much a person can do without what a category holds: the two halves of a budget for expenses."""

    ESSENTIAL = "essential"
    DISCRETIONARY = "discretionary"


@dataclass(frozen=True)
class CategoryRecord:
    """A node of the category tree. What sorts transactions into it is kept in rules (``RuleRecord``).

    ``necessity`` is the label the person put on this category itself, or ``None`` for none. A category without a label
    takes the one of the nearest category above it that has one, and a tree without any is discretionary
    (``budgie.ledger.necessity.necessity_of`` says which applies).
    """
    id: CategoryId
    name: str
    level: CategoryLevel
    parent_id: Optional[CategoryId] = None
    description: str = ""
    necessity: Optional[Necessity] = None
