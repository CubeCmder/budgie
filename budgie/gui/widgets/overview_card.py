"""
budgie/gui/widgets/overview_card.py

What every card of the Overview has in common: the frame (``DashboardCard``), the set it draws (``CardContext``),
one method that draws it (``refresh``) and the three ways it can ask the Ledger page to show transactions.

A card builds itself in its constructor and owns its own options (the period of the chart, how many categories the
ranking shows); the page owns none of that. It never reads the ledger: everything it draws comes through the context.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Optional, TypeVar

from PyQt5.QtCore import pyqtSignal
from PyQt5.QtWidgets import QAction, QActionGroup, QToolButton

from budgie.analysis.entries import CategoryView, Entry
from budgie.gui.widgets.dashboard_cards import DashboardCard
from budgie.gui.widgets.menus import ShadowLessQMenu

T = TypeVar("T")


@dataclass(frozen=True)
class CardContext:
    """What a card is given to draw.

    Attributes
    ----------
    entries : list[Entry]
        The entries that the filters of the Overview let through.
    view : Optional[CategoryView]
        Names the categories of the open project; ``None`` while no project is open.
    """

    entries: list[Entry]
    view: Optional[CategoryView]


class OverviewCard(DashboardCard):
    """A card of the Overview grid.

    A subclass draws in ``refresh`` and sets ``columns``. To send the person to the transactions behind a figure it
    emits one of the signals; the page relays them to the Ledger page, so a card knows nothing of its tabs.

    Attributes
    ----------
    columns : int
        How many of the grid's columns the card takes: 1 (half the width) or 2 (the whole width).

    Signals
    -------
    showCategories : pyqtSignal(object)
        A set of category filter keys; the Transactions tab shows them on top of the filter.
    showPeriod : pyqtSignal(object, object)
        The first and the last day (dates) of a period to show.
    showAll : pyqtSignal()
        Show the Transactions tab as it is.
    """

    columns: int = 2

    showCategories = pyqtSignal(object)
    showPeriod = pyqtSignal(object, object)
    showAll = pyqtSignal()

    def refresh(self, context: CardContext) -> None:
        """Draw the card again for a new set.

        Parameters
        ----------
        context : CardContext
            The entries in scope and the names of the categories.
        """
        raise NotImplementedError


def choice_menu(button: QToolButton, choices: Sequence[tuple[T, str]], current: T, on_pick: Callable[[T], None]) -> None:
    """Give an options button a menu of exclusive choices.

    Parameters
    ----------
    button : QToolButton
        The card's options button (``DashboardCard.options_button``).
    choices : Sequence[tuple[T, str]]
        ``(value, label)`` for each entry, in the order shown.
    current : T
        The value that starts checked.
    on_pick : Callable[[T], None]
        Called with the value of the entry that the person picks.
    """
    menu = ShadowLessQMenu(button)
    group = QActionGroup(menu)
    group.setExclusive(True)
    for value, label in choices:
        action = QAction(label, menu)
        action.setCheckable(True)
        action.setChecked(value == current)
        action.triggered.connect(lambda _checked, v=value: on_pick(v))
        group.addAction(action)
        menu.addAction(action)
    button.setMenu(menu)


__all__ = ["CardContext", "OverviewCard", "choice_menu"]
