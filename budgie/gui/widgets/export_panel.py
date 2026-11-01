"""
budgie/gui/widgets/export_panel.py

The filter panel of the Export page: the panel of the Ledger (search, date, persons and accounts, groups, status, amount,
categories, saved filters) with one more section, "Include", for what comes with the part that the filter picks. It keeps
a filter of its own: the Ledger's filter does not move when this one does, and the other way round.
"""
from __future__ import annotations

from typing import Callable

from PyQt5.QtWidgets import QCheckBox, QSizePolicy, QVBoxLayout

from budgie.gui.logic.export_form import Include
from budgie.gui.widgets.filter_panel import FilterPanel


class ExportFilterPanel(FilterPanel):
    """The Ledger's filter panel for choosing what to export.

    An account that holds no transaction is listed, because an account is worth copying without its transactions.
    """

    SHARED = False
    KEEP_EMPTY_ACCOUNTS = True

    def _add_sections(self, layout: QVBoxLayout, section: Callable[[str], None]) -> None:
        """Add the "Include" boxes below the categories (see ``FilterPanel._add_sections``)."""
        section("Include")
        self._keep_transactions = QCheckBox("Transactions")
        self._keep_categorizations = QCheckBox("Category of each transaction")
        self._keep_rules = QCheckBox("Rules of the categories")
        self._keep_groups = QCheckBox("Groups")
        for box in (self._keep_transactions, self._keep_categorizations, self._keep_rules, self._keep_groups):
            box.setChecked(True)
            # The panel has no horizontal bar. A label that is too wide would push every control out of view on the right,
            # so the box does not ask for its text's width: a long label is cut short instead.
            box.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            box.toggled.connect(self.changed)
            layout.addWidget(box)

    def include(self) -> Include:
        """The state of the "Include" boxes."""
        return Include(
            transactions=self._keep_transactions.isChecked(),
            categorizations=self._keep_categorizations.isChecked(),
            rules=self._keep_rules.isChecked(),
            groups=self._keep_groups.isChecked(),
        )


__all__ = ["ExportFilterPanel"]
