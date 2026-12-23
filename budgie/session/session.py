from __future__ import annotations

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import TYPE_CHECKING, ClassVar, Optional

from budgie.ledger.diff import StateDiff, diff
from budgie.session.history import History, HistoryEntry, describe_diff, label_of
from budgie.ledger.state import LedgerState
from budgie.utils.errors import Refused

if TYPE_CHECKING:
    from budgie.ledger.graph.ledger import Ledger

# A change is any pure function from one state to the next, e.g.
#   lambda s: s.without_accounts([acct.id])
Change = Callable[[LedgerState], LedgerState]


class SessionCode(Enum):
    """The kinds of violation of a session."""

    PREVIEW_STALE = "preview_stale"


@dataclass(frozen=True, slots=True)
class PreviewStale:
    """A preview was computed against a state that is no longer the session's current one."""

    code: ClassVar[Enum] = SessionCode.PREVIEW_STALE

    def render(self) -> str:
        return "State changed since this preview was computed; preview again."


class StaleStateError(Refused, RuntimeError):
    """Raised when committing a preview computed against a state that is no longer current."""

    def __init__(self) -> None:
        super().__init__([PreviewStale()])


@dataclass(frozen=True)
class Preview:
    """A proposed change: nothing is applied until it is committed.

    Attributes
    ----------
    label : str
        Human-readable description, reused for undo/redo menus.
    before : LedgerState
        The state the change was computed against.
    after : LedgerState
        The state that would result.
    diff : StateDiff
        Exactly what differs between ``before`` and ``after``, cascades included.
    report : object, optional
        Whatever the change says about itself beyond the diff (an import's problems, skipped
        duplicates and notes, for instance); taken from the change's ``report`` attribute.
    when : datetime, optional
        When the preview was made (UTC). It is not part of equality: two previews of the same change are equal.
    """
    label:  str
    before: LedgerState
    after:  LedgerState
    diff:   StateDiff
    report: object = None
    when:   Optional[datetime] = field(default=None, compare=False)

    @property
    def is_noop(self) -> bool:
        """True when the change would alter nothing."""
        return not self.diff


