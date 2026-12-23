"""
budgie/gui/settings.py

Where the app keeps what the user sets: the recent projects, the startup option, the import layouts. One place makes
them, so a test can point them somewhere else and never touch the settings of the person who runs it.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Final, Optional

from PyQt5.QtCore import QSettings

#: Names a file. When it is set, the settings live in that file (INI format) instead of the registry or the user's
#: settings folder. Only the tests set it.
OVERRIDE_VARIABLE = "BUDGIE_SETTINGS_FILE"


def app_settings() -> QSettings:
    """The settings of the app.

    Returns
    -------
    QSettings
        The native store of the user (the registry on Windows) under ``Budgie/Budgie``, or the INI file that
        ``BUDGIE_SETTINGS_FILE`` names. Each call makes a new object on the same store.
    """
    override = os.environ.get(OVERRIDE_VARIABLE)
    if override:
        return QSettings(override, QSettings.IniFormat)
    return QSettings("Budgie", "Budgie")


#: The keys the machine settings are stored under. They are what a person's file already holds: never rename one.
AUTOSAVE_KEY: Final = "autosave"
REOPEN_LAST_KEY: Final = "reopen_last"
REMEMBER_FILTER_KEY: Final = "remember_filter"
RECENT_PROJECTS_KEY: Final = "recent_projects"


class QtMachineSettings:
    """The desktop's ``budgie.app.settings.MachineSettings``: the machine's choices, kept in ``QSettings``.

    One object is kept (as the project manager always did), so a test can point a manager at a file of its own with
    ``store``. Reads give the default of a first run for a key that was never written.

    Parameters
    ----------
    store : QSettings, optional
        Where to keep them; ``app_settings()`` when omitted.

    Attributes
    ----------
    store : QSettings
        The store in use (replaceable).
    autosave : bool
        Whether every change is saved as it is made (on by default).
    reopen_last : bool
        Whether the application opens the most recent project at startup (on by default).
    remember_filter : bool
        Whether a project opens with the filter it was closed with (off by default).
    recent_projects : tuple[Path, ...]
        The recently opened project files, most recent first, as they were stored.
    """

    def __init__(self, store: Optional[QSettings] = None) -> None:
        self.store: QSettings = store if store is not None else app_settings()

    @property
    def autosave(self) -> bool:
        return bool(self.store.value(AUTOSAVE_KEY, True, type=bool))

    @autosave.setter
    def autosave(self, value: bool) -> None:
        self.store.setValue(AUTOSAVE_KEY, bool(value))

    @property
    def reopen_last(self) -> bool:
        return bool(self.store.value(REOPEN_LAST_KEY, True, type=bool))

    @reopen_last.setter
    def reopen_last(self, value: bool) -> None:
        self.store.setValue(REOPEN_LAST_KEY, bool(value))

    @property
    def remember_filter(self) -> bool:
        return bool(self.store.value(REMEMBER_FILTER_KEY, False, type=bool))

    @remember_filter.setter
    def remember_filter(self, value: bool) -> None:
        self.store.setValue(REMEMBER_FILTER_KEY, bool(value))

    @property
    def recent_projects(self) -> tuple[Path, ...]:
        return tuple(Path(entry) for entry in self.store.value(RECENT_PROJECTS_KEY, [], type=list))

    @recent_projects.setter
    def recent_projects(self, value: tuple[Path, ...]) -> None:
        self.store.setValue(RECENT_PROJECTS_KEY, [str(path) for path in value])


__all__ = ["OVERRIDE_VARIABLE", "QtMachineSettings", "app_settings"]
