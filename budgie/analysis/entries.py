"""
budgie/analysis/entries.py

A transaction together with what the ledger knows about it, for any reader of the ledger (a page, a report, a script).

An ``Entry`` is a transaction with its account, its categorization, the category it is filed under, the path and
type of that category and its groups, resolved once for the whole state. It holds facts and the classifications
that follow from them (how it is filed, whether it needs review, which bucket it falls in). Wording, colours and
widgets are the business of whoever shows it.
"""
from __future__ import annotations

import weakref
from dataclasses import dataclass
from enum import Enum
from typing import Optional, Union

from budgie.ledger.records.categorization import Categorization
from budgie.ledger.accounts import account_labels
from budgie.ledger.ids import CategoryId, TransactionId
from budgie.ledger.records.account import AccountRecord
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord, CategoryType
from budgie.ledger.records.groups import GroupRecord
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.state import LedgerState

#: An automatic match below this confidence (percent) is shown as "needs review".
REVIEW_BELOW = 60.0

#: A category bucket: ``"uncat"``, ``("cat", category_id)``, ``("sub", subcategory_id)`` or ``("type", "Income")``.
#: ``Entry.category_key`` rolls a subcategory up to its category; ``Entry.filter_key`` keeps the subcategory.
CategoryKey = Union[str, tuple[str, object]]

class Precision(str, Enum):
    """How exactly a transaction is filed: at the level of its target category."""
    TYPE = "type"
    CATEGORY = "category"
    SUBCATEGORY = "subcategory"


_PRECISION = {CategoryLevel.One: Precision.TYPE, CategoryLevel.Two: Precision.CATEGORY, CategoryLevel.Three: Precision.SUBCATEGORY}


class Origin(str, Enum):
    """Who filed a transaction: the rules, a person (or an import), or nobody."""
    AUTO = "auto"
    MANUAL = "manual"
    NONE = "uncat"


class Status(str, Enum):
    """The review classes of a transaction. A transaction can have more than one (see ``Entry.statuses``)."""
    AUTO = "auto"
    MANUAL = "manual"
    REVIEW = "review"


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
        level_of = self._state.level_of
        for record in self._state.categories.values():
            if record.parent_id is not None and level_of(record.id) == CategoryLevel.Three:
                subs.setdefault(record.parent_id, []).append((record.id, record.name))
        order = list(CategoryType)
        groups = []
        for record in self._state.categories.values():
            if level_of(record.id) != CategoryLevel.Two:
                continue
            cat_type = self.type_of(record.id)
            groups.append(CategoryGroup(
                record.id, record.name, cat_type, tuple(sorted(subs.get(record.id, []), key=lambda s: s[1].lower()))))
        groups.sort(key=lambda g: (order.index(g.cat_type) if g.cat_type in order else len(order), g.name.lower()))
        return groups


@dataclass(frozen=True)
class Entry:
    """A transaction with its account, categorization, category and groups.

    Attributes
    ----------
    txn : TransactionRecord
        The transaction.
    account : AccountRecord
        The account that owns it.
    account_label : str
        What tells the account apart from the others: its name, or ``"Name (Owner)"`` when another account has
        the same name (see ``account_labels``).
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
    account_label: str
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
    def precision(self) -> Optional[Precision]:
        """The level of the target; ``None`` when not filed."""
        level = self.level
        return _PRECISION[level] if level is not None else None

    @property
    def level(self) -> Optional[CategoryLevel]:
        """The level of the target, ``None`` when not filed. It is the length of the path: the tree says it."""
        return CategoryLevel(len(self.path)) if self.path else None

    @property
    def path_text(self) -> str:
        """``"Expense > Food > Groceries"``, empty when not filed."""
        return " > ".join(self.path)

    @property
    def statuses(self) -> frozenset[Status]:
        """The review classes of the transaction.

        Manual covers hand-assigned and imported categories; a low-confidence automatic match is both
        ``AUTO`` and ``REVIEW``; a transaction that is not filed is ``REVIEW``.
        """
        info = self.categorization
        if self.target is None or info is None:
            return frozenset({Status.REVIEW})
        if info.source.is_manual:
            return frozenset({Status.MANUAL})
        if info.confidence < REVIEW_BELOW:
            return frozenset({Status.AUTO, Status.REVIEW})
        return frozenset({Status.AUTO})

    @property
    def origin(self) -> Origin:
        """Who filed the transaction. Manual covers hand-made and imported categorizations."""
        if self.categorization is None:
            return Origin.NONE
        return Origin.MANUAL if self.categorization.source.is_manual else Origin.AUTO

    @property
    def flow(self) -> CategoryType:
        """The cash-flow bucket: the type of its category, or by its sign when it is not filed (zero is income)."""
        if self.cat_type is not None:
            return self.cat_type
        return CategoryType.Income if self.txn.amount >= 0 else CategoryType.Expense

    @property
    def needs_review(self) -> bool:
        """Whether the transaction is classed as needing review."""
        return Status.REVIEW in self.statuses

    @property
    def category_key(self) -> CategoryKey:
        """The filter-panel bucket: subcategories roll up to their category, types stand alone."""
        target = self.target
        if target is None:
            return "uncat"
        if self.level == CategoryLevel.Three:
            return ("cat", target.parent_id)
        if self.level == CategoryLevel.Two:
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
        if target is not None and self.level == CategoryLevel.Three:
            return ("sub", target.id)
        return self.category_key


#: The entries of the state that ``build_entries`` served last. Several pages ask for the entries of the same state
#: one after the other (a project that opens, an edit); a state never changes, so they can share one result.
_last: Optional[tuple["weakref.ref[LedgerState]", tuple[Entry, ...]]] = None


def build_entries(state: LedgerState) -> list[Entry]:
    """Make a ``Entry`` for every transaction of the ledger.

    The result for the last state asked about is kept, so that asking again for the same state costs a copy of a list.
    The state is held weakly: it is not kept alive by this.

    Parameters
    ----------
    state : LedgerState
        The ledger to read.

    Returns
    -------
    list[Entry]
        One per transaction, in no particular order (the ledger keeps none; pages sort). A new list each time: a
        caller may change it. The entries are frozen and shared.
    """
    global _last
    if _last is not None and _last[0]() is state:
        return list(_last[1])
    entries = _make_entries(state)
    _last = (weakref.ref(state), tuple(entries))
    return entries


def _make_entries(state: LedgerState) -> list[Entry]:
    """Work out the entries of a state (``build_entries`` without the cache)."""
    view = CategoryView(state)
    labels = account_labels(state)
    in_groups: dict[TransactionId, list[GroupRecord]] = {}
    for membership in state.memberships.values():
        group = state.groups.get(membership.group_id)
        if group is not None:
            in_groups.setdefault(membership.transaction_id, []).append(group)
    entries = []
    for txn in state.transactions.values():
        categorization = state.categorizations.get(txn.id)
        target = state.categories.get(categorization.target_id) if categorization is not None else None
        entries.append(Entry(
            txn, state.accounts[txn.account_id], categorization if target is not None else None, target,
            view.path(target.id) if target is not None else (),
            view.type_of(target.id) if target is not None else None,
            labels[txn.account_id],
            tuple(sorted(in_groups.get(txn.id, ()), key=lambda g: g.name.lower())),
        ))
    return entries


__all__ = ["CategoryGroup", "CategoryKey", "CategoryView", "Entry", "Origin", "Precision", "REVIEW_BELOW", "Status", "build_entries"]
