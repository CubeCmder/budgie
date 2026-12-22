"""
budgie/gui/widgets/category_detail.py

The right side of the Categories page: an in-place editor for the selected node of the tree (a category, a subcategory or
the uncategorized transactions): breadcrumb, renamable title, stat strip, the match-rule editor with live sample
matches, and the subcategories. No dialogs in the iterative loop: adjust a rule, watch the samples refresh, move on.
It keeps no ledger of its own: the page gives it the state and the selection, and every edit is a change of the project.
"""
from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from typing import Callable, Optional

from PyQt5.QtCore import QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from budgie.gui.app import BudgieApp
from budgie.gui.widgets.category_rows import MONO, PatternRow, color_of_type
from budgie.gui.logic.category_ops import assigned_counts, rule_matches, rule_tag, rules_of, sibling_name_taken
from budgie.gui.widgets.menus import ShadowLessQMenu
from budgie.analysis.entries import CategoryView, Entry
from budgie.gui.style import painted_icon
from budgie.ledger.ids import CategoryId, Id
from budgie.matching.matcher import describe, describe_rule, errors
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord
from budgie.ledger.records.rules import KeywordSpec, RegexSpec, RuleRecord
from budgie.ledger.state import LedgerState
from budgie.gui.widgets.edits import apply_or_warn
from budgie.gui.widgets.goal_editor import GoalEditor
from budgie.gui.widgets.icon_button import icon_button
from budgie.gui.widgets.layouts import keep_scroll
from budgie.gui.widgets.section_head import section_head


