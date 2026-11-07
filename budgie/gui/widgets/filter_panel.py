"""
budgie/gui/widgets/filter_panel.py

The filter panel shared by the Overview and the Transactions tab: search, accounts, groups, status, amount, dates and categories, saved filters, and the slide that shows and hides it.
"""
from __future__ import annotations

from functools import partial
from collections.abc import Callable, Hashable, Iterable
import datetime
from typing import Optional, Sequence

from PyQt5.QtWidgets import (
    QWidget,
    QFrame,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QToolButton,
    QCheckBox,
    QDateEdit,
    QDialog,
    QScrollArea,
    QSizePolicy,
    QMessageBox,
    QInputDialog,
    QGraphicsOpacityEffect,
)
from PyQt5.QtCore import (
    Qt, QSize, QDate, QPropertyAnimation, QEasingCurve, QParallelAnimationGroup,
    QVariantAnimation, QAbstractAnimation, pyqtSignal, pyqtSlot,
)
from PyQt5.QtGui import QPainter, QColor

from budgie.gui.app import BudgieApp
from budgie.gui.widgets.menus import ShadowLessQMenu
from budgie.ledger.records.groups import GroupRecord
from budgie.analysis.entries import CategoryGroup, Entry
from budgie.gui.style import painted_icon
from budgie.ledger.ids import AccountId, GroupId
from budgie.ledger.records.person import PersonRecord
from budgie.ledger.records.account import AccountRecord
from budgie.gui.logic.account_filter import build_groups
from budgie.gui.logic.filter_state import FilterState
from budgie.gui.logic import saved_filter
from budgie.gui.logic.category_filter import CategoryNode, all_leaf_keys, build_tree, expand_keys, selection_summary
from budgie.gui.dialogs.category_filter_dialog import CategoryFilterDialog
from budgie.gui.widgets.account_filter import AccountFilter
from budgie.gui.logic.group_filter import build_group_lines
from budgie.gui.widgets.group_filter import GroupFilter
from budgie.gui.widgets.layouts import clear_layout
from budgie.gui.widgets.period_bar import PeriodBar


class _CheckList(QWidget):
    """
    Vertical checkbox list with optional colored dots and muted counts.

    Items are ``(key, label, dot_color | None, count | None)``. Check state
    is preserved by key across ``set_items`` calls.
    """

    changed = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 2, 0, 2)
        self._layout.setSpacing(2)
        self._rows: list[tuple[object, QCheckBox]] = []

    def set_items(self, items: list[tuple]) -> None:
        prev = {key: cb.isChecked() for key, cb in self._rows}
        clear_layout(self._layout)
        self._rows = []

        app = BudgieApp.instance()
        for key, label, dot_color, count in items:
            row = QWidget()
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.setSpacing(6)

            checkbox = QCheckBox(label)
            checkbox.setChecked(prev.get(key, True))
            checkbox.toggled.connect(lambda _: self.changed.emit())
            row_layout.addWidget(checkbox)

            if dot_color:
                dot = QLabel("●")
                dot.setStyleSheet(
                    f"color: {dot_color}; font-size: {app.typo.size_xs - 1}pt;"
                )
                row_layout.addWidget(dot)
            row_layout.addStretch()

            if count is not None:
                count_lbl = QLabel(str(count))
                count_lbl.setStyleSheet(
                    f"color: {app.palette.text_hint};"
                    f" font-size: {app.typo.size_sm}pt;"
                )
                row_layout.addWidget(count_lbl)

            self._layout.addWidget(row)
            self._rows.append((key, checkbox))

    def checked_keys(self) -> set:
        return {key for key, cb in self._rows if cb.isChecked()}

    def keys(self) -> set:
        """Every key of the list, checked or not."""
        return {key for key, _ in self._rows}

    def check_only(self, key) -> None:
        """Check exactly the row matching ``key``, unchecking every other."""
        self.check_keys({key})

    def check_keys(self, keys: set) -> None:
        """Check exactly the rows whose key is in ``keys``, unchecking the rest."""
        for k, cb in self._rows:
            cb.blockSignals(True)
            cb.setChecked(k in keys)
            cb.blockSignals(False)
        self.changed.emit()

    def all_checked(self) -> bool:
        return all(cb.isChecked() for _, cb in self._rows)

    def set_all(self, checked: bool) -> None:
        for _, cb in self._rows:
            cb.blockSignals(True)
            cb.setChecked(checked)
            cb.blockSignals(False)
        self.changed.emit()


