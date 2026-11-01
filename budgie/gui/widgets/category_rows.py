"""
budgie/gui/widgets/category_rows.py

The rows of the Categories page: a row of the tree (one type, category or subcategory) and a row of the rules list (one pattern of a category).
"""
from __future__ import annotations

from typing import Optional

from PyQt5.QtCore import QSize, Qt, pyqtSignal
from PyQt5.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QWidget,
)

from budgie.gui.app import BudgieApp
from budgie.gui.style import painted_icon
from budgie.ledger.records.categories import CategoryType


MONO = "Consolas"


def color_of_type(cat_type: CategoryType) -> str:
    """Semantic dot color per type; Transfer stays neutral gray per spec."""
    p = BudgieApp.instance().palette
    return {
        CategoryType.Income:   p.income,
        CategoryType.Expense:  p.expense,
        CategoryType.Savings:  p.savings,
        CategoryType.Transfer: p.neutral,
    }[cat_type]


class TreeRow(QPushButton):
    """
    One selectable row of the hierarchy tree.

    ``kind`` is ``"cat"``, ``"sub"``, or ``"uncat"``. Category rows carry a
    chevron toggle that expands/collapses their subcategories without
    changing the selection.
    """

    toggled_expand = pyqtSignal()

    def __init__(
        self,
        kind: str,
        text: str,
        count: int,
        indent: int = 0,
        expandable: bool = False,
        expanded: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.kind = kind
        self.setProperty("role", "tree-row")
        self.setProperty("selected", "false")
        self.setCursor(Qt.PointingHandCursor)

        app = BudgieApp.instance()
        p = app.palette

        layout = QHBoxLayout(self)
        layout.setContentsMargins(14 + indent, 5, 14, 5)
        layout.setSpacing(6)

        if expandable:
            chev = QToolButton()
            chev.setAutoRaise(True)
            chev.setFixedSize(14, 14)
            chev.setCursor(Qt.PointingHandCursor)
            icon_name = "chevron_down" if expanded else "chevron_right"
            chev.setIcon(app.icons.tinted(icon_name, p.text_hint))
            chev.setIconSize(QSize(10, 10))
            chev.clicked.connect(self.toggled_expand)
            layout.addWidget(chev)

        name_lbl = QLabel(text)
        if kind == "cat":
            name_lbl.setStyleSheet("font-weight: 500;")
        elif kind == "uncat":
            name_lbl.setStyleSheet(f"font-style: italic; color: {p.attention_text};")
        else:
            name_lbl.setStyleSheet(f"color: {p.text_muted};")
        layout.addWidget(name_lbl)
        layout.addStretch()

        count_lbl = QLabel(str(count))
        count_color = p.attention_text if kind == "uncat" else p.text_hint
        count_lbl.setStyleSheet(
            f"color: {count_color}; font-size: {app.typo.size_sm}pt;"
        )
        layout.addWidget(count_lbl)

        # Labels must not swallow the selection click; the chevron keeps its own.
        for child in self.findChildren(QLabel):
            child.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def set_selected(self, selected: bool) -> None:
        self.setProperty("selected", "true" if selected else "false")
        self.style().unpolish(self)
        self.style().polish(self)


class PatternRow(QFrame):
    """Rule editor row: kind tag, monospace expression, hits, hover ✕."""

    deleteRequested = pyqtSignal()

    def __init__(self, kind_label: str, tag_role: str, expression: str,
                 hits: Optional[int], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("role", "row-card")
        app = BudgieApp.instance()
        p = app.palette

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 7, 10, 7)
        layout.setSpacing(8)

        tag = QLabel(kind_label)
        tag.setProperty("role", tag_role)
        layout.addWidget(tag)

        expr = QLabel(expression)
        expr.setStyleSheet(f"font-family: {MONO}; font-size: {app.typo.size_sm + 1}pt;")
        expr.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        layout.addWidget(expr, stretch=1)

        hits_text = f"{hits} hits" if hits is not None else "invalid"
        hits_lbl = QLabel(hits_text)
        hits_color = p.amber if hits is None else p.text_muted
        hits_lbl.setStyleSheet(
            f"color: {hits_color}; font-size: {app.typo.size_sm}pt;"
        )
        layout.addWidget(hits_lbl)

        delete_btn = QToolButton()
        delete_btn.setProperty("role", "tool")
        delete_btn.setProperty("danger", "true")
        delete_btn.setIcon(painted_icon("close", p.text_muted, 12))
        delete_btn.setIconSize(QSize(12, 12))
        delete_btn.setCursor(Qt.PointingHandCursor)
        delete_btn.setToolTip("Remove pattern")
        delete_btn.clicked.connect(self.deleteRequested)
        policy = delete_btn.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        delete_btn.setSizePolicy(policy)
        delete_btn.hide()
        layout.addWidget(delete_btn)
        self._delete_btn = delete_btn

    def enterEvent(self, event) -> None:
        self._delete_btn.show()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._delete_btn.hide()
        super().leaveEvent(event)