class CategoryDetail(QScrollArea):
    """The editor of the selected node of the category tree.

    Signals
    -------
    showTransactions : pyqtSignal(object)
        A "View all matches" link was clicked; the argument is a Transactions-page category-filter key
        (``("cat", id)`` or ``"uncat"``).
    openRequested : pyqtSignal(object)
        The user asked to open another node (a row of the subcategories); the argument is its ``(kind, id)``.
    willSelect : pyqtSignal(object)
        The next change makes another node the one to show (a new subcategory, the parent of a deleted one); the argument
        is ``(kind, id)`` or ``None``. The page keeps it and the redraw after the change shows it.
    """

    showTransactions = pyqtSignal(object)
    openRequested = pyqtSignal(object)
    willSelect = pyqtSignal(object)

    SAMPLE_LIMIT = 5

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._p = BudgieApp.instance().palette
        self._state: Optional[LedgerState] = None
        self._view: Optional[CategoryView] = None
        self._rows: list[Entry] = []
        self._selection: Optional[tuple[str, Optional[CategoryId]]] = None
        self._drawn: Optional[tuple[str, Optional[CategoryId]]] = None      # the node the view shows now
        # None, or the preselected kind for the inline add editor
        self._adding_pattern: Optional[str] = None
        self._adding_sub = False
        self._renaming = False
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setStyleSheet("QScrollArea { background: transparent; }")

    def show_node(self, state: Optional[LedgerState], view: Optional[CategoryView], rows: list[Entry],
                  selection: Optional[tuple[str, Optional[CategoryId]]]) -> None:
        """Show a node.

        Parameters
        ----------
        state : LedgerState, optional
            The ledger the page shows (``None`` when no project is open).
        view : CategoryView, optional
            The category tree of that ledger.
        rows : list[Entry]
            Every transaction of the ledger with its category.
        selection : tuple[str, CategoryId or None], optional
            ``("cat" | "sub" | "uncat", id)`` of the node to show, or ``None`` for the hint.
        """
        self._state, self._view, self._rows, self._selection = state, view, rows, selection
        self.rebuild()

    def reset_transients(self) -> None:
        """Close the inline editors (a rename, a new rule, a new subcategory) without drawing."""
        self._adding_pattern = None
        self._adding_sub = False
        self._renaming = False

    def rebuild(self) -> None:
        """Draw the selected node again from the state, the rows and the selection the page last gave.

        The view stays where it was when this is the node that was drawn last (an edit, a rename), and starts at the
        top for another node.
        """
        same_node = self._selection == self._drawn
        self._drawn = self._selection
        with keep_scroll(self, keep=same_node):
            self._draw()

    def _draw(self) -> None:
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

        self.setWidget(panel)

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
        return icon_button(kind, tooltip, callback, danger)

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

                def _finish() -> None:
                    if new_name and new_name != name:
                        on_rename(new_name)
                    else:
                        self.rebuild()
                # Not here: a click out of the box sends this from inside its focus-out event, and the redraw that
                # ends a rename deletes the box under it (an access violation). The timer goes with the editor.
                timer = QTimer(self)
                timer.setSingleShot(True)
                timer.timeout.connect(_finish)
                timer.start(0)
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
        section_head(layout, title, hint)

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
                f"color: {p.text_muted}; font-family: {MONO};"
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

    def _rules_section(self, layout: QVBoxLayout, category: CategoryRecord) -> list:
        """The rule editor of a category: one row per rule, an add row, live hit counts.

        Returns
        -------
        list[TransactionRecord]
            The transactions the rules match, newest first.
        """
        rules = rules_of(self._state, category.id)
        result = rule_matches(self._state, rules)
        matched = [self._state.transactions[i] for i in result.transactions]

        n_rules = len(rules)
        self._section_head(
            layout, "Match rules",
            f"{n_rules} rules · {len(matched)} matched" if n_rules else "",
        )
        for rule, hits in zip(rules, result.hits):
            label, tag_role = rule_tag(rule.spec)
            row = PatternRow(label, tag_role, describe_rule(rule), hits)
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

        rules = rules_of(self._state, sub.id)
        result = rule_matches(self._state, rules)
        matched = [self._state.transactions[i] for i in result.transactions]
        total, avg = self._total_and_average([t.amount for t in matched])
        type_color = color_of_type(cat_type) if cat_type else None
        self._stat_strip(layout, [
            ("Transactions matched", str(len(matched)), None),
            ("Total", self._money(total), type_color),
            ("Avg per txn", self._money(avg), None),
        ])

        self._rules_section(layout, sub)
        self._goal_section(layout, sub)
        key = ("cat", parent_cat.id) if parent_cat else None
        self._sample_section(layout, matched, key)

    def _goal_section(self, layout: QVBoxLayout, category: CategoryRecord) -> None:
        """The goals of the category (the editor is a widget of its own; it applies its edits itself)."""
        layout.addWidget(GoalEditor(self._state, self._view, category.id))
        layout.addSpacing(20)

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
            rule = built.to_record(Id.new(RuleRecord), category.id)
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
        expr.setStyleSheet(f"font-family: {MONO};")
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
            rule = RuleRecord(Id.new(RuleRecord), category.id, spec)
            self._edit(lambda s: s.with_rules([rule]), f"Add rule {describe(spec)} to {category.name}")

        def _cancel() -> None:
            self._adding_pattern = None
            self.rebuild()

        expr.returnPressed.connect(_commit)
        ok_btn = self._icon_action("check", "Add", _commit)
        cancel_btn = self._icon_action("close", "Cancel", _cancel)
        layout.addWidget(ok_btn)
        layout.addWidget(cancel_btn)
        expr.setFocus()
        return row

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

        by_node, _, _ = assigned_counts(self._rows)
        group = next(g for g in self._view.groups() if g.id == category.id)
        nodes = {category.id} | {sub_id for sub_id, _ in group.subs}
        assigned = [r.txn for r in self._rows if r.target is not None and r.target.id in nodes]
        total, avg = self._total_and_average([t.amount for t in assigned])
        self._stat_strip(layout, [
            ("Transactions", str(len(assigned)), None),
            ("Total", self._money(total), color_of_type(cat_type) if cat_type else None),
            ("Avg per txn", self._money(avg), None),
        ])

        self._rules_section(layout, category)
        self._goal_section(layout, category)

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
                "arrow_right", "Open", lambda _=None, sid=sub_id: self.openRequested.emit(("sub", sid)))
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
            sub = CategoryRecord(Id.new(CategoryRecord), text, CategoryLevel.Three, category.id)
            self.willSelect.emit(("sub", sub.id))   # jump straight into pattern editing
            self._edit(lambda s: s.with_categories([sub]), f"Add subcategory {text}")

        def _cancel() -> None:
            self._adding_sub = False
            self.rebuild()

        name.returnPressed.connect(_commit)
        layout.addWidget(self._icon_action("check", "Create", _commit))
        layout.addWidget(self._icon_action("close", "Cancel", _cancel))
        name.setFocus()
        return row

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

    def _start_rename(self) -> None:
        self._renaming = True
        self.rebuild()

    def _start_add_pattern(self, kind: str = "keyword") -> None:
        self._adding_pattern = kind
        self.rebuild()

    def _start_add_sub(self) -> None:
        self._adding_sub = True
        self.rebuild()

    def _rename(self, category: CategoryRecord, name: str) -> None:
        if sibling_name_taken(self._state, category.parent_id, name, keep=category.id):
            QMessageBox.warning(self, "Cannot rename", f"A category named “{name}” already exists here.")
            self.rebuild()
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
        self.willSelect.emit(("cat", category.parent_id) if is_sub else None)
        self._edit(lambda s: s.without_categories([category.id]), f"Delete {noun} {category.name}")

    def _edit(self, change: Callable[[LedgerState], LedgerState], label: str) -> bool:
        """Apply a change to the project (saved, undoable); every page redraws."""
        return apply_or_warn(self, change, label)


__all__ = ["CategoryDetail"]
