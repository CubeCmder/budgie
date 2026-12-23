from __future__ import annotations

from enum import Enum, IntEnum
from typing import Final, Optional

from budgie.graph import Node, Normalize, OnDelete, Ref, get_normalizer, node, norm, ref
from budgie.ledger.ids import CategoryId
from budgie.ledger.violations import root_kind_sentence


class CategoryLevel(IntEnum):
    """How deep a category sits: One for a root (a kind), Two for a category, Three for a subcategory.

    It is the type of an *answer* (``LedgerState.level_of``), never a field: the tree says it.
    """

    One = 1
    Two = 2
    Three = 3


#: The deepest level a category may have (the tree is at most this deep).
DEEPEST_LEVEL: Final[CategoryLevel] = max(CategoryLevel)


class CategoryType(str, Enum):
    Income = "Income"
    Savings = "Savings"
    Expense = "Expense"
    Transfer = "Transfer"


def name_key(name: str) -> str:
    """A name as the ledger compares sibling names: the kernel's ``casefold_strip``, the one the unique key uses.

    Parameters
    ----------
    name : str
        A name as written, for example ``" STRASSE "``.

    Returns
    -------
    str
        The form that two names must differ in to be different: ``"strasse"`` for ``" STRASSE "`` and for ``"Straße"``.
    """
    return get_normalizer(Normalize.CASEFOLD_STRIP).apply(name)


def canonical_kind(name: str) -> Optional[str]:
    """The name of the kind a level-One category's name stands for, ignoring case and the spaces around it.

    Parameters
    ----------
    name : str
        What a person or a file wrote, for example ``" expense "``.

    Returns
    -------
    str or None
        The stored form, such as ``"Expense"``, or ``None`` when the name is not one of the four kinds.
    """
    wanted = name.strip().casefold()
    return next((kind.value for kind in CategoryType if kind.value.casefold() == wanted), None)


def refuse_root_name(name: str) -> str:
    """The sentence that says a level-One category must be one of the four kinds."""
    return root_kind_sentence(name, tuple(kind.value for kind in CategoryType))


@node
class CategoryRecord(Node, unique=[("parent_id", norm("name", Normalize.CASEFOLD_STRIP))]):
    """A node of the category tree. What sorts transactions into it is kept in rules (``RuleRecord``).

    The name is unique among the children of one parent, ignoring case and the spaces around it (the key is
    ``(parent_id, name)``), so the level-One roots, whose parent is ``None``, are one group too: no two share a
    kind.

    A category with no parent is a level-One root, and its name is one of the four ``CategoryType`` values (the
    schema checks it). The level is not a field: ``LedgerState.level_of`` derives it from the parents. ``parent_id``
    keeps its delete policy from before the kernel: deleting a category deletes its whole subtree.
    """
    id: CategoryId
    name: str
    parent_id: Optional[Ref[CategoryRecord]] = ref(on_delete=OnDelete.CASCADE, default=None)
    description: str = ""
