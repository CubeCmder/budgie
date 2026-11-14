"""
budgie/gui/logic/card_registry.py

The cards of the Overview as data: for each one a stable id, a name, a sentence that says what it shows, a group and the
width it takes by default. No Qt here, so the list is tested without a window and a layout can be kept and read without one.

The id is the name of the card for ever: a layout that a project keeps (which cards show, in which order) holds ids, so
renaming one drops the card from every saved layout. ``CARDS`` is also the default layout: its order is the order the
Overview shows.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class CardGroup(Enum):
    """The kind of question a card answers; a gallery of cards lists them under these headings."""

    TRENDS = "Trends"
    SPENDING = "Spending"
    GOALS = "Goals"
    ACTIVITY = "Activity"
    UPKEEP = "Housekeeping"


@dataclass(frozen=True)
class CardInfo:
    """What is known about a card without building it.

    Attributes
    ----------
    id : str
        The stable name of the card (lower case, words joined by ``_``); never changes once released.
    title : str
        The heading of the card, and its name in a gallery. A card may change its own heading while it is open.
    description : str
        One sentence that says what the card shows.
    group : CardGroup
        Where a gallery lists the card.
    columns : int
        How many of the grid's columns the card takes by default: 1 (half the width) or 2 (the whole width).
    """

    id: str
    title: str
    description: str
    group: CardGroup
    columns: int


#: Every card, in the order the Overview shows them by default.
CARDS: tuple[CardInfo, ...] = (
    CardInfo("cash_flow", "Cash flow",
             "Income, expenses and savings for every day, week or month of the period, as bars.",
             CardGroup.TRENDS, 2),
    CardInfo("category_breakdown", "Category breakdown",
             "Splits one kind of money across its categories; a click on a slice opens its subcategories.",
             CardGroup.SPENDING, 2),
    CardInfo("category_streams", "Category streams",
             "How the categories of one kind of money rise and fall over the period, as smooth streams.",
             CardGroup.TRENDS, 2),
    CardInfo("biggest_movers", "Biggest movers",
             "The categories that grew the most and the ones that shrank the most against the period before.",
             CardGroup.TRENDS, 2),
    CardInfo("budget", "Budget",
             "How much of each expense budget is used up, against the share of the period that is over.",
             CardGroup.GOALS, 2),
    CardInfo("top_expenses", "Top expense categories",
             "The expense categories that took the most money, as a ranked list.",
             CardGroup.SPENDING, 1),
    CardInfo("recent_transactions", "Recent transactions",
             "The latest transactions of the period.",
             CardGroup.ACTIVITY, 1),
    CardInfo("categorization_health", "Categorization health",
             "Who filed the transactions, and the descriptions that no rule matches yet.",
             CardGroup.UPKEEP, 2),
)

#: The ids of ``CARDS``, in order.
DEFAULT_ORDER: tuple[str, ...] = tuple(card.id for card in CARDS)

_BY_ID = {card.id: card for card in CARDS}


def card_info(card_id: str) -> CardInfo:
    """Look up a card.

    Parameters
    ----------
    card_id : str
        The id of a card in ``CARDS``.

    Returns
    -------
    CardInfo
        The card's record.

    Raises
    ------
    KeyError
        When no card has that id.
    """
    return _BY_ID[card_id]


__all__ = ["CARDS", "CardGroup", "CardInfo", "DEFAULT_ORDER", "card_info"]
