"""
budgie/gui/widgets/history_widgets.py

The undo history on screen:

* ``HistoryBar`` - undo and redo buttons (each with a drop-down of the next ten steps) and a History button,
  in the sidebar above the task pill.
* ``HistoryPopup`` - the full list of commits; clicking a row jumps there in one step.
* ``UndoNote`` - a small note that fades after a few seconds and says what an undo, redo or jump did.

The widgets hold no data: they redraw from ``ProjectManager.history()`` and ask the window to act through signals.
"""
from __future__ import annotations

from typing import Optional

from PyQt5.QtCore import QPoint, QPointF, QPropertyAnimation, QRectF, QSize, Qt, QTimer, pyqtSignal, pyqtSlot
from PyQt5.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap, QTransform
from PyQt5.QtWidgets import (
    QAction,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpacerItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from budgie.gui.app import BudgieApp
from budgie.gui.logic.history_rows import HistoryRow, RowKind, history_rows, menu_rows
from budgie.gui.widgets.menus import ShadowLessQMenu


def history_icon(kind: str, color: str, px: int = 16) -> QIcon:
    """Draw an undo arrow, a redo arrow or a clock as a line icon, crisp on high-DPI screens.

    Parameters
    ----------
    kind : str
        ``"undo"``, ``"redo"`` or ``"clock"``.
    color : str
        Stroke color.
    px : int
        Logical size in pixels.

    Returns
    -------
    QIcon
        The icon; it also has a dimmed ``Disabled`` look, for a button with nothing to do.
    """
    icon = QIcon()
    for mode, tint, alpha in ((QIcon.Normal, color, 255), (QIcon.Disabled, color, 70)):
        scale = 2
        pixmap = QPixmap(px * scale, px * scale)
        pixmap.fill(Qt.transparent)
        pixmap.setDevicePixelRatio(scale)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        shade = QColor(tint)
        shade.setAlpha(alpha)
        painter.setPen(QPen(shade, 1.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        u = px / 16.0                                   # draw on a 16 x 16 grid
        if kind == "clock":
            painter.drawEllipse(QRectF(2 * u, 2 * u, 12 * u, 12 * u))
            painter.drawLine(QPointF(8 * u, 4.6 * u), QPointF(8 * u, 8 * u))
            painter.drawLine(QPointF(8 * u, 8 * u), QPointF(10.6 * u, 9.6 * u))
        else:
            # An arrow head pointing left, a line, and a hook back under it; redo is the mirror image.
            if kind == "redo":
                painter.setTransform(QTransform(-1, 0, 0, 1, px, 0))
            head = QPainterPath()
            head.moveTo(5.8 * u, 3.2 * u)
            head.lineTo(2.8 * u, 6.4 * u)
            head.lineTo(5.8 * u, 9.6 * u)
            painter.drawPath(head)
            hook = QPainterPath()
            hook.moveTo(3.0 * u, 6.4 * u)
            hook.lineTo(9.0 * u, 6.4 * u)
            hook.cubicTo(12.8 * u, 6.4 * u, 12.8 * u, 13.0 * u, 9.0 * u, 13.0 * u)
            hook.lineTo(5.5 * u, 13.0 * u)
            painter.drawPath(hook)
        painter.end()
        icon.addPixmap(pixmap, mode)
    return icon


class _StepButton(QToolButton):
    """An undo or a redo button: a click takes one step, the arrow opens the list of the next steps."""

    def __init__(self, kind: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        p = BudgieApp.instance().palette
        self.kind = kind
        self.setIcon(history_icon(kind, p.sidebar_text))
        self.setIconSize(QSize(16, 16))
        self.setCursor(Qt.PointingHandCursor)
        self.setAutoRaise(True)
        self.setPopupMode(QToolButton.MenuButtonPopup)
        self.setStyleSheet(
            "QToolButton { background: transparent; border: none; border-radius: 6px; padding: 0 12px 0 4px; }"
            f"QToolButton:hover:enabled {{ background: {p.sidebar_hover}; }}"
            "QToolButton::menu-button { border: none; width: 12px; }"
            "QToolButton::menu-arrow { image: none; }"          # the chevron is painted in paintEvent
        )
        self._chevron = QColor(p.sidebar_text)
        self.setFixedSize(QSize(38, 30))          # room for the 16 px icon and the chevron without overlap

    def paintEvent(self, event) -> None:
        """Draw the button, then a small chevron where the drop-down opens."""
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        color = QColor(self._chevron)
        color.setAlpha(255 if self.isEnabled() else 70)
        painter.setPen(QPen(color, 1.3, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        x, y = self.width() - 8.5, self.height() / 2.0 + 0.5
        painter.drawLine(QPointF(x - 2.5, y - 1.5), QPointF(x, y + 1.0))
        painter.drawLine(QPointF(x, y + 1.0), QPointF(x + 2.5, y - 1.5))
        painter.end()


class HistoryPopup(QWidget):
    """Light card listing every commit, newest first. Click a row to jump to the state after it."""

    jumpRequested = pyqtSignal(int)

    WIDTH = 330
    MAX_HEIGHT = 440

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._anchor: Optional[QWidget] = None
        self.setWindowFlags(Qt.Popup | Qt.WindowStaysOnTopHint | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedWidth(self.WIDTH)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        card = QFrame()
        card.setProperty("role", "popup-card")
        outer.addWidget(card)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(4, 4, 4, 4)
        card_layout.setSpacing(0)
        self._header = QLabel("HISTORY")
        self._header.setProperty("role", "popup-section")
        card_layout.addWidget(self._header)
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setStyleSheet("QScrollArea { background: transparent; } QScrollArea > QWidget > QWidget { background: transparent; }")
        card_layout.addWidget(self._scroll)
        self._body = QWidget()
        self._body_layout = QVBoxLayout(self._body)
        self._body_layout.setContentsMargins(0, 0, 0, 0)
        self._body_layout.setSpacing(0)
        self._scroll.setWidget(self._body)

    def rebuild(self) -> None:
        """Draw the list again from the open project's history."""
        app = BudgieApp.instance()
        p = app.palette
        history = app.projects.history()
        rows = history_rows(history, app.projects.saved_position())
        while self._body_layout.count():
            item = self._body_layout.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        self._header.setText(f"HISTORY · {len(history)} CHANGE{'S' * (len(history) != 1)}" if len(history) else "HISTORY")
        if not rows:
            empty = QLabel("Nothing has been changed yet")
            empty.setStyleSheet(f"color: {p.text_hint}; padding: 4px 12px 10px 12px; font-style: italic;")
            self._body_layout.addWidget(empty)
        undone_shown = False
        for row in rows:
            if row.kind is RowKind.UNDONE and not undone_shown:
                undone_shown = True
                note = QLabel("UNDONE · click to redo up to there")
                note.setProperty("role", "popup-section")
                self._body_layout.addWidget(note)
            if row.kind is RowKind.CURRENT and undone_shown:
                divider = QLabel("APPLIED")
                divider.setProperty("role", "popup-section")
                self._body_layout.addWidget(divider)
            widget = _RowButton(row)
            widget.clicked.connect(lambda _checked=False, position=row.position: self._choose(position))
            self._body_layout.addWidget(widget)
        self._body_layout.addStretch()
        self._body.adjustSize()
        height = min(self._body.sizeHint().height(), self.MAX_HEIGHT)
        self._scroll.setFixedHeight(height)
        self.adjustSize()

    def _choose(self, position: int) -> None:
        self.hide()
        self.jumpRequested.emit(position)

    def popup_beside(self, anchor: QWidget) -> None:
        """Open to the right of ``anchor``, bottom edges level, and scroll to the current commit.

        Parameters
        ----------
        anchor : QWidget
            The widget the popup grows out of (the History button).
        """
        self._anchor = anchor
        self.rebuild()
        bottom_right = anchor.mapToGlobal(anchor.rect().bottomRight())
        self.move(bottom_right + QPoint(8, -self.sizeHint().height()))
        self.show()


class _RowButton(QFrame):
    """One commit in the popup: its label, what it changed and when, with markers for now, undone and saved.

    A frame, not a push button: a button ignores its own layout when it sizes itself, and the two text lines
    would overlap.
    """

    clicked = pyqtSignal()

    def __init__(self, row: HistoryRow, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        p = BudgieApp.instance().palette
        self.row = row
        self.setObjectName("historyRow")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setCursor(Qt.PointingHandCursor)
        undone = row.kind is RowKind.UNDONE
        current = row.kind is RowKind.CURRENT
        title_color = p.text_hint if undone else p.text_muted if row.kind is RowKind.START else "#1A1A18"
        edge = p.accent if current else "transparent"
        self.setStyleSheet(
            f"#historyRow {{ background: {'#EEF4FB' if current else 'transparent'}; border: none; "
            f"border-left: 3px solid {edge}; border-radius: 6px; }}"
            f"#historyRow:hover {{ background: {p.main_bg}; }}"
        )
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 6, 10, 6)
        layout.setSpacing(8)
        texts = QVBoxLayout()
        texts.setSpacing(1)
        title = QLabel(row.title)
        title.setStyleSheet(
            f"color: {title_color}; background: transparent; font-weight: {600 if current else 500};"
            f"{' font-style: italic;' if undone else ''}")
        detail = QLabel(row.detail)
        detail.setStyleSheet(f"color: {p.text_hint}; background: transparent; font-size: 11px;")
        texts.addWidget(title)
        texts.addWidget(detail)
        layout.addLayout(texts, stretch=1)
        tags = [("now", p.accent)] if current else []
        if row.saved:
            tags.append(("saved", p.income))
        for text, color in tags:
            tag = QLabel(text)
            tag.setStyleSheet(
                f"color: {color}; background: transparent; border: 1px solid {color}; border-radius: 8px;"
                "padding: 0 6px; font-size: 10px;")
            layout.addWidget(tag, alignment=Qt.AlignVCenter)
        for child in self.findChildren(QWidget):
            child.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def mouseReleaseEvent(self, event) -> None:
        """A click inside the row chooses it."""
        if event.button() == Qt.LeftButton and self.rect().contains(event.pos()):
            self.clicked.emit()
        super().mouseReleaseEvent(event)

    def click(self) -> None:
        """Choose the row from code (tests, keyboard)."""
        self.clicked.emit()


class HistoryBar(QWidget):
    """Undo, redo and History buttons for the foot of the sidebar.

    Signals
    -------
    undoRequested, redoRequested : pyqtSignal()
        A button was clicked.
    jumpRequested : pyqtSignal(int)
        A drop-down item or a history row was chosen; the value is the position to go to.
    """

    undoRequested = pyqtSignal()
    redoRequested = pyqtSignal()
    jumpRequested = pyqtSignal(int)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        app = BudgieApp.instance()
        self._projects = app.projects
        p = app.palette
        self._p = p
        self._compact = False
        self.setObjectName("historyBar")
        self.setStyleSheet("#historyBar { background: transparent; }")
        self.setAttribute(Qt.WA_StyledBackground, True)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 4, 10, 4)
        layout.setSpacing(2)
        self.undo_button = _StepButton("undo")
        self.redo_button = _StepButton("redo")
        for button, redo in ((self.undo_button, False), (self.redo_button, True)):
            menu = ShadowLessQMenu()
            menu.setProperty("redo", redo)
            menu.aboutToShow.connect(lambda m=menu, r=redo: self._fill_menu(m, r))
            button.setMenu(menu)
        self.undo_button.clicked.connect(self.undoRequested)
        self.redo_button.clicked.connect(self.redoRequested)
        layout.addWidget(self.undo_button)
        layout.addWidget(self.redo_button)
        self._gap = QSpacerItem(0, 0, QSizePolicy.Expanding, QSizePolicy.Minimum)   # pushes History to the right
        layout.addItem(self._gap)

        self.history_button = QPushButton("History")
        self.history_button.setIcon(history_icon("clock", p.sidebar_text))
        self.history_button.setIconSize(QSize(16, 16))
        self.history_button.setCursor(Qt.PointingHandCursor)
        self.history_button.setFlat(True)
        self.history_button.setStyleSheet(
            f"QPushButton {{ background: transparent; border: none; border-radius: 6px; color: {p.sidebar_text};"
            f" padding: 5px 8px; text-align: left; }}"
            f"QPushButton:hover {{ background: {p.sidebar_hover}; }}"
        )
        self.history_button.clicked.connect(self.open_history)
        layout.addWidget(self.history_button)

        self.popup = HistoryPopup(self)
        self.popup.jumpRequested.connect(self.jumpRequested)
        self._projects.stateChanged.connect(self.refresh)
        self._projects.projectChanged.connect(self.refresh)
        self._projects.dirtyChanged.connect(self._refresh_popup)
        self.refresh()

    def set_compact(self, compact: bool) -> None:
        """In the collapsed sidebar (60 px) show only the History button, as an icon."""
        self._compact = compact
        self.undo_button.setVisible(not compact)
        self.redo_button.setVisible(not compact)
        self.history_button.setText("" if compact else "History")
        self.layout().setContentsMargins(*(((0, 4, 0, 4) if compact else (10, 4, 10, 4))))
        # Compact: no gap, and the one button centred; expanded: the gap pushes History to the right edge.
        self._gap.changeSize(0, 0, QSizePolicy.Fixed if compact else QSizePolicy.Expanding, QSizePolicy.Minimum)
        self.layout().setAlignment(Qt.AlignHCenter if compact else Qt.Alignment())
        self.layout().invalidate()

    @pyqtSlot()
    def refresh(self) -> None:
        """Enable the buttons and name their actions from the open project."""
        projects = self._projects
        for button, label, available, verb, keys in (
            (self.undo_button, projects.undo_label, projects.can_undo, "Undo", "Ctrl+Z"),
            (self.redo_button, projects.redo_label, projects.can_redo, "Redo", "Ctrl+Y"),
        ):
            button.setEnabled(available)
            button.setToolTip(f"{verb}: {label}  ({keys})" if available else f"Nothing to {verb.lower()}")
        self.history_button.setToolTip("Show everything that was changed, and go back to any point (Ctrl+H)")
        self._refresh_popup()

    @pyqtSlot()
    def _refresh_popup(self) -> None:
        """Keep an open popup in step with the project (a change or a save while it is shown)."""
        if self.popup.isVisible():
            self.popup.rebuild()

    def open_history(self) -> None:
        """Show the history popup (also bound to Ctrl+H)."""
        if self._projects.session is not None:
            self.popup.popup_beside(self.history_button)

    def _fill_menu(self, menu: ShadowLessQMenu, redo: bool) -> None:
        """Fill a drop-down with the next steps: choosing one undoes or redoes up to and including it."""
        menu.clear()
        rows = menu_rows(self._projects.history(), redo=redo)
        if not rows:
            menu.addAction("Nothing to redo" if redo else "Nothing to undo").setEnabled(False)
            return
        header = menu.addAction("Redo up to…" if redo else "Undo back to before…")
        header.setEnabled(False)
        for row in rows:
            action = QAction(f"{row.title}	{row.age}" if row.age else row.title, menu)     # the tab right-aligns the age
            action.setToolTip(row.detail)
            action.setStatusTip(row.detail)
            action.triggered.connect(lambda _checked=False, position=row.position: self.jumpRequested.emit(position))
            menu.addAction(action)


class UndoNote(QFrame):
    """A short note over the content area: what an undo, redo or jump did, with a button to take it back."""

    SHOW_MS = 4500

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        p = BudgieApp.instance().palette
        self.setObjectName("undoNote")
        self.setStyleSheet(
            f"#undoNote {{ background: {p.sidebar_bg}; border-radius: 8px; }}"
            f"QLabel {{ color: {p.sidebar_text}; background: transparent; }}"
            f"QPushButton {{ color: {p.accent}; background: transparent; border: none; padding: 2px 4px; font-weight: 600; }}"
            f"QPushButton:hover {{ color: #FFFFFF; }}"
        )
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 8, 10, 8)
        layout.setSpacing(10)
        self._text = QLabel()
        layout.addWidget(self._text)
        self._action = QPushButton()
        self._action.setCursor(Qt.PointingHandCursor)
        self._action.clicked.connect(self._on_action)
        layout.addWidget(self._action)
        self._callback = None
        self._fade = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(self._fade)
        self._anim = QPropertyAnimation(self._fade, b"opacity", self)
        self._anim.setDuration(250)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._fade_out)
        self._anim.finished.connect(self._after_fade)
        self.hide()

    def show_note(self, text: str, action: str = "", callback=None) -> None:
        """Show ``text`` for a few seconds, with an optional button.

        Parameters
        ----------
        text : str
            What happened ("Undid: Rename Coffee to Cafe").
        action : str
            Caption of the button ("Redo"); empty for none.
        callback : callable, optional
            Called with no arguments when the button is clicked; the note then closes.
        """
        self._text.setText(text)
        self._action.setText(action)
        self._action.setVisible(bool(action))
        self._callback = callback
        self.adjustSize()
        self._place()
        self._anim.stop()
        self._fade.setOpacity(1.0)
        self.show()
        self.raise_()
        self._timer.start(self.SHOW_MS)

    def _place(self) -> None:
        """Bottom centre of the parent, a little above its edge."""
        parent = self.parentWidget()
        if parent is not None:
            self.move((parent.width() - self.width()) // 2, parent.height() - self.height() - 24)

    def _on_action(self) -> None:
        callback, self._callback = self._callback, None
        self.hide()
        if callback is not None:
            callback()

    def _fade_out(self) -> None:
        self._anim.setStartValue(1.0)
        self._anim.setEndValue(0.0)
        self._anim.start()

    def _after_fade(self) -> None:
        if self._fade.opacity() == 0.0:
            self.hide()
