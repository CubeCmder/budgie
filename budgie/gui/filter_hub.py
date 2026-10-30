"""
budgie/gui/filter_hub.py

One filter for the pages that study the ledger. Each of them has a filter panel, and the hub makes the panels one: when
the user changes a panel, the others take the same state, so the set of transactions the user studies stays the same
when the user goes from the Dashboard to the Transactions page and back.
"""
from __future__ import annotations

import weakref
from typing import TYPE_CHECKING

from PyQt5 import sip

if TYPE_CHECKING:
    from budgie.gui.pages.transactions_page import FilterPanel


class FilterHub:
    """The filter panels that share one state."""

    def __init__(self) -> None:
        self._panels: weakref.WeakSet[FilterPanel] = weakref.WeakSet()

    def attach(self, panel: FilterPanel) -> None:
        """Share the state of this panel with the others (the hub holds no strong reference to it).

        Parameters
        ----------
        panel : FilterPanel
            A panel; it gives its state with ``state()`` and takes one with ``apply_state(state)``.
        """
        self._panels.add(panel)

    def publish(self, source: FilterPanel) -> None:
        """Copy the state of the panel the user changed to every other panel.

        Parameters
        ----------
        source : FilterPanel
            The panel that changed.
        """
        state = source.state()
        for panel in list(self._panels):
            if panel is not source and not sip.isdeleted(panel):
                panel.apply_state(state)


__all__ = ["FilterHub"]
