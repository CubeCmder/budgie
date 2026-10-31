"""
budgie/gui/welcome.py

The window the app starts with when no project opens by itself: the budgie on the left; on the right a new
project, an existing one and the recent ones. ``Launcher`` decides which window is on screen: this one while no
project is open, the main window while one is.

The window holds no data. It asks the ``ProjectManager`` to open or create a project and the launcher reacts to
``projectChanged``.
"""
from __future__ import annotations

from datetime import datetime
from functools import partial
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Optional

from PyQt5.QtCore import QObject, QPoint, QRectF, Qt, QTimer, QUrl, pyqtSignal, pyqtSlot
from PyQt5.QtGui import QColor, QDesktopServices, QDragEnterEvent, QDropEvent, QFont, QFontMetrics, QKeySequence, QPainter, QPainterPath, QPixmap
from PyQt5.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPushButton,
    QShortcut,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from budgie.gui.app import BudgieApp
from budgie.gui.logic.recent_projects import RecentProject, describe_recent, line_text, project_in_drop
from budgie.gui.project_manager import FILE_FILTER, PROJECT_SUFFIX, ProjectManager
from budgie.gui.widgets.busy import OpeningFeedback
from budgie.gui.widgets.dialog_buttons import make_default
from budgie.gui.widgets.transparent import make_transparent

_LOGO = Path(__file__).resolve().parents[1] / "assets" / "budgie.png"

_WIDTH, _HEIGHT = 760, 460
_LEFT_WIDTH = 320
_RADIUS = 14
_DRAG_STRIP = 56          # the top part of the window that moves it when dragged


def _app_version() -> str:
    """The installed version of Budgie (``"0.1.0"``), empty when it is not installed as a package."""
    try:
        return version("budgie")
    except PackageNotFoundError:
        return ""


def _tint(color: str, weight: float = 0.12) -> str:
    """A colour mixed into white, for a soft highlight.

    Parameters
    ----------
    color : str
        A ``#RRGGBB`` colour.
    weight : float
        How much of the colour to keep, from 0 (white) to 1 (the colour itself).

    Returns
    -------
    str
        The mixed colour as ``#RRGGBB``.
    """
    base = QColor(color)
    mix = lambda channel: round(255 - (255 - channel) * weight)
    return QColor(mix(base.red()), mix(base.green()), mix(base.blue())).name()


def _rounded(pixmap: QPixmap, radius: int) -> QPixmap:
    """A copy of a picture with rounded corners (the logo has its own background, which a dark panel would show).

    Parameters
    ----------
    pixmap : QPixmap
        The picture.
    radius : int
        The corner radius in pixels.

    Returns
    -------
    QPixmap
        The same size, with transparent corners.
    """
    result = QPixmap(pixmap.size())
    result.fill(Qt.transparent)
    painter = QPainter(result)
    painter.setRenderHint(QPainter.Antialiasing)
    clip = QPainterPath()
    clip.addRoundedRect(QRectF(result.rect()), radius, radius)
    painter.setClipPath(clip)
    painter.drawPixmap(0, 0, pixmap)
    painter.end()
    return result


class _RecentRow(QWidget):
    """One recent project in the list: its name and where it is, and a small x that shows while the mouse is over the
    row and says ``removeRequested`` (the file is not touched).

    Parameters
    ----------
    name, detail : QLabel
        The two lines of text.
    """

    removeRequested = pyqtSignal()

    def __init__(self, name: QLabel, detail: QLabel, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 6, 6, 6)
        lines = QVBoxLayout()
        lines.setSpacing(1)
        for label in (name, detail):
            label.setAttribute(Qt.WA_TransparentForMouseEvents, True)      # the row sees the mouse, not its labels
            lines.addWidget(label)
        row.addLayout(lines, 1)
        self.remove_button = QToolButton()
        self.remove_button.setText("×")
        self.remove_button.setProperty("role", "row-remove")
        self.remove_button.setCursor(Qt.PointingHandCursor)
        self.remove_button.setToolTip("Remove from the list (the file is kept)")
        self.remove_button.clicked.connect(self.removeRequested)
        self.remove_button.setVisible(False)
        row.addWidget(self.remove_button, alignment=Qt.AlignVCenter)

    def enterEvent(self, event) -> None:
        self.remove_button.setVisible(True)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self.remove_button.setVisible(False)
        super().leaveEvent(event)


