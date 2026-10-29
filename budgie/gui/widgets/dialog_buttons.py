"""
budgie/gui/widgets/dialog_buttons.py

Which button answers the Enter key in a dialog.
"""
from __future__ import annotations

from PyQt5.QtWidgets import QPushButton


def make_default(primary: QPushButton, *others: QPushButton) -> None:
    """Make ``primary`` the button that Enter presses, and keep ``others`` from taking it.

    Qt gives the Enter key to the first push button added to a dialog. Our footers add Cancel first, so
    without this a user who types a name and presses Enter cancels the dialog instead of confirming it.

    Parameters
    ----------
    primary : QPushButton
        The confirming button (Save, Create, Apply...). It becomes the dialog's default button.
    *others : QPushButton
        The other buttons of the footer (usually just Cancel). They stop being auto-default, so
        Enter never presses them, although a click or the Space key still does.

    Returns
    -------
    None
    """
    for button in others:
        button.setAutoDefault(False)
    primary.setAutoDefault(True)
    primary.setDefault(True)
