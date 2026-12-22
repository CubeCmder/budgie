from __future__ import annotations

from enum import Enum, Flag, auto
from typing import Any, Optional

from budgie.graph import Id, Node, node
from budgie.ledger.records.categories import CategoryRecord
from budgie.ledger.records.refs import Ref
from budgie.ledger.records.rules import RuleRecord
from budgie.ledger.records.transaction import TransactionRecord


class CategorizationSource(Enum):
    """How a transaction came to be categorized.

    ``IMPORTED`` (a CSV Category column) is kept distinct for provenance but is
    treated as manual everywhere: the user stated the category explicitly.
    """
    MANUAL       = "manual"
    AUTO_REGEX   = "auto_regex"
    AUTO_KEYWORD = "auto_keyword"
    IMPORTED     = "imported"

    @property
    def is_auto(self) -> bool:
        """True for engine-assigned sources."""
        return self in (CategorizationSource.AUTO_REGEX, CategorizationSource.AUTO_KEYWORD)

    @property
    def is_manual(self) -> bool:
        """True for manual-class sources (hand-assigned or imported)."""
        return not self.is_auto


#: The ``transaction_id`` of a categorization that does not say which transaction it is for yet: ``LedgerState`` fills it
#: in from the key it is written under, and the kernel refuses a categorization that still holds it (no transaction has
#: the nil id).
NO_TRANSACTION: Id[TransactionRecord] = Id.unassigned(TransactionRecord)


_NO_ID: Id[Any] = Id.unassigned(object)  # shared: the placeholder of a record whose derived id is not known yet


@node
class Categorization(Node, identity=("transaction_id",)):
    """Categorization metadata for one transaction (stored in ``LedgerState.categorizations``).

    A transaction is uncategorized exactly when it has no entry in the map, so
    there is no "uncategorized" instance. ``target_id`` references a category
    node at any level, which is what makes type-only or category-only
    categorization possible.

    A categorization is built without saying which transaction it is for (``Categorization(target_id)``): the state
    that stores it fills ``transaction_id`` in from the key. The id of the record is derived from the transaction, so
    a transaction has at most one. Two categorizations are equal when they say the same thing, and the transaction
    counts only when both name one, so the one a caller built equals the one the state kept.

    Prototype shape
    """
    target_id:       Ref[CategoryRecord]
    source:          CategorizationSource = CategorizationSource.MANUAL
    confidence:      float                = 100.0
    matched_pattern: Optional[str]        = None
    matched_rule_id: Optional[Ref[RuleRecord]] = None
    transaction_id:  Ref[TransactionRecord] = NO_TRANSACTION

    def for_transaction(self, transaction_id: Ref[TransactionRecord]) -> Categorization:
        """The same categorization, said of another transaction (its id is derived again by the kernel).

        Parameters
        ----------
        transaction_id : TransactionId
            The transaction it is for.

        Returns
        -------
        Categorization
            A copy with ``transaction_id`` set. It skips ``__init__``: only the transaction differs, and the record
            was checked when it was built (a state fills this in for every categorization it is given).
        """
        made = object.__new__(Categorization)
        put = object.__setattr__
        put(made, "target_id", self.target_id)
        put(made, "source", self.source)
        put(made, "confidence", self.confidence)
        put(made, "matched_pattern", self.matched_pattern)
        put(made, "matched_rule_id", self.matched_rule_id)
        put(made, "transaction_id", transaction_id)
        put(made, "id", _NO_ID)
        return made

    def _content(self) -> tuple[Any, ...]:
        """What the categorization says, apart from the transaction it is for."""
        return self.target_id, self.source, self.confidence, self.matched_pattern, self.matched_rule_id

    def __eq__(self, other: object) -> bool:
        if other.__class__ is not self.__class__:
            return NotImplemented
        assert isinstance(other, Categorization)
        if self._content() != other._content():
            return False
        return not self.transaction_id.int or not other.transaction_id.int or self.transaction_id == other.transaction_id

    def __hash__(self) -> int:
        return hash(self._content())


class OverridePolicy(Flag):
    """Which existing categorizations an automatic run may replace.

    There are two protection classes. AUTO assignments come from rules and can be derived again.
    MANUAL ones were stated by the user, by hand or in an import file, and share one flag.
    Combine flags with ``|``, for example ``OverridePolicy.AUTO | OverridePolicy.HIGHER_CONFIDENCE``.

    Presets
    -------
    SAFE
        Categorize what is uncategorized and replace auto assignments. Never touch manual ones.
        This is the policy for a re-run after the rules changed.
    AUTO_ONLY
        Like SAFE, but replace an auto assignment only with one of at least the same confidence.
    ALL
        Replace everything. Dangerous.
    """
    NONE              = 0
    UNCATEGORIZED     = auto()  # categorize transactions that have no categorization
    AUTO              = auto()  # replace categorizations made by rules
    MANUAL            = auto()  # replace categorizations made by the user
    HIGHER_CONFIDENCE = auto()  # replace only when the new confidence is not lower

    AUTO_ONLY = UNCATEGORIZED | AUTO | HIGHER_CONFIDENCE
    SAFE      = UNCATEGORIZED | AUTO
    ALL       = UNCATEGORIZED | AUTO | MANUAL

    def can_override(self, existing: Optional[Categorization], new_confidence: float) -> bool:
        """Whether a new automatic assignment may replace what a transaction has now.

        Parameters
        ----------
        existing : Categorization or None
            The current categorization, ``None`` when the transaction has none.
        new_confidence : float
            The confidence (0-100) of the assignment that would replace it.

        Returns
        -------
        bool
            True when this policy allows the replacement.
        """
        if existing is None:
            return bool(self & OverridePolicy.UNCATEGORIZED)
        if existing.source.is_manual:
            if not self & OverridePolicy.MANUAL:
                return False
        elif not self & OverridePolicy.AUTO:
            return False
        if self & OverridePolicy.HIGHER_CONFIDENCE:
            return new_confidence >= existing.confidence
        return True
