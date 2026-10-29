"""
budgie/gui/pages/categories_page.py

Categories master-detail view (§4 of the design spec).

Left: a hierarchy tree pane (search, type chips, sort, expand/collapse)
that doubles as the page's filter. Right: an in-place editor for the
selected node — breadcrumb, renamable title, stat strip, and the
match-rule editor with live sample matches. No modals in the iterative
loop: pick a node, adjust a rule, watch the samples refresh, move on.

Everything shown is read from the project's current ledger; every edit is a change
of the project (saved, undoable), after which the page redraws.
"""
from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Callable, Optional
from uuid import uuid4

from PyQt5.QtCore import QSize, Qt, pyqtSignal, pyqtSlot
from PyQt5.QtGui import QColor, QCursor, QIcon, QPainter, QPixmap
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from budgie.gui.app import BudgieApp
from budgie.gui.logic.category_ops import add_category, rule_matches, rule_tag, sibling_name_taken
from budgie.gui.widgets.menus import ShadowLessQMenu
from budgie.analysis.entries import CategoryGroup, CategoryView, Entry, build_entries
from budgie.gui.style import painted_icon
from budgie.ledger.ids import CategoryId
from budgie.interchange.category_sync import CategorySync, plan_sync
from budgie.interchange.formats.json_format import JsonCategoryFormat
from budgie.matching.matcher import describe, describe_rule, errors
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord, CategoryType
from budgie.ledger.records.rules import KeywordSpec, RegexSpec, RuleRecord
from budgie.ledger.state import LedgerState
from budgie.gui.widgets.dialog_buttons import make_default
from budgie.gui.widgets.lazy import ReloadingPage

_MONO = "Consolas"


def _type_color(cat_type: CategoryType) -> str:
    """Semantic dot color per type; Transfer stays neutral gray per spec."""
    p = BudgieApp.instance().palette
    return {
        CategoryType.Income:   p.income,
        CategoryType.Expense:  p.expense,
        CategoryType.Savings:  p.savings,
        CategoryType.Transfer: "#888780",
    }[cat_type]


_dot_cache: dict[tuple[str, int], QPixmap] = {}


def _dot_pixmap(color: str, px: int = 8) -> QPixmap:
    """Small filled circle used by type chips and tree headers."""
    key = (color, px)
    cached = _dot_cache.get(key)
    if cached is not None:
        return cached
    scale = 2
    pixmap = QPixmap(px * scale, px * scale)
    pixmap.setDevicePixelRatio(scale)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(color))
    painter.drawEllipse(0, 0, px, px)
    painter.end()
    _dot_cache[key] = pixmap
    return pixmap


# ── Tree row ───────────────────────────────────────────────────────────────────

class _TreeRow(QPushButton):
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
            name_lbl.setStyleSheet("font-style: italic; color: #633806;")
        else:
            name_lbl.setStyleSheet(f"color: {p.text_muted};")
        layout.addWidget(name_lbl)
        layout.addStretch()

        count_lbl = QLabel(str(count))
        count_color = "#633806" if kind == "uncat" else p.text_hint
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


# ── Pattern row ────────────────────────────────────────────────────────────────

class _PatternRow(QFrame):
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
        expr.setStyleSheet(f"font-family: {_MONO}; font-size: {app.typo.size_sm + 1}pt;")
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


# ── Import-categories dialog ───────────────────────────────────────────────────

class ImportCategoriesDialog(QDialog):
    """File picker with a live preview of what importing or updating from it would do.

    New categories (paths the project lacks) are always added. Categories that already exist can also be
    brought up to date: the file's rules they lack are added and a changed description is taken over. A second
    option removes the rules the file does not have. Renaming is not detected (a path is the identity of a
    category), and no category is ever deleted.
    """

    PREVIEW_LINES = 8

    def __init__(self, state: LedgerState, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._state = state
        self._sync: Optional[CategorySync] = None
        self.setWindowTitle("Import or Update Categories from JSON")
        self.setModal(True)
        self.setMinimumWidth(460)
        p = BudgieApp.instance().palette
        self._p = p

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 12)
        layout.setSpacing(10)

        form = QFormLayout()
        form.setSpacing(8)

        file_row = QHBoxLayout()
        self._path = QLineEdit()
        self._path.setPlaceholderText("categories.json…")
        self._path.editingFinished.connect(self._update_preview)
        file_row.addWidget(self._path, stretch=1)
        browse_btn = QPushButton("Browse…")
        browse_btn.clicked.connect(self._browse)
        file_row.addWidget(browse_btn)
        form.addRow("File", file_row)
        layout.addLayout(form)

        self._update_existing = QCheckBox("Update existing categories (add missing rules, new descriptions)")
        self._update_existing.setChecked(True)
        self._update_existing.toggled.connect(self._on_options_changed)
        layout.addWidget(self._update_existing)
        self._remove_missing = QCheckBox("Also remove rules that are not in the file")
        self._remove_missing.setToolTip("Rules you tuned or added in the app are removed too. Undo (Ctrl+Z) brings them back.")
        self._remove_missing.toggled.connect(self._on_options_changed)
        layout.addWidget(self._remove_missing)

        self._hint = QLabel("Choose a file to see what would change.")
        self._hint.setWordWrap(True)
        self._hint.setStyleSheet(f"color: {p.text_muted};")
        layout.addWidget(self._hint)
        self._details = QLabel()
        self._details.setWordWrap(True)
        self._details.setStyleSheet(f"color: {p.text_muted}; font-size: 11px;")
        self._details.hide()
        layout.addWidget(self._details)

        footer = QHBoxLayout()
        footer.addStretch()
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        footer.addWidget(cancel_btn)
        self._import_btn = QPushButton("Apply")
        self._import_btn.setProperty("role", "primary")
        self._import_btn.setEnabled(False)
        self._import_btn.clicked.connect(self.accept)
        footer.addWidget(self._import_btn)
        make_default(self._import_btn, cancel_btn)
        layout.addLayout(footer)

    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Choose categories file", "", "JSON (*.json);;All files (*)",
        )
        if path:
            self._path.setText(path)
            self._update_preview()

    def _on_options_changed(self) -> None:
        """Removal only makes sense while updating; then plan again with the new options."""
        self._remove_missing.setEnabled(self._update_existing.isChecked())
        self._update_preview()

    def _update_preview(self) -> None:
        """Read the file and say what applying it would do."""
        self._sync = None
        self._import_btn.setEnabled(False)
        self._details.hide()
        text = self._path.text().strip()
        if not text:
            return
        updating = self._update_existing.isChecked()
        try:
            sync = plan_sync(self._state, Path(text), update_existing=updating,
                             remove_missing=updating and self._remove_missing.isChecked(),
                             label="Update categories" if updating else "Import categories")
        except (OSError, ValueError) as exc:
            self._hint.setStyleSheet(f"color: {self._p.expense};")
            self._hint.setText(f"Cannot read the file: {exc}")
            return
        self._hint.setStyleSheet(f"color: {self._p.amber if sync.problems else self._p.text_muted};")
        self._hint.setText(sync.summary())
        lines = sync.details(self.PREVIEW_LINES)
        if lines:
            self._details.setText("\n".join(lines))
            self._details.show()
        self._sync = sync
        self._import_btn.setEnabled(not sync.is_empty)

    def accept(self) -> None:
        if self._sync is None:
            self._update_preview()
        if self._sync is None:
            QMessageBox.warning(self, "No file", "Choose a JSON file to import.")
            return
        super().accept()

    def sync(self) -> Optional[CategorySync]:
        """The plan for the chosen file and options, ``None`` when the file could not be read."""
        return self._sync


