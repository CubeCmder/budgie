from dataclasses import dataclass
from typing import Optional
from enum import Enum, IntEnum

from budgie.ledger.ids import AccountId, PersonId  # runtime import: pydantic/dataclass introspection

class SignConvention(IntEnum):
    PositiveIsExpense = -1   # credit cards, loans: raw positive = expense
    NegativeIsExpense =  1   # checking, savings:   raw negative = expense

    # Aliases for readability
    PositiveIsIncome  =  1
    NegativeIsIncome  = -1


class AccountType(Enum):
    CREDIT_CARD = "credit_card"
    CHECKING    = "checking"
    SAVINGS     = "savings"
    INVESTMENT  = "investment"
    LOAN        = "loan"
    CASH        = "cash"

    def get_sign_convention(self) -> SignConvention:
        if self in (AccountType.CREDIT_CARD, AccountType.LOAN):
            return SignConvention.PositiveIsExpense
        return SignConvention.NegativeIsExpense

    def __str__(self) -> str:
        return self.value.replace("_", " ").title()

    @classmethod
    def from_string(cls, value: str) -> "AccountType":
        try:
            return cls(value.lower().replace(" ", "_"))
        except ValueError:
            raise ValueError(f"Unknown account type: {value}")

@dataclass(frozen=True)
class AccountRecord:
    id:                    AccountId
    name:                  str
    type:                  AccountType
    institution:           str                 = ""
    account_number_last4:  str                 = ""
    description:           str                 = ""
    is_active:             bool                = True
    owner_id:              Optional[PersonId]  = None  # Person owning this account
    # How this account's files write expenses; None follows the account type (see ``AccountType``).
    sign_convention:       Optional[SignConvention] = None

    @property
    def effective_sign_convention(self) -> SignConvention:
        """The convention in force: the explicit one, else the account type's default."""
        return self.sign_convention if self.sign_convention is not None else self.type.get_sign_convention()
