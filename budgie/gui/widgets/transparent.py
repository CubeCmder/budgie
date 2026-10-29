"""
budgie/gui/widgets/transparent.py

Make a widget see-through without breaking its tooltip.

``widget.setStyleSheet("background: transparent;")`` looks harmless, but a style sheet with no selector also
applies to the tooltip of the widget (and of every widget below it). The tooltip then paints black text on a
transparent panel, which is black on black over the dark sidebar. A selector that only the widget itself matches
keeps the tooltip on the application's light skin.
"""
from __future__ import annotations

from PyQt5.QtWidgets import QWidget

_PROPERTY = "seeThrough"


def make_transparent(widget: QWidget, *, border: bool = True) -> None:
    """Give ``widget`` a transparent background (and no border) that does not leak into its tooltip.

    Parameters
    ----------
    widget : QWidget
        The widget to change. Its children are not affected, unlike a bare style sheet; give them their own
        style or call this on them too.
    border : bool
        ``True`` (the default) also removes the border, like ``"background: transparent; border: none;"``.
        ``False`` changes only the background.

    Returns
    -------
    None
        Replaces any style sheet the widget had.
    """
    widget.setProperty(_PROPERTY, True)
    declarations = "background: transparent;" + (" border: none;" if border else "")
    widget.setStyleSheet(f'*[{_PROPERTY}="true"] {{ {declarations} }}')
