from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Optional, Union, Any, TYPE_CHECKING

from budgie.ledger.records.categorization import Categorization, CategorizationSource

from budgie.ledger.ids import TransactionId, CategoryId
from budgie.ledger.graph.node import Node, LabeledChange, _as_id
from budgie.ledger.graph.account_node import AccountNode
from budgie.ledger.records.transaction import TransactionRecord

if TYPE_CHECKING:
    from budgie.ledger.graph.category_node import CategoryNode

class TransactionNode(Node[TransactionId, TransactionRecord]):
    """One transaction; created on demand and never cached (see ``NodeCollection``)."""
    __slots__ = ()
    _store = "transactions"

    @property
    def date(self) -> datetime:
        return self.raw.date

    @property
    def amount(self) -> Decimal:
        return self.raw.amount

    @property
    def description(self) -> str:
        return self.raw.description

    @property
    def account(self) -> AccountNode:
        return self.ledger.accounts[self.raw.account_id]

    @property
    def categorization(self) -> Optional[Categorization]:
        """Stored categorization metadata, or ``None`` when uncategorized."""
        return self._state.categorizations.get(self._id)

    @property
    def category(self) -> Optional["CategoryNode"]:
        """The category this transaction is assigned to, at any level, or ``None``."""
        c = self.categorization
        return None if c is None else self.ledger.categories[c.target_id]

    def categorize(
        self,
        target: Union["CategoryNode", CategoryId],
        *,
        source: CategorizationSource = CategorizationSource.MANUAL,
        confidence: float = 100.0,
        matched_pattern: Optional[str] = None,
    ) -> LabeledChange:
        """Build a change assigning this transaction to a category (any level).

        Parameters
        ----------
        target : budgie.ledger.graph.category_node.CategoryNode or CategoryId
            The category to assign.
        source : CategorizationSource, default MANUAL
            Provenance of the assignment.
        confidence : float, default 100.0
            Confidence from 0 to 100.
        matched_pattern : str, optional
            Breadcrumb of the rule that matched, for automatic assignments.
        """
        txn_id, target_id = self._id, _as_id(target)
        categorization = Categorization(target_id, source, confidence, matched_pattern)
        return LabeledChange(
            lambda state: state.with_(categorization.for_transaction(txn_id)),
            "Categorize transaction",
        )

    def uncategorize(self) -> LabeledChange:
        """Build a change clearing this transaction's category."""
        txn_id = self._id
        return LabeledChange(lambda state: state.without(*state.categorizations.ids_of([txn_id])), "Clear category")

    def edit(self, **fields: Any) -> LabeledChange:
        """Build a change overwriting fields of the transaction (date, amount, notes, ...)."""
        return self._edit("Edit transaction", **fields)

    def delete(self) -> LabeledChange:
        """Build a change deleting this transaction and its categorization."""
        return self._delete("Delete transaction")
