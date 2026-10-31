"""
budgie/gui/widgets/layouts.py

Emptying a layout without leaving ghosts. A widget that is only taken out of a layout and given to ``deleteLater`` is
still a child of its parent and still visible until the event loop deletes it, so it can paint over the rebuilt content
(or at the corner of the page) for a frame. Here each one is hidden and detached first.
"""
from __future__ import annotations

from PyQt5.QtWidgets import QHBoxLayout, QLayout, QVBoxLayout, QWidget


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


def side_panel_layout(page: QWidget, panel: QWidget) -> QVBoxLayout:
    """Lay a page out as a panel on the left and a content column beside it (the Overview and the Transactions tab).

    Parameters
    ----------
    page : QWidget
        The page; it gets the layout.
    panel : QWidget
        The panel on the left (a ``FilterPanel``).

    Returns
    -------
    QVBoxLayout
        The column on the right, with the page's usual margins and spacing, ready for the topbar and the content.
    """
    from budgie.gui.app import BudgieApp      # here: the app module imports this one through the pages
    s = BudgieApp.instance().sizing
    root = QHBoxLayout(page)
    root.setContentsMargins(0, 0, 0, 0)
    root.setSpacing(0)
    root.addWidget(panel)
    content = QWidget()
    column = QVBoxLayout(content)
    column.setContentsMargins(s.spacing_lg, s.spacing_md, s.spacing_lg, s.spacing_md)
    column.setSpacing(s.spacing_sm)
    root.addWidget(content, stretch=1)
    return column


__all__ = ["clear_layout", "side_panel_layout"]
