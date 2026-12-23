from __future__ import annotations

from typing import Optional, Iterator

from budgie.ledger.ids import CategoryId, Id
from budgie.ledger.graph.node import Node, PATH_SEP, LabeledChange, CreateChange
from budgie.ledger.graph.transaction_node import TransactionNode
from budgie.ledger.records.categories import CategoryRecord, CategoryLevel, CategoryType
from budgie.ledger.violations import CategoryTooDeep, LedgerRefused


class CategoryNode(Node[CategoryId, CategoryRecord]):
    """A node in the category tree, at any level."""
    __slots__ = ()
    _store = "categories"

    @property
    def name(self) -> str:
        return self.raw.name

    @property
    def level(self) -> CategoryLevel:
        return self.raw.level

    @property
    def parent(self) -> Optional["CategoryNode"]:
        parent_id = self.raw.parent_id
        return None if parent_id is None else self.ledger.categories[parent_id]

    @property
    def children(self) -> tuple["CategoryNode", ...]:
        """Direct children, sorted by name."""
        return self.ledger.categories.children_of(self._id)

    @property
    def ancestors(self) -> tuple["CategoryNode", ...]:
        """Parent chain, nearest first, ending at the level-One root."""
        chain: list[CategoryNode] = []
        node = self.parent
        while node is not None:
            chain.append(node)
            node = node.parent
        return tuple(chain)

    @property
    def root(self) -> "CategoryNode":
        """The level-One ancestor (this node itself when it is level One)."""
        return self.ancestors[-1] if self.ancestors else self

    def descendants(self) -> Iterator["CategoryNode"]:
        """Depth-first, name-sorted iteration over the whole subtree (excluding self)."""
        for child in self.children:
            yield child
            yield from child.descendants()

    @property
    def path(self) -> str:
        """Display path from the root, e.g. ``"Expense > Food > Groceries"``."""
        return PATH_SEP.join(n.name for n in (*reversed(self.ancestors), self))

    @property
    def type(self) -> Optional[CategoryType]:
        """The category type, read from the level-One root's name (``None`` if it is not a known type)."""
        try:
            return CategoryType(self.root.name)
        except ValueError:
            return None

    def transactions(self, *, include_descendants: bool = True) -> Iterator[TransactionNode]:
        """Lazily yield transactions assigned to this category.

        Parameters
        ----------
        include_descendants : bool, default True
            Also include transactions assigned to anything in the subtree.
        """
        ids: list[CategoryId] = [self._id]
        if include_descendants:
            ids.extend(d.id for d in self.descendants())
        txns = self.ledger.transactions
        index = self._state.index
        return (txns[t] for cat_id in ids for t in index.txns_for_category(cat_id))

    def rename(self, name: str) -> LabeledChange:
        """Build a change renaming this category."""
        return self._edit(f"Rename category to {name!r}", name=name)

    def delete(self) -> LabeledChange:
        """Build a change deleting this category, its whole subtree and all their categorizations."""
        return self._delete(f"Delete category {self.path!r}")

    def add_child(self, name: str) -> CreateChange[CategoryId]:
        """Build a change adding a child one level below (``.new_id`` holds its id).

        Raises
        ------
        LedgerRefused
            (a ``ValueError``) Immediately, if this node is already at the deepest level.
        """
        if self.level >= max(CategoryLevel):
            raise LedgerRefused([CategoryTooDeep(self.path, self.level.name)])
        return _add_category(name, CategoryLevel(self.level + 1), self._id)


def _add_category(name: str, level: CategoryLevel, parent_id: Optional[CategoryId]) -> CreateChange[CategoryId]:
    """Build a change creating a category node with a pre-generated id."""
    new_id: CategoryId = Id.new(CategoryRecord)
    return CreateChange(
        lambda state: state.with_categories([CategoryRecord(new_id, name, level, parent_id)]),
        f"Add category {name!r}", (new_id,),
    )
