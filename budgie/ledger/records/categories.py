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

@dataclass(frozen=True)
class CategoryRecord:
    """A node of the category tree. What sorts transactions into it is kept in rules (``RuleRecord``)."""
    id: CategoryId
    name: str
    level: CategoryLevel
    parent_id: Optional[CategoryId] = None
    description: str = ""
