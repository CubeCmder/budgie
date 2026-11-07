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
    SHOWS_COMPARISON = False

    def _add_sections(self, layout: QVBoxLayout, section: Callable[[str], None]) -> None:
        """Add the "Include" boxes below the categories (see ``FilterPanel._add_sections``)."""
        section("Include")
        boxes = (
            ("_keep_transactions", "Transactions",
             "Copy the transactions that the filter lets through.\n"
             "Clear it to copy only the accounts, categories and rules, with no transaction data."),
            ("_keep_categorizations", "Category assignments",
             "Keep the category that each exported transaction is filed under, and how it got there\n"
             "(by hand, by a rule or by import).\n"
             "Clear it and every exported transaction arrives uncategorized. The categories themselves\n"
             "and the choice of transactions do not change."),
            ("_keep_rules", "Rules of the categories",
             "Copy the rules (the patterns that file transactions) of the categories that are exported.\n"
             "Clear it to leave the rules out. A transaction keeps its category but forgets which rule filed it."),
            ("_keep_groups", "Groups",
             "Copy the groups that still have a transaction in the export, with those transactions as members.\n"
             "Clear it to leave the groups out."),
            ("_keep_goals", "Goals",
             "Copy the goals (the amounts that a category or a group is held to) of the categories and groups\n"
             "that are exported. Clear it to leave the goals out."),
        )
        for attribute, text, tip in boxes:
            box = QCheckBox(text)
            box.setToolTip(tip)
            setattr(self, attribute, box)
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
            goals=self._keep_goals.isChecked(),
        )


__all__ = ["ExportFilterPanel"]
