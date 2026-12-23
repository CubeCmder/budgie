"""
Budgie PyQt5 application: the main window, the sidebar and the page stack.

Run from the project root:
    uv run python -m budgie.gui.app
"""
from __future__ import annotations

import sys
from collections.abc import Callable
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar, cast

from PyQt5.QtCore import Qt, pyqtSlot
from PyQt5.QtGui import QColor, QFont, QIcon, QKeySequence, QPalette
from PyQt5.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QShortcut,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from budgie.gui.logic.history_rows import step_note
from budgie.gui.views import _TOOLS, _VIEWS
from budgie.gui.filter_hub import FilterHub
from budgie.gui.filter_memory import FilterMemory
from budgie.gui.project_manager import ProjectManager
from budgie.gui.tasks import TaskManager
from budgie.gui.widgets.busy import OpeningFeedback
from budgie.gui.widgets.lazy import ReloadingPage
from budgie.gui.widgets.transparent import make_transparent
from budgie.gui.dialogs.unsaved import settle_unsaved
from budgie.session.history import label_of
from budgie.gui.style import ColorPalette, Icons, Sizing, Typography, build_stylesheet
from budgie.viewmodels.keys import Key, group_id_of

_ASSETS = Path(__file__).resolve().parents[1] / "assets"

# Windows groups taskbar buttons by this id; without our own, the app shows under python.exe with its icon.
APP_USER_MODEL_ID = "Budgie.Desktop"


def app_icon() -> QIcon:
    """The application icon (the budgie holding a coin), used by the window frame, taskbar and dialogs.

    Returns
    -------
    QIcon
        Built from ``assets/app_icon.png``; Qt scales it to every size the platform asks for.
        Empty when the file is missing (the window then shows the platform default).
    """
    return QIcon(str(_ASSETS / "app_icon.png"))


def _claim_taskbar_identity() -> None:
    """On Windows, give the process its own app id so the taskbar shows our icon, not python.exe's.

    Must run before the first window is shown. Does nothing on other platforms or when the call fails.
    """
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)  # type: ignore[attr-defined]
    except (AttributeError, OSError):
        pass


# ── Application manager ────────────────────────────────────────────────────────

class BudgieApp(QApplication):
    """
    Single manager for the PyQt5 application.

    Owns all style tokens, icon registry, the global QSS, and the
    ``ProjectManager`` (open project + recent list).
    Access via ``BudgieApp.instance()`` from any widget.
    """

    _instance: ClassVar[BudgieApp | None] = None

    # ``QApplication.palette`` is a method; ours holds the colour tokens. Declared here so a type checker reads the
    # attribute that ``__init__`` sets and not the method it hides.
    palette: ColorPalette  # type: ignore[assignment]

    def __init__(self, argv: list[str]) -> None:
        super().__init__(argv)
        BudgieApp._instance = self

        self.palette  = ColorPalette()
        self.typo     = Typography()
        self.sizing   = Sizing()
        self.projects = ProjectManager(self)
        self.tasks    = TaskManager(self.projects, self)
        self.filters  = FilterHub()      # the filter the Dashboard and Transactions pages share
        self.filter_memory = FilterMemory(self.projects, self.filters, self)
        self.aboutToQuit.connect(self.filter_memory.flush)
        self.aboutToQuit.connect(self.tasks.shutdown)

        _icons_dir = Path(__file__).parent / "icons"
        self.icons = Icons(_icons_dir)

        # Backward-compat alias for existing pages
        self.resources = SimpleNamespace(icons=self.icons)

        self.setFont(QFont(self.typo.family, self.typo.size_body))

        self._quiet_tooltips()

        # Tooltip colors are also set on the palette: Windows paints the
        # tooltip panel through the palette, and the QSS QToolTip rule alone
        # leaves it dark there. (QApplication.palette() is the static
        # overload - self.palette holds our ColorPalette tokens.)
        qpal = QApplication.palette()
        qpal.setColor(QPalette.ToolTipBase, QColor(self.palette.surface))
        qpal.setColor(QPalette.ToolTipText, QColor(self.palette.text_primary))
        self.setPalette(qpal)

        self.setStyleSheet(build_stylesheet(self.palette, self.typo, self.sizing))

    @staticmethod
    def _quiet_tooltips() -> None:
        """Turn the tooltip animation off, for the whole process.

        Windows animates a tooltip as it shows (a roll-out) and Qt waits for it: about 200 ms a call, so a chart that shows
        a tip as the pointer crosses its parts stalled the whole window. Without the animation a call is about 17 ms.
        """
        QApplication.setEffectEnabled(Qt.UIEffect.UI_AnimateTooltip, False)

    @classmethod
    def instance(cls) -> "BudgieApp":
        """Typed override of ``QApplication.instance()``."""
        return cast("BudgieApp", super().instance())


