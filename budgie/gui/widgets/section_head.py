"""
budgie/gui/widgets/section_head.py

The small uppercase heading that opens a section of an editor, with a hint at its right.
"""
from __future__ import annotations

from PyQt5.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout

from budgie.gui.app import BudgieApp


def section_head(layout: QVBoxLayout, title: str, hint: str = "") -> None:
    """Add a section heading to a layout.

    Parameters
    ----------
    layout : QVBoxLayout
        The layout of the editor; the heading and a small space below it are added at its end.
    title : str
        The heading; it is shown in capitals.
    hint : str
        A muted note at the right (a count, "most recent"); none by default.
    """
    app = BudgieApp.instance()
    p = app.palette
    row = QHBoxLayout()
    lbl = QLabel(title.upper())
    lbl.setStyleSheet(
        f"color: {p.text_muted}; font-size: {app.typo.size_xs + 1}pt;"
        " font-weight: 600; letter-spacing: 0.8px;"
    )
    row.addWidget(lbl)
    row.addStretch()
    if hint:
        hint_lbl = QLabel(hint)
        hint_lbl.setStyleSheet(f"color: {p.text_hint}; font-size: {app.typo.size_sm}pt;")
        row.addWidget(hint_lbl)
    layout.addLayout(row)
    layout.addSpacing(8)


__all__ = ["section_head"]
