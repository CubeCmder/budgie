"""
budgie/gui/pages/dashboard_page.py

Read-only dashboard (§3 of the design spec): answers "how did this period
go?" at a glance. The numbers come from ``dashboard_data``; this module draws them.

Layout (left to right): reused filter panel | content column, where the
content column stacks the topbar (title + Auto-categorize / Re-run), a row
of four stat cards (Income, Expenses, Savings, Net), and a fixed 2-column
card grid: periodic cash-flow chart, top expense categories, recent
transactions, and categorization health. The drag-and-drop flow grid is a
later iteration per the spec — v1 uses fixed slots.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from functools import partial
from heapq import nlargest
from typing import Optional, Union

from PyQt5.QtWidgets import (
    QWidget,
    QFrame,
    QVBoxLayout,
    QHBoxLayout,
    QGridLayout,
    QLabel,
    QPushButton,
    QToolButton,
    QScrollArea,
    QSizePolicy,
    QActionGroup,
    QGraphicsOpacityEffect,
    QToolTip,
)
from PyQt5.QtCore import (
    Qt, QSize, QRectF, QPropertyAnimation, QEasingCurve,
    QParallelAnimationGroup, QVariantAnimation, QAbstractAnimation, pyqtSignal, pyqtSlot,
)
from PyQt5.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen

from budgie.analysis import measures
from budgie.gui.logic import dashboard_data as data
from budgie.gui.app import BudgieApp
from budgie.gui.widgets.menus import ShadowLessQMenu
from budgie.gui.widgets.set_line import SetLine
from budgie.gui.widgets.view_tabs import ViewTabs
from budgie.gui.logic.filter_state import scope_of
from budgie.gui.logic.money import fmt_money, fmt_money_short
from budgie.gui.logic.presentation import pill_text
from budgie.analysis.entries import CategoryView, Entry, build_entries
from budgie.gui.style import painted_icon
from budgie.gui.widgets.transparent import make_transparent
from budgie.gui.widgets.lazy import ReloadingPage
from budgie.gui.pages.transactions_page import (
    FilterPanel,
    _ElideLabel,
    _type_bubble,
)
from budgie.ledger.ids import CategoryId
from budgie.ledger.records.categories import CategoryType
from budgie.ledger.state import LedgerState


# ── Formatting ─────────────────────────────────────────────────────────────────

# ── Stat cards ─────────────────────────────────────────────────────────────────

class StatCard(QFrame):
    """One headline number (Income / Expenses / Savings / Net) with context."""

    def __init__(self, label: str, color: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("role", "card")
        app = BudgieApp.instance()
        p, t, s = app.palette, app.typo, app.sizing

        layout = QVBoxLayout(self)
        layout.setContentsMargins(s.spacing_md, 12, s.spacing_md, 12)
        layout.setSpacing(3)

        title = QLabel(label.upper())
        title.setStyleSheet(
            f"color: {p.text_hint}; font-size: {t.size_xs}pt;"
            f" font-weight: {t.weight_bold}; letter-spacing: 1.4px; border: none;"
        )
        layout.addWidget(title)

        self._value = QLabel("—")
        self._value.setStyleSheet(
            f"color: {color}; font-size: {t.size_h1 + 4}pt;"
            f" font-weight: {t.weight_bold}; border: none;"
        )
        layout.addWidget(self._value)

        self._context = QLabel("")
        self._context.setStyleSheet(
            f"color: {p.text_muted}; font-size: {t.size_sm}pt; border: none;"
        )
        layout.addWidget(self._context)

    def set_value(self, value: str, context: str) -> None:
        """Update the headline number and the muted context line below it."""
        self._value.setText(value)
        self._context.setText(context)


# ── Card chrome ────────────────────────────────────────────────────────────────

class DashboardCard(QFrame):
    """
    Shared grid-card chrome: title topbar, right-hand control slot, a thin
    divider, and a ``body`` layout for the card's content.
    """

    def __init__(self, title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("role", "card")
        app = BudgieApp.instance()
        p, t, s = app.palette, app.typo, app.sizing

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        header = QHBoxLayout()
        header.setContentsMargins(s.spacing_md, 10, 10, 8)
        self._title_lbl = QLabel(title)
        self._title_lbl.setStyleSheet(
            f"color: {p.text_primary}; font-size: {t.size_md}pt;"
            f" font-weight: {t.weight_semibold}; border: none;"
        )
        header.addWidget(self._title_lbl)
        header.addStretch()
        self._header = header
        outer.addLayout(header)

        divider = QFrame()
        divider.setFixedHeight(1)
        divider.setStyleSheet(f"background: {p.border}; border: none;")
        outer.addWidget(divider)

        body_host = QWidget()
        make_transparent(body_host)
        self.body = QVBoxLayout(body_host)
        self.body.setContentsMargins(s.spacing_md, 12, s.spacing_md, s.spacing_md)
        self.body.setSpacing(s.spacing_sm)
        outer.addWidget(body_host, stretch=1)

    def add_header_widget(self, widget: QWidget) -> None:
        """Place ``widget`` in the topbar's right-hand control slot."""
        self._header.addWidget(widget)

    def set_title(self, title: str) -> None:
        """Replace the topbar title (used by cards whose title is a path)."""
        self._title_lbl.setText(title)

    def options_button(self) -> QToolButton:
        """Create, mount, and return a gear options button for this card."""
        app = BudgieApp.instance()
        btn = QToolButton()
        btn.setProperty("role", "tool")
        btn.setIcon(app.icons.tinted("gear", app.palette.text_muted))
        btn.setIconSize(QSize(app.sizing.icon_sm, app.sizing.icon_sm))
        btn.setCursor(Qt.PointingHandCursor)
        btn.setPopupMode(QToolButton.InstantPopup)
        self.add_header_widget(btn)
        return btn


