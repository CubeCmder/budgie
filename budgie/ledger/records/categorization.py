from dataclasses import dataclass
from enum import Enum, Flag, auto
from typing import Optional

from budgie.ledger.ids import CategoryId, RuleId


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


@dataclass(frozen=True)
class Categorization:
    """Categorization metadata for one transaction (stored in ``LedgerState.categorizations``).

    A transaction is uncategorized exactly when it has no entry in the map, so
    there is no "uncategorized" instance. ``target_id`` references a category
    node at any level, which is what makes type-only or category-only
    categorization possible.

    Prototype shape
    """
    target_id:       CategoryId
    source:          CategorizationSource = CategorizationSource.MANUAL
    confidence:      float                = 100.0
    matched_pattern: Optional[str]        = None
    matched_rule_id: Optional[RuleId]     = None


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
