"""
budgie/gui/pages/groups_page.py

The Groups page: the groups on the left, and on the right the chosen group as a list of transactions. "Analyze" shows
the group alone on the Overview, which does the adding up. A view of ``GroupsViewModel``: it keeps no data of its own, draws
the snapshot it is given on every change, and does everything through the viewmodel's intents.
"""
from __future__ import annotations

from collections.abc import Callable
from functools import partial
from typing import Optional

from PyQt5.QtCore import Qt, pyqtSlot
from PyQt5.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from budgie.gui.app import BudgieApp
from budgie.gui.binding import Binding, acting
from budgie.gui.dialogs.group_dialogs import GroupDialog
from budgie.gui.dialogs.group_pick import AddTransactionsDialog
from budgie.gui.style import painted_icon
from budgie.gui.widgets.dots import dot_label
from budgie.gui.widgets.layouts import clear_layout
from budgie.gui.widgets.lazy import ReloadingPage
from budgie.gui.widgets.master_detail import SelectableRow, hint_label, master_detail, page_header
from budgie.gui.widgets.transaction_table import TransactionTable
from budgie.viewmodels.groups import GroupDetail, GroupItem, GroupsState, GroupsViewModel
from budgie.viewmodels.keys import Key

#: The columns of the transaction list of a group.
HEADERS = ("Date", "Description", "Account", "Category", "Amount")

#: What the detail column adds to the explanation of a group when there is none: how to make one. It is about using the
#: device, so it belongs here and not to the viewmodel.
HOW_TO_MAKE_ONE = ("Right-click transactions on the Transactions page and choose Add to group, or make a group here.")


class _GroupItem(SelectableRow):
    """One group in the list: colour dot, name, size and total; click to choose it."""

    def __init__(self, item: GroupItem, selected: bool, on_click: Callable[[], None],
                 parent: Optional[QWidget] = None) -> None:
        super().__init__(selected, on_click, parent)
        app = BudgieApp.instance()
        p = app.palette
        self.row.addWidget(dot_label(item.color or p.text_hint), alignment=Qt.AlignmentFlag.AlignVCenter)
        texts = QVBoxLayout()
        texts.setSpacing(1)
        name = QLabel(item.name)
        name.setStyleSheet(self.title_style())
        detail = QLabel(item.count_text)
        detail.setStyleSheet(f"color: {p.text_hint}; font-size: {app.typo.size_sm}pt; background: transparent;")
        texts.addWidget(name)
        texts.addWidget(detail)
        self.row.addLayout(texts, stretch=1)
        total = QLabel(item.total_text)
        total.setStyleSheet(f"color: {p.text_muted}; background: transparent;")
        self.row.addWidget(total, alignment=Qt.AlignmentFlag.AlignVCenter)
        self.seal()