# ── Chart / meter widgets ──────────────────────────────────────────────────────

def _bar_path(x: float, y: float, w: float, h: float, radius: float) -> QPainterPath:
    """Bar silhouette: rounded top corners, square base (baseline-anchored)."""
    r = min(radius, w / 2, h)
    path = QPainterPath()
    path.moveTo(x, y + h)
    path.lineTo(x, y + r)
    path.quadTo(x, y, x + r, y)
    path.lineTo(x + w - r, y)
    path.quadTo(x + w, y, x + w, y + r)
    path.lineTo(x + w, y + h)
    path.closeSubpath()
    return path


class GroupedBarChart(QWidget):
    """
    Custom-painted grouped bar chart: income / expenses / savings per period.

    Marks follow the app's chart language: thin bars with 4px rounded tops,
    2px surface gaps within a group, recessive hairline grid, axis text in
    hint/muted ink. Hovering a period shows a tooltip with its three values.
    """

    periodClicked = pyqtSignal(int)      # the index of the period group the user clicked

    _SERIES = ("Income", "Expenses", "Savings")

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(220)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMouseTracking(True)
        self._periods: list[tuple[str, tuple[float, float, float]]] = []
        # (x0, x1, label, values) hit zones rebuilt on every paint
        self._zones: list[tuple[float, float, str, tuple[float, float, float]]] = []
        self._hover: Optional[int] = None

    def set_data(self, periods: list[tuple[str, tuple[float, float, float]]]) -> None:
        """Replace the plotted periods (``(label, (income, expenses, savings))``)."""
        self._periods = periods
        self._hover = None
        self.update()

    @staticmethod
    def _nice_max(value: float) -> float:
        """Round up to a 1/2/5 × 10^k step so gridline values read cleanly."""
        if value <= 0:
            return 1.0
        magnitude = 10 ** len(str(int(value)))
        for step in (0.1, 0.2, 0.25, 0.5, 1.0):
            if value <= magnitude * step:
                return magnitude * step
        return float(magnitude)

    # ── Painting ─────────────────────────────────────────────────────────────

    def paintEvent(self, event) -> None:
        app = BudgieApp.instance()
        p, t = app.palette, app.typo
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        axis_font = QFont(t.family, t.size_xs + 1)
        painter.setFont(axis_font)
        metrics = QFontMetrics(axis_font)

        if not self._periods:
            painter.setPen(QColor(p.text_hint))
            painter.drawText(self.rect(), Qt.AlignCenter, "No data for the current filters")
            painter.end()
            return

        margin_l, margin_r, margin_t, margin_b = 48, 8, 8, 22
        plot_w = self.width() - margin_l - margin_r
        plot_h = self.height() - margin_t - margin_b
        baseline = margin_t + plot_h

        peak = max(max(values) for _, values in self._periods)
        top = self._nice_max(peak)

        # Recessive grid: 4 hairlines + labels in hint ink; solid baseline.
        grid_pen = QColor(p.border)
        for i in range(1, 5):
            y = baseline - plot_h * i / 4
            painter.setPen(grid_pen)
            painter.drawLine(margin_l, int(y), self.width() - margin_r, int(y))
            painter.setPen(QColor(p.text_hint))
            painter.drawText(
                QRectF(0, y - 8, margin_l - 6, 16),
                Qt.AlignRight | Qt.AlignVCenter,
                fmt_money_short(top * i / 4),
            )
        painter.setPen(QColor(p.border))
        painter.drawLine(margin_l, baseline, self.width() - margin_r, baseline)

        colors = (QColor(p.income), QColor(p.expense), QColor(p.savings))
        n = len(self._periods)
        group_w = plot_w / n
        gap = 2.0                                  # surface gap between bars
        group_pad = max(2.0, group_w * 0.18)
        bar_w = min(18.0, (group_w - 2 * group_pad - 2 * gap) / 3)
        bar_w = max(2.0, bar_w)

        # Thin x labels so they never collide: draw every k-th period.
        label_w = max(metrics.width(label) for label, _ in self._periods) + 10
        step = max(1, int(label_w // group_w) + (1 if label_w % group_w else 0))

        self._zones = []
        painter.setPen(Qt.NoPen)
        for i, (label, values) in enumerate(self._periods):
            x0 = margin_l + i * group_w
            trio_w = 3 * bar_w + 2 * gap
            x = x0 + (group_w - trio_w) / 2
            for value, color in zip(values, colors):
                h = plot_h * value / top if top else 0
                if h > 0.5:
                    painter.fillPath(
                        _bar_path(x, baseline - h, bar_w, h, 4), color
                    )
                x += bar_w + gap
            self._zones.append((x0, x0 + group_w, label, values))

            if i % step == 0:
                painter.setPen(QColor(p.text_muted))
                painter.drawText(
                    QRectF(x0 - group_w, baseline + 4, group_w * 3, 16),
                    Qt.AlignHCenter | Qt.AlignTop,
                    label,
                )
                painter.setPen(Qt.NoPen)

        # Hover wash over the active period, behind nothing (bars already drawn,
        # so use a translucent overlay that reads as a highlight).
        if self._hover is not None and 0 <= self._hover < len(self._zones):
            x0, x1, *_ = self._zones[self._hover]
            wash = QColor(p.accent)
            wash.setAlpha(18)
            painter.fillRect(QRectF(x0, margin_t, x1 - x0, plot_h), wash)
        painter.end()

    # ── Hover tooltip ────────────────────────────────────────────────────────

    def mouseMoveEvent(self, event) -> None:
        x = event.pos().x()
        found: Optional[int] = None
        for i, (x0, x1, _, _) in enumerate(self._zones):
            if x0 <= x < x1:
                found = i
                break
        self.setCursor(Qt.PointingHandCursor if found is not None else Qt.ArrowCursor)
        if found != self._hover:
            self._hover = found
            self.update()
            if found is not None:
                label, values = self._zones[found][2], self._zones[found][3]
                QToolTip.showText(
                    event.globalPos(),
                    f"{label} — Income {fmt_money(values[0])} · "
                    f"Expenses {fmt_money(values[1])} · "
                    f"Savings {fmt_money(values[2])}\n"
                    f"Click to show these transactions",
                    self,
                )
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event) -> None:
        """A click on a period group reports its index."""
        if event.button() == Qt.LeftButton:
            x = event.pos().x()
            for i, (x0, x1, _, _) in enumerate(self._zones):
                if x0 <= x < x1:
                    self.periodClicked.emit(i)
                    break
        super().mousePressEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover = None
        self.update()
        QToolTip.hideText()
        super().leaveEvent(event)


class ProportionBar(QWidget):
    """Thin horizontal bar filled to a fraction; rounded at both ends."""

    def __init__(self, color: str, track: bool = False,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._color = color
        self._track = track
        self._fraction = 0.0
        self.setFixedHeight(8)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_fraction(self, fraction: float) -> None:
        """Set the filled portion (clamped to [0, 1])."""
        self._fraction = min(1.0, max(0.0, fraction))
        self.update()

    def paintEvent(self, event) -> None:
        p = BudgieApp.instance().palette
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        if self._track:
            painter.setBrush(QColor(p.main_bg))
            painter.drawRoundedRect(QRectF(0, 0, self.width(), 8), 4, 4)
        w = self.width() * self._fraction
        if w > 1:
            painter.setBrush(QColor(self._color))
            painter.drawRoundedRect(QRectF(0, 0, w, 8), 4, 4)
        painter.end()


class _ClickableRow(QWidget):
    """A row of the ranked list that can be clicked."""

    clicked = pyqtSignal()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)


class RankedBarList(QWidget):
    """Ranked category list: name, proportional bar, dollar amount per row.

    Signals
    -------
    rowClicked : pyqtSignal(object)
        The user clicked a row that has filter keys; the argument is the ``frozenset`` of keys.
    """

    rowClicked = pyqtSignal(object)

    def __init__(self, color: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._color = color
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(10)

    def set_data(self, items: list[tuple[str, float]], keys: list[frozenset] | None = None) -> None:
        """
        Rebuild the rows.

        Parameters
        ----------
        items : list[tuple[str, float]]
            ``(name, magnitude)`` pairs, already ranked largest-first; bars
            are proportional to the largest magnitude.
        keys : list[frozenset], optional
            The filter keys of each row, in the same order; a row that has some can be clicked to list its
            transactions.
        """
        while self._layout.count():
            item = self._layout.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()

        app = BudgieApp.instance()
        p, t = app.palette, app.typo
        if not items:
            hint = QLabel("No expenses in the current filters")
            hint.setStyleSheet(f"color: {p.text_hint}; border: none;")
            self._layout.addWidget(hint)
            return

        label_font = QFont(self.font())
        label_font.setPointSizeF(float(t.size_body))
        top = max(value for _, value in items) or 1.0
        for index, (name, value) in enumerate(items):
            row = _ClickableRow()
            make_transparent(row)
            if keys is not None:
                row.setCursor(Qt.PointingHandCursor)
                row.setToolTip("Show these transactions")
                row.clicked.connect(partial(self.rowClicked.emit, keys[index]))
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.setSpacing(10)

            name_lbl = QLabel(QFontMetrics(label_font).elidedText(name, Qt.ElideRight, 130))
            name_lbl.setToolTip(name)
            name_lbl.setFixedWidth(130)
            name_lbl.setStyleSheet(
                f"QLabel {{ color: {p.text_primary}; font-size: {t.size_body}pt; border: none; }}"
            )
            row_layout.addWidget(name_lbl)

            bar = ProportionBar(self._color)
            bar.set_fraction(value / top)
            row_layout.addWidget(bar, stretch=1)

            amount_lbl = QLabel(fmt_money(value))
            amount_lbl.setFixedWidth(70)
            amount_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            amount_lbl.setStyleSheet(
                f"color: {p.text_primary}; font-size: {t.size_body}pt;"
                f" font-weight: {t.weight_semibold}; border: none;"
            )
            row_layout.addWidget(amount_lbl)
            self._layout.addWidget(row)


class HealthBars(QWidget):
    """
    Categorization-source breakdown: three labeled meters (auto / manual /
    uncategorized) over a shared track, plus a chip cluster of the most
    common unmatched description strings. Manual covers both hand-assigned
    and CSV-imported categories — one protection class, one bar.
    """

    _BUCKETS = ("auto", "manual", "uncat")
    _LABELS = {
        "auto": "Auto-categorized", "manual": "Manual",
        "uncat": "Uncategorized",
    }

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        app = BudgieApp.instance()
        p, t = app.palette, app.typo
        self._colors = {
            "auto": p.income, "manual": p.accent, "uncat": p.amber,
        }

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        self._bars: dict[str, ProportionBar] = {}
        self._counts: dict[str, QLabel] = {}
        for bucket in self._BUCKETS:
            head = QHBoxLayout()
            head.setSpacing(6)
            dot = QLabel("●")
            dot.setStyleSheet(
                f"color: {self._colors[bucket]};"
                f" font-size: {t.size_xs - 1}pt; border: none;"
            )
            head.addWidget(dot)
            label = QLabel(self._LABELS[bucket])
            label.setStyleSheet(
                f"color: {p.text_primary}; font-size: {t.size_sm}pt; border: none;"
            )
            head.addWidget(label)
            head.addStretch()
            count = QLabel("—")
            count.setStyleSheet(
                f"color: {p.text_muted}; font-size: {t.size_sm}pt; border: none;"
            )
            head.addWidget(count)
            layout.addLayout(head)

            bar = ProportionBar(self._colors[bucket], track=True)
            layout.addWidget(bar)
            self._bars[bucket] = bar
            self._counts[bucket] = count

        chips_lbl = QLabel("COMMON UNMATCHED")
        chips_lbl.setStyleSheet(
            f"color: {p.text_hint}; font-size: {t.size_xs}pt;"
            f" font-weight: {t.weight_bold}; letter-spacing: 1.4px;"
            f" border: none; padding-top: 6px;"
        )
        layout.addWidget(chips_lbl)
        self._chip_row = QHBoxLayout()
        self._chip_row.setSpacing(6)
        layout.addLayout(self._chip_row)
        layout.addStretch()

    def set_data(self, counts: dict[str, int], total: int,
                 unmatched: list[tuple[str, int]]) -> None:
        """
        Update meters and chips.

        Parameters
        ----------
        counts : dict[str, int]
            Transaction count per bucket key (``auto/manual/csv/uncat``).
        total : int
            Total transactions in scope (meter denominators).
        unmatched : list[tuple[str, int]]
            Most common uncategorized ``(description, count)`` pairs.
        """
        for bucket in self._BUCKETS:
            n = counts.get(bucket, 0)
            pct = (100 * n / total) if total else 0
            self._bars[bucket].set_fraction(n / total if total else 0.0)
            self._counts[bucket].setText(f"{n} · {pct:.0f}%")

        while self._chip_row.count():
            item = self._chip_row.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        app = BudgieApp.instance()
        if not unmatched:
            none_lbl = QLabel("None — everything matched")
            none_lbl.setStyleSheet(
                f"color: {app.palette.text_hint};"
                f" font-size: {app.typo.size_sm}pt; border: none;"
            )
            self._chip_row.addWidget(none_lbl)
        for text, n in unmatched:
            chip = QLabel(f"{text[:24]} ×{n}" if n > 1 else text[:24])
            chip.setProperty("role", "pill")
            self._chip_row.addWidget(chip)
        self._chip_row.addStretch()


class RecentList(QWidget):
    """Minimal read-only list of the most recent transactions."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(10)

    def set_data(self, rows: list[Entry]) -> None:
        """Rebuild the list from the given rows (already newest-first)."""
        while self._layout.count():
            item = self._layout.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()

        app = BudgieApp.instance()
        p, t = app.palette, app.typo
        if not rows:
            hint = QLabel("No transactions in the current filters")
            hint.setStyleSheet(f"color: {p.text_hint}; border: none;")
            self._layout.addWidget(hint)
            return

        for entry in rows:
            txn = entry.txn
            line = QWidget()
            make_transparent(line)
            line_layout = QHBoxLayout(line)
            line_layout.setContentsMargins(0, 0, 0, 0)
            line_layout.setSpacing(10)

            bubble = QLabel()
            bubble.setPixmap(_type_bubble(entry.cat_type, 20))
            line_layout.addWidget(bubble)

            label = QLabel(pill_text(entry))
            style = (
                f"color: {p.text_primary}; font-size: {t.size_body}pt; border: none;"
            )
            if not entry.is_categorized:
                style = (
                    f"color: {p.text_hint}; font-style: italic;"
                    f" font-size: {t.size_body}pt; border: none;"
                )
            label.setStyleSheet(style)
            line_layout.addWidget(label, stretch=1)

            date_lbl = QLabel(txn.date.strftime("%b %d"))
            date_lbl.setStyleSheet(
                f"color: {p.text_muted}; font-size: {t.size_sm}pt; border: none;"
            )
            line_layout.addWidget(date_lbl)

            sign = "-" if txn.amount < 0 else "+"
            amount_lbl = QLabel(f"{sign}${abs(txn.amount):,.2f}")
            amount_lbl.setFixedWidth(84)
            amount_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            amount_lbl.setStyleSheet(
                f"color: {p.signed_amount_color(float(txn.amount))};"
                f" font-size: {t.size_body}pt;"
                f" font-weight: {t.weight_bold}; border: none;"
            )
            line_layout.addWidget(amount_lbl)
            self._layout.addWidget(line)
        self._layout.addStretch()


# ── Category breakdown pie ─────────────────────────────────────────────────────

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
                ink = "#FFFFFF" if color.lightnessF() < 0.62 else p.text_primary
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

        name = _ElideLabel(s.label)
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


class CategoryPieCard(DashboardCard):
    """
    Navigable category-breakdown donut (dashboard grid card).

    The root level shows the distribution of one ``CategoryType`` (Expense
    by default; the gear menu switches it) across its non-zero categories.
    Clicking a category slice drills into its subcategory breakdown, where
    every slice is a tone of the parent's color; a back button walks up.
    Leaf clicks and the header's "View transactions" link jump to the
    Transactions page scoped to the slice / current view.

    Signals
    -------
    showTransactions : pyqtSignal(object)
        Set of category filter keys (``_category_key`` vocabulary) for the
        Transactions page.
    """

    showTransactions = pyqtSignal(object)

    _MAX_SLICES = 8    # beyond this, the smallest wedges fold into "Other"

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("Expense breakdown", parent)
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

    def set_rows(self, rows: list[Entry], view: CategoryView) -> None:
        """Feed the filtered rows; the card re-aggregates its current level."""
        self._rows = rows
        self._view = view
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

        while self._legend.count():
            item = self._legend.takeAt(0)
            widget = item.widget()
            if widget is not None:
                # Detach before deleteLater so stale rows can't paint over
                # the rebuilt legend while deferred deletion is pending.
                widget.setParent(None)
                widget.deleteLater()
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
            self.showTransactions.emit(set(s.filter_keys))

    def _go_up(self) -> None:
        self._drilled = None
        self._rebuild()

    def _set_root(self, cat_type: CategoryType) -> None:
        self._root_type = cat_type
        self._drilled = None
        self._rebuild()

    def _view_transactions(self) -> None:
        """Header link: open Transactions scoped to everything on screen."""
        keys = set().union(*(s.filter_keys for s in self._slices)) \
            if self._slices else set()
        if keys:
            self.showTransactions.emit(keys)


# ── Page ───────────────────────────────────────────────────────────────────────

class DashboardPage(ReloadingPage):
    """
    The read-only dashboard view (§3 of the design spec).

    Redraws from ``ProjectManager.stateChanged``. The reused
    ``FilterPanel`` scopes every stat card and grid card at once.

    Signals
    -------
    viewTransactions : pyqtSignal()
        Emitted by the Recent card's "View all" link; the main window
        switches to the Transactions page.
    showTransactionsFor : pyqtSignal(object)
        Set of category filter keys relayed from the breakdown pie; the
        main window switches to the Transactions page scoped to them.
    """

    viewTransactions = pyqtSignal()
    showTransactionsFor = pyqtSignal(object)
    showTransactionsInPeriod = pyqtSignal(object, object)      # first and last day (dates) of a clicked period

    _TOP_N_CHOICES = (5, 8, 10)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        app = BudgieApp.instance()
        p = app.palette
        t = app.typo
        s = app.sizing
        self._p = p

        self._state: Optional[LedgerState] = None
        self._view: Optional[CategoryView] = None
        self._all_rows: list[Entry] = []
        self._visible: list[Entry] = []
        self._period_mode = "monthly"
        self._period_bounds: list[tuple[date, date]] = []      # the dates of each group of the chart
        self._top_n = 5

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ── Filter panel (same dimensions as Transactions) ───────────────────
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
        self._filter_toggle.setToolTip("Toggle filter panel (the arrow: saved filters)")
        self._filter_toggle.setPopupMode(QToolButton.MenuButtonPopup)
        self._filter_toggle.setMenu(self._panel.saved_menu)
        self._filter_toggle.toggled.connect(self._toggle_panel)
        topbar.addWidget(self._filter_toggle, alignment=Qt.AlignTop)

        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        self._tabs = ViewTabs("overview")      # the title: switches to the transactions of the same set
        title_box.addWidget(self._tabs)
        self._subtitle = QLabel("No project open")
        self._subtitle.setProperty("role", "page-subtitle")
        title_box.addWidget(self._subtitle)
        topbar.addLayout(title_box)
        topbar.addStretch()

        auto_btn = QPushButton("Auto-categorize")
        auto_btn.setProperty("role", "primary")
        auto_btn.setCursor(Qt.PointingHandCursor)
        auto_btn.setIcon(app.icons.state_tinted("magic", "#FFFFFF", "#FFFFFF"))
        auto_btn.setToolTip("Preview and apply automatic categorization")
        auto_btn.clicked.connect(self._auto_categorize)
        topbar.addWidget(auto_btn, alignment=Qt.AlignTop)

        rerun_btn = QPushButton("Re-run")
        rerun_btn.setCursor(Qt.PointingHandCursor)
        rerun_btn.setIcon(app.icons.tinted("refresh", p.text_muted))
        rerun_btn.setToolTip("Reload data and recompute every card")
        rerun_btn.clicked.connect(self._reload)
        topbar.addWidget(rerun_btn, alignment=Qt.AlignTop)

        column.addLayout(topbar)

        self._set_line = SetLine()      # what the filter lets through, and what it adds up to
        column.addWidget(self._set_line)

        # Scrollable body: stat row + card grid
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body = QWidget()
        body.setObjectName("dash_body")
        scroll.setStyleSheet(
            "QScrollArea {background: transparent;}"
            "#dash_body {background: transparent;}"
        )
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(0, s.spacing_sm, 6, 0)
        body_layout.setSpacing(s.spacing_md)
        scroll.setWidget(body)
        column.addWidget(scroll, stretch=1)

        # Stat cards: Income, Expenses, Savings, Net (near-black — it can
        # move either direction, so it carries no fixed semantic color).
        stat_row = QHBoxLayout()
        stat_row.setSpacing(s.spacing_md)
        self._stat_income = StatCard("Income", p.income)
        self._stat_expenses = StatCard("Expenses", p.expense)
        self._stat_savings = StatCard("Savings", p.savings)
        self._stat_net = StatCard("Net", p.text_primary)
        for card in (self._stat_income, self._stat_expenses,
                     self._stat_savings, self._stat_net):
            stat_row.addWidget(card, stretch=1)
        body_layout.addLayout(stat_row)

        # Card grid (fixed slots for v1; flow layout is a later iteration)
        grid = QGridLayout()
        grid.setSpacing(s.spacing_md)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)

        grid.addWidget(self._build_chart_card(), 0, 0, 1, 2)
        grid.addWidget(self._build_pie_card(), 1, 0, 1, 2)
        grid.addWidget(self._build_top_card(), 2, 0)
        grid.addWidget(self._build_recent_card(), 2, 1)
        grid.addWidget(self._build_health_card(), 3, 0, 1, 2)
        body_layout.addLayout(grid)
        body_layout.addStretch()

        app.projects.projectChanged.connect(self._request_reload)
        app.projects.stateChanged.connect(self._request_reload)
        self._reload()

    # =========================================================================
    # Card builders
    # =========================================================================

    def _build_chart_card(self) -> DashboardCard:
        """Periodic cash-flow chart with a periodization options menu."""
        app = BudgieApp.instance()
        p, t = app.palette, app.typo
        card = DashboardCard("Cash flow")

        options = card.options_button()
        options.setToolTip("Periodization")
        menu = ShadowLessQMenu(options)
        group = QActionGroup(menu)
        group.setExclusive(True)
        for key, label in data.PERIOD_MODES:
            action = menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(key == self._period_mode)
            action.triggered.connect(lambda _, k=key: self._set_period_mode(k))
            group.addAction(action)
        options.setMenu(menu)

        # Legend: three fixed series, identity carried by dot + label
        # (text stays in muted ink, never the series color).
        legend = QHBoxLayout()
        legend.setSpacing(14)
        for name, color in (("Income", p.income), ("Expenses", p.expense),
                            ("Savings", p.savings)):
            item = QHBoxLayout()
            item.setSpacing(5)
            dot = QLabel("●")
            dot.setStyleSheet(
                f"color: {color}; font-size: {t.size_xs - 1}pt; border: none;"
            )
            item.addWidget(dot)
            lbl = QLabel(name)
            lbl.setStyleSheet(
                f"color: {p.text_muted}; font-size: {t.size_sm}pt; border: none;"
            )
            item.addWidget(lbl)
            legend.addLayout(item)
        legend.addStretch()
        card.body.addLayout(legend)

        self._chart = GroupedBarChart()
        self._chart.periodClicked.connect(self._on_period_clicked)
        card.body.addWidget(self._chart, stretch=1)
        return card

    def _build_pie_card(self) -> CategoryPieCard:
        """Navigable category-breakdown donut under the cash-flow chart."""
        self._pie_card = CategoryPieCard()
        self._pie_card.showTransactions.connect(self.showTransactionsFor)
        return self._pie_card

    def _build_top_card(self) -> DashboardCard:
        """Top expense categories with a count options menu."""
        card = DashboardCard("Top expense categories")
        options = card.options_button()
        options.setToolTip("How many categories to show")
        menu = ShadowLessQMenu(options)
        group = QActionGroup(menu)
        group.setExclusive(True)
        for n in self._TOP_N_CHOICES:
            action = menu.addAction(f"Top {n}")
            action.setCheckable(True)
            action.setChecked(n == self._top_n)
            action.triggered.connect(lambda _, k=n: self._set_top_n(k))
            group.addAction(action)
        options.setMenu(menu)

        self._top_list = RankedBarList(BudgieApp.instance().palette.expense)
        self._top_list.rowClicked.connect(self.showTransactionsFor)
        card.body.addWidget(self._top_list)
        card.body.addStretch()
        return card

    def _build_recent_card(self) -> DashboardCard:
        """Recent transactions with a "View all" pass-through link."""
        card = DashboardCard("Recent transactions")
        view_all = QPushButton("View all →")
        view_all.setProperty("role", "ghost")
        view_all.setCursor(Qt.PointingHandCursor)
        view_all.clicked.connect(self.viewTransactions.emit)
        card.add_header_widget(view_all)

        self._recent_list = RecentList()
        card.body.addWidget(self._recent_list)
        return card

    def _build_health_card(self) -> DashboardCard:
        """Categorization-source breakdown meters and unmatched chips."""
        card = DashboardCard("Categorization health")
        self._health = HealthBars()
        card.body.addWidget(self._health)
        return card

    # =========================================================================
    # Data loading
    # =========================================================================

    @pyqtSlot()
    def _reload(self) -> None:
        """Rebuild the row model and filter-panel data from the project's current ledger."""
        self._state = BudgieApp.instance().projects.state
        if self._state is None:
            self._all_rows, self._view = [], None
        else:
            self._all_rows = build_entries(self._state)
            self._view = CategoryView(self._state)
        persons = sorted(self._state.persons.values(), key=lambda person: person.name.lower()) if self._state else []
        groups = self._view.groups() if self._view else []
        self._panel.blockSignals(True)
        self._panel.set_data(self._all_rows, persons, groups, list(self._state.accounts.values()) if self._state else [],
                              list(self._state.groups.values()) if self._state else [])
        self._panel.blockSignals(False)
        self._apply()

    # =========================================================================
    # Aggregation / card refresh
    # =========================================================================

    def _apply(self) -> None:
        """Re-filter and recompute every stat card and grid card."""
        scope = scope_of(self._panel.state())
        self._visible = scope.select(self._all_rows)
        self._set_line.set_entries(self._visible, len(self._all_rows))
        self._update_subtitle()
        self._update_stats()
        self._draw_chart()
        if self._view is not None:
            self._pie_card.set_rows(self._visible, self._view)
        self._update_top_categories()
        self._recent_list.set_data(nlargest(5, self._visible, key=lambda r: r.txn.date))
        self._update_health()

    def _update_subtitle(self) -> None:
        if self._state is None:
            self._subtitle.setText("No project open")
            return
        total, pct = measures.categorized_share(self._visible)
        text = f"{total} transactions · {pct:.0f}% categorized"
        self._subtitle.setText(text)

    def focus_group(self, group_id) -> None:
        """Show only one group, with every other filter cleared.

        Parameters
        ----------
        group_id : GroupId
            The group; the page must already know it (it is shown first, so a stale page has caught up).
        """
        self._panel.focus_group(group_id)

    def _update_stats(self) -> None:
        totals = measures.flow_totals(self._visible)
        sums, counts = totals.sums, totals.counts
        accounts = {r.account.id for r in self._visible}

        self._stat_income.set_value(
            fmt_money(sums[CategoryType.Income]),
            f"{counts[CategoryType.Income]} transactions",
        )
        self._stat_expenses.set_value(
            fmt_money(sums[CategoryType.Expense]),
            f"{counts[CategoryType.Expense]} transactions",
        )
        self._stat_savings.set_value(
            fmt_money(sums[CategoryType.Savings]),
            f"{counts[CategoryType.Savings]} transactions",
        )
        plural = "account" if len(accounts) == 1 else "accounts"
        self._stat_net.set_value(
            fmt_money(totals.net, signed=True),
            f"income − expenses · {len(accounts)} {plural}",
        )

    def _update_top_categories(self) -> None:
        """Rank expense magnitudes rolled up to category granularity."""
        top = data.top_expense_lines(self._visible, self._top_n, self._view) if self._view is not None else []
        self._top_list.set_data([(name, value) for name, value, _ in top], [keys for _, _, keys in top])

    def _update_health(self) -> None:
        result = measures.health(self._visible)
        self._health.set_data(result.counts, len(self._visible), result.unmatched)

    # =========================================================================
    # Actions
    # =========================================================================

    def _auto_categorize(self) -> None:
        """Preview the categorizer's changes; apply only after confirmation."""
        if self._state is None:
            return
        # Imported here to keep page start-up light.
        from budgie.gui.dialogs.categorize_preview import auto_categorize
        def applied(changed: int) -> None:
            base = self._subtitle.text().split("  —")[0]
            self._subtitle.setText(f"{base}  — auto-categorized {changed} transaction(s)")
        auto_categorize(self.window(), applied)

    # =========================================================================
    # View toggles
    # =========================================================================

    def _set_period_mode(self, mode: str) -> None:
        self._period_mode = mode
        self._draw_chart()

    def _draw_chart(self) -> None:
        """Plot the periods of the set, and keep the dates of each group for a click."""
        self._chart.set_data(data.periodize(self._visible, self._period_mode))
        self._period_bounds = data.period_bounds(self._visible, self._period_mode)

    @pyqtSlot(int)
    def _on_period_clicked(self, index: int) -> None:
        """A group of the chart was clicked: list the transactions of that period."""
        if 0 <= index < len(self._period_bounds):
            self.showTransactionsInPeriod.emit(*self._period_bounds[index])

    def _set_top_n(self, n: int) -> None:
        self._top_n = n
        self._update_top_categories()

    def _toggle_panel(self, visible: bool) -> None:
        """Slide + fade the filter panel in or out (same motion as Transactions)."""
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
