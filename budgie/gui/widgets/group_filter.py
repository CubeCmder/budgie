"""
budgie/gui/widgets/group_filter.py

The groups of the filter panel: a box for each group and one for the transactions that are in no group. A transaction
shows when it is in at least one checked group (the union), so one that is in two checked groups counts once. Hovering
a row offers "only", which checks that row and unchecks the others.
"""
from __future__ import annotations

from functools import partial
from typing import Optional

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QToolButton, QVBoxLayout, QWidget

from budgie.gui.app import BudgieApp
from budgie.gui.logic.group_filter import GroupLine
from budgie.ledger.ids import GroupId

#: The key of the "No group" row, which is no group's id.
UNGROUPED = "ungrouped"


class _Row(QWidget):
    """A box, a colour dot, a count and an "only" link that shows while the mouse is over the row."""

    def __init__(self, label: str, color: Optional[str], count: int, tip: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        app = BudgieApp.instance()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.box = QCheckBox(label)
        layout.addWidget(self.box)
        if color:
            dot = QLabel("●")
            dot.setStyleSheet(f"color: {color}; font-size: {app.typo.size_xs - 1}pt;")
            layout.addWidget(dot)
        layout.addStretch()
        self.only = QToolButton()
        self.only.setText("only")
        self.only.setAutoRaise(True)
        self.only.setCursor(Qt.PointingHandCursor)
        self.only.setToolTip(tip)
        self.only.setStyleSheet(f"QToolButton {{ color: {app.palette.accent}; font-size: {app.typo.size_sm}pt; }}")
        self.only.setVisible(False)
        layout.addWidget(self.only)
        number = QLabel(str(count))
        number.setStyleSheet(f"color: {app.palette.text_hint}; font-size: {app.typo.size_sm}pt;")
        layout.addWidget(number)

    def enterEvent(self, event) -> None:
        self.only.setVisible(True)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self.only.setVisible(False)
        super().leaveEvent(event)


class GroupFilter(QWidget):
    """The groups with a box each, and a "No group" row.

    Every group is checked until the user unchecks it, and a new group is checked too. The choice is kept by group id
    across ``set_groups`` calls.

    Signals
    -------
    changed : pyqtSignal()
        The user checked or unchecked something, or asked for "only".
    """

    changed = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 2, 0, 2)
        self._layout.setSpacing(2)
        self._lines: list[GroupLine] = []
        self._unchecked: set[GroupId] = set()
        self._ungrouped_on = True
        self._boxes: dict[object, QCheckBox] = {}
        self._onlys: dict[object, QToolButton] = {}

    # ── Content ──────────────────────────────────────────────────────────────

    def set_groups(self, lines: list[GroupLine], ungrouped_count: int) -> None:
        """Show these groups. What was unchecked stays unchecked.

        Parameters
        ----------
        lines : list[GroupLine]
            The groups, in the order to show.
        ungrouped_count : int
            Transactions that are in no group, for the "No group" row.
        """
        while self._layout.count():
            item = self._layout.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        self._lines = lines
        self._unchecked &= {line.id for line in lines}
        self._boxes, self._onlys = {}, {}
        for line in lines:
            self._add_row(line.id, line.name, line.color, line.count, line.id not in self._unchecked, "Show only this group")
        self._add_row(UNGROUPED, "No group", None, ungrouped_count, self._ungrouped_on,
                      "Show only the transactions that are in no group")

    def _add_row(self, key: object, label: str, color: Optional[str], count: int, checked: bool, tip: str) -> None:
        row = _Row(label, color, count, tip)
        row.box.setChecked(checked)
        row.box.toggled.connect(partial(self._on_toggled, key))
        row.only.clicked.connect(partial(self._on_only, key))
        self._boxes[key] = row.box
        self._onlys[key] = row.only
        self._layout.addWidget(row)

    # ── What is checked ──────────────────────────────────────────────────────

    def selection(self) -> tuple[Optional[frozenset[GroupId]], bool]:
        """What the filter reports.

        Returns
        -------
        tuple[frozenset[GroupId] or None, bool]
            The checked groups (``None`` when every group is checked), and whether "No group" is checked.
        """
        if not self._unchecked:
            return None, self._ungrouped_on
        return frozenset(line.id for line in self._lines if line.id not in self._unchecked), self._ungrouped_on

    def all_ids(self) -> set[GroupId]:
        """Every group shown, checked or not."""
        return {line.id for line in self._lines}

    def all_checked(self) -> bool:
        """Whether every box is checked (the filter lets everything through)."""
        return not self._unchecked and self._ungrouped_on

    def apply(self, groups: Optional[frozenset[GroupId]], ungrouped: bool) -> None:
        """Check what a filter state says, without reporting a change.

        Parameters
        ----------
        groups : frozenset[GroupId] or None
            The groups to check; ``None`` checks every group.
        ungrouped : bool
            Whether to check "No group".
        """
        shown = {line.id for line in self._lines}
        self._unchecked = set() if groups is None else shown - set(groups)
        self._ungrouped_on = ungrouped
        self._sync_boxes()

    def check_all(self, emit: bool = True) -> None:
        """Check every box.

        Parameters
        ----------
        emit : bool
            Whether to emit ``changed`` (a reset of the whole panel emits once, after all its controls).
        """
        self.apply(None, True)
        if emit:
            self.changed.emit()

    def _sync_boxes(self) -> None:
        """Set each box from what is checked, without signals."""
        for key, box in self._boxes.items():
            box.blockSignals(True)
            box.setChecked(self._ungrouped_on if key == UNGROUPED else key not in self._unchecked)
            box.blockSignals(False)

    def _on_toggled(self, key: object, checked: bool) -> None:
        """The user (un)checked a row."""
        if key == UNGROUPED:
            self._ungrouped_on = checked
        else:
            (self._unchecked.discard if checked else self._unchecked.add)(key)
        self.changed.emit()

    def _on_only(self, key: object, _checked: bool = False) -> None:
        """The user asked for only this row: check it and uncheck all the others."""
        self._unchecked = {line.id for line in self._lines if line.id != key}
        self._ungrouped_on = key == UNGROUPED
        self._sync_boxes()
        self.changed.emit()


__all__ = ["GroupFilter", "UNGROUPED"]
