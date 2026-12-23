"""
budgie/gui/widgets/edits.py

How a page changes the project: it builds a change and hands it here. The project saves the change (every page redraws
from ``stateChanged``) and it can be undone; when the ledger refuses it (a change that would break a reference) the user
is told, and nothing is changed; a fault of Budgie is told differently and never leaves the slot.
"""
from __future__ import annotations

import traceback
from typing import Callable

from PyQt5.QtWidgets import QMessageBox, QWidget

from budgie.gui.app import BudgieApp
from budgie.ledger.state import LedgerState
from budgie.utils.errors import Refused

#: The title of the box that says the ledger refused a change (the person can act on it).
REFUSED_TITLE = "Cannot apply change"
#: The title and the words of the box for a fault of Budgie itself (the person cannot act on it).
FAULT_TITLE = "Unexpected error"
FAULT_TEXT = "Something went wrong in Budgie. Nothing was changed."
#: The same when the fault came after the change was made (a listener that failed): it stands, and can be undone.
FAULT_AFTER_TEXT = "Your change was made, but something went wrong in Budgie afterwards."


def apply_or_warn(parent: QWidget, change: Callable[[LedgerState], LedgerState], label: str) -> bool:
    """Apply a change to the open project, or say why it cannot be.

    Parameters
    ----------
    parent : QWidget
        The page or dialog that asks; the warning opens over it.
    change : Callable[[LedgerState], LedgerState]
        The change, a function from a state to a state.
    label : str
        What the change did, in the words of the undo history (every edit has one).

    Returns
    -------
    bool
        ``True`` when the project was changed (also when a fault came after the change), ``False`` when it was not.

    Notes
    -----
    A ``Refused`` is the application declining for a reason the person can act on: it is shown as it is. Any other
    exception is a fault of Budgie and not of the person, and an exception that leaves a Qt slot ends the process, so it
    is caught here too: the person is told something went wrong, and the traceback goes to stderr.
    """
    projects = BudgieApp.instance().projects
    before = projects.state
    try:
        projects.apply(change, label)
    except Refused as refusal:
        QMessageBox.warning(parent, REFUSED_TITLE, str(refusal))
        return False
    except Exception:       # a bug: it must not leave the slot, and it must not look like the person's doing
        traceback.print_exc()
        changed = projects.state is not before
        QMessageBox.warning(parent, FAULT_TITLE, FAULT_AFTER_TEXT if changed else FAULT_TEXT)
        return changed
    return True


__all__ = ["apply_or_warn"]
