"""
budgie/gui/widgets/dashboard_cards.py

The frames of the Overview: a stat card (one number with its context) and the card that holds a chart or a list, with its title bar and options slot.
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
)
from PyQt5.QtCore import (
    Qt, QSize,
)

from budgie.gui.app import BudgieApp
from budgie.gui.logic.stat_changes import StatChange, Tone
from budgie.gui.widgets.transparent import make_transparent


class StatCard(QFrame):
    """One headline number (Income / Expenses / Savings / Net) with how it moved, and context."""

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

        self._change = QLabel("")           # how the figure moved against the span before; hidden when there is none
        self._change.hide()
        layout.addWidget(self._change)

        self._context = QLabel("")
        self._context.setStyleSheet(
            f"color: {p.text_muted}; font-size: {t.size_sm}pt; border: none;"
        )
        layout.addWidget(self._context)
        layout.addStretch()                 # cards of a row are as tall as the tallest; the text stays at the top

    def set_value(self, value: str, context: str) -> None:
        """Update the headline number and the muted context line below it."""
        self._value.setText(value)
        self._context.setText(context)

    def set_change(self, change: Optional[StatChange], against: str = "") -> None:
        """Show how the figure moved: ``▲ +$100 · +10%``, green for good news, coral for bad, muted for no change.

        Parameters
        ----------
        change : Optional[StatChange]
            The change; ``None`` hides the line (nothing to compare with).
        against : str
            What the figure is compared with ("February 2026"), for the tooltip: "was $1,000 in February 2026".
        """
        if change is None:
            self._change.hide()
            return
        app = BudgieApp.instance()
        p, t = app.palette, app.typo
        color = {Tone.GOOD: p.income, Tone.BAD: p.expense, Tone.NEUTRAL: p.text_muted}[change.tone]
        self._change.setText(f"{change.arrow} {change.change}".strip())
        self._change.setToolTip(f"{change.before} in {against}")
        self._change.setStyleSheet(f"color: {color}; font-size: {t.size_sm}pt; font-weight: {t.weight_semibold};"
                                   f" border: none;")
        self._change.show()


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
