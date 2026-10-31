"""
budgie/gui/pages/accounts_page.py

Accounts & Persons combined view (§5 of the design spec).

Accounts group under their owning person: person section headers with a
colored avatar and balance change, single-row account cards beneath, dashed
"add another" placeholders throughout, and an amber "Unassigned" bucket at
the bottom for accounts without an owner.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from typing import Callable, Optional
from uuid import uuid4

from PyQt5.QtWidgets import (
    QWidget,
    QFrame,
    QVBoxLayout,
    QHBoxLayout,
    QFormLayout,
    QLabel,
    QLineEdit,
    QComboBox,
    QPushButton,
    QToolButton,
    QDialog,
    QScrollArea,
    QMessageBox,
)
from PyQt5.QtCore import Qt, QSize, pyqtSlot
from PyQt5.QtGui import QPixmap, QPainter, QColor, QFont, QPen, QCursor

from budgie.gui.app import BudgieApp
from budgie.gui.widgets.menus import ShadowLessQMenu
from budgie.gui.style import painted_icon
from budgie.ledger.accounts import account_name_taken
from budgie.ledger.ids import AccountId, PersonId
from budgie.ledger.records.account import AccountRecord, AccountType, SignConvention
from budgie.ledger.records.person import PersonRecord
from budgie.ledger.state import LedgerState
from budgie.gui.widgets.dialog_buttons import make_default
from budgie.gui.widgets.lazy import ReloadingPage

# Rotation used when creating persons, so avatars land on palette colors
# instead of Person's random default.
def _person_palette() -> list[str]:
    p = BudgieApp.instance().palette
    return [p.income, p.savings, p.accent, p.expense, p.amber, p.transfer]


def _type_pill_color(account_type: AccountType) -> str:
    """Pill color per account kind (mapped onto the app's semantic palette)."""
    p = BudgieApp.instance().palette
    return {
        AccountType.CHECKING:    p.accent,
        AccountType.CREDIT_CARD: p.expense,
        AccountType.INVESTMENT:  p.savings,
        AccountType.SAVINGS:     p.income,
        AccountType.LOAN:        p.amber,
        AccountType.CASH:        p.text_muted,
    }[account_type]


_BALANCE_LABEL = {
    AccountType.CHECKING:    "available",
    AccountType.SAVINGS:     "available",
    AccountType.CASH:        "available",
    AccountType.CREDIT_CARD: "owing",
    AccountType.LOAN:        "owing",
    AccountType.INVESTMENT:  "market value",
}

_SIGN_OPTIONS: list[tuple[str, Optional[SignConvention]]] = [
    ("Auto — follow account type", None),
    ("Positive is expense (credit cards)", SignConvention.PositiveIsExpense),
    ("Negative is expense (checking/savings)", SignConvention.NegativeIsExpense),
]


def _rgba(hex_color: str, alpha: float) -> str:
    color = QColor(hex_color)
    return f"rgba({color.red()}, {color.green()}, {color.blue()}, {alpha})"


#: What the total of this page means. It is not the Dashboard's Net, which leaves out transfers and savings and follows the filter.
BALANCE_CHANGE_TIP = (
    "Balance change: the sum of every transaction of the accounts, transfers and savings included, whatever the filter.\n"
    "The Dashboard's Net is income minus expenses only, so the two differ by the transfers."
)


def _money(amount: float) -> str:
    sign = "−" if amount < 0 else ""
    return f"{sign}${abs(amount):,.2f}"


def _avatar(initial: str, color: str, px: int = 26, dashed: bool = False) -> QPixmap:
    """Circular person avatar; dashed outline variant for the Unassigned bucket."""
    scale = 2
    pixmap = QPixmap(px * scale, px * scale)
    pixmap.setDevicePixelRatio(scale)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    if dashed:
        pen = QPen(QColor(color), 1.4)
        pen.setStyle(Qt.DashLine)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawEllipse(1, 1, px - 2, px - 2)
        painter.setPen(QColor(color))
    else:
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(color))
        painter.drawEllipse(0, 0, px, px)
        painter.setPen(QColor("#FFFFFF"))
    font = QFont(BudgieApp.instance().typo.family)
    font.setPixelSize(int(px * 0.5))
    font.setWeight(QFont.DemiBold)
    painter.setFont(font)
    painter.drawText(0, 0, px, px, Qt.AlignCenter, initial)
    painter.end()
    return pixmap


