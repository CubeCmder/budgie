"""
budgie/gui/dialogs/category_filter_dialog.py

The category filter window: every category as a tree (type, category, subcategory) with check boxes, counts,
a search box and quick selections. It holds no data of its own: it is given the tree and the selected leaf
keys, and hands back the keys the user chose.
"""
from __future__ import annotations

from collections.abc import Hashable
from typing import Optional

from PyQt5.QtCore import QPoint, Qt
from PyQt5.QtGui import QBrush, QColor, QFont
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from budgie.gui.app import BudgieApp
from budgie.gui.logic.category_filter import CategoryNode, selected_count
from budgie.gui.widgets.dialog_buttons import make_default
from budgie.gui.widgets.menus import ShadowLessQMenu


class CategoryFilterDialog(QDialog):
    """Tree of categories with tri-state check boxes; Apply returns the checked leaf keys.

    Parameters
    ----------
    roots : list[CategoryNode]
        The tree, from ``category_filter.build_tree``.
    selected : frozenset[Hashable]
        The leaf keys that are checked when the window opens.
    parent : QWidget, optional
        The window it belongs to.
    """

    def __init__(self, roots: list[CategoryNode], selected: frozenset[Hashable], parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._roots = roots
        self._leaves: list[tuple[QTreeWidgetItem, CategoryNode]] = []      # every leaf line, in tree order
        self._items: list[tuple[QTreeWidgetItem, CategoryNode]] = []       # every line
        app = BudgieApp.instance()
        p = app.palette
        self._p = p
        self.setWindowTitle("Filter by category")
        self.setModal(True)
        self.resize(480, 620)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 12)
        layout.setSpacing(8)

        self._search = QLineEdit()
        self._search.setPlaceholderText("Search categories…")
        self._search.setClearButtonEnabled(True)
        self._search.textChanged.connect(lambda _: self._apply_view())
        layout.addWidget(self._search)

        tools = QHBoxLayout()
        tools.setSpacing(4)
        for text, handler, tip in (
            ("Select all", lambda: self._set_visible(True), "Check every category shown"),
            ("Clear", lambda: self._set_visible(False), "Uncheck every category shown"),
            ("Invert", self._invert_visible, "Swap checked and unchecked among the categories shown"),
        ):
            button = QPushButton(text)
            button.setProperty("role", "ghost")
            button.setCursor(Qt.PointingHandCursor)
            button.setToolTip(tip)
            button.clicked.connect(lambda _checked=False, h=handler: h())
            tools.addWidget(button)
        tools.addStretch()
        for text, handler in (("Expand all", lambda: self._tree.expandAll()), ("Collapse all", lambda: self._tree.collapseAll())):
            button = QPushButton(text)
            button.setProperty("role", "ghost")
            button.setCursor(Qt.PointingHandCursor)
            button.clicked.connect(lambda _checked=False, h=handler: h())
            tools.addWidget(button)
        layout.addLayout(tools)

        self._hide_empty = QCheckBox("Hide categories with no transactions")
        self._hide_empty.toggled.connect(lambda _: self._apply_view())
        layout.addWidget(self._hide_empty)

        self._tree = QTreeWidget()
        self._tree.setColumnCount(2)
        self._tree.setHeaderHidden(True)
        self._tree.setUniformRowHeights(True)
        self._tree.setIndentation(18)
        self._tree.setSelectionMode(QAbstractItemView.NoSelection)
        self._tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self._tree.customContextMenuRequested.connect(self._context_menu)
        header = self._tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        layout.addWidget(self._tree, stretch=1)

        self._summary = QLabel()
        self._summary.setStyleSheet(f"color: {p.text_muted};")
        layout.addWidget(self._summary)

        footer = QHBoxLayout()
        footer.addStretch()
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        footer.addWidget(cancel)
        apply_button = QPushButton("Apply")
        apply_button.setProperty("role", "primary")
        apply_button.clicked.connect(self.accept)
        footer.addWidget(apply_button)
        make_default(apply_button, cancel)
        layout.addLayout(footer)

        self._build(selected)
        self._tree.itemChanged.connect(lambda *_: self._update_summary())
        self._tree.itemDoubleClicked.connect(lambda item, _col: self._toggle(item))
        self._update_summary()

    # ── Building ─────────────────────────────────────────────────────────────

    def _build(self, selected: frozenset[Hashable]) -> None:
        """Fill the tree, then set the check boxes (parents follow their children on their own)."""
        p = self._p
        bold = QFont(self.font())
        bold.setBold(True)

        def add(node: CategoryNode, parent: Optional[QTreeWidgetItem]) -> QTreeWidgetItem:
            item = QTreeWidgetItem(parent) if parent is not None else QTreeWidgetItem(self._tree)
            item.setText(0, node.label)
            item.setText(1, f"{node.count:,}")
            item.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
            flags = item.flags() | Qt.ItemIsUserCheckable
            if not node.is_leaf:
                flags |= Qt.ItemIsAutoTristate
            item.setFlags(flags)
            item.setForeground(1, QBrush(QColor(p.text_hint)))
            if node.kind == "type":
                item.setFont(0, bold)
            if node.kind == "uncat":
                item.setForeground(0, QBrush(QColor(p.amber)))
            if node.kind == "own":
                item.setForeground(0, QBrush(QColor(p.text_muted)))
            if node.count == 0:
                item.setForeground(0, QBrush(QColor(p.text_hint)))
            self._items.append((item, node))
            for child in node.children:
                add(child, item)
            if node.is_leaf:
                self._leaves.append((item, node))
            return item

        for root in self._roots:
            add(root, None)
        self._tree.blockSignals(True)
        for item, node in self._leaves:
            item.setCheckState(0, Qt.Checked if node.key in selected else Qt.Unchecked)
        self._tree.blockSignals(False)
        self._tree.expandAll()

    # ── Reading ──────────────────────────────────────────────────────────────

    def selected(self) -> frozenset[Hashable]:
        """The leaf keys that are checked (hidden lines count too)."""
        return frozenset(node.key for item, node in self._leaves if item.checkState(0) == Qt.Checked and node.key is not None)

    # ── Actions ──────────────────────────────────────────────────────────────

    def _visible_leaves(self) -> list[tuple[QTreeWidgetItem, CategoryNode]]:
        return [(item, node) for item, node in self._leaves if not self._is_hidden(item)]

    @staticmethod
    def _is_hidden(item: QTreeWidgetItem) -> bool:
        """Whether the line or any line above it is hidden."""
        current: Optional[QTreeWidgetItem] = item
        while current is not None:
            if current.isHidden():
                return True
            current = current.parent()
        return False

    def _set_visible(self, checked: bool) -> None:
        """Check or uncheck every line that is shown (a search or "hide empty" narrows what that means)."""
        self._tree.blockSignals(True)
        for item, _node in self._visible_leaves():
            item.setCheckState(0, Qt.Checked if checked else Qt.Unchecked)
        self._tree.blockSignals(False)
        self._update_summary()

    def _invert_visible(self) -> None:
        self._tree.blockSignals(True)
        for item, _node in self._visible_leaves():
            item.setCheckState(0, Qt.Unchecked if item.checkState(0) == Qt.Checked else Qt.Checked)
        self._tree.blockSignals(False)
        self._update_summary()

    def _toggle(self, item: QTreeWidgetItem) -> None:
        """Double click: flip the line (a container flips everything below it)."""
        item.setCheckState(0, Qt.Unchecked if item.checkState(0) == Qt.Checked else Qt.Checked)

    def _only(self, item: QTreeWidgetItem) -> None:
        """Check this line and what is below it, and nothing else."""
        below = set()

        def collect(current: QTreeWidgetItem) -> None:
            below.add(id(current))
            for index in range(current.childCount()):
                collect(current.child(index))
        collect(item)
        self._tree.blockSignals(True)
        for leaf, _node in self._leaves:
            leaf.setCheckState(0, Qt.Checked if id(leaf) in below else Qt.Unchecked)
        self._tree.blockSignals(False)
        self._update_summary()

    def _context_menu(self, position: QPoint) -> None:
        item = self._tree.itemAt(position)
        if item is None:
            return
        menu = ShadowLessQMenu(self)
        menu.addAction("Only this").triggered.connect(lambda: self._only(item))
        menu.addAction("Check this and below").triggered.connect(lambda: item.setCheckState(0, Qt.Checked))
        menu.addAction("Uncheck this and below").triggered.connect(lambda: item.setCheckState(0, Qt.Unchecked))
        menu.exec_(self._tree.viewport().mapToGlobal(position))

    def _apply_view(self) -> None:
        """Show only the lines that match the search and the "hide empty" box, with the lines above them."""
        text = self._search.text().strip().lower()
        hide_empty = self._hide_empty.isChecked()
        by_item = dict((id(item), node) for item, node in self._items)

        def visit(item: QTreeWidgetItem, ancestor_matches: bool) -> bool:
            node = by_item[id(item)]
            matches = ancestor_matches or (not text) or text in node.label.lower()
            if item.childCount() == 0:
                shown = matches and not (hide_empty and node.count == 0)
            else:
                children = [visit(item.child(i), matches) for i in range(item.childCount())]
                shown = any(children)
            item.setHidden(not shown)
            return shown

        for index in range(self._tree.topLevelItemCount()):
            visit(self._tree.topLevelItem(index), False)
        if text:
            self._tree.expandAll()
        self._update_summary()

    def _update_summary(self) -> None:
        chosen, total, transactions = selected_count(self._roots, self.selected())
        self._summary.setText(f"{chosen} of {total} categories selected · {transactions:,} transactions")
