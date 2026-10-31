"""
budgie/gui/logic/category_filter.py

The category filter as a tree, without any Qt: the nodes of the tree window, how the keys other pages send
("show this category's transactions") become the keys of the tree, and the one-line summary of a selection.

A *leaf key* names one bucket of transactions, the most specific one a transaction can be filed under (see
``Entry.filter_key``): ``"uncat"``, ``("type", "Expense")``, ``("cat", id)`` and ``("sub", id)``. A selection is a
set of leaf keys. A category that has subcategories is a container in the tree; transactions filed at the
category itself get a leaf of their own, "Directly in Food", so every box of the tree is the plain sum of its
children.
"""
from __future__ import annotations

from collections.abc import Hashable, Iterable, Mapping
from dataclasses import dataclass
from typing import Optional

from budgie.analysis.entries import CategoryGroup
from budgie.ledger.records.categories import CategoryType

OTHER_TYPE = "Other"


@dataclass(frozen=True)
class CategoryNode:
    """One line of the category tree.

    Attributes
    ----------
    label : str
        What the line says ("Food", "Groceries", "Directly in Food").
    kind : str
        ``"uncat"``, ``"type"``, ``"cat"``, ``"sub"`` or ``"own"`` (transactions filed at the parent itself).
    key : Hashable or None
        The leaf key for a leaf; ``None`` for a container.
    ref : object or None
        The id of the category the line stands for (``None`` for ``uncat`` and ``type`` lines).
    count : int
        Transactions under the line (for a container, the sum of its children).
    children : tuple[CategoryNode, ...]
        The lines below; empty for a leaf.
    """

    label: str
    kind: str
    key: Optional[Hashable]
    ref: object
    count: int
    children: tuple["CategoryNode", ...] = ()

    @property
    def is_leaf(self) -> bool:
        """Whether the line is a bucket of transactions (it has no children)."""
        return not self.children

    def leaf_keys(self) -> frozenset[Hashable]:
        """The keys of every leaf in this line's subtree (a leaf gives its own key)."""
        if self.is_leaf:
            return frozenset() if self.key is None else frozenset({self.key})
        return frozenset().union(*(child.leaf_keys() for child in self.children))


def _container_count(children: Iterable[CategoryNode]) -> int:
    return sum(child.count for child in children)


def build_tree(groups: Iterable[CategoryGroup], counts: Mapping[Hashable, int], *, extra_type_keys: Iterable[str] = ()) -> list[CategoryNode]:
    """Build the tree: Uncategorized, then each type with its categories and their subcategories.

    Parameters
    ----------
    groups : Iterable[CategoryGroup]
        The categories (level two) with their subcategories, from ``CategoryView.groups()``.
    counts : Mapping[Hashable, int]
        Transactions per leaf key (``Entry.filter_key``); a missing key counts 0.
    extra_type_keys : Iterable[str]
        Names of type-level buckets that hold transactions although no category is listed under them (a
        transaction filed straight at a level-one category that is not one of the four types).

    Returns
    -------
    list[CategoryNode]
        ``Uncategorized`` first, then one container per type in the order Income, Savings, Expense, Transfer,
        and ``Other`` last when there is something in it. Types with nothing in them are left out.
    """
    roots = [CategoryNode("Uncategorized", "uncat", "uncat", None, counts.get("uncat", 0))]
    by_type: dict[str, list[CategoryGroup]] = {}
    for group in groups:
        by_type.setdefault(group.cat_type.value if group.cat_type is not None else OTHER_TYPE, []).append(group)
    names = [t.value for t in CategoryType] + [OTHER_TYPE]
    stray = [name for name in extra_type_keys if name not in names]
    for name in names:
        categories = []
        for group in by_type.get(name, []):
            subs = [CategoryNode(sub_name, "sub", ("sub", sub_id), sub_id, counts.get(("sub", sub_id), 0))
                    for sub_id, sub_name in group.subs]
            own = counts.get(("cat", group.id), 0)
            if not subs:
                categories.append(CategoryNode(group.name, "cat", ("cat", group.id), group.id, own))
                continue
            children = list(subs)
            if own:
                children.append(CategoryNode(f"Directly in {group.name}", "own", ("cat", group.id), group.id, own))
            categories.append(CategoryNode(group.name, "cat", None, group.id, _container_count(children), tuple(children)))
        children = list(categories)
        # Transactions filed straight at the type ("Directly in Expense"); under "Other", those of unknown types.
        for key_name in ([name] if name != OTHER_TYPE else stray):
            own = counts.get(("type", key_name), 0)
            if own:
                children.append(CategoryNode(f"Directly in {key_name}", "own", ("type", key_name), None, own))
        if children:
            roots.append(CategoryNode(name, "type", None, None, _container_count(children), tuple(children)))
    return roots


