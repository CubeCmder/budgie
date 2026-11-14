"""
budgie/gui/widgets/goal_editor.py

The "Goal" section of the category editor: the goal a category has (an amount for a week, month, quarter or year),
editable in place, or a row that sets one. An expense category has a limit, an income or savings category has
a target, a transfer has none (the type decides, see ``analysis.goal_progress.kind_of``). Every edit is a change of the
project, so it is saved and can be undone.
"""
from __future__ import annotations

from decimal import Decimal

from PyQt5.QtCore import QTimer
from PyQt5.QtWidgets import QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QVBoxLayout, QWidget

from budgie.analysis.entries import CategoryView
from budgie.analysis.goal_progress import GoalKind, kind_of
from budgie.gui.app import BudgieApp
from budgie.gui.logic.goal_form import (
    DEFAULT_UNIT, KIND_WORDS, UNITS, GoalLine, KindWords, edit_text, format_amount, goal_line, parse_amount,
    unit_phrase)
from budgie.gui.widgets.edits import apply_or_warn
from budgie.gui.widgets.icon_button import icon_button
from budgie.gui.widgets.section_head import section_head
from budgie.ledger.goals import Change, remove_goal, set_category_goal
from budgie.ledger.ids import CategoryId
from budgie.ledger.records.goals import GoalUnit
from budgie.ledger.state import LedgerState


class GoalEditor(QFrame):
    """The goal of one category, drawn from a state.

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
        line = goal_line(state, view, category_id)
        layout.addWidget(self._line_row(line, words) if line else self._new_row(words))

        layout.addWidget(self._error)

    @property
    def kind(self) -> GoalKind | None:
        """Whether the category's goal is a limit or a target; ``None`` for a type that takes no goal."""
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

    def _units(self, current: GoalUnit) -> QComboBox:
        """A list of the four units, on ``current``."""
        units = QComboBox()
        for unit in UNITS:
            units.addItem(unit_phrase(unit), unit)
        units.setCurrentIndex(UNITS.index(current))
        return units

    def _line_row(self, line: GoalLine, words: KindWords) -> QFrame:
        """The goal the category has: its amount and its unit can be edited, and the goal removed."""
        row, layout = self._row()
        layout.addWidget(self._muted(words.lead))
        box = QLineEdit(edit_text(line.goal.amount))
        box.setFixedWidth(96)
        box.setToolTip("Press Enter to change the amount")
        box.editingFinished.connect(lambda: self._change(line, box))
        layout.addWidget(box)
        assert line.goal.per is not None                     # a goal on a category always has a unit
        units = self._units(line.goal.per)
        units.activated.connect(lambda _index: self._change_unit(line, units.currentData()))   # not for a change made here
        layout.addWidget(units)
        if line.held:
            layout.addWidget(self._muted("· " + line.held))
        layout.addStretch()
        layout.addWidget(icon_button("close", "Remove this goal", lambda: self._remove(line)))
        return row

    def _new_row(self, words: KindWords) -> QFrame:
        """The row that sets the goal of a category that has none."""
        row, layout = self._row()
        layout.addWidget(self._muted(words.lead))
        box = QLineEdit()
        box.setPlaceholderText("Amount")
        box.setFixedWidth(96)
        layout.addWidget(box)
        units = self._units(DEFAULT_UNIT)
        layout.addWidget(units)
        layout.addStretch()

        def commit() -> None:
            self._add(box, units.currentData())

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
        """The box of a goal lost focus or got Enter: change the amount when it is a new, valid one.

        The change itself waits for the event loop: a click out of the box sends this from inside the box's own
        focus-out event, and the redraw that follows the change deletes the editor, the box included, under it.
        """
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
        self._settled = True                       # the focus-out that follows an Enter must not send it twice
        change = set_category_goal(self._category_id, amount, per)
        label = f"Change the {self._noun()} of {self._name} to {format_amount(amount)} {line.unit}"
        # A timer of the editor, not a free-standing one: it goes with the editor and never fires after it
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.timeout.connect(lambda: self._apply(change, label))
        timer.start(0)

    def _change_unit(self, line: GoalLine, unit: GoalUnit) -> None:
        """A unit was picked for the goal: keep the amount and count it per the new unit."""
        if self._settled or unit is line.goal.per:
            return
        self._apply(set_category_goal(self._category_id, line.goal.amount, unit),
                    f"Change the {self._noun()} of {self._name} to {format_amount(line.goal.amount)} {unit_phrase(unit)}")

    def _add(self, box: QLineEdit, unit: GoalUnit) -> None:
        """Set the goal of a category that had none."""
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
