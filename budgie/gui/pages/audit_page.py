"""
budgie/gui/pages/audit_page.py

The Audit page: the checks on the left, and on the right the result of the one that is chosen, with its fix when it
has one. A check finds what is probably wrong (see ``budgie/analysis/audit.py``); a fix is a change of the project, so
it is saved and can be undone. Like every page it keeps no data of its own: it redraws from the project on every change.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional

from PyQt5.QtCore import Qt, pyqtSlot
from PyQt5.QtGui import QBrush, QColor
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from budgie.analysis.audit import (
    DuplicatePair,
    RepeatedRun,
    TransferMatch,
    find_duplicate_pairs,
    find_repeated_runs,
    match_transfers,
    remove_copies,
    remove_surplus,
)
from budgie.analysis.entries import Entry, build_entries
from budgie.ledger.accounts import account_labels
from budgie.gui.app import BudgieApp
from budgie.gui.logic.money import fmt_money
from budgie.gui.logic.presentation import pill_text
from budgie.gui.widgets.layouts import clear_layout
from budgie.gui.widgets.lazy import ReloadingPage
from budgie.gui.widgets.padded_table import pad_columns
from budgie.ledger.ids import AccountId
from budgie.ledger.state import LedgerState

DUPLICATES = "duplicates"
REPEATS = "repeats"
TRANSFERS = "transfers"


@dataclass(frozen=True)
class _Check:
    """One line of the list of checks.

    Attributes
    ----------
    key : str
        What tells the check apart (``DUPLICATES``, ``TRANSFERS``).
    title : str
        Its name.
    summary : str
        What it found, in a few words ("All clear" when nothing).
    count : int
        How many things it found; 0 is a check that passed.
    fixable : bool
        Whether the check has a fix.
    """

    key: str
    title: str
    summary: str
    count: int
    fixable: bool


def _cents(amount: object) -> str:
    """An amount for a list: sign, dollar sign and cents (``-$2.50``)."""
    value = float(amount)  # type: ignore[arg-type]
    return f"{'-' if value < 0 else '+'}${abs(value):,.2f}"


def _plural(count: int, word: str, many: str = "") -> str:
    """``1 line``, ``2 lines``; ``many`` is the plural when it is not the word with an s (``copy``, ``copies``)."""
    return f"{count} {word if count == 1 else many or word + 's'}"


class _CheckItem(QFrame):
    """One check in the list: its name, what it found and a count; click to choose it."""

    def __init__(self, check: _Check, selected: bool, on_click: Callable[[], None], parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        app = BudgieApp.instance()
        p = app.palette
        self._on_click = on_click
        self.setObjectName("checkItem")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setCursor(Qt.PointingHandCursor)
        border = p.accent if selected else "transparent"
        self.setStyleSheet(
            f"#checkItem {{ background: {p.surface if selected else 'transparent'};"
            f" border: 1px solid {p.border if selected else 'transparent'}; border-left: 3px solid {border};"
            f" border-radius: 8px; }}"
            f"#checkItem:hover {{ background: {p.surface}; }}"
        )
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 8, 12, 8)
        layout.setSpacing(8)
        texts = QVBoxLayout()
        texts.setSpacing(1)
        name = QLabel(check.title)
        name.setStyleSheet(f"color: {p.text_primary}; font-weight: {600 if selected else 500}; background: transparent;")
        detail = QLabel(check.summary)
        detail.setWordWrap(True)
        detail.setStyleSheet(f"color: {p.text_hint}; font-size: {app.typo.size_sm}pt; background: transparent;")
        texts.addWidget(name)
        texts.addWidget(detail)
        layout.addLayout(texts, stretch=1)
        # amber is for "needs attention"; a check that passed is quiet
        badge = QLabel(str(check.count) if check.count else "✓")
        badge.setStyleSheet(f"color: {p.amber if check.count else p.text_hint}; font-weight: 600; background: transparent;")
        layout.addWidget(badge, alignment=Qt.AlignVCenter)
        for child in self.findChildren(QWidget):
            child.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self.rect().contains(event.pos()):
            self._on_click()
        super().mouseReleaseEvent(event)


class AuditPage(ReloadingPage):
    """Master-detail view of the checks on the open project."""

    LIST_WIDTH = 290

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        app = BudgieApp.instance()
        p, s = app.palette, app.sizing
        self._p = p
        self._state: Optional[LedgerState] = None
        self._selected = DUPLICATES
        self._pairs: list[DuplicatePair] = []
        self._runs: list[RepeatedRun] = []
        self._transfers: Optional[TransferMatch] = None
        self._keep: dict[frozenset[AccountId], AccountId] = {}      # the account the user keeps, by set of accounts
        self._checks: list[_Check] = []
        self._names: dict[AccountId, str] = {}      # the account names with their owners

        layout = QVBoxLayout(self)
        layout.setContentsMargins(s.spacing_lg, s.spacing_md, s.spacing_lg, s.spacing_md)
        layout.setSpacing(s.spacing_sm)

        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        title = QLabel("Audit")
        title.setProperty("role", "page-title")
        title_box.addWidget(title)
        self._subtitle = QLabel("No project open")
        self._subtitle.setProperty("role", "page-subtitle")
        title_box.addWidget(self._subtitle)
        layout.addLayout(title_box)

        body = QHBoxLayout()
        body.setSpacing(s.spacing_md)
        list_scroll = QScrollArea()
        list_scroll.setWidgetResizable(True)
        list_scroll.setFrameShape(QFrame.NoFrame)
        list_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        list_scroll.setFixedWidth(self.LIST_WIDTH)
        list_scroll.setStyleSheet("QScrollArea { background: transparent; }")
        list_host = QWidget()
        list_host.setObjectName("auditListHost")
        list_host.setStyleSheet("#auditListHost { background: transparent; }")
        self._list = QVBoxLayout(list_host)
        self._list.setContentsMargins(0, 0, 4, 0)
        self._list.setSpacing(4)
        list_scroll.setWidget(list_host)
        body.addWidget(list_scroll)

        detail_scroll = QScrollArea()
        detail_scroll.setWidgetResizable(True)
        detail_scroll.setFrameShape(QFrame.NoFrame)
        detail_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        detail_scroll.setStyleSheet("QScrollArea { background: transparent; }")
        detail_host = QWidget()
        detail_host.setObjectName("auditDetailHost")
        detail_host.setStyleSheet("#auditDetailHost { background: transparent; }")
        self._detail = QVBoxLayout(detail_host)
        self._detail.setContentsMargins(0, 0, 6, 0)
        self._detail.setSpacing(s.spacing_md)
        detail_scroll.setWidget(detail_host)
        body.addWidget(detail_scroll, stretch=1)
        layout.addLayout(body, stretch=1)

        app.projects.projectChanged.connect(self._request_reload)
        app.projects.stateChanged.connect(self._request_reload)
        self._reload()

    # =========================================================================
    # Drawing
    # =========================================================================

    @pyqtSlot()
    def _reload(self) -> None:
        """Run the checks on the open project's ledger and redraw the list and the detail."""
        self._state = BudgieApp.instance().projects.state
        if self._state is None:
            self._pairs, self._runs, self._transfers, self._checks = [], [], None, []
            self._subtitle.setText("No project open")
        else:
            entries = build_entries(self._state)
            self._names = self._name_accounts(self._state)
            self._pairs = find_duplicate_pairs(entries)
            self._runs = find_repeated_runs(entries)
            self._transfers = match_transfers(entries)
            self._checks = self._make_checks()
            problems = sum(1 for c in self._checks if c.count)
            self._subtitle.setText(f"{_plural(len(self._checks), 'check')} · "
                                   + (f"{problems} found something" if problems else "all clear"))
        self._draw_list()
        self._draw_detail()

    def _make_checks(self) -> list[_Check]:
        """The list of checks with what each found."""
        lines = sum(len(pair.lines) for pair in self._pairs)
        extra = sum(len(run.surplus) for run in self._runs)
        loose = len(self._transfers.unmatched) if self._transfers is not None else 0
        return [
            _Check(DUPLICATES, "Duplicate lines",
                   f"{_plural(lines, 'line')} in more than one account" if lines else "All clear", lines, True),
            _Check(REPEATS, "Repeated lines",
                   f"{_plural(extra, 'extra copy', 'extra copies')} in {_plural(len(self._runs), 'stretch', 'stretches')}"
                   if extra else "All clear", extra, True),
            _Check(TRANSFERS, "Unmatched transfers",
                   f"{_plural(loose, 'transfer')} with no other half" if loose else "All clear", loose, False),
        ]

    def _draw_list(self) -> None:
        clear_layout(self._list)
        for check in self._checks:
            self._list.addWidget(_CheckItem(check, check.key == self._selected, lambda k=check.key: self._choose(k)))
        self._list.addStretch()

    def _choose(self, key: str) -> None:
        self._selected = key
        self._draw_list()
        self._draw_detail()

    def _draw_detail(self) -> None:
        clear_layout(self._detail)
        if self._state is None:
            self._hint("No project open")
            return
        if self._selected == DUPLICATES:
            self._draw_duplicates()
        elif self._selected == REPEATS:
            self._draw_repeats()
        else:
            self._draw_transfers()
        self._detail.addStretch()

    def _hint(self, text: str) -> None:
        label = QLabel(text)
        label.setWordWrap(True)
        label.setAlignment(Qt.AlignCenter)
        label.setStyleSheet(f"color: {self._p.text_hint}; padding: 60px 40px;")
        self._detail.addWidget(label)

    def _heading(self, title: str, text: str) -> None:
        """The title of a check and a few words on what it looks for."""
        app = BudgieApp.instance()
        name = QLabel(title)
        name.setStyleSheet(f"color: {self._p.text_primary}; font-size: {app.typo.size_h1}pt; font-weight: {app.typo.weight_bold};")
        self._detail.addWidget(name)
        note = QLabel(text)
        note.setWordWrap(True)
        note.setStyleSheet(f"color: {self._p.text_muted};")
        self._detail.addWidget(note)

    def _table(self, headers: list[str], rows: list[list[str]], amounts: list[float], column: int) -> QTableWidget:
        """A read-only table whose ``column`` holds amounts (green when positive, red when negative)."""
        p = self._p
        table = QTableWidget(len(rows), len(headers))
        table.setHorizontalHeaderLabels(headers)
        table.verticalHeader().hide()
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setShowGrid(False)
        pad_columns(table)
        header = table.horizontalHeader()
        for index in range(len(headers)):
            header.setSectionResizeMode(index, QHeaderView.Stretch if headers[index] in ("Description", "In") else QHeaderView.ResizeToContents)
        for r, cells in enumerate(rows):
            for c, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if c == column:
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    item.setForeground(QBrush(QColor(p.income if amounts[r] >= 0 else p.expense)))
                table.setItem(r, c, item)
        table.setMinimumHeight(min(38 + 30 * max(len(rows), 1), 420))      # the header, and a row each
        return table

    def _name_accounts(self, state: LedgerState) -> dict[AccountId, str]:
        """Every account with its owner, ``Name (Owner)``, so the user can tell whose accounts these are. The label of
        ``account_labels`` has the owner already when two accounts share a name; an account with no owner keeps its name."""
        names = {}
        for account_id, label in account_labels(state).items():
            owner_id = state.accounts[account_id].owner_id
            owner = state.persons.get(owner_id) if owner_id is not None else None
            names[account_id] = label if owner is None or label.endswith(f"({owner.name})") else f"{label} ({owner.name})"
        return names

    # ── Duplicate lines ──────────────────────────────────────────────────────

    def _draw_duplicates(self) -> None:
        self._heading("Duplicate lines",
                      "The same line (date, amount and description) in more than one account, which happens when one "
                      "statement is imported into two accounts. Each copy counts again in the totals. Choose the "
                      "account the lines belong to and remove the copies in the others. Removing can be undone.")
        if not self._pairs:
            self._hint("No line is in more than one account.")
            return
        for pair in self._pairs:
            self._detail.addWidget(self._pair_card(pair))

    def _pair_card(self, pair: DuplicatePair) -> QWidget:
        """The lines two accounts share, with the choice of where they stay and the button that removes the rest."""
        p = self._p
        group = frozenset(pair.accounts)
        keep = self._keep.get(group, pair.suggested_keep)
        if keep not in pair.accounts:
            keep = pair.suggested_keep
        card = QFrame()
        card.setObjectName("auditCard")
        card.setStyleSheet(f"#auditCard {{ background: {p.surface}; border: 1px solid {p.border}; border-radius: 10px; }}")
        box = QVBoxLayout(card)
        box.setContentsMargins(14, 12, 14, 12)
        box.setSpacing(8)

        names = " + ".join(self._names[a] for a in pair.accounts)
        title = QLabel(f"{names} · {_plural(len(pair.lines), 'line')}")
        title.setStyleSheet(f"color: {p.text_primary}; font-weight: 600; background: transparent;")
        box.addWidget(title)

        choice = QHBoxLayout()
        choice.setSpacing(8)
        label = QLabel("The lines belong to:")
        label.setStyleSheet(f"color: {p.text_muted}; background: transparent;")
        choice.addWidget(label)
        combo = QComboBox()
        for account in pair.accounts:
            combo.addItem(f"{self._names[account]} ({_plural(pair.sizes[account], 'transaction')})", account)
        combo.setCurrentIndex(pair.accounts.index(keep))
        choice.addWidget(combo)
        choice.addStretch()
        button = QPushButton()
        button.setProperty("role", "primary")
        button.setCursor(Qt.PointingHandCursor)
        choice.addWidget(button)
        box.addLayout(choice)
        effect = QLabel()
        effect.setWordWrap(True)
        effect.setStyleSheet(f"color: {p.text_hint}; background: transparent;")
        box.addWidget(effect)

        rows = [[line.day.isoformat(), line.description, ", ".join(self._names[c.account.id] for c in line.copies), _cents(line.amount)]
                for line in pair.lines]
        box.addWidget(self._table(["Date", "Description", "In", "Amount"], rows, [float(l.amount) for l in pair.lines], 3))

        def refresh() -> None:
            kept = combo.currentData()
            self._keep[group] = kept
            gone = pair.copies_to_remove(kept)
            others = ", ".join(self._names[a] for a in pair.accounts if a != kept)
            button.setText(f"Remove {len(gone)} {'copy' if len(gone) == 1 else 'copies'}")
            effect.setText(f"Removes the copies in {others}. The lines in {self._names[kept]} stay.")
            button.setToolTip("Delete these transactions; the ones in the chosen account stay. This can be undone.")

        combo.currentIndexChanged.connect(lambda _i: refresh())
        button.clicked.connect(lambda _c=False, g=pair: self._confirm_remove(g))
        refresh()
        return card

    def _confirm_remove(self, pair: DuplicatePair) -> None:
        """Ask, then remove the copies of one pair of accounts."""
        keep = self._keep.get(frozenset(pair.accounts), pair.suggested_keep)
        count = len(pair.copies_to_remove(keep))
        answer = QMessageBox.question(
            self, "Remove copies",
            f"Remove {count} transaction{'s' * (count != 1)} from "
            f"{', '.join(self._names[a] for a in pair.accounts if a != keep)}?\n\n"
            f"The same lines stay in {self._names[keep]}. You can undo this.",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer == QMessageBox.Yes:
            self.remove_copies(pair, keep)

    def remove_copies(self, pair: DuplicatePair, keep: AccountId) -> bool:
        """Delete the copies of ``pair`` that are not in the account ``keep`` (one undoable step).

        Parameters
        ----------
        pair : DuplicatePair
            The lines two accounts share.
        keep : AccountId
            The account whose copies stay.

        Returns
        -------
        bool
            ``True`` when the project was changed.
        """
        gone = pair.copies_to_remove(keep)
        if not gone:
            return False
        names = ", ".join(self._names[a] for a in pair.accounts if a != keep)
        try:
            BudgieApp.instance().projects.apply(remove_copies(gone), f"Remove {len(gone)} duplicate line(s) from {names}")
        except Exception as exc:     # the ledger refuses what would break a reference
            QMessageBox.warning(self, "Cannot apply change", str(exc))
            return False
        return True

    # ── Repeated lines ───────────────────────────────────────────────────────

    def _draw_repeats(self) -> None:
        self._heading("Repeated lines",
                      "A line seen twice is normal (two coffees). Several different lines seen twice, day after day, is "
                      "not: it is what a statement imported twice looks like. Each stretch below shows how often every "
                      "line is seen and how often it probably happened. Removing the extra copies can be undone.")
        if not self._runs:
            self._hint("No stretch of repeated lines.")
            return
        for run in self._runs:
            self._detail.addWidget(self._run_card(run))

    def _run_card(self, run: RepeatedRun) -> QWidget:
        """One stretch of repeated lines with the button that removes its extra copies."""
        p = self._p
        card = QFrame()
        card.setObjectName("auditCard")
        card.setStyleSheet(f"#auditCard {{ background: {p.surface}; border: 1px solid {p.border}; border-radius: 10px; }}")
        box = QVBoxLayout(card)
        box.setContentsMargins(14, 12, 14, 12)
        box.setSpacing(8)
        head = QHBoxLayout()
        span = f"{run.first:%b %d}" + (f" – {run.last:%b %d}" if run.last != run.first else "")
        title = QLabel(f"{self._names[run.lines[0].copies[0].account.id]} · {span} · {_plural(len(run.lines), 'line')}, "
                       f"each seen {run.factor} times too often")
        title.setStyleSheet(f"color: {p.text_primary}; font-weight: 600; background: transparent;")
        head.addWidget(title, stretch=1)
        count = len(run.surplus)
        button = QPushButton(f"Remove {count} extra {'copy' if count == 1 else 'copies'}")
        button.setProperty("role", "primary")
        button.setCursor(Qt.PointingHandCursor)
        button.setToolTip("Delete the extra copies; one copy of each line stays (more when it was bought more than once). "
                          "This can be undone.")
        button.clicked.connect(lambda _c=False, r=run: self._confirm_remove_surplus(r))
        head.addWidget(button)
        box.addLayout(head)
        rows = [[line.day.isoformat(), line.description, f"{len(line.copies)}×", f"{line.keep}×", _cents(line.amount)]
                for line in run.lines]
        box.addWidget(self._table(["Date", "Description", "Seen", "Probably", "Amount"], rows,
                                  [float(l.amount) for l in run.lines], 4))
        return card

    def _confirm_remove_surplus(self, run: RepeatedRun) -> None:
        """Ask, then remove the extra copies of one stretch."""
        count = len(run.surplus)
        answer = QMessageBox.question(
            self, "Remove extra copies",
            f"Remove {count} extra cop{'y' if count == 1 else 'ies'} from {self._names[run.account]}?\n\n"
            "One copy of each line stays, more where it was probably bought more than once. You can undo this.",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer == QMessageBox.Yes:
            self.remove_surplus(run)

    def remove_surplus(self, run: RepeatedRun) -> bool:
        """Delete the extra copies of a stretch (one undoable step).

        Parameters
        ----------
        run : RepeatedRun
            The stretch to put right.

        Returns
        -------
        bool
            ``True`` when the project was changed.
        """
        if not run.surplus:
            return False
        try:
            BudgieApp.instance().projects.apply(
                remove_surplus([run]), f"Remove {len(run.surplus)} repeated line(s) from {self._names[run.account]}")
        except Exception as exc:
            QMessageBox.warning(self, "Cannot apply change", str(exc))
            return False
        return True

    # ── Unmatched transfers ──────────────────────────────────────────────────

    def _draw_transfers(self) -> None:
        self._heading("Unmatched transfers",
                      "Money that moves between your own accounts leaves one and arrives in another, so the two lines "
                      "cancel out. This lists the transfers that have no other half (the same amount with the opposite "
                      "sign, in another account, within a few days). Usually the other account is not in the project. "
                      "There is nothing to fix here: import the other account, or file the line differently.")
        match = self._transfers
        if match is None:
            return
        facts = QLabel(f"{_plural(len(match.pairs), 'pair')} matched · {_plural(len(match.unmatched), 'transfer')} "
                       f"with no other half · together {fmt_money(match.unmatched_total, signed=True)}")
        facts.setStyleSheet(f"color: {self._p.text_muted};")
        self._detail.addWidget(facts)
        if not match.unmatched:
            self._hint("Every transfer has its other half.")
            return
        entries: list[Entry] = list(match.unmatched)
        rows = [[e.txn.date.strftime("%Y-%m-%d"), e.txn.description, self._names[e.account.id], pill_text(e), _cents(e.txn.amount)]
                for e in entries]
        self._detail.addWidget(self._table(["Date", "Description", "Account", "Category", "Amount"], rows,
                                           [float(e.txn.amount) for e in entries], 4))
