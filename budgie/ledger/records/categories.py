from __future__ import annotations

from enum import Enum, IntEnum
from typing import Optional

from budgie.graph import Node, OnDelete, get_normalizer, node, norm, ref
from budgie.ledger.ids import CategoryId
from budgie.ledger.records.refs import Ref


class CategoryLevel(IntEnum):
    One = 1
    Two = 2
    Three = 3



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
    return get_normalizer("casefold_strip").apply(name)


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
    kinds = ", ".join(kind.value for kind in CategoryType)
    return f"a level-One category is one of {kinds}, not {name!r}"


@node
class CategoryRecord(Node, unique=[("parent_id", norm("name", "casefold_strip"))]):
    """A node of the category tree. What sorts transactions into it is kept in rules (``RuleRecord``).

    The name is unique among the children of one parent, ignoring case and the spaces around it (the key is
    ``(parent_id, name)``), so the level-One roots, whose parent is ``None``, are one group too: no two share a
    kind.

    A category with no parent is a level-One root, and its name is one of the four ``CategoryType`` values (the
    schema checks it). ``parent_id`` keeps its delete policy from before the kernel: deleting a category
    deletes its whole subtree.
    """
    id: CategoryId  # type: ignore[assignment]  # Node types its id Id[Any]; a caller passes a plain UUID
    name: str
    level: CategoryLevel
    parent_id: Optional[Ref[CategoryRecord]] = ref(on_delete=OnDelete.CASCADE, default=None)
    description: str = ""
