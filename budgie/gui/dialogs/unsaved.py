"""
budgie/gui/dialogs/unsaved.py

The one question the app asks about unsaved work: before anything that would leave the open project
(open another, create one, close it, quit), save, discard or stay.
"""
from __future__ import annotations

from typing import Optional

from PyQt5.QtWidgets import QMessageBox, QWidget

from budgie.gui.project_manager import ProjectManager


def settle_unsaved(projects: ProjectManager, parent: Optional[QWidget] = None) -> bool:
    """Make sure leaving the open project loses nothing.

    Nothing is asked when there is nothing unsaved. Otherwise a box offers Save, Discard and Cancel. This also
    catches a failed automatic save, so changes that never reached the file are never dropped silently.

    Parameters
    ----------
    projects : ProjectManager
        The project manager; its ``is_dirty`` decides whether to ask.
    parent : QWidget, optional
        The window the box belongs to.

    Returns
    -------
    bool
        ``True`` when it is safe to go on (nothing unsaved, saved, or the user chose to discard);
        ``False`` when the user cancelled or the save failed (the project stays open and keeps its changes).
    """
    if not projects.is_dirty:
        return True
    box = QMessageBox(QMessageBox.Question, "Unsaved changes",
                      f"{projects.name} has changes that are not saved.", parent=parent)
    box.setInformativeText("Save them before you leave, or discard them?")
    box.setStandardButtons(QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
    box.setDefaultButton(QMessageBox.Save)
    choice = box.exec_()
    if choice == QMessageBox.Save:
        return projects.save()          # on failure saveFailed has told the user; stay
    return choice == QMessageBox.Discard
