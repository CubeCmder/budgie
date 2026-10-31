"""
budgie/gui/widgets/sidebar.py

Dark navigation sidebar: project switcher on top, grouped nav items,
collapse toggle pinned at the bottom.

Supports an expanded (~190px) and a collapsed (~52px) state with a
slide + fade animation between them. The project switcher opens a light
dropdown when expanded and a flyout to the right when collapsed.
"""
from __future__ import annotations

import html
from pathlib import Path
from typing import Callable, Optional

from PyQt5.QtWidgets import (
    QWidget,
    QHBoxLayout,
    QVBoxLayout,
    QLabel,
    QPushButton,
    QFrame,
    QSizePolicy,
    QScrollArea,
    QButtonGroup,
    QGraphicsOpacityEffect,
    QFileDialog, QGridLayout, QMessageBox, QToolButton,
)
from PyQt5.QtCore import (
    Qt, QSize, QPoint, QPropertyAnimation, QEasingCurve, QParallelAnimationGroup,
    QSequentialAnimationGroup, QVariantAnimation, QAbstractAnimation,
    QEvent, QTimer, pyqtSignal, pyqtSlot,
)
from PyQt5.QtGui import (
    QIcon, QCursor, QPixmap, QPainter, QColor, QFont,
    QTransform,
)

from budgie.gui.app import BudgieApp
from budgie.gui.project_manager import FILE_FILTER, PROJECT_SUFFIX, ProjectManager
from budgie.gui.style import painted_icon as _painted_icon
from budgie.gui.widgets.layouts import clear_layout
from budgie.gui.widgets.transparent import make_transparent
from budgie.gui.dialogs.unsaved import settle_unsaved



# ── Painted glyphs ─────────────────────────────────────────────────────────────
# Vector line icons come from style.painted_icon; the project glyph below is
# the only pixmap still rendered locally.

def _project_glyph(name: str, px: int) -> QPixmap:
    """
    Render a project glyph: the project's initial in a tinted rounded square.

    Parameters
    ----------
    name : str
        Project display name; its first character becomes the glyph letter.
        The tint color is derived deterministically from the full name so a
        given project always renders the same color.
    px : int
        Logical glyph size in pixels.

    Returns
    -------
    QPixmap
        The rendered glyph, high-DPI aware.
    """
    p = BudgieApp.instance().palette
    tints = [p.income, p.savings, p.accent, p.expense, p.amber]
    has_project = bool(name) and name != "No project"
    tint = tints[sum(ord(c) for c in name) % len(tints)] if has_project else p.sidebar_hover
    letter = name[0].upper() if has_project else "+"

    scale = 2
    pixmap = QPixmap(px * scale, px * scale)
    pixmap.setDevicePixelRatio(scale)
    pixmap.fill(Qt.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(tint))
    painter.drawRoundedRect(0, 0, px, px, px * 0.28, px * 0.28)

    font = QFont(BudgieApp.instance().typo.family)
    font.setPixelSize(int(px * 0.58))
    font.setWeight(QFont.DemiBold)
    painter.setFont(font)
    painter.setPen(QColor(BudgieApp.instance().palette.on_accent))
    painter.drawText(0, 0, px, px, Qt.AlignCenter, letter)
    painter.end()
    return pixmap


# ── Sidebar widgets ────────────────────────────────────────────────────────────

