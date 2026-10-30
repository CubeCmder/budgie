"""
budgie/gui/pages/groups_page.py

The Groups page: the groups on the left, and on the right what the chosen group holds, by category type,
by month, and as a list of transactions. Like every page it keeps no data of its own: it redraws from the
project on every change, and edits only through ``projects.apply`` (so every edit is saved and can be undone).
"""
from __future__ import annotations

from dataclasses import replace
from typing import Callable, Optional
from uuid import uuid4

from PyQt5.QtCore import Qt, pyqtSlot
from PyQt5.QtGui import QBrush, QColor
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLayout,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from budgie.gui.app import BudgieApp
from budgie.gui.pages.dashboard_page import DashboardCard, GroupedBarChart, StatCard, _fmt_money
from budgie.analysis.groups import GroupLine, GroupSummary, group_lines, summarize
from budgie.gui.logic.dashboard_data import periodize
from budgie.gui.dialogs.group_dialogs import GroupDialog, name_taken, next_group_color
from budgie.gui.dialogs.group_pick import AddTransactionsDialog
from budgie.analysis.entries import build_entries
from budgie.gui.logic.presentation import pill_text
from budgie.gui.style import painted_icon
from budgie.gui.widgets.lazy import ReloadingPage
from budgie.ledger.grouping import add_to_group, members_of, remove_from_group
from budgie.ledger.ids import GroupId
from budgie.ledger.records.categories import CategoryType
from budgie.ledger.records.groups import GroupRecord
from budgie.ledger.state import LedgerState


def _cents(amount: float) -> str:
    """An amount for a transaction list: sign, dollar sign and cents (``-$2.50``), unlike the rounded headline figures."""
    return f"{'-' if amount < 0 else '+'}${abs(amount):,.2f}"


def _dot(color: str, size: int = 10) -> QLabel:
    """A small filled circle."""
    label = QLabel()
    label.setFixedSize(size, size)
    label.setStyleSheet(f"background: {color}; border-radius: {size // 2}px; border: none;")
    return label


class _GroupItem(QFrame):
    """One group in the list: colour dot, name, size and total; click to choose it."""

    def __init__(self, line: GroupLine, selected: bool, on_click: Callable[[], None], parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        app = BudgieApp.instance()
        p = app.palette
        self._on_click = on_click
        self.setObjectName("groupItem")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setCursor(Qt.PointingHandCursor)
        background = p.surface if selected else "transparent"
        border = p.accent if selected else "transparent"
        self.setStyleSheet(
            f"#groupItem {{ background: {background}; border: 1px solid {p.border if selected else 'transparent'};"
            f" border-left: 3px solid {border}; border-radius: 8px; }}"
            f"#groupItem:hover {{ background: {p.surface}; }}"
        )
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 8, 12, 8)
        layout.setSpacing(8)
        layout.addWidget(_dot(line.group.color or p.text_hint), alignment=Qt.AlignVCenter)
        texts = QVBoxLayout()
        texts.setSpacing(1)
        name = QLabel(line.group.name)
        name.setStyleSheet(f"color: {p.text_primary}; font-weight: {600 if selected else 500}; background: transparent;")
        count = f"{line.count} transaction{'s' * (line.count != 1)}"
        detail = QLabel(count + (" · hidden from totals" if line.group.hide_from_totals else ""))
        detail.setStyleSheet(f"color: {p.text_hint}; font-size: {app.typo.size_sm}pt; background: transparent;")
        texts.addWidget(name)
        texts.addWidget(detail)
        layout.addLayout(texts, stretch=1)
        total = QLabel(_fmt_money(line.total, signed=True) if line.count else "")
        total.setStyleSheet(f"color: {p.text_muted}; background: transparent;")
        layout.addWidget(total, alignment=Qt.AlignVCenter)
        for child in self.findChildren(QWidget):
            child.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self.rect().contains(event.pos()):
            self._on_click()
        super().mouseReleaseEvent(event)