# ── Hover-action container ─────────────────────────────────────────────────────

class _HoverArea(QFrame):
    """
    Frame whose registered action buttons appear only on hover.

    Buttons keep their layout slot while hidden (``setRetainSizeWhenHidden``)
    so the row's alignment never shifts.
    """

    def __init__(self, role: str | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        if role:
            self.setProperty("role", role)
        self._hover_buttons: list[QToolButton] = []

    def make_action(self, icon, tooltip: str, callback: Callable,
                    danger: bool = False) -> QToolButton:
        """Build, register, and return a hover-revealed icon button."""
        btn = QToolButton()
        btn.setProperty("role", "tool")
        if danger:
            btn.setProperty("danger", "true")
        btn.setIcon(icon)
        btn.setIconSize(QSize(14, 14))
        btn.setFixedSize(26, 26)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setToolTip(tooltip)
        btn.clicked.connect(callback)
        policy = btn.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        btn.setSizePolicy(policy)
        btn.hide()
        self._hover_buttons.append(btn)
        return btn

    def enterEvent(self, event) -> None:
        for btn in self._hover_buttons:
            btn.show()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        for btn in self._hover_buttons:
            btn.hide()
        super().leaveEvent(event)


# ── Dialogs ────────────────────────────────────────────────────────────────────

class PersonDialog(QDialog):
    """Minimal name editor for creating or renaming a person."""

    def __init__(self, name: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Rename Person" if name else "New Person")
        self.setModal(True)
        self.setMinimumWidth(300)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 12)
        layout.setSpacing(10)
        form = QFormLayout()
        self._name = QLineEdit(name)
        form.addRow("Name", self._name)
        layout.addLayout(form)

        footer = QHBoxLayout()
        footer.addStretch()
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        footer.addWidget(cancel_btn)
        save_btn = QPushButton("Save")
        save_btn.setProperty("role", "primary")
        save_btn.clicked.connect(self.accept)
        footer.addWidget(save_btn)
        make_default(save_btn, cancel_btn)
        layout.addLayout(footer)
        self._name.setFocus()

    def accept(self) -> None:
        if not self._name.text().strip():
            QMessageBox.warning(self, "Invalid name", "Name cannot be empty.")
            return
        super().accept()

    def name(self) -> str:
        return self._name.text().strip()


class AccountDialog(QDialog):
    """Create/edit form for an account: name, type, institution, owner, sign."""

    def __init__(
        self,
        persons: list[PersonRecord],
        account: Optional[AccountRecord] = None,
        preselect_owner: Optional[PersonRecord] = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._persons = persons
        self._account = account
        self.setWindowTitle("Edit Account" if account else "New Account")
        self.setModal(True)
        self.setMinimumWidth(360)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 12)
        layout.setSpacing(10)
        form = QFormLayout()
        form.setSpacing(8)

        self._name = QLineEdit()
        self._type = QComboBox()
        for account_type in AccountType:
            self._type.addItem(str(account_type))
        self._institution = QLineEdit()
        self._owner = QComboBox()
        self._owner.addItem("— unassigned —")
        for person in persons:
            self._owner.addItem(person.name)
        self._sign = QComboBox()
        for label, _value in _SIGN_OPTIONS:
            self._sign.addItem(label)

        form.addRow("Name", self._name)
        form.addRow("Type", self._type)
        form.addRow("Institution", self._institution)
        form.addRow("Owner", self._owner)
        form.addRow("Sign", self._sign)
        layout.addLayout(form)

        footer = QHBoxLayout()
        footer.addStretch()
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        footer.addWidget(cancel_btn)
        save_btn = QPushButton("Save")
        save_btn.setProperty("role", "primary")
        save_btn.clicked.connect(self.accept)
        footer.addWidget(save_btn)
        make_default(save_btn, cancel_btn)
        layout.addLayout(footer)

        if account is not None:
            self._name.setText(account.name)
            self._type.setCurrentIndex(list(AccountType).index(account.type))
            self._institution.setText(account.institution)
            if account.owner_id is not None:
                for i, person in enumerate(persons):
                    if person.id == account.owner_id:
                        self._owner.setCurrentIndex(i + 1)
                        break
            # Show the explicit convention; None ("Auto") stays on the first option.
            if account.sign_convention is not None:
                for i, (_, value) in enumerate(_SIGN_OPTIONS):
                    if value == account.sign_convention:
                        self._sign.setCurrentIndex(i)
                        break
        elif preselect_owner is not None:
            for i, person in enumerate(persons):
                if person.id == preselect_owner.id:
                    self._owner.setCurrentIndex(i + 1)
                    break

    def accept(self) -> None:
        if not self._name.text().strip():
            QMessageBox.warning(self, "Invalid name", "Name cannot be empty.")
            return
        super().accept()

    def values(self) -> dict:
        """
        Return the edited fields.

        Returns
        -------
        dict
            Keys: ``name``, ``type``, ``institution``, ``owner_id``,
            ``sign`` (``SignConvention`` or ``None`` for the type default).
        """
        owner_index = self._owner.currentIndex()
        owner_id = self._persons[owner_index - 1].id if owner_index > 0 else None
        return {
            "name": self._name.text().strip(),
            "type": list(AccountType)[self._type.currentIndex()],
            "institution": self._institution.text().strip(),
            "owner_id": owner_id,
            "sign": _SIGN_OPTIONS[self._sign.currentIndex()][1],
        }


# ── Page ───────────────────────────────────────────────────────────────────────

class AccountsPage(ReloadingPage):
    """Accounts grouped by owning person, with CRUD for both entities."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        app = BudgieApp.instance()
        p = app.palette
        s = app.sizing
        self._p = p

        self._state: Optional[LedgerState] = None
        # Per rebuild: balance and (count, latest date) of every account, from one pass over the transactions.
        self._balances: dict[AccountId, Decimal] = {}
        self._activity: dict[AccountId, tuple[int, Optional[datetime]]] = {}
        self._sort_key = "name"
        self._chip_state: dict[AccountType, bool] = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(s.spacing_lg, s.spacing_md, s.spacing_lg, s.spacing_md)
        layout.setSpacing(s.spacing_sm)

        # ── Topbar ───────────────────────────────────────────────────────────
        topbar = QHBoxLayout()
        topbar.setSpacing(s.spacing_sm)
        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        title = QLabel("Accounts & Persons")
        title.setProperty("role", "page-title")
        title_box.addWidget(title)
        self._subtitle = QLabel("No project open")
        self._subtitle.setProperty("role", "page-subtitle")
        title_box.addWidget(self._subtitle)
        topbar.addLayout(title_box)
        topbar.addStretch()

        import_btn = QPushButton("Import Data")
        import_btn.setCursor(Qt.PointingHandCursor)
        import_btn.setIcon(painted_icon("folder", p.text_muted))
        import_btn.clicked.connect(self._import_data)
        topbar.addWidget(import_btn, alignment=Qt.AlignTop)

        add_person_btn = QPushButton("Add person")
        add_person_btn.setCursor(Qt.PointingHandCursor)
        add_person_btn.setIcon(painted_icon("plus", p.text_muted))
        add_person_btn.clicked.connect(self._add_person)
        topbar.addWidget(add_person_btn, alignment=Qt.AlignTop)

        add_account_btn = QPushButton("Add account")
        add_account_btn.setProperty("role", "primary")
        add_account_btn.setCursor(Qt.PointingHandCursor)
        add_account_btn.setIcon(painted_icon("plus", "#FFFFFF"))
        add_account_btn.clicked.connect(lambda: self._add_account(None))
        topbar.addWidget(add_account_btn, alignment=Qt.AlignTop)
        layout.addLayout(topbar)

        # ── Subheader: search + type chips + sort ────────────────────────────
        subheader = QHBoxLayout()
        subheader.setSpacing(s.spacing_sm)
        self._search = QLineEdit()
        self._search.setPlaceholderText("Search accounts or institutions…")
        self._search.setClearButtonEnabled(True)
        self._search.setMaximumWidth(260)
        self._search.textChanged.connect(lambda _: self._rebuild())
        subheader.addWidget(self._search)

        self._chips_layout = QHBoxLayout()
        self._chips_layout.setSpacing(5)
        subheader.addLayout(self._chips_layout)
        subheader.addStretch()

        self._sort_btn = QPushButton("Sort by balance")
        self._sort_btn.setProperty("role", "ghost")
        self._sort_btn.setCursor(Qt.PointingHandCursor)
        self._sort_btn.setIcon(painted_icon("sort", p.text_muted, 12))
        self._sort_btn.clicked.connect(self._toggle_sort)
        subheader.addWidget(self._sort_btn)
        layout.addLayout(subheader)

        # ── Groups list ──────────────────────────────────────────────────────
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea { background: transparent; }")
        list_widget = QWidget()
        self._list_layout = QVBoxLayout(list_widget)
        self._list_layout.setContentsMargins(0, 4, 6, 0)
        self._list_layout.setSpacing(6)
        scroll.setWidget(list_widget)
        layout.addWidget(scroll, stretch=1)

        app.projects.projectChanged.connect(self._request_reload)
        app.projects.stateChanged.connect(self._request_reload)
        self._reload()

    # =========================================================================
    # Data
    # =========================================================================

    @pyqtSlot()
    def _reload(self) -> None:
        """Take the open project's current ledger and redraw."""
        self._state = BudgieApp.instance().projects.state
        self._measure()
        self._rebuild_chips()
        self._rebuild()

    def _measure(self) -> None:
        """Compute every account's balance, transaction count and latest date in one pass."""
        self._balances = {}
        self._activity = {}
        if self._state is None:
            return
        for account_id in self._state.accounts:
            self._balances[account_id] = Decimal(0)
            self._activity[account_id] = (0, None)
        for txn in self._state.transactions.values():
            self._balances[txn.account_id] += txn.amount
            count, latest = self._activity[txn.account_id]
            self._activity[txn.account_id] = (count + 1, txn.date if latest is None or txn.date > latest else latest)

    def _balance(self, account: AccountRecord) -> float:
        """Sum of the account's transactions (what the imported files say it moved)."""
        return float(self._balances.get(account.id, Decimal(0)))

    def _persons(self) -> list[PersonRecord]:
        return list(self._state.persons.values()) if self._state else []

    def _accounts(self) -> list[AccountRecord]:
        return list(self._state.accounts.values()) if self._state else []

    def _person_color(self, person: PersonRecord) -> str:
        return person.color or self._p.text_muted

    # =========================================================================
    # Subheader controls
    # =========================================================================

    def _rebuild_chips(self) -> None:
        """One chip per account type present in the project; state preserved."""
        while self._chips_layout.count():
            item = self._chips_layout.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()

        present = sorted(
            {account.type for account in self._accounts()},
            key=lambda t: t.value,
        )
        self._chips: dict[AccountType, QPushButton] = {}
        for account_type in present:
            chip = QPushButton(str(account_type))
            chip.setProperty("role", "chip")
            chip.setCheckable(True)
            chip.setChecked(self._chip_state.get(account_type, True))
            chip.setCursor(Qt.PointingHandCursor)
            chip.setIcon(_dot_icon(_type_pill_color(account_type)))
            chip.toggled.connect(
                lambda checked, t=account_type: self._on_chip(t, checked))
            self._chips_layout.addWidget(chip)
            self._chips[account_type] = chip

    def _on_chip(self, account_type: AccountType, checked: bool) -> None:
        self._chip_state[account_type] = checked
        self._rebuild()

    def _toggle_sort(self) -> None:
        self._sort_key = "balance" if self._sort_key == "name" else "name"
        self._sort_btn.setText(
            "Sort by name" if self._sort_key == "balance" else "Sort by balance"
        )
        self._rebuild()

    # =========================================================================
    # List build
    # =========================================================================

    def _visible_accounts(self, accounts: list[AccountRecord]) -> list[AccountRecord]:
        needle = self._search.text().strip().lower()
        result = []
        for account in accounts:
            if not self._chip_state.get(account.type, True):
                continue
            if needle and needle not in account.name.lower() \
                    and needle not in account.institution.lower():
                continue
            result.append(account)
        if self._sort_key == "balance":
            result.sort(key=lambda a: self._balance(a))
        else:
            result.sort(key=lambda a: a.name.lower())
        return result

    def _rebuild(self) -> None:
        while self._list_layout.count():
            item = self._list_layout.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()

        app = BudgieApp.instance()
        p = self._p

        if self._state is None:
            self._subtitle.setText("No project open")
            hint = QLabel("No project open")
            hint.setAlignment(Qt.AlignCenter)
            hint.setStyleSheet(f"color: {p.text_hint}; font-size: {app.typo.size_lg}pt;")
            self._list_layout.addSpacing(60)
            self._list_layout.addWidget(hint)
            self._list_layout.addStretch()
            return

        persons = sorted(self._persons(), key=lambda person: person.name.lower())
        accounts = self._accounts()
        net = sum(self._balance(account) for account in accounts)
        self._subtitle.setText(
            f"{len(persons)} persons · {len(accounts)} accounts · balance change {_money(net)}"
        )
        self._subtitle.setToolTip(BALANCE_CHANGE_TIP)

        searching = bool(self._search.text().strip())
        by_owner: dict[Optional[PersonId], list[AccountRecord]] = {}
        for account in accounts:
            by_owner.setdefault(account.owner_id, []).append(account)

        for person in persons:
            owned = self._visible_accounts(by_owner.get(person.id, []))
            if searching and not owned:
                continue
            self._list_layout.addWidget(self._build_person_header(person, owned))
            for account in owned:
                self._list_layout.addWidget(self._build_account_card(account))
            add_row = QPushButton(f"  Add account for {person.name}")
            add_row.setProperty("role", "add-dashed")
            add_row.setCursor(Qt.PointingHandCursor)
            add_row.setIcon(painted_icon("plus", p.text_hint, 13))
            add_row.clicked.connect(lambda _, pr=person: self._add_account(pr))
            self._list_layout.addWidget(add_row)
            self._list_layout.addSpacing(10)

        unassigned = self._visible_accounts(by_owner.get(None, []))
        if unassigned:
            self._list_layout.addWidget(self._build_unassigned_header(len(unassigned)))
            for account in unassigned:
                self._list_layout.addWidget(
                    self._build_account_card(account, unassigned_mode=True))
            self._list_layout.addSpacing(10)

        add_person_row = QPushButton("  Add person")
        add_person_row.setProperty("role", "add-dashed")
        add_person_row.setCursor(Qt.PointingHandCursor)
        add_person_row.setIcon(painted_icon("plus", p.text_hint, 13))
        add_person_row.clicked.connect(self._add_person)
        self._list_layout.addWidget(add_person_row)
        self._list_layout.addStretch()

    def _build_person_header(self, person: PersonRecord, owned: list[AccountRecord]) -> QWidget:
        app = BudgieApp.instance()
        p = self._p
        header = _HoverArea()
        layout = QHBoxLayout(header)
        layout.setContentsMargins(2, 4, 2, 4)
        layout.setSpacing(10)

        avatar = QLabel()
        avatar.setPixmap(_avatar(person.name[0].upper(), self._person_color(person)))
        layout.addWidget(avatar)

        name = QLabel(person.name)
        name.setStyleSheet(f"font-size: {app.typo.size_h2}pt; font-weight: 600;")
        layout.addWidget(name)

        count = QLabel(f"{len(owned)} account{'s' if len(owned) != 1 else ''}")
        count.setStyleSheet(f"color: {p.text_muted}; font-size: {app.typo.size_sm}pt;")
        layout.addWidget(count)
        layout.addStretch()

        net = sum(self._balance(account) for account in owned)
        net_lbl = QLabel(_money(net))
        net_lbl.setToolTip(BALANCE_CHANGE_TIP)
        net_lbl.setStyleSheet(
            f"QLabel {{ color: {p.signed_amount_color(net)}; font-weight: 700;"
            f" font-size: {app.typo.size_md}pt; }}"
        )
        layout.addWidget(net_lbl)

        layout.addWidget(header.make_action(
            painted_icon("pencil", p.text_muted, 14), "Rename",
            lambda _, pr=person: self._rename_person(pr)))
        layout.addWidget(header.make_action(
            painted_icon("close", p.expense, 14), "Delete",
            lambda _, pr=person: self._delete_person(pr), danger=True))
        return header

    def _build_unassigned_header(self, count: int) -> QWidget:
        app = BudgieApp.instance()
        p = self._p
        header = QFrame()
        header.setObjectName("unassignedHead")
        header.setStyleSheet(
            "#unassignedHead { background: #FAF3E6; border-radius: 8px; }"
        )
        layout = QHBoxLayout(header)
        layout.setContentsMargins(8, 4, 10, 4)
        layout.setSpacing(10)
        avatar = QLabel()
        avatar.setPixmap(_avatar("?", p.amber, dashed=True))
        layout.addWidget(avatar)
        name = QLabel("Unassigned")
        name.setStyleSheet(
            f"font-size: {app.typo.size_h2}pt; font-weight: 600;"
            " font-style: italic; color: #633806;"
        )
        layout.addWidget(name)
        count_lbl = QLabel(f"{count} account{'s' if count != 1 else ''}")
        count_lbl.setStyleSheet(f"color: {p.amber}; font-size: {app.typo.size_sm}pt;")
        layout.addWidget(count_lbl)
        layout.addStretch()
        return header

    def _build_account_card(self, account: AccountRecord,
                            unassigned_mode: bool = False) -> QWidget:
        app = BudgieApp.instance()
        p = self._p
        card = _HoverArea(role="row-card")
        layout = QHBoxLayout(card)
        layout.setContentsMargins(12, 8, 10, 8)
        layout.setSpacing(10)

        dot = QLabel("●")
        dot.setStyleSheet(
            f"color: {p.account_color(account.type.value)};"
            f" font-size: {app.typo.size_xs}pt;"
        )
        layout.addWidget(dot)

        name = QLabel(account.name)
        name.setStyleSheet("font-weight: 600;")
        layout.addWidget(name)
        if account.institution:
            institution = QLabel(account.institution)
            institution.setStyleSheet(
                f"color: {p.text_muted}; font-size: {app.typo.size_sm}pt;"
            )
            layout.addWidget(institution)

        pill_color = _type_pill_color(account.type)
        pill = QLabel(str(account.type))
        pill.setStyleSheet(
            f"background: {_rgba(pill_color, 0.10)}; color: {pill_color};"
            " border-radius: 99px; padding: 1px 8px;"
            f" font-size: {app.typo.size_xs}pt; font-weight: 600;"
        )
        layout.addWidget(pill)

        n_txns, last = self._activity.get(account.id, (0, None))
        if n_txns and last is not None:
            meta_text = f"{n_txns} txns · last {last.strftime('%b %d, %Y')}"
        else:
            meta_text = "no transactions"
        meta = QLabel(meta_text)
        meta.setStyleSheet(f"color: {p.text_hint}; font-size: {app.typo.size_sm}pt;")
        layout.addWidget(meta)
        layout.addStretch()

        balance = self._balance(account)
        balance_box = QVBoxLayout()
        balance_box.setSpacing(0)
        balance_lbl = QLabel(_money(balance))
        balance_lbl.setStyleSheet(
            f"color: {p.signed_amount_color(balance)}; font-weight: 700;"
            f" font-size: {app.typo.size_md}pt;"
        )
        balance_lbl.setAlignment(Qt.AlignRight)
        balance_box.addWidget(balance_lbl)
        meaning = QLabel(_BALANCE_LABEL[account.type])
        meaning.setStyleSheet(f"color: {p.text_hint}; font-size: {app.typo.size_xs}pt;")
        meaning.setAlignment(Qt.AlignRight)
        balance_box.addWidget(meaning)
        layout.addLayout(balance_box)

        if unassigned_mode:
            layout.addWidget(card.make_action(
                app.icons.tinted("person", p.accent), "Assign to a person",
                lambda _, a=account: self._assign_account(a)))
        else:
            layout.addWidget(card.make_action(
                painted_icon("pencil", p.text_muted, 14), "Edit account",
                lambda _, a=account: self._edit_account(a)))
        layout.addWidget(card.make_action(
            painted_icon("close", p.expense, 14), "Delete account",
            lambda _, a=account: self._delete_account(a), danger=True))
        return card

    # =========================================================================
    # Person CRUD
    # =========================================================================

    @staticmethod
    def _name_taken(name: str, records, keep=None) -> bool:
        """Whether another record of ``records`` already has this name (ignoring case)."""
        return any(r.name.lower() == name.lower() for r in records if keep is None or r.id != keep.id)

    def _taken_message(self, name: str, owner_id: Optional[PersonId]) -> str:
        """Why an account cannot have this name: the owner already has one (a name is unique for one owner)."""
        owner = self._state.persons.get(owner_id) if self._state is not None and owner_id is not None else None
        if owner is None:
            return f"An unassigned account named “{name}” already exists."
        return f"{owner.name} already has an account named “{name}”."

    def _add_person(self) -> None:
        if self._state is None:
            return
        dialog = PersonDialog(parent=self.window())
        if dialog.exec_() != QDialog.Accepted:
            return
        name = dialog.name()
        if self._name_taken(name, self._persons()):
            QMessageBox.warning(self, "Cannot add person", f"A person named “{name}” already exists.")
            return
        colors = _person_palette()
        person = PersonRecord(uuid4(), name, colors[len(self._persons()) % len(colors)])
        self._edit(lambda s: s.with_persons([person]), f"Add person {name}")

    def _rename_person(self, person: PersonRecord) -> None:
        dialog = PersonDialog(name=person.name, parent=self.window())
        if dialog.exec_() != QDialog.Accepted:
            return
        name = dialog.name()
        if self._name_taken(name, self._persons(), keep=person):
            QMessageBox.warning(self, "Cannot rename", f"A person named “{name}” already exists.")
            return
        renamed = replace(person, name=name)
        self._edit(lambda s: s.with_persons([renamed]), f"Rename {person.name} to {name}")

    def _delete_person(self, person: PersonRecord) -> None:
        owned = [a for a in self._accounts() if a.owner_id == person.id]
        if owned:
            QMessageBox.information(
                self, "Person has accounts",
                f"“{person.name}” still owns {len(owned)} account(s).\n"
                "Reassign or delete those accounts first.",
            )
            return
        confirm = QMessageBox.question(
            self, "Delete person", f"Delete “{person.name}”?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if confirm != QMessageBox.Yes:
            return
        self._edit(lambda s: s.without_persons([person.id]), f"Delete person {person.name}")

    # =========================================================================
    # Account CRUD
    # =========================================================================

    def _add_account(self, preselect_owner: Optional[PersonRecord]) -> None:
        if self._state is None:
            return
        dialog = AccountDialog(self._persons(), preselect_owner=preselect_owner,
                               parent=self.window())
        if dialog.exec_() != QDialog.Accepted:
            return
        v = dialog.values()
        if account_name_taken(self._state, v["name"], v["owner_id"]):
            QMessageBox.warning(self, "Cannot create account", self._taken_message(v["name"], v["owner_id"]))
            return
        account = AccountRecord(
            uuid4(), v["name"], v["type"], institution=v["institution"],
            owner_id=v["owner_id"], sign_convention=v["sign"],
        )
        self._edit(lambda s: s.with_accounts([account]), f"Add account {v['name']}")

    def _edit_account(self, account: AccountRecord) -> None:
        dialog = AccountDialog(self._persons(), account=account, parent=self.window())
        if dialog.exec_() != QDialog.Accepted:
            return
        v = dialog.values()
        if account_name_taken(self._state, v["name"], v["owner_id"], keep=account.id):
            QMessageBox.warning(self, "Cannot update account", self._taken_message(v["name"], v["owner_id"]))
            return
        # "Auto" is None: the account keeps following its (possibly new) type.
        edited = replace(
            account, name=v["name"], type=v["type"], institution=v["institution"],
            owner_id=v["owner_id"], sign_convention=v["sign"],
        )
        self._edit(lambda s: s.with_accounts([edited]), f"Edit account {v['name']}")

    def _assign_account(self, account: AccountRecord) -> None:
        persons = sorted(self._persons(), key=lambda person: person.name.lower())
        if not persons:
            QMessageBox.information(
                self, "No persons", "Add a person first, then assign the account.",
            )
            return
        menu = ShadowLessQMenu(self)
        for person in persons:
            action = menu.addAction(person.name)
            action.setData(person)
        chosen = menu.exec_(QCursor.pos())
        if chosen is None:
            return
        if account_name_taken(self._state, account.name, chosen.data().id, keep=account.id):
            QMessageBox.warning(self, "Cannot assign account", self._taken_message(account.name, chosen.data().id))
            return
        assigned = replace(account, owner_id=chosen.data().id)
        self._edit(lambda s: s.with_accounts([assigned]), f"Assign {account.name} to {chosen.data().name}")

    def _delete_account(self, account: AccountRecord) -> None:
        n_txns = self._activity.get(account.id, (0, None))[0]
        message = f"Delete account “{account.name}”?"
        if n_txns:
            message += f"\n\nIts {n_txns} transaction(s) are deleted with it."
        confirm = QMessageBox.question(
            self, "Delete account", message,
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if confirm != QMessageBox.Yes:
            return
        self._edit(lambda s: s.without_accounts([account.id]), f"Delete account {account.name}")

    # =========================================================================
    # Shared plumbing
    # =========================================================================

    def _import_data(self) -> None:
        if self._state is None:
            return
        if not self._accounts():
            QMessageBox.information(
                self, "No accounts",
                "Create an account first — imported transactions need a home.",
            )
            return
        from budgie.gui.dialogs.import_wizard import ImportWizard
        ImportWizard(parent=self.window()).exec_()   # commits its own changes to the project

    def _edit(self, change: Callable[[LedgerState], LedgerState], label: str) -> None:
        """Apply a change to the project. The project saves it; every page redraws from ``stateChanged``."""
        try:
            BudgieApp.instance().projects.apply(change, label)
        except Exception as exc:   # the ledger refuses what would break a reference
            QMessageBox.warning(self, "Cannot apply change", str(exc))


def _dot_icon(color: str):
    """Small filled-circle icon for the type chips."""
    from PyQt5.QtGui import QIcon
    scale = 2
    px = 7
    pixmap = QPixmap(px * scale, px * scale)
    pixmap.setDevicePixelRatio(scale)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(color))
    painter.drawEllipse(0, 0, px, px)
    painter.end()
    return QIcon(pixmap)
