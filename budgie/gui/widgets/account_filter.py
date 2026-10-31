"""
budgie/gui/widgets/account_filter.py

The accounts of the filter panel, grouped under the person who owns them. A person is a header with a box that is
checked, partly checked or not checked, and a chevron that folds the accounts away. Clicking the header checks or
unchecks all their accounts; each account can still be picked alone. What the widget gives back is a set of account
ids, so a person and their accounts can never disagree.
"""
from __future__ import annotations

from functools import partial
from typing import Optional

from PyQt5.QtCore import QSize, Qt, pyqtSignal
from PyQt5.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QToolButton, QVBoxLayout, QWidget

from budgie.gui.app import BudgieApp
from budgie.gui.widgets.layouts import clear_layout
from budgie.gui.logic.account_filter import Check, OwnerGroup, check_state
from budgie.ledger.ids import AccountId, PersonId

_CHEVRON = 14     # the width of the fold button of a person
_GAP = 6          # the space between the parts of a row
_BOX = 18         # a check box up to the start of its text
#: How far the accounts sit in: their boxes start under the name of their person, not under the person's box.
_INDENT = _CHEVRON + _GAP + _BOX
_QT_STATE = {Check.ALL: Qt.Checked, Check.SOME: Qt.PartiallyChecked, Check.NONE: Qt.Unchecked}


