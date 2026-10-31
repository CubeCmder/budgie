"""
budgie/gui/pages/transactions_page.py

Transactions working view: animated filter panel, card list with
multi-select and a context menu, sort/density toggles, auto-categorize.

Layout (left to right): filter panel | content column, where the content
column stacks the topbar (title + actions), a subheader (live count +
sort/density icon toggles), and the scrollable card list.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from functools import partial
from datetime import date, datetime
from decimal import Decimal
from collections.abc import Hashable, Iterable
from typing import Callable, Optional, Sequence
from uuid import uuid4

from PyQt5.QtWidgets import (
    QWidget,
    QFrame,
    QVBoxLayout,
    QHBoxLayout,
    QFormLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QToolButton,
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDoubleSpinBox,
    QDialog,
    QScrollArea,
    QSizePolicy,
    QMenu,
    QActionGroup,
    QMessageBox,
    QInputDialog,
    QGraphicsOpacityEffect,
    QApplication,
)
from PyQt5.QtCore import (
    Qt, QSize, QDate, QTimer, QPropertyAnimation, QEasingCurve,
    QParallelAnimationGroup, QVariantAnimation, QAbstractAnimation, pyqtSignal, pyqtSlot,
)
from PyQt5.QtGui import QPixmap, QPainter, QColor, QFont, QFontMetrics, QCursor

from budgie.ledger.records.categorization import Categorization
from budgie.gui.app import BudgieApp
from budgie.gui.dialogs.category_picker import CategoryPicker
from budgie.gui.dialogs.group_dialogs import GroupDialog, name_taken, next_group_color
from budgie.gui.widgets.menus import ShadowLessQMenu
from budgie.ledger.grouping import add_to_group, create_group_with, remove_from_group
from budgie.ledger.records.groups import GroupRecord
from budgie.analysis.entries import CategoryGroup, CategoryView, Entry, Precision, build_entries
from budgie.gui.style import painted_icon
from budgie.ledger.accounts import account_labels
from budgie.ledger.ids import AccountId, CategoryId, GroupId, TransactionId
from budgie.ledger.records.person import PersonRecord
from budgie.ledger.records.account import AccountRecord
from budgie.gui.logic.account_filter import build_groups
from budgie.gui.logic.filter_state import FilterState, scope_of
from budgie.gui.logic import saved_filter
from budgie.gui.logic.presentation import pill_text, source_badge
from budgie.gui.logic.category_filter import CategoryNode, all_leaf_keys, build_tree, expand_keys, selection_summary
from budgie.gui.dialogs.category_filter_dialog import CategoryFilterDialog
from budgie.ledger.records.categories import CategoryType
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.state import LedgerState
from budgie.utils.timeutil import as_utc
from budgie.gui.widgets.dialog_buttons import make_default
from budgie.gui.widgets.lazy import ReloadingPage
from budgie.gui.widgets.account_filter import AccountFilter
from budgie.gui.logic.group_filter import build_group_lines
from budgie.gui.widgets.group_filter import GroupFilter
from budgie.gui.widgets.set_line import SetLine
from budgie.gui.widgets.view_tabs import ViewTabs
from budgie.gui.widgets.layouts import clear_layout
from budgie.gui.logic.drill import Drill, drill_criteria, period_text


_TYPE_LETTER = {
    CategoryType.Income:   "I",
    CategoryType.Expense:  "E",
    CategoryType.Savings:  "S",
    CategoryType.Transfer: "T",
}

_bubble_cache: dict[tuple[str, int], QPixmap] = {}


def _type_bubble(cat_type: Optional[CategoryType], px: int = 24) -> QPixmap:
    """Colored rounded-square bubble carrying the category-type initial."""
    p = BudgieApp.instance().palette
    colors = {
        CategoryType.Income:   p.income,
        CategoryType.Expense:  p.expense,
        CategoryType.Savings:  p.savings,
        CategoryType.Transfer: p.transfer,
    }
    color = colors.get(cat_type, p.amber)
    letter = _TYPE_LETTER.get(cat_type, "?")

    key = (color + letter, px)
    cached = _bubble_cache.get(key)
    if cached is not None:
        return cached

    scale = 2
    pixmap = QPixmap(px * scale, px * scale)
    pixmap.setDevicePixelRatio(scale)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    bg = QColor(color)
    bg.setAlpha(36)
    painter.setPen(Qt.NoPen)
    painter.setBrush(bg)
    painter.drawRoundedRect(0, 0, px, px, px * 0.3, px * 0.3)
    font = QFont(BudgieApp.instance().typo.family)
    font.setPixelSize(int(px * 0.52))
    font.setWeight(QFont.DemiBold)
    painter.setFont(font)
    painter.setPen(QColor(color))
    painter.drawText(0, 0, px, px, Qt.AlignCenter, letter)
    painter.end()
    _bubble_cache[key] = pixmap
    return pixmap


# ── Small display widgets ──────────────────────────────────────────────────────

class _ElideLabel(QLabel):
    """QLabel that elides its text on the right to fit the available width."""

    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._full = text
        self.setText(text)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.setMinimumWidth(60)

    def resizeEvent(self, event) -> None:
        metrics = QFontMetrics(self.font())
        self.setText(metrics.elidedText(self._full, Qt.ElideRight, self.width()))
        super().resizeEvent(event)


class _DotTag(QWidget):
    """Colored dot + small muted label (account identity, merchant, status)."""

    def __init__(self, text: str, color: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        app = BudgieApp.instance()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        dot = QLabel("●")
        dot.setStyleSheet(f"color: {color}; font-size: {app.typo.size_xs - 1}pt;")
        layout.addWidget(dot)
        lbl = QLabel(text)
        lbl.setStyleSheet(
            f"color: {app.palette.text_muted}; font-size: {app.typo.size_sm}pt;"
        )
        layout.addWidget(lbl)


class _CategoryPill(QLabel):
    """
    The card's category pill; clicking it opens the category picker directly.

    Accepts the press so it doesn't double as a card-selection click.
    """

    clicked = pyqtSignal()

    def __init__(self, text: str, categorized: bool, parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setProperty("role", "pill" if categorized else "pill-empty")
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Change category")

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            event.accept()
            self.clicked.emit()
            return
        super().mousePressEvent(event)


# ── Transaction card ───────────────────────────────────────────────────────────

class TransactionCard(QFrame):
    """
    One transaction rendered as a bordered card.

    Signals
    -------
    pressed : pyqtSignal(object, object)
        (card, mouse event) on left/right press — the page owns selection.
    checkToggled : pyqtSignal(object, bool)
        Checkbox toggled by the user.
    editRequested : pyqtSignal(object)
        Hover edit icon clicked — opens the transaction editor.
    categorizeRequested : pyqtSignal(object)
        Category pill clicked — opens the category picker.
    """

    pressed = pyqtSignal(object, object)
    checkToggled = pyqtSignal(object, bool)
    editRequested = pyqtSignal(object)
    categorizeRequested = pyqtSignal(object)

    def __init__(self, entry: Entry, compact: bool, show_account: bool,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.entry = entry
        self.index = -1   # visible-list position, set by the page
        self.setProperty("role", "txn-card")
        self.setProperty("review", "true" if entry.needs_review else "false")
        self.setProperty("selected", "false")
        self.setCursor(Qt.PointingHandCursor)

        app = BudgieApp.instance()
        p = app.palette
        t = app.typo
        s = app.sizing
        txn = entry.txn

        v_pad = 4 if compact else 8
        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, v_pad, 12, v_pad)
        outer.setSpacing(2 if compact else 4)

        # ── Row 1 ────────────────────────────────────────────────────────────
        row1 = QHBoxLayout()
        row1.setSpacing(s.spacing_sm)

        self._check = QCheckBox()
        self._check.toggled.connect(self._on_check)
        row1.addWidget(self._check)

        bubble = QLabel()
        bubble_px = 20 if compact else 24
        bubble.setPixmap(_type_bubble(entry.cat_type, bubble_px))
        row1.addWidget(bubble)

        desc = _ElideLabel(txn.description)
        desc.setStyleSheet(
            f"color: {p.text_primary}; font-size: {t.size_body}pt;"
        )
        row1.addWidget(desc, stretch=1)

        pill = _CategoryPill(pill_text(entry), entry.is_categorized)
        pill.clicked.connect(lambda: self.categorizeRequested.emit(self))
        row1.addWidget(pill)

        badge_role, badge_text = source_badge(entry)
        badge = QLabel(badge_text)
        badge.setProperty("role", badge_role)
        row1.addWidget(badge)

        date_lbl = QLabel(txn.date.strftime("%b %d, %Y"))
        date_lbl.setStyleSheet(f"color: {p.text_muted}; font-size: {t.size_sm}pt;")
        date_lbl.setFixedWidth(78)
        date_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        row1.addWidget(date_lbl)

        sign = "-" if txn.amount < 0 else "+"
        amount_lbl = QLabel(f"{sign}${abs(txn.amount):,.2f}")
        amount_lbl.setStyleSheet(
            f"color: {p.signed_amount_color(float(txn.amount))};"
            f" font-size: {t.size_md}pt; font-weight: 700;"
        )
        amount_lbl.setFixedWidth(92)
        amount_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        row1.addWidget(amount_lbl)

        edit_btn = QToolButton()
        edit_btn.setProperty("role", "tool")
        edit_btn.setIcon(painted_icon("pencil", p.text_muted))
        edit_btn.setIconSize(QSize(14, 14))
        edit_btn.setCursor(Qt.PointingHandCursor)
        edit_btn.setToolTip("Edit transaction…")
        edit_btn.clicked.connect(lambda: self.editRequested.emit(self))
        edit_btn.hide()
        policy = edit_btn.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        edit_btn.setSizePolicy(policy)
        row1.addWidget(edit_btn)
        self._edit_btn = edit_btn

        outer.addLayout(row1)

        # ── Row 2 (conditional dot-tags) ─────────────────────────────────────
        tags: list[_DotTag] = []
        if show_account:
            tags.append(_DotTag(entry.account_label, p.account_color(entry.account.type.value)))
        if txn.merchant:
            tags.append(_DotTag(txn.merchant, p.text_hint))
        for group in entry.groups:
            tags.append(_DotTag(f"▪ {group.name}", group.color or p.text_hint))
        if tags:
            row2 = QHBoxLayout()
            row2.setContentsMargins(52 if not compact else 48, 0, 0, 0)
            row2.setSpacing(s.spacing_md)
            for tag in tags:
                row2.addWidget(tag)
            row2.addStretch()
            outer.addLayout(row2)

    # ── Selection state ──────────────────────────────────────────────────────

    def set_selected(self, selected: bool) -> None:
        """Update the selection visual and sync the checkbox silently."""
        self.setProperty("selected", "true" if selected else "false")
        self.style().unpolish(self)
        self.style().polish(self)
        self._check.blockSignals(True)
        self._check.setChecked(selected)
        self._check.blockSignals(False)

    def _on_check(self, checked: bool) -> None:
        self.checkToggled.emit(self, checked)

    # ── Events ───────────────────────────────────────────────────────────────

    def mousePressEvent(self, event) -> None:
        self.pressed.emit(self, event)
        super().mousePressEvent(event)

    def enterEvent(self, event) -> None:
        self._edit_btn.show()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._edit_btn.hide()
        super().leaveEvent(event)


# ── Filter widgets ─────────────────────────────────────────────────────────────

class _CheckList(QWidget):
    """
    Vertical checkbox list with optional colored dots and muted counts.

    Items are ``(key, label, dot_color | None, count | None)``. Check state
    is preserved by key across ``set_items`` calls.
    """

    changed = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 2, 0, 2)
        self._layout.setSpacing(2)
        self._rows: list[tuple[object, QCheckBox]] = []

    def set_items(self, items: list[tuple]) -> None:
        prev = {key: cb.isChecked() for key, cb in self._rows}
        clear_layout(self._layout)
        self._rows = []

        app = BudgieApp.instance()
        for key, label, dot_color, count in items:
            row = QWidget()
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.setSpacing(6)

            checkbox = QCheckBox(label)
            checkbox.setChecked(prev.get(key, True))
            checkbox.toggled.connect(lambda _: self.changed.emit())
            row_layout.addWidget(checkbox)

            if dot_color:
                dot = QLabel("●")
                dot.setStyleSheet(
                    f"color: {dot_color}; font-size: {app.typo.size_xs - 1}pt;"
                )
                row_layout.addWidget(dot)
            row_layout.addStretch()

            if count is not None:
                count_lbl = QLabel(str(count))
                count_lbl.setStyleSheet(
                    f"color: {app.palette.text_hint};"
                    f" font-size: {app.typo.size_sm}pt;"
                )
                row_layout.addWidget(count_lbl)

            self._layout.addWidget(row)
            self._rows.append((key, checkbox))

    def checked_keys(self) -> set:
        return {key for key, cb in self._rows if cb.isChecked()}

    def keys(self) -> set:
        """Every key of the list, checked or not."""
        return {key for key, _ in self._rows}

    def check_only(self, key) -> None:
        """Check exactly the row matching ``key``, unchecking every other."""
        self.check_keys({key})

    def check_keys(self, keys: set) -> None:
        """Check exactly the rows whose key is in ``keys``, unchecking the rest."""
        for k, cb in self._rows:
            cb.blockSignals(True)
            cb.setChecked(k in keys)
            cb.blockSignals(False)
        self.changed.emit()

    def all_checked(self) -> bool:
        return all(cb.isChecked() for _, cb in self._rows)

    def set_all(self, checked: bool) -> None:
        for _, cb in self._rows:
            cb.blockSignals(True)
            cb.setChecked(checked)
            cb.blockSignals(False)
        self.changed.emit()


class _RangeSlider(QWidget):
    """
    Custom-painted dual-handle range slider.

    Flat gray track, accent fill between the handles, white handles with an
    accent border. Emits ``changed`` live while dragging.
    """

    changed = pyqtSignal()

    _MARGIN = 9
    _HANDLE_R = 7

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(26)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._lo_bound = 0.0
        self._hi_bound = 1.0
        self._lo = 0.0
        self._hi = 1.0
        self._drag: Optional[int] = None   # 0 = low handle, 1 = high handle

    def set_bounds(self, lo: float, hi: float) -> None:
        """Change the bounds. A handle at an extreme follows it; a handle the user moved stays, within the bounds."""
        if hi <= lo:
            hi = lo + 1.0
        at_lo, at_hi = self._lo == self._lo_bound, self._hi == self._hi_bound
        self._lo_bound, self._hi_bound = lo, hi
        self._lo = lo if at_lo else min(max(self._lo, lo), hi)
        self._hi = hi if at_hi else min(max(self._hi, lo), hi)
        self.update()

    def set_values(self, lo: float, hi: float) -> None:
        """Move the handles (within the bounds) without reporting a change."""
        self._lo = min(max(lo, self._lo_bound), self._hi_bound)
        self._hi = min(max(hi, self._lo_bound), self._hi_bound)
        self.update()

    def values(self) -> tuple[float, float]:
        return self._lo, self._hi

    def bounds(self) -> tuple[float, float]:
        """The lowest and the highest value the handles can take."""
        return self._lo_bound, self._hi_bound

    def reset(self) -> None:
        self._lo, self._hi = self._lo_bound, self._hi_bound
        self.update()

    # ── Coordinate mapping ───────────────────────────────────────────────────

    def _x_for(self, value: float) -> float:
        span = self._hi_bound - self._lo_bound
        usable = self.width() - 2 * self._MARGIN
        return self._MARGIN + (value - self._lo_bound) / span * usable

    def _value_for(self, x: float) -> float:
        span = self._hi_bound - self._lo_bound
        usable = max(1, self.width() - 2 * self._MARGIN)
        frac = min(1.0, max(0.0, (x - self._MARGIN) / usable))
        return self._lo_bound + frac * span

    # ── Painting ─────────────────────────────────────────────────────────────

    def paintEvent(self, event) -> None:
        p = BudgieApp.instance().palette
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        cy = self.height() / 2

        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(p.border))
        painter.drawRoundedRect(
            self._MARGIN, int(cy - 2), self.width() - 2 * self._MARGIN, 4, 2, 2
        )

        x_lo, x_hi = self._x_for(self._lo), self._x_for(self._hi)
        painter.setBrush(QColor(p.accent))
        painter.drawRoundedRect(int(x_lo), int(cy - 2), int(x_hi - x_lo), 4, 2, 2)

        painter.setBrush(QColor("#FFFFFF"))
        pen = painter.pen()
        for x in (x_lo, x_hi):
            painter.setPen(QColor(p.accent))
            painter.drawEllipse(
                int(x - self._HANDLE_R), int(cy - self._HANDLE_R),
                2 * self._HANDLE_R, 2 * self._HANDLE_R,
            )
        painter.end()

    # ── Mouse interaction ────────────────────────────────────────────────────

    def mousePressEvent(self, event) -> None:
        x = event.pos().x()
        # Grab whichever handle is nearer to the click.
        self._drag = 0 if abs(x - self._x_for(self._lo)) <= abs(x - self._x_for(self._hi)) else 1
        self.mouseMoveEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag is None:
            return
        value = self._value_for(event.pos().x())
        if self._drag == 0:
            self._lo = min(value, self._hi)
        else:
            self._hi = max(value, self._lo)
        self.update()
        self.changed.emit()

    def mouseReleaseEvent(self, event) -> None:
        self._drag = None


class FilterPanel(QFrame):
    """
    280px filter panel: search, date range, accounts (grouped by person), status,
    amount range, categories, and a reset link.

    Emits ``changed`` whenever any control moves; the page re-filters.
    """

    changed = pyqtSignal()
    applied = pyqtSignal()      # another panel gave this one its state (see ``apply_state``)

    WIDTH = 280

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("role", "filter-panel")
        self.setFixedWidth(self.WIDTH)

        app = BudgieApp.instance()
        p = app.palette
        s = app.sizing

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        # Type-scoped: covers this scroll and the nested categories scroll
        # without cascading a `*` background over the panel's controls.
        scroll.setStyleSheet("QScrollArea { background: transparent; }")
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(s.spacing_md, s.spacing_sm, s.spacing_md, s.spacing_md)
        layout.setSpacing(2)
        scroll.setWidget(body)
        outer.addWidget(scroll)

        def section(title: str) -> None:
            lbl = QLabel(title.upper())
            lbl.setProperty("role", "filter-section")
            layout.addWidget(lbl)

        # The menu of the kept filters, opened by the button at the bottom of the panel
        self._saved_menu = ShadowLessQMenu(self)
        self._saved_menu.aboutToShow.connect(self._fill_saved_menu)

        # Search
        section("Search")
        self._search = QLineEdit()
        self._search.setPlaceholderText("Description or merchant…")
        self._search.setClearButtonEnabled(True)
        self._search.textChanged.connect(lambda _: self.changed.emit())
        layout.addWidget(self._search)

        # Date range
        section("Date")
        date_row = QHBoxLayout()
        date_row.setSpacing(6)
        self._date_from = QDateEdit()
        self._date_to = QDateEdit()
        for edit in (self._date_from, self._date_to):
            edit.setCalendarPopup(True)
            edit.setDisplayFormat("yyyy-MM-dd")
            edit.dateChanged.connect(lambda _: self.changed.emit())
        date_row.addWidget(self._date_from)
        to_lbl = QLabel("to")
        to_lbl.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Preferred)
        to_lbl.setStyleSheet(f"color: {p.text_muted};")
        date_row.addWidget(to_lbl)
        date_row.addWidget(self._date_to)
        layout.addLayout(date_row)

        # Accounts, under the person who owns them
        section("Persons & accounts")
        self._owners = AccountFilter()
        self._owners.changed.connect(self.changed)
        layout.addWidget(self._owners)

        # Groups: the union of the checked ones, and the transactions that are in none
        self._groups_title = QLabel("GROUPS")
        self._groups_title.setProperty("role", "filter-section")
        layout.addWidget(self._groups_title)
        self._groups = GroupFilter()
        self._groups.changed.connect(self.changed)
        layout.addWidget(self._groups)
        self._set_groups_visible(False)

        # Status
        section("Status")
        self._status = _CheckList()
        self._status.changed.connect(self.changed)
        self._status.set_items([
            ("auto",   "Auto-categorized", p.income, None),
            ("manual", "Manual",           p.accent, None),
            ("review", "Needs review",     p.amber, None),
        ])
        layout.addWidget(self._status)

        # Amount
        section("Amount")
        self._amount_lbl = QLabel("")
        self._amount_lbl.setStyleSheet(
            f"color: {p.text_muted}; font-size: {app.typo.size_sm}pt;"
        )
        layout.addWidget(self._amount_lbl)
        self._amount = _RangeSlider()
        self._amount.changed.connect(self._on_amount_changed)
        layout.addWidget(self._amount)

        # Categories: one button that says what is selected and opens the tree window
        cat_lbl = QLabel("CATEGORIES")
        cat_lbl.setProperty("role", "filter-section")
        layout.addWidget(cat_lbl)
        self._cat_button = QPushButton("All categories")
        self._cat_button.setObjectName("categoryFilterButton")
        self._cat_button.setCursor(Qt.PointingHandCursor)
        self._cat_button.setStyleSheet(
            f"#categoryFilterButton {{ text-align: left; padding: 6px 8px; background: {p.surface};"
            f" border: 1px solid {p.border}; border-radius: {s.radius_sm}px; color: {p.text_primary}; }}"
            f"#categoryFilterButton:hover {{ border-color: {p.accent}; }}"
        )
        self._cat_button.clicked.connect(self._open_categories)
        layout.addWidget(self._cat_button)

        # The category tree and what is unchecked in it (new categories start checked).
        self._cat_roots: list[CategoryNode] = []
        self._cat_unchecked: set = set()

        layout.addSpacing(s.spacing_md)
        reset = QPushButton("Reset all filters")
        reset.setProperty("role", "ghost")
        reset.setCursor(Qt.PointingHandCursor)
        reset.clicked.connect(self.reset)
        layout.addWidget(reset, alignment=Qt.AlignLeft)

        self._saved_button = QToolButton()
        self._saved_button.setText("Saved filters")
        self._saved_button.setPopupMode(QToolButton.InstantPopup)
        self._saved_button.setCursor(Qt.PointingHandCursor)
        self._saved_button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._saved_button.setMenu(self._saved_menu)
        layout.addWidget(self._saved_button)
        layout.addStretch()

        self._date_span: Optional[tuple[QDate, QDate]] = None
        app.filters.attach(self)            # the other panels follow this one
        self.changed.connect(self._publish)

    # =========================================================================
    # Data / state
    # =========================================================================

    @pyqtSlot()
    def _publish(self) -> None:
        """The user changed the filter: the panels of the other pages take the same state."""
        BudgieApp.instance().filters.publish(self)

    def _set_groups_visible(self, visible: bool) -> None:
        """Show the Groups section only when the ledger has groups."""
        self._groups_title.setVisible(visible)
        self._groups.setVisible(visible)

    def set_data(self, rows: list[Entry], persons: list[PersonRecord], categories: list[CategoryGroup],
                 accounts: list[AccountRecord], groups: Sequence[GroupRecord] = ()) -> None:
        """
        Rebuild data-driven sections (accounts under their persons, categories, spans) from the loaded rows.
        Check states are preserved by key.

        Parameters
        ----------
        rows : list[Entry]
            Every entry of the ledger.
        persons : list[PersonRecord]
            Every person.
        categories : list[CategoryGroup]
            The categories with their subcategories.
        accounts : list[AccountRecord]
            Every account, also the ones with no transaction.
        groups : Sequence[GroupRecord]
            Every group, also the ones with no transaction.
        """
        # Date and amount spans
        if rows:
            dates = [r.txn.date for r in rows]
            lo_d = min(dates).date()
            hi_d = max(dates).date()
            span = (QDate(lo_d.year, lo_d.month, lo_d.day),
                    QDate(hi_d.year, hi_d.month, hi_d.day))
            amounts = [float(r.txn.amount) for r in rows]
            self._amount.set_bounds(min(amounts), max(amounts))
        else:
            today = QDate.currentDate()
            span = (today, today)
            self._amount.set_bounds(0.0, 1.0)
        # A date at the end of the old span follows the new span; one the user picked stays.
        old = self._date_span
        self._date_span = span
        for edit, date, was in ((self._date_from, span[0], old[0] if old else None),
                                (self._date_to, span[1], old[1] if old else None)):
            if old is None or edit.date() == was:
                edit.blockSignals(True)
                edit.setDate(date)
                edit.blockSignals(False)
        self._update_amount_label()

        # Accounts under their owners: counted by id, so two accounts with one name stay apart
        account_counts: dict[AccountId, int] = {}
        for entry in rows:
            account_counts[entry.account.id] = account_counts.get(entry.account.id, 0) + 1
        self._owners.set_groups(build_groups(persons, accounts, account_counts))

        # Groups
        lines, ungrouped = build_group_lines(groups, rows)
        self._groups.set_groups(lines, ungrouped)
        self._set_groups_visible(bool(lines))

        # Categories: a tree of type > category > subcategory, with the transactions filed at each
        counts: dict = {}
        for entry in rows:
            counts[entry.filter_key] = counts.get(entry.filter_key, 0) + 1
        type_names = [key[1] for key in counts if isinstance(key, tuple) and key[0] == "type"]
        self._cat_roots = build_tree(categories, counts, extra_type_keys=type_names)
        self._cat_unchecked &= all_leaf_keys(self._cat_roots)
        self._refresh_categories_button()

        waiting = BudgieApp.instance().filters.take_pending(self)
        if waiting is not None and not (waiting and self.apply_saved_text(waiting)):
            self._reset_controls()          # an empty text, or one this program cannot read: no filter

    def state(self) -> FilterState:
        """Return the current filter snapshot for the page's matcher."""
        date_from = self._date_from.date()
        date_to = self._date_to.date()
        groups, ungrouped = self._groups.selection()
        return FilterState(
            search=self._search.text().strip().lower(),
            date_from=date_from.toPyDate(),
            date_to=date_to.toPyDate(),
            accounts=None if self._owners.all_checked() else self._owners.checked_ids(),
            statuses=None if self._status.all_checked() else self._status.checked_keys(),
            amount=self._amount.values(),
            categories=None if not self._cat_unchecked
                       else all_leaf_keys(self._cat_roots) - self._cat_unchecked,
            groups=groups,
            ungrouped=ungrouped,
        )

    def apply_state(self, state: FilterState) -> None:
        """Take the state of another panel. Nothing is reported as a change; ``applied`` says it happened.

        Parameters
        ----------
        state : FilterState
            What the other panel holds.
        """
        self.blockSignals(True)
        self._search.blockSignals(True)
        self._search.setText(state.search)
        self._search.blockSignals(False)
        for edit, date in ((self._date_from, state.date_from), (self._date_to, state.date_to)):
            if date is not None:
                edit.blockSignals(True)
                edit.setDate(QDate(date.year, date.month, date.day))
                edit.blockSignals(False)
        self._owners.apply(None if state.accounts is None else set(state.accounts))
        for key, box in self._status._rows:
            box.blockSignals(True)
            box.setChecked(state.statuses is None or key in state.statuses)
            box.blockSignals(False)
        if state.amount is not None:
            self._amount.set_values(*state.amount)
        self._update_amount_label()
        self._cat_unchecked = (set() if state.categories is None
                               else set(all_leaf_keys(self._cat_roots) - set(state.categories)))
        self._refresh_categories_button()
        self._groups.apply(state.groups, state.ungrouped)
        self.blockSignals(False)
        self.applied.emit()

    # ── Kept filters ─────────────────────────────────────────────────────────

    def universe(self) -> saved_filter.Universe:
        """What this panel can pick from, as the ledger is now (see ``saved_filter``)."""
        span = self._date_span
        return saved_filter.Universe(
            accounts=frozenset(self._owners.all_ids()),
            statuses=frozenset(self._status.keys()),
            categories=frozenset(all_leaf_keys(self._cat_roots)),
            groups=frozenset(self._groups.all_ids()),
            dates=None if span is None else (span[0].toPyDate(), span[1].toPyDate()),
            amounts=self._amount.bounds(),
        )

    def leaf_keys(self, keys: Iterable[Hashable]) -> frozenset[Hashable]:
        """The leaf keys of the category tree that roll-up keys stand for (see ``expand_keys``)."""
        return expand_keys(keys, self._cat_roots)

    def category_summary(self, keys: Iterable[Hashable]) -> str:
        """In words, the categories that roll-up keys stand for."""
        return selection_summary(self._cat_roots, self.leaf_keys(keys))

    def saved_text(self) -> str:
        """The filter in use, as the text that keeps it."""
        return saved_filter.encode(self.state(), self.universe())

    def apply_saved_text(self, text: str) -> bool:
        """Take a filter that was kept as text, without reporting a change.

        Parameters
        ----------
        text : str
            What ``saved_text`` made.

        Returns
        -------
        bool
            ``False`` when the text is not a filter this program can read (nothing changes).
        """
        state = saved_filter.decode(text, self.universe())
        if state is None:
            return False
        self.apply_state(state)
        return True

    def _fill_saved_menu(self) -> None:
        """Build the menu of the kept filters just before it opens."""
        menu = self._saved_menu
        menu.clear()
        app = BudgieApp.instance()
        if app.projects.path is None:
            menu.addAction("Open a project to keep filters").setEnabled(False)
            return
        names = list(app.projects.saved_filters())
        current = app.filters.current_name
        for name in names:
            action = menu.addAction(name)
            action.setCheckable(True)
            action.setChecked(name == current)
            action.triggered.connect(partial(self._use_saved, name))
        if not names:
            menu.addAction("No saved filters yet").setEnabled(False)
        menu.addSeparator()
        menu.addAction("Save current filter…").triggered.connect(self._save_current)
        if current in names:
            menu.addAction(f"Update “{current}”").triggered.connect(partial(self._keep, current))
        if names:
            remove = menu.addMenu("Delete")
            for name in names:
                remove.addAction(name).triggered.connect(partial(self._delete_saved, name))
        menu.addSeparator()
        remember = menu.addAction("Open projects with the last filter")
        remember.setCheckable(True)
        remember.setChecked(app.projects.remember_filter)
        remember.setToolTip("Off: a project opens with every transaction in view")
        remember.toggled.connect(app.projects.set_remember_filter)

    def _use_saved(self, name: str, _checked: bool = False) -> None:
        """Apply a kept filter to every panel."""
        text = BudgieApp.instance().projects.saved_filters().get(name)
        if text is None or not self.apply_saved_text(text):
            QMessageBox.warning(self.window(), "Saved filters", f"The filter “{name}” cannot be read.")
            return
        self.changed.emit()
        BudgieApp.instance().filters.current_name = name

    def _save_current(self, _checked: bool = False) -> None:
        """Ask for a name and keep the filter in use under it."""
        name, ok = QInputDialog.getText(self.window(), "Save filter", "Name of the filter:")
        name = name.strip()
        if not ok or not name:
            return
        if name in BudgieApp.instance().projects.saved_filters():
            answer = QMessageBox.question(self.window(), "Save filter", f"Replace the filter “{name}”?")
            if answer != QMessageBox.Yes:
                return
        self._keep(name)

    def _keep(self, name: str, _checked: bool = False) -> None:
        """Keep the filter in use under ``name``."""
        app = BudgieApp.instance()
        app.projects.save_filter(name, self.saved_text())
        app.filters.current_name = name

    def _delete_saved(self, name: str, _checked: bool = False) -> None:
        """Forget a kept filter."""
        app = BudgieApp.instance()
        app.projects.delete_filter(name)
        if app.filters.current_name == name:
            app.filters.current_name = None

    def reset(self) -> None:
        """Restore every control to its pass-everything default."""
        self._reset_controls()
        self.changed.emit()

    def focus_group(self, group_id: GroupId) -> None:
        """Clear the filter, then show only one group (one change is reported).

        Parameters
        ----------
        group_id : GroupId
            The group to isolate; it must be one of the groups the panel shows.
        """
        self._reset_controls()
        self._groups.apply(frozenset({group_id}), False)
        self.changed.emit()

    def _reset_controls(self) -> None:
        """Put every control back to its pass-everything default, without reporting it."""
        self.blockSignals(True)
        self._search.clear()
        if self._date_span:
            for edit, date in ((self._date_from, self._date_span[0]),
                               (self._date_to, self._date_span[1])):
                edit.blockSignals(True)
                edit.setDate(date)
                edit.blockSignals(False)
        self._cat_unchecked.clear()
        self._refresh_categories_button()
        self._owners.check_all(emit=False)
        self._groups.check_all(emit=False)
        for _, cb in self._status._rows:
            cb.blockSignals(True)
            cb.setChecked(True)
            cb.blockSignals(False)
        self._amount.reset()
        self._update_amount_label()
        self.blockSignals(False)

    def focus_category(self, key) -> None:
        """Scope the category filter to exactly ``key`` (see ``focus_categories``)."""
        self.focus_categories({key})

    def focus_categories(self, keys: set) -> None:
        """Scope the category filter to exactly ``keys``.

        Parameters
        ----------
        keys : set
            Keys in the roll-up vocabulary of the other pages: ``"uncat"``, ``("type", name)``, ``("cat", id)``
            (the category and every subcategory below it) or ``("sub", id)``.
        """
        wanted = expand_keys(keys, self._cat_roots)
        self._cat_unchecked = set(all_leaf_keys(self._cat_roots) - wanted)
        self._refresh_categories_button()
        self.changed.emit()

    def _selected_leaves(self) -> frozenset:
        """The leaf keys of the category tree that pass the filter."""
        return all_leaf_keys(self._cat_roots) - self._cat_unchecked

    def _refresh_categories_button(self) -> None:
        """Say on the button what the category filter selects."""
        summary = selection_summary(self._cat_roots, self._selected_leaves())
        room = self.WIDTH - 2 * 14 - 24
        self._cat_button.setText(self._cat_button.fontMetrics().elidedText(summary, Qt.ElideRight, room))
        self._cat_button.setToolTip(summary)

    def _open_categories(self) -> None:
        """Open the tree window; Apply sets the filter."""
        dialog = CategoryFilterDialog(self._cat_roots, self._selected_leaves(), parent=self.window())
        if dialog.exec_() != QDialog.Accepted:
            return
        self._cat_unchecked = set(all_leaf_keys(self._cat_roots) - dialog.selected())
        self._refresh_categories_button()
        self.changed.emit()

    def _on_amount_changed(self) -> None:
        self._update_amount_label()
        self.changed.emit()

    def _update_amount_label(self) -> None:
        lo, hi = self._amount.values()
        self._amount_lbl.setText(f"${lo:,.0f}  –  ${hi:,.0f}")

