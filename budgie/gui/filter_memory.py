"""
budgie/gui/filter_memory.py

The filter that the user had when the project was closed, kept in the project file and brought back when the project is
opened again. A per-machine setting (``ProjectManager.remember_filter``, off by default) turns it on: a project that
opens with part of its transactions out of view can surprise the user, and the "x of y" line says so only after the fact.

With the setting off, a project still opens with a clean filter: the filter of the project that was open before does
not follow the user to the next one.
"""
from __future__ import annotations

from typing import Optional

from PyQt5.QtCore import QObject, QTimer, pyqtSlot

from budgie.gui.filter_hub import FilterHub
from budgie.gui.project_manager import ProjectManager


class FilterMemory(QObject):
    """Writes the filter in use to the project file, and hands the kept one to the panels on open.

    A change of the filter is written once the user has stopped for ``DELAY_MS``, so typing in the search box does not
    write the file for each key. ``flush`` writes at once (the app calls it as it quits).
    """

    DELAY_MS = 800

    def __init__(self, projects: ProjectManager, hub: FilterHub, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._projects = projects
        self._hub = hub
        self._due = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(self.DELAY_MS)
        self._timer.timeout.connect(self.flush)
        projects.projectChanged.connect(self._on_project_changed)
        hub.changed.connect(self._on_filter_changed)

    @pyqtSlot(object)
    def _on_project_changed(self, session: object) -> None:
        """A project opened or closed: the panels take its kept filter, or a clean one, when they get their data."""
        self._timer.stop()
        self._due = False
        if session is None:
            return
        kept = self._projects.last_filter() if self._projects.remember_filter else None
        self._hub.set_pending(kept or "")

    @pyqtSlot()
    def _on_filter_changed(self) -> None:
        """The user changed the filter: write it soon."""
        if self._projects.remember_filter and self._projects.path is not None:
            self._due = True
            self._timer.start()

    @pyqtSlot()
    def flush(self) -> None:
        """Write the filter in use now, if a change waits to be written."""
        self._timer.stop()
        if not self._due:
            return
        self._due = False
        panels = self._hub.panels()
        if panels and self._projects.path is not None:
            self._projects.set_last_filter(panels[0].saved_text())


__all__ = ["FilterMemory"]