class GroupsPage(ReloadingPage):
    """Master-detail view of the groups of the open project."""

    LIST_WIDTH = 290

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        app = BudgieApp.instance()
        p, s = app.palette, app.sizing
        self._p = p
        self._state: Optional[LedgerState] = None
        self._selected: Optional[GroupId] = None
        self._summary: Optional[GroupSummary] = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(s.spacing_lg, s.spacing_md, s.spacing_lg, s.spacing_md)
        layout.setSpacing(s.spacing_sm)

        topbar = QHBoxLayout()
        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        title = QLabel("Groups")
        title.setProperty("role", "page-title")
        title_box.addWidget(title)
        self._subtitle = QLabel("No project open")
        self._subtitle.setProperty("role", "page-subtitle")
        title_box.addWidget(self._subtitle)
        topbar.addLayout(title_box)
        topbar.addStretch()
        new_button = QPushButton("New group")
        new_button.setProperty("role", "primary")
        new_button.setCursor(Qt.PointingHandCursor)
        new_button.setIcon(painted_icon("plus", "#FFFFFF"))
        new_button.clicked.connect(self._new_group)
        topbar.addWidget(new_button, alignment=Qt.AlignTop)
        layout.addLayout(topbar)

        body = QHBoxLayout()
        body.setSpacing(s.spacing_md)
        list_scroll = QScrollArea()
        list_scroll.setWidgetResizable(True)
        list_scroll.setFrameShape(QFrame.NoFrame)
        list_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        list_scroll.setFixedWidth(self.LIST_WIDTH)
        list_scroll.setStyleSheet("QScrollArea { background: transparent; }")
        list_host = QWidget()
        list_host.setObjectName("groupListHost")
        list_host.setStyleSheet("#groupListHost { background: transparent; }")
        self._list = QVBoxLayout(list_host)
        self._list.setContentsMargins(0, 0, 4, 0)
        self._list.setSpacing(4)
        list_scroll.setWidget(list_host)
        body.addWidget(list_scroll)

        detail_scroll = QScrollArea()
        detail_scroll.setWidgetResizable(True)
        detail_scroll.setFrameShape(QFrame.NoFrame)
        detail_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        detail_scroll.setStyleSheet("QScrollArea { background: transparent; }")
        detail_host = QWidget()
        detail_host.setObjectName("groupDetailHost")
        detail_host.setStyleSheet("#groupDetailHost { background: transparent; }")
        self._detail = QVBoxLayout(detail_host)
        self._detail.setContentsMargins(0, 0, 6, 0)
        self._detail.setSpacing(s.spacing_md)
        detail_scroll.setWidget(detail_host)
        body.addWidget(detail_scroll, stretch=1)
        layout.addLayout(body, stretch=1)

        app.projects.projectChanged.connect(self._request_reload)
        app.projects.stateChanged.connect(self._request_reload)
        self._reload()

    # =========================================================================
    # Drawing
    # =========================================================================

    @staticmethod
    def _clear(layout: QLayout) -> None:
        """Remove every widget of a layout, nested layouts included.

        Widgets are detached before they are deleted, so a stale one cannot paint over the new ones while the
        deletion waits for the event loop.
        """
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
            elif item.layout() is not None:
                GroupsPage._clear(item.layout())

    @pyqtSlot()
    def _reload(self) -> None:
        """Take the open project's ledger and redraw the list and the detail."""
        self._state = BudgieApp.instance().projects.state
        state = self._state
        self._rows = build_entries(state) if state is not None else []
        lines = group_lines(state.groups.values(), self._rows) if state is not None else []
        if self._selected not in {line.group.id for line in lines}:
            self._selected = lines[0].group.id if lines else None
        self._lines = lines
        self._subtitle.setText("No project open" if state is None else f"{len(lines)} group{'s' * (len(lines) != 1)}")
        self._draw_list()
        self._draw_detail()

    def _draw_list(self) -> None:
        self._clear(self._list)
        for line in self._lines:
            self._list.addWidget(_GroupItem(line, line.group.id == self._selected, lambda g=line.group.id: self._choose(g)))
        self._list.addStretch()

    def _choose(self, group_id: GroupId) -> None:
        self._selected = group_id
        self._draw_list()
        self._draw_detail()

    def _draw_detail(self) -> None:
        self._clear(self._detail)
        self._summary = None
        p = self._p
        state = self._state
        if state is None:
            self._hint("No project open")
            return
        group = state.groups.get(self._selected) if self._selected is not None else None
        if group is None:
            self._hint("Groups collect the transactions you want to see together, such as the costs of a condo.\n\n"
                       "Right-click transactions on the Transactions page and choose Add to group, or make a group here.")
            return
        summary = summarize(group, self._rows)
        self._summary = summary
        app = BudgieApp.instance()

        header = QHBoxLayout()
        header.setSpacing(10)
        header.addWidget(_dot(group.color or p.text_hint, 14), alignment=Qt.AlignVCenter)
        name = QLabel(group.name)
        name.setStyleSheet(f"color: {p.text_primary}; font-size: {app.typo.size_h1}pt; font-weight: {app.typo.weight_bold};")
        header.addWidget(name)
        if group.hide_from_totals:
            badge = QLabel("hidden from dashboard totals")
            badge.setStyleSheet(
                f"color: {p.amber}; border: 1px solid {p.amber}; border-radius: 9px; padding: 1px 8px;"
                f" font-size: {app.typo.size_sm}pt;")
            header.addWidget(badge)
        header.addStretch()
        for text, handler, danger in (("Edit", self._edit_group, False), ("Delete", self._delete_group, True)):
            button = QPushButton(text)
            button.setCursor(Qt.PointingHandCursor)
            if danger:
                button.setProperty("role", "ghost")
            button.clicked.connect(lambda _c=False, h=handler: h())
            header.addWidget(button)
        wrapper = QWidget()
        wrapper.setLayout(header)
        self._detail.addWidget(wrapper)

        if group.note:
            note = QLabel(group.note)
            note.setWordWrap(True)
            note.setStyleSheet(f"color: {p.text_muted};")
            self._detail.addWidget(note)

        span = ""
        if summary.first is not None and summary.last is not None:
            span = f" · {summary.first:%b %d, %Y}" + (f" – {summary.last:%b %d, %Y}" if summary.last != summary.first else "")
        facts = QLabel(f"{summary.count} transaction{'s' * (summary.count != 1)}{span} · total {_fmt_money(summary.total, signed=True)}")
        facts.setStyleSheet(f"color: {p.text_muted};")
        self._detail.addWidget(facts)

        if summary.count:
            cards = QHBoxLayout()
            cards.setSpacing(app.sizing.spacing_md)
            for kind, label, color in ((CategoryType.Income, "Income", p.income), (CategoryType.Expense, "Expenses", p.expense),
                                       (CategoryType.Savings, "Savings", p.savings), (CategoryType.Transfer, "Transfers", p.transfer)):
                card = StatCard(label, color)
                count = summary.totals.counts[kind]
                card.set_value(_fmt_money(summary.totals.sums[kind], signed=True) if count else "—",
                               f"{count} transaction{'s' * (count != 1)}")
                cards.addWidget(card)
            host = QWidget()
            host.setLayout(cards)
            self._detail.addWidget(host)

            if len(summary.months) > 1:
                chart_card = DashboardCard("By month")
                chart = GroupedBarChart()
                chart.setMinimumHeight(170)
                chart.set_data(periodize(list(summary.entries), "monthly"))
                chart_card.body.addWidget(chart)
                self._detail.addWidget(chart_card)

        self._detail.addLayout(self._table_section(group, summary))
        self._detail.addStretch()

    def _hint(self, text: str) -> None:
        label = QLabel(text)
        label.setWordWrap(True)
        label.setAlignment(Qt.AlignCenter)
        label.setStyleSheet(f"color: {self._p.text_hint}; padding: 60px 40px;")
        self._detail.addWidget(label)

    def _table_section(self, group: GroupRecord, summary: GroupSummary) -> QVBoxLayout:
        """The transaction list with its Add and Remove buttons."""
        p = self._p
        section = QVBoxLayout()
        section.setSpacing(6)
        bar = QHBoxLayout()
        title = QLabel("TRANSACTIONS")
        title.setProperty("role", "filter-section")
        bar.addWidget(title)
        bar.addStretch()
        self._remove_button = QPushButton("Remove selected")
        self._remove_button.setProperty("role", "ghost")
        self._remove_button.setCursor(Qt.PointingHandCursor)
        self._remove_button.setEnabled(False)
        self._remove_button.clicked.connect(self._remove_selected)
        bar.addWidget(self._remove_button)
        add = QPushButton("Add transactions…")
        add.setCursor(Qt.PointingHandCursor)
        add.setIcon(painted_icon("plus", p.text_muted))
        add.clicked.connect(self._add_transactions)
        bar.addWidget(add)
        section.addLayout(bar)

        table = QTableWidget(len(summary.entries), 5)
        self._table = table
        table.setHorizontalHeaderLabels(["Date", "Description", "Account", "Category", "Amount"])
        table.verticalHeader().hide()
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setShowGrid(False)
        header = table.horizontalHeader()
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        for column in (0, 2, 3, 4):
            header.setSectionResizeMode(column, QHeaderView.ResizeToContents)
        for index, entry in enumerate(summary.entries):
            amount = float(entry.txn.amount)
            cells = [entry.txn.date.strftime("%Y-%m-%d"), entry.txn.description, entry.account_label, pill_text(entry), _cents(amount)]
            for column, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if column == 4:
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    item.setForeground(QBrush(QColor(p.income if amount >= 0 else p.expense)))
                if column == 3 and not entry.is_categorized:
                    item.setForeground(QBrush(QColor(p.text_hint)))
                table.setItem(index, column, item)
        table.setMinimumHeight(min(60 + 30 * max(len(summary.entries), 1), 420))
        table.itemSelectionChanged.connect(lambda: self._remove_button.setEnabled(bool(table.selectionModel().selectedRows())))
        section.addWidget(table)
        return section

    # =========================================================================
    # Editing (every edit is a change of the project: saved, and undoable)
    # =========================================================================

    def _edit(self, change, label: str) -> bool:
        try:
            BudgieApp.instance().projects.apply(change, label)
        except Exception as exc:   # the ledger refuses what would break a reference
            QMessageBox.warning(self, "Cannot apply change", str(exc))
            return False
        return True

    def _new_group(self) -> None:
        state = self._state
        if state is None:
            return
        dialog = GroupDialog(parent=self.window())
        if dialog.exec_() != QDialog.Accepted:
            return
        name, note, hide = dialog.values()
        groups = list(state.groups.values())
        if name_taken(name, groups):
            QMessageBox.warning(self, "Cannot add group", f"A group named “{name}” already exists.")
            return
        group = GroupRecord(uuid4(), name, next_group_color(len(groups)), note, hide)
        self._selected = group.id
        self._edit(lambda s: s.with_groups([group]), f"New group {name}")

    def _edit_group(self) -> None:
        state, group = self._state, self._current()
        if state is None or group is None:
            return
        dialog = GroupDialog(group, parent=self.window())
        if dialog.exec_() != QDialog.Accepted:
            return
        name, note, hide = dialog.values()
        if name_taken(name, list(state.groups.values()), keep=group):
            QMessageBox.warning(self, "Cannot rename", f"A group named “{name}” already exists.")
            return
        edited = replace(group, name=name, note=note, hide_from_totals=hide)
        self._edit(lambda s: s.with_groups([edited]), f"Edit group {name}")

    def _delete_group(self) -> None:
        group = self._current()
        if group is None or self._summary is None:
            return
        count = self._summary.count
        answer = QMessageBox.question(
            self, "Delete group", f"Delete “{group.name}”?\n\nIts {count} transaction{'s' * (count != 1)} "
            "stay where they are; only the group is removed.", QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer == QMessageBox.Yes:
            self._edit(lambda s: s.without_groups([group.id]), f"Delete group {group.name}")

    def _remove_selected(self) -> None:
        group, summary = self._current(), self._summary
        if group is None or summary is None:
            return
        rows = sorted({index.row() for index in self._table.selectionModel().selectedRows()})
        ids = [summary.entries[i].id for i in rows]
        if ids:
            self._edit(remove_from_group(group.id, ids), f"Remove {len(ids)} transaction(s) from {group.name}")

    def _add_transactions(self) -> None:
        state, group = self._state, self._current()
        if state is None or group is None:
            return
        members = members_of(state, group.id)
        candidates = [r for r in self._rows if r.id not in members]
        dialog = AddTransactionsDialog(group.name, candidates, parent=self.window())
        if dialog.exec_() != QDialog.Accepted:
            return
        ids = dialog.selected_ids()
        if ids:
            self._edit(add_to_group(group.id, ids), f"Add {len(ids)} transaction(s) to {group.name}")

    def _current(self) -> Optional[GroupRecord]:
        return self._state.groups.get(self._selected) if self._state is not None and self._selected is not None else None

    # =========================================================================
    # Cross-page entry point
    # =========================================================================

    def show_group(self, group_id: GroupId) -> None:
        """Choose a group (used when another page sends the user here)."""
        if self._state is not None and group_id in self._state.groups:
            self._choose(group_id)
