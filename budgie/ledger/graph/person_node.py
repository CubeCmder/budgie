from __future__ import annotations

from typing import TYPE_CHECKING

from budgie.ledger.ids import PersonId
from budgie.ledger.graph.node import Node, LabeledChange
from budgie.ledger.records.person import PersonRecord

if TYPE_CHECKING:
    from budgie.ledger.graph.account_node import AccountNode


class PersonNode(Node[PersonId, PersonRecord]):
    """A household member."""
    __slots__ = ()
    _store = "persons"

    @property
    def name(self) -> str:
        return self.raw.name

    @property
    def color(self) -> str:
        return self.raw.color

    @property
    def accounts(self) -> tuple["AccountNode", ...]:
        """Accounts owned by this person (shared accounts excluded)."""
        return self.ledger.accounts.of_person(self._id)

    def rename(self, name: str) -> LabeledChange:
        """Build a change renaming this person."""
        return self._edit(f"Rename person to {name!r}", name=name)

    def delete(self) -> LabeledChange:
        """Build a change deleting this person and, by cascade, their accounts and data."""
        return self._delete(f"Delete person {self.name!r}")
