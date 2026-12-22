"""A refused commit of the kernel, said the way ``LedgerState`` always said it: a ``ValueError``.

The kernel refuses a change with ``CommitRejected`` and a list of structured violations. The ledger's callers (the
interface, the importers, the tests) read the ``ValueError`` of its ``with_*`` methods, whose text names the kind of
reference or rule that failed and the ids at fault, so the translation lives here, in one table.
"""
from __future__ import annotations

from typing import Final

from budgie.graph import CommitRejected, Violation
from budgie.ledger.records.account import AccountRecord
from budgie.ledger.records.categories import CategoryRecord
from budgie.ledger.records.categorization import Categorization
from budgie.ledger.records.goals import GoalRecord
from budgie.ledger.records.groups import MembershipRecord
from budgie.ledger.records.rules import RuleRecord
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.schema import LEVEL_INCONSISTENT

#: ``(record type, field)`` of a reference to the text that says it points nowhere, in the order the refusals are
#: reported when a write breaks several (the first one found is the one raised).
DANGLING: Final[tuple[tuple[type, str, str], ...]] = (
    (AccountRecord, "owner_id", "Accounts reference unknown owners"),
    (TransactionRecord, "account_id", "Transactions reference unknown accounts"),
    (CategoryRecord, "parent_id", "Categories reference unknown parents"),
    (Categorization, "transaction_id", "Categorizations reference unknown transactions"),
    (Categorization, "target_id", "Categorizations reference unknown categories"),
    (Categorization, "matched_rule_id", "Categorizations reference unknown rules"),
    (MembershipRecord, "group_id", "Memberships reference unknown groups"),
    (MembershipRecord, "transaction_id", "Memberships reference unknown transactions"),
    (GoalRecord, "category_id", "Goals reference unknown categories"),
    (GoalRecord, "group_id", "Goals reference unknown groups"),
    (RuleRecord, "category_id", "Rules reference unknown categories"),
)

_LEVELS: Final = "Categories have a level inconsistent with their parent"

#: What a violation says about a reference that does not resolve.
_REFERENCE_KINDS: Final = frozenset({"dangling", "wrong_kind"})


def refusal(error: CommitRejected) -> ValueError:
    """The ``ValueError`` a ``LedgerState`` method raises for a commit the kernel refused.

    Parameters
    ----------
    error : CommitRejected
        The refusal, with every violation found.

    Returns
    -------
    ValueError
        For a reference that points at nothing (or at the wrong kind): ``"<what>: ['<id>', ...]"``, naming the
        missing ids, for the first kind of reference that failed (the order of ``DANGLING``). For a level that
        does not follow its parent: the same shape, naming the categories. For any other violation (a root that
        is not one of the four kinds, a categorization that names no transaction yet, two ids that clash ...):
        the kernel's own sentences, joined.
    """
    violations = error.violations
    for cls, field, message in DANGLING:
        missing = {str(v.target) for v in violations
                   if v.kind in _REFERENCE_KINDS and v.node_type is cls and v.field == field}
        if missing:
            return ValueError(f"{message}: {sorted(missing)}")
    levels = {str(v.id) for v in violations if v.kind == "rule" and v.target == LEVEL_INCONSISTENT}
    if levels:
        return ValueError(f"{_LEVELS}: {sorted(levels)}")
    return ValueError("; ".join(_sentence(v) for v in violations))


def _sentence(violation: Violation) -> str:
    """The kernel's own sentence for a violation."""
    return violation.message
