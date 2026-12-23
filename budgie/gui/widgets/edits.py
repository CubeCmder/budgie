"""
budgie/gui/widgets/edits.py

How a page changes the project: it hands here a function that builds a command (``budgie.app.commands``). The project
saves the change (every page redraws from ``stateChanged``) and it can be undone; when the command is refused, whether
as it is built or as it runs, the user is told in the refusal's own sentence, and nothing is changed; a fault of Budgie
is told differently and never leaves the slot.
"""
from __future__ import annotations

import traceback
from typing import Callable

from PyQt5.QtWidgets import QMessageBox, QWidget

from budgie.app.commands import Command
from budgie.gui.app import BudgieApp
from budgie.utils.errors import Refused
from budgie.viewmodels.prompts import FAULT_AFTER_TEXT, FAULT_TEXT, FAULT_TITLE, REFUSED_TITLE


def apply_or_warn(parent: QWidget, build: Callable[[], Command]) -> bool:
    """Build a command and apply it to the open project, or say why it cannot be.

    Parameters
    ----------
    parent : QWidget
        The page or dialog that asks; the warning opens over it.
    build : Callable[[], Command]
        Makes the command (``lambda: commands.delete_person(state, person_id)``). It is called inside the ``try``: a command
        refuses at once when the record it names is gone or an amount is wrong, and that must reach the box and not the
        slot. The command carries the label of the undo history, so a page words none.

    Returns
    -------
    bool
        ``True`` when the project was changed (also when a fault came after the change), ``False`` when it was not.

    Notes
    -----
    A ``Refused`` is the application declining for a reason the person can act on (a name taken, a person who still owns
    accounts, a record that is gone): its own sentence is shown, under one title. Any other
    exception is a fault of Budgie and not of the person, and an exception that leaves a Qt slot ends the process, so it
    is caught here too: the person is told something went wrong, and the traceback goes to stderr.
    """
    projects = BudgieApp.instance().projects
    before = projects.state
    try:
        projects.apply(build())
    except Refused as refusal:
        QMessageBox.warning(parent, REFUSED_TITLE, str(refusal))
        return False
    except Exception:       # a bug: it must not leave the slot, and it must not look like the person's doing
        traceback.print_exc()
        changed = projects.state is not before
        QMessageBox.warning(parent, FAULT_TITLE, FAULT_AFTER_TEXT if changed else FAULT_TEXT)
        return changed
    return True


def warn_if_refused(parent: QWidget, build: Callable[[], Command]) -> bool:
    """Say now whether a command would be refused, without applying it: for a page that must not ask a question first.

    Parameters
    ----------
    parent : QWidget
        The page or dialog that asks; the warning opens over it.
    build : Callable[[], Command]
        Makes the command, as for ``apply_or_warn``.

    Returns
    -------
    bool
        ``True`` when the command is refused (the person has been told and nothing was changed), ``False`` when it would
        be accepted (nothing was changed either: it is only previewed).

    Notes
    -----
    The command is previewed, so the answer is the command's own and no rule is written twice. A fault of Budgie is
    reported as in ``apply_or_warn`` and counts as a refusal.
    """
    projects = BudgieApp.instance().projects
    try:
        projects.preview(build())
    except Refused as refusal:
        QMessageBox.warning(parent, REFUSED_TITLE, str(refusal))
        return True
    except Exception:
        traceback.print_exc()
        QMessageBox.warning(parent, FAULT_TITLE, FAULT_TEXT)
        return True
    return False


__all__ = ["apply_or_warn", "warn_if_refused"]
