"""
budgie/gui/dialogs/category_picker.py

Search-plus-tree category picker popup.

Shows an "Uncategorized" row, then each category as a bold clickable header
(category-level assignment) with its indented subcategories beneath, each
carrying a muted transaction count. Footer: Clear / Cancel / Select.

Targets are category ids; the picker knows nothing else about the ledger.
"""
from __future__ import annotations

from typing import Optional

from PyQt5.QtWidgets import (
    QWidget,
    QFrame,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
)
from PyQt5.QtCore import Qt, QSize, QPoint, pyqtSignal
from PyQt5.QtGui import QIcon

from budgie.gui.app import BudgieApp
from budgie.analysis.entries import CategoryGroup
from budgie.gui.style import painted_icon
from budgie.ledger.ids import CategoryId


class _PickerRow(QPushButton):
    """
    Single clickable row in the picker tree.

    ``header=True`` renders the bold category-header variant with an
    "assign to category" hint that appears on hover.
    """

    def __init__(
        self,
        text: str,
        target: Optional[CategoryId],
        header: bool = False,
        count: Optional[int] = None,
        indent: int = 0,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.target = target   # the category id this row assigns; None for the Uncategorized row
        self._header = header
        self.setProperty("role", "popup-item")
        self.setCursor(Qt.PointingHandCursor)

        app = BudgieApp.instance()
        p = app.palette
        s = app.sizing

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12 + indent, 5, 10, 5)
        layout.setSpacing(s.spacing_sm)

        text_lbl = QLabel(text)
        if header:
            text_lbl.setStyleSheet("font-weight: 600;")
        layout.addWidget(text_lbl)

        if header:
            hint = QLabel("assign to category")
            hint.setStyleSheet(
                f"color: {p.text_hint}; font-size: {app.typo.size_xs}pt;"
                " font-style: italic;"
            )
            hint.hide()
            layout.addWidget(hint)
            self._hint = hint
        else:
            self._hint = None

        layout.addStretch()

        if count is not None:
            count_lbl = QLabel(str(count))
            count_lbl.setStyleSheet(
                f"color: {p.text_hint}; font-size: {app.typo.size_sm}pt;"
            )
            layout.addWidget(count_lbl)

        # Trailing checkmark, shown only while this row is the selection.
        check_lbl = QLabel()
        check_lbl.setPixmap(
            painted_icon("check", p.accent).pixmap(QSize(s.icon_sm, s.icon_sm))
        )
        check_lbl.hide()
        layout.addWidget(check_lbl)
        self._check = check_lbl

        for child in self.findChildren(QWidget):
            child.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def set_active(self, active: bool) -> None:
        """Toggle the blue selection tint and trailing checkmark."""
        self.setProperty("active", "true" if active else "false")
        self.style().unpolish(self)
        self.style().polish(self)
        self._check.setVisible(active)

    def enterEvent(self, event) -> None:
        if self._hint is not None:
            self._hint.show()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        if self._hint is not None:
            self._hint.hide()
        super().leaveEvent(event)


