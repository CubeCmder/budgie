"""
budgie/gui/logic/rows.py

What the pages show, derived from a ledger state, without any Qt.

A page works on ``Row`` objects: a transaction together with its account, its categorization and the
category it is filed under, resolved once for the whole state. The classification the filter panel
and the cards need (status, badge, bucket, text of the pill) lives here, where it can be tested.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Union

from budgie.ledger.records.categorization import Categorization
from budgie.ledger.ids import CategoryId, TransactionId
from budgie.ledger.records.account import AccountRecord
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord, CategoryType
from budgie.ledger.records.groups import GroupRecord
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.state import LedgerState

#: An automatic match below this confidence (percent) is shown as "needs review".
REVIEW_BELOW = 60.0

#: A category bucket: ``"uncat"``, ``("cat", category_id)``, ``("sub", subcategory_id)`` or ``("type", "Income")``.
#: ``Row.category_key`` rolls a subcategory up to its category; ``Row.filter_key`` keeps the subcategory.
CategoryKey = Union[str, tuple[str, object]]

#: Level names, as the old pages called them.
PRECISION = {CategoryLevel.One: "type", CategoryLevel.Two: "category", CategoryLevel.Three: "subcategory"}


@dataclass(frozen=True)
class CategoryGroup:
    """A category with its subcategories: one group of the picker and of the filter panel.

    Attributes
    ----------
    id : CategoryId
        The level-Two category.
    name : str
        Its name.
    cat_type : CategoryType or None
        The type it belongs to (its level-One ancestor), ``None`` when that is not one of the four types.
    subs : tuple[tuple[CategoryId, str], ...]
        Its subcategories (id, name), by name.
    """

    id: CategoryId
    name: str
    cat_type: Optional[CategoryType]
    subs: tuple[tuple[CategoryId, str], ...]


class CategoryView:
    """Paths and types of the categories of one state, resolved once and cached."""

    def __init__(self, state: LedgerState) -> None:
        self._state = state
        self._paths: dict[CategoryId, tuple[str, ...]] = {}

    def path(self, category_id: CategoryId) -> tuple[str, ...]:
        """Names from the level-One root down to the category (empty for an unknown id)."""
        known = self._paths.get(category_id)
        if known is not None:
            return known
        record = self._state.categories.get(category_id)
        if record is None:
            return ()
        parent = self.path(record.parent_id) if record.parent_id is not None else ()
        path = (*parent, record.name)
        self._paths[category_id] = path
        return path

    def type_of(self, category_id: CategoryId) -> Optional[CategoryType]:
        """The type (level-One ancestor) of a category, ``None`` when unknown or not one of the four types."""
        path = self.path(category_id)
        if not path:
            return None
        try:
            return CategoryType(path[0])
        except ValueError:
            return None

    def groups(self) -> list[CategoryGroup]:
        """Every level-Two category with its subcategories, ordered by type (Income first) and name."""
        subs: dict[CategoryId, list[tuple[CategoryId, str]]] = {}
        for record in self._state.categories.values():
            if record.level == CategoryLevel.Three and record.parent_id is not None:
                subs.setdefault(record.parent_id, []).append((record.id, record.name))
        order = list(CategoryType)
        groups = []
        for record in self._state.categories.values():
            if record.level != CategoryLevel.Two:
                continue
            cat_type = self.type_of(record.id)
            groups.append(CategoryGroup(
                record.id, record.name, cat_type, tuple(sorted(subs.get(record.id, []), key=lambda s: s[1].lower()))))
        groups.sort(key=lambda g: (order.index(g.cat_type) if g.cat_type in order else len(order), g.name.lower()))
        return groups


@dataclass(frozen=True)
class Row:
    """A transaction as a page sees it.

    Attributes
    ----------
    txn : TransactionRecord
        The transaction.
    account : AccountRecord
        The account that owns it.
    categorization : Categorization or None
        How it is filed, ``None`` when it is not.
    target : CategoryRecord or None
        The category it is filed under (any level), ``None`` when it is not filed or the target is gone.
    path : tuple[str, ...]
        Names of the target from its level-One root, empty when not filed.
    cat_type : CategoryType or None
        The type of the target, ``None`` when not filed.
    groups : tuple[GroupRecord, ...]
        The groups the transaction is in, by name (empty when it is in none).
    """

    txn: TransactionRecord
    account: AccountRecord
    categorization: Optional[Categorization]
    target: Optional[CategoryRecord]
    path: tuple[str, ...]
    cat_type: Optional[CategoryType]
    groups: tuple[GroupRecord, ...] = ()

    @property
    def id(self) -> TransactionId:
        """The transaction's id (what a selection holds)."""
        return self.txn.id

    @property
    def is_categorized(self) -> bool:
        """Whether the transaction is filed under an existing category."""
        return self.target is not None

    @property
    def precision(self) -> Optional[str]:
        """``"type"``, ``"category"`` or ``"subcategory"`` by the level of the target; ``None`` when not filed."""
        return PRECISION[self.target.level] if self.target is not None else None

    @property
    def path_text(self) -> str:
        """``"Expense > Food > Groceries"``, empty when not filed."""
        return " > ".join(self.path)

    @property
    def pill_text(self) -> str:
        """The text of the card's category pill: the path without the type (the bubble carries it)."""
        if self.target is None:
            return "Uncategorized"
        parts = self.path[1:] if len(self.path) > 1 else self.path
        return " › ".join(parts)

    @property
    def status_classes(self) -> set[str]:
        """Classes for the Status filter, a subset of ``{"auto", "manual", "review"}``.

        Manual covers hand-assigned and imported categories; a low-confidence automatic match is both
        ``auto`` and ``review``; a transaction that is not filed is ``review``.
        """
        info = self.categorization
        if self.target is None or info is None:
            return {"review"}
        if info.source.is_manual:
            return {"manual"}
        classes = {"auto"}
        if info.confidence < REVIEW_BELOW:
            classes.add("review")
        return classes

    @property
    def needs_review(self) -> bool:
        """Whether the Status filter counts it as needing review."""
        return "review" in self.status_classes

    @property
    def badge(self) -> tuple[str, str]:
        """``(QSS role, label)`` of the card's source badge."""
        if self.target is None or self.categorization is None:
            return "badge-review", "REVIEW"
        if self.categorization.source.is_manual:
            return "badge-manual", "MANUAL"
        return "badge-auto", "AUTO"

    @property
    def category_key(self) -> CategoryKey:
        """The filter-panel bucket: subcategories roll up to their category, types stand alone."""
        target = self.target
        if target is None:
            return "uncat"
        if target.level == CategoryLevel.Three:
            return ("cat", target.parent_id)
        if target.level == CategoryLevel.Two:
            return ("cat", target.id)
        return ("type", self.cat_type.value if self.cat_type is not None else target.name)

    @property
    def filter_key(self) -> CategoryKey:
        """The most specific bucket the transaction is filed under, for the category filter.

        Unlike ``category_key`` a subcategory does not roll up: ``"uncat"``, ``("sub", id)`` for a
        subcategory, ``("cat", id)`` for a transaction filed at the category itself and ``("type", name)``
        for one filed at a type. Selecting a whole category selects the category's own bucket and every
        subcategory bucket (see ``category_filter.expand_keys``).
        """
        target = self.target
        if target is not None and target.level == CategoryLevel.Three:
            return ("sub", target.id)
        return self.category_key


def build_rows(state: LedgerState) -> list[Row]:
    """Make a ``Row`` for every transaction of the ledger.

    Parameters
    ----------
    state : LedgerState
        The ledger to read.

    Returns
    -------
    list[Row]
        One per transaction, in no particular order (the ledger keeps none; pages sort).
    """
    view = CategoryView(state)
    in_groups: dict[TransactionId, list[GroupRecord]] = {}
    for membership in state.memberships.values():
        group = state.groups.get(membership.group_id)
        if group is not None:
            in_groups.setdefault(membership.transaction_id, []).append(group)
    rows = []
    for txn in state.transactions.values():
        categorization = state.categorizations.get(txn.id)
        target = state.categories.get(categorization.target_id) if categorization is not None else None
        rows.append(Row(
            txn, state.accounts[txn.account_id], categorization if target is not None else None, target,
            view.path(target.id) if target is not None else (),
            view.type_of(target.id) if target is not None else None,
            tuple(sorted(in_groups.get(txn.id, ()), key=lambda g: g.name.lower())),
        ))
    return rows


__all__ = ["CategoryGroup", "CategoryKey", "CategoryView", "PRECISION", "REVIEW_BELOW", "Row", "build_rows"]
