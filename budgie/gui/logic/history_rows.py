"""
budgie/gui/logic/history_rows.py

What the history panel, the undo/redo drop-downs and the undo note say, with no Qt in it so it can be tested:
rows built from a ``History``, relative times, and the wording of the note.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Optional

from budgie.session.history import History, HistoryEntry

START_TITLE = "Start"
START_DETAIL = "Before the first change"
MENU_LIMIT = 10


class RowKind(Enum):
    """How a row stands against the current position of the session."""

    APPLIED = "applied"      # in effect, before the current one
    CURRENT = "current"      # the last applied commit: where the session stands
    UNDONE = "undone"        # undone, can be redone
    START = "start"          # the state before the oldest kept commit


@dataclass(frozen=True)
class HistoryRow:
    """One line of the history panel or of a drop-down.

    Attributes
    ----------
    position : int
        Where ``Session.jump_to`` goes when the row is clicked (see ``history_rows`` and ``menu_rows``).
    title : str
        The label of the commit.
    detail : str
        What it changed and when, for example ``"+3 rules · 2 min ago"``.
    kind : RowKind
        Applied, current, undone or start.
    saved : bool
        ``True`` when the project file holds exactly the state at this position.
    age : str
        How long ago, from ``relative_time`` (empty when unknown, and for the start).
    """

    position: int
    title: str
    detail: str
    kind: RowKind
    saved: bool = False
    age: str = ""


def relative_time(when: Optional[datetime], now: Optional[datetime] = None) -> str:
    """Say how long ago something happened, in a few words.

    Parameters
    ----------
    when : datetime or None
        When it happened (timezone-aware); ``None`` when unknown.
    now : datetime, optional
        The current time (timezone-aware); the real time when omitted. Tests pass a fixed one.

    Returns
    -------
    str
        ``"just now"`` under 10 s, then ``"42 s ago"``, ``"5 min ago"``, ``"3 h ago"``, ``"yesterday"``, and a
        ``YYYY-MM-DD`` date from two days on. An empty string when ``when`` is ``None``. A time in the future
        (a clock change) reads ``"just now"``.
    """
    if when is None:
        return ""
    now = now or datetime.now(timezone.utc)
    seconds = (now - when).total_seconds()
    if seconds < 10:
        return "just now"
    if seconds < 60:
        return f"{int(seconds)} s ago"
    if seconds < 3600:
        return f"{int(seconds // 60)} min ago"
    if seconds < 86400:
        return f"{int(seconds // 3600)} h ago"
    days = (now.astimezone().date() - when.astimezone().date()).days
    if days <= 1:
        return "yesterday"
    return when.astimezone().date().isoformat()


def _short(text: str, limit: int = 56) -> str:
    """``text`` cut to ``limit`` characters with an ellipsis, so a long label cannot overflow a row."""
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _detail(entry: HistoryEntry, now: Optional[datetime]) -> str:
    """The second line of a row: the summary of the change and its age."""
    age = relative_time(entry.when, now)
    return f"{entry.summary} · {age}" if age else entry.summary


def history_rows(history: History, saved_position: Optional[int], now: Optional[datetime] = None) -> list[HistoryRow]:
    """The rows of the history panel, newest first, ending with the start.

    Parameters
    ----------
    history : History
        From ``Session.history()``.
    saved_position : int or None
        The position the project file holds (``History.saved_position``); ``None`` when not in the history.
    now : datetime, optional
        The time the ages are counted from; the real time when omitted.

    Returns
    -------
    list[HistoryRow]
        One row per commit, undone ones on top (greyed by the view), the current one marked, then a
        ``START`` row for position 0. Empty when nothing was done yet. Clicking a row jumps to its position.
    """
    if not len(history):
        return []
    rows: list[HistoryRow] = []
    for entry in reversed(history.entries):
        if not entry.applied:
            kind = RowKind.UNDONE
        elif entry.position == history.applied:
            kind = RowKind.CURRENT
        else:
            kind = RowKind.APPLIED
        rows.append(HistoryRow(entry.position, _short(entry.label), _detail(entry, now), kind, entry.position == saved_position,
                               relative_time(entry.when, now)))
    rows.append(HistoryRow(0, START_TITLE, START_DETAIL, RowKind.START, saved_position == 0))
    return rows


def menu_rows(history: History, *, redo: bool, limit: int = MENU_LIMIT, now: Optional[datetime] = None) -> list[HistoryRow]:
    """The entries of an undo or a redo drop-down, nearest step first.

    Parameters
    ----------
    history : History
        From ``Session.history()``.
    redo : bool
        ``False`` for the undo drop-down (applied commits, newest first); ``True`` for redo (undone
        commits, the next one to redo first).
    limit : int
        Most rows to give.
    now : datetime, optional
        The time the ages are counted from.

    Returns
    -------
    list[HistoryRow]
        Rows whose ``position`` is where a click jumps: for undo, the position *before* that commit (so the
        commit and every newer one are undone); for redo, the position *after* it (so it and every older
        undone one are redone).
    """
    if redo:
        entries = [e for e in history.entries if not e.applied][:limit]
        return [HistoryRow(e.position, _short(e.label), _detail(e, now), RowKind.UNDONE, age=relative_time(e.when, now)) for e in entries]
    entries = [e for e in reversed(history.entries) if e.applied][:limit]
    return [HistoryRow(e.position - 1, _short(e.label), _detail(e, now), RowKind.APPLIED, age=relative_time(e.when, now)) for e in entries]


def step_note(kind: str, label: str) -> str:
    """The text of the note shown after an undo, a redo or a jump.

    Parameters
    ----------
    kind : str
        ``"undo"``, ``"redo"`` or ``"jump"``.
    label : str
        The label of the commit that was undone or redone; for a jump, of the commit the session now stands on
        (empty for the start).

    Returns
    -------
    str
        For example ``"Undid: Rename Coffee to Cafe"``, ``"Redid: Add rule"``, ``"Went to: Import"``,
        ``"Went back to the start"``.
    """
    if kind == "undo":
        return f"Undid: {label}"
    if kind == "redo":
        return f"Redid: {label}"
    return f"Went to: {label}" if label else "Went back to the start"
