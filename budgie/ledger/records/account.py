from __future__ import annotations

from enum import Enum, IntEnum
from typing import Optional

from budgie.graph import Node, OnDelete, node, norm, ref
from budgie.ledger.ids import AccountId
from budgie.ledger.records.person import PersonRecord
from budgie.ledger.records.refs import Ref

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

@node
class AccountRecord(Node, unique=[("owner_id", norm("name", "casefold_strip"))]):
    """One account of the ledger. An account with no owner is shared by the household.

    The name is unique for one owner, ignoring case and the spaces around it (the key is ``(owner_id, name)``): two
    people can each have a "Chequing", and the accounts that have no owner are one group, so two of them cannot.

    ``owner_id`` keeps its delete policy from before the kernel: deleting the owner deletes the account (and
    everything under it), where the kernel would by default only clear an optional reference.
    """
    id:                    AccountId  # type: ignore[assignment]  # Node types its id Id[Any]; a caller passes a UUID
    name:                  str
    type:                  AccountType
    institution:           str                 = ""
    account_number_last4:  str                 = ""
    description:           str                 = ""
    is_active:             bool                = True
    owner_id:              Optional[Ref[PersonRecord]] = ref(on_delete=OnDelete.CASCADE, default=None)  # the owner
    # How this account's files write expenses; None follows the account type (see ``AccountType``).
    sign_convention:       Optional[SignConvention] = None

    @property
    def effective_sign_convention(self) -> SignConvention:
        """The convention in force: the explicit one, else the account type's default."""
        return self.sign_convention if self.sign_convention is not None else self.type.get_sign_convention()
