"""
budgie/gui/rule_editor.py

Form dialog for creating a composite match rule: all-of / any-of with optional per-condition
negation, which also produces plain ``Not`` exclusions.

Keyword and regex rules keep their faster inline editor on the Categories page; this dialog covers
what the inline row can't express. (Amount, date and account rules return when the engine supports
them.)
"""
from __future__ import annotations

from typing import Optional

from PyQt5.QtCore import QSize, Qt
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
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
from budgie.gui.category_ops import Condition, spec_from_conditions
from budgie.gui.style import painted_icon
from budgie.records.rules import RuleSpec
from budgie.gui.dialog_buttons import make_default


class RuleEditorDialog(QDialog):
    """
    Create one composite match rule.

    Call :meth:`built_rule` after ``exec_()`` returns ``Accepted``: it gives the configured criterion
    (``AllOf``/``AnyOf``/``Not`` collapse to the simplest equivalent form) and its confidence.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._result: Optional[tuple[RuleSpec, float]] = None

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
        except ValueError as exc:
            QMessageBox.warning(self, "Incomplete rule", str(exc))
            return
        self._result = (spec, float(self._confidence.value()))
        super().accept()

    def built_rule(self) -> Optional[tuple[RuleSpec, float]]:
        """The configured ``(spec, confidence)``; ``None`` unless the dialog was accepted."""
        return self._result
