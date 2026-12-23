from __future__ import annotations

from datetime import datetime
from functools import cached_property
from typing import Mapping, Generic, ClassVar, Any, Iterable, Iterator, Callable, Optional, Union

from immutables import Map

from budgie.ledger.ids import PersonId, AccountId, TransactionId, CategoryId, Id
from budgie.ledger.graph.node import I, V, R, PATH_SEP, CreateChange, _as_id
from budgie.ledger.graph.person_node import PersonNode
from budgie.ledger.graph.account_node import AccountNode
from budgie.ledger.graph.transaction_node import TransactionNode
from budgie.ledger.graph.category_node import CategoryNode, _add_category
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.categories import CategoryRecord, CategoryLevel, canonical_kind
from budgie.ledger.schema import ROOT_KINDS
from budgie.ledger.violations import CategoryNameTaken, LedgerRefused, RootNotAKind
from budgie.ledger.records.person import PersonRecord
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.state import LedgerState


class NodeCollection(Mapping[I, V], Generic[I, R, V]):
    """Read-only ``Mapping[id, Node]`` over one record Map.

    Iteration yields ids in a deterministic order (``Map`` order is arbitrary);
    use ``.values()`` for the nodes. Low-cardinality collections cache their
    nodes, so ``c[i] is c[i]``; the transaction collection does not, to keep
    undo history from retaining tens of thousands of objects per state.
    """
    _node_cls: type[V]
    _cache_nodes: ClassVar[bool] = True

    def __init__(self, state: "LedgerState") -> None:
        self._state = state
        self._nodes: dict[I, V] = {}
        # bucket key -> that bucket's records sorted by _sort_key; dies with this state
        self._bucket_cache: dict[Any, tuple[R, ...]] = {}

    def _primitives(self) -> "Map[I, R]":
        """The record Map this collection wraps."""
        return getattr(self._state, self._node_cls._store)  # type: ignore[no-any-return]

    def _sort_key(self, primitive: R) -> tuple[Any, ...]:
        """Ordering key for iteration; subclasses override."""
        return (getattr(primitive, "id"),)

    def _sorted_bucket(self, bucket: Any, ids: Iterable[I]) -> tuple[R, ...]:
        """Records for ``ids`` in this collection's order, sorted once per ``(state, bucket)``.

        The index returns ids in a deterministic but meaningless order, and sort keys live in
        the records, so ordering happens here at read time with the collection's one
        ``_sort_key``. The cache is per state (this collection dies with its state), which is
        the only lifetime for which it is always correct: editing a record's date changes the
        right order without changing the bucket.

        Parameters
        ----------
        bucket : Any
            The bucket key being listed (a parent id, or ``None`` for the shared/root bucket).
        ids : Iterable[I]
            Child ids from the index.

        Returns
        -------
        tuple[R, ...]
            The records, sorted.
        """
        found = self._bucket_cache.get(bucket)
        if found is None:
            prims = self._primitives()
            # setdefault: racing threads share one canonical tuple
            found = self._bucket_cache.setdefault(bucket, tuple(sorted((prims[i] for i in ids), key=self._sort_key)))
        return found

    @cached_property
    def _ordered_ids(self) -> tuple[I, ...]:
        prims = self._primitives()
        return tuple(sorted(prims.keys(), key=lambda k: self._sort_key(prims[k])))

    def __len__(self) -> int:
        return len(self._primitives())

    def __iter__(self) -> Iterator[I]:
        return iter(self._ordered_ids)

    def __contains__(self, key: object) -> bool:
        return key in self._primitives()

    def __getitem__(self, key: I) -> V:
        if key not in self._primitives():
            raise KeyError(key)
        if not self._cache_nodes:
            return self._node_cls(self._state, key)
        node = self._nodes.get(key)
        if node is None:
            # setdefault is atomic under the GIL: racing threads share one canonical node
            node = self._nodes.setdefault(key, self._node_cls(self._state, key))
        return node

    def _first(self, predicate: Callable[[V], bool]) -> Optional[V]:
        """First node (in iteration order) satisfying ``predicate``, else ``None``."""
        return next((v for v in self.values() if predicate(v)), None)