def all_leaf_keys(roots: Iterable[CategoryNode]) -> frozenset[Hashable]:
    """Every leaf key of the tree."""
    return frozenset().union(*(node.leaf_keys() for node in roots)) if roots else frozenset()


def _find_container(roots: Iterable[CategoryNode], ref: object) -> Optional[CategoryNode]:
    """The category line (leaf or container) whose ``ref`` is ``ref``, anywhere in the tree."""
    for node in roots:
        if node.kind in ("cat", "sub") and node.ref == ref:
            return node
        found = _find_container(node.children, ref)
        if found is not None:
            return found
    return None


def expand_keys(keys: Iterable[Hashable], roots: list[CategoryNode]) -> frozenset[Hashable]:
    """Turn keys in the *roll-up* vocabulary into leaf keys of the tree.

    Other pages say "the transactions of category X" with ``("cat", id)``, meaning X and everything below it.
    In the tree that is X's own bucket plus every subcategory bucket. ``("direct", id)`` is the other way round: only
    what is filed at the category itself, not at one of its subcategories.

    Parameters
    ----------
    keys : Iterable[Hashable]
        ``"uncat"``, ``("type", name)``, ``("cat", id)``, ``("direct", id)`` or ``("sub", id)``.
    roots : list[CategoryNode]
        The tree from ``build_tree``.

    Returns
    -------
    frozenset[Hashable]
        Leaf keys. A ``("cat", id)`` that is a container expands to all its leaves, a ``("direct", id)`` to the
        category's own bucket; any other key is kept as it is.
    """
    result: set[Hashable] = set()
    for key in keys:
        if isinstance(key, tuple) and key and key[0] == "direct":
            result.add(("cat", key[1]))
            continue
        if isinstance(key, tuple) and key and key[0] == "cat":
            node = _find_container(roots, key[1])
            if node is not None:
                result |= node.leaf_keys()
                continue
        result.add(key)
    return frozenset(result)


def selection_summary(roots: list[CategoryNode], selected: frozenset[Hashable], limit: int = 3) -> str:
    """Say in one line what a selection is.

    Parameters
    ----------
    roots : list[CategoryNode]
        The tree.
    selected : frozenset[Hashable]
        The selected leaf keys.
    limit : int
        Most names to list before "+N more".

    Returns
    -------
    str
        ``"All categories"``, ``"None selected"``, or the names of what is selected: a line that is entirely
        selected by its name ("Food"), a partly selected one by its selected parts ("Transport › Fuel").
    """
    everything = all_leaf_keys(roots)
    chosen = selected & everything
    if chosen == everything:
        return "All categories"
    if not chosen:
        return "None selected"
    names: list[str] = []

    def walk(node: CategoryNode, trail: tuple[str, ...]) -> None:
        leaves = node.leaf_keys()
        picked = leaves & chosen
        if not picked:
            return
        if picked == leaves:
            names.append(" › ".join((*trail, node.label)) if node.kind in ("sub", "own") else node.label)
            return
        # Partly selected: name the selected parts. Types do not appear in the trail, to keep names short.
        for child in node.children:
            walk(child, trail if node.kind == "type" else (*trail, node.label))

    for root in roots:
        walk(root, ())
    shown = names[:limit]
    return ", ".join(shown) + (f" +{len(names) - limit} more" if len(names) > limit else "")


def selected_count(roots: list[CategoryNode], selected: frozenset[Hashable]) -> tuple[int, int, int]:
    """How much a selection covers.

    Returns
    -------
    tuple[int, int, int]
        ``(buckets selected, buckets in all, transactions selected)``. A bucket is a leaf of the tree.
    """
    everything = all_leaf_keys(roots)
    chosen = selected & everything
    counts: dict[Hashable, int] = {}

    def collect(node: CategoryNode) -> None:
        if node.is_leaf and node.key is not None:
            counts[node.key] = node.count
        for child in node.children:
            collect(child)

    for root in roots:
        collect(root)
    return len(chosen), len(everything), sum(counts[key] for key in chosen)
