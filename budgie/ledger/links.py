"""The references between the stores of a ``LedgerState``, declared once.

A *link* says that records of one store (the children) point at records of another (the parents),
and what happens in two situations:

* **A child is written.** If the link is ``enforce``d, the parent it names must exist, so an
  orphan can never be represented.
* **A parent is deleted.** ``on_delete`` decides the fate of its children: they are deleted too
  (``CASCADE``), they stay with the reference emptied (``CLEAR``), or they stay as they are and
  point at nothing (``KEEP``).

``LedgerState`` reads this table to check writes and to cascade deletions, so adding a connection
means adding one ``Link`` here (plus the index relation that lists children by parent, if the link
needs one). No mutation method is edited.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from enum import Enum
from typing import Any, Optional

from budgie.ledger.index import SPECS


class OnDelete(Enum):
    """What happens to the children of a deleted parent."""
    CASCADE = "cascade"  # the children are deleted too
    CLEAR = "clear"      # the children stay; the reference is emptied with ``Link.clear``
    KEEP = "keep"        # the children stay, now pointing at nothing


@dataclass(frozen=True)
class Link:
    """One kind of reference between two stores.

    Attributes
    ----------
    parent : str
        Name of the store holding the referenced records.
    on_delete : OnDelete
        Fate of the children when a parent is deleted.
    message : str
        Error text when a write names a missing parent, for example "Accounts reference unknown owners".
    relation : str, optional
        Name of the ``StateIndex`` relation that lists children by parent. The child store and
        the way to read the reference from a child both come from its spec.
    child : str, optional
        For a *same-key* link, the child store, whose own keys are the references (a
        categorization is keyed by the id of its transaction). Exactly one of ``relation`` and
        ``child`` is given.
    enforce : bool
        Whether writing a child requires its parent to exist. Default true.
    clear : callable, optional
        For ``CLEAR``, returns a child with the reference emptied.
    """

    parent: str
    on_delete: OnDelete
    message: str
    relation: Optional[str] = None
    child: Optional[str] = None
    enforce: bool = True
    clear: Optional[Callable[[Any], Any]] = None

    def __post_init__(self) -> None:
        if (self.relation is None) == (self.child is None):
            raise ValueError("a link names either an index relation or a same-key child store")
        if self.on_delete is OnDelete.CLEAR and self.clear is None:
            raise ValueError("a CLEAR link needs a clear function")
        if self.relation is not None and self.relation not in SPECS:
            raise ValueError(f"unknown index relation {self.relation!r}")

    @property
    def child_store(self) -> str:
        """Name of the store holding the children."""
        return self.child if self.child is not None else SPECS[self.relation or ""].store

    @property
    def same_key(self) -> bool:
        """Whether the children are keyed by the id of their parent (one child at most per parent)."""
        return self.child is not None

    def reference(self, key: Any, record: Any) -> Any:
        """The id of the parent a child points at.

        Parameters
        ----------
        key : Any
            The child's key in its store.
        record : Any
            The child record.

        Returns
        -------
        Any
            The parent id, or ``None`` when the child points at no parent.
        """
        if self.same_key:
            return key
        return SPECS[self.relation or ""].key(record)


#: Every reference in the ledger. The order is the order checks run in, which fixes which error a
#: write with several problems reports first.
LINKS: tuple[Link, ...] = (
    Link("persons", OnDelete.CASCADE, "Accounts reference unknown owners", relation="accounts_by_owner"),
    Link("accounts", OnDelete.CASCADE, "Transactions reference unknown accounts", relation="txns_by_account"),
    Link("categories", OnDelete.CASCADE, "Categories reference unknown parents", relation="children_of"),
    Link("transactions", OnDelete.CASCADE, "Categorizations reference unknown transactions", child="categorizations"),
    Link("categories", OnDelete.CASCADE, "Categorizations reference unknown categories", relation="txns_by_category"),
    Link("rules", OnDelete.CLEAR, "Categorizations reference unknown rules", relation="categorizations_by_rule",
         clear=lambda categorization: replace(categorization, matched_rule_id=None)),
    # A group is only a view: deleting a group or a transaction removes the memberships and nothing else.
    Link("groups", OnDelete.CASCADE, "Memberships reference unknown groups", relation="members_by_group"),
    Link("transactions", OnDelete.CASCADE, "Memberships reference unknown transactions", relation="memberships_by_txn"),
    # A goal on nothing means nothing: it goes with its category or its group (an undo brings it back).
    Link("categories", OnDelete.CASCADE, "Goals reference unknown categories", relation="goals_by_category"),
    Link("groups", OnDelete.CASCADE, "Goals reference unknown groups", relation="goals_by_group"),
    # A rule outlives its category so it can be pointed at another one.
    Link("categories", OnDelete.KEEP, "", relation="rules_by_category", enforce=False),
)

__all__ = ["LINKS", "Link", "OnDelete"]
