"""
budgie/gui/widgets/transaction_card.py

The card of one transaction in the Transactions list, and the small widgets it is made of (the category-type bubble, a label that elides, a dot tag, the category pill).
"""
from __future__ import annotations

from typing import Optional

from PyQt5.QtWidgets import (
    QWidget,
    QFrame,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QToolButton,
    QCheckBox,
    QSizePolicy,
)
from PyQt5.QtCore import (
    Qt, QSize, pyqtSignal,
)
from PyQt5.QtGui import QPixmap, QPainter, QColor, QFont, QFontMetrics

from budgie.gui.app import BudgieApp
from budgie.analysis.entries import Entry
from budgie.gui.style import painted_icon
from budgie.gui.logic.presentation import pill_text, source_badge
from budgie.ledger.records.categories import CategoryType


_TYPE_LETTER = {
    CategoryType.Income:   "I",
    CategoryType.Expense:  "E",
    CategoryType.Savings:  "S",
    CategoryType.Transfer: "T",
}


_bubble_cache: dict[tuple[str, int], QPixmap] = {}


def type_bubble(cat_type: Optional[CategoryType], px: int = 24) -> QPixmap:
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


class ElideLabel(QLabel):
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


class DotTag(QWidget):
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


class CategoryPill(QLabel):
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
        bubble.setPixmap(type_bubble(entry.cat_type, bubble_px))
        row1.addWidget(bubble)

        desc = ElideLabel(txn.description)
        desc.setStyleSheet(
            f"color: {p.text_primary}; font-size: {t.size_body}pt;"
        )
        row1.addWidget(desc, stretch=1)

        pill = CategoryPill(pill_text(entry), entry.is_categorized)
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
        tags: list[DotTag] = []
        if show_account:
            tags.append(DotTag(entry.account_label, p.account_color(entry.account.type.value)))
        if txn.merchant:
            tags.append(DotTag(txn.merchant, p.text_hint))
        for group in entry.groups:
            tags.append(DotTag(f"▪ {group.name}", group.color or p.text_hint))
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