class GroupsPage(ReloadingPage):
    """Master-detail view of the groups of the open project.

    Parameters
    ----------
    viewmodel : GroupsViewModel
        What the page shows and does. Going to the Overview ("Analyze") is a callback of the viewmodel, given by the
        composition root.
    parent : QWidget, optional
        The owner.
    """

    LIST_WIDTH = 290

    def __init__(self, viewmodel: GroupsViewModel, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        app = BudgieApp.instance()
        p, s = app.palette, app.sizing
        self._p = p
        self._vm = viewmodel
        self._table: Optional[TransactionTable] = None
        self._remove_button: Optional[QPushButton] = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(s.spacing_lg, s.spacing_md, s.spacing_lg, s.spacing_md)
        layout.setSpacing(s.spacing_sm)

        topbar, self._subtitle = page_header("Groups")
        new_button = QPushButton("New group")
        new_button.setProperty("role", "primary")
        new_button.setCursor(Qt.CursorShape.PointingHandCursor)
        new_button.setIcon(painted_icon("plus", p.on_accent))
        new_button.clicked.connect(self._new_group)
        topbar.addWidget(new_button, alignment=Qt.AlignmentFlag.AlignTop)
        layout.addLayout(topbar)

        columns = master_detail(self.LIST_WIDTH)
        self._list, self._detail = columns.master, columns.detail
        layout.addLayout(columns.body, stretch=1)

        Binding(viewmodel, self).changed.connect(self._request_reload)
        self._request_reload()

    # =========================================================================
    # Drawing
    # =========================================================================

    @pyqtSlot()
    def _reload(self) -> None:
        """Take the snapshot of the viewmodel and redraw the list and the detail."""
        state = self._vm.state
        self._subtitle.setText(state.subtitle)
        self._draw_list(state)
        self._draw_detail(state)

    def _draw_list(self, state: GroupsState) -> None:
        clear_layout(self._list)
        for item in state.groups:
            self._list.addWidget(_GroupItem(item, item.key == state.selected, partial(self._choose, item.key)))
        self._list.addStretch()

    def _choose(self, key: Key) -> None:
        with acting(self, self._vm):
            self._vm.select(key)

    def _draw_detail(self, state: GroupsState) -> None:
        clear_layout(self._detail)
        self._table = self._remove_button = None
        detail = state.detail
        if detail is None:
            hint_label(self._detail, state.empty_text + (f"\n\n{HOW_TO_MAKE_ONE}" if state.is_open else ""))
            return
        p = self._p
        app = BudgieApp.instance()

        header = QHBoxLayout()
        header.setSpacing(10)
        header.addWidget(dot_label(detail.color or p.text_hint, 14), alignment=Qt.AlignmentFlag.AlignVCenter)
        name = QLabel(detail.name)
        name.setStyleSheet(f"color: {p.text_primary}; font-size: {app.typo.size_h1}pt; font-weight: {app.typo.weight_bold};")
        header.addWidget(name)
        header.addStretch()
        analyze = QPushButton("Analyze")
        analyze.setProperty("role", "primary")
        analyze.setCursor(Qt.CursorShape.PointingHandCursor)
        analyze.setToolTip("Show only this group on the Overview")
        analyze.clicked.connect(self._analyze)
        header.addWidget(analyze)
        for text, handler, danger in (("Edit", self._edit_group, False), ("Delete", self._delete_group, True)):
            button = QPushButton(text)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            if danger:
                button.setProperty("role", "ghost")
            button.clicked.connect(handler)
            header.addWidget(button)
        wrapper = QWidget()
        wrapper.setLayout(header)
        self._detail.addWidget(wrapper)

        if detail.note:
            note = QLabel(detail.note)
            note.setWordWrap(True)
            note.setStyleSheet(f"color: {p.text_muted};")
            self._detail.addWidget(note)

        facts = QLabel(detail.facts)
        facts.setStyleSheet(f"color: {p.text_muted};")
        self._detail.addWidget(facts)

        self._detail.addLayout(self._table_section(detail))
        self._detail.addStretch()

    def _table_section(self, detail: GroupDetail) -> QVBoxLayout:
        """The transaction list with its Add and Remove buttons."""
        p = self._p
        section = QVBoxLayout()
        section.setSpacing(6)
        bar = QHBoxLayout()
        title = QLabel("TRANSACTIONS")
        title.setProperty("role", "filter-section")
        bar.addWidget(title)
        bar.addStretch()
        remove = QPushButton("Remove selected")
        remove.setProperty("role", "ghost")
        remove.setCursor(Qt.CursorShape.PointingHandCursor)
        remove.setEnabled(False)
        remove.clicked.connect(self._remove_selected)
        bar.addWidget(remove)
        add = QPushButton("Add transactions…")
        add.setCursor(Qt.CursorShape.PointingHandCursor)
        add.setIcon(painted_icon("plus", p.text_muted))
        add.clicked.connect(self._add_transactions)
        bar.addWidget(add)
        section.addLayout(bar)

        table = TransactionTable(HEADERS)
        table.set_rows([[row.date, row.description, row.account, row.category, row.amount_text] for row in detail.rows],
                       [row.amount for row in detail.rows])
        table.fit_height()
        table.itemSelectionChanged.connect(self._on_selection)
        section.addWidget(table)
        self._table, self._remove_button = table, remove
        return section

    @staticmethod
    def _selected_rows(table: TransactionTable) -> list[int]:
        """The rows that are selected in a table, in order."""
        model = table.selectionModel()
        assert model is not None, "a table has a selection model"
        return sorted({index.row() for index in model.selectedRows()})

    @pyqtSlot()
    def _on_selection(self) -> None:
        """Rows were chosen or let go of in the table: Remove is on when there is one."""
        if self._table is not None and self._remove_button is not None:
            self._remove_button.setEnabled(bool(self._selected_rows(self._table)))

    # =========================================================================
    # Intents (each is one call of the viewmodel; the viewmodel edits, and the page redraws from its snapshot)
    # =========================================================================

    @pyqtSlot()
    def _analyze(self) -> None:
        """Ask for the Overview of this group alone."""
        with acting(self, self._vm):
            self._vm.analyze()

    @pyqtSlot()
    def _new_group(self) -> None:
        with acting(self, self._vm):
            form = self._vm.new_form()
            if form is not None:
                GroupDialog(form, parent=self.window()).exec_()

    @pyqtSlot()
    def _edit_group(self) -> None:
        with acting(self, self._vm):
            form = self._vm.edit_form()
            if form is not None:
                GroupDialog(form, parent=self.window()).exec_()

    @pyqtSlot()
    def _delete_group(self) -> None:
        with acting(self, self._vm):
            self._vm.delete_group()

    @pyqtSlot()
    def _remove_selected(self) -> None:
        detail = self._vm.state.detail
        if detail is None or self._table is None:
            return
        rows = self._selected_rows(self._table)
        with acting(self, self._vm):
            self._vm.remove([detail.rows[i].key for i in rows])

    @pyqtSlot()
    def _add_transactions(self) -> None:
        with acting(self, self._vm):
            picker = self._vm.add_transactions()
            if picker is not None:
                AddTransactionsDialog(picker, parent=self.window()).exec_()

    # =========================================================================
    # Cross-page entry point
    # =========================================================================

    def show_group(self, key: Key) -> None:
        """Choose a group (used when another page sends the user here).

        Parameters
        ----------
        key : Key
            The group; a key that names no group is ignored.
        """
        self._choose(key)