# ── Transaction editor ─────────────────────────────────────────────────────────

class TransactionEditor(QDialog):
    """
    Small modal form for creating or editing a transaction.

    Categorization is not edited here — that's the category pill / picker's
    job. Pass ``entry`` to edit an existing transaction; omit it to create.
    ``labels`` names each account in the list (see ``account_labels``): two accounts can have one name.
    """

    def __init__(
        self,
        accounts: list[AccountRecord],
        labels: dict[AccountId, str],
        entry: Optional[Entry] = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._accounts = accounts
        self.setWindowTitle("Edit Transaction" if entry else "New Transaction")
        self.setModal(True)
        self.setMinimumWidth(360)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 12)
        layout.setSpacing(10)

        form = QFormLayout()
        form.setSpacing(8)

        self._account = QComboBox()
        for account in accounts:
            self._account.addItem(labels[account.id])
        self._date = QDateEdit()
        self._date.setCalendarPopup(True)
        self._date.setDisplayFormat("yyyy-MM-dd")
        self._amount = QDoubleSpinBox()
        self._amount.setRange(-1_000_000_000, 1_000_000_000)
        self._amount.setDecimals(2)
        self._amount.setPrefix("$ ")
        self._description = QLineEdit()
        self._merchant = QLineEdit()
        self._notes = QLineEdit()

        form.addRow("Account", self._account)
        form.addRow("Date", self._date)
        form.addRow("Amount", self._amount)
        form.addRow("Description", self._description)
        form.addRow("Merchant", self._merchant)
        form.addRow("Notes", self._notes)
        layout.addLayout(form)

        footer = QHBoxLayout()
        footer.addStretch()
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        footer.addWidget(cancel_btn)
        save_btn = QPushButton("Save")
        save_btn.setProperty("role", "primary")
        save_btn.clicked.connect(self.accept)
        footer.addWidget(save_btn)
        make_default(save_btn, cancel_btn)
        layout.addLayout(footer)

        if entry is not None:
            self._account.setCurrentIndex(next(i for i, a in enumerate(accounts) if a.id == entry.account.id))
            date = entry.txn.date
            self._date.setDate(QDate(date.year, date.month, date.day))
            self._amount.setValue(float(entry.txn.amount))
            self._description.setText(entry.txn.description)
            self._merchant.setText(entry.txn.merchant)
            self._notes.setText(entry.txn.notes)
        else:
            self._date.setDate(QDate.currentDate())

    def accept(self) -> None:
        """Validate the Transaction invariants before closing."""
        if not self._description.text().strip():
            QMessageBox.warning(self, "Invalid transaction", "Description cannot be empty.")
            return
        if round(self._amount.value(), 2) == 0:
            QMessageBox.warning(self, "Invalid transaction", "Amount cannot be zero.")
            return
        super().accept()

    def values(self) -> tuple[AccountRecord, datetime, float, str, str, str]:
        """
        Return the edited fields.

        Returns
        -------
        tuple
            ``(account, date, amount, description, merchant, notes)``.
        """
        account = self._accounts[self._account.currentIndex()]
        qdate = self._date.date()
        return (
            account,
            datetime(qdate.year(), qdate.month(), qdate.day()),
            round(self._amount.value(), 2),
            self._description.text().strip(),
            self._merchant.text().strip(),
            self._notes.text().strip(),
        )


