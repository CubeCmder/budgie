"""
budgie/gui/widgets/category_picker.py

A tree of category definitions with a box on each line, for choosing which ones an export takes. The boxes keep the
choice sound (see ``logic/export_form.py`` ``after_check``): ticking a category ticks the ones above it, clearing one
clears the ones below it, and ticking one never ticks the ones below it.
"""
from __future__ import annotations

from typing import Optional

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import QAbstractItemView, QTreeWidget, QTreeWidgetItem, QWidget

from budgie.gui.logic.export_form import CategoryItem, after_check, parents_of
from budgie.ledger.ids import CategoryId

_ID_ROLE = Qt.UserRole


class CategoryPicker(QTreeWidget):
    """Category definitions as a tree of boxes. Every category is ticked until the person clears it, and a new one is
    ticked too. The choice is kept by category id across ``set_tree`` calls.

    Signals
    -------
    changed : pyqtSignal()
        The person ticked or cleared a box, or ``check_all`` / ``check_none`` was asked to say so.
    """

    changed = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setHeaderHidden(True)
        self.setSelectionMode(QAbstractItemView.NoSelection)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setUniformRowHeights(True)
        self._items: dict[CategoryId, QTreeWidgetItem] = {}
        self._parents: dict[CategoryId, Optional[CategoryId]] = {}
        self._unchecked: set[CategoryId] = set()
        self.itemChanged.connect(self._on_item_changed)

    def set_tree(self, roots: list[CategoryItem]) -> None:
        """Show these categories. What was cleared stays cleared.

        Parameters
        ----------
        roots : list[CategoryItem]
            The types with their categories and subcategories (see ``category_tree``).
        """
        self._parents = parents_of(roots)
        self._unchecked &= set(self._parents)
        self.blockSignals(True)
        self.clear()
        self._items = {}

        def add(item: CategoryItem, parent: Optional[QTreeWidgetItem]) -> None:
            line = QTreeWidgetItem(parent) if parent is not None else QTreeWidgetItem(self)
            line.setText(0, item.label)
            line.setData(0, _ID_ROLE, item.id)
            line.setFlags(line.flags() | Qt.ItemIsUserCheckable)
            line.setCheckState(0, Qt.Unchecked if item.id in self._unchecked else Qt.Checked)
            self._items[item.id] = line
            for child in item.children:
                add(child, line)

        for root in roots:
            add(root, None)
        self.expandAll()
        self.blockSignals(False)

    def checked_ids(self) -> frozenset[CategoryId]:
        """The categories whose box is ticked."""
        return frozenset(cid for cid, line in self._items.items() if line.checkState(0) == Qt.Checked)

    def all_ids(self) -> frozenset[CategoryId]:
        """Every category of the tree."""
        return frozenset(self._items)

    def check_all(self) -> None:
        """Tick every box."""
        self._apply(self.all_ids())

    def check_none(self) -> None:
        """Clear every box."""
        self._apply(frozenset())

    def _on_item_changed(self, line: QTreeWidgetItem, _column: int) -> None:
        """A box was clicked: put the other boxes right and say so."""
        category_id = line.data(0, _ID_ROLE)
        # the clicked box already shows its new state, so the checked set includes (or lacks) it
        self._apply(after_check(self.checked_ids(), category_id, line.checkState(0) == Qt.Checked, self._parents))

    def _apply(self, checked: frozenset[CategoryId]) -> None:
        """Set every box to match ``checked`` and say that the choice changed.

        Parameters
        ----------
        checked : frozenset[CategoryId]
            The categories to tick; the rest are cleared.
        """
        self.blockSignals(True)
        for cid, line in self._items.items():
            line.setCheckState(0, Qt.Checked if cid in checked else Qt.Unchecked)
        self.blockSignals(False)
        self._unchecked = set(self._items) - checked
        self.changed.emit()


__all__ = ["CategoryPicker"]
