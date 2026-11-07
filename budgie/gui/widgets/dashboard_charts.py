"""
budgie/gui/widgets/dashboard_charts.py

What the cards of the Overview draw: the grouped bar chart, the proportion bar and ranked list, the categorization health bars and the list of recent transactions.
"""
from __future__ import annotations

from collections.abc import Mapping
from functools import partial
from typing import Optional

from PyQt5.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QToolTip,
)
from PyQt5.QtCore import (
    Qt, QRectF, pyqtSignal,
)
from PyQt5.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath

from budgie.gui.app import BudgieApp
from budgie.gui.widgets.layouts import clear_layout
from budgie.gui.logic.money import fmt_money, fmt_money_short
from budgie.gui.logic.presentation import pill_text
from budgie.analysis.entries import Entry, Origin
from budgie.gui.widgets.transparent import make_transparent
from budgie.gui.widgets.transaction_card import type_bubble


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


class ClickableRow(QWidget):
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
        clear_layout(self._layout)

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
            row = ClickableRow()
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

    def set_data(self, counts: Mapping[Origin, int], total: int,
                 unmatched: list[tuple[str, int]]) -> None:
        """
        Update meters and chips.

        Parameters
        ----------
        counts : Mapping[Origin, int]
            Transaction count per origin (a bucket's key is the value of its ``Origin``).
        total : int
            Total transactions in scope (meter denominators).
        unmatched : list[tuple[str, int]]
            Most common uncategorized ``(description, count)`` pairs.
        """
        for bucket in self._BUCKETS:
            n = counts.get(Origin(bucket), 0)
            pct = (100 * n / total) if total else 0
            self._bars[bucket].set_fraction(n / total if total else 0.0)
            self._counts[bucket].setText(f"{n} · {pct:.0f}%")

        clear_layout(self._chip_row)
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
        clear_layout(self._layout)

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
            bubble.setPixmap(type_bubble(entry.cat_type, 20))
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