# ── New-category dialog ────────────────────────────────────────────────────────

class NewCategoryDialog(QDialog):
    """Minimal modal for adding a top-level category under a chosen type."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("New Category")
        self.setModal(True)
        self.setMinimumWidth(320)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 12)
        layout.setSpacing(10)

        form = QFormLayout()
        form.setSpacing(8)
        self._type = QComboBox()
        for ct in CategoryType:
            self._type.addItem(ct.value)
        self._name = QLineEdit()
        form.addRow("Type", self._type)
        form.addRow("Name", self._name)
        layout.addLayout(form)

        footer = QHBoxLayout()
        footer.addStretch()
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        footer.addWidget(cancel_btn)
        create_btn = QPushButton("Create")
        create_btn.setProperty("role", "primary")
        create_btn.clicked.connect(self.accept)
        footer.addWidget(create_btn)
        make_default(create_btn, cancel_btn)
        layout.addLayout(footer)

    def accept(self) -> None:
        if not self._name.text().strip():
            QMessageBox.warning(self, "Invalid name", "Name cannot be empty.")
            return
        super().accept()

    def values(self) -> tuple[CategoryType, str]:
        return CategoryType(self._type.currentText()), self._name.text().strip()


# ── Page ───────────────────────────────────────────────────────────────────────

class CategoriesPage(ReloadingPage):
    """
    Master-detail taxonomy editor.

    Signals
    -------
    showTransactions : pyqtSignal(object)
        Emitted with a Transactions-page category-filter key
        (``("cat", id)`` or ``"uncat"``) when a "View all matches" link is
        clicked; the main window switches pages and applies the filter.
    """

    showTransactions = pyqtSignal(object)

    TREE_WIDTH = 300
    SAMPLE_LIMIT = 5

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        app = BudgieApp.instance()
        p = app.palette
        s = app.sizing
        self._p = p

        self._state: Optional[LedgerState] = None
        self._view: Optional[CategoryView] = None
        self._rows: list[Entry] = []
        # ("cat" | "sub" | "uncat", category id or None)
        self._selection: Optional[tuple[str, Optional[CategoryId]]] = None
        self._sort_key = "name"
        self._default_expanded = True
        self._expanded: dict[CategoryId, bool] = {}
        # None, or the preselected kind for the inline add editor
        self._adding_pattern: Optional[str] = None
        self._adding_sub = False
        self._renaming = False

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ── Topbar ───────────────────────────────────────────────────────────
        topbar_frame = QFrame()
        topbar_frame.setObjectName("catTopbar")
        topbar_frame.setStyleSheet(
            f"#catTopbar {{ background: {p.surface};"
            f" border-bottom: 1px solid {p.border}; }}"
        )
        topbar = QHBoxLayout(topbar_frame)
        topbar.setContentsMargins(s.spacing_lg, 12, s.spacing_lg, 12)
        topbar.setSpacing(s.spacing_sm)

        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        title = QLabel("Categories")
        title.setProperty("role", "page-title")
        title_box.addWidget(title)
        self._subtitle = QLabel("No project open")
        self._subtitle.setProperty("role", "page-subtitle")
        title_box.addWidget(self._subtitle)
        topbar.addLayout(title_box)
        topbar.addStretch()

        import_btn = QPushButton("Import / update")
        import_btn.setCursor(Qt.PointingHandCursor)
        import_btn.setIcon(painted_icon("folder", p.text_muted))
        import_btn.setToolTip("Import categories from a JSON file, or bring existing ones up to date with it")
        import_btn.clicked.connect(self._import_json)
        topbar.addWidget(import_btn)

        new_btn = QPushButton("New category")
        new_btn.setCursor(Qt.PointingHandCursor)
        new_btn.setIcon(painted_icon("plus", p.text_muted))
        new_btn.clicked.connect(self._new_category)
        topbar.addWidget(new_btn)

        recat_btn = QPushButton("Re-categorize")
        recat_btn.setProperty("role", "primary")
        recat_btn.setCursor(Qt.PointingHandCursor)
        recat_btn.setIcon(app.icons.state_tinted('magic', '#FFFFFF', '#FFFFFF'))
        recat_btn.setToolTip("Preview and apply automatic categorization")
        recat_btn.clicked.connect(self._recategorize)
        topbar.addWidget(recat_btn)

        root.addWidget(topbar_frame)

        # ── Body: tree pane | detail pane ────────────────────────────────────
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        root.addLayout(body, stretch=1)

        body.addWidget(self._build_tree_pane())

        self._detail_scroll = QScrollArea()
        self._detail_scroll.setWidgetResizable(True)
        self._detail_scroll.setFrameShape(QFrame.NoFrame)
        self._detail_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._detail_scroll.setStyleSheet("QScrollArea { background: transparent; }")
        body.addWidget(self._detail_scroll, stretch=1)

        app.projects.projectChanged.connect(self._on_project_changed)
        app.projects.stateChanged.connect(self._request_reload)
        self._reload()

    # =========================================================================
    # Tree pane construction
    # =========================================================================

    def _build_tree_pane(self) -> QWidget:
        app = BudgieApp.instance()
        p = self._p
        s = app.sizing

        pane = QFrame()
        pane.setProperty("role", "filter-panel")
        pane.setFixedWidth(self.TREE_WIDTH)
        layout = QVBoxLayout(pane)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # Head: search, type chips, tools
        head = QWidget()
        head_layout = QVBoxLayout(head)
        head_layout.setContentsMargins(s.spacing_md, 11, s.spacing_md, 10)
        head_layout.setSpacing(8)

        self._search = QLineEdit()
        self._search.setPlaceholderText("Search categories…")
        self._search.setClearButtonEnabled(True)
        self._search.textChanged.connect(lambda _: self._rebuild_tree())
        head_layout.addWidget(self._search)

        chips_row = QHBoxLayout()
        chips_row.setSpacing(5)
        self._chips: dict[CategoryType, QPushButton] = {}
        for ct in CategoryType:
            chip = QPushButton(ct.value)
            chip.setProperty("role", "chip")
            chip.setCheckable(True)
            chip.setChecked(True)
            chip.setCursor(Qt.PointingHandCursor)
            chip.setIcon(_chip_icon(ct))
            chip.toggled.connect(lambda _checked: self._rebuild_tree())
            chips_row.addWidget(chip)
            self._chips[ct] = chip
        chips_row.addStretch()
        head_layout.addLayout(chips_row)

        tools_row = QHBoxLayout()
        self._sort_btn = QPushButton("Sort by count")
        self._sort_btn.setProperty("role", "ghost")
        self._sort_btn.setCursor(Qt.PointingHandCursor)
        self._sort_btn.setIcon(painted_icon("sort", p.text_muted, 12))
        self._sort_btn.clicked.connect(self._toggle_sort)
        tools_row.addWidget(self._sort_btn)
        tools_row.addStretch()
        self._expand_btn = QPushButton("Collapse all")
        self._expand_btn.setProperty("role", "ghost")
        self._expand_btn.setCursor(Qt.PointingHandCursor)
        self._expand_btn.setIcon(painted_icon("rows", p.text_muted, 12))
        self._expand_btn.clicked.connect(self._toggle_expand_all)
        tools_row.addWidget(self._expand_btn)
        head_layout.addLayout(tools_row)
        layout.addWidget(head)

        divider = QFrame()
        divider.setFixedHeight(1)
        divider.setStyleSheet(f"background: {p.border}; border: none;")
        layout.addWidget(divider)

        # Scrollable tree body
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea { background: transparent; }")
        tree_widget = QWidget()
        tree_widget.setObjectName('tree_widget')
        scroll.setStyleSheet("QScrollArea {background: transparent;}"
                             "#tree_widget {background: transparent;}")
        self._tree_layout = QVBoxLayout(tree_widget)
        self._tree_layout.setContentsMargins(0, 6, 0, 6)
        self._tree_layout.setSpacing(0)
        scroll.setWidget(tree_widget)
        layout.addWidget(scroll, stretch=1)
        return pane

    # =========================================================================
    # Data helpers
    # =========================================================================

    @pyqtSlot(object)
    def _on_project_changed(self, session) -> None:
        self._selection = None
        self._expanded.clear()
        self._reset_transients()
        self._request_reload()

    def _reset_transients(self) -> None:
        self._adding_pattern = None
        self._adding_sub = False
        self._renaming = False

    @pyqtSlot()
    def _reload(self) -> None:
        """Take the project's current ledger, drop a selection that no longer exists, and redraw."""
        self._state = BudgieApp.instance().projects.state
        if self._state is None:
            self._view, self._rows = None, []
        else:
            self._view = CategoryView(self._state)
            self._rows = build_entries(self._state)
            if (self._selection is not None and self._selection[0] != "uncat"
                    and self._selection[1] not in self._state.categories):
                self._selection = None
        self._reset_transients()
        self._refresh()

    def _assigned_counts(self) -> tuple[dict[CategoryId, int], dict[CategoryType, int], int]:
        """Direct assigned count per category id, rollup per type, uncategorized."""
        by_node: dict[CategoryId, int] = {}
        by_type: dict[CategoryType, int] = {ct: 0 for ct in CategoryType}
        uncat = 0
        for row in self._rows:
            if row.target is None:
                uncat += 1
                continue
            by_node[row.target.id] = by_node.get(row.target.id, 0) + 1
            if row.cat_type is not None:
                by_type[row.cat_type] += 1
        return by_node, by_type, uncat

    @staticmethod
    def _cat_rollup(group: CategoryGroup, by_node: dict[CategoryId, int]) -> int:
        return by_node.get(group.id, 0) + sum(by_node.get(sub_id, 0) for sub_id, _ in group.subs)

    def _rules_of(self, category_id: CategoryId) -> list[RuleRecord]:
        """The rules that target a category, in a stable order (by kind, then text)."""
        rules = [self._state.rules[i] for i in self._state.index.rules_for_category(category_id)]
        return sorted(rules, key=lambda r: (type(r.spec).__name__, describe_rule(r)))

    # =========================================================================
    # Refresh
    # =========================================================================

    def _refresh(self) -> None:
        if self._state is None:
            self._subtitle.setText("No project open")
        else:
            n_cats = sum(1 for c in self._state.categories.values() if c.level == CategoryLevel.Two)
            n_subs = sum(1 for c in self._state.categories.values() if c.level == CategoryLevel.Three)
            self._subtitle.setText(
                f"{len(CategoryType)} types · {n_cats} categories"
                f" · {n_subs} subcategories"
            )
        self._rebuild_tree()
        self._rebuild_detail()

    def _edit(self, change: Callable[[LedgerState], LedgerState], label: str) -> bool:
        """Apply a change to the project (saved, undoable); every page redraws.

        Returns
        -------
        bool
            ``False`` when the ledger refused the change (it is reported to the user).
        """
        try:
            BudgieApp.instance().projects.apply(change, label)
        except Exception as exc:
            QMessageBox.warning(self, "Cannot apply change", str(exc))
            return False
        return True

    # =========================================================================
    # Tree build
    # =========================================================================

    def _is_expanded(self, category_id: CategoryId) -> bool:
        return self._expanded.get(category_id, self._default_expanded)

    def _rebuild_tree(self) -> None:
        while self._tree_layout.count():
            item = self._tree_layout.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()

        if self._state is None:
            self._tree_layout.addStretch()
            return

        app = BudgieApp.instance()
        p = self._p
        by_node, by_type, uncat_count = self._assigned_counts()
        needle = self._search.text().strip().lower()
        groups = self._view.groups()

        for cat_type in CategoryType:
            if not self._chips[cat_type].isChecked():
                continue
            visible: list[tuple[CategoryGroup, list[tuple[CategoryId, str]]]] = []
            for group in (g for g in groups if g.cat_type == cat_type):
                subs = list(group.subs)
                if needle and needle not in group.name.lower():
                    subs = [s for s in subs if needle in s[1].lower()]
                    if not subs:
                        continue
                visible.append((group, subs))
            if not visible:
                continue

            if self._sort_key == "count":
                visible.sort(key=lambda gs: self._cat_rollup(gs[0], by_node), reverse=True)
            else:
                visible.sort(key=lambda gs: gs[0].name.lower())

            # Type header: dot, tracked name, subtree count
            head = QWidget()
            head_layout = QHBoxLayout(head)
            head_layout.setContentsMargins(14, 8, 14, 4)
            head_layout.setSpacing(6)
            dot = QLabel()
            dot.setPixmap(_dot_pixmap(_type_color(cat_type), 6))
            head_layout.addWidget(dot)
            name = QLabel(cat_type.value.upper())
            name.setStyleSheet(
                f"color: {p.text_hint}; font-size: {app.typo.size_xs}pt;"
                " font-weight: 600; letter-spacing: 1.0px;"
            )
            head_layout.addWidget(name)
            head_layout.addStretch()
            count = QLabel(f"{by_type[cat_type]} txn")
            count.setStyleSheet(
                f"color: {p.text_hint}; font-size: {app.typo.size_sm}pt;"
            )
            head_layout.addWidget(count)
            self._tree_layout.addWidget(head)

            for group, subs in visible:
                expanded = self._is_expanded(group.id) or bool(needle)
                row = _TreeRow(
                    "cat", group.name, self._cat_rollup(group, by_node),
                    expandable=True, expanded=expanded,
                )
                row.set_selected(self._is_selected("cat", group.id))
                row.clicked.connect(lambda _, g=group: self._select(("cat", g.id)))
                row.toggled_expand.connect(lambda g=group: self._toggle_expanded(g.id))
                self._tree_layout.addWidget(row)

                if not expanded:
                    continue
                sorted_subs = sorted(
                    subs,
                    key=(lambda s: -by_node.get(s[0], 0)) if self._sort_key == "count"
                    else (lambda s: s[1].lower()),
                )
                for sub_id, sub_name in sorted_subs:
                    sub_row = _TreeRow("sub", sub_name, by_node.get(sub_id, 0), indent=26)
                    sub_row.set_selected(self._is_selected("sub", sub_id))
                    sub_row.clicked.connect(lambda _, sid=sub_id: self._select(("sub", sid)))
                    self._tree_layout.addWidget(sub_row)

        # Uncategorized bucket pinned at the bottom, italic amber
        if not needle or needle in "uncategorized":
            uncat_row = _TreeRow("uncat", "Uncategorized", uncat_count)
            uncat_row.set_selected(self._selection is not None
                                   and self._selection[0] == "uncat")
            uncat_row.clicked.connect(lambda: self._select(("uncat", None)))
            self._tree_layout.addSpacing(8)
            self._tree_layout.addWidget(uncat_row)
        self._tree_layout.addStretch()

    def _is_selected(self, kind: str, category_id: CategoryId) -> bool:
        return (self._selection is not None
                and self._selection[0] == kind
                and self._selection[1] == category_id)

    def _select(self, selection: tuple[str, Optional[CategoryId]]) -> None:
        self._selection = selection
        self._reset_transients()
        self._rebuild_tree()
        self._rebuild_detail()

    def _toggle_expanded(self, category_id: CategoryId) -> None:
        self._expanded[category_id] = not self._is_expanded(category_id)
        self._rebuild_tree()

    def _toggle_sort(self) -> None:
        self._sort_key = "count" if self._sort_key == "name" else "name"
        self._sort_btn.setText(
            "Sort by name" if self._sort_key == "count" else "Sort by count"
        )
        self._rebuild_tree()

    def _toggle_expand_all(self) -> None:
        self._default_expanded = not self._default_expanded
        self._expanded.clear()
        self._expand_btn.setText(
            "Collapse all" if self._default_expanded else "Expand all"
        )
        self._rebuild_tree()

    # =========================================================================
    # Detail pane
    # =========================================================================

    def _rebuild_detail(self) -> None:
        app = BudgieApp.instance()
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(0)

        if self._state is None or self._selection is None:
            hint = QLabel(
                "No project open" if self._state is None
                else "Select a node in the tree to inspect and edit it"
            )
            hint.setAlignment(Qt.AlignCenter)
            hint.setStyleSheet(
                f"color: {self._p.text_hint}; font-size: {app.typo.size_lg}pt;"
            )
            layout.addSpacing(80)
            layout.addWidget(hint)
            layout.addStretch()
        else:
            kind, node_id = self._selection
            if kind == "sub":
                self._detail_subcategory(layout, self._state.categories[node_id])
            elif kind == "cat":
                self._detail_category(layout, self._state.categories[node_id])
            elif kind == "uncat":
                self._detail_uncategorized(layout)
            layout.addStretch()

        self._detail_scroll.setWidget(panel)

    # ── Shared detail fragments ──────────────────────────────────────────────

    def _muted(self, text: str, size: int | None = None) -> QLabel:
        app = BudgieApp.instance()
        lbl = QLabel(text)
        lbl.setStyleSheet(
            f"color: {self._p.text_muted};"
            f" font-size: {size or app.typo.size_sm}pt;"
        )
        return lbl

    def _crumb(self, layout: QVBoxLayout, segments: list[str]) -> None:
        app = BudgieApp.instance()
        p = self._p
        row = QHBoxLayout()
        row.setSpacing(5)
        for i, segment in enumerate(segments):
            lbl = QLabel(segment)
            color = p.text_primary if i == len(segments) - 1 else p.text_muted
            lbl.setStyleSheet(f"color: {color}; font-size: {app.typo.size_sm + 1}pt;")
            row.addWidget(lbl)
            if i < len(segments) - 1:
                sep = QLabel("›")
                sep.setStyleSheet(f"color: {p.text_hint};")
                row.addWidget(sep)
        row.addStretch()
        layout.addLayout(row)
        layout.addSpacing(6)

    def _icon_action(self, kind: str, tooltip: str, callback: Callable,
                     danger: bool = False) -> QToolButton:
        p = self._p
        btn = QToolButton()
        btn.setProperty("role", "tool")
        if danger:
            btn.setProperty("danger", "true")
        color = p.expense if danger else p.text_muted
        btn.setIcon(painted_icon(kind, color, 14))
        btn.setIconSize(QSize(14, 14))
        btn.setFixedSize(28, 28)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setToolTip(tooltip)
        btn.clicked.connect(callback)
        return btn

    def _title_row(self, layout: QVBoxLayout, name: str,
                   actions: list[QToolButton], color: str | None = None,
                   on_rename: Optional[Callable[[str], None]] = None) -> None:
        """Big node title; swaps to an inline QLineEdit while renaming."""
        app = BudgieApp.instance()
        row = QHBoxLayout()
        row.setSpacing(10)
        if self._renaming and on_rename is not None:
            edit = QLineEdit(name)
            edit.setStyleSheet(f"font-size: {app.typo.size_h1}pt; font-weight: 600;")
            edit.setMaximumWidth(320)

            def _commit() -> None:
                # returnPressed also triggers editingFinished — commit once.
                if not self._renaming:
                    return
                self._renaming = False
                new_name = edit.text().strip()
                if new_name and new_name != name:
                    on_rename(new_name)
                else:
                    self._rebuild_detail()
            edit.editingFinished.connect(_commit)
            row.addWidget(edit)
            edit.setFocus()
            edit.selectAll()
        else:
            title = QLabel(name)
            title.setStyleSheet(
                f"font-size: {app.typo.size_h1 + 4}pt; font-weight: 600;"
                + (f" color: {color};" if color else "")
            )
            row.addWidget(title)
        row.addStretch()
        for btn in actions:
            row.addWidget(btn)
        layout.addLayout(row)
        layout.addSpacing(14)

    def _stat_strip(self, layout: QVBoxLayout,
                    stats: list[tuple[str, str, str | None]]) -> None:
        """Three compact stat cards: (label, value, value color)."""
        app = BudgieApp.instance()
        grid = QGridLayout()
        grid.setSpacing(8)
        for col, (label, value, color) in enumerate(stats):
            card = QFrame()
            card.setProperty("role", "row-card")
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(12, 10, 12, 10)
            card_layout.setSpacing(2)
            card_layout.addWidget(self._muted(label))
            value_lbl = QLabel(value)
            value_lbl.setStyleSheet(
                f"font-size: {app.typo.size_h2 + 2}pt; font-weight: 600;"
                + (f" color: {color};" if color else "")
            )
            card_layout.addWidget(value_lbl)
            grid.addWidget(card, 0, col)
        layout.addLayout(grid)
        layout.addSpacing(20)

    def _section_head(self, layout: QVBoxLayout, title: str, hint: str = "") -> None:
        app = BudgieApp.instance()
        p = self._p
        row = QHBoxLayout()
        lbl = QLabel(title.upper())
        lbl.setStyleSheet(
            f"color: {p.text_muted}; font-size: {app.typo.size_xs + 1}pt;"
            " font-weight: 600; letter-spacing: 0.8px;"
        )
        row.addWidget(lbl)
        row.addStretch()
        if hint:
            hint_lbl = QLabel(hint)
            hint_lbl.setStyleSheet(
                f"color: {p.text_hint}; font-size: {app.typo.size_sm}pt;"
            )
            row.addWidget(hint_lbl)
        layout.addLayout(row)
        layout.addSpacing(8)

    def _sample_section(self, layout: QVBoxLayout, matched: list, view_all_key) -> None:
        """Compact recent-matches list with a cross-page "view all" link."""
        app = BudgieApp.instance()
        p = self._p
        self._section_head(layout, "Sample matches", "most recent")
        for txn in matched[: self.SAMPLE_LIMIT]:
            row = QFrame()
            row.setProperty("role", "row-card")
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(10, 6, 10, 6)
            row_layout.setSpacing(10)
            date = QLabel(txn.date.strftime("%b %d"))
            date.setStyleSheet(
                f"color: {p.text_hint}; font-size: {app.typo.size_sm}pt;"
            )
            date.setFixedWidth(52)
            row_layout.addWidget(date)
            desc = QLabel(txn.description)
            desc.setStyleSheet(
                f"color: {p.text_muted}; font-family: {_MONO};"
                f" font-size: {app.typo.size_sm + 1}pt;"
            )
            row_layout.addWidget(desc, stretch=1)
            sign = "-" if txn.amount < 0 else "+"
            amount = QLabel(f"{sign}${abs(txn.amount):,.2f}")
            amount.setStyleSheet(
                f"color: {p.signed_amount_color(float(txn.amount))}; font-weight: 600;"
            )
            row_layout.addWidget(amount)
            layout.addWidget(row)
            layout.addSpacing(4)
        if not matched:
            layout.addWidget(self._muted("Nothing matches the current patterns."))

        if matched and view_all_key is not None:
            link = QPushButton(f"View all {len(matched)} matches →")
            link.setProperty("role", "ghost")
            link.setCursor(Qt.PointingHandCursor)
            link.clicked.connect(lambda: self.showTransactions.emit(view_all_key))
            layout.addWidget(link, alignment=Qt.AlignHCenter)

    @staticmethod
    def _money(amount: Decimal | float) -> str:
        sign = "−" if amount < 0 else ""
        return f"{sign}${abs(float(amount)):,.2f}"

    @staticmethod
    def _total_and_average(amounts: list[Decimal]) -> tuple[Decimal, Decimal]:
        total = sum(amounts, Decimal(0))
        return total, (total / len(amounts) if amounts else Decimal(0))

    # ── Rules ────────────────────────────────────────────────────────────────

    def _rules_section(self, layout: QVBoxLayout, category: CategoryRecord) -> list:
        """The rule editor of a category: one row per rule, an add row, live hit counts.

        Returns
        -------
        list[TransactionRecord]
            The transactions the rules match, newest first.
        """
        rules = self._rules_of(category.id)
        result = rule_matches(self._state, rules)
        matched = [self._state.transactions[i] for i in result.transactions]

        n_rules = len(rules)
        self._section_head(
            layout, "Match rules",
            f"{n_rules} rules · {len(matched)} matched" if n_rules else "",
        )
        for rule, hits in zip(rules, result.hits):
            label, tag_role = rule_tag(rule.spec)
            row = _PatternRow(label, tag_role, describe_rule(rule), hits)
            row.deleteRequested.connect(lambda r=rule: self._remove_rule(r))
            layout.addWidget(row)
            layout.addSpacing(6)

        if self._adding_pattern:
            layout.addWidget(self._build_add_pattern_editor(category))
        else:
            add_btn = QPushButton("  Add rule")
            add_btn.setProperty("role", "add-dashed")
            add_btn.setCursor(Qt.PointingHandCursor)
            add_btn.setIcon(painted_icon("plus", self._p.text_hint, 13))
            add_btn.clicked.connect(lambda _, c=category: self._show_add_rule_menu(c))
            layout.addWidget(add_btn)
        layout.addSpacing(20)
        return matched

    # ── Subcategory detail ───────────────────────────────────────────────────

    def _detail_subcategory(self, layout: QVBoxLayout, sub: CategoryRecord) -> None:
        parent_cat = self._state.categories.get(sub.parent_id)
        cat_type = self._view.type_of(sub.id)
        type_name = cat_type.value if cat_type else "?"
        self._crumb(layout, [type_name, parent_cat.name if parent_cat else "?", sub.name])

        actions = [
            self._icon_action("pencil", "Rename", self._start_rename),
            self._icon_action("arrow_right", "Move to another category",
                              lambda: self._move_subcategory(sub)),
            self._icon_action("close", "Delete",
                              lambda: self._delete_category_record(sub), danger=True),
        ]
        self._title_row(layout, sub.name, actions,
                        on_rename=lambda name, sb=sub: self._rename(sb, name))

        rules = self._rules_of(sub.id)
        result = rule_matches(self._state, rules)
        matched = [self._state.transactions[i] for i in result.transactions]
        total, avg = self._total_and_average([t.amount for t in matched])
        type_color = _type_color(cat_type) if cat_type else None
        self._stat_strip(layout, [
            ("Transactions matched", str(len(matched)), None),
            ("Total", self._money(total), type_color),
            ("Avg per txn", self._money(avg), None),
        ])

        self._rules_section(layout, sub)
        key = ("cat", parent_cat.id) if parent_cat else None
        self._sample_section(layout, matched, key)

    def _show_add_rule_menu(self, category: CategoryRecord) -> None:
        """Menu of every supported rule kind for the dashed add row."""
        menu = ShadowLessQMenu(self)
        menu.addAction("Keyword…").triggered.connect(
            lambda: self._start_add_pattern("keyword"))
        menu.addAction("Regex pattern…").triggered.connect(
            lambda: self._start_add_pattern("regex"))
        menu.addSeparator()
        menu.addAction("Composite rule (and / or / not)…").triggered.connect(
            lambda _, c=category: self._add_composite_rule(c))
        menu.exec_(QCursor.pos())

    def _add_composite_rule(self, category: CategoryRecord) -> None:
        """Open the form dialog for a composite rule and attach the result."""
        # Imported here to keep page start-up light.
        from budgie.gui.dialogs.rule_editor import RuleEditorDialog
        dialog = RuleEditorDialog(parent=self.window())
        if dialog.exec_() != QDialog.Accepted:
            return
        built = dialog.built_rule()
        if built is not None:
            rule = built.to_record(uuid4(), category.id)
            self._edit(lambda s: s.with_rules([rule]), f"Add rule {describe_rule(rule)} to {category.name}")

    def _build_add_pattern_editor(self, category: CategoryRecord) -> QWidget:
        """Inline editor for the quick text kinds: kind combo + expression."""
        row = QFrame()
        row.setProperty("role", "row-card")
        layout = QHBoxLayout(row)
        layout.setContentsMargins(8, 5, 8, 5)
        layout.setSpacing(8)

        kind = QComboBox()
        kind.addItems(["keyword", "regex"])
        if self._adding_pattern in ("keyword", "regex"):
            kind.setCurrentText(self._adding_pattern)
        layout.addWidget(kind)
        expr = QLineEdit()
        expr.setPlaceholderText("Expression…")
        expr.setStyleSheet(f"font-family: {_MONO};")
        layout.addWidget(expr, stretch=1)

        def _commit() -> None:
            text = expr.text().strip()
            if not text:
                return
            spec = RegexSpec(text) if kind.currentText() == "regex" else KeywordSpec(text)
            problems = errors(spec)
            if problems:
                QMessageBox.warning(self, "Invalid rule", problems[0])
                return
            rule = RuleRecord(uuid4(), category.id, spec)
            self._edit(lambda s: s.with_rules([rule]), f"Add rule {describe(spec)} to {category.name}")

        def _cancel() -> None:
            self._adding_pattern = None
            self._rebuild_detail()

        expr.returnPressed.connect(_commit)
        ok_btn = self._icon_action("check", "Add", _commit)
        cancel_btn = self._icon_action("close", "Cancel", _cancel)
        layout.addWidget(ok_btn)
        layout.addWidget(cancel_btn)
        expr.setFocus()
        return row

    # ── Category detail ──────────────────────────────────────────────────────

    def _detail_category(self, layout: QVBoxLayout, category: CategoryRecord) -> None:
        cat_type = self._view.type_of(category.id)
        self._crumb(layout, [cat_type.value if cat_type else "?", category.name])

        actions = [
            self._icon_action("pencil", "Rename", self._start_rename),
            self._icon_action("close", "Delete",
                              lambda: self._delete_category_record(category), danger=True),
        ]
        self._title_row(layout, category.name, actions,
                        on_rename=lambda name, c=category: self._rename(c, name))

        by_node, _, _ = self._assigned_counts()
        group = next(g for g in self._view.groups() if g.id == category.id)
        nodes = {category.id} | {sub_id for sub_id, _ in group.subs}
        assigned = [r.txn for r in self._rows if r.target is not None and r.target.id in nodes]
        total, avg = self._total_and_average([t.amount for t in assigned])
        self._stat_strip(layout, [
            ("Transactions", str(len(assigned)), None),
            ("Total", self._money(total), _type_color(cat_type) if cat_type else None),
            ("Avg per txn", self._money(avg), None),
        ])

        self._rules_section(layout, category)

        self._section_head(layout, "Subcategories", f"{len(group.subs)} total")
        for sub_id, sub_name in group.subs:
            row = QFrame()
            row.setProperty("role", "row-card")
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(10, 7, 10, 7)
            row_layout.setSpacing(8)
            name = QLabel(sub_name)
            row_layout.addWidget(name)
            n_rules = len(self._state.index.rules_for_category(sub_id))
            if n_rules:
                row_layout.addWidget(self._muted(f"{n_rules} rule{'s' if n_rules != 1 else ''}"))
            row_layout.addStretch()
            row_layout.addWidget(self._muted(str(by_node.get(sub_id, 0))))
            open_btn = self._icon_action(
                "arrow_right", "Open", lambda _=None, sid=sub_id: self._select(("sub", sid)))
            row_layout.addWidget(open_btn)
            layout.addWidget(row)
            layout.addSpacing(6)

        if self._adding_sub:
            layout.addWidget(self._build_add_sub_editor(category))
        else:
            add_btn = QPushButton("  Add subcategory")
            add_btn.setProperty("role", "add-dashed")
            add_btn.setCursor(Qt.PointingHandCursor)
            add_btn.setIcon(painted_icon("plus", self._p.text_hint, 13))
            add_btn.clicked.connect(self._start_add_sub)
            layout.addWidget(add_btn)

    def _build_add_sub_editor(self, category: CategoryRecord) -> QWidget:
        row = QFrame()
        row.setProperty("role", "row-card")
        layout = QHBoxLayout(row)
        layout.setContentsMargins(8, 5, 8, 5)
        layout.setSpacing(8)
        name = QLineEdit()
        name.setPlaceholderText("Subcategory name…")
        layout.addWidget(name, stretch=1)

        def _commit() -> None:
            text = name.text().strip()
            if not text:
                return
            if sibling_name_taken(self._state, category.id, text):
                QMessageBox.warning(self, "Cannot create subcategory",
                                    f"“{category.name}” already has a subcategory named “{text}”.")
                return
            sub = CategoryRecord(uuid4(), text, CategoryLevel.Three, category.id)
            self._selection = ("sub", sub.id)   # jump straight into pattern editing
            self._edit(lambda s: s.with_categories([sub]), f"Add subcategory {text}")

        def _cancel() -> None:
            self._adding_sub = False
            self._rebuild_detail()

        name.returnPressed.connect(_commit)
        layout.addWidget(self._icon_action("check", "Create", _commit))
        layout.addWidget(self._icon_action("close", "Cancel", _cancel))
        name.setFocus()
        return row

    # ── Uncategorized detail ─────────────────────────────────────────────────

    def _detail_uncategorized(self, layout: QVBoxLayout) -> None:
        self._crumb(layout, ["Uncategorized"])
        self._title_row(layout, "Uncategorized", [], color=self._p.amber)

        unmatched = sorted((r.txn for r in self._rows if not r.is_categorized),
                           key=lambda t: t.date, reverse=True)
        total, avg = self._total_and_average([t.amount for t in unmatched])
        self._stat_strip(layout, [
            ("Transactions", str(len(unmatched)), self._p.amber),
            ("Total", self._money(total), None),
            ("Avg per txn", self._money(avg), None),
        ])

        self._sample_section(layout, unmatched, "uncat")

    # =========================================================================
    # Mutations
    # =========================================================================

    def _start_rename(self) -> None:
        self._renaming = True
        self._rebuild_detail()

    def _start_add_pattern(self, kind: str = "keyword") -> None:
        self._adding_pattern = kind
        self._rebuild_detail()

    def _start_add_sub(self) -> None:
        self._adding_sub = True
        self._rebuild_detail()

    def _rename(self, category: CategoryRecord, name: str) -> None:
        if sibling_name_taken(self._state, category.parent_id, name, keep=category.id):
            QMessageBox.warning(self, "Cannot rename", f"A category named “{name}” already exists here.")
            self._rebuild_detail()
            return
        renamed = replace(category, name=name)
        self._edit(lambda s: s.with_categories([renamed]), f"Rename {category.name} to {name}")

    def _remove_rule(self, rule: RuleRecord) -> None:
        # The categorizations the rule made keep their category and lose only the link to the rule.
        self._edit(lambda s: s.without_rules([rule.id]), f"Remove rule {describe_rule(rule)}")

    def _move_subcategory(self, sub: CategoryRecord) -> None:
        """Reparent via a light menu of every other category, grouped label."""
        menu = ShadowLessQMenu(self)
        for group in self._view.groups():
            if group.id == sub.parent_id:
                continue
            type_name = group.cat_type.value if group.cat_type else "?"
            action = menu.addAction(f"{type_name} › {group.name}")
            action.setData(group.id)
        chosen = menu.exec_(QCursor.pos())
        if chosen is None:
            return
        target = self._state.categories[chosen.data()]
        if sibling_name_taken(self._state, target.id, sub.name):
            QMessageBox.warning(
                self, "Cannot move",
                f"“{target.name}” already has a subcategory named “{sub.name}”.",
            )
            return
        # The record keeps its id, so its transactions and rules follow it.
        moved = replace(sub, parent_id=target.id)
        self._edit(lambda s: s.with_categories([moved]), f"Move {sub.name} to {target.name}")

    def _delete_category_record(self, category: CategoryRecord) -> None:
        """Delete a category (with its subcategories); what depended on it is cleared or kept."""
        is_sub = category.level == CategoryLevel.Three
        noun = "subcategory" if is_sub else "category"
        subtree = {category.id} | {c.id for c in self._state.categories.values()
                                   if c.parent_id == category.id}
        n_subs = len(subtree) - 1
        affected = sum(1 for r in self._rows if r.target is not None and r.target.id in subtree)
        n_rules = sum(len(self._state.index.rules_for_category(i)) for i in subtree)

        message = f"Delete {noun} “{category.name}”?"
        details = []
        if n_subs:
            details.append(f"{n_subs} subcategorie(s)")
        if affected:
            details.append(f"the category of {affected} transaction(s), which become uncategorized")
        if details:
            message += "\n\nThis removes " + " and ".join(details) + "."
        if n_rules:
            message += (f"\n\n{n_rules} rule(s) stay in the project, detached: they do nothing"
                        " until they are pointed at another category.")
        confirm = QMessageBox.question(
            self, f"Delete {noun}", message,
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if confirm != QMessageBox.Yes:
            return
        self._selection = ("cat", category.parent_id) if is_sub else None
        self._edit(lambda s: s.without_categories([category.id]), f"Delete {noun} {category.name}")

    # =========================================================================
    # Topbar actions
    # =========================================================================

    def _new_category(self) -> None:
        if self._state is None:
            return
        dialog = NewCategoryDialog(parent=self.window())
        if dialog.exec_() != QDialog.Accepted:
            return
        cat_type, name = dialog.values()
        root = next((c for c in self._state.categories.values()
                     if c.level == CategoryLevel.One and c.name == cat_type.value), None)
        if root is not None and sibling_name_taken(self._state, root.id, name):
            QMessageBox.warning(self, "Cannot create category",
                                f"A {cat_type.value} category named “{name}” already exists.")
            return
        new_id = uuid4()
        self._selection = ("cat", new_id)
        self._edit(add_category(cat_type, name, new_id), f"Add category {name}")

    def _import_json(self) -> None:
        """Import new categories from a JSON file and, when asked, update the existing ones, after a preview."""
        if self._state is None:
            return
        dialog = ImportCategoriesDialog(self._state, parent=self.window())
        if dialog.exec_() != QDialog.Accepted:
            return
        sync = dialog.sync()
        if sync is None or sync.is_empty:
            return
        self._selection = None
        if self._edit(sync, sync.label):
            self._subtitle.setText(self._subtitle.text().split("  —")[0] + f"  — {sync.summary()}")

    def _recategorize(self) -> None:
        """Preview, then apply, a categorization run with the current rules (manual ones are kept)."""
        if self._state is None:
            return
        from budgie.gui.dialogs.categorize_preview import auto_categorize
        def applied(changed: int) -> None:
            base = self._subtitle.text().split("  —")[0]
            self._subtitle.setText(f"{base}  — re-categorized {changed}")
        auto_categorize(self.window(), applied)


def _chip_icon(cat_type: CategoryType) -> QIcon:
    """Dot icon for a type chip."""
    return QIcon(_dot_pixmap(_type_color(cat_type), 7))
