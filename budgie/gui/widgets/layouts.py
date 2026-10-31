"""
budgie/gui/widgets/layouts.py

Emptying a layout without leaving ghosts. A widget that is only taken out of a layout and given to ``deleteLater`` is
still a child of its parent and still visible until the event loop deletes it, so it can paint over the rebuilt content
(or at the corner of the page) for a frame. Here each one is hidden and detached first.
"""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from PyQt5.QtWidgets import QLayout, QWidget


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


@contextmanager
def updates_paused(widget: QWidget) -> Iterator[None]:
    """Do not paint a widget while it is rebuilt, so a half-built page (or a new child that is not placed yet) never shows.

    Parameters
    ----------
    widget : QWidget
        The widget (usually a page) whose content is about to be replaced. It is painted once when the block ends.
    """
    was = widget.updatesEnabled()
    widget.setUpdatesEnabled(False)
    try:
        yield
    finally:
        widget.setUpdatesEnabled(was)


__all__ = ["clear_layout", "updates_paused"]