class CategoryPicker(QWidget):
    """
    Popup for assigning a categorization target at category or subcategory
    precision (or clearing it).

    Signals
    -------
    chosen : pyqtSignal(object)
        Emitted with the picked category id, or ``None`` when the user clears
        the category / picks the Uncategorized row.
    """

    chosen = pyqtSignal(object)

    _WIDTH = 300
    _TREE_MAX_H = 320

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowFlags(Qt.Popup | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground)

        app = BudgieApp.instance()
        p = app.palette
        s = app.sizing

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        # Keep the popup pinned to its content size — it must both grow and
        # shrink as the search filters the tree.
        outer.setSizeConstraint(QVBoxLayout.SetFixedSize)
        # Width is pinned on the card, not the popup: the SetFixedSize
        # constraint overwrites the top-level widget's own fixed size.
        card = QFrame()
        card.setProperty("role", "popup-card")
        card.setFixedWidth(self._WIDTH)
        outer.addWidget(card)
        self._card = card

        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(8, 8, 8, 8)
        card_layout.setSpacing(6)

        self._search = QLineEdit()
        self._search.setPlaceholderText("Search categories…")
        self._search.setClearButtonEnabled(True)
        self._search.textChanged.connect(self._rebuild)
        card_layout.addWidget(self._search)

        # Scrollable tree of rows
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setMaximumHeight(self._TREE_MAX_H)
        # Type-scoped so it doesn't cascade a `*` background over the rows.
        scroll.setStyleSheet("QScrollArea { background: transparent; }")
        tree = QWidget()
        tree_layout = QVBoxLayout(tree)
        tree_layout.setContentsMargins(0, 0, 0, 0)
        tree_layout.setSpacing(1)
        scroll.setWidget(tree)
        card_layout.addWidget(scroll)
        self._tree_layout = tree_layout
        self._scroll = scroll

        # Footer: Clear | … | Cancel, Select
        footer = QHBoxLayout()
        footer.setContentsMargins(4, 2, 4, 2)
        clear_btn = QPushButton("Clear")
        clear_btn.setProperty("role", "ghost")
        clear_btn.setCursor(Qt.PointingHandCursor)
        clear_btn.clicked.connect(self._on_clear)
        footer.addWidget(clear_btn)
        footer.addStretch()
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.hide)
        footer.addWidget(cancel_btn)
        select_btn = QPushButton("Select")
        select_btn.setProperty("role", "primary")
        select_btn.clicked.connect(self._on_select)
        footer.addWidget(select_btn)
        card_layout.addLayout(footer)
        self._select_btn = select_btn

        self._groups: list[CategoryGroup] = []
        self._counts: dict = {}
        self._current: Optional[CategoryId] = None
        self._selected: Optional[CategoryId] = None
        self._selected_is_clear = False
        self._rows: list[_PickerRow] = []

    # =========================================================================
    # Public API
    # =========================================================================

    def popup_at(
        self,
        global_pos: QPoint,
        groups: list[CategoryGroup],
        counts: dict,
        current: Optional[CategoryId] = None,
    ) -> None:
        """
        Open the picker at ``global_pos``.

        Parameters
        ----------
        global_pos : QPoint
            Top-left corner in global coordinates.
        groups : list[CategoryGroup]
            Categories with their subcategories, in display order.
        counts : dict
            Transaction counts keyed by ``("sub", id)`` / ``("cat", id)``.
        current : CategoryId, optional
            The category currently assigned, pre-highlighted in the tree.
        """
        self._groups = groups
        self._counts = counts
        self._current = current
        self._selected = current
        self._selected_is_clear = False
        self._search.clear()
        self._rebuild()
        self.move(global_pos)
        self.show()
        self._search.setFocus()

    # =========================================================================
    # Internals
    # =========================================================================

    def _rebuild(self) -> None:
        """Repopulate rows, applying the live search filter."""
        while self._tree_layout.count():
            item = self._tree_layout.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        self._rows = []

        p = BudgieApp.instance().palette
        needle = self._search.text().strip().lower()

        uncat = _PickerRow("Uncategorized", target=None)
        uncat.clicked.connect(lambda: self._select_row(uncat, clear=True))
        self._tree_layout.addWidget(uncat)
        self._rows.append(uncat)

        divider = QFrame()
        divider.setFrameShape(QFrame.HLine)
        divider.setStyleSheet(f"color: {p.border}; background: {p.border}; border: none;")
        divider.setFixedHeight(1)
        self._tree_layout.addWidget(divider)

        for cat in self._groups:
            subs = list(cat.subs)
            if needle:
                cat_match = needle in cat.name.lower()
                subs = [s for s in subs if needle in s[1].lower()] if not cat_match else subs
                if not cat_match and not subs:
                    continue

            header = _PickerRow(
                cat.name,
                target=cat.id,
                header=True,
                count=self._counts.get(("cat", cat.id)),
            )
            header.clicked.connect(lambda _, r=header: self._select_row(r))
            self._tree_layout.addWidget(header)
            self._rows.append(header)

            for sub_id, sub_name in subs:
                row = _PickerRow(
                    sub_name,
                    target=sub_id,
                    count=self._counts.get(("sub", sub_id), 0),
                    indent=16,
                )
                row.clicked.connect(lambda _, r=row: self._select_row(r))
                self._tree_layout.addWidget(row)
                self._rows.append(row)

        # Size the tree to its content, up to the cap — without this the
        # scroll area's own size hint collapses to a sliver. Summed from the
        # row hints directly: the layout's own sizeHint ignores just-added
        # rows while the popup is visible (they show on the next event-loop
        # pass), which would zero the height on every search keystroke.
        heights = [
            item.widget().sizeHint().height()
            for item in map(self._tree_layout.itemAt, range(self._tree_layout.count()))
            if item.widget() is not None
        ]
        content_h = sum(heights) + max(0, len(heights) - 1) * self._tree_layout.spacing()
        self._scroll.setFixedHeight(min(content_h + 4, self._TREE_MAX_H))
        # updateGeometry busts the card's cached QWidgetItemV2 size hint
        # (invalidating its layout alone leaves the stale hint in place);
        # activating then applies the SetFixedSize constraint immediately.
        self._card.updateGeometry()
        self.layout().activate()

        self._refresh_active()

    def _select_row(self, row: _PickerRow, clear: bool = False) -> None:
        self._selected = row.target
        self._selected_is_clear = clear
        self._refresh_active()

    def _refresh_active(self) -> None:
        for row in self._rows:
            is_active = (
                (self._selected_is_clear and row.target is None)
                or (row.target is not None and row.target == self._selected)
            )
            row.set_active(is_active)

    def _on_clear(self) -> None:
        self.hide()
        self.chosen.emit(None)

    def _on_select(self) -> None:
        if self._selected_is_clear:
            self._on_clear()
            return
        if self._selected is None:
            # Nothing picked yet — treat Select as a no-op cancel.
            self.hide()
            return
        self.hide()
        self.chosen.emit(self._selected)
