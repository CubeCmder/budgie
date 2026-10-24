"""Menus shared by several pages."""
from __future__ import annotations

from typing import Any

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QMenu


class ShadowLessQMenu(QMenu):
    """
    QMenu subclass that disables the default drop shadow.

    This is a workaround for a Qt bug where the shadow is drawn on top of
    the menu's own background, making it look like a dark border.
    """

    def __init__(self, *args: Any) -> None:
        super().__init__(*args)
        self.setWindowFlags(Qt.Popup | Qt.WindowStaysOnTopHint | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
