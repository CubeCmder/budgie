"""What a workspace tells its listeners: frozen events, one class for each thing that can happen.

A listener is any callable that takes an ``Event``; ``Workspace.subscribe`` registers one. The events carry the new
value, so a listener never has to ask the workspace what changed.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from budgie.ledger.state import LedgerState
from budgie.utils.errors import Violation


@dataclass(frozen=True, slots=True)
class ProjectOpened:
    """A project was opened or created and is now the active one. A project that was open before is closed by it.

    Attributes
    ----------
    path : Path
        The project file.
    """

    path: Path


@dataclass(frozen=True, slots=True)
class ProjectClosed:
    """The project was closed and none is open. Nothing is lost: every change was saved, or ``is_dirty`` said it was not."""


@dataclass(frozen=True, slots=True)
class StateChanged:
    """The ledger changed (a commit, an undo, a redo, a jump). The save, if any, has already happened.

    Attributes
    ----------
    state : LedgerState
        The new current state.
    """

    state: LedgerState


@dataclass(frozen=True, slots=True)
class SaveFailed:
    """A save that nobody asked for failed (the one after a change). The change stays in memory.

    A save that a caller asked for (``Workspace.save``, turning autosave on) raises ``Refused`` to that caller instead.

    Attributes
    ----------
    violations : tuple[Violation, ...]
        Why, as typed violations; ``render()`` of each is the sentence.
    """

    violations: tuple[Violation, ...]


@dataclass(frozen=True, slots=True)
class DirtyChanged:
    """Whether the open project has unsaved changes flipped. Told once for each flip.

    Attributes
    ----------
    dirty : bool
        The new value of ``Workspace.is_dirty``.
    """

    dirty: bool


@dataclass(frozen=True, slots=True)
class AutosaveChanged:
    """Autosave was turned on or off.

    Attributes
    ----------
    enabled : bool
        The new setting.
    """

    enabled: bool


@dataclass(frozen=True, slots=True)
class FiltersChanged:
    """A named filter was kept or forgotten."""


#: Everything a listener may be told.
type Event = (ProjectOpened | ProjectClosed | StateChanged | SaveFailed | DirtyChanged | AutosaveChanged
              | FiltersChanged)

__all__ = ["AutosaveChanged", "DirtyChanged", "Event", "FiltersChanged", "ProjectClosed", "ProjectOpened", "SaveFailed",
           "StateChanged"]
