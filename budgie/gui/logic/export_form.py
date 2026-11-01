"""
budgie/gui/logic/export_form.py

The Export page without any Qt: what its boxes mean for the export, how the category tree keeps its choices sound, and
the words for the summary. The export itself is ``budgie.interchange.exporter``; this module only turns what the person
ticked into an ``ExportSelection`` and what came back into lines of text.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from typing import Optional

from budgie.gui.logic.text import plural
from budgie.interchange.exporter import ExportCounts, ExportSelection
from budgie.ledger.ids import AccountId, CategoryId
from budgie.ledger.records.categories import CategoryRecord
from budgie.ledger.state import LedgerState


@dataclass(frozen=True)
class ExportChoice:
    """What the boxes of the page say.

    Attributes
    ----------
    accounts : frozenset[AccountId]
        The accounts that are checked.
    first, last : date or None
        The first and last day, as shown. ``None`` when there is no data to give a span.
    categories : frozenset[CategoryId]
        The category definitions that are checked.
    keep_categorizations, keep_rules, keep_groups : bool
        The three "include" boxes.
    """

    accounts: frozenset[AccountId]
    first: Optional[date]
    last: Optional[date]
    categories: frozenset[CategoryId]
    keep_categorizations: bool = True
    keep_rules: bool = True
    keep_groups: bool = True


def to_selection(choice: ExportChoice, all_accounts: frozenset[AccountId], all_categories: frozenset[CategoryId],
                 span: Optional[tuple[date, date]]) -> ExportSelection:
    """The selection that the boxes describe.

    A box that takes everything becomes "no limit" (``None``), so the selection says "all" and not "these ids".

    Parameters
    ----------
    choice : ExportChoice
        The state of the boxes.
    all_accounts, all_categories : frozenset
        Every account and every category of the ledger.
    span : tuple[date, date] or None
        The first and last day of the transactions, or ``None`` when there are none. A date at an end of the span is
        no limit.

    Returns
    -------
    ExportSelection
        What to take.
    """
    first = None if span is None or choice.first is None or choice.first <= span[0] else choice.first
    last = None if span is None or choice.last is None or choice.last >= span[1] else choice.last
    return ExportSelection(
        accounts=None if choice.accounts >= all_accounts else choice.accounts,
        first=first,
        last=last,
        categories=None if choice.categories >= all_categories else choice.categories,
        keep_categorizations=choice.keep_categorizations,
        keep_rules=choice.keep_rules,
        keep_groups=choice.keep_groups,
    )


@dataclass(frozen=True)
class CategoryItem:
    """One line of the category tree of the page.

    Attributes
    ----------
    id : CategoryId
        The category.
    label : str
        Its name.
    parent_id : CategoryId or None
        The category above it; ``None`` for a type.
    children : tuple[CategoryItem, ...]
        The lines below, by name.
    """

    id: CategoryId
    label: str
    parent_id: Optional[CategoryId]
    children: tuple["CategoryItem", ...] = ()


def category_tree(state: LedgerState) -> list[CategoryItem]:
    """The categories as a tree, each level by name.

    Parameters
    ----------
    state : LedgerState
        The ledger.

    Returns
    -------
    list[CategoryItem]
        The types, each with its categories and their subcategories.
    """
    below: dict[Optional[CategoryId], list[CategoryRecord]] = {}
    for record in state.categories.values():
        below.setdefault(record.parent_id, []).append(record)

    def build(record: CategoryRecord) -> CategoryItem:
        kids = sorted(below.get(record.id, ()), key=lambda r: (r.name.lower(), str(r.id)))
        return CategoryItem(record.id, record.name, record.parent_id, tuple(build(k) for k in kids))

    roots = sorted(below.get(None, ()), key=lambda r: (r.name.lower(), str(r.id)))
    return [build(r) for r in roots]


def parents_of(roots: Iterable[CategoryItem]) -> dict[CategoryId, Optional[CategoryId]]:
    """The parent of every line of the tree.

    Parameters
    ----------
    roots : Iterable[CategoryItem]
        The tree.

    Returns
    -------
    dict[CategoryId, CategoryId or None]
        Each category with the category above it.
    """
    found: dict[CategoryId, Optional[CategoryId]] = {}

    def walk(item: CategoryItem) -> None:
        found[item.id] = item.parent_id
        for child in item.children:
            walk(child)

    for root in roots:
        walk(root)
    return found


def after_check(checked: frozenset[CategoryId], changed: CategoryId, on: bool,
                parents: Mapping[CategoryId, Optional[CategoryId]]) -> frozenset[CategoryId]:
    """The checked categories after one box was ticked or cleared, kept sound.

    A category cannot exist without the ones above it, so ticking a box ticks the boxes above it, and clearing a box
    clears the boxes below it. Ticking a category does not tick the ones below it: the person chooses those.

    Parameters
    ----------
    checked : frozenset[CategoryId]
        The boxes that were ticked.
    changed : CategoryId
        The box that was clicked.
    on : bool
        Whether it is now ticked.
    parents : Mapping[CategoryId, CategoryId or None]
        The parent of every category (see ``parents_of``).

    Returns
    -------
    frozenset[CategoryId]
        The boxes that are ticked now.
    """
    result = set(checked)
    if on:
        node: Optional[CategoryId] = changed
        while node is not None:
            result.add(node)
            node = parents.get(node)
        return frozenset(result)
    result.discard(changed)
    # Clear what lies below: repeat until no ticked box has an unticked parent.
    while True:
        orphans = {c for c in result if parents.get(c) is not None and parents[c] not in result}
        if not orphans:
            return frozenset(result)
        result -= orphans


def count_lines(counts: ExportCounts) -> list[str]:
    """The lines that say what the export holds, one for each kind that is not empty.

    Parameters
    ----------
    counts : ExportCounts
        What the export holds.

    Returns
    -------
    list[str]
        For example ``["2 persons", "3 accounts", "120 transactions"]``; an empty list when there is nothing.
    """
    kinds = (
        (counts.persons, "person", "persons"), (counts.accounts, "account", "accounts"),
        (counts.transactions, "transaction", "transactions"), (counts.categories, "category", "categories"),
        (counts.categorizations, "categorization", "categorizations"), (counts.rules, "rule", "rules"),
        (counts.groups, "group", "groups"), (counts.memberships, "group membership", "group memberships"),
    )
    return [plural(n, one, many) for n, one, many in kinds if n]


def default_file_name(project_name: str) -> str:
    """The name the save dialog starts with.

    Parameters
    ----------
    project_name : str
        The name of the open project (no folder, no suffix).

    Returns
    -------
    str
        For example ``"household - part"``, without a suffix.
    """
    return f"{project_name} - part"


__all__ = ["CategoryItem", "ExportChoice", "after_check", "category_tree", "count_lines", "default_file_name", "parents_of",
           "to_selection"]