class _NavItem(QPushButton):
    """Single sidebar navigation button; icon-only with tooltip when collapsed."""

    def __init__(self, label: str, parent: QWidget | None = None) -> None:
        super().__init__(label, parent)
        self._label = label
        self.setProperty("role", "nav")
        make_transparent(self, border=False)
        self.setCheckable(True)
        self.setFlat(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(label)
        s = BudgieApp.instance().sizing
        self.setFixedHeight(s.nav_item_height)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def collapse(self) -> None:
        self.setText('')
        self._set_compact(True)

    def expand(self) -> None:
        self.setText(self._label)
        self._set_compact(False)

    def _set_compact(self, compact: bool) -> None:
        return
        # Dynamic-property QSS variants need an explicit repolish to apply.
        self.setProperty("compact", "true" if compact else "false")
        self.style().unpolish(self)
        self.style().polish(self)


class _SectionLabel(QLabel):
    """Small all-caps section heading in the sidebar."""

    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setProperty("role", "section")
        self._label = text


class _HRule(QFrame):
    """1 px horizontal divider for the dark sidebar."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFrameShape(QFrame.HLine)
        self.setFrameShadow(QFrame.Plain)
        p = BudgieApp.instance().palette
        self.setStyleSheet(f"color: {p.sidebar_divider};")
        self.setFixedHeight(1)


class _PopupRow(QPushButton):
    """
    Clickable row in the project switcher popup.

    Carries an optional leading icon, a text label, and an optional trailing
    icon (used for the active project's checkmark). A removable row also has a small x that shows while the mouse is
    over the row and says ``removeRequested``.
    """

    removeRequested = pyqtSignal()

    def __init__(
        self,
        text: str,
        leading: QIcon | QPixmap | None = None,
        trailing: QIcon | None = None,
        active: bool = False,
        muted: bool = False,
        removable: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setProperty("role", "popup-item")
        if active:
            self.setProperty("active", "true")
        if muted:
            self.setProperty("muted", "true")
        self.setCursor(Qt.PointingHandCursor)

        s = BudgieApp.instance().sizing
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 6, 12, 6)
        layout.setSpacing(s.spacing_sm)

        if leading is not None:
            icon_lbl = QLabel()
            pixmap = leading if isinstance(leading, QPixmap) \
                else leading.pixmap(QSize(s.icon_sm, s.icon_sm))
            icon_lbl.setPixmap(pixmap)
            icon_lbl.setFixedWidth(s.icon_sm + 2)
            layout.addWidget(icon_lbl)

        text_lbl = QLabel(text)
        layout.addWidget(text_lbl)
        layout.addStretch()

        if trailing is not None:
            trail_lbl = QLabel()
            trail_lbl.setPixmap(trailing.pixmap(QSize(s.icon_sm, s.icon_sm)))
            layout.addWidget(trail_lbl)

        # Children must not swallow the click meant for the row button.
        for child in self.findChildren(QWidget):
            child.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            make_transparent(child)

        self.remove_button: Optional[QToolButton] = None
        if removable:
            self.remove_button = QToolButton()          # after the loop above: it is the one child that takes clicks
            self.remove_button.setText("\u00d7")
            self.remove_button.setProperty("role", "row-remove")
            self.remove_button.setCursor(Qt.PointingHandCursor)
            self.remove_button.setToolTip("Remove from the list (the file is kept)")
            self.remove_button.clicked.connect(self.removeRequested)
            self.remove_button.setVisible(False)
            layout.addWidget(self.remove_button)

    def enterEvent(self, event) -> None:
        if self.remove_button is not None:
            self.remove_button.setVisible(True)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        if self.remove_button is not None:
            self.remove_button.setVisible(False)
        super().leaveEvent(event)


class ProjectSwitcherPopup(QWidget):
    """
    Light dropdown/flyout listing recent projects and the three file actions.

    Content is rebuilt from the ``ProjectManager`` every time it is shown, so
    the recent list and active highlight are always current.
    """

    projectPicked = pyqtSignal(object)   # Path of the picked recent project
    openRequested = pyqtSignal()
    newRequested = pyqtSignal()
    closeRequested = pyqtSignal()
    autosaveToggled = pyqtSignal()
    saveRequested = pyqtSignal()

    def __init__(self, manager: ProjectManager, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._manager = manager
        self.setWindowFlags(Qt.Popup | Qt.WindowStaysOnTopHint | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)

        # Translucent top-level + inner styled frame = clean rounded corners.
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self._card = QFrame()
        self._card.setProperty("role", "popup-card")

        outer.addWidget(self._card)

        card_layout = QVBoxLayout(self._card)
        card_layout.setContentsMargins(4, 4, 4, 4)
        card_layout.setSpacing(1)
        self._card_layout = card_layout

    def rebuild(self) -> None:
        """Repopulate rows from the manager's recent list and active project."""
        clear_layout(self._card_layout)

        app = BudgieApp.instance()
        p = app.palette
        s = app.sizing

        header = QLabel("RECENT")
        header.setProperty("role", "popup-section")
        self._card_layout.addWidget(header)

        recent = self._manager.recent_projects()
        if not recent:
            empty = QLabel("No recent projects")
            empty.setStyleSheet(
                f"color: {p.text_hint}; padding: 4px 12px 8px 12px;"
                " background: transparent; border: none; font-style: italic;"
            )
            self._card_layout.addWidget(empty)
        for path in recent:
            is_active = path == self._manager.path
            row = _PopupRow(
                path.stem,
                leading=_project_glyph(path.stem, s.icon_sm),
                trailing=_painted_icon("check", p.accent) if is_active else None,
                active=is_active,
                removable=not is_active,            # the open project stays on the list
            )
            row.clicked.connect(lambda _, pth=path: self._pick(pth))
            row.removeRequested.connect(lambda pth=path: self._forget(pth))
            self._card_layout.addWidget(row)

        divider = QFrame()
        divider.setFrameShape(QFrame.HLine)
        divider.setStyleSheet(f"color: {p.border}; background: {p.border}; border: none;")
        divider.setFixedHeight(1)
        self._card_layout.addSpacing(3)
        self._card_layout.addWidget(divider)
        self._card_layout.addSpacing(3)

        open_row = _PopupRow("Open project…", leading=_painted_icon("folder", p.text_muted))
        open_row.clicked.connect(lambda: self._emit_and_hide(self.openRequested))
        self._card_layout.addWidget(open_row)

        new_row = _PopupRow("New project…", leading=_painted_icon("plus", p.text_muted))
        new_row.clicked.connect(lambda: self._emit_and_hide(self.newRequested))
        self._card_layout.addWidget(new_row)

        # Saving: the switch for automatic saving, and a manual save for when it is off.
        divider2 = QFrame()
        divider2.setFrameShape(QFrame.HLine)
        divider2.setStyleSheet(f"color: {p.border}; background: {p.border}; border: none;")
        divider2.setFixedHeight(1)
        self._card_layout.addSpacing(3)
        self._card_layout.addWidget(divider2)
        self._card_layout.addSpacing(3)
        auto_on = self._manager.autosave_enabled
        auto_row = _PopupRow(
            "Save automatically",
            trailing=_painted_icon("check", p.accent) if auto_on else None, active=auto_on,
        )
        auto_row.clicked.connect(lambda: self._emit_and_hide(self.autosaveToggled))
        self._card_layout.addWidget(auto_row)
        save_row = _PopupRow("Save now   Ctrl+S", muted=True)
        save_row.setEnabled(self._manager.is_dirty)
        save_row.clicked.connect(lambda: self._emit_and_hide(self.saveRequested))
        self._card_layout.addWidget(save_row)

        close_row = _PopupRow(
            "Close project", leading=_painted_icon("close", p.text_hint), muted=True,
        )
        close_row.setEnabled(self._manager.session is not None)
        close_row.clicked.connect(lambda: self._emit_and_hide(self.closeRequested))
        self._card_layout.addWidget(close_row)

    def _pick(self, path: Path) -> None:
        self.hide()
        self.projectPicked.emit(path)

    def _forget(self, path: Path) -> None:
        """Take a project off the recent list (the file is kept) and show the list again, once the click is over."""
        self._manager.forget_recent(path)
        QTimer.singleShot(0, self._redraw)

    @pyqtSlot()
    def _redraw(self) -> None:
        self.rebuild()
        self.adjustSize()

    def _emit_and_hide(self, signal) -> None:
        self.hide()
        signal.emit()


class ProjectSwitcherButton(QWidget):
    """
    Sidebar header button showing the active project; opens the switcher popup.

    Expanded: glyph, project name, muted context line, chevron.
    Collapsed: glyph only (sized up), popup opens as a flyout to the right.
    """

    popupOpened = pyqtSignal()
    popupClosed = pyqtSignal()

    _GLYPH_EXPANDED = 18
    _GLYPH_COLLAPSED = 24
    _FLYOUT_WIDTH = 230

    def __init__(self, manager: ProjectManager, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._manager = manager
        self._collapsed = False
        app = BudgieApp.instance()
        p = app.palette
        s = app.sizing
        self._p = p

        self.setFixedHeight(56)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_StyledBackground, True)
        # Scoped selector: a declaration-only stylesheet would cascade into
        # every descendant — including the popup — as a `*` rule.
        self.setObjectName("projectSwitcher")
        self._set_active_bg(False)

        layout = QHBoxLayout(self)
        left_grid_layout = QGridLayout()
        layout.addLayout(left_grid_layout)
        # Left margin 13 + one spacing gap (8) after the zero-size lead
        # stretch = 21px inset, centering the 18px glyph on the same axis as
        # the nav icons (nav margin 8 + padding 14 + half of 16 = x30).
        layout.setContentsMargins(13, 0, 12, 0)
        layout.setSpacing(s.spacing_sm)
        self._layout = layout

        # Lead stretch stays zero-size while expanded; collapsed it balances
        # the trailing stretch so the glyph sits dead-center in the rail.
        layout.addStretch(0)

        self._glyph_label = QLabel()
        # self._glyph_label.setFixedSize(s.icon_md, s.icon_md)
        self._glyph_label.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Preferred)
        self._glyph_label.setStyleSheet(" background: transparent;")
        layout.addWidget(self._glyph_label)

        text_box = QVBoxLayout()
        text_box.setContentsMargins(0, 0, 0, 0)
        text_box.setSpacing(0)
        self._name_label = QLabel()
        self._name_label.setStyleSheet(
            f"color: {p.sidebar_active_text}; font-weight: 600; background: transparent;"
        )
        self._sub_label = QLabel()
        self._sub_label.setStyleSheet(
            f"color: {p.sidebar_section}; font-size: {app.typo.size_sm}pt;"
            " background: transparent;"
        )
        text_box.addWidget(self._name_label)
        text_box.addWidget(self._sub_label)
        layout.addLayout(text_box)
        layout.addStretch()

        # Pre-render both chevron orientations; swap while the popup is open.
        chev_down = app.icons.tinted('chevron_down', p.sidebar_text) \
            .pixmap(QSize(12, 12))
        self._chev_down = chev_down
        self._chev_up = chev_down.transformed(QTransform().scale(1, -1))
        self._chevron_label = QLabel()
        self._chevron_label.setPixmap(self._chev_down)
        self._chevron_label.setStyleSheet(" background: transparent;")
        layout.addWidget(self._chevron_label)

        for child in self.findChildren(QWidget):
            child.setAttribute(Qt.WA_TransparentForMouseEvents, True)

        self._popup = ProjectSwitcherPopup(manager, self)
        self._popup.installEventFilter(self)
        self._popup.projectPicked.connect(self._open_recent)
        self._popup.openRequested.connect(self._open_dialog)
        self._popup.newRequested.connect(self._new_dialog)
        self._popup.closeRequested.connect(self._close_project)
        self._popup.autosaveToggled.connect(lambda: manager.set_autosave_enabled(not manager.autosave_enabled))
        self._popup.saveRequested.connect(manager.save)
        self._suppress_next_click = False

        manager.projectChanged.connect(self._refresh)
        manager.stateChanged.connect(self._refresh)
        manager.dirtyChanged.connect(self._refresh)
        self._refresh()

    # ── State ────────────────────────────────────────────────────────────────

    def set_collapsed(self, collapsed: bool) -> None:
        """Switch between the full header and the glyph-only rail anchor."""
        self._collapsed = collapsed
        self._name_label.setVisible(not collapsed)
        self._sub_label.setVisible(not collapsed)
        self._chevron_label.setVisible(not collapsed)
        if collapsed:
            # Equal stretches on both sides + no margins/spacing = centered glyph.
            self._layout.setContentsMargins(0, 0, 0, 0)
            self._layout.setSpacing(0)
            # self._layout.setStretch(0, 1)
        else:
            self._layout.setContentsMargins(13, 0, 12, 0)
            self._layout.setSpacing(BudgieApp.instance().sizing.spacing_sm)
            self._layout.setStretch(0, 0)
        self._refresh()

    @pyqtSlot()
    def _refresh(self) -> None:
        """Sync glyph, name, and context line with the active project."""
        name = self._manager.name
        glyph_px = self._GLYPH_COLLAPSED if self._collapsed else self._GLYPH_EXPANDED
        self._glyph_label.setPixmap(_project_glyph(name, glyph_px))
        dirty = self._manager.is_dirty
        # An amber dot after the name says "unsaved changes" (amber: needs attention).
        self._name_label.setText(f'{html.escape(name)} <span style="color:{self._p.amber}">●</span>' if dirty else name)

        state = self._manager.state
        if dirty:
            self._sub_label.setText("Unsaved changes · Ctrl+S")
        elif state is not None:
            n_accounts = len(state.accounts)
            n_persons = len(state.persons)
            self._sub_label.setText(f"{n_accounts} accounts · {n_persons} persons")
        else:
            self._sub_label.setText("Open or create a project")
        self.setToolTip((name + (" (unsaved changes)" if dirty else "")) if self._collapsed else "")

    def _set_active_bg(self, active: bool) -> None:
        p = self._p
        bg = p.sidebar_hover if active else p.sidebar_bg
        self.setStyleSheet(f"#projectSwitcher {{ background: {bg}; }}")

    # ── Dialogs ──────────────────────────────────────────────────────────────

    def _open_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self.window(), "Open project", "", FILE_FILTER,
        )
        if path and settle_unsaved(self._manager, self.window()):
            self._open(Path(path))

    def _open_recent(self, path: Path) -> None:
        if settle_unsaved(self._manager, self.window()):
            self._open(path)

    def _open(self, path: Path) -> None:
        """Open a project in the background; the window shows a spinner, and a message when it fails."""
        self._manager.open_project_async(path, BudgieApp.instance().tasks)

    def _new_dialog(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self.window(), "New project", f"untitled{PROJECT_SUFFIX}", FILE_FILTER,
        )
        if path and settle_unsaved(self._manager, self.window()) and not self._manager.new_project(path):
            QMessageBox.warning(self.window(), "New project", self._manager.last_error)

    def _close_project(self) -> None:
        """Close the open project after settling unsaved changes."""
        if settle_unsaved(self._manager, self.window()):
            self._manager.close_project()

    # ── Popup plumbing ───────────────────────────────────────────────────────

    def eventFilter(self, obj, event):
        if obj is self._popup:
            if event.type() == QEvent.Show:
                self._set_active_bg(True)
                self._chevron_label.setPixmap(self._chev_up)
                self.popupOpened.emit()
            elif event.type() == QEvent.Hide:
                self._set_active_bg(False)
                self._chevron_label.setPixmap(self._chev_down)
                self.popupClosed.emit()
                # If the cursor is over us when the popup hides, Qt is about to
                # re-dispatch the closing click to us — eat the next one.
                if self.rect().contains(self.mapFromGlobal(QCursor.pos())):
                    self._suppress_next_click = True
        return super().eventFilter(obj, event)

    def mousePressEvent(self, event) -> None:
        if self._suppress_next_click:
            self._suppress_next_click = False
            return
        self._popup.rebuild()
        if self._collapsed:
            # Flyout to the right of the rail, anchored to the glyph's row.
            self._popup.setFixedWidth(self._FLYOUT_WIDTH)
            anchor = self.mapToGlobal(self.rect().topRight()) + QPoint(6, 0)
        else:
            # Dropdown fits snugly inside the sidebar with a small inset.
            inset = 6
            self._popup.setFixedWidth(self.width() - 2 * inset)
            anchor = self.mapToGlobal(self.rect().bottomLeft()) + QPoint(inset, 2)
        self._popup.move(anchor)
        self._popup.show()