class _GroupBox(QCheckBox):
    """The box of a person: a click checks all their accounts, or unchecks all of them, never leaves it partial."""

    def __init__(self, text: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(text, parent)
        self.setTristate(True)      # partial is a state that the accounts set, not the user

    def nextCheckState(self) -> None:
        """A click on a partly checked box checks it (all the accounts of the person)."""
        self.setCheckState(Qt.Unchecked if self.checkState() == Qt.Checked else Qt.Checked)


class AccountFilter(QWidget):
    """Accounts under their owners, with a box for each.

    Every account is checked until the user unchecks it, and a new account is checked too. The choice is kept by
    account id across ``set_groups`` calls.

    Signals
    -------
    changed : pyqtSignal()
        The user checked or unchecked something, or ``check_all`` was asked to say so.
    """

    changed = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 2, 0, 2)
        self._layout.setSpacing(2)
        self._groups: list[OwnerGroup] = []
        self._unchecked: set[AccountId] = set()
        self._collapsed: set[Optional[PersonId]] = set()
        self._headers: dict[Optional[PersonId], _GroupBox] = {}
        self._chevrons: dict[Optional[PersonId], QToolButton] = {}
        self._bodies: dict[Optional[PersonId], QWidget] = {}
        self._boxes: dict[AccountId, QCheckBox] = {}

    # ── Content ──────────────────────────────────────────────────────────────

    def set_groups(self, groups: list[OwnerGroup]) -> None:
        """Show these groups. What was unchecked stays unchecked, and so does what was folded away.

        Parameters
        ----------
        groups : list[OwnerGroup]
            The persons with their accounts (see ``build_groups``), in the order to show.
        """
        clear_layout(self._layout)
        self._groups = groups
        self._headers, self._chevrons, self._bodies, self._boxes = {}, {}, {}, {}
        shown = {line.id for group in groups for line in group.accounts}
        self._unchecked &= shown
        self._collapsed &= {group.owner_id for group in groups}

        app = BudgieApp.instance()
        for group in groups:
            self._layout.addWidget(self._build_header(group, app))
            body = QWidget()
            lines = QVBoxLayout(body)
            lines.setContentsMargins(_INDENT, 0, 0, 0)
            lines.setSpacing(2)
            for line in group.accounts:
                lines.addWidget(self._build_account(line, app))
            self._bodies[group.owner_id] = body
            self._layout.addWidget(body)
            body.setVisible(group.owner_id not in self._collapsed)      # after it has a parent: a widget with none
                                                                         # that is shown is a window of its own
        self._refresh_headers()

    def _build_header(self, group: OwnerGroup, app: BudgieApp) -> QWidget:
        """The row of a person: chevron, box, colour dot, count."""
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(_GAP)

        chevron = QToolButton()
        chevron.setAutoRaise(True)
        chevron.setFixedSize(_CHEVRON, _CHEVRON)
        chevron.setIconSize(QSize(10, 10))
        chevron.setCursor(Qt.PointingHandCursor)
        chevron.clicked.connect(partial(self._toggle_folded, group.owner_id))
        self._chevrons[group.owner_id] = chevron
        layout.addWidget(chevron)

        box = _GroupBox(group.name)
        box.setStyleSheet(f"font-weight: {app.typo.weight_semibold};")
        box.clicked.connect(partial(self._on_group_clicked, group.owner_id))
        self._headers[group.owner_id] = box
        layout.addWidget(box)

        if group.color:
            layout.addWidget(self._dot(group.color, app))
        layout.addStretch()
        layout.addWidget(self._count(group.count, app))
        self._set_chevron(group.owner_id)
        return row

    def _build_account(self, line, app: BudgieApp) -> QWidget:
        """The row of an account: box, dot in the colour of its type, count."""
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(_GAP)
        box = QCheckBox(line.name)
        box.setChecked(line.id not in self._unchecked)
        box.toggled.connect(partial(self._on_account_toggled, line.id))
        self._boxes[line.id] = box
        layout.addWidget(box)
        layout.addWidget(self._dot(app.palette.account_color(line.type_name), app))
        layout.addStretch()
        layout.addWidget(self._count(line.count, app))
        return row

    @staticmethod
    def _dot(color: str, app: BudgieApp) -> QLabel:
        dot = QLabel("●")
        dot.setStyleSheet(f"color: {color}; font-size: {app.typo.size_xs - 1}pt;")
        return dot

    @staticmethod
    def _count(count: int, app: BudgieApp) -> QLabel:
        label = QLabel(str(count))
        label.setStyleSheet(f"color: {app.palette.text_hint}; font-size: {app.typo.size_sm}pt;")
        return label

    # ── What is checked ──────────────────────────────────────────────────────

    def checked_ids(self) -> set[AccountId]:
        """The accounts that are checked."""
        return {line.id for group in self._groups for line in group.accounts} - self._unchecked

    def all_ids(self) -> set[AccountId]:
        """Every account shown, checked or not."""
        return {line.id for group in self._groups for line in group.accounts}

    def all_checked(self) -> bool:
        """Whether every account is checked (the filter lets everything through)."""
        return not self._unchecked

    def check_all(self, emit: bool = True) -> None:
        """Check every account.

        Parameters
        ----------
        emit : bool
            Whether to emit ``changed`` (a reset of the whole panel emits once, after all its controls).
        """
        self._unchecked.clear()
        for box in self._boxes.values():
            box.blockSignals(True)
            box.setChecked(True)
            box.blockSignals(False)
        self._refresh_headers()
        if emit:
            self.changed.emit()

    def apply(self, accounts: Optional[set[AccountId]]) -> None:
        """Check what a filter state says, without reporting a change.

        Parameters
        ----------
        accounts : set[AccountId] or None
            The accounts to check; ``None`` checks every account.
        """
        shown = {line.id for group in self._groups for line in group.accounts}
        self._unchecked = set() if accounts is None else shown - set(accounts)
        for account_id, box in self._boxes.items():
            box.blockSignals(True)
            box.setChecked(account_id not in self._unchecked)
            box.blockSignals(False)
        self._refresh_headers()

    def check_header_state(self, owner_id: Optional[PersonId]) -> Check:
        """How much of one person's accounts is checked (``ALL`` for a person that is not shown)."""
        group = next((g for g in self._groups if g.owner_id == owner_id), None)
        return check_state(group, self._unchecked) if group is not None else Check.ALL

    def _on_account_toggled(self, account_id: AccountId, checked: bool) -> None:
        """The user (un)checked an account."""
        (self._unchecked.discard if checked else self._unchecked.add)(account_id)
        self._refresh_headers()
        self.changed.emit()

    def _on_group_clicked(self, owner_id: Optional[PersonId], _checked: bool = False) -> None:
        """The user clicked a person: check or uncheck all their accounts."""
        checked = self._headers[owner_id].checkState() == Qt.Checked
        group = next(g for g in self._groups if g.owner_id == owner_id)
        for line in group.accounts:
            (self._unchecked.discard if checked else self._unchecked.add)(line.id)
            box = self._boxes[line.id]
            box.blockSignals(True)
            box.setChecked(checked)
            box.blockSignals(False)
        self._refresh_headers()
        self.changed.emit()

    def _refresh_headers(self) -> None:
        """Set the box of each person from the state of their accounts."""
        for group in self._groups:
            box = self._headers[group.owner_id]
            box.blockSignals(True)
            box.setCheckState(_QT_STATE[check_state(group, self._unchecked)])
            box.blockSignals(False)

    # ── Folding ──────────────────────────────────────────────────────────────

    def is_folded(self, owner_id: Optional[PersonId]) -> bool:
        """Whether the accounts of a person are folded away."""
        return owner_id in self._collapsed

    def _toggle_folded(self, owner_id: Optional[PersonId], _checked: bool = False) -> None:
        """Fold or unfold the accounts of a person. What is checked does not change."""
        self._collapsed ^= {owner_id}
        self._bodies[owner_id].setVisible(owner_id not in self._collapsed)
        self._set_chevron(owner_id)

    def _set_chevron(self, owner_id: Optional[PersonId]) -> None:
        """Point the chevron of a person right when their accounts are folded away, down when they show."""
        icons = BudgieApp.instance().icons
        folded = owner_id in self._collapsed
        chevron = self._chevrons[owner_id]
        chevron.setIcon(icons.tinted("chevron_right" if folded else "chevron_down", BudgieApp.instance().palette.text_hint))
        chevron.setToolTip("Show the accounts" if folded else "Hide the accounts")


__all__ = ["AccountFilter"]
