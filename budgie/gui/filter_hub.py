"""
budgie/gui/filter_hub.py

One filter for the pages that study the ledger. Each of them has a filter panel, and the hub makes the panels one: when
the user changes a panel, the others take the same state, so the set of transactions the user studies stays the same
when the user goes from the Dashboard to the Transactions page and back.

The hub also holds a filter that waits for the panels: a panel can read a filter that was kept as text only after it
knows the ledger it applies to (see ``saved_filter``), and it knows the ledger when the page gives it its data.
"""
from __future__ import annotations

import weakref
from typing import TYPE_CHECKING, Optional

from PyQt5 import sip
from PyQt5.QtCore import QObject, pyqtSignal

if TYPE_CHECKING:
    from budgie.gui.pages.transactions_page import FilterPanel


class FilterHub(QObject):
    """The filter panels that share one state.

    Signals
    -------
    changed : pyqtSignal()
        The user changed the filter (in any panel), or a kept filter was applied.

    Attributes
    ----------
    current_name : str or None
        The name of the kept filter that is in use, until the user changes the filter.
    """

    changed = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        self._panels: weakref.WeakSet[FilterPanel] = weakref.WeakSet()
        self._pending: Optional[str] = None
        self._waiting: weakref.WeakSet[FilterPanel] = weakref.WeakSet()
        self.current_name: Optional[str] = None

    def attach(self, panel: FilterPanel) -> None:
        """Share the state of this panel with the others (the hub holds no strong reference to it).

        Parameters
        ----------
        panel : FilterPanel
            A panel; it gives its state with ``state()`` and takes one with ``apply_state(state)``.
        """
        self._panels.add(panel)

    def panels(self) -> list[FilterPanel]:
        """The panels that are alive."""
        return [panel for panel in list(self._panels) if not sip.isdeleted(panel)]

    def publish(self, source: FilterPanel) -> None:
        """Copy the state of the panel the user changed to every other panel.

        Parameters
        ----------
        source : FilterPanel
            The panel that changed.
        """
        self.current_name = None
        self._pending = None            # what the user did is newer than a filter that waits
        state = source.state()
        for panel in self.panels():
            if panel is not source:
                panel.apply_state(state)
        self.changed.emit()

    # ── A filter that waits for the ledger ───────────────────────────────────

    def set_pending(self, text: str) -> None:
        """Have every panel take this filter when it next gets its data.

        Parameters
        ----------
        text : str
            A filter kept as text (``saved_filter.encode``), or the empty string for the filter that lets
            everything through.
        """
        self._pending = text
        self._waiting = weakref.WeakSet(self.panels())
        self.current_name = None

    def take_pending(self, panel: FilterPanel) -> Optional[str]:
        """The waiting filter, once for each panel.

        Parameters
        ----------
        panel : FilterPanel
            The panel that has just got its data.

        Returns
        -------
        str or None
            The text to apply (empty for "reset"), or ``None`` when nothing waits for this panel.
        """
        if self._pending is None or panel not in self._waiting:
            return None
        text = self._pending
        self._waiting.discard(panel)
        if not len(self._waiting):
            self._pending = None
        return text


__all__ = ["FilterHub"]