class _AccountStrip(QWidget):
    """Bottom section of the sidebar showing account balances (not shown yet).

    ``accounts`` is a list of ``{"name": str, "type": str, "balance": float}``.
    """

    def __init__(self, accounts: list[dict], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        app = BudgieApp.instance()
        p   = app.palette
        s   = app.sizing

        self.setStyleSheet(f"background: {p.sidebar_bg};")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 18)
        layout.setSpacing(0)

        hrule = _HRule()
        layout.addWidget(hrule)

        lbl = QLabel("ACCOUNTS")
        lbl.setProperty("role", "section")
        lbl.setStyleSheet(
            f"color: {p.sidebar_section}; font-size: {app.typo.size_xs}pt;"
            " font-weight: 700; letter-spacing: 1.4px;"
            f" padding-top: 10px; padding-bottom: 6px; background: {p.sidebar_bg};"
        )
        layout.addWidget(lbl)

        for acct in accounts:
            row = QWidget()
            row.setStyleSheet(f"background: {p.sidebar_bg};")
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 2, 0, 2)
            row_layout.setSpacing(s.spacing_sm)

            dot = QLabel("●")
            color = p.account_color(acct["type"])
            dot.setStyleSheet(
                f"color: {color}; font-size: {app.typo.size_xs}pt; background: {p.sidebar_bg};"
            )
            dot.setFixedWidth(12)
            row_layout.addWidget(dot)

            name = QLabel(acct["name"])
            name.setStyleSheet(
                f"color: {p.sidebar_text}; font-size: {app.typo.size_sm}pt; background: transparent;"
            )
            name.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
            row_layout.addWidget(name)

            bal = acct["balance"]
            sign = "+" if bal >= 0 else ""
            bal_color = p.signed_amount_color(bal)
            bal_lbl = QLabel(f"{sign}${abs(bal):,.0f}")
            bal_lbl.setStyleSheet(
                f"color: {bal_color}; font-size: {app.typo.size_sm}pt;"
                f" font-weight: 600; background: {p.sidebar_bg};"
            )
            row_layout.addWidget(bal_lbl)

            layout.addWidget(row)


