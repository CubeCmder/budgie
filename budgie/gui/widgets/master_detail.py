"""
budgie/gui/widgets/master_detail.py

The parts every page shares that has a list on the left and the chosen item on the right (Groups, Audit) and the title
block that every page starts with: the heading with its subtitle, the two scrolling columns, the row that can be chosen,
and the grey note that fills an empty column.
"""
from __future__ import annotations

from typing import Callable, NamedTuple, Optional

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QMouseEvent
from PyQt5.QtWidgets import QFrame, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, QWidget

from budgie.gui.app import BudgieApp


def page_header(title: str, topbar: Optional[QHBoxLayout] = None, subtitle: str = "No project open") -> tuple[QHBoxLayout, QLabel]:
    """Put the heading of a page and its subtitle at the left of a top bar.

    Parameters
    ----------
    title : str
        The heading of the page.
    topbar : QHBoxLayout, optional
        The bar to fill (a page that draws a frame around its bar passes its own layout); a new one when ``None``.
    subtitle : str
        The first text of the subtitle, before a project is read.

    Returns
    -------
    tuple[QHBoxLayout, QLabel]
        The bar, with a stretch after the heading so that buttons added next sit at the right, and the subtitle label
        for the page to update.
    """
    bar = topbar if topbar is not None else QHBoxLayout()
    box = QVBoxLayout()
    box.setSpacing(2)
    heading = QLabel(title)
    heading.setProperty("role", "page-title")
    box.addWidget(heading)
    label = QLabel(subtitle)
    label.setProperty("role", "page-subtitle")
    box.addWidget(label)
    bar.addLayout(box)
    bar.addStretch()
    return bar, label


class MasterDetail(NamedTuple):
    """The two columns of a master-detail page.

    Attributes
    ----------
    body : QHBoxLayout
        The row that holds both columns; the page adds it to its own layout.
    master : QVBoxLayout
        The layout inside the list on the left. Fill it with ``SelectableRow`` and empty it with ``clear_layout``.
    detail : QVBoxLayout
        The layout inside the scrolling column on the right.
    """

    body: QHBoxLayout
    master: QVBoxLayout
    detail: QVBoxLayout


def _scroller(width: Optional[int] = None) -> QScrollArea:
    """A scroll area with no frame, no horizontal bar and a see-through background."""
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    if width is not None:
        scroll.setFixedWidth(width)
    scroll.setStyleSheet("QScrollArea { background: transparent; }")
    return scroll


def _host(scroll: QScrollArea, name: str) -> QWidget:
    """The widget inside a scroll area, see-through so that the page background shows."""
    host = QWidget()
    host.setObjectName(name)
    host.setStyleSheet(f"#{name} {{ background: transparent; }}")
    scroll.setWidget(host)
    return host


def master_detail(list_width: int) -> MasterDetail:
    """Build the list on the left and the scrolling detail on the right.

    Parameters
    ----------
    list_width : int
        The fixed width of the list in pixels.

    Returns
    -------
    MasterDetail
        The body row and the layouts of the two columns.
    """
    spacing = BudgieApp.instance().sizing.spacing_md
    body = QHBoxLayout()
    body.setSpacing(spacing)

    list_scroll = _scroller(list_width)
    master = QVBoxLayout(_host(list_scroll, "masterHost"))
    master.setContentsMargins(0, 0, 4, 0)
    master.setSpacing(4)
    body.addWidget(list_scroll)

    body.addWidget(_detail_column(spacing), stretch=1)
    return MasterDetail(body, master, _detail_layout(body))


def _detail_column(spacing: int) -> QScrollArea:
    """The scrolling column on the right, with the layout of its content as ``layout()`` of its widget."""
    detail_scroll = _scroller()
    detail = QVBoxLayout(_host(detail_scroll, "detailHost"))
    detail.setContentsMargins(0, 0, 6, 0)
    detail.setSpacing(spacing)
    return detail_scroll


def _detail_layout(body: QHBoxLayout) -> QVBoxLayout:
    """The layout inside the detail column, which is the last widget of the body."""
    scroll = body.itemAt(body.count() - 1).widget()
    assert isinstance(scroll, QScrollArea)
    layout = scroll.widget().layout()
    assert isinstance(layout, QVBoxLayout)
    return layout


def widget_detail(left: QWidget) -> tuple[QHBoxLayout, QVBoxLayout]:
    """A page with a widget of its own on the left (the filter panel) and the scrolling detail on the right.

    Parameters
    ----------
    left : QWidget
        The left column. It keeps its own width.

    Returns
    -------
    tuple[QHBoxLayout, QVBoxLayout]
        The body row, which the page adds to its own layout, and the layout inside the detail column.
    """
    spacing = BudgieApp.instance().sizing.spacing_md
    body = QHBoxLayout()
    body.setSpacing(spacing)
    body.addWidget(left)
    body.addWidget(_detail_column(spacing), stretch=1)
    return body, _detail_layout(body)


def hint_label(layout: QVBoxLayout, text: str) -> QLabel:
    """Add a centred grey note to a column that has nothing else to show.

    Parameters
    ----------
    layout : QVBoxLayout
        The column to add the note to.
    text : str
        What to say.

    Returns
    -------
    QLabel
        The label that was added.
    """
    label = QLabel(text)
    label.setWordWrap(True)
    label.setAlignment(Qt.AlignCenter)
    label.setStyleSheet(f"color: {BudgieApp.instance().palette.text_hint}; padding: 60px 40px;")
    layout.addWidget(label)
    return label


class SelectableRow(QFrame):
    """A row of the list on the left: a card-less row with an accent bar when it is the chosen one.

    A subclass adds its widgets to ``self.row`` and then calls ``seal``. The whole row is one click target.
    """

    def __init__(self, selected: bool, on_click: Callable[[], None], parent: Optional[QWidget] = None) -> None:
        """
        Parameters
        ----------
        selected : bool
            Whether this is the chosen row (it gets the surface colour, a border and the accent bar).
        on_click : Callable[[], None]
            Called when the row is clicked with the left button.
        parent : QWidget, optional
            The parent widget.
        """
        super().__init__(parent)
        p = BudgieApp.instance().palette
        self._on_click = on_click
        self.selected = selected
        self.setObjectName("selectableRow")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setCursor(Qt.PointingHandCursor)
        accent = p.accent if selected else "transparent"
        self.setStyleSheet(
            f"#selectableRow {{ background: {p.surface if selected else 'transparent'};"
            f" border: 1px solid {p.border if selected else 'transparent'}; border-left: 3px solid {accent};"
            f" border-radius: 8px; }}"
            f"#selectableRow:hover {{ background: {p.surface}; }}"
        )
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(10, 8, 12, 8)
        self.row.setSpacing(8)

    def title_style(self) -> str:
        """The style of the first line of text in the row: bolder when the row is the chosen one."""
        p = BudgieApp.instance().palette
        return f"color: {p.text_primary}; font-weight: {600 if self.selected else 500}; background: transparent;"

    def seal(self) -> None:
        """Let the clicks of every child reach the row; call it after the last widget was added."""
        for child in self.findChildren(QWidget):
            child.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.LeftButton and self.rect().contains(event.pos()):
            self._on_click()
        super().mouseReleaseEvent(event)


__all__ = ["MasterDetail", "SelectableRow", "hint_label", "master_detail", "page_header", "widget_detail"]
