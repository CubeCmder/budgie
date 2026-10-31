"""
budgie/gui/widgets/edits.py

How a page changes the project: it builds a change and hands it here. The project saves the change (every page redraws
from ``stateChanged``) and it can be undone; when the ledger refuses it (a change that would break a reference) the user
is told, and nothing is changed.
"""
from __future__ import annotations

from typing import Callable

from PyQt5.QtWidgets import QMessageBox, QWidget

from budgie.gui.app import BudgieApp
from budgie.ledger.state import LedgerState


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
        ``True`` when the project was changed, ``False`` when the ledger refused the change.
    """
    try:
        BudgieApp.instance().projects.apply(change, label)
    except Exception as exc:        # the ledger refuses what would break a reference
        QMessageBox.warning(parent, "Cannot apply change", str(exc))
        return False
    return True


__all__ = ["apply_or_warn"]
