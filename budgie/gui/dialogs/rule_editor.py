"""
budgie/gui/dialogs/rule_editor.py

Form dialog for creating a composite match rule: all-of / any-of with optional per-condition
negation, which also produces plain ``Not`` exclusions.

Keyword and regex rules keep their faster inline editor on the Categories page; this dialog covers
what the inline row can't express. Optional amount and date limits sit below the text conditions;
they are part of the rule, beside the text conditions, so a rule always has a text condition.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Optional

from PyQt5.QtCore import QDate, QSize, Qt, pyqtSlot
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from budgie.gui.app import BudgieApp
from budgie.gui.logic.category_ops import Condition, parse_days_of_month, spec_from_conditions
from budgie.gui.style import painted_icon
from budgie.ledger.records.rules import AmountConstraint, Constraint, DateConstraint, Direction, RuleBody
from budgie.gui.widgets.dialog_buttons import make_default


class LimitsForm(QWidget):
    """Optional amount and date limits for a rule: two switchable rows.

    Nothing is limited until a row is switched on. :meth:`constraints` reads the form.
    """

    _WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)

        # Amount: a size range on the absolute value, and which way the money moves.
        amount_row = QHBoxLayout()
        self._amount_on = QCheckBox("Amount")
        amount_row.addWidget(self._amount_on)
        self._direction = QComboBox()
        self._direction.addItem("expense or income", Direction.ANY)
        self._direction.addItem("expense", Direction.EXPENSE)
        self._direction.addItem("income", Direction.INCOME)
        amount_row.addWidget(self._direction)
        self._minimum = QDoubleSpinBox()
        self._minimum.setRange(0.0, 1e9)
        self._minimum.setDecimals(2)
        self._minimum.setPrefix("from ")
        amount_row.addWidget(self._minimum)
        self._maximum = QDoubleSpinBox()
        self._maximum.setRange(0.0, 1e9)
        self._maximum.setDecimals(2)
        self._maximum.setPrefix("to ")
        self._maximum.setSpecialValueText("to: no limit")      # shown at 0, which stands for no maximum
        amount_row.addWidget(self._maximum)
        column.addLayout(amount_row)
        self._amount_widgets = (self._direction, self._minimum, self._maximum)
        self._amount_on.toggled.connect(self._sync_enabled)

        # Date: weekdays, days of the month, and a first and last day.
        self._date_on = QCheckBox("Date")
        column.addWidget(self._date_on)
        weekday_row = QHBoxLayout()
        self._weekday_boxes = [QCheckBox(name) for name in self._WEEKDAYS]
        for box in self._weekday_boxes:
            weekday_row.addWidget(box)
        weekday_row.addStretch()
        column.addLayout(weekday_row)
        self._days = QLineEdit()
        self._days.setPlaceholderText("Days of the month, e.g. 1, 15 or 1-5")
        column.addWidget(self._days)
        range_row = QHBoxLayout()
        self._start_on, self._start = QCheckBox("From"), QDateEdit(QDate.currentDate())
        self._end_on, self._end = QCheckBox("Until"), QDateEdit(QDate.currentDate())
        for toggle, edit in ((self._start_on, self._start), (self._end_on, self._end)):
            edit.setCalendarPopup(True)
            edit.setDisplayFormat("yyyy-MM-dd")
            toggle.toggled.connect(self._sync_enabled)
            range_row.addWidget(toggle)
            range_row.addWidget(edit)
        range_row.addStretch()
        column.addLayout(range_row)
        self._date_widgets = (*self._weekday_boxes, self._days, self._start_on, self._end_on)
        self._date_on.toggled.connect(self._sync_enabled)
        self._sync_enabled()

    @pyqtSlot()
    def _sync_enabled(self) -> None:
        """Enable the fields of a row only while its switch is on."""
        for widget in self._amount_widgets:
            widget.setEnabled(self._amount_on.isChecked())
        for widget in self._date_widgets:
            widget.setEnabled(self._date_on.isChecked())
        self._start.setEnabled(self._date_on.isChecked() and self._start_on.isChecked())
        self._end.setEnabled(self._date_on.isChecked() and self._end_on.isChecked())

    def constraints(self) -> tuple[Constraint, ...]:
        """The limits the form describes.

        Returns
        -------
        tuple[Constraint, ...]
            One entry per switched-on row; empty when nothing is limited.

        Raises
        ------
        ValueError
            With a message fit for the user, if a row describes no valid limit (a largest amount below the
            smallest, no day picked, a last day before the first, a day of the month that is not one).
        """
        found: list[Constraint] = []
        if self._amount_on.isChecked():
            minimum = Decimal(f"{self._minimum.value():.2f}")
            maximum = Decimal(f"{self._maximum.value():.2f}") if self._maximum.value() > 0 else None
            found.append(AmountConstraint(minimum, maximum, self._direction.currentData()))
        if self._date_on.isChecked():
            weekdays = frozenset(day for day, box in enumerate(self._weekday_boxes) if box.isChecked())
            start = self._start.date().toPyDate() if self._start_on.isChecked() else None
            end = self._end.date().toPyDate() if self._end_on.isChecked() else None
            found.append(DateConstraint(weekdays, parse_days_of_month(self._days.text()), start, end))
        return tuple(found)


class RuleEditorDialog(QDialog):
    """
    Create one composite match rule.

    Call :meth:`built_rule` after ``exec_()`` returns ``Accepted``: it gives the configured criterion
    (``AllOf``/``AnyOf``/``Not`` collapse to the simplest equivalent form), its confidence and its
    amount and date limits.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._result: Optional[RuleBody] = None

        app = BudgieApp.instance()
        self._p, self._t = app.palette, app.typo

        self.setWindowTitle("Composite rule")
        self.setModal(True)
        self.setMinimumWidth(420)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 12)
        layout.setSpacing(12)

        hint = QLabel(
            "Combine text conditions. Check NOT on a condition "
            "to exclude it (e.g. STARBUCKS but NOT PAYMENT)."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet(
            f"color: {self._p.text_muted}; font-size: {self._t.size_sm}pt;"
        )
        layout.addWidget(hint)

        layout.addWidget(self._build_composite_form())

        limits_hint = QLabel("Only when (optional). The text conditions above still have to match.")
        limits_hint.setStyleSheet(f"color: {self._p.text_muted}; font-size: {self._t.size_sm}pt;")
        layout.addWidget(limits_hint)
        self._limits = LimitsForm()
        layout.addWidget(self._limits)

        # Shared footer: rule confidence + actions
        footer = QHBoxLayout()
        conf_lbl = QLabel("Confidence")
        conf_lbl.setStyleSheet(f"color: {self._p.text_muted};")
        footer.addWidget(conf_lbl)
        self._confidence = QSpinBox()
        self._confidence.setRange(1, 100)
        self._confidence.setValue(100)
        self._confidence.setSuffix(" %")
        self._confidence.setToolTip(
            "Confidence asserted when this rule matches — matches below the\n"
            "categorizer's threshold are skipped, and low values surface as\n"
            "'needs review'."
        )
        footer.addWidget(self._confidence)
        footer.addStretch()
        cancel_btn = QPushButton("Cancel")
        cancel_btn.setCursor(Qt.PointingHandCursor)
        cancel_btn.clicked.connect(self.reject)
        footer.addWidget(cancel_btn)
        add_btn = QPushButton("Add rule")
        add_btn.setProperty("role", "primary")
        add_btn.setCursor(Qt.PointingHandCursor)
        add_btn.clicked.connect(self.accept)
        footer.addWidget(add_btn)
        make_default(add_btn, cancel_btn)
        layout.addLayout(footer)

    # =========================================================================
    # Form
    # =========================================================================

    def _build_composite_form(self) -> QWidget:
        host = QWidget()
        form = QVBoxLayout(host)
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(8)

        mode_row = QHBoxLayout()
        mode_lbl = QLabel("Match when")
        mode_row.addWidget(mode_lbl)
        self._mode = QComboBox()
        self._mode.addItem("all conditions hold", "all")
        self._mode.addItem("any condition holds", "any")
        mode_row.addWidget(self._mode, stretch=1)
        form.addLayout(mode_row)

        self._conditions_layout = QVBoxLayout()
        self._conditions_layout.setSpacing(6)
        form.addLayout(self._conditions_layout)
        self._condition_rows: list[tuple[QComboBox, QLineEdit, QCheckBox, QWidget]] = []
        self._add_condition_row()
        self._add_condition_row()

        add_btn = QPushButton("+ Add condition")
        add_btn.setProperty("role", "ghost")
        add_btn.setCursor(Qt.PointingHandCursor)
        add_btn.clicked.connect(self._add_condition_row)
        form.addWidget(add_btn, alignment=Qt.AlignLeft)
        return host

    def _add_condition_row(self) -> None:
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        kind = QComboBox()
        kind.addItem("regex", "regex")
        kind.addItem("keyword", "keyword")
        layout.addWidget(kind)
        expr = QLineEdit()
        expr.setPlaceholderText("Expression…")
        layout.addWidget(expr, stretch=1)
        negate = QCheckBox("NOT")
        negate.setToolTip("Exclude transactions matching this condition")
        layout.addWidget(negate)

        remove_btn = QToolButton()
        remove_btn.setProperty("role", "tool")
        remove_btn.setProperty("danger", "true")
        remove_btn.setIcon(painted_icon("close", self._p.text_muted, 12))
        remove_btn.setIconSize(QSize(12, 12))
        remove_btn.setCursor(Qt.PointingHandCursor)
        remove_btn.setToolTip("Remove condition")
        layout.addWidget(remove_btn)

        entry = (kind, expr, negate, row)
        remove_btn.clicked.connect(lambda: self._remove_condition_row(entry))
        self._condition_rows.append(entry)
        self._conditions_layout.addWidget(row)

    def _remove_condition_row(self, entry) -> None:
        if entry not in self._condition_rows:
            return
        self._condition_rows.remove(entry)
        entry[3].setParent(None)
        entry[3].deleteLater()

    # =========================================================================
    # Build / validate
    # =========================================================================

    def accept(self) -> None:
        conditions = [Condition(kind.currentData(), expr.text(), negate.isChecked())
                      for kind, expr, negate, _ in self._condition_rows]
        try:
            spec = spec_from_conditions(self._mode.currentData(), conditions)
            constraints = self._limits.constraints()
        except ValueError as exc:
            QMessageBox.warning(self, "Incomplete rule", str(exc))
            return
        self._result = RuleBody(spec, float(self._confidence.value()), constraints=constraints)
        super().accept()

    def built_rule(self) -> Optional[RuleBody]:
        """The configured rule, to be placed with ``RuleBody.to_record``; ``None`` unless the dialog was accepted."""
        return self._result