class SidebarSection(QWidget):
    """
    Grouped nav items under a section heading.

    Collapsed, the text heading is replaced by a thin 24px divider so the
    visual rhythm of the groups survives without labels.
    """

    def __init__(self, title: str = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self._title_label = _SectionLabel(title or 'Section Title')
        layout.addWidget(self._title_label)

        # Stand-in for the heading when collapsed: a short centered rule.
        divider_wrap = QWidget()
        wrap_layout = QHBoxLayout(divider_wrap)
        wrap_layout.setContentsMargins(0, 8, 0, 6)
        rule = _HRule()
        rule.setFixedWidth(24)
        wrap_layout.addStretch()
        wrap_layout.addWidget(rule)
        wrap_layout.addStretch()
        divider_wrap.hide()
        layout.addWidget(divider_wrap)
        self._divider = divider_wrap

    def addButton(self, btn: QWidget) -> None:
        self.layout().addWidget(btn)

    def collapse(self) -> None:
        self._title_label.hide()
        self._divider.show()
        for i in range(2, self.layout().count()):
            widget = self.layout().itemAt(i).widget()
            if widget:
                widget.collapse()

    def expand(self) -> None:
        self._title_label.show()
        self._divider.hide()
        for i in range(2, self.layout().count()):
            widget = self.layout().itemAt(i).widget()
            if widget:
                widget.expand()


class Sidebar(QWidget):
    """
    Dark sidebar: project switcher, grouped nav items, bottom collapse toggle.

    Nav buttons are added via ``createSection`` / ``addButton``; each button's
    callback drives the page stack owned by the main window.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)

        app = BudgieApp.instance()
        p   = app.palette
        s   = app.sizing
        self._s = s
        self._p = p

        self._collapsed_w = 60
        self._expanded_w  = s.sidebar_width
        self.setMinimumWidth(s.sidebar_width)
        self.setMaximumWidth(s.sidebar_width)
        # Paint the dark background ourselves (scoped so the rule doesn't
        # cascade over the nav buttons' hover/checked backgrounds); otherwise
        # the white window shows through rounded button corners.
        self.setObjectName("sidebar")
        self.setStyleSheet(f"#sidebar {{ background: {p.sidebar_bg}; }}")
        self.setAttribute(Qt.WA_StyledBackground, True)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # Project switcher header
        self._switcher = ProjectSwitcherButton(app.projects)
        self._switcher.popupOpened.connect(lambda: self._dim_nav(True))
        self._switcher.popupClosed.connect(lambda: self._dim_nav(False))
        outer.addWidget(self._switcher)
        self._top_h_rule = _HRule()
        outer.addWidget(self._top_h_rule)

        # Scrollable nav area
        # nav_scroll = QScrollArea()
        # nav_scroll.setWidgetResizable(True)
        # nav_scroll.setFrameShape(QFrame.NoFrame)
        # nav_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        # nav_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        # nav_scroll.setStyleSheet("background: transparent;")
        # nav_scroll.setStyleSheet(
        #     f"QScrollArea {{ background: {p.sidebar_bg}; border: none; }}"
        #     "QScrollBar:vertical { width: 3px; background: transparent; }"
        #     "QScrollBar::handle:vertical {"
        #     "  background: rgba(255,255,255,0.15); border-radius: 99px; }"
        #     "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }"
        # )

        nav_widget = QWidget()
        nav_widget.setObjectName("navArea")
        nav_widget.setStyleSheet("#navArea { background: transparent; }")   # a selector, not a bare declaration: see transparent.py
        nav_widget.setAttribute(Qt.WA_StyledBackground, True)
        nav_layout = QVBoxLayout(nav_widget)
        nav_layout.setContentsMargins(s.spacing_sm, 12, s.spacing_sm, 6)
        nav_layout.setSpacing(1)
        self.nav_widget = nav_widget
        self.sections: dict[str, SidebarSection] = {}

        # nav_scroll.setWidget(nav_widget)
        outer.addWidget(nav_widget, stretch=1)

        # Undo, redo and the history list.
        from budgie.gui.widgets.history_widgets import HistoryBar   # imported here for the same reason as TaskPill below
        outer.addWidget(_HRule())
        self.history_bar = HistoryBar()
        outer.addWidget(self.history_bar)

        # Running tasks: one line, hidden until the first task; the popup holds the full list.
        from budgie.gui.widgets.task_widgets import TaskPill   # imported here: task_widgets imports app, like this module
        self._tasks_rule = _HRule()
        outer.addWidget(self._tasks_rule)
        self._tasks_pill = TaskPill(app.tasks)
        outer.addWidget(self._tasks_pill)
        app.tasks.changed.connect(self._sync_tasks_rule)
        self._sync_tasks_rule()

        # Collapse toggle pinned at the very bottom, under its own divider.
        outer.addWidget(_HRule())
        toggle = QPushButton()
        make_transparent(toggle, border=False)
        toggle.setProperty("role", "nav")
        toggle.setProperty("compact", "true")   # icon-only, always centered
        toggle.setFlat(True)
        toggle.setCursor(Qt.PointingHandCursor)
        toggle.setFixedHeight(s.nav_item_height + 12)
        toggle.setIcon(_painted_icon("chevrons_left", p.sidebar_text))
        toggle.setIconSize(QSize(s.icon_sm, s.icon_sm))
        toggle.setToolTip("Collapse sidebar")
        toggle.clicked.connect(self._toggle_collapsed)
        outer.addWidget(toggle)
        self._toggle = toggle

        self._collapsed = False

        nav_fx = QGraphicsOpacityEffect(self)
        self.nav_widget.setGraphicsEffect(nav_fx)
        self._nav_fx = nav_fx

        # Animation tuning (ms)
        self._fade_duration  = 150
        self._slide_duration = 200
        self._collapse_slide_delay = 80   # fade starts first, then slide kicks in
        self._expand_fade_delay    = 120  # slide starts first, then fade catches up
        self._current_anim: QAbstractAnimation | None = None

    # ── Nav construction ─────────────────────────────────────────────────────

    def createSection(self, title: str) -> SidebarSection:
        """Append a titled section to the nav area and return it."""
        section = SidebarSection(title)
        self.sections[title.lower()] = section
        nav_layout = self.nav_widget.layout()
        if nav_layout.count() > 0:
            nav_layout.insertStretch(nav_layout.count())
        nav_layout.insertWidget(nav_layout.count(), section)
        return section

    def addButton(
        self, section: SidebarSection, label: str, cb: Callable, icon: QIcon | None = None,
    ) -> None:
        """Add a nav button with ``label`` to ``section``, wired to ``cb``."""
        btn = _NavItem(label)
        btn.clicked.connect(cb)
        section.addButton(btn)
        if icon:
            btn.setIcon(icon)
        self._group.addButton(btn)

    def set_active(self, index: int) -> None:
        """Check the nav button at ``index`` (insertion order) programmatically."""
        buttons = self._group.buttons()
        if 0 <= index < len(buttons):
            buttons[index].setChecked(True)

    # ── Collapse / expand ────────────────────────────────────────────────────

    def _toggle_collapsed(self) -> None:
        if not self._collapsed:
            self.collapse()
        else:
            self.expand()

    def _dim_nav(self, dimmed: bool) -> None:
        """Dim the nav list while the project switcher popup is open."""
        self._nav_fx.setOpacity(0.35 if dimmed else 1.0)

    def collapse(self) -> None:
        self._collapsed = True
        self._stop_current_anim()
        self._toggle.setIcon(_painted_icon("chevrons_right", self._p.sidebar_text))
        self._toggle.setToolTip("Expand sidebar")

        fade  = self._build_fade(float(self._nav_fx.opacity()), float(self._nav_fx.opacity()))
        slide = self._build_slide(self._collapsed_w, delay_ms=self._collapse_slide_delay)
        self._run_parallel(fade, slide, on_done=self._on_collapse_done)

    def expand(self) -> None:
        self._collapsed = False
        self._stop_current_anim()
        self._toggle.setIcon(_painted_icon("chevrons_left", self._p.sidebar_text))
        self._toggle.setToolTip("Collapse sidebar")

        # Restore content (invisible at opacity 0) before sliding so layout is correct.
        self._switcher.set_collapsed(False)
        self._tasks_pill.set_compact(False)
        self.history_bar.set_compact(False)
        for section in self.sections.values():
            section.expand()
        self._nav_fx.setOpacity(0.0)

        slide = self._build_slide(self._expanded_w, delay_ms=0)
        fade  = self._build_fade(0.0, 1.0, delay_ms=self._expand_fade_delay)
        self._run_parallel(slide, fade)

    def _sync_tasks_rule(self) -> None:
        """The divider above the task pill shows only with the pill."""
        self._tasks_rule.setVisible(bool(BudgieApp.instance().tasks.summary().text))

    def _on_collapse_done(self) -> None:
        if self._collapsed:
            self._tasks_pill.set_compact(True)
            self.history_bar.set_compact(True)
            self._switcher.set_collapsed(True)
            for section in self.sections.values():
                section.collapse()

    # ── Animation machinery ──────────────────────────────────────────────────

    def _on_text_opacity_changed(self, value: float) -> None:
        self._nav_fx.setOpacity(value)

    def _build_fade(self, start: float, end: float, delay_ms: int = 0) -> QAbstractAnimation:
        anim = QVariantAnimation()
        anim.setDuration(self._fade_duration)
        anim.setEasingCurve(QEasingCurve.InOutQuad)
        anim.setStartValue(start)
        anim.setEndValue(end)
        anim.valueChanged.connect(self._on_text_opacity_changed)
        return self._with_delay(anim, delay_ms)

    def _build_slide(self, target_w: int, delay_ms: int = 0) -> QAbstractAnimation:
        current_w = self.width()
        anim_min = QPropertyAnimation(self, b"minimumWidth")
        anim_max = QPropertyAnimation(self, b"maximumWidth")
        for a in (anim_min, anim_max):
            a.setDuration(self._slide_duration)
            a.setEasingCurve(QEasingCurve.InOutCubic)
            a.setStartValue(current_w)
            a.setEndValue(target_w)
        par = QParallelAnimationGroup()
        par.addAnimation(anim_min)
        par.addAnimation(anim_max)
        return self._with_delay(par, delay_ms)

    @staticmethod
    def _with_delay(anim: QAbstractAnimation, delay_ms: int) -> QAbstractAnimation:
        if delay_ms <= 0:
            return anim
        seq = QSequentialAnimationGroup()
        seq.addPause(delay_ms)
        seq.addAnimation(anim)
        return seq

    def _run_parallel(self, *children: QAbstractAnimation, on_done=None) -> None:
        group = QParallelAnimationGroup(self)
        for child in children:
            group.addAnimation(child)

        def _cleanup() -> None:
            self._current_anim = None
            if on_done is not None:
                on_done()
        group.finished.connect(_cleanup)

        self._current_anim = group
        group.start(QAbstractAnimation.DeleteWhenStopped)

    def _stop_current_anim(self) -> None:
        if self._current_anim is None:
            return
        try:
            self._current_anim.stop()
        except RuntimeError:
            pass
        self._current_anim = None
