"""
budgie/gui/widgets/goal_editor.py

The "Goal" section of the category editor: the goals a category has (an amount for a week, month, quarter or year), each
one editable in place, and a row that sets a new one. An expense category has limits, an income or savings category has
targets, a transfer has none (the type decides, see ``analysis.goal_progress.kind_of``). Every edit is a change of the
project, so it is saved and can be undone.
"""
from __future__ import annotations

from decimal import Decimal

from PyQt5.QtWidgets import QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QVBoxLayout, QWidget

from budgie.analysis.entries import CategoryView
from budgie.analysis.goal_progress import GoalKind, kind_of
from budgie.gui.app import BudgieApp
from budgie.gui.logic.goal_form import (
    KIND_WORDS, GoalLine, KindWords, default_unit, edit_text, format_amount, free_units, goal_lines, parse_amount,
    unit_phrase)
from budgie.gui.widgets.edits import apply_or_warn
from budgie.gui.widgets.icon_button import icon_button
from budgie.gui.widgets.section_head import section_head
from budgie.ledger.goals import Change, remove_goal, set_category_goal
from budgie.ledger.ids import CategoryId
from budgie.ledger.records.goals import GoalUnit
from budgie.ledger.state import LedgerState


class GoalEditor(QFrame):
    """The goals of one category, drawn from a state.

    The editor is built again after every change (the category editor redraws from ``stateChanged``), so it keeps
    nothing between two states.

    Parameters
    ----------
    state : LedgerState
        The ledger.
    view : CategoryView
        The category tree of that ledger.
    category_id : CategoryId
        The category whose goals are shown.
    parent : QWidget, optional
        The parent widget.
    """

    def __init__(self, state: LedgerState, view: CategoryView, category_id: CategoryId,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._state = state
        self._view = view
        self._category_id = category_id
        self._kind = kind_of(view.type_of(category_id))
        self._name = (view.path(category_id) or ("?",))[-1]
        self._settled = False              # an edit was sent; the box that sent it loses focus next and must not send it again

        app = BudgieApp.instance()
        self._muted_style = f"color: {app.palette.text_muted}; font-size: {app.typo.size_sm}pt;"
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self._error = QLabel("")           # what is wrong with the last thing typed
        self._error.setStyleSheet(f"color: {app.palette.expense}; font-size: {app.typo.size_sm}pt;")
        self._error.hide()

        if self._kind is None:
            section_head(layout, "Goal")
            layout.addWidget(self._muted("Transfers move money between accounts, so they have no goal."))
            return

        words = KIND_WORDS[self._kind]
        section_head(layout, "Goal", words.hint)
        for line in goal_lines(state, view, category_id):
            layout.addWidget(self._line_row(line, words))
            layout.addSpacing(6)
        free = free_units(state, category_id)
        if free:
            layout.addWidget(self._new_row(free, words))

        layout.addWidget(self._error)

    @property
    def kind(self) -> GoalKind | None:
        """Whether the category's goals are limits or targets; ``None`` for a type that takes no goal."""
        return self._kind

    # -------------------------------------------------------------------------
    # Rows
    # -------------------------------------------------------------------------

    def _muted(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setStyleSheet(self._muted_style)
        return label

    def _row(self) -> tuple[QFrame, QHBoxLayout]:
        row = QFrame()
        row.setProperty("role", "row-card")
        layout = QHBoxLayout(row)
        layout.setContentsMargins(10, 5, 8, 5)
        layout.setSpacing(8)
        return row, layout

    def _line_row(self, line: GoalLine, words: KindWords) -> QFrame:
        """A goal the category has: its amount can be edited, and the goal removed."""
        row, layout = self._row()
        layout.addWidget(self._muted(words.lead))
        box = QLineEdit(edit_text(line.goal.amount))
        box.setFixedWidth(96)
        box.setToolTip("Press Enter to change the amount")
        box.editingFinished.connect(lambda: self._change(line, box))
        layout.addWidget(box)
        layout.addWidget(self._muted(line.unit))
        if line.held:
            layout.addWidget(self._muted("· " + line.held))
        layout.addStretch()
        layout.addWidget(icon_button("close", "Remove this goal", lambda: self._remove(line)))
        return row

    def _new_row(self, free: list[GoalUnit], words: KindWords) -> QFrame:
        """The row that sets a goal for a unit the category has none for."""
        row, layout = self._row()
        layout.addWidget(self._muted(words.lead))
        box = QLineEdit()
        box.setPlaceholderText("Amount")
        box.setFixedWidth(96)
        layout.addWidget(box)
        units = QComboBox()
        for unit in free:
            units.addItem(unit_phrase(unit), unit)
        first = default_unit(free)
        if first is not None:
            units.setCurrentIndex(free.index(first))
        layout.addWidget(units)
        layout.addStretch()

        def commit() -> None:
            self._add(box, units.currentData(), words)

        box.returnPressed.connect(commit)
        layout.addWidget(icon_button("check", words.action, commit))
        return row

    # -------------------------------------------------------------------------
    # Edits
    # -------------------------------------------------------------------------

    def _complain(self, text: str) -> None:
        self._error.setText(text)
        self._error.show()

    def _change(self, line: GoalLine, box: QLineEdit) -> None:
        """The box of a goal lost focus or got Enter: change the amount when it is a new, valid one."""
        if self._settled:
            return
        amount = parse_amount(box.text())
        if amount is None:
            box.setText(edit_text(line.goal.amount))
            self._complain("An amount is a number above zero, such as 500 or 12.50.")
            return
        per = line.goal.per
        assert per is not None                     # a goal on a category always has a unit
        if amount == line.goal.amount:
            return
        self._apply(set_category_goal(self._category_id, amount, per),
                    f"Change the {self._noun()} of {self._name} to {format_amount(amount)} {line.unit}")

    def _add(self, box: QLineEdit, unit: GoalUnit, words: KindWords) -> None:
        """Set a goal for a unit that had none."""
        amount: Decimal | None = parse_amount(box.text())
        if amount is None:
            self._complain("An amount is a number above zero, such as 500 or 12.50.")
            return
        self._apply(set_category_goal(self._category_id, amount, unit),
                    f"Set a {self._noun()} of {format_amount(amount)} {unit_phrase(unit)} on {self._name}")

    def _remove(self, line: GoalLine) -> None:
        self._apply(remove_goal(line.goal.id),
                    f"Remove the {self._noun()} of {format_amount(line.goal.amount)} {line.unit} on {self._name}")

    def _apply(self, change: Change, label: str) -> None:
        """Send an edit to the project. The editor is drawn again from the new state, so it ignores what follows."""
        self._settled = True
        if not apply_or_warn(self, change, label):
            self._settled = False                  # the ledger refused it and nothing changed: the editor stays live

    def _noun(self) -> str:
        """``"limit"`` or ``"target"``, for the label of an edit."""
        return "limit" if self._kind is GoalKind.CAP else "target"


__all__ = ["GoalEditor"]