class PersonCollection(NodeCollection[PersonId, PersonRecord, PersonNode]):
    _node_cls = PersonNode

    def _sort_key(self, primitive: PersonRecord) -> tuple[Any, ...]:
        return primitive.name, primitive.id

    def by_name(self, name: str) -> Optional[PersonNode]:
        """Find a person by case-insensitive name; ``None`` if absent."""
        return self._first(lambda v: v.name.casefold() == name.casefold())

    def add(self, name: str, color: str = "#888888") -> CreateChange[PersonId]:
        """Build a change creating a person (``.new_id`` holds the id)."""
        new_id: PersonId = Id.new(PersonRecord)
        return CreateChange(
            lambda state: state.with_persons([PersonRecord(new_id, name, color)]),
            f"Add person {name!r}", (new_id,),
        )


class AccountCollection(NodeCollection[AccountId, AccountRecord, AccountNode]):
    _node_cls = AccountNode

    def _sort_key(self, primitive: AccountRecord) -> tuple[Any, ...]:
        return (primitive.name, primitive.id)

    def by_name(self, name: str) -> Optional[AccountNode]:
        """Find an account by case-insensitive name; ``None`` if absent."""
        return self._first(lambda v: v.name.casefold() == name.casefold())

    def of_person(self, person_id: Optional[PersonId]) -> tuple[AccountNode, ...]:
        """Accounts owned by a person, sorted by name (cached per state).

        Parameters
        ----------
        person_id : PersonId or None
            The owner, or ``None`` for shared accounts.
        """
        records = self._sorted_bucket(person_id, self._state.index.accounts_for_person(person_id))
        return tuple(self[a.id] for a in records)

    def add(
        self,
        name: str,
        type: AccountType,
        owner: Union[PersonNode, PersonId, None] = None,
        **fields: Any,
    ) -> CreateChange[AccountId]:
        """Build a change creating an account (``.new_id`` holds the id).

        Parameters
        ----------
        name : str
            Display name.
        type : AccountType
            Account type.
        owner : PersonNode or PersonId, optional
            Owning person; ``None`` for a shared account.
        **fields : Any
            Other ``AccountRecord`` fields (``institution``, ``description``, ...).
        """
        new_id: AccountId = Id.new(AccountRecord)
        owner_id = None if owner is None else _as_id(owner)
        return CreateChange(
            lambda state: state.with_accounts([AccountRecord(new_id, name, type, owner_id=owner_id, **fields)]),
            f"Add account {name!r}", (new_id,),
        )


class TransactionCollection(NodeCollection[TransactionId, TransactionRecord, TransactionNode]):
    _node_cls = TransactionNode
    _cache_nodes = False

    def _sort_key(self, primitive: TransactionRecord) -> tuple[Any, ...]:
        return primitive.date, primitive.id

    def records_of_account(self, account_id: AccountId) -> tuple[TransactionRecord, ...]:
        """Records of an account's transactions, chronological (cached per state).

        The cheap, node-free path for exporters and reports: one sorted tuple per
        ``(state, account)``, shared by every caller.

        Parameters
        ----------
        account_id : AccountId
            The account whose transactions to list.
        """
        return self._sorted_bucket(account_id, self._state.index.txns_for_account(account_id))

    def of_account(self, account_id: AccountId) -> Iterator[TransactionNode]:
        """Lazily yield an account's transactions as nodes, oldest first."""
        return (self[t.id] for t in self.records_of_account(account_id))

    def in_range(self, start: datetime, end: datetime) -> Iterator[TransactionNode]:
        """Lazily yield transactions dated within the inclusive range, oldest first."""
        txns = self._primitives()
        return (self[i] for i in self._ordered_ids if start <= txns[i].date <= end)

    def uncategorized(self) -> Iterator[TransactionNode]:
        """Lazily yield transactions without a categorization, oldest first."""
        categorized = self._state.categorizations
        return (self[i] for i in self._ordered_ids if i not in categorized)