# ── Page ───────────────────────────────────────────────────────────────────────

@dataclass
class _Anchor:
    """Where the user was in the list, so that a rebuild can bring the user back to the same transactions.

    Attributes
    ----------
    ids : list
        The ids of the rows, in the order the list had.
    row : int
        The row at the top of the view.
    offset : int
        How far into that row the view starts, in pixels.
    heights : dict
        The measured height of the rows that were measured, by row id (the rows keep their height after an edit).
    """

    ids: list
    row: int
    offset: int
    heights: dict


class TransactionsPage(ReloadingPage):
    """
    The transactions working view (§2 of the design spec).

    Redraws from ``ProjectManager.stateChanged``; every edit (categorize, clear, delete, import,
    auto-categorize) is a change of the project, so it is saved and can be undone.
    """

    backRequested = pyqtSignal()      # the user left a drill (the Return button)

    # A card is a whole widget tree: about 1 ms to build, and more to lay out and paint, a cost that grows with the
    # number of cards in the list. So the list keeps a window of cards: the first ``_FIRST`` when it is built, a few
    # (``_CHUNK``) more each time the view comes near an end of the window, and the cards that are far from the view
    # are dropped. The rows without a card keep their room as a blank above and a blank below the window, of the
    # measured height of each row (``_heights``) or, for a row that never had a card, the average. The scrollbar so
    # stands for the whole list: its range and its handle do not change as the user scrolls, and dragging the handle
    # anywhere moves the window to the rows there.
    _FIRST = 30
    _CHUNK = 6
    _MAX_DRAWN = 90
    _SETTLE_MS = 60       # a drag of the handle moves the window once it has stopped for this long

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
        self._shown = 0               # the window ends before this row; the rows from it on are the blank below
        self._lo = 0                  # the first row that has a card; the rows before it are the blank above
        self._heights: dict[int, int] = {}      # the measured height of each row that had a card
        self._height_sum = 0
        self._avg = 60.0              # a guess for the rows that never had a card, then the mean of the measured ones
        self._top = QWidget()         # the blank above the window (replaced with the list)
        self._bottom = QWidget()      # the blank below it
        self._show_account = False
        self._settle = QTimer(self)
        self._settle.setSingleShot(True)
        self._settle.setInterval(self._SETTLE_MS)
        self._settle.timeout.connect(self._on_settled)
        self._pending_value: Optional[int] = None     # where to put the scrollbar once the layout has its new range
        self._top_next = False                        # the next rebuild starts from the top (another project)
        self._cards: list[TransactionCard] = []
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

        # self.setStyleSheet(f"background: {p.main_bg};")

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ── Filter panel (animated slide + fade) ─────────────────────────────
        self._panel = FilterPanel()
        self._panel.changed.connect(self._apply)
        self._panel.applied.connect(self._request_reload)      # another page changed the shared filter
        root.addWidget(self._panel)
        panel_fx = QGraphicsOpacityEffect(self._panel)
        panel_fx.setOpacity(1.0)
        self._panel.setGraphicsEffect(panel_fx)
        self._panel_fx = panel_fx
        self._panel_anim: Optional[QAbstractAnimation] = None

        # ── Content column ───────────────────────────────────────────────────
        content = QWidget()
        # content.setStyleSheet("background: transparent;")
        column = QVBoxLayout(content)
        column.setContentsMargins(s.spacing_lg, s.spacing_md, s.spacing_lg, s.spacing_md)
        column.setSpacing(s.spacing_sm)
        root.addWidget(content, stretch=1)

        # Topbar
        topbar = QHBoxLayout()
        topbar.setSpacing(s.spacing_sm)

        self._filter_toggle = QToolButton()
        self._filter_toggle.setProperty("role", "tool")
        self._filter_toggle.setIcon(painted_icon("funnel", p.text_muted))
        self._filter_toggle.setIconSize(QSize(s.icon_sm, s.icon_sm))
        self._filter_toggle.setCheckable(True)
        self._filter_toggle.setChecked(True)
        self._filter_toggle.setCursor(Qt.PointingHandCursor)
        self._filter_toggle.setToolTip("Toggle filter panel")
        self._filter_toggle.toggled.connect(self._toggle_panel)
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
        auto_btn.setIcon(icons.state_tinted('magic', '#FFFFFF', '#FFFFFF'))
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

        # Card list
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        list_widget = QWidget()
        list_widget.setObjectName('txn_list')
        scroll.setStyleSheet("QScrollArea {background: transparent;}"
                             "#txn_list {background: transparent;}")
        self._list_layout = QVBoxLayout(list_widget)
        self._list_layout.setContentsMargins(0, 0, 6, 0)
        self._list_layout.setSpacing(6)
        scroll.setWidget(list_widget)
        column.addWidget(scroll, stretch=1)
        self._scroll = scroll
        scroll.verticalScrollBar().valueChanged.connect(self._on_scrolled)
        scroll.verticalScrollBar().rangeChanged.connect(self._on_scroll_range)     # the layout settles after a draw
        scroll.verticalScrollBar().sliderReleased.connect(self._on_settled)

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
        anchor = self._anchor() if keep_position else None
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

    def _anchor(self) -> Optional[_Anchor]:
        """Where the view is now, as the transaction at its top and how far into it (``None`` for an empty list)."""
        if not self._visible or not self._cards:
            return None
        value = self._scroll.verticalScrollBar().value()
        row = min(self._row_at(value), len(self._visible) - 1)
        gap = self._list_layout.spacing()
        top = self._room(0, row) + (gap if row > 0 else 0)
        return _Anchor([r.id for r in self._visible], row, max(0, value - top),
                       {self._visible[i].id: h for i, h in self._heights.items() if i < len(self._visible)})

    def _rebuild_cards(self, anchor: Optional[_Anchor] = None, keep_heights: bool = True) -> None:
        """Rebuild the cards from the rows that are visible.

        Parameters
        ----------
        anchor : _Anchor, optional
            Where the user was. The view comes back to the same transaction, or when it is gone to the next one that is
            left (else the one before it). Without it the list starts from the top.
        keep_heights : bool
            Whether the measured heights of the rows that remain are still true (not after a change of density).
        """
        host = self._list_layout.parentWidget()
        host.setUpdatesEnabled(False)       # no half-built list is painted
        try:
            self._fill_cards(anchor, keep_heights)
        finally:
            host.setUpdatesEnabled(True)

    @staticmethod
    def _surviving_row(anchor: _Anchor, row_of: dict) -> Optional[int]:
        """The new row of the anchor's transaction, else of the next one that is still listed, else of the one before."""
        for ids in (anchor.ids[anchor.row:], reversed(anchor.ids[:anchor.row])):
            for entry_id in ids:
                if entry_id in row_of:
                    return int(row_of[entry_id])
        return None

    def _fill_cards(self, anchor: Optional[_Anchor] = None, keep_heights: bool = True) -> None:
        """Replace the cards of the list by the ones of the rows that are visible, around the anchor (else from the top)."""
        bar = self._scroll.verticalScrollBar()
        clear_layout(self._list_layout)
        self._cards = []
        self._shown = self._lo = 0
        self._heights = {}
        self._height_sum = 0
        self._pending_value = None
        row_of = {r.id: i for i, r in enumerate(self._visible)}
        if anchor is not None and keep_heights:
            for entry_id, height in anchor.heights.items():
                if entry_id in row_of:
                    self._record(row_of[entry_id], height)

        self._show_account = len({r.account.id for r in self._all_rows}) > 1
        self._list_layout.setSpacing(3 if self._compact else 6)

        if not self._visible:
            hint = QLabel(
                "No project open" if self._state is None else "No matching transactions"
            )
            hint.setAlignment(Qt.AlignCenter)
            hint.setStyleSheet(
                f"color: {self._p.text_hint};"
                f" font-size: {BudgieApp.instance().typo.size_lg}pt;"
            )
            self._list_layout.addSpacing(60)
            self._list_layout.addWidget(hint)
            self._list_layout.addStretch()
            return

        self._top = QWidget()                   # first: the room of the rows above the window
        self._top.setVisible(False)
        self._list_layout.addWidget(self._top)
        self._bottom = QWidget()                # then the room of the rows below it
        self._bottom.setVisible(False)
        self._list_layout.addWidget(self._bottom)
        self._list_layout.addStretch()          # last: the cards go in between the blanks

        if not self._heights:                   # nothing measured: guess from a card of this density
            probe = self._make_card(0)
            self._avg = float(max(24, probe.sizeHint().height()))
            probe.deleteLater()

        target = None                           # where the scrollbar goes: the anchor's row, or the top
        row = None if anchor is None else self._surviving_row(anchor, row_of)
        if row is not None:
            gap = self._list_layout.spacing()
            offset = anchor.offset if anchor.ids[anchor.row] in row_of else 0       # only if it is still the same row
            target = self._room(0, row) + (gap if row > 0 else 0) + offset
            start = self._row_at(max(0, target - max(600, int(bar.pageStep() * 1.5)) // 2))
            self._lo = self._shown = max(0, min(start, len(self._visible) - self._FIRST))
        self._draw(self._FIRST)
        self._set_blanks()
        bar.blockSignals(True)
        bar.setValue(0 if target is None else target)
        bar.blockSignals(False)
        if target is not None:
            self._pending_value = target        # the layout has not run: the range may still be the old one
            QTimer.singleShot(0, self._restore_scroll)

    @pyqtSlot()
    def _restore_scroll(self) -> None:
        """Put the scrollbar where the rebuild wanted it, now that the layout has the range of the new list."""
        if self._pending_value is not None:
            bar = self._scroll.verticalScrollBar()
            bar.setValue(min(self._pending_value, bar.maximum()))
            self._pending_value = None

    def _make_card(self, index: int) -> TransactionCard:
        """The card of one visible row."""
        entry = self._visible[index]
        card = TransactionCard(entry, compact=self._compact, show_account=self._show_account)
        card.index = index
        card.pressed.connect(self._on_card_pressed)
        card.checkToggled.connect(self._on_card_checked)
        card.editRequested.connect(self._on_card_edit)
        card.categorizeRequested.connect(self._on_card_categorize)
        if entry.id in self._selected_ids:
            card.set_selected(True)
        return card

    def _draw(self, count: int) -> None:
        """Draw the next ``count`` cards after the ones that are drawn (fewer when the rows run out)."""
        stop = min(self._shown + count, len(self._visible))
        for index in range(self._shown, stop):
            card = self._make_card(index)
            self._list_layout.insertWidget(self._list_layout.count() - 2, card)      # before the lower blank and the stretch
            self._cards.append(card)
        self._shown = stop

    def _draw_above(self, count: int) -> None:
        """Draw the ``count`` rows just above the window again (fewer at the top of the list)."""
        start = max(0, self._lo - count)
        for index in range(self._lo - 1, start - 1, -1):
            card = self._make_card(index)
            self._list_layout.insertWidget(1, card)
            self._cards.insert(0, card)
        self._lo = start

    # ── The blanks and the heights ───────────────────────────────────────────

    def _record(self, row: int, height: int) -> None:
        """Remember the measured height of a row, and with it the average that stands for the rows never measured."""
        self._height_sum += height - self._heights.get(row, 0)
        self._heights[row] = height
        self._avg = self._height_sum / len(self._heights)

    def _measure(self) -> None:
        """Measure the cards. The hint is the height the layout gives a card, and it does not wait for the layout to run
        (the geometry of a card that was just added is not up to date, so positions are worked out from the heights)."""
        for card in self._cards:
            self._record(card.index, card.sizeHint().height())

    def _height_of(self, row: int) -> float:
        """The height of a row: measured, or the average when it never had a card."""
        return self._heights.get(row, self._avg)

    def _room(self, first: int, stop: int) -> int:
        """The height that the rows ``first`` to ``stop - 1`` take in the list when each is followed by the gap (the
        first one is not preceded by it: the layout puts a gap before the blank)."""
        if stop <= first:
            return 0
        gap = self._list_layout.spacing()
        return int(round(sum(self._height_of(row) for row in range(first, stop)) + gap * (stop - first - 1)))

    def _set_blanks(self) -> None:
        """Size the two blanks so that every card is where it would be if every row had a card."""
        self._top.setVisible(self._lo > 0)
        if self._lo > 0:
            self._top.setFixedHeight(self._room(0, self._lo))
        rest = len(self._visible) > self._shown
        self._bottom.setVisible(rest)
        if rest:
            self._bottom.setFixedHeight(self._room(self._shown, len(self._visible)))

    def _row_at(self, y: int) -> int:
        """The row that is at height ``y`` of the whole list, from the heights known and the average for the rest."""
        gap = self._list_layout.spacing()
        top = 0.0
        for row in range(len(self._visible)):
            top += self._height_of(row) + gap
            if top > y:
                return row
        return len(self._visible) - 1

    # ── The window ───────────────────────────────────────────────────────────

    def _drop(self, cards: list[TransactionCard]) -> None:
        """Take cards out of the list for good (their rows keep their room in a blank)."""
        for card in cards:
            self._list_layout.removeWidget(card)
            card.hide()
            card.setParent(None)
            card.deleteLater()

    def _rewindow(self, row: int) -> None:
        """Put the window at ``row``: the cards are dropped and the first batch from ``row`` is drawn."""
        self._drop(self._cards)
        self._cards = []
        row = max(0, min(row, len(self._visible) - self._FIRST))
        self._lo = self._shown = row
        self._draw(self._FIRST)

    def _adjust_window(self, settled: bool = False) -> None:
        """Keep cards where the user looks: more below or above when the view comes near an end of the window, none far
        from the view (so the list never grows heavy), and a jump of the window when the view is in a blank.

        One step is a few cards, and each step changes the layout, which asks again: a long way is covered by many short
        steps with the interface answering in between, not by one long freeze. While the handle is being dragged a
        jump waits until it has stopped (``settled``), so a fast drag does not rebuild the window at every pixel.

        Parameters
        ----------
        settled : bool
            ``True`` when the drag has stopped (or there is none): a jump may happen now.
        """
        host = self._list_layout.parentWidget()
        if not self._cards or not host.isVisible():
            return
        bar = self._scroll.verticalScrollBar()
        self._measure()
        view_top, page = bar.value(), bar.pageStep()
        view_bottom = view_top + page
        ahead = max(600, int(page * 1.5))
        gap = self._list_layout.spacing()
        window_top = self._room(0, self._lo) + gap if self._lo > 0 else 0
        window_bottom = window_top + self._room(self._lo, self._shown)
        host.setUpdatesEnabled(False)
        try:
            if view_bottom < window_top or view_top > window_bottom:           # the view is in a blank
                if bar.isSliderDown() and not settled:
                    self._settle.start()
                    return
                self._rewindow(self._row_at(max(0, view_top - ahead // 2)))
            elif self._lo > 0 and view_top - ahead <= window_top:
                self._draw_above(self._CHUNK)
                self._trim_below(view_bottom + ahead)
            elif self._shown < len(self._visible) and view_bottom + ahead >= window_bottom:
                self._draw(self._CHUNK)
                self._trim_above(view_top - ahead)
            self._set_blanks()
        finally:
            host.setUpdatesEnabled(True)

    def _trim_above(self, limit: int) -> None:
        """Drop cards that end above ``limit`` while the window is bigger than ``_MAX_DRAWN`` (their height is kept)."""
        gap = self._list_layout.spacing()
        bottom = self._room(0, self._lo) + gap if self._lo > 0 else 0       # the top of the window
        gone = 0
        while len(self._cards) - gone > self._MAX_DRAWN:
            bottom += self._height_of(self._cards[gone].index)
            if bottom >= limit:
                break
            bottom += gap
            gone += 1
        if gone:
            self._drop(self._cards[:gone])
            del self._cards[:gone]
            self._lo += gone

    def _trim_below(self, limit: int) -> None:
        """Drop cards that start below ``limit`` while the window is bigger than ``_MAX_DRAWN`` (they are drawn again)."""
        gap = self._list_layout.spacing()
        top = (self._room(0, self._lo) + gap if self._lo > 0 else 0) + self._room(self._lo, self._shown)   # the window's end
        gone = 0
        while len(self._cards) - gone > self._MAX_DRAWN:
            top -= self._height_of(self._cards[-1 - gone].index)
            if top <= limit:
                break
            top -= gap
            gone += 1
        if gone:
            self._drop(self._cards[-gone:])
            del self._cards[-gone:]
            self._shown = self._lo + len(self._cards)

    @pyqtSlot(int)
    def _on_scrolled(self, _value: int) -> None:
        self._adjust_window()

    @pyqtSlot(int, int)
    def _on_scroll_range(self, _low: int, _high: int) -> None:
        self._adjust_window()

    @pyqtSlot()
    def _on_settled(self) -> None:
        """The drag of the handle stopped (or ended): the window may move to the view."""
        self._adjust_window(settled=True)

    # =========================================================================
    # Selection
    # =========================================================================

    def _selected_rows(self) -> list[Entry]:
        return [r for r in self._visible if r.id in self._selected_ids]

    def _sync_selection_visuals(self) -> None:
        for card in self._cards:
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

    def _edit(self, change: Callable[[LedgerState], LedgerState], label: str) -> None:
        """Apply a change to the project: it is saved, can be undone, and every page redraws."""
        try:
            BudgieApp.instance().projects.apply(change, label)
        except Exception as exc:   # the ledger refuses what would break a reference
            QMessageBox.warning(self, "Cannot apply change", str(exc))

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
        self._rebuild_cards(self._anchor(), keep_heights=False)      # the cards change height, the transaction stays

    def _toggle_panel(self, visible: bool) -> None:
        """Slide + fade the filter panel in or out."""
        if self._panel_anim is not None:
            self._panel_anim.stop()

        start_w = self._panel.maximumWidth()
        end_w = FilterPanel.WIDTH if visible else 0
        self._panel.setMinimumWidth(0)

        slide = QPropertyAnimation(self._panel, b"maximumWidth")
        slide.setDuration(200)
        slide.setEasingCurve(QEasingCurve.InOutCubic)
        slide.setStartValue(start_w)
        slide.setEndValue(end_w)

        fade = QVariantAnimation()
        fade.setDuration(180)
        fade.setStartValue(float(self._panel_fx.opacity()))
        fade.setEndValue(1.0 if visible else 0.0)
        fade.valueChanged.connect(lambda v: self._panel_fx.setOpacity(float(v)))

        group = QParallelAnimationGroup(self)
        group.addAnimation(slide)
        group.addAnimation(fade)

        def _done() -> None:
            self._panel_anim = None
            if visible:
                self._panel.setFixedWidth(FilterPanel.WIDTH)
        group.finished.connect(_done)
        self._panel_anim = group
        group.start(QAbstractAnimation.DeleteWhenStopped)
