"""
budgie/gui/widgets/period_bar.py

The period part of the filter panel's Date section: chips for the usual periods (a week, a month, a quarter, a year, all
the data, a custom range) and a stepper that moves to the period before or after. It owns no dates. The panel gives it
the range that its two date boxes hold, and it answers a click with the days to put there. Under the stepper a muted
line says what the range is compared with ("Compared with February 2026").
"""
from __future__ import annotations

from datetime import date
from typing import Optional

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import QButtonGroup, QHBoxLayout, QLabel, QPushButton, QToolButton, QVBoxLayout, QWidget

from budgie.gui.app import BudgieApp
from budgie.gui.logic.period_choice import Choice, DataSpan, choice_of, compared_with, label, pick, step
from budgie.gui.widgets.chip_strip import ChipStrip


class PeriodBar(QWidget):
    """Chips and a stepper for the range of days of a filter.

    Emits ``picked(first, last)`` when a click asks for another range, and ``customRequested`` when "Custom" is clicked
    (the panel moves the focus to its date boxes).

    Parameters
    ----------
    shows_comparison : bool
        Whether the line about the comparison is there.
    parent : Optional[QWidget]
        The owner.
    """

    picked = pyqtSignal(object, object)          # first and last day (dates)
    customRequested = pyqtSignal()

    def __init__(self, shows_comparison: bool = True, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._range: Optional[tuple[date, date]] = None
        self._data_span: DataSpan = None
        self._custom = False          # "Custom" was clicked: it stays until another chip or a step is used

        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 4)
        column.setSpacing(6)

        self._strip = ChipStrip()
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._chips: dict[Choice, QPushButton] = {}
        for choice in Choice:
            chip = QPushButton(choice.value)
            chip.setProperty("role", "chip")
            chip.setCheckable(True)
            chip.setCursor(Qt.PointingHandCursor)
            chip.setToolTip(_TIPS[choice])
            self._group.addButton(chip)
            self._strip.add_chip(chip)
            self._chips[choice] = chip
            chip.clicked.connect(lambda _checked=False, c=choice: self._chip_clicked(c))
        column.addWidget(self._strip)

        row = QHBoxLayout()
        row.setSpacing(4)
        self._back = self._stepper("‹", "The period before this one")
        self._forward = self._stepper("›", "The period after this one")
        self._back.clicked.connect(lambda: self._step(-1))
        self._forward.clicked.connect(lambda: self._step(+1))
        self._label = QLabel()
        self._label.setAlignment(Qt.AlignCenter)
        self._label.setStyleSheet("font-weight: 600;")
        row.addWidget(self._back)
        row.addWidget(self._label, 1)
        row.addWidget(self._forward)
        column.addLayout(row)

        self._hint = QLabel()
        self._hint.setAlignment(Qt.AlignCenter)
        self._hint.setWordWrap(True)
        self._hint.setStyleSheet(f"color: {BudgieApp.instance().palette.text_muted};"
                                 f" font-size: {BudgieApp.instance().typo.size_sm}pt;")
        self._hint.hide()
        self._shows_comparison = shows_comparison
        column.addWidget(self._hint)

    @staticmethod
    def _stepper(text: str, tip: str) -> QToolButton:
        button = QToolButton()
        button.setText(text)
        button.setToolTip(tip)
        button.setProperty("role", "tool")
        button.setCursor(Qt.PointingHandCursor)
        return button

    def show_range(self, first: date, last: date, data_span: DataSpan, *, keep_custom: bool = False,
                   as_of: Optional[date] = None) -> None:
        """Show which chip names the range and what the stepper does. Nothing is reported.

        Parameters
        ----------
        first, last : date
            The range that the date boxes hold.
        data_span : Optional[tuple[date, date]]
            The first and last day that the ledger has data for, or ``None``.
        keep_custom : bool
            Whether a click on "Custom" still holds (the person is typing dates). By default a range that another part
            of the panel set is named by what it is.
        as_of : Optional[date]
            The day that counts as today, for the line about the comparison; today when left out.
        """
        self._range, self._data_span = (first, last), data_span
        if not keep_custom:
            self._custom = False
        choice = Choice.CUSTOM if self._custom else choice_of(first, last, data_span)
        self._chips[choice].setChecked(True)
        self._strip.reveal(self._chips[choice])
        self._label.setText(label(first, last, choice_of(first, last, data_span)))
        self._back.setEnabled(step(first, last, -1, data_span) is not None)
        self._forward.setEnabled(step(first, last, +1, data_span) is not None)
        against = compared_with(first, last, data_span, as_of or date.today()) if self._shows_comparison else None
        self._hint.setText(f"Compared with {against}" if against else "")
        self._hint.setVisible(against is not None)

    def checked(self) -> Choice:
        """The chip that is on."""
        return next(choice for choice, chip in self._chips.items() if chip.isChecked())

    def _chip_clicked(self, choice: Choice) -> None:
        if self._range is None:
            return
        if choice is Choice.CUSTOM:
            self._custom = True
            self.customRequested.emit()
            return
        days = pick(choice, *self._range, self._data_span)
        if days is not None:
            self.picked.emit(*days)

    def _step(self, direction: int) -> None:
        if self._range is None:
            return
        days = step(*self._range, direction, self._data_span)
        if days is not None:
            self.picked.emit(*days)


_TIPS = {
    Choice.WEEK: "The week (Monday to Sunday) that holds the end of the range.",
    Choice.MONTH: "The calendar month that holds the end of the range.",
    Choice.QUARTER: "The quarter that holds the end of the range.",
    Choice.YEAR: "The calendar year that holds the end of the range.",
    Choice.ALL: "From the first transaction to the last.",
    Choice.CUSTOM: "Type the first and the last day in the boxes below.",
}

__all__ = ["PeriodBar"]