class _RangeSlider(QWidget):
    """
    Custom-painted dual-handle range slider.

    Flat gray track, accent fill between the handles, white handles with an
    accent border. Emits ``changed`` live while dragging.
    """

    changed = pyqtSignal()

    _MARGIN = 9
    _HANDLE_R = 7

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(26)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._lo_bound = 0.0
        self._hi_bound = 1.0
        self._lo = 0.0
        self._hi = 1.0
        self._drag: Optional[int] = None   # 0 = low handle, 1 = high handle

    def set_bounds(self, lo: float, hi: float) -> None:
        """Change the bounds. A handle at an extreme follows it; a handle the user moved stays, within the bounds."""
        if hi <= lo:
            hi = lo + 1.0
        at_lo, at_hi = self._lo == self._lo_bound, self._hi == self._hi_bound
        self._lo_bound, self._hi_bound = lo, hi
        self._lo = lo if at_lo else min(max(self._lo, lo), hi)
        self._hi = hi if at_hi else min(max(self._hi, lo), hi)
        self.update()

    def set_values(self, lo: float, hi: float) -> None:
        """Move the handles (within the bounds) without reporting a change."""
        self._lo = min(max(lo, self._lo_bound), self._hi_bound)
        self._hi = min(max(hi, self._lo_bound), self._hi_bound)
        self.update()

    def values(self) -> tuple[float, float]:
        return self._lo, self._hi

    def bounds(self) -> tuple[float, float]:
        """The lowest and the highest value the handles can take."""
        return self._lo_bound, self._hi_bound

    def reset(self) -> None:
        self._lo, self._hi = self._lo_bound, self._hi_bound
        self.update()

    # ── Coordinate mapping ───────────────────────────────────────────────────

    def _x_for(self, value: float) -> float:
        span = self._hi_bound - self._lo_bound
        usable = self.width() - 2 * self._MARGIN
        return self._MARGIN + (value - self._lo_bound) / span * usable

    def _value_for(self, x: float) -> float:
        span = self._hi_bound - self._lo_bound
        usable = max(1, self.width() - 2 * self._MARGIN)
        frac = min(1.0, max(0.0, (x - self._MARGIN) / usable))
        return self._lo_bound + frac * span

    # ── Painting ─────────────────────────────────────────────────────────────

    def paintEvent(self, event) -> None:
        p = BudgieApp.instance().palette
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        cy = self.height() / 2

        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(p.border))
        painter.drawRoundedRect(
            self._MARGIN, int(cy - 2), self.width() - 2 * self._MARGIN, 4, 2, 2
        )

        x_lo, x_hi = self._x_for(self._lo), self._x_for(self._hi)
        painter.setBrush(QColor(p.accent))
        painter.drawRoundedRect(int(x_lo), int(cy - 2), int(x_hi - x_lo), 4, 2, 2)

        painter.setBrush(QColor(BudgieApp.instance().palette.surface))
        pen = painter.pen()
        for x in (x_lo, x_hi):
            painter.setPen(QColor(p.accent))
            painter.drawEllipse(
                int(x - self._HANDLE_R), int(cy - self._HANDLE_R),
                2 * self._HANDLE_R, 2 * self._HANDLE_R,
            )
        painter.end()

    # ── Mouse interaction ────────────────────────────────────────────────────

    def mousePressEvent(self, event) -> None:
        x = event.pos().x()
        # Grab whichever handle is nearer to the click.
        self._drag = 0 if abs(x - self._x_for(self._lo)) <= abs(x - self._x_for(self._hi)) else 1
        self.mouseMoveEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag is None:
            return
        value = self._value_for(event.pos().x())
        if self._drag == 0:
            self._lo = min(value, self._hi)
        else:
            self._hi = max(value, self._lo)
        self.update()
        self.changed.emit()

    def mouseReleaseEvent(self, event) -> None:
        self._drag = None


