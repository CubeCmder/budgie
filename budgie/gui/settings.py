"""
budgie/gui/settings.py

Where the app keeps what the user sets: the recent projects, the startup option, the import layouts. One place makes
them, so a test can point them somewhere else and never touch the settings of the person who runs it.
"""
from __future__ import annotations

import os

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


__all__ = ["OVERRIDE_VARIABLE", "app_settings"]