class Session:
    """The single mutable holder of the current ``LedgerState``, with undo/redo.

    All graph objects stay immutable; the session just swaps which state is
    current. History is a pair of stacks of committed ``Preview`` objects, so
    undo/redo restore states by reference (cheap, structural sharing) and each
    entry already carries its label and diff.

    Not thread-safe by design: workers should compute a ``Preview`` from a
    snapshot and hand it to the owning (e.g. Qt main) thread to ``commit``.
    The staleness check rejects it if the state moved in the meantime.
    """

    def __init__(self, state: Optional[LedgerState] = None, *, max_history: int = 200) -> None:
        """Create a session.

        Parameters
        ----------
        state : LedgerState, optional
            Initial state; an empty ledger when omitted.
        max_history : int, default 200
            Maximum number of undoable commits kept; the oldest are dropped.
        """
        self._state: LedgerState = state if state is not None else LedgerState()
        self._undo: deque[Preview] = deque(maxlen=max_history)
        self._redo: list[Preview] = []
        self._listeners: list[Callable[[LedgerState], None]] = []

    @property
    def state(self) -> LedgerState:
        """The current state."""
        return self._state

    @property
    def ledger(self) -> Ledger:
        """Root of the node API for the current state (see ``budgie.ledger.graph``)."""
        return self._state.ledger

    @property
    def can_undo(self) -> bool:
        """True when there is a commit to undo."""
        return bool(self._undo)

    @property
    def can_redo(self) -> bool:
        """True when there is an undone commit to redo."""
        return bool(self._redo)

    @property
    def undo_label(self) -> Optional[str]:
        """Label of the commit ``undo`` would revert, or ``None``."""
        return self._undo[-1].label if self._undo else None

    @property
    def redo_label(self) -> Optional[str]:
        """Label of the commit ``redo`` would reapply, or ``None``."""
        return self._redo[-1].label if self._redo else None

    def preview(self, change: Change, label: str = "") -> Preview:
        """Compute a change against the current state without applying it.

        Parameters
        ----------
        change : Change
            Pure function ``LedgerState -> LedgerState``.
        label : str, optional
            Description for history and confirmation dialogs.

        Returns
        -------
        Preview
            The would-be state plus its diff. Discard it to cancel; pass it to
            ``commit`` to apply.
        """
        after = change(self._state)
        # Rich changes (nodes.LabeledChange) carry their own label
        label = label or getattr(change, "label", "")
        return Preview(label, self._state, after, diff(self._state, after), getattr(change, "report", None),
                       datetime.now(timezone.utc))

    def commit(self, preview: Preview) -> LedgerState:
        """Make a previewed change current and record it for undo.

        Parameters
        ----------
        preview : Preview
            A preview obtained from this session.

        Returns
        -------
        LedgerState
            The current state afterwards (unchanged for a no-op preview, which
            is not recorded in history).

        Raises
        ------
        StaleStateError
            If the state changed since the preview was computed.
        """
        if preview.before is not self._state:
            raise StaleStateError()
        if preview.is_noop:
            return self._state

        self._undo.append(preview)
        self._redo.clear()  # a new commit forks history
        self._set_state(preview.after)
        return self._state

    def apply(self, change: Change, label: str = "") -> Preview:
        """Preview and immediately commit a change.

        Parameters
        ----------
        change : Change
            Pure function ``LedgerState -> LedgerState``.
        label : str, optional
            Description for history.

        Returns
        -------
        Preview
            The committed preview, useful for reporting what changed.
        """
        preview = self.preview(change, label)
        self.commit(preview)
        return preview

    def undo(self) -> Optional[Preview]:
        """Revert the most recent commit.

        Returns
        -------
        Preview or None
            The reverted commit, or ``None`` if there is nothing to undo.
        """
        if not self._undo:
            return None
        preview = self._undo.pop()
        self._redo.append(preview)
        self._set_state(preview.before)
        return preview

    def redo(self) -> Optional[Preview]:
        """Reapply the most recently undone commit.

        Returns
        -------
        Preview or None
            The reapplied commit, or ``None`` if there is nothing to redo.
        """
        if not self._redo:
            return None
        preview = self._redo.pop()
        self._undo.append(preview)
        self._set_state(preview.after)
        return preview

    def history(self) -> History:
        """The commits the session remembers, oldest first, as a read-only snapshot.

        Returns
        -------
        History
            Applied commits, then the undone ones that can be redone. ``History.applied`` says where the
            session stands. Taking a snapshot costs one pass over the commits (at most ``max_history``).
        """
        applied = list(self._undo)
        undone = list(reversed(self._redo))            # the nearest redo comes first
        entries = tuple(
            HistoryEntry(i, label_of(p.label), describe_diff(p.diff), p.when, i <= len(applied), p.before, p.after)
            for i, p in enumerate(applied + undone, start=1)
        )
        base = applied[0].before if applied else (undone[0].before if undone else self._state)
        return History(entries, len(applied), base)

    def jump_to(self, position: int) -> int:
        """Move to the state after ``position`` commits, undoing or redoing as many as needed in one go.

        Subscribers are told once, with the final state, not once per step, so a long jump redraws once.

        Parameters
        ----------
        position : int
            0 for the state before the oldest kept commit up to ``len(history())`` for the latest.
            The current position changes nothing.

        Returns
        -------
        int
            How many commits were undone (negative) or redone (positive); 0 when already there.

        Raises
        ------
        IndexError
            If ``position`` is outside the history.
        """
        here = len(self._undo)
        total = here + len(self._redo)
        if not 0 <= position <= total:
            raise IndexError(f"history position {position} is outside 0..{total}")
        steps = position - here
        for _ in range(-steps):                         # undo: newest applied commit moves to the redo list
            self._redo.append(self._undo.pop())
        for _ in range(steps):                          # redo: nearest undone commit moves back
            self._undo.append(self._redo.pop())
        if steps:
            self._set_state(self._undo[-1].after if self._undo else self._redo[-1].before)
        return steps

    def reset(self, state: LedgerState) -> None:
        """Replace the state wholesale (e.g. after loading a snapshot) and clear history.

        Parameters
        ----------
        state : LedgerState
            The new current state.
        """
        self._undo.clear()
        self._redo.clear()
        self._set_state(state)

    def subscribe(self, listener: Callable[[LedgerState], None]) -> Callable[[], None]:
        """Register a callback invoked with the new state after every change.

        Parameters
        ----------
        listener : Callable[[LedgerState], None]
            Called after commit, undo, redo and reset.

        Returns
        -------
        Callable[[], None]
            Call it to unsubscribe.
        """
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    def _set_state(self, state: LedgerState) -> None:
        """Install ``state`` as current and notify subscribers.

        Parameters
        ----------
        state : LedgerState
            The state to make current.
        """
        self._state = state
        for listener in tuple(self._listeners):
            listener(state)
