"""
budgie/gui/widgets/icon_button.py

The small square icon button of the editors (rename, delete, confirm, cancel).
"""
from __future__ import annotations

from collections.abc import Callable

from PyQt5.QtCore import QSize, Qt
from PyQt5.QtWidgets import QToolButton

from budgie.gui.app import BudgieApp
from budgie.gui.style import painted_icon


def icon_button(kind: str, tooltip: str, callback: Callable[[], None], danger: bool = False) -> QToolButton:
    """Make a 28 px tool button with a line icon.

    Parameters
    ----------
    kind : str
        The icon (``style.painted_icon`` names it: ``"check"``, ``"close"``, ``"pencil"``, ...).
    tooltip : str
        What the button does.
    callback : Callable[[], None]
        Called when the button is clicked.
    danger : bool
        Whether the button destroys something: it is then drawn in the expense colour.

    Returns
    -------
    QToolButton
        The button, with no parent yet.
    """
    p = BudgieApp.instance().palette
    button = QToolButton()
    button.setProperty("role", "tool")
    if danger:
        button.setProperty("danger", "true")
    button.setIcon(painted_icon(kind, p.expense if danger else p.text_muted, 14))
    button.setIconSize(QSize(14, 14))
    button.setFixedSize(28, 28)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.setToolTip(tooltip)
    button.clicked.connect(lambda _checked=False: callback())
    return button


__all__ = ["icon_button"]