class WelcomeWindow(QWidget):
    """A frameless, centred window to start from: new project, open project, recent projects.

    Parameters
    ----------
    projects : ProjectManager
        Opens and creates the projects and keeps the recent list.
    parent : QWidget, optional
        Normally none: the window floats on its own.
    """

    def __init__(self, projects: ProjectManager, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent, Qt.Window | Qt.FramelessWindowHint)
        self._projects = projects
        self._recent: list[RecentProject] = []
        self.setAttribute(Qt.WA_TranslucentBackground)      # the corners are painted, see paintEvent
        self.setAcceptDrops(True)
        self.setFixedSize(_WIDTH, _HEIGHT)
        self.setWindowTitle("Budgie")

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._build_left())
        layout.addWidget(self._build_right(), 1)
        self._feedback = OpeningFeedback(self, projects, _RADIUS)    # the spinner while a project opens

        for keys, slot in (("Ctrl+N", self._new_project), ("Ctrl+O", self._open_project), ("Esc", self.close)):
            QShortcut(QKeySequence(keys), self, activated=slot)

    # ── Building ─────────────────────────────────────────────────────────────

    def _build_left(self) -> QWidget:
        """The dark half: the budgie, the name, a line about the app and the version."""
        app = BudgieApp.instance()
        p, t = app.palette, app.typo
        panel = QWidget()
        panel.setFixedWidth(_LEFT_WIDTH)
        column = QVBoxLayout(panel)
        column.setContentsMargins(32, 40, 32, 24)
        column.setSpacing(8)

        column.addStretch(1)
        logo = QLabel()
        logo.setAlignment(Qt.AlignCenter)
        pixmap = QPixmap(str(_LOGO))
        if not pixmap.isNull():
            logo.setPixmap(_rounded(pixmap.scaledToWidth(180, Qt.SmoothTransformation), 18))
        column.addWidget(logo)

        name = QLabel("Budgie")
        name.setAlignment(Qt.AlignCenter)
        name.setStyleSheet(
            f"color: {p.sidebar_active_text}; font-size: {t.size_h1 + 6}pt; font-weight: {t.weight_bold};"
            " background: transparent;")
        column.addWidget(name)

        tagline = QLabel("Your household budget,\nkept in one place.")
        tagline.setAlignment(Qt.AlignCenter)
        tagline.setStyleSheet(f"color: {p.sidebar_text}; font-size: {t.size_body}pt; background: transparent;")
        column.addWidget(tagline)
        column.addStretch(2)

        number = _app_version()
        footer = QLabel(f"Version {number}" if number else "")
        footer.setAlignment(Qt.AlignCenter)
        footer.setStyleSheet(f"color: {p.sidebar_section}; font-size: {t.size_sm}pt; background: transparent;")
        column.addWidget(footer)
        return panel

    def _build_right(self) -> QWidget:
        """The light half: the two ways to start and the recent list."""
        app = BudgieApp.instance()
        p = app.palette
        panel = QWidget()
        column = QVBoxLayout(panel)
        column.setContentsMargins(32, 12, 24, 20)
        column.setSpacing(10)

        top = QHBoxLayout()
        top.addStretch(1)
        close = QToolButton()
        close.setText("✕")
        close.setProperty("role", "tool")
        close.setToolTip("Close")
        close.setCursor(Qt.PointingHandCursor)
        close.clicked.connect(self.close)
        top.addWidget(close)
        column.addLayout(top)

        title = QLabel("Welcome")
        title.setProperty("role", "page-title")
        column.addWidget(title)
        subtitle = QLabel("Start a new project or pick up where you left off.")
        subtitle.setProperty("role", "page-subtitle")
        column.addWidget(subtitle)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        self._new_button = QPushButton("New project…")
        self._new_button.setProperty("role", "primary")
        self._new_button.setCursor(Qt.PointingHandCursor)
        self._new_button.clicked.connect(self._new_project)
        self._open_button = QPushButton("Open project…")
        self._open_button.setCursor(Qt.PointingHandCursor)
        self._open_button.clicked.connect(self._open_project)
        make_default(self._new_button, self._open_button)
        actions.addWidget(self._new_button)
        actions.addWidget(self._open_button)
        actions.addStretch(1)
        column.addLayout(actions)

        recent_header = QLabel("RECENT PROJECTS")
        recent_header.setStyleSheet(
            f"color: {p.text_muted}; font-size: {app.typo.size_xs}pt; font-weight: {app.typo.weight_semibold};"
            " letter-spacing: 1px; margin-top: 8px;")
        column.addWidget(recent_header)

        self._list = QListWidget()
        self._list.setFrameShape(QListWidget.NoFrame)
        self._list.setSelectionMode(QListWidget.SingleSelection)
        self._list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._list.setContextMenuPolicy(Qt.CustomContextMenu)
        self._list.setStyleSheet(
            f"QListWidget {{ background: transparent; border: none; outline: none; }}"
            f"QListWidget::item {{ border-radius: 6px; }}"
            f"QListWidget::item:hover {{ background: {p.border}; }}"
            f"QListWidget::item:selected {{ background: {_tint(p.accent)}; }}"
            f"QListWidget::item:selected:hover {{ background: {_tint(p.accent, 0.22)}; }}")
        self._list.viewport().setCursor(Qt.PointingHandCursor)
        self._list.itemActivated.connect(self._activate_item)
        self._list.customContextMenuRequested.connect(self._show_menu)
        column.addWidget(self._list, 1)

        self._empty = QLabel("No recent projects yet.")
        self._empty.setStyleSheet(f"color: {p.text_hint}; font-style: italic;")
        column.addWidget(self._empty)

        self._reopen = QCheckBox("Reopen the last project at startup")
        self._reopen.toggled.connect(self._set_reopen)
        column.addWidget(self._reopen)
        hint = QLabel("You can also drop a project file on this window.")
        hint.setStyleSheet(f"color: {p.text_hint}; font-size: {app.typo.size_sm}pt;")
        column.addWidget(hint)
        return panel

    # ── Content ──────────────────────────────────────────────────────────────

    def refresh(self) -> None:
        """Read the recent list and the startup option again."""
        app = BudgieApp.instance()
        p = app.palette
        self._recent = describe_recent(self._projects.recent_projects(include_missing=True))
        self._list.clear()
        now = datetime.now()
        width = _WIDTH - _LEFT_WIDTH - 110
        for project in self._recent:
            gone = not project.exists
            name = QLabel(project.name)
            name.setStyleSheet(
                f"color: {p.text_hint if gone else p.text_primary}; font-weight: {app.typo.weight_semibold};"
                " background: transparent;")
            detail = QLabel(QFontMetrics(QFont(app.typo.family, app.typo.size_sm)).elidedText(line_text(project, now), Qt.ElideMiddle, width))
            detail.setStyleSheet(
                f"color: {p.text_hint if gone else p.text_muted}; font-size: {app.typo.size_sm}pt; background: transparent;")
            row = _RecentRow(name, detail)
            row.removeRequested.connect(partial(self._forget, project.path))
            item = QListWidgetItem(self._list)
            item.setSizeHint(row.sizeHint())
            item.setData(Qt.UserRole, str(project.path))
            self._list.setItemWidget(item, row)
        if self._list.count():
            self._list.setCurrentRow(0)
        self._empty.setVisible(not self._recent)
        self._list.setVisible(bool(self._recent))
        self._reopen.blockSignals(True)
        self._reopen.setChecked(self._projects.reopen_last)
        self._reopen.blockSignals(False)

    def _forget(self, path: Path) -> None:
        """Take a project off the recent list (the file is kept) and show the list again, once the click is over."""
        self._projects.forget_recent(path)
        QTimer.singleShot(0, self.refresh)

    def _project_of(self, item: Optional[QListWidgetItem]) -> Optional[RecentProject]:
        """The recent project a list item stands for."""
        if item is None:
            return None
        path = Path(item.data(Qt.UserRole))
        return next((project for project in self._recent if project.path == path), None)

    # ── Actions ──────────────────────────────────────────────────────────────

    @pyqtSlot()
    def _new_project(self) -> None:
        """Ask where to put a new project and create it."""
        if self._projects.is_opening:
            return
        path, _ = QFileDialog.getSaveFileName(self, "New project", f"untitled{PROJECT_SUFFIX}", FILE_FILTER)
        if path and not self._projects.new_project(path):
            QMessageBox.warning(self, "New project", self._projects.last_error)

    @pyqtSlot()
    def _open_project(self) -> None:
        """Ask for a project file and open it."""
        if self._projects.is_opening:
            return
        path, _ = QFileDialog.getOpenFileName(self, "Open project", "", FILE_FILTER)
        if path:
            self.open_path(Path(path))

    def open_path(self, path: Path) -> bool:
        """Start opening a project file. A spinner shows until it is open, or a message says why it cannot be.

        Parameters
        ----------
        path : Path
            The project file.

        Returns
        -------
        bool
            ``False`` when another project is still opening (nothing is started).
        """
        return self._projects.open_project_async(path, BudgieApp.instance().tasks)

    @pyqtSlot(QListWidgetItem)
    def _activate_item(self, item: QListWidgetItem) -> None:
        """Open the project of a list row (double click or Enter)."""
        project = self._project_of(item)
        if project is not None:
            self.open_path(project.path)

    @pyqtSlot(QPoint)
    def _show_menu(self, position: QPoint) -> None:
        """The right-click menu of a recent project."""
        item = self._list.itemAt(position)
        project = self._project_of(item)
        if project is None:
            return
        menu = QMenu(self)
        open_action = menu.addAction("Open")
        open_action.setEnabled(project.exists)
        show_action = menu.addAction("Show in folder")
        show_action.setEnabled(Path(project.folder).exists())
        forget_action = menu.addAction("Remove from list")
        chosen = menu.exec_(self._list.viewport().mapToGlobal(position))
        if chosen is open_action:
            self.open_path(project.path)
        elif chosen is show_action:
            QDesktopServices.openUrl(QUrl.fromLocalFile(project.folder))
        elif chosen is forget_action:
            self._projects.forget_recent(project.path)
            self.refresh()

    @pyqtSlot(bool)
    def _set_reopen(self, checked: bool) -> None:
        self._projects.reopen_last = checked

    # ── Window ───────────────────────────────────────────────────────────────

    def paintEvent(self, event) -> None:
        """Paint the rounded window: the dark panel on the left, the light one on the right."""
        p = BudgieApp.instance().palette
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        outline = QPainterPath()
        outline.addRoundedRect(QRectF(self.rect()), _RADIUS, _RADIUS)
        painter.setClipPath(outline)
        painter.fillRect(self.rect(), QColor(p.surface))
        painter.fillRect(0, 0, _LEFT_WIDTH, self.height(), QColor(p.sidebar_bg))
        painter.setClipping(False)
        painter.setPen(QColor(0, 0, 0, 40))     # dark and see-through: it shows on a light desktop, not on the dark panel
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), _RADIUS, _RADIUS)

    def mousePressEvent(self, event) -> None:
        """Move the window when the top strip is dragged (the window has no title bar)."""
        handle = self.windowHandle()
        if event.button() == Qt.LeftButton and event.y() < _DRAG_STRIP and handle is not None:
            handle.startSystemMove()
        super().mousePressEvent(event)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        """Accept a drag that carries a project file."""
        if project_in_drop(self._dropped(event), PROJECT_SUFFIX) is not None:
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        """Open the project file that was dropped."""
        path = project_in_drop(self._dropped(event), PROJECT_SUFFIX)
        if path is not None:
            event.acceptProposedAction()
            self.open_path(path)

    @staticmethod
    def _dropped(event) -> list[str]:
        """The local file paths of a drag or drop event."""
        return [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]

    def showEvent(self, event) -> None:
        """Read the recent list each time the window appears, and centre it on the screen it opens on."""
        self.refresh()
        screen = self.screen()
        if screen is not None and not event.spontaneous():
            self.move(screen.availableGeometry().center() - self.rect().center())
        super().showEvent(event)


class Launcher(QObject):
    """Keeps exactly one of the two windows on screen: the welcome window or the main window.

    Parameters
    ----------
    projects : ProjectManager
        Its ``projectChanged`` signal says which window to show.
    main : QWidget
        The main window.
    welcome : WelcomeWindow
        The welcome window.
    """

    def __init__(self, projects: ProjectManager, main: QWidget, welcome: WelcomeWindow) -> None:
        super().__init__(main)
        self._projects = projects
        self._main = main
        self._welcome = welcome
        projects.projectChanged.connect(self._on_project_changed)

    def begin(self) -> None:
        """Show the welcome window, and start opening the last project when the option is on and there is one."""
        self._welcome.show()
        recent = self._projects.recent_projects()
        if self._projects.reopen_last and recent:
            self._welcome.open_path(recent[0])      # a spinner shows; projectChanged then swaps the windows

    @pyqtSlot(object)
    def _on_project_changed(self, session: object) -> None:
        """Swap the windows. The new one is shown first, so the app never has no window (and quits)."""
        if session is None:
            self._welcome.show()
            self._main.hide()
        else:
            self._main.show()
            self._welcome.hide()


__all__ = ["Launcher", "WelcomeWindow"]