# ── Placeholder pages ──────────────────────────────────────────────────────────

class PlaceholderPage(QWidget):
    """Placeholder page with title, subtitle, and dashed card."""

    def __init__(self, title: str, subtitle: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        app = BudgieApp.instance()
        p   = app.palette
        s   = app.sizing

        outer = QVBoxLayout(self)
        outer.setContentsMargins(s.spacing_page, 28, s.spacing_page, 28)
        outer.setSpacing(s.spacing_md)

        header = QWidget()
        make_transparent(header, border=False)
        header_layout = QVBoxLayout(header)
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(4)

        title_lbl = QLabel(title)
        title_lbl.setProperty("role", "page-title")
        header_layout.addWidget(title_lbl)

        sub_lbl = QLabel(subtitle)
        sub_lbl.setProperty("role", "page-subtitle")
        header_layout.addWidget(sub_lbl)

        outer.addWidget(header)

        card = QFrame()
        card.setProperty("role", "card-placeholder")
        card_layout = QVBoxLayout(card)
        card_layout.setAlignment(Qt.AlignCenter)
        card_layout.setSpacing(s.spacing_sm)

        icon_lbl = QLabel("⬜")
        icon_lbl.setAlignment(Qt.AlignCenter)
        icon_lbl.setProperty("role", "muted")
        icon_lbl.setStyleSheet(
            f"color: {p.text_muted}; font-size: {app.typo.size_h1 + 12}pt; border: none;"
        )
        card_layout.addWidget(icon_lbl)

        hint_lbl = QLabel(f"{title} — coming in a future phase")
        hint_lbl.setAlignment(Qt.AlignCenter)
        hint_lbl.setProperty("role", "muted")
        hint_lbl.setStyleSheet(
            f"color: {p.text_muted}; font-size: {app.typo.size_lg}pt; border: none;"
        )
        card_layout.addWidget(hint_lbl)

        outer.addWidget(card, stretch=1)


# ── Main window ────────────────────────────────────────────────────────────────

class MainWindow(QMainWindow):
    """Top-level application window."""

    def __init__(self) -> None:
        # Imported here: these modules resolve BudgieApp from this module,
        # so importing them at the top level would be circular.
        from budgie.gui.widgets.history_widgets import UndoNote
        from budgie.gui.widgets.sidebar import Sidebar
        from budgie.gui.pages.accounts_page import AccountsPage
        from budgie.gui.dialogs.import_wizard import ImportPage
        # Pages that are already ported; the others show a placeholder.
        from budgie.gui.pages.categories_page import CategoriesPage
        from budgie.gui.dialogs.group_dialogs import group_colors
        from budgie.gui.pages.groups_page import GroupsPage
        from budgie.viewmodels.groups import GroupsViewModel
        from budgie.gui.pages.audit_page import AuditPage
        from budgie.gui.pages.export_page import ExportPage
        from budgie.gui.pages.ledger_page import LedgerPage
        # The pages that are views of a viewmodel are made here, the composition root: it gives each its viewmodel, the
        # colours of the palette, and where to go from it (a callback, until there is a shell viewmodel).
        groups = GroupsViewModel(BudgieApp.instance().projects.workspace, group_colors(), self._analyze_group)
        self._page_factories: dict[str, Callable[[], QWidget]] = {
            "Ledger": LedgerPage,
            "Categories": CategoriesPage,
            "Groups": partial(GroupsPage, groups),
            "Accounts & Persons": AccountsPage,
            "Import": ImportPage,
            "Export": ExportPage,
            "Audit": AuditPage,
        }
        super().__init__()
        app = BudgieApp.instance()
        p   = app.palette
        icons = app.icons
        self.setWindowTitle("Budgie")
        self.resize(1200, 720)
        self.setMinimumSize(900, 560)
        self.setStyleSheet(f"QMainWindow {{ background: {p.main_bg}; }}")
        self.setWindowIcon(app_icon())
        central = QWidget()
        self.setCentralWidget(central)
        self._feedback = OpeningFeedback(self, app.projects)    # the spinner while a project opens

        layout = QHBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.sidebar = Sidebar()
        self.stack = QStackedWidget()

        def _nav_icon(icon_name: str | None):
            """Two-state icon: resting sidebar tint, lightened when checked/hovered."""
            if not icon_name:
                return None
            return icons.state_tinted(icon_name, p.sidebar_text, p.sidebar_active_text)

        self._pages: dict[str, QWidget] = {}
        self._page_index: dict[str, int] = {}

        def _make_page(title: str, subtitle: str) -> QWidget:
            """Real page when one is registered, placeholder otherwise."""
            factory = self._page_factories.get(title)
            page = factory() if factory else PlaceholderPage(title, subtitle)
            self._pages[title] = page
            self._page_index[title] = self.stack.count()
            return page

        views_sidebar_section = self.sidebar.createSection("Views")
        for idx, (title, subtitle, icon_name) in enumerate(_VIEWS):
            self.stack.addWidget(_make_page(title, subtitle))
            self.sidebar.addButton(views_sidebar_section, title, cb=lambda _, i=idx: self._switch_page(i), icon=_nav_icon(icon_name))

        tools_sidebar_section = self.sidebar.createSection("Tools")
        offset = len(_VIEWS)
        for idx, (title, subtitle, icon_name) in enumerate(_TOOLS):
            self.stack.addWidget(_make_page(title, subtitle))
            abs_idx = idx + offset
            self.sidebar.addButton(tools_sidebar_section, title, cb=lambda _, i=abs_idx: self._switch_page(i), icon=_nav_icon(icon_name))

        # The Ledger page holds the Dashboard and the Transactions page as its tabs; they keep their own names here.
        ledger = self._pages["Ledger"]
        self._pages["Dashboard"], self._pages["Transactions"] = ledger.dashboard, ledger.transactions
        self._page_index["Dashboard"] = self._page_index["Transactions"] = self._page_index["Ledger"]

        # Cross-page: "View all matches" on Categories lands on Transactions
        # pre-filtered to the clicked node's category bucket.
        self._pages["Categories"].showTransactions.connect(self._show_transactions_for)

        # Cross-page: the Dashboard's "View all" link on the Recent card.
        self._pages["Dashboard"].viewTransactions.connect(self._show_transactions)

        # Cross-page: the Dashboard's breakdown pie lands on Transactions
        # scoped to the clicked slice / current pie view.
        self._pages["Dashboard"].showTransactionsFor.connect(
            self._show_transactions_for_keys
        )
        self._pages["Dashboard"].showTransactionsInPeriod.connect(self._show_transactions_in_period)

        layout.addWidget(self.sidebar)
        layout.addWidget(self.stack, stretch=1)

        app.projects.projectChanged.connect(self._on_project_changed)
        app.projects.saveFailed.connect(self._on_save_failed)
        app.projects.dirtyChanged.connect(self._update_title)

        # Every edit is a change of the project, so any of them can be undone.
        QShortcut(QKeySequence.Undo, self, activated=self._undo)
        for sequence in (QKeySequence.Redo, QKeySequence("Ctrl+Shift+Z")):
            QShortcut(sequence, self, activated=self._redo)
        QShortcut(QKeySequence.Save, self, activated=self._save)
        QShortcut(QKeySequence("Ctrl+H"), self, activated=self.sidebar.history_bar.open_history)
        bar = self.sidebar.history_bar
        bar.undoRequested.connect(self._undo)
        bar.redoRequested.connect(self._redo)
        bar.jumpRequested.connect(self._jump)
        bar.popup.jumpRequested.connect(self._jump)
        self.note = UndoNote(self.stack)

    def _switch_page(self, index: int) -> None:
        ledger = self._pages["Ledger"]
        if ledger.in_drill:
            ledger.leave_drill()         # a click on the sidebar (or a jump) ends what was clicked on the Overview
        self.stack.setCurrentIndex(index)
        page = self.stack.currentWidget()
        if hasattr(page, "refresh_if_stale"):
            page.refresh_if_stale()      # a page the window does not show yet (and so gets no show event)
        self.sidebar.set_active(index)

    def _undo(self) -> None:
        """Undo the last change of the open project, if any, and say what was undone."""
        projects = BudgieApp.instance().projects
        if projects.session is not None and projects.session.can_undo:
            preview = projects.undo()
            if preview is not None:
                self.note.show_note(step_note("undo", label_of(preview.label)), "Redo", self._redo)

    def _redo(self) -> None:
        """Redo the last undone change of the open project, if any, and say what was redone."""
        projects = BudgieApp.instance().projects
        if projects.session is not None and projects.session.can_redo:
            preview = projects.redo()
            if preview is not None:
                self.note.show_note(step_note("redo", label_of(preview.label)), "Undo", self._undo)

    def _jump(self, position: int) -> None:
        """Go to a point of the history (all the steps at once) and say where the project stands now.

        Parameters
        ----------
        position : int
            Commits applied after the jump; 0 is the start. Ignored when no project is open or it is out of range.
        """
        projects = BudgieApp.instance().projects
        if projects.session is None:
            return
        before = projects.history().applied
        try:
            steps = projects.jump_to(position)
        except IndexError:
            return
        if steps:
            current = projects.history().current
            self.note.show_note(step_note("jump", current.label if current else ""), "Back", lambda: self._jump(before))

    def _save(self) -> None:
        """Save the open project now (Ctrl+S). Does nothing when nothing is unsaved; a failure is reported."""
        projects = BudgieApp.instance().projects
        if projects.is_dirty:
            projects.save()

    def closeEvent(self, event) -> None:
        """Ask about unsaved changes before the window closes; cancel the close if the user stays."""
        if settle_unsaved(BudgieApp.instance().projects, self):
            event.accept()
        else:
            event.ignore()

    def _on_save_failed(self, message: str) -> None:
        """Tell the user that a change could not be saved (it stays in memory; the next change retries)."""
        QMessageBox.warning(self, "Could not save the project", message)

    def _analyze_group(self, group: Key) -> None:
        """Show the Overview with every filter cleared and only this group checked ("Analyze" on the Groups page)."""
        self._switch_page(self._page_index["Ledger"])
        self._pages["Ledger"].show_view("overview")      # first, so a page that was stale knows the group
        self._pages["Dashboard"].focus_group(group_id_of(group))

    def _show_transactions(self) -> None:
        """Jump to the Transactions tab of the Ledger page, with the filter as it is."""
        self._switch_page(self._page_index["Ledger"])
        self._pages["Ledger"].show_view("transactions")

    def _show_transactions_for(self, key) -> None:
        """Jump to the Transactions tab scoped to one category filter key."""
        self._show_transactions()
        self._pages["Transactions"].focus_category(key)

    def _show_transactions_for_keys(self, keys: set) -> None:
        """Show the transactions of the categories clicked on the Overview, within the filter (it is not changed)."""
        self._switch_page(self._page_index["Ledger"])
        self._pages["Ledger"].drill_into_categories(keys)

    def _show_transactions_in_period(self, first, last) -> None:
        """Show the transactions of the period clicked on the Overview, within the filter (it is not changed)."""
        self._switch_page(self._page_index["Ledger"])
        self._pages["Ledger"].drill_into_period(first, last)

    @pyqtSlot(object)
    def _on_project_changed(self, session) -> None:
        """Reflect the open project in the window title."""
        self._pages["Ledger"].leave_drill()
        self._update_title()

    @pyqtSlot()
    def _update_title(self) -> None:
        """``Budgie — name`` for the open project, with a dot while it has unsaved changes."""
        projects = BudgieApp.instance().projects
        if projects.session is None:
            self.setWindowTitle("Budgie")
        else:
            self.setWindowTitle(f"Budgie — {projects.name}{' ●' if projects.is_dirty else ''}")


# ── Entry point ────────────────────────────────────────────────────────────────

def start() -> None:
    """Create the application and run it: the most recent project opens by itself, else the welcome window shows."""
    _claim_taskbar_identity()
    app = BudgieApp(sys.argv)
    app.setWindowIcon(app_icon())      # every window and dialog inherits it
    from budgie.gui.welcome import Launcher, WelcomeWindow    # here: both import this module

    window = MainWindow()
    launcher = Launcher(app.projects, window, WelcomeWindow(app.projects))
    launcher.begin()
    sys.exit(app.exec_())


if __name__ == "__main__":
    start()
