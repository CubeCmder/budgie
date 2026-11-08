"""
budgie/gui/widgets/category_pie.py

The pie card of the Overview: the pie chart with its legend, the colours of the categories and the navigation down and up the category levels.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

from PyQt5.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QToolButton,
    QSizePolicy,
    QActionGroup,
    QToolTip,
)
from PyQt5.QtCore import (
    Qt, QSize, QRectF, pyqtSignal,
)
from PyQt5.QtGui import QColor, QFont, QPainter, QPainterPath, QPen

from budgie.gui.logic import dashboard_data as data
from budgie.gui.logic.card_registry import card_info
from budgie.gui.app import BudgieApp
from budgie.gui.widgets.overview_card import CardContext, OverviewCard
from budgie.gui.widgets.menus import ShadowLessQMenu
from budgie.gui.widgets.layouts import clear_layout
from budgie.gui.logic.money import fmt_money
from budgie.analysis.entries import CategoryView, Entry
from budgie.gui.style import painted_icon
from budgie.gui.widgets.transparent import make_transparent
from budgie.gui.widgets.transaction_card import ElideLabel
from budgie.ledger.ids import CategoryId
from budgie.ledger.records.categories import CategoryType


def _category_color(cat_id: CategoryId) -> str:
    """
    Deterministic base color for a category.

    Hue advances by the golden angle on the category id so colors stay
    stable across sessions and well-spread across the wheel; lightness
    steps through three levels so adjacent hues also differ in tone
    (secondary separation for color-vision deficiencies — the legend's
    text labels carry identity regardless).

    Parameters
    ----------
    cat_id : CategoryId
        The category's id (a UUID, so the hue is stable across sessions).

    Returns
    -------
    str
        Hex color string.
    """
    n = cat_id.int % 1_000_003
    hue = (n * 137.508) % 360 / 360
    lightness = (0.42, 0.54, 0.62)[n % 3]
    return QColor.fromHslF(hue, 0.52, lightness).name()


def _subcategory_tone(base: str, index: int, count: int) -> str:
    """
    Tone of the parent category's color for one subcategory.

    Keeps the parent hue and saturation, spreading lightness across the
    siblings so the family reads as shades of one color.

    Parameters
    ----------
    base : str
        The parent category's hex color.
    index : int
        The subcategory's stable position among its siblings.
    count : int
        Total sibling count.

    Returns
    -------
    str
        Hex color string.
    """
    h, s, _, _ = QColor(base).getHslF()
    lightness = 0.5 if count <= 1 else 0.36 + 0.32 * index / (count - 1)
    return QColor.fromHslF(max(0.0, h), s, lightness).name()


def _direct_tone(base: str) -> str:
    """Washed-out variant of ``base`` for a "directly assigned" slice."""
    h, s, _, _ = QColor(base).getHslF()
    return QColor.fromHslF(max(0.0, h), s * 0.3, 0.72).name()


@dataclass
class PieSlice:
    """One wedge of the category breakdown pie: what ``dashboard_data`` plots, plus its colour."""
    key: object            # navigation key ("cat", id) / ("sub", id) / "uncat" / …
    label: str
    value: float           # magnitude plotted
    count: int             # transactions behind the wedge
    color: str
    drillable: bool        # click drills down instead of jumping to Transactions
    filter_keys: frozenset # Transactions-page filter keys for this wedge


def _colored(slices: list, drilled: Optional[CategoryId]) -> list[PieSlice]:
    """Give each wedge its colour: a hue per category, tones of it for the subcategories."""
    p = BudgieApp.instance().palette
    base = _category_color(drilled) if drilled is not None else p.text_hint
    result = []
    for s in slices:
        kind = s.key if isinstance(s.key, str) else s.key[0]
        if kind == "other":
            color = p.text_hint
        elif kind == "uncat":
            color = p.amber
        elif kind == "type":
            color = p.text_muted
        elif kind == "cat":
            color = _category_color(s.key[1])
        elif kind == "sub":
            color = _subcategory_tone(base, s.tone_index, s.tone_count)
        else:   # "direct"
            color = _direct_tone(base)
        result.append(PieSlice(s.key, s.label, s.value, s.count, color, s.drillable, s.filter_keys))
    return result


class PieChart(QWidget):
    """
    Custom-painted donut chart.

    Slices are separated by a 2px surface gap, direct-labeled with their
    percentage when wide enough, and the hole carries the level total.
    Hovering lifts a slice slightly and shows a detail tooltip; clicking
    emits ``sliceClicked`` with the slice index.
    """

    sliceClicked = pyqtSignal(int)

    _HOLE = 0.55       # inner radius as a fraction of the outer
    _HOVER_BUMP = 4    # px of outward lift on the hovered slice

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(240)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMouseTracking(True)
        self._slices: list[PieSlice] = []
        self._empty_text = "No data for the current filters"
        self._hover: Optional[int] = None

    def set_slices(self, slices: list[PieSlice], empty_text: str) -> None:
        """Replace the plotted slices; ``empty_text`` shows when none exist."""
        self._slices = slices
        self._empty_text = empty_text
        self._hover = None
        self.update()

    # ── Geometry ─────────────────────────────────────────────────────────────

    def _geometry(self) -> tuple[float, float, float, float]:
        """Return ``(cx, cy, r_out, r_in)`` for the current widget size."""
        cx, cy = self.width() / 2, self.height() / 2
        r_out = min(self.width(), self.height()) / 2 - self._HOVER_BUMP - 6
        return cx, cy, max(10.0, r_out), max(6.0, r_out * self._HOLE)

    def _slice_at(self, pos) -> Optional[int]:
        """Index of the slice under ``pos``, or ``None``."""
        if not self._slices:
            return None
        cx, cy, r_out, r_in = self._geometry()
        dx, dy = pos.x() - cx, pos.y() - cy
        radius = math.hypot(dx, dy)
        if not (r_in <= radius <= r_out + self._HOVER_BUMP):
            return None
        # Fraction of the wheel, clockwise from 12 o'clock (y axis points down).
        angle = math.degrees(math.atan2(-dy, dx))
        frac = ((90 - angle) % 360) / 360
        total = sum(s.value for s in self._slices)
        cumulative = 0.0
        for i, s in enumerate(self._slices):
            cumulative += s.value / total
            if frac < cumulative:
                return i
        return len(self._slices) - 1

    # ── Painting ─────────────────────────────────────────────────────────────

    def paintEvent(self, event) -> None:
        app = BudgieApp.instance()
        p, t = app.palette, app.typo
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        if not self._slices:
            painter.setFont(QFont(t.family, t.size_body))
            painter.setPen(QColor(p.text_hint))
            painter.drawText(self.rect(), Qt.AlignCenter, self._empty_text)
            painter.end()
            return

        cx, cy, r_out, r_in = self._geometry()
        total = sum(s.value for s in self._slices)
        gap_pen = QPen(QColor(p.surface), 2)

        a0 = 90.0   # Qt arc angles: degrees counterclockwise from 3 o'clock
        label_font = QFont(t.family, t.size_xs + 1)
        label_font.setWeight(QFont.DemiBold)
        for i, s in enumerate(self._slices):
            span = 360.0 * s.value / total
            ro = r_out + (self._HOVER_BUMP if i == self._hover else 0)
            outer = QRectF(cx - ro, cy - ro, 2 * ro, 2 * ro)
            inner = QRectF(cx - r_in, cy - r_in, 2 * r_in, 2 * r_in)

            path = QPainterPath()
            path.arcMoveTo(outer, a0)
            path.arcTo(outer, a0, -span)
            path.arcTo(inner, a0 - span, span)
            path.closeSubpath()

            color = QColor(s.color)
            if i == self._hover:
                color = color.lighter(112)
            painter.setPen(gap_pen)
            painter.setBrush(color)
            painter.drawPath(path)

            # Direct % label on slices wide enough to hold it; ink flips to
            # dark on light tones so it stays readable on every shade.
            if span >= 30:
                mid = math.radians(a0 - span / 2)
                mr = (ro + r_in) / 2
                lx, ly = cx + mr * math.cos(mid), cy - mr * math.sin(mid)
                painter.setFont(label_font)
                ink = p.on_accent if color.lightnessF() < 0.62 else p.text_primary
                painter.setPen(QColor(ink))
                painter.drawText(
                    QRectF(lx - 24, ly - 8, 48, 16), Qt.AlignCenter,
                    f"{100 * s.value / total:.0f}%",
                )
            a0 -= span

        # Hole: level total + transaction count.
        count = sum(s.count for s in self._slices)
        total_font = QFont(t.family, t.size_h2)
        total_font.setWeight(QFont.Bold)
        painter.setFont(total_font)
        painter.setPen(QColor(p.text_primary))
        painter.drawText(
            QRectF(cx - r_in, cy - 18, 2 * r_in, 20), Qt.AlignCenter,
            fmt_money(total),
        )
        painter.setFont(QFont(t.family, t.size_sm))
        painter.setPen(QColor(p.text_muted))
        painter.drawText(
            QRectF(cx - r_in, cy + 3, 2 * r_in, 16), Qt.AlignCenter,
            f"{count} txns",
        )
        painter.end()

    # ── Interaction ──────────────────────────────────────────────────────────

    def mouseMoveEvent(self, event) -> None:
        found = self._slice_at(event.pos())
        self.setCursor(Qt.PointingHandCursor if found is not None else Qt.ArrowCursor)
        if found != self._hover:
            self._hover = found
            self.update()
            if found is not None:
                s = self._slices[found]
                total = sum(sl.value for sl in self._slices)
                noun = "txn" if s.count == 1 else "txns"
                QToolTip.showText(
                    event.globalPos(),
                    f"{s.label} — {fmt_money(s.value)} · "
                    f"{100 * s.value / total:.0f}% · {s.count} {noun}",
                    self,
                )
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover = None
        self.update()
        QToolTip.hideText()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            found = self._slice_at(event.pos())
            if found is not None:
                self.sliceClicked.emit(found)
                return
        super().mousePressEvent(event)


class _LegendRow(QWidget):
    """Clickable legend row: color dot, label, amount, muted percentage."""

    clicked = pyqtSignal()

    def __init__(self, s: PieSlice, total: float,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        app = BudgieApp.instance()
        p, t = app.palette, app.typo
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Open breakdown" if s.drillable else "View transactions")

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 2, 0, 2)
        layout.setSpacing(6)

        dot = QLabel("●")
        dot.setStyleSheet(
            f"color: {s.color}; font-size: {t.size_xs - 1}pt; border: none;"
        )
        layout.addWidget(dot)

        name = ElideLabel(s.label)
        name.setStyleSheet(
            f"color: {p.text_primary}; font-size: {t.size_sm}pt; border: none;"
        )
        layout.addWidget(name, stretch=1)

        amount = QLabel(fmt_money(s.value))
        amount.setStyleSheet(
            f"color: {p.text_primary}; font-size: {t.size_sm}pt;"
            f" font-weight: {t.weight_semibold}; border: none;"
        )
        layout.addWidget(amount)

        pct = QLabel(f"{100 * s.value / total:.0f}%")
        pct.setFixedWidth(32)
        pct.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        pct.setStyleSheet(
            f"color: {p.text_muted}; font-size: {t.size_sm}pt; border: none;"
        )
        layout.addWidget(pct)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self.clicked.emit()
            return
        super().mousePressEvent(event)


class CategoryPieCard(OverviewCard):
    """
    Navigable category-breakdown donut (dashboard grid card).

    The root level shows the distribution of one ``CategoryType`` (Expense
    by default; the gear menu switches it) across its non-zero categories.
    Clicking a category slice drills into its subcategory breakdown, where
    every slice is a tone of the parent's color; a back button walks up.
    A click on a slice that cannot be opened (a subcategory, "Directly assigned") shows what that slice is, and the
    header's "View transactions" link shows everything on screen, the whole category when drilled.

    It reports through ``showCategories`` (a set of category filter keys, the ``_category_key`` vocabulary).
    """

    info = card_info("category_breakdown")
    _MAX_SLICES = 8    # beyond this, the smallest wedges fold into "Other"

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("Expense breakdown", parent)       # the title follows the bucket and the drill from here on
        app = BudgieApp.instance()
        p, s = app.palette, app.sizing

        self._rows: list[Entry] = []
        self._view: Optional[CategoryView] = None
        self._root_type = CategoryType.Expense
        # (category id, category name) while drilled into one category
        self._drilled: Optional[tuple[CategoryId, str]] = None
        self._slices: list[PieSlice] = []

        # Back button sits left of the title; hidden at the root level.
        self._back_btn = QToolButton()
        self._back_btn.setProperty("role", "tool")
        self._back_btn.setIcon(painted_icon("chevrons_left", p.text_muted))
        self._back_btn.setIconSize(QSize(s.icon_sm, s.icon_sm))
        self._back_btn.setCursor(Qt.PointingHandCursor)
        self._back_btn.clicked.connect(self._go_up)
        self._back_btn.hide()
        self._header.insertWidget(0, self._back_btn)

        view_btn = QPushButton("View transactions →")
        view_btn.setProperty("role", "ghost")
        view_btn.setCursor(Qt.PointingHandCursor)
        view_btn.setToolTip("Open the Transactions page scoped to this view")
        view_btn.clicked.connect(self._view_transactions)
        self.add_header_widget(view_btn)

        options = self.options_button()
        options.setToolTip("Breakdown root")
        menu = ShadowLessQMenu(options)
        group = QActionGroup(menu)
        group.setExclusive(True)
        for cat_type in CategoryType:
            action = menu.addAction(cat_type.value)
            action.setCheckable(True)
            action.setChecked(cat_type == self._root_type)
            action.triggered.connect(lambda _, ct=cat_type: self._set_root(ct))
            group.addAction(action)
        options.setMenu(menu)

        body_row = QHBoxLayout()
        body_row.setSpacing(s.spacing_md)
        self._chart = PieChart()
        self._chart.sliceClicked.connect(self._on_slice)
        body_row.addWidget(self._chart, stretch=1)

        legend_host = QWidget()
        legend_host.setFixedWidth(230)
        make_transparent(legend_host)
        self._legend = QVBoxLayout(legend_host)
        self._legend.setContentsMargins(0, 0, 0, 0)
        self._legend.setSpacing(2)
        body_row.addWidget(legend_host, alignment=Qt.AlignVCenter)
        self.body.addLayout(body_row)

    # =========================================================================
    # Data
    # =========================================================================

    def refresh(self, context: CardContext) -> None:
        """Feed the filtered rows; the card re-aggregates its current level."""
        self._rows = context.entries
        self._view = context.view
        self._rebuild()

    def _rebuild(self) -> None:
        """Re-aggregate the current level and refresh chart, legend, title."""
        if self._view is None:
            raw = []
        elif self._drilled:
            raw = data.drilled_slices(self._rows, self._root_type, self._drilled[0], self._view)
        else:
            raw = data.root_slices(self._rows, self._root_type, self._view)
        # The smallest wedges fold into a single "Other" so the wheel never
        # exceeds a readable slice count (a 9th hue is never generated).
        slices = _colored(data.fold_small(raw, self._MAX_SLICES), self._drilled[0] if self._drilled else None)
        self._slices = slices

        if self._drilled:
            title = f"{self._root_type.value} › {self._drilled[1]}"
            empty = f"No transactions for {self._drilled[1]} in the current filters"
        else:
            title = f"{self._root_type.value} breakdown"
            empty = "No data for the current filters"
        self.set_title(title)
        self._back_btn.setVisible(self._drilled is not None)
        self._back_btn.setToolTip(f"Back to {self._root_type.value} breakdown")
        self._chart.set_slices(slices, empty)

        clear_layout(self._legend)
        total = sum(s.value for s in slices)
        for i, s in enumerate(slices):
            row = _LegendRow(s, total)
            row.clicked.connect(lambda i=i: self._on_slice(i))
            self._legend.addWidget(row)

    # =========================================================================
    # Navigation
    # =========================================================================

    def _on_slice(self, index: int) -> None:
        """Drill into a category slice; leaves jump to the Transactions page."""
        if not (0 <= index < len(self._slices)):
            return
        s = self._slices[index]
        if s.drillable:
            self._drilled = (s.key[1], s.label)
            self._rebuild()
        elif s.filter_keys:
            self.showCategories.emit(set(s.filter_keys))

    def _go_up(self) -> None:
        self._drilled = None
        self._rebuild()

    def _set_root(self, cat_type: CategoryType) -> None:
        self._root_type = cat_type
        self._drilled = None
        self._rebuild()

    def _view_transactions(self) -> None:
        """Header link: open Transactions scoped to everything on screen."""
        keys = set().union(*(s.filter_keys for s in self._slices)) if self._slices else set()
        if self._drilled:
            keys = {("cat", self._drilled[0])}       # the whole category, also the part that is too small to be a slice
        if keys:
            self.showCategories.emit(keys)
