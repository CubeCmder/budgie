"""
budgie/gui/pages/transactions_page.py

Transactions working view: animated filter panel, card list with
multi-select and a context menu, sort/density toggles, auto-categorize.

Layout (left to right): filter panel | content column, where the content
column stacks the topbar (title + actions), a subheader (live count +
sort/density icon toggles), and the scrollable card list.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal
from typing import Callable, Optional
from uuid import uuid4

from PyQt5.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QToolButton,
    QDialog,
    QMenu,
    QActionGroup,
    QMessageBox,
)
from PyQt5.QtCore import (
    Qt, QSize, pyqtSignal, pyqtSlot,
)
from PyQt5.QtGui import QCursor

from budgie.ledger.records.categorization import Categorization
from budgie.gui.app import BudgieApp
from budgie.gui.dialogs.category_picker import CategoryPicker
from budgie.gui.dialogs.group_dialogs import GroupDialog, name_taken, next_group_color
from budgie.gui.widgets.menus import ShadowLessQMenu
from budgie.ledger.grouping import add_to_group, create_group_with, remove_from_group
from budgie.ledger.records.groups import GroupRecord
from budgie.analysis.entries import CategoryView, Entry, Precision, build_entries
from budgie.gui.style import painted_icon
from budgie.ledger.accounts import account_labels
from budgie.ledger.ids import CategoryId, TransactionId
from budgie.ledger.records.account import AccountRecord
from budgie.gui.logic.filter_state import scope_of
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.state import LedgerState
from budgie.utils.timeutil import as_utc
from budgie.gui.widgets.layouts import side_panel_layout
from budgie.gui.widgets.card_window import Anchor, CardWindow
from budgie.gui.widgets.transaction_card import TransactionCard
from budgie.gui.widgets.filter_panel import FilterPanel
from budgie.gui.dialogs.transaction_editor import TransactionEditor
from budgie.gui.widgets.lazy import ReloadingPage
from budgie.gui.widgets.set_line import SetLine
from budgie.gui.widgets.view_tabs import ViewTabs
from budgie.gui.logic.drill import Drill, drill_criteria, period_text
from budgie.gui.widgets.edits import apply_or_warn







# ── Small display widgets ──────────────────────────────────────────────────────







# ── Transaction card ───────────────────────────────────────────────────────────



# ── Filter widgets ─────────────────────────────────────────────────────────────






# ── Transaction editor ─────────────────────────────────────────────────────────



# ── Page ───────────────────────────────────────────────────────────────────────

class TransactionsPage(ReloadingPage):
    """
    The transactions working view (§2 of the design spec).

    Redraws from ``ProjectManager.stateChanged``; every edit (categorize, clear, delete, import,
    auto-categorize) is a change of the project, so it is saved and can be undone.
    """

    backRequested = pyqtSignal()      # the user left a drill (the Return button)

    _SORTS = [
        ("date_desc",   "Date (newest first)"),
        ("date_asc",    "Date (oldest first)"),
        ("amount_desc", "Amount (largest first)"),
        ("amount_asc",  "Amount (smallest first)"),
        ("category",    "Category"),
        ("source",      "Source"),
    ]

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        app = BudgieApp.instance()
        p = app.palette
        s = app.sizing
        icons = app.icons
        self._p = p

        self._state: Optional[LedgerState] = None
        self._all_rows: list[Entry] = []
        self._visible: list[Entry] = []
        self._show_account = False
        self._top_next = False                        # the next rebuild starts from the top (another project)
        self._selected_ids: set[TransactionId] = set()
        self._anchor_index: Optional[int] = None
        self._sort_key = "date_desc"
        self._compact = False
        self._picker = CategoryPicker(self)
        self._picker.chosen.connect(self._on_picker_chosen)
        self._picker_pending: list[TransactionId] = []
        self._drill: Optional[Drill] = None       # what the user clicked on the Overview, on top of the filter
        self._drill_label = ""
        self._note = ""                           # the result of the last import or auto-categorize

        self._panel = FilterPanel()
        self._panel.changed.connect(self._apply)
        self._panel.applied.connect(self._request_reload)      # another page changed the shared filter
        column = side_panel_layout(self, self._panel)

        # Topbar
        topbar = QHBoxLayout()
        topbar.setSpacing(s.spacing_sm)
        self._filter_toggle = self._panel.make_toggle()
        topbar.addWidget(self._filter_toggle, alignment=Qt.AlignTop)

        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        self._tabs = ViewTabs("transactions")      # the title: switches to the overview of the same set
        title_box.addWidget(self._tabs)
        self._back = QToolButton()                 # in a drill the tabs give way to the way back
        self._back.setText("← Overview")
        self._back.setProperty("role", "view-tab")
        self._back.setProperty("back", True)       # a heading that is a button: muted, dark under the mouse
        self._back.setCursor(Qt.PointingHandCursor)
        self._back.setToolTip("Back to the overview")
        self._back.clicked.connect(self.backRequested)
        self._back.setVisible(False)
        title_box.addWidget(self._back, alignment=Qt.AlignLeft)
        self._subtitle = QLabel("")
        self._subtitle.setProperty("role", "page-subtitle")
        self._subtitle.setVisible(False)
        title_box.addWidget(self._subtitle)
        topbar.addLayout(title_box)
        topbar.addStretch()

        new_btn = QPushButton("New")
        new_btn.setToolTip("New transaction")
        new_btn.setCursor(Qt.PointingHandCursor)
        new_btn.setIcon(painted_icon("plus", p.text_muted))
        new_btn.clicked.connect(self._new_transaction)
        topbar.addWidget(new_btn, alignment=Qt.AlignTop)

        auto_btn = QPushButton("Auto-categorize")
        auto_btn.setProperty("role", "primary")
        auto_btn.setCursor(Qt.PointingHandCursor)
        auto_btn.setIcon(icons.state_tinted('magic', p.on_accent, p.on_accent))
        auto_btn.setToolTip("Preview and apply automatic categorization")
        auto_btn.clicked.connect(self._auto_categorize)
        topbar.addWidget(auto_btn, alignment=Qt.AlignTop)
        self._auto_btn = auto_btn

        import_btn = QPushButton("Import CSV")
        import_btn.setCursor(Qt.PointingHandCursor)
        import_btn.setIcon(painted_icon("folder", p.text_muted))
        import_btn.clicked.connect(self._import_csv)
        topbar.addWidget(import_btn, alignment=Qt.AlignTop)

        column.addLayout(topbar)

        self._set_line = SetLine()      # what the filter lets through, and what it adds up to
        column.addWidget(self._set_line)

        # Subheader: live count + sort/density toggles
        subheader = QHBoxLayout()
        self._count_lbl = QLabel("")
        self._count_lbl.setStyleSheet(
            f"color: {p.text_muted}; font-size: {app.typo.size_sm}pt;"
        )
        subheader.addWidget(self._count_lbl)
        subheader.addStretch()

        sort_btn = QToolButton()
        sort_btn.setProperty("role", "tool")
        sort_btn.setIcon(painted_icon("sort", p.text_muted))
        sort_btn.setIconSize(QSize(s.icon_sm, s.icon_sm))
        sort_btn.setCursor(Qt.PointingHandCursor)
        sort_btn.setToolTip("Sort")
        sort_btn.setPopupMode(QToolButton.InstantPopup)
        sort_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        sort_menu = ShadowLessQMenu(sort_btn)
        sort_group = QActionGroup(sort_menu)
        sort_group.setExclusive(True)
        for key, label in self._SORTS:
            action = sort_menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(key == self._sort_key)
            action.triggered.connect(lambda _, k=key: self._set_sort(k))
            sort_group.addAction(action)
        sort_btn.setMenu(sort_menu)
        subheader.addWidget(sort_btn)

        density_btn = QToolButton()
        density_btn.setProperty("role", "tool")
        density_btn.setIcon(painted_icon("rows", p.text_muted))
        density_btn.setIconSize(QSize(s.icon_sm, s.icon_sm))
        density_btn.setCheckable(True)
        density_btn.setCursor(Qt.PointingHandCursor)
        density_btn.setToolTip("Compact density")
        density_btn.toggled.connect(self._set_compact)
        subheader.addWidget(density_btn)

        column.addLayout(subheader)

        # Card list: a window of cards (see ``CardWindow``)
        self._window = CardWindow(self._make_card)
        column.addWidget(self._window, stretch=1)

        app.projects.projectChanged.connect(self._on_project_changed)
        app.projects.stateChanged.connect(self._request_reload)
        self._reload()

    # =========================================================================
    # Data loading
    # =========================================================================

    @pyqtSlot(object)
    def _on_project_changed(self, session) -> None:
        self._selected_ids.clear()
        self._anchor_index = None
        self._top_next = True
        self._request_reload()

    @pyqtSlot()
    def _reload(self) -> None:
        """Rebuild the row model and filter-panel data from the project's current ledger."""
        self._state = BudgieApp.instance().projects.state
        self._all_rows = [] if self._state is None else build_entries(self._state)
        self._note = ""
        self._refresh_subtitle()
        persons = sorted(self._state.persons.values(), key=lambda person: person.name.lower()) if self._state else []
        groups = CategoryView(self._state).groups() if self._state else []
        self._panel.blockSignals(True)
        self._panel.set_data(self._all_rows, persons, groups, list(self._state.accounts.values()) if self._state else [],
                              list(self._state.groups.values()) if self._state else [])
        self._panel.blockSignals(False)
        keep, self._top_next = not self._top_next, False
        self._apply(keep_position=keep)

    # =========================================================================
    # Filtering / sorting / list build
    # =========================================================================

    def _sorted(self, rows: list[Entry]) -> list[Entry]:
        key = self._sort_key
        if key == "date_desc":
            return sorted(rows, key=lambda r: r.txn.date, reverse=True)
        if key == "date_asc":
            return sorted(rows, key=lambda r: r.txn.date)
        if key == "amount_desc":
            return sorted(rows, key=lambda r: abs(r.txn.amount), reverse=True)
        if key == "amount_asc":
            return sorted(rows, key=lambda r: abs(r.txn.amount))
        if key == "category":
            # Uncategorized rows sink to the bottom.
            return sorted(rows, key=lambda r: (not r.is_categorized, r.path_text))
        if key == "source":
            order = {"review": 0, "manual": 1, "auto": 2}
            return sorted(rows, key=lambda r: min(
                order.get(c, 9) for c in r.statuses
            ))
        return rows

    def _apply(self, keep_position: bool = True) -> None:
        """Re-filter, re-sort, and rebuild the visible card list.

        Parameters
        ----------
        keep_position : bool
            ``True`` (default) brings the view back to the transactions it showed (an edit, a change of the filter);
            ``False`` starts from the top (a new sort, a drill, another project).
        """
        anchor = self._window.anchor() if keep_position else None
        scope = scope_of(self._panel.state())
        if self._drill is not None:
            scope = scope.and_(*drill_criteria(self._drill, self._panel.leaf_keys))
        visible = scope.select(self._all_rows)
        self._visible = self._sorted(visible)
        self._set_line.set_entries(visible, len(self._all_rows))

        # Drop selections that fell out of view.
        visible_ids = {r.id for r in self._visible}
        self._selected_ids &= visible_ids

        need_review = sum(1 for r in self._visible if r.needs_review)
        self._count_lbl.setText(f"{need_review} need review" if need_review else "")     # the set line has the count
        self._rebuild_cards(anchor)

    # =========================================================================
    # Selection
    # =========================================================================

    def _rebuild_cards(self, anchor: Optional[Anchor] = None, keep_heights: bool = True) -> None:
        """Give the window the rows that are visible (it brings the view back to the anchor, else to the top)."""
        self._show_account = len({r.account.id for r in self._all_rows}) > 1
        self._window.rebuild([r.id for r in self._visible], anchor, keep_heights, spacing=3 if self._compact else 6,
                             empty_text="No project open" if self._state is None else "No matching transactions")

    def _make_card(self, index: int) -> TransactionCard:
        """The card of one visible row."""
        entry = self._visible[index]
        card = TransactionCard(entry, compact=self._compact, show_account=self._show_account)
        card.pressed.connect(self._on_card_pressed)
        card.checkToggled.connect(self._on_card_checked)
        card.editRequested.connect(self._on_card_edit)
        card.categorizeRequested.connect(self._on_card_categorize)
        if entry.id in self._selected_ids:
            card.set_selected(True)
        return card

    def _selected_rows(self) -> list[Entry]:
        return [r for r in self._visible if r.id in self._selected_ids]

    def _sync_selection_visuals(self) -> None:
        for card in self._window.cards:
            card.set_selected(card.entry.id in self._selected_ids)

    def _on_card_pressed(self, card: TransactionCard, event) -> None:
        txn_id = card.entry.id
        modifiers = event.modifiers()

        if event.button() == Qt.RightButton:
            if txn_id not in self._selected_ids:
                self._selected_ids = {txn_id}
                self._anchor_index = card.index
                self._sync_selection_visuals()
            self._show_context_menu(QCursor.pos())
            return

        if modifiers & Qt.ControlModifier:
            self._selected_ids.symmetric_difference_update({txn_id})
            self._anchor_index = card.index
        elif modifiers & Qt.ShiftModifier and self._anchor_index is not None:
            lo = min(self._anchor_index, card.index)
            hi = max(self._anchor_index, card.index)
            self._selected_ids = {self._visible[i].id for i in range(lo, hi + 1)}
        else:
            self._selected_ids = {txn_id}
            self._anchor_index = card.index
        self._sync_selection_visuals()

    def _on_card_checked(self, card: TransactionCard, checked: bool) -> None:
        txn_id = card.entry.id
        if checked:
            self._selected_ids.add(txn_id)
        else:
            self._selected_ids.discard(txn_id)
        self._anchor_index = card.index
        self._sync_selection_visuals()

    # =========================================================================
    # Context menu / actions
    # =========================================================================

    def _show_context_menu(self, global_pos) -> None:
        selected = self._selected_rows()
        menu = ShadowLessQMenu(self)

        edit_action = menu.addAction("Edit Item…")
        edit_action.setEnabled(len(selected) == 1)
        categorize_action = menu.addAction("Categorize Selected")
        categorize_action.setEnabled(bool(selected))
        clear_action = menu.addAction("Clear Category")
        clear_action.setEnabled(bool(selected))
        menu.addSeparator()
        group_actions = self._add_group_menus(menu, selected)
        menu.addSeparator()
        delete_action = menu.addAction(f"Delete {len(selected)} Item(s)")
        delete_action.setEnabled(bool(selected))
        menu.addSeparator()
        select_all_action = menu.addAction("Select All")
        deselect_action = menu.addAction("Deselect All")

        chosen = menu.exec_(global_pos)
        if chosen is not None and chosen in group_actions:
            self._apply_group_action(group_actions[chosen], selected)
        elif chosen is edit_action:
            self._edit_transaction(selected[0])
        elif chosen is categorize_action:
            self._open_picker(selected, global_pos)
        elif chosen is clear_action:
            ids = [r.id for r in selected]
            self._edit(lambda s: s.without_categorizations(ids), f"Clear category of {len(ids)} transaction(s)")
        elif chosen is delete_action:
            self._delete_rows(selected)
        elif chosen is select_all_action:
            self._selected_ids = {r.id for r in self._visible}
            self._sync_selection_visuals()
        elif chosen is deselect_action:
            self._selected_ids.clear()
            self._sync_selection_visuals()

    def _add_group_menus(self, menu: QMenu, selected: list[Entry]) -> dict:
        """Add "Add to group" and "Remove from group" submenus; return what each action does.

        Parameters
        ----------
        menu : QMenu
            The context menu.
        selected : list[Entry]
            The selected rows; the submenus are disabled when there are none.

        Returns
        -------
        dict
            ``{action: (kind, group)}`` with kind ``"add"``, ``"remove"`` or ``"new"`` (``group`` is ``None`` for
            ``"new"``), for ``_apply_group_action``.
        """
        actions: dict = {}
        state = self._state
        groups = sorted(state.groups.values(), key=lambda g: g.name.lower()) if state is not None else []
        add_menu = ShadowLessQMenu("Add to group", menu)
        add_menu.setEnabled(bool(selected))
        for group in groups:
            actions[add_menu.addAction(group.name)] = ("add", group)
        if groups:
            add_menu.addSeparator()
        actions[add_menu.addAction("New group…")] = ("new", None)
        menu.addMenu(add_menu)
        member_of = {g.id: g for entry in selected for g in entry.groups}
        remove_menu = ShadowLessQMenu("Remove from group", menu)
        remove_menu.setEnabled(bool(member_of))
        for group in sorted(member_of.values(), key=lambda g: g.name.lower()):
            actions[remove_menu.addAction(group.name)] = ("remove", group)
        menu.addMenu(remove_menu)
        return actions

    def _apply_group_action(self, action: tuple, selected: list[Entry]) -> None:
        """Do what a group submenu item says with the selected rows.

        Parameters
        ----------
        action : tuple
            ``(kind, group)`` from ``_add_group_menus``.
        selected : list[Entry]
            The rows the menu was opened for.
        """
        kind, group = action
        ids = [r.id for r in selected]
        if kind == "add":
            self._edit(add_to_group(group.id, ids), f"Add {len(ids)} transaction(s) to {group.name}")
        elif kind == "remove":
            self._edit(remove_from_group(group.id, ids), f"Remove {len(ids)} transaction(s) from {group.name}")
        else:
            self._new_group_with(ids)

    def _new_group_with(self, transaction_ids: list) -> None:
        """Ask for a name, then make the group and put the transactions in it (one undo step)."""
        state = self._state
        if state is None:
            return
        dialog = GroupDialog(parent=self.window())
        if dialog.exec_() != QDialog.Accepted:
            return
        name, note = dialog.values()
        existing = list(state.groups.values())
        if name_taken(name, existing):
            QMessageBox.warning(self, "Cannot add group", f"A group named “{name}” already exists.")
            return
        group = GroupRecord(uuid4(), name, next_group_color(len(existing)), note)
        self._edit(create_group_with(group, transaction_ids), f"New group {name} with {len(transaction_ids)} transaction(s)")

    def _select_solo(self, card: TransactionCard) -> None:
        self._selected_ids = {card.entry.id}
        self._anchor_index = card.index
        self._sync_selection_visuals()

    def _on_card_edit(self, card: TransactionCard) -> None:
        self._select_solo(card)
        self._edit_transaction(card.entry)

    def _on_card_categorize(self, card: TransactionCard) -> None:
        self._select_solo(card)
        self._open_picker([card.entry], QCursor.pos())

    # ── Create / edit dialogs ────────────────────────────────────────────────

    def _new_transaction(self) -> None:
        if self._state is None:
            return
        accounts = self._accounts()
        if not accounts:
            QMessageBox.information(
                self, "No accounts",
                "Create an account first — transactions belong to an account.",
            )
            return
        dialog = TransactionEditor(accounts, account_labels(self._state), parent=self.window())
        if dialog.exec_() != QDialog.Accepted:
            return
        account, date, amount, description, merchant, notes = dialog.values()
        record = TransactionRecord(
            uuid4(), account.id, as_utc(date), Decimal(str(amount)), description, merchant, notes,
        )
        self._edit(lambda s: s.with_transactions([record]), f"Add transaction {description}")

    def _edit_transaction(self, entry: Entry) -> None:
        if self._state is None:
            return
        dialog = TransactionEditor(self._accounts(), account_labels(self._state), entry=entry, parent=self.window())
        if dialog.exec_() != QDialog.Accepted:
            return
        account, date, amount, description, merchant, notes = dialog.values()
        # replace keeps what the dialog does not show (bank id, transfer link); the categorization stays.
        edited = replace(
            entry.txn, account_id=account.id, date=as_utc(date), amount=Decimal(str(amount)),
            description=description, merchant=merchant, notes=notes,
        )
        self._edit(lambda s: s.with_transactions([edited]), f"Edit transaction {description}")

    def _accounts(self) -> list[AccountRecord]:
        """The ledger's accounts by label (what the editor lists)."""
        if self._state is None:
            return []
        labels = account_labels(self._state)
        return sorted(self._state.accounts.values(), key=lambda a: (labels[a.id].lower(), str(a.id)))

    def _open_picker(self, rows: list[Entry], global_pos) -> None:
        if self._state is None or not rows:
            return
        self._picker_pending = [r.id for r in rows]
        counts: dict = {}
        for entry in self._all_rows:
            target = entry.target
            if target is None:
                continue
            if entry.precision is Precision.SUBCATEGORY:
                counts[("sub", target.id)] = counts.get(("sub", target.id), 0) + 1
            elif entry.precision is Precision.CATEGORY:
                counts[("cat", target.id)] = counts.get(("cat", target.id), 0) + 1
        current = rows[0].target.id if len(rows) == 1 and rows[0].target is not None else None
        self._picker.popup_at(global_pos, CategoryView(self._state).groups(), counts, current)

    def _on_picker_chosen(self, target_id: Optional[CategoryId]) -> None:
        ids, self._picker_pending = self._picker_pending, []
        if target_id is None:
            self._edit(lambda s: s.without_categorizations(ids), f"Clear category of {len(ids)} transaction(s)")
            return
        # A hand-made assignment: source MANUAL at full confidence, so no automatic run replaces it.
        assignment = Categorization(target_id)
        name = self._state.categories[target_id].name
        self._edit(lambda s: s.with_categorizations({i: assignment for i in ids}),
                   f"Categorize {len(ids)} transaction(s) as {name}")

    def _delete_rows(self, rows: list[Entry]) -> None:
        confirm = QMessageBox.question(
            self,
            "Delete transactions",
            f"Delete {len(rows)} transaction(s)? You can undo it with Undo.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if confirm != QMessageBox.Yes:
            return
        ids = [r.id for r in rows]
        self._selected_ids.clear()
        self._edit(lambda s: s.without_transactions(ids), f"Delete {len(ids)} transaction(s)")

    def _import_csv(self) -> None:
        """Launch the import wizard; every page redraws from the project's change."""
        if self._state is None:
            return
        if not self._state.accounts:
            QMessageBox.information(
                self, "No accounts",
                "Create an account first — imported transactions need a home.",
            )
            return
        # Imported here to keep page start-up light.
        from budgie.gui.dialogs.import_wizard import ImportWizard
        wizard = ImportWizard(parent=self.window())
        if wizard.exec_() == QDialog.Accepted:
            self._note = f"imported {wizard.imported_count} transactions"
            self._refresh_subtitle()

    def _auto_categorize(self) -> None:
        """Compute the categorization, show what it would do, and apply it only after confirmation."""
        if self._state is None:
            return
        # Imported here to keep page start-up light.
        from budgie.gui.dialogs.categorize_preview import auto_categorize
        def applied(changed: int) -> None:
            self._note = f"auto-categorized {changed} transaction(s)"
            self._refresh_subtitle()
        auto_categorize(self.window(), applied)

    def _edit(self, change: Callable[[LedgerState], LedgerState], label: str) -> bool:
        """Apply a change to the project: it is saved, can be undone, and every page redraws."""
        return apply_or_warn(self, change, label)

    # =========================================================================
    # Cross-page entry point
    # =========================================================================

    def focus_category(self, key) -> None:
        """
        Reset filters and scope the list to one category bucket.

        Parameters
        ----------
        key
            A category filter key: ``("cat", id)``, ``("type", name)``, or
            ``"uncat"`` — same vocabulary as ``_category_key``.
        """
        self.focus_categories({key})

    def focus_categories(self, keys: set) -> None:
        """
        Clear the filter, then scope the list to a set of category buckets.

        Parameters
        ----------
        keys : set
            Category filter keys in the ``_category_key`` vocabulary.
        """
        self._panel.reset()
        self._panel.focus_categories(set(keys))

    # =========================================================================
    # Drill
    # =========================================================================

    @property
    def in_drill(self) -> bool:
        """Whether the list shows what the user clicked on the Overview (the way back replaces the tabs)."""
        return self._drill is not None

    def drill_into_categories(self, keys: set) -> None:
        """Show the transactions of some categories, within the filter (which is not changed).

        Parameters
        ----------
        keys : set
            Category keys in the roll-up vocabulary (``("cat", id)`` is the category and everything below it). The
            page must have its data (``refresh_if_stale`` first), because the keys are read against its tree.
        """
        self._begin_drill(Drill(categories=frozenset(keys)), self._panel.category_summary(keys))

    def drill_into_period(self, first: date, last: date) -> None:
        """Show the transactions of the days from ``first`` to ``last``, both included, within the filter."""
        self._begin_drill(Drill(first=first, last=last), period_text(first, last))

    def _begin_drill(self, drill: Drill, label: str) -> None:
        self._drill, self._drill_label = drill, label
        self._show_drill_bar(True)
        self._apply(keep_position=False)

    def end_drill(self) -> None:
        """Show the filter alone again (nothing happens when there is no drill)."""
        if self._drill is None:
            return
        self._drill, self._drill_label = None, ""
        self._show_drill_bar(False)
        self._apply(keep_position=False)

    def _show_drill_bar(self, drilled: bool) -> None:
        """The way back and the drill's name instead of the tabs, or the other way round."""
        self._tabs.setVisible(not drilled)
        self._back.setVisible(drilled)
        self._refresh_subtitle()

    def _refresh_subtitle(self) -> None:
        """The line under the title: what was drilled into and the result of the last import; empty it is hidden."""
        parts = [text for text in (self._drill_label, self._note) if text]
        self._subtitle.setText("  —  ".join(parts))
        self._subtitle.setVisible(bool(parts))

    # =========================================================================
    # View toggles
    # =========================================================================

    def _set_sort(self, key: str) -> None:
        self._sort_key = key
        self._apply(keep_position=False)

    def _set_compact(self, compact: bool) -> None:
        self._compact = compact
        self._rebuild_cards(self._window.anchor(), keep_heights=False)      # the cards change height, the transaction stays
