"""A refused commit of the kernel, said the way ``LedgerState`` always said it: a ``ValueError``.

The kernel refuses a change with ``CommitRejected`` and a list of structured violations. The ledger's callers (the
interface, the importers, the tests) read the ``ValueError`` of its ``with_*`` methods, whose text names the kind of
reference or rule that failed and the ids at fault, so the translation lives here, in one table.
"""
from __future__ import annotations

from collections.abc import Iterable
from typing import Final, Optional
from uuid import UUID

from budgie.graph import CommitRejected, Graph, Node, Violation
from budgie.ledger.records.account import AccountRecord
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord
from budgie.ledger.records.categorization import Categorization
from budgie.ledger.records.goals import GoalRecord
from budgie.ledger.records.groups import MembershipRecord
from budgie.ledger.records.person import PersonRecord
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


def refusal(error: CommitRejected, before: Optional[Graph] = None, written: Iterable[Node] = ()) -> ValueError:
    """The ``ValueError`` a ``LedgerState`` method raises for a commit the kernel refused.

    Parameters
    ----------
    error : CommitRejected
        The refusal, with every violation found.
    before : Graph, optional
        The graph the commit started from, to find the record that a clashing name belongs to and the owner or the
        parent it is under. Without it a clash is told in the kernel's words (ids).
    written : Iterable[Node], optional
        The records the commit wrote (``put``), which may clash with each other and hold the name that was refused.

    Returns
    -------
    ValueError
        For a reference that points at nothing (or at the wrong kind): ``"<what>: ['<id>', ...]"``, naming the
        missing ids, for the first kind of reference that failed (the order of ``DANGLING``). For a level that
        does not follow its parent: the same shape, naming the categories. For anything else, the sentences of the
        violations joined with ``"; "``: a name that an owner or a parent already has is said by the names of the
        owner or the parent (see ``_name_clash``), and the other violations in the kernel's own sentences (a root
        that is not one of the four kinds, a categorization that names no transaction yet, two ids that clash ...).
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
    if before is None:
        return ValueError("; ".join(_sentence(v) for v in violations))
    kept: dict[UUID, Node] = {each.id: each for each in written}
    sentences: list[str] = []
    for violation in violations:
        text = _name_clash(violation, before, kept) if violation.kind == "unique" else None
        text = text if text is not None else _sentence(violation)
        if text and text not in sentences:
            sentences.append(text)
    return ValueError("; ".join(sentences))


def _sentence(violation: Violation) -> str:
    """The kernel's own sentence for a violation."""
    return violation.message


def _name_clash(violation: Violation, before: Graph, written: dict[UUID, Node]) -> Optional[str]:
    """Say a refused name by the owner or the parent it clashes under.

    Parameters
    ----------
    violation : Violation
        A ``"unique"`` violation.
    before : Graph
        The graph the commit started from.
    written : dict[UUID, Node]
        The records of the commit by id.

    Returns
    -------
    str or None
        For an account: ``"Ana already has an account called 'Chequing'"``, or ``"There is already a shared account
        called 'Chequing'"``. For a category: ``"'Expense > Food' already has a category called 'Coffee'"`` (a
        subcategory below level Two) or ``"There is already a level-One category called 'Expense'"``. When the name
        held differs only by case or surrounding spaces, the held spelling is named and the new one is said to be the
        same name. ``""`` (to be left out) when the holder was written by the same commit and was written after it:
        the kernel reports both records of a clash, and the sentence is said once, by the one written later, so the one
        written first is the one that holds the name. ``None`` when the violation is of
        another type, or the record that holds the name is not found.
    """
    cls = violation.node_type
    record = written.get(violation.id) if violation.id is not None else None
    if record is None or cls not in (AccountRecord, CategoryRecord):
        return None
    holder: Optional[Node]
    if isinstance(record, AccountRecord):
        holder = _holder(AccountRecord, record, before, written)
        if holder is None or not isinstance(holder, AccountRecord):
            return None
        if _comes_later(holder, record, written):
            return ""
        where = _owner_clause(record.owner_id, before, written)
        return f"{where} account called {_said(holder.name, record.name)}"
    if not isinstance(record, CategoryRecord):  # pragma: no cover - narrowed above
        return None
    holder = _holder(CategoryRecord, record, before, written)
    if holder is None or not isinstance(holder, CategoryRecord):
        return None
    if _comes_later(holder, record, written):
        return ""
    said = _said(holder.name, record.name)
    if record.parent_id is None:
        return f"There is already a level-One category called {said}"
    noun = "category" if holder.level == CategoryLevel.Two else "subcategory"
    return f"{_path(record.parent_id, before, written)!r} already has a {noun} called {said}"


def _holder(cls: type, record: Node, before: Graph, written: dict[UUID, Node]) -> Optional[Node]:
    """The other record that holds the key of ``record``: one written with it, else one the graph already had.

    Parameters
    ----------
    cls : type
        ``AccountRecord`` or ``CategoryRecord``.
    record : Node
        The record whose name was refused.
    before : Graph
        The graph the commit started from.
    written : dict[UUID, Node]
        The records of the commit by id.

    Returns
    -------
    Node or None
        The holder, or ``None`` when none is found (the holder was itself rewritten by the commit to another key).
    """
    key = before.schema.unique(cls)[0]
    wanted = key.of(record)
    for each in written.values():       # in the order the caller wrote them
        if isinstance(each, cls) and each.id != record.id and key.of(each) == wanted:
            return each
    owner_field, name_field = key.fields
    found = before.find(cls, **{owner_field: getattr(record, owner_field), name_field: getattr(record, name_field)})
    return found if found is not None and found.id not in written else None


def _comes_later(holder: Node, record: Node, written: dict[UUID, Node]) -> bool:
    """Whether ``holder`` was written by the commit after ``record`` (a record of the graph is never later)."""
    if holder.id not in written:
        return False
    order = list(written)
    return order.index(holder.id) > order.index(record.id)


def _said(held: str, asked: str) -> str:
    """The name that is held, with the name asked for when it is spelt differently."""
    if held == asked:
        return repr(held)
    return f"{held!r} ({asked!r} is the same name: case and the spaces around a name do not count)"


def _owner_clause(owner_id: Optional[UUID], before: Graph, written: dict[UUID, Node]) -> str:
    """``"Ana already has an"`` or ``"There is already a shared"``, the start of an account clash."""
    if owner_id is None:
        return "There is already a shared"
    owner = written.get(owner_id) or before.all(PersonRecord).get(owner_id)
    return f"{owner.name if isinstance(owner, PersonRecord) else owner_id} already has an"


def _path(category_id: UUID, before: Graph, written: dict[UUID, Node]) -> str:
    """The names of a category and its ancestors, ``"Expense > Food"``."""
    names: list[str] = []
    seen: set[UUID] = set()
    current: Optional[UUID] = category_id
    while current is not None and current not in seen:
        seen.add(current)
        found = written.get(current) or before.all(CategoryRecord).get(current)
        if not isinstance(found, CategoryRecord):
            break
        names.append(found.name)
        current = found.parent_id
    return " > ".join(reversed(names))
