"""Rich, state-bound nodes over the ledger records.

A record is data; a node is a record's position in one particular state. It is
``(state, id)``: a cheap handle that adds relationships, queries and mutation
builders to a frozen record without duplicating its data. Nodes are **snapshots**
of the state they were created from. After a commit, re-fetch by id from the new
state (``session.ledger.accounts.get(node.id)``).

Mutation methods never mutate: they return a :class:`LabeledChange` built from
ids only, so it applies correctly to whatever state is current, even if the node
that produced it has gone stale. Feed it to ``Session.preview`` / ``Session.apply``.

Typing: ``Node[I, R]`` is generic over its id type ``I`` and record type ``R``, and
``NodeCollection[I, R, V]`` adds the node type ``V``, so e.g. ``AccountNode.id`` is an
``AccountId`` and ``AccountNode.raw`` an ``AccountRecord``.

Entry point: ``state.ledger`` (or ``session.ledger``).
"""
from __future__ import annotations

from dataclasses import replace, dataclass
from typing import TYPE_CHECKING, Any, ClassVar, Generic, TypeVar, Callable, Union

if TYPE_CHECKING:
    from budgie.ledger.graph.ledger import Ledger
    from budgie.ledger.state import LedgerState

PATH_SEP = " > "

I = TypeVar("I")  # an entity's id type
R = TypeVar("R")  # an entity's record type



# ============================================================================
# Base classes
# ============================================================================


class Node(Generic[I, R]):
    """State-bound handle to one entity: ``(state, id)``.

    Equal when they have the same type, id and *state object*, so nodes are safe
    dict keys within one state. Subclasses use ``__slots__`` to stay tiny, since
    transaction nodes can number in the tens of thousands.
    """
    __slots__ = ("_state", "_id")
    _store: ClassVar[str]   # name of the record Map on LedgerState

    def __init__(self, state: "LedgerState", id: I) -> None:
        self._state = state
        self._id = id

    @property
    def id(self) -> I:
        """The durable handle: stable across states, unlike the node itself."""
        return self._id

    @property
    def state(self) -> "LedgerState":
        """The state this node is a snapshot of."""
        return self._state

    @property
    def ledger(self) -> "Ledger":
        """Root of the node API for this node's state."""
        return self._state.ledger

    @property
    def raw(self) -> R:
        """The frozen record, looked up in this node's state."""
        return getattr(self._state, self._store)[self._id]  # type: ignore[no-any-return]

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Node) or type(other) is not type(self):
            return False
        return other._state is self._state and other._id == self._id

    def __hash__(self) -> int:
        return hash((type(self), id(self._state), self._id))

    def __repr__(self) -> str:
        return f"{type(self).__name__}({self._id})"

    # -- change builders shared by every entity ------------------------------

    def _edit(self, label: str, **fields: Any) -> LabeledChange:
        """Build a change that replaces fields on this entity's record.

        Parameters
        ----------
        label : str
            Description for the change.
        **fields : Any
            Record fields to overwrite.

        Returns
        -------
        LabeledChange
            Raises ``KeyError`` when applied if the entity no longer exists.
        """
        store, entity_id = self._store, self._id

        def fn(state: "LedgerState") -> "LedgerState":
            current = getattr(state, store).get(entity_id)
            if current is None:
                raise KeyError(f"{label}: {entity_id} no longer exists")
            return state.with_(replace(current, **fields))

        return LabeledChange(fn, label)

    def _delete(self, label: str) -> LabeledChange:
        """Build a cascading delete of this entity (what it takes with it: see ``LedgerState.without``)."""
        store, entity_id = self._store, self._id

        def fn(state: "LedgerState") -> "LedgerState":
            current = getattr(state, store).get(entity_id)
            return state if current is None else state.without(current.id)  # the record's own id knows its kind

        return LabeledChange(fn, label)


V = TypeVar("V", bound=Node[Any, Any])


# ============================================================================
# Changes
# ============================================================================


@dataclass(frozen=True)
class LabeledChange:
    """A pure ``LedgerState -> LedgerState`` function with a label.

    Attributes
    ----------
    fn : Callable[[LedgerState], LedgerState]
        The transformation. Must close over ids and plain values only, never over
        a state or node, so it stays correct against any current state.
    label : str
        Human-readable description, used by ``Session`` for undo/redo menus.
    """
    fn:    Callable[["LedgerState"], "LedgerState"]
    label: str = ""

    def __call__(self, state: "LedgerState") -> "LedgerState":
        """Apply the change to ``state`` and return the new state."""
        return self.fn(state)


@dataclass(frozen=True)
class CreateChange(LabeledChange, Generic[I]):
    """A change that creates entities, exposing the ids they will get.

    Attributes
    ----------
    new_ids : tuple[I, ...]
        Ids of the created entities. They are generated when the change is *built*
        (not applied), so preview, apply and redo all produce the same ids.
    """
    new_ids: tuple[I, ...] = ()

    @property
    def new_id(self) -> I:
        """The single created id (raises if the change created none or several)."""
        (only,) = self.new_ids
        return only


def _as_id(ref: Union["Node[I, Any]", I]) -> I:
    """Return the id of a node, or pass a raw id through."""
    return ref.id if isinstance(ref, Node) else ref