class FilterPanel(QFrame):
    """
    280px filter panel: search, date range, accounts (grouped by person), status,
    amount range, categories, and a reset link.

    Emits ``changed`` whenever any control moves; the page re-filters.
    """

    changed = pyqtSignal()
    applied = pyqtSignal()      # another panel gave this one its state (see ``apply_state``)

    WIDTH = 280
    #: Whether the panel shares its state with the other panels (``FilterHub``). A panel of another page that
    #: filters for its own purpose (the Export page) sets it to false and keeps a filter of its own.
    SHARED = True
    #: Whether an account that holds no transaction is listed (a filter has nothing to filter in it; an export may
    #: still want to copy it).
    KEEP_EMPTY_ACCOUNTS = False
    #: Whether the date section says what the range is compared with ("Compared with February 2026"). The page of a
    #: panel that has no comparison to show (the Export page) sets it to false.
    SHOWS_COMPARISON = True

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("role", "filter-panel")
        self.setFixedWidth(self.WIDTH)
        self._fx = QGraphicsOpacityEffect(self)          # the fade of the slide
        self._fx.setOpacity(1.0)
        self.setGraphicsEffect(self._fx)
        self._slide: Optional[QAbstractAnimation] = None

        app = BudgieApp.instance()
        p = app.palette
        s = app.sizing

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        # Type-scoped: covers this scroll and the nested categories scroll
        # without cascading a `*` background over the panel's controls.
        scroll.setStyleSheet("QScrollArea { background: transparent; }")
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(s.spacing_md, s.spacing_sm, s.spacing_md, s.spacing_md)
        layout.setSpacing(2)
        scroll.setWidget(body)
        outer.addWidget(scroll)

        def section(title: str) -> None:
            lbl = QLabel(title.upper())
            lbl.setProperty("role", "filter-section")
            layout.addWidget(lbl)

        # The menu of the kept filters, opened by the button at the bottom of the panel
        self._saved_menu = ShadowLessQMenu(self)
        self._saved_menu.aboutToShow.connect(self._fill_saved_menu)

        # Search
        section("Search")
        self._search = QLineEdit()
        self._search.setPlaceholderText("Description or merchant…")
        self._search.setClearButtonEnabled(True)
        self._search.textChanged.connect(lambda _: self.changed.emit())
        layout.addWidget(self._search)

        # Date range
        section("Date")
        # The chips and the stepper name the range of the two boxes below and move it; the boxes stay the truth
        self._period = PeriodBar(self.SHOWS_COMPARISON)
        self._period.picked.connect(self._period_picked)
        self._period.customRequested.connect(lambda: self._date_from.setFocus())
        layout.addWidget(self._period)
        date_row = QHBoxLayout()
        date_row.setSpacing(6)
        self._date_from = QDateEdit()
        self._date_to = QDateEdit()
        for edit in (self._date_from, self._date_to):
            edit.setCalendarPopup(True)
            edit.setDisplayFormat("yyyy-MM-dd")
            edit.dateChanged.connect(self._date_edited)
        date_row.addWidget(self._date_from)
        to_lbl = QLabel("to")
        to_lbl.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Preferred)
        to_lbl.setStyleSheet(f"color: {p.text_muted};")
        date_row.addWidget(to_lbl)
        date_row.addWidget(self._date_to)
        layout.addLayout(date_row)

        # Accounts, under the person who owns them
        section("Persons & accounts")
        self._owners = AccountFilter()
        self._owners.changed.connect(self.changed)
        layout.addWidget(self._owners)

        # Groups: the union of the checked ones, and the transactions that are in none
        self._groups_title = QLabel("GROUPS")
        self._groups_title.setProperty("role", "filter-section")
        layout.addWidget(self._groups_title)
        self._groups = GroupFilter()
        self._groups.changed.connect(self.changed)
        layout.addWidget(self._groups)
        self._set_groups_visible(False)

        # Status
        section("Status")
        self._status = _CheckList()
        self._status.changed.connect(self.changed)
        self._status.set_items([
            ("auto",   "Auto-categorized", p.income, None),
            ("manual", "Manual",           p.accent, None),
            ("review", "Needs review",     p.amber, None),
        ])
        layout.addWidget(self._status)

        # Amount
        section("Amount")
        self._amount_lbl = QLabel("")
        self._amount_lbl.setStyleSheet(
            f"color: {p.text_muted}; font-size: {app.typo.size_sm}pt;"
        )
        layout.addWidget(self._amount_lbl)
        self._amount = _RangeSlider()
        self._amount.changed.connect(self._on_amount_changed)
        layout.addWidget(self._amount)

        # Categories: one button that says what is selected and opens the tree window
        cat_lbl = QLabel("CATEGORIES")
        cat_lbl.setProperty("role", "filter-section")
        layout.addWidget(cat_lbl)
        self._cat_button = QPushButton("All categories")
        self._cat_button.setObjectName("categoryFilterButton")
        self._cat_button.setCursor(Qt.PointingHandCursor)
        self._cat_button.setStyleSheet(
            f"#categoryFilterButton {{ text-align: left; padding: 6px 8px; background: {p.surface};"
            f" border: 1px solid {p.border}; border-radius: {s.radius_sm}px; color: {p.text_primary}; }}"
            f"#categoryFilterButton:hover {{ border-color: {p.accent}; }}"
        )
        self._cat_button.clicked.connect(self._open_categories)
        layout.addWidget(self._cat_button)

        # The category tree and what is unchecked in it (new categories start checked).
        self._cat_roots: list[CategoryNode] = []
        self._cat_unchecked: set = set()

        self._add_sections(layout, section)
        layout.addSpacing(s.spacing_md)
        reset = QPushButton("Reset all filters")
        reset.setProperty("role", "ghost")
        reset.setCursor(Qt.PointingHandCursor)
        reset.clicked.connect(self.reset)
        layout.addWidget(reset, alignment=Qt.AlignLeft)

        self._saved_button = QToolButton()
        self._saved_button.setText("Saved filters")
        self._saved_button.setPopupMode(QToolButton.InstantPopup)
        self._saved_button.setCursor(Qt.PointingHandCursor)
        self._saved_button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._saved_button.setMenu(self._saved_menu)
        layout.addWidget(self._saved_button)
        layout.addStretch()

        self._date_span: Optional[tuple[QDate, QDate]] = None
        if self.SHARED:
            app.filters.attach(self)        # the other panels follow this one
            self.changed.connect(self._publish)

    # =========================================================================
    # Data / state
    # =========================================================================

    def _add_sections(self, layout: QVBoxLayout, section: Callable[[str], None]) -> None:
        """Add sections below the categories. The panel has none of its own; a panel for another purpose adds them here.

        Parameters
        ----------
        layout : QVBoxLayout
            The layout of the panel; add the widgets to it. They should emit ``changed`` when they move.
        section : Callable[[str], None]
            Adds a heading of the panel's look to ``layout``.
        """

    @pyqtSlot()
    def _publish(self) -> None:
        """The user changed the filter: the panels of the other pages take the same state."""
        BudgieApp.instance().filters.publish(self)

    def _set_groups_visible(self, visible: bool) -> None:
        """Show the Groups section only when the ledger has groups."""
        self._groups_title.setVisible(visible)
        self._groups.setVisible(visible)

    def set_data(self, rows: list[Entry], persons: list[PersonRecord], categories: list[CategoryGroup],
                 accounts: list[AccountRecord], groups: Sequence[GroupRecord] = ()) -> None:
        """
        Rebuild data-driven sections (accounts under their persons, categories, spans) from the loaded rows.
        Check states are preserved by key.

        Parameters
        ----------
        rows : list[Entry]
            Every entry of the ledger.
        persons : list[PersonRecord]
            Every person.
        categories : list[CategoryGroup]
            The categories with their subcategories.
        accounts : list[AccountRecord]
            Every account, also the ones with no transaction.
        groups : Sequence[GroupRecord]
            Every group, also the ones with no transaction.
        """
        # Date and amount spans
        if rows:
            dates = [r.txn.date for r in rows]
            lo_d = min(dates).date()
            hi_d = max(dates).date()
            span = (QDate(lo_d.year, lo_d.month, lo_d.day),
                    QDate(hi_d.year, hi_d.month, hi_d.day))
            amounts = [float(r.txn.amount) for r in rows]
            self._amount.set_bounds(min(amounts), max(amounts))
        else:
            today = QDate.currentDate()
            span = (today, today)
            self._amount.set_bounds(0.0, 1.0)
        # A date at the end of the old span follows the new span; one the user picked stays.
        old = self._date_span
        self._date_span = span
        for edit, date, was in ((self._date_from, span[0], old[0] if old else None),
                                (self._date_to, span[1], old[1] if old else None)):
            if old is None or edit.date() == was:
                edit.blockSignals(True)
                edit.setDate(date)
                edit.blockSignals(False)
        self._sync_period()
        self._update_amount_label()

        # Accounts under their owners: counted by id, so two accounts with one name stay apart
        account_counts: dict[AccountId, int] = {}
        for entry in rows:
            account_counts[entry.account.id] = account_counts.get(entry.account.id, 0) + 1
        self._owners.set_groups(build_groups(persons, accounts, account_counts, self.KEEP_EMPTY_ACCOUNTS))

        # Groups
        lines, ungrouped = build_group_lines(groups, rows)
        self._groups.set_groups(lines, ungrouped)
        self._set_groups_visible(bool(lines))

        # Categories: a tree of type > category > subcategory, with the transactions filed at each
        counts: dict = {}
        for entry in rows:
            counts[entry.filter_key] = counts.get(entry.filter_key, 0) + 1
        type_names = [key[1] for key in counts if isinstance(key, tuple) and key[0] == "type"]
        self._cat_roots = build_tree(categories, counts, extra_type_keys=type_names)
        self._cat_unchecked &= all_leaf_keys(self._cat_roots)
        self._refresh_categories_button()

        waiting = BudgieApp.instance().filters.take_pending(self)
        if waiting is not None and not (waiting and self.apply_saved_text(waiting)):
            self._reset_controls()          # an empty text, or one this program cannot read: no filter

    def _sync_period(self, keep_custom: bool = False) -> None:
        """Show on the chips and the stepper which period the two date boxes hold (nothing is reported)."""
        span = None if self._date_span is None else (self._date_span[0].toPyDate(), self._date_span[1].toPyDate())
        self._period.show_range(self._date_from.date().toPyDate(), self._date_to.date().toPyDate(), span,
                                keep_custom=keep_custom)

    def _date_edited(self, _date: QDate) -> None:
        """A date box was changed by hand: the chips follow, and the page re-filters."""
        self._sync_period(keep_custom=True)
        self.changed.emit()

    def _period_picked(self, first: datetime.date, last: datetime.date) -> None:
        """A chip or a step chose a range: put it in the boxes, and report one change."""
        for edit, day in ((self._date_from, first), (self._date_to, last)):
            edit.blockSignals(True)
            edit.setDate(QDate(day.year, day.month, day.day))
            edit.blockSignals(False)
        self._sync_period()
        self.changed.emit()

    def state(self) -> FilterState:
        """Return the current filter snapshot for the page's matcher."""
        date_from = self._date_from.date()
        date_to = self._date_to.date()
        groups, ungrouped = self._groups.selection()
        return FilterState(
            search=self._search.text().strip().lower(),
            date_from=date_from.toPyDate(),
            date_to=date_to.toPyDate(),
            accounts=None if self._owners.all_checked() else self._owners.checked_ids(),
            statuses=None if self._status.all_checked() else self._status.checked_keys(),
            amount=self._amount.values(),
            categories=None if not self._cat_unchecked
                       else all_leaf_keys(self._cat_roots) - self._cat_unchecked,
            groups=groups,
            ungrouped=ungrouped,
        )

    def apply_state(self, state: FilterState) -> None:
        """Take the state of another panel. Nothing is reported as a change; ``applied`` says it happened.

        Parameters
        ----------
        state : FilterState
            What the other panel holds.
        """
        self.blockSignals(True)
        self._search.blockSignals(True)
        self._search.setText(state.search)
        self._search.blockSignals(False)
        for edit, date in ((self._date_from, state.date_from), (self._date_to, state.date_to)):
            if date is not None:
                edit.blockSignals(True)
                edit.setDate(QDate(date.year, date.month, date.day))
                edit.blockSignals(False)
        self._sync_period()
        self._owners.apply(None if state.accounts is None else set(state.accounts))
        for key, box in self._status._rows:
            box.blockSignals(True)
            box.setChecked(state.statuses is None or key in state.statuses)
            box.blockSignals(False)
        if state.amount is not None:
            self._amount.set_values(*state.amount)
        self._update_amount_label()
        self._cat_unchecked = (set() if state.categories is None
                               else set(all_leaf_keys(self._cat_roots) - set(state.categories)))
        self._refresh_categories_button()
        self._groups.apply(state.groups, state.ungrouped)
        self.blockSignals(False)
        self.applied.emit()

    # ── Kept filters ─────────────────────────────────────────────────────────

    def make_toggle(self) -> QToolButton:
        """The button that shows and hides this panel (a checkable funnel, checked while the panel is shown).

        Returns
        -------
        QToolButton
            A new button, already connected to ``slide_to``; the caller puts it in its topbar.
        """
        app = BudgieApp.instance()
        button = QToolButton()
        button.setProperty("role", "tool")
        button.setIcon(painted_icon("funnel", app.palette.text_muted))
        button.setIconSize(QSize(app.sizing.icon_sm, app.sizing.icon_sm))
        button.setCheckable(True)
        button.setChecked(True)
        button.setCursor(Qt.PointingHandCursor)
        button.setToolTip("Toggle filter panel")
        button.toggled.connect(self.slide_to)
        return button

    def slide_to(self, visible: bool) -> None:
        """Slide and fade the panel in or out.

        Parameters
        ----------
        visible : bool
            ``True`` to show the panel at its full width, ``False`` to fold it away.
        """
        if self._slide is not None:
            self._slide.stop()
        self.setMinimumWidth(0)

        slide = QPropertyAnimation(self, b"maximumWidth")
        slide.setDuration(200)
        slide.setEasingCurve(QEasingCurve.InOutCubic)
        slide.setStartValue(self.maximumWidth())
        slide.setEndValue(self.WIDTH if visible else 0)

        fade = QVariantAnimation()
        fade.setDuration(180)
        fade.setStartValue(float(self._fx.opacity()))
        fade.setEndValue(1.0 if visible else 0.0)
        fade.valueChanged.connect(lambda v: self._fx.setOpacity(float(v)))

        group = QParallelAnimationGroup(self)
        group.addAnimation(slide)
        group.addAnimation(fade)

        def _done() -> None:
            self._slide = None
            if visible:
                self.setFixedWidth(self.WIDTH)
        group.finished.connect(_done)
        self._slide = group
        group.start(QAbstractAnimation.DeleteWhenStopped)

    def universe(self) -> saved_filter.Universe:
        """What this panel can pick from, as the ledger is now (see ``saved_filter``)."""
        span = self._date_span
        return saved_filter.Universe(
            accounts=frozenset(self._owners.all_ids()),
            statuses=frozenset(self._status.keys()),
            categories=frozenset(all_leaf_keys(self._cat_roots)),
            groups=frozenset(self._groups.all_ids()),
            dates=None if span is None else (span[0].toPyDate(), span[1].toPyDate()),
            amounts=self._amount.bounds(),
        )

    def leaf_keys(self, keys: Iterable[Hashable]) -> frozenset[Hashable]:
        """The leaf keys of the category tree that roll-up keys stand for (see ``expand_keys``)."""
        return expand_keys(keys, self._cat_roots)

    def category_summary(self, keys: Iterable[Hashable]) -> str:
        """In words, the categories that roll-up keys stand for."""
        return selection_summary(self._cat_roots, self.leaf_keys(keys))

    def saved_text(self) -> str:
        """The filter in use, as the text that keeps it."""
        return saved_filter.encode(self.state(), self.universe())

    def apply_saved_text(self, text: str) -> bool:
        """Take a filter that was kept as text, without reporting a change.

        Parameters
        ----------
        text : str
            What ``saved_text`` made.

        Returns
        -------
        bool
            ``False`` when the text is not a filter this program can read (nothing changes).
        """
        state = saved_filter.decode(text, self.universe())
        if state is None:
            return False
        self.apply_state(state)
        return True

    def _fill_saved_menu(self) -> None:
        """Build the menu of the kept filters just before it opens."""
        menu = self._saved_menu
        menu.clear()
        app = BudgieApp.instance()
        if app.projects.path is None:
            menu.addAction("Open a project to keep filters").setEnabled(False)
            return
        names = list(app.projects.saved_filters())
        current = app.filters.current_name
        for name in names:
            action = menu.addAction(name)
            action.setCheckable(True)
            action.setChecked(name == current)
            action.triggered.connect(partial(self._use_saved, name))
        if not names:
            menu.addAction("No saved filters yet").setEnabled(False)
        menu.addSeparator()
        menu.addAction("Save current filter…").triggered.connect(self._save_current)
        if current in names:
            menu.addAction(f"Update “{current}”").triggered.connect(partial(self._keep, current))
        if names:
            remove = menu.addMenu("Delete")
            for name in names:
                remove.addAction(name).triggered.connect(partial(self._delete_saved, name))
        menu.addSeparator()
        remember = menu.addAction("Open projects with the last filter")
        remember.setCheckable(True)
        remember.setChecked(app.projects.remember_filter)
        remember.setToolTip("Off: a project opens with every transaction in view")
        remember.toggled.connect(app.projects.set_remember_filter)

    def _use_saved(self, name: str, _checked: bool = False) -> None:
        """Apply a kept filter to every panel."""
        text = BudgieApp.instance().projects.saved_filters().get(name)
        if text is None or not self.apply_saved_text(text):
            QMessageBox.warning(self.window(), "Saved filters", f"The filter “{name}” cannot be read.")
            return
        self.changed.emit()
        BudgieApp.instance().filters.current_name = name

    def _save_current(self, _checked: bool = False) -> None:
        """Ask for a name and keep the filter in use under it."""
        name, ok = QInputDialog.getText(self.window(), "Save filter", "Name of the filter:")
        name = name.strip()
        if not ok or not name:
            return
        if name in BudgieApp.instance().projects.saved_filters():
            answer = QMessageBox.question(self.window(), "Save filter", f"Replace the filter “{name}”?")
            if answer != QMessageBox.Yes:
                return
        self._keep(name)

    def _keep(self, name: str, _checked: bool = False) -> None:
        """Keep the filter in use under ``name``."""
        app = BudgieApp.instance()
        app.projects.save_filter(name, self.saved_text())
        app.filters.current_name = name

    def _delete_saved(self, name: str, _checked: bool = False) -> None:
        """Forget a kept filter."""
        app = BudgieApp.instance()
        app.projects.delete_filter(name)
        if app.filters.current_name == name:
            app.filters.current_name = None

    def reset(self) -> None:
        """Restore every control to its pass-everything default."""
        self._reset_controls()
        self.changed.emit()

    def focus_group(self, group_id: GroupId) -> None:
        """Clear the filter, then show only one group (one change is reported).

        Parameters
        ----------
        group_id : GroupId
            The group to isolate; it must be one of the groups the panel shows.
        """
        self._reset_controls()
        self._groups.apply(frozenset({group_id}), False)
        self.changed.emit()

    def _reset_controls(self) -> None:
        """Put every control back to its pass-everything default, without reporting it."""
        self.blockSignals(True)
        self._search.clear()
        if self._date_span:
            for edit, date in ((self._date_from, self._date_span[0]),
                               (self._date_to, self._date_span[1])):
                edit.blockSignals(True)
                edit.setDate(date)
                edit.blockSignals(False)
        self._sync_period()
        self._cat_unchecked.clear()
        self._refresh_categories_button()
        self._owners.check_all(emit=False)
        self._groups.check_all(emit=False)
        for _, cb in self._status._rows:
            cb.blockSignals(True)
            cb.setChecked(True)
            cb.blockSignals(False)
        self._amount.reset()
        self._update_amount_label()
        self.blockSignals(False)

    def focus_category(self, key) -> None:
        """Scope the category filter to exactly ``key`` (see ``focus_categories``)."""
        self.focus_categories({key})

    def focus_categories(self, keys: set) -> None:
        """Scope the category filter to exactly ``keys``.

        Parameters
        ----------
        keys : set
            Keys in the roll-up vocabulary of the other pages: ``"uncat"``, ``("type", name)``, ``("cat", id)``
            (the category and every subcategory below it) or ``("sub", id)``.
        """
        wanted = expand_keys(keys, self._cat_roots)
        self._cat_unchecked = set(all_leaf_keys(self._cat_roots) - wanted)
        self._refresh_categories_button()
        self.changed.emit()

    def _selected_leaves(self) -> frozenset:
        """The leaf keys of the category tree that pass the filter."""
        return all_leaf_keys(self._cat_roots) - self._cat_unchecked

    def _refresh_categories_button(self) -> None:
        """Say on the button what the category filter selects."""
        summary = selection_summary(self._cat_roots, self._selected_leaves())
        room = self.WIDTH - 2 * 14 - 24
        self._cat_button.setText(self._cat_button.fontMetrics().elidedText(summary, Qt.ElideRight, room))
        self._cat_button.setToolTip(summary)

    def _open_categories(self) -> None:
        """Open the tree window; Apply sets the filter."""
        dialog = CategoryFilterDialog(self._cat_roots, self._selected_leaves(), parent=self.window())
        if dialog.exec_() != QDialog.Accepted:
            return
        self._cat_unchecked = set(all_leaf_keys(self._cat_roots) - dialog.selected())
        self._refresh_categories_button()
        self.changed.emit()

    def _on_amount_changed(self) -> None:
        self._update_amount_label()
        self.changed.emit()

    def _update_amount_label(self) -> None:
        lo, hi = self._amount.values()
        self._amount_lbl.setText(f"${lo:,.0f}  –  ${hi:,.0f}")
