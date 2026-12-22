"""Categories as an interchange subject: the category tree and the rules that sort into it.

A path is the identity of a category. The rules of a category travel with it: importing a category
creates its rules, and exporting a category writes the rules that target it.
"""
from __future__ import annotations

from collections.abc import Callable, Hashable, Iterable, Sequence
from dataclasses import dataclass
from typing import Optional
from uuid import uuid4

from budgie.ledger.ids import CategoryId, RuleId
from budgie.matching.matcher import describe
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord, canonical_kind, refuse_root_name
from budgie.ledger.records.rules import RuleBody, RuleRecord
from budgie.ledger.state import LedgerState

# A category is named by the names of its ancestors and its own name, for example ("Expense", "Food", "Groceries").
CategoryPath = tuple[str, ...]

_MAX_DEPTH = len(CategoryLevel)


@dataclass(frozen=True)
class CategoryItem:
    """One node of a category tree, as read from or written to a file.

    Attributes
    ----------
    path : tuple[str, ...]
        Names from the level-One root down to this node. One to three names, none blank. The root is one of the four
        kinds (``CategoryType``); it is matched without regard to case and the spaces around it, and kept under its
        canonical name (``("expense", "Food")`` is ``("Expense", "Food")``).
    description : str
        Free text about the category.
    rules : tuple[RuleBody, ...]
        The rules that sort transactions into this category.

    Raises
    ------
    ValueError
        If the path is not one to three names, holds a blank name, or starts with something that is not a kind.
    """

    path: CategoryPath
    description: str = ""
    rules: tuple[RuleBody, ...] = ()

    def __post_init__(self) -> None:
        if not 1 <= len(self.path) <= _MAX_DEPTH:
            raise ValueError(f"a category path has 1 to {_MAX_DEPTH} names, got {len(self.path)}: {self.path!r}")
        if any(not name.strip() for name in self.path):
            raise ValueError(f"a category path cannot hold a blank name: {self.path!r}")
        kind = canonical_kind(self.path[0])
        if kind is None:
            raise ValueError(refuse_root_name(self.path[0]))
        object.__setattr__(self, "path", (kind, *self.path[1:]))


@dataclass(frozen=True)
class CategoryEntry:
    """A category record with its path and its rules, which the record alone cannot give.

    Attributes
    ----------
    path : tuple[str, ...]
        The identity of the category.
    record : CategoryRecord
        The record, with its parent already resolved.
    rules : tuple[RuleRecord, ...]
        The rules that target the category.
    """

    path: CategoryPath
    record: CategoryRecord
    rules: tuple[RuleRecord, ...] = ()


def _paths(state: LedgerState) -> dict[CategoryPath, CategoryRecord]:
    """The path of every category in a state.

    Parameters
    ----------
    state : LedgerState
        The ledger to read.

    Returns
    -------
    dict[tuple[str, ...], CategoryRecord]
        Each category under the path made by its ancestors' names.
    """
    cache: dict[CategoryId, CategoryPath] = {}

    def path_of(record: CategoryRecord) -> CategoryPath:
        if record.id not in cache:
            parent = state.categories[record.parent_id] if record.parent_id is not None else None
            cache[record.id] = (*path_of(parent), record.name) if parent is not None else (record.name,)
        return cache[record.id]

    return {path_of(record): record for record in state.categories.values()}


def _rule_order(body: RuleBody) -> tuple[str, str]:
    """A stable order for the rules of a category: by kind, then by their text."""
    return (type(body.spec).__name__, describe(body.spec))


@dataclass(frozen=True)
class CategorySubject:
    """The category tree of the ledger, with its rules.

    Two categories are the same when their paths are equal. An item whose path exists is known and
    is not imported again, whatever else it says; the report tells when it says something different.
    """

    noun = "categories"
    min_run = None  # identity decides everything; there are no runs to find

    def check(self, state: LedgerState) -> None:
        """Nothing to check: a category tree does not depend on another record."""

    def build_all(self, state: LedgerState, items: Sequence[CategoryItem]) -> list[CategoryEntry]:
        """Make the records of a batch, linking each category to its parent and giving it its rules.

        Parameters
        ----------
        state : LedgerState
            Supplies the categories that already exist; their ids are reused for known paths.
        items : Sequence[CategoryItem]
            Nodes in source order. A parent must come before its children unless it already exists.

        Returns
        -------
        list[CategoryEntry]
            One entry per item. A known path keeps the id of the stored category. Every rule gets
            a fresh id and targets its category.

        Raises
        ------
        ValueError
            If an item has no parent, in the batch or in the ledger.
        """
        ids: dict[CategoryPath, CategoryId] = {path: record.id for path, record in _paths(state).items()}
        entries: list[CategoryEntry] = []
        for item in items:
            parent_id: Optional[CategoryId] = None
            if len(item.path) > 1:
                parent_id = ids.get(item.path[:-1])
                if parent_id is None:
                    raise ValueError(f"category {' > '.join(item.path)!r} comes before its parent")
            if item.path not in ids:
                new_id: CategoryId = uuid4()
                ids[item.path] = new_id
            category_id = ids[item.path]
            rules = []
            for body in item.rules:
                rule_id: RuleId = uuid4()
                rules.append(body.to_record(rule_id, category_id))
            entries.append(CategoryEntry(
                item.path,
                CategoryRecord(category_id, item.path[-1], CategoryLevel(len(item.path)), parent_id, item.description),
                tuple(rules),
            ))
        return entries

    def identity(self, entry: CategoryEntry) -> Hashable:
        """The path of the category."""
        return entry.path

    def content(self, entry: CategoryEntry) -> Hashable:
        """What a category says apart from its id: its text and the set of its rules (without their ids)."""
        return (entry.record.description, frozenset(rule.body for rule in entry.rules))

    def fingerprint(self, entry: CategoryEntry) -> Hashable:
        """Same as the identity: a category has nothing else to be matched on."""
        return entry.path

    def existing(self, state: LedgerState) -> Iterable[tuple[Hashable, CategoryEntry]]:
        """Every stored category with its id and the rules that target it."""
        for path, record in _paths(state).items():
            rules = tuple(state.rules[rule_id] for rule_id in state.index.rules_for_category(record.id))
            yield record.id, CategoryEntry(path, record, rules)

    def apply(self, state: LedgerState, entries: Sequence[CategoryEntry]) -> LedgerState:
        """Add the categories and their rules to the ledger."""
        state = state.with_categories([entry.record for entry in entries])
        return state.with_rules([rule for entry in entries for rule in entry.rules])

    def select(self, state: LedgerState, where: Optional[Callable[[CategoryEntry], bool]]) -> list[CategoryEntry]:
        """The stored categories, parents before children, then alphabetical by path.

        Returns
        -------
        list[CategoryEntry]
            Ordered by path, so a parent always comes before its children and exports are reproducible.
        """
        entries = [entry for _, entry in self.existing(state) if where is None or where(entry)]
        return sorted(entries, key=lambda entry: entry.path)

    def to_item(self, state: LedgerState, entry: CategoryEntry) -> CategoryItem:
        """The node a category is written as; its rules come in a stable order."""
        bodies = sorted((rule.body for rule in entry.rules), key=_rule_order)
        return CategoryItem(entry.path, entry.record.description, tuple(bodies))
