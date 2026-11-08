"""
budgie/gui/widgets/overview_card.py

What every card of the Overview has in common: the frame (``DashboardCard``), the set it draws (``CardContext``),
one method that draws it (``refresh``) and the three ways it can ask the Ledger page to show transactions.

A card builds itself in its constructor and owns its own options (the period of the chart, how many categories the
ranking shows); the page owns none of that. It never reads the ledger: everything it draws comes through the context.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Optional, TypeVar

from PyQt5.QtCore import pyqtSignal
from PyQt5.QtWidgets import QAction, QActionGroup, QToolButton, QWidget

from budgie.analysis.entries import CategoryView, Entry
from budgie.analysis.span import Span
from budgie.gui.logic.card_registry import CardInfo
from budgie.gui.widgets.dashboard_cards import DashboardCard
from budgie.gui.widgets.menus import ShadowLessQMenu
from budgie.ledger.state import LedgerState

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
    undated : list[Entry]
        The entries that every filter *but the dates* lets through: a card that sets one span against another cuts them
        by span itself (``analysis.compare``).
    span : Optional[Span]
        The range of days of the date filter; ``None`` when the ledger has no data to fill it in.
    data_span : Optional[tuple[date, date]]
        The first and the last day that the ledger has data for, or ``None``.
    as_of : date
        The day that counts as today.
    state : Optional[LedgerState]
        The ledger the entries come from, for what an entry does not carry (the goals); ``None`` while no project is open.
    everything : list[Entry]
        Every entry of the ledger whatever the filters say: the household, which a goal is measured against.
    """

    entries: list[Entry]
    view: Optional[CategoryView]
    undated: list[Entry] = field(default_factory=list)
    span: Optional[Span] = None
    data_span: Optional[tuple[date, date]] = None
    as_of: date = field(default_factory=date.today)
    state: Optional[LedgerState] = None
    everything: list[Entry] = field(default_factory=list)


class OverviewCard(DashboardCard):
    """A card of the Overview grid.

    A subclass sets ``info`` (its entry in ``logic.card_registry``, which holds its id, title and width) and draws in
    ``refresh``. To send the person to the transactions behind a figure it emits one of the signals; the page relays
    them to the Ledger page, so a card knows nothing of its tabs.

    Attributes
    ----------
    info : CardInfo
        The card's entry in the registry; a subclass looks it up with ``card_info("the_id")``.

    Signals
    -------
    showCategories : pyqtSignal(object)
        A set of category filter keys; the Transactions tab shows them on top of the filter.
    showPeriod : pyqtSignal(object, object)
        The first and the last day (dates) of a period to show.
    showAll : pyqtSignal()
        Show the Transactions tab as it is.
    """

    info: CardInfo

    showCategories = pyqtSignal(object)
    showPeriod = pyqtSignal(object, object)
    showAll = pyqtSignal()

    def __init__(self, heading: Optional[str] = None, parent: Optional[QWidget] = None) -> None:
        """Build the frame of the card.

        Parameters
        ----------
        heading : Optional[str]
            The title to start with; the registry's title by default. A card whose title tells where it is (a drill
            path) passes its first one and changes it with ``set_title``.
        parent : Optional[QWidget]
            The parent widget.
        """
        super().__init__(self.info.title if heading is None else heading, parent)

    @property
    def columns(self) -> int:
        """How many of the grid's columns the card takes: 1 (half the width) or 2 (the whole width)."""
        return self.info.columns

    def refresh(self, context: CardContext) -> None:
        """Draw the card again for a new set.

        Parameters
        ----------
        context : CardContext
            The entries in scope and the names of the categories.
        """
        raise NotImplementedError


def choice_menu(button: QToolButton, choices: Sequence[tuple[T, str]], current: T, on_pick: Callable[[T], None],
                menu: Optional[ShadowLessQMenu] = None) -> ShadowLessQMenu:
    """Give an options button a menu of exclusive choices.

    A card with two options calls this twice, the second time with the menu of the first: the choices of each call
    are exclusive among themselves, and a separator stands between the two.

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
    menu : Optional[ShadowLessQMenu]
        The menu that a call before made, to add these choices to it; a new menu by default.

    Returns
    -------
    ShadowLessQMenu
        The menu of the button.
    """
    if menu is None:
        menu = ShadowLessQMenu(button)
    else:
        menu.addSeparator()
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
    return menu


__all__ = ["CardContext", "OverviewCard", "choice_menu"]
