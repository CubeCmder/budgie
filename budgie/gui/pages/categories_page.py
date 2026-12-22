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

from typing import Callable, Optional

from PyQt5.QtCore import Qt, pyqtSignal, pyqtSlot
from PyQt5.QtGui import QIcon
from PyQt5.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from budgie.gui.app import BudgieApp
from budgie.gui.dialogs.category_dialogs import ImportCategoriesDialog, NewCategoryDialog
from budgie.gui.widgets.category_detail import CategoryDetail
from budgie.gui.widgets.category_rows import TreeRow, color_of_type
from budgie.gui.logic.category_ops import add_category, assigned_counts, sibling_name_taken
from budgie.analysis.entries import CategoryGroup, CategoryView, Entry, build_entries
from budgie.gui.style import painted_icon
from budgie.ledger.ids import CategoryId, Id
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord, CategoryType
from budgie.ledger.state import LedgerState
from budgie.gui.widgets.lazy import ReloadingPage
from budgie.gui.widgets.layouts import clear_layout, keep_scroll
from budgie.gui.widgets.dots import dot_icon, dot_pixmap
from budgie.gui.widgets.edits import apply_or_warn
from budgie.gui.widgets.master_detail import page_header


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

        _, self._subtitle = page_header("Categories", topbar)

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
        recat_btn.setIcon(app.icons.state_tinted('magic', p.on_accent, p.on_accent))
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

        self._detail = CategoryDetail()
        self._detail.showTransactions.connect(self.showTransactions)
        self._detail.openRequested.connect(self._select)
        self._detail.willSelect.connect(self._preselect)
        body.addWidget(self._detail, stretch=1)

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
        scroll = self._tree_scroll = QScrollArea()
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
        self._detail.reset_transients()

    def _preselect(self, selection: Optional[tuple[str, Optional[CategoryId]]]) -> None:
        """Make another node the selected one without drawing: the change that is about to be applied redraws."""
        self._selection = selection

    def _rebuild_detail(self) -> None:
        self._detail.show_node(self._state, self._view, self._rows, self._selection)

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

    @staticmethod
    def _cat_rollup(group: CategoryGroup, by_node: dict[CategoryId, int]) -> int:
        return by_node.get(group.id, 0) + sum(by_node.get(sub_id, 0) for sub_id, _ in group.subs)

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
        return apply_or_warn(self, change, label)

    # =========================================================================
    # Tree build
    # =========================================================================

    def _is_expanded(self, category_id: CategoryId) -> bool:
        return self._expanded.get(category_id, self._default_expanded)

    def _rebuild_tree(self) -> None:
        """Draw the tree again: a header and the categories of each type that is on, then the uncategorized bucket.

        The view stays where it was: a click on a row or an edit draws the same tree again.
        """
        with keep_scroll(self._tree_scroll):
            self._draw_tree()

    def _draw_tree(self) -> None:
        clear_layout(self._tree_layout)

        if self._state is None:
            self._tree_layout.addStretch()
            return

        by_node, by_type, uncat_count = assigned_counts(self._rows)
        needle = self._search.text().strip().lower()
        groups = self._view.groups()

        for cat_type in CategoryType:
            if not self._chips[cat_type].isChecked():
                continue
            visible = self._visible_groups([g for g in groups if g.cat_type == cat_type], needle, by_node)
            if not visible:
                continue
            self._tree_layout.addWidget(self._type_header(cat_type, by_type[cat_type]))
            for group, subs in visible:
                self._add_category_rows(group, subs, by_node, needle)

        # Uncategorized bucket pinned at the bottom, italic amber
        if not needle or needle in "uncategorized":
            uncat_row = TreeRow("uncat", "Uncategorized", uncat_count)
            uncat_row.set_selected(self._selection is not None
                                   and self._selection[0] == "uncat")
            uncat_row.clicked.connect(lambda: self._select(("uncat", None)))
            self._tree_layout.addSpacing(8)
            self._tree_layout.addWidget(uncat_row)
        self._tree_layout.addStretch()

    def _visible_groups(self, groups: list[CategoryGroup], needle: str,
                        by_node: dict[CategoryId, int]) -> list[tuple[CategoryGroup, list[tuple[CategoryId, str]]]]:
        """The categories of one type that the search lets through, in the order of the sort.

        Parameters
        ----------
        groups : list[CategoryGroup]
            The categories of the type.
        needle : str
            The search text, lower case (empty for no search). A category whose name does not match stays with only the
            subcategories that do, and goes when there are none.
        by_node : dict[CategoryId, int]
            The transactions assigned to each node (the "count" sort uses it).

        Returns
        -------
        list[tuple[CategoryGroup, list[tuple[CategoryId, str]]]]
            Each category with the ``(id, name)`` of the subcategories to show.
        """
        visible: list[tuple[CategoryGroup, list[tuple[CategoryId, str]]]] = []
        for group in groups:
            subs = list(group.subs)
            if needle and needle not in group.name.lower():
                subs = [s for s in subs if needle in s[1].lower()]
                if not subs:
                    continue
            visible.append((group, subs))
        if self._sort_key == "count":
            visible.sort(key=lambda gs: self._cat_rollup(gs[0], by_node), reverse=True)
        else:
            visible.sort(key=lambda gs: gs[0].name.lower())
        return visible

    def _type_header(self, cat_type: CategoryType, count_of_type: int) -> QWidget:
        """The header of a type: dot, tracked name, subtree count."""
        app = BudgieApp.instance()
        p = self._p
        head = QWidget()
        head_layout = QHBoxLayout(head)
        head_layout.setContentsMargins(14, 8, 14, 4)
        head_layout.setSpacing(6)
        dot = QLabel()
        dot.setPixmap(dot_pixmap(color_of_type(cat_type), 6))
        head_layout.addWidget(dot)
        name = QLabel(cat_type.value.upper())
        name.setStyleSheet(
            f"color: {p.text_hint}; font-size: {app.typo.size_xs}pt;"
            " font-weight: 600; letter-spacing: 1.0px;"
        )
        head_layout.addWidget(name)
        head_layout.addStretch()
        count = QLabel(f"{count_of_type} txn")
        count.setStyleSheet(
            f"color: {p.text_hint}; font-size: {app.typo.size_sm}pt;"
        )
        head_layout.addWidget(count)
        return head

    def _add_category_rows(self, group: CategoryGroup, subs: list[tuple[CategoryId, str]],
                           by_node: dict[CategoryId, int], needle: str) -> None:
        """Add the row of a category to the tree and, when it is open (or a search is on), the rows of its subcategories."""
        expanded = self._is_expanded(group.id) or bool(needle)
        row = TreeRow(
            "cat", group.name, self._cat_rollup(group, by_node),
            expandable=True, expanded=expanded,
        )
        row.set_selected(self._is_selected("cat", group.id))
        row.clicked.connect(lambda _, g=group: self._select(("cat", g.id)))
        row.toggled_expand.connect(lambda g=group: self._toggle_expanded(g.id))
        self._tree_layout.addWidget(row)

        if not expanded:
            return
        sorted_subs = sorted(
            subs,
            key=(lambda s: -by_node.get(s[0], 0)) if self._sort_key == "count"
            else (lambda s: s[1].lower()),
        )
        for sub_id, sub_name in sorted_subs:
            sub_row = TreeRow("sub", sub_name, by_node.get(sub_id, 0), indent=26)
            sub_row.set_selected(self._is_selected("sub", sub_id))
            sub_row.clicked.connect(lambda _, sid=sub_id: self._select(("sub", sid)))
            self._tree_layout.addWidget(sub_row)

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


    # ── Shared detail fragments ──────────────────────────────────────────────


    # ── Rules ────────────────────────────────────────────────────────────────


    # ── Subcategory detail ───────────────────────────────────────────────────


    # ── Category detail ──────────────────────────────────────────────────────


    # ── Uncategorized detail ─────────────────────────────────────────────────


    # =========================================================================
    # Mutations
    # =========================================================================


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
        new_id = Id.new(CategoryRecord)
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
    return dot_icon(color_of_type(cat_type), 7)