class CategoryCollection(NodeCollection[CategoryId, CategoryRecord, CategoryNode]):
    _node_cls = CategoryNode

    def _sort_key(self, primitive: CategoryRecord) -> tuple[Any, ...]:
        return primitive.level, primitive.name, primitive.id

    @property
    def roots(self) -> tuple[CategoryNode, ...]:
        """Level-One nodes, sorted by name."""
        return self.children_of(None)

    def children_of(self, parent_id: Optional[CategoryId]) -> tuple[CategoryNode, ...]:
        """Direct children of a category, sorted (cached per state).

        Parameters
        ----------
        parent_id : CategoryId or None
            The parent, or ``None`` for the level-One roots.
        """
        records = self._sorted_bucket(parent_id, self._state.index.sub_categories_of(parent_id))
        return tuple(self[c.id] for c in records)

    @cached_property
    def _by_path(self) -> dict[str, CategoryId]:
        return {self[i].path.casefold(): i for i in self._ordered_ids}

    def by_path(self, path: str) -> Optional[CategoryNode]:
        """Resolve a ``"Parent > Child"`` path (case-insensitive); ``None`` if absent."""
        normalized = PATH_SEP.join(part.strip() for part in path.split(">"))
        found = self._by_path.get(normalized.casefold())
        return None if found is None else self[found]

    def add(self, name: str, parent_id:Optional[CategoryId]=None) -> CreateChange[CategoryId]:
        """Build a change creating a category (``.new_id`` holds its id).

        Parameters
        ----------
        name : str
            The name. A level-One category (no parent) is one of the four kinds (``CategoryType``), matched without
            regard to case and the spaces around it, and stored under the canonical name (``" expense"`` is
            ``"Expense"``).
        parent_id : CategoryId, optional
            The parent; ``None`` for a level-One category.

        Raises
        ------
        LedgerRefused
            (a ``ValueError``) Immediately, if a level-One name is not one of the four kinds, or the ledger already has a level-One
            category of that kind. A clash of a name below a parent (the same name, ignoring case and the spaces
            around it, among its children) is refused when the change runs, in the ledger's words
            (``budgie.ledger.refusals``), and the state is left as it was.
        """
        if parent_id is None:
            level = CategoryLevel.One
            kind = canonical_kind(name)
            if kind is None:
                raise LedgerRefused([RootNotAKind(CategoryRecord, Id.new(CategoryRecord), name, ROOT_KINDS)])
            taken = next((root for root in self.roots if root.name == kind), None)
            if taken is not None:
                raise LedgerRefused([CategoryNameTaken(None, kind, kind, False, (taken.id,))])
            name = kind
        else:
            level = CategoryLevel(self[parent_id].level + 1)

        return _add_category(name, level, parent_id)


class Ledger:
    """Root of the node API for one ``LedgerState``: the entry point to every collection.

    Obtain it via ``state.ledger`` or ``session.ledger``. Collections are
    created lazily and live exactly as long as the state does.
    """

    def __init__(self, state: "LedgerState") -> None:
        self._state = state

    @property
    def state(self) -> "LedgerState":
        """The underlying state."""
        return self._state

    @cached_property
    def persons(self) -> PersonCollection:
        return PersonCollection(self._state)

    @cached_property
    def accounts(self) -> AccountCollection:
        return AccountCollection(self._state)

    @cached_property
    def transactions(self) -> TransactionCollection:
        return TransactionCollection(self._state)

    @cached_property
    def categories(self) -> CategoryCollection:
        return CategoryCollection(self._state)

    def __repr__(self) -> str:
        s = self._state
        return (
            f"Ledger({len(s.persons)} persons, {len(s.accounts)} accounts, "
            f"{len(s.transactions)} transactions, {len(s.categories)} categories)"
        )
