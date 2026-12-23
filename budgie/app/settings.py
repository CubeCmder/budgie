"""The two kinds of setting the application keeps outside the ledger.

* **Machine settings** belong to the computer and the person using it, whatever project is open: whether to save as you go,
  the recent projects. ``MachineSettings`` is the interface; the desktop gives it a Qt implementation, a web server another.
  ``MemoryMachineSettings`` is the plain one (for tests, scripts and a first run).
* **Project settings** belong to the open project file but not to its ledger (named filters, the last filter, how a page
  is arranged): no undo step, no revision change. ``ProjectSettings`` is the view of them over a ``ProjectFile``.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, Protocol

from budgie.project import ProjectFile


class MachineSettings(Protocol):
    """What the application remembers about the machine. Every attribute reads and writes (each write is kept).

    Attributes
    ----------
    autosave : bool
        Whether every change is saved as it is made (on by default).
    reopen_last : bool
        Whether the application opens the most recent project at startup (on by default).
    remember_filter : bool
        Whether a project opens with the filter it was closed with (off by default).
    recent_projects : tuple[Path, ...]
        The recently opened project files, most recent first, as they were stored (a file may be gone since).
    """

    autosave: bool
    reopen_last: bool
    remember_filter: bool
    recent_projects: tuple[Path, ...]


@dataclass
class MemoryMachineSettings:
    """Machine settings kept in memory, with the defaults of a first run."""

    autosave: bool = True
    reopen_last: bool = True
    remember_filter: bool = False
    recent_projects: tuple[Path, ...] = field(default_factory=tuple)


class ProjectSettings:
    """The settings of one open project, kept in its file beside the ledger.

    Every method raises ``ProjectError`` (a ``Refused``) when the file cannot be read or written. A write that
    changes the named filters tells ``on_filters_changed``.

    Parameters
    ----------
    project : ProjectFile
        The project whose file holds the settings.
    on_filters_changed : Callable[[], None]
        Called after a named filter was kept or forgotten.
    """

    def __init__(self, project: ProjectFile, on_filters_changed: Callable[[], None]) -> None:
        self._project = project
        self._on_filters_changed = on_filters_changed

    def saved_filters(self) -> dict[str, str]:
        """The filters the person named, as name to the text kept with it (in the order they were first saved)."""
        return self._project.saved_filters()

    def save_filter(self, name: str, body: str) -> None:
        """Keep a filter under a name, replacing the one with that name.

        Parameters
        ----------
        name : str
            The name the person gave.
        body : str
            What to keep, as text.
        """
        self._project.save_filter(name, body)
        self._on_filters_changed()

    def delete_filter(self, name: str) -> None:
        """Forget a named filter (nothing happens when there is none of that name)."""
        self._project.delete_filter(name)
        self._on_filters_changed()

    def last_filter(self) -> Optional[str]:
        """The filter in use when the project was last closed, or ``None``."""
        return self._project.last_filter()

    def set_last_filter(self, body: Optional[str]) -> None:
        """Keep the filter in use for the next time the project opens (``None`` forgets it). Nobody is told."""
        self._project.set_last_filter(body)

    def view_setting(self, name: str) -> Optional[str]:
        """A text that the interface keeps with the project (such as a dashboard layout), or ``None``."""
        return self._project.view_setting(name)

    def set_view_setting(self, name: str, body: Optional[str]) -> None:
        """Keep a text of the interface under a name, or forget it (``None``). Nobody is told."""
        self._project.set_view_setting(name, body)


__all__ = ["MachineSettings", "MemoryMachineSettings", "ProjectSettings"]
