"""
budgie/gui/widgets/layouts.py

Emptying a layout without leaving ghosts. A widget that is only taken out of a layout and given to ``deleteLater`` is
still a child of its parent and still visible until the event loop deletes it, so it can paint over the rebuilt content
(or at the corner of the page) for a frame. Here each one is hidden and detached first.
"""
from __future__ import annotations

from PyQt5.QtWidgets import QLayout


def clear_layout(layout: QLayout) -> None:
    """Remove everything from a layout and schedule the widgets for deletion.

    Parameters
    ----------
    layout : QLayout
        The layout to empty. Nested layouts are emptied too; spacers go with their items.
    """
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.hide()
            widget.setParent(None)
            widget.deleteLater()
        elif item.layout() is not None:
            clear_layout(item.layout())


__all__ = ["clear_layout"]
