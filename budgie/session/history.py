"""
budgie/session/history.py

A read-only view of a session's undo history: what each commit was, what it changed and when.
The ``Session`` builds one with ``Session.history()``; the interface lists it and jumps through it.
"""
from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Optional

from budgie.ledger.diff import StateDiff
from budgie.ledger.state import LedgerState

# (singular, plural) of what each collection of the ledger holds, for the one-line summaries.
_NOUNS: dict[str, tuple[str, str]] = {
    "persons": ("person", "persons"),
    "accounts": ("account", "accounts"),
    "transactions": ("transaction", "transactions"),
    "categories": ("category", "categories"),
    "categorizations": ("categorization", "categorizations"),
    "rules": ("rule", "rules"),
    "groups": ("group", "groups"),
    "memberships": ("grouped transaction", "grouped transactions"),
    "category_goals": ("goal", "goals"),
    "group_goals": ("goal", "goals"),      # the same noun: a person does not tell the two types of goal apart
}

DEFAULT_LABEL = "Change"


def describe_diff(diff: StateDiff) -> str:
    """Say what a diff changed, briefly and in words.

    Parameters
    ----------
    diff : StateDiff
        The difference between two states.

    Returns
    -------
    str
        For example ``"+12 categories, +80 rules"`` or ``"~1 transaction"``: ``+`` added, ``-`` removed,
        ``~`` edited, each with the collection's name. ``"no changes"`` for an empty diff.
    """
    # Stores that share a noun (the two kinds of goal) are counted together, at the place of the first.
    sizes: dict[tuple[str, str], list[int]] = {}
    for name, nouns in _NOUNS.items():
        part: Any = getattr(diff, name)
        counted = sizes.setdefault(nouns, [0, 0, 0])
        for position, size in enumerate((len(part.added), len(part.removed), len(part.changed))):
            counted[position] += size
    parts: list[str] = []
    for (singular, plural), counted in sizes.items():
        for sign, size in zip("+-~", counted):
            if size:
                parts.append(f"{sign}{size} {singular if size == 1 else plural}")
    return ", ".join(parts) or "no changes"


@dataclass(frozen=True)
class HistoryEntry:
    """One commit of the session.

    Attributes
    ----------
    position : int
        1 for the oldest commit still kept; the number of commits applied once this one is applied.
    label : str
        What the user did ("Rename Coffee to Cafe"); ``DEFAULT_LABEL`` when the change had none.
    summary : str
        What the commit changed, from ``describe_diff``.
    when : datetime or None
        When the change was made (timezone-aware, UTC); ``None`` when unknown.
    applied : bool
        ``True`` while the commit is in effect; ``False`` once undone (it can be redone).
    before, after : LedgerState
        The state just before and just after the commit. States compare by identity, so
        ``entry.after is saved_state`` tells that the saved file holds exactly the result of this commit.
    """

    position: int
    label: str
    summary: str
    when: Optional[datetime]
    applied: bool
    before: LedgerState
    after: LedgerState


@dataclass(frozen=True)
class History:
    """The commits of a session, oldest first, with the point the session stands at.

    Attributes
    ----------
    entries : tuple[HistoryEntry, ...]
        Applied commits first, then the undone ones that can still be redone (nearest redo first).
    applied : int
        How many entries are in effect; ``entries[:applied]`` are applied, the rest are undone.
    base : LedgerState
        The state before the oldest kept commit (what ``jump_to(0)`` returns to).
    """

    entries: tuple[HistoryEntry, ...]
    applied: int
    base: LedgerState

    def __len__(self) -> int:
        return len(self.entries)

    def __iter__(self) -> Iterator[HistoryEntry]:
        return iter(self.entries)

    @property
    def current(self) -> Optional[HistoryEntry]:
        """The commit the session stands on (the last applied one), or ``None`` at the start."""
        return self.entries[self.applied - 1] if self.applied else None

    def state_at(self, position: int) -> LedgerState:
        """The state after ``position`` commits are applied.

        Parameters
        ----------
        position : int
            0 for the state before the oldest kept commit; ``len(history)`` for the latest.

        Returns
        -------
        LedgerState
            That state.

        Raises
        ------
        IndexError
            If ``position`` is outside ``0..len(history)``.
        """
        if not 0 <= position <= len(self.entries):
            raise IndexError(f"history position {position} is outside 0..{len(self.entries)}")
        return self.entries[position - 1].after if position else self.base

    def saved_position(self, saved: LedgerState) -> Optional[int]:
        """The position whose state is exactly the saved one, if the history still holds it.

        Parameters
        ----------
        saved : LedgerState
            The state the project file holds (``ProjectFile.saved_state``).

        Returns
        -------
        int or None
            The position of the commit after which the state is ``saved`` (0 for the base state), or
            ``None`` when no kept state is identical, for example after the oldest commits were dropped.
        """
        if self.base is saved:
            return 0
        for entry in self.entries:
            if entry.after is saved:
                return entry.position
        return None


def label_of(label: str) -> str:
    """A label fit for a list: the given text, or ``DEFAULT_LABEL`` when it is blank."""
    return label.strip() or DEFAULT_LABEL

