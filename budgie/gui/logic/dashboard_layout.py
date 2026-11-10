"""
budgie/gui/logic/dashboard_layout.py

Which cards the Overview shows and in which order: the one thing about the dashboard that a project keeps. A layout is
two sets of card ids (``logic.card_registry``), the ones shown in order and the ones the person took off; the sizes are
the registry's and are not kept.

The project file stores a layout as a short text under ``SETTING`` and knows nothing of what it means. A layout that is
the default one is not stored at all, so a project whose dashboard nobody arranged holds nothing about it.

No Qt here.
"""
from __future__ import annotations

import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Optional

from budgie.gui.logic.card_grid import place
from budgie.gui.logic.card_registry import CARDS, DEFAULT_ORDER, CardGroup, CardInfo, card_info

#: The name under which the project file keeps the layout (``ProjectFile.view_setting``).
SETTING = "dashboard_layout"


@dataclass(frozen=True)
class Layout:
    """The cards of the Overview.

    Attributes
    ----------
    shown : tuple[str, ...]
        The ids of the cards on the dashboard, in the order the grid shows them (row by row, left to right).
    hidden : frozenset[str]
        The ids of the cards the person took off. A card that is in neither is new to this layout.
    """

    shown: tuple[str, ...]
    hidden: frozenset[str] = frozenset()


def widths(ids: Sequence[str]) -> list[int]:
    """How many columns each card takes, from the registry.

    Parameters
    ----------
    ids : Sequence[str]
        Ids of cards in the registry.

    Returns
    -------
    list[int]
        The ``columns`` of each card, in the order of ``ids``.
    """
    return [card_info(card_id).columns for card_id in ids]


def _as_shown(ids: Sequence[str]) -> tuple[str, ...]:
    """The ids in the order the grid shows them, which is the order a layout keeps (see ``card_grid.place``)."""
    return tuple(ids[cell.index] for cell in place(widths(ids)))


def resolve(shown: Iterable[str], hidden: Iterable[str] = ()) -> Layout:
    """Make a layout out of ids that may be out of date.

    Parameters
    ----------
    shown : Iterable[str]
        The ids to show, in order. An id that no card has (a later version dropped it) and an id seen before are left
        out.
    hidden : Iterable[str]
        The ids that were taken off. An unknown id is left out, and so is one that is also shown.

    Returns
    -------
    Layout
        The layout. A card of the registry that is in neither list was released after the layout was kept: it is
        shown, after the others, so a new card is seen once.
    """
    known = set(DEFAULT_ORDER)
    order: list[str] = []
    for card_id in shown:
        if card_id in known and card_id not in order:
            order.append(card_id)
    off = {card_id for card_id in hidden if card_id in known and card_id not in order}
    order.extend(card_id for card_id in DEFAULT_ORDER if card_id not in order and card_id not in off)
    return Layout(_as_shown(order), frozenset(off))


def default_layout() -> Layout:
    """Every card of the registry, in its order."""
    return resolve(DEFAULT_ORDER)


def put(layout: Layout, card_id: str, index: int) -> Layout:
    """Put a card at a place of the dashboard: move one that is shown, or bring back one that was taken off.

    Parameters
    ----------
    layout : Layout
        The layout to start from.
    card_id : str
        The card. An id that no card has changes nothing.
    index : int
        Its place among the *other* cards that are shown: 0 is before them all, their count is after them all. A
        value outside that range is brought into it.

    Returns
    -------
    Layout
        The new layout. The grid may show the card elsewhere than ``index`` says, because rows are kept full.
    """
    if card_id not in DEFAULT_ORDER:
        return layout
    others = [other for other in layout.shown if other != card_id]
    index = max(0, min(index, len(others)))
    return Layout(_as_shown([*others[:index], card_id, *others[index:]]), layout.hidden - {card_id})


def show(layout: Layout, card_id: str) -> Layout:
    """Bring a card back to the dashboard, after the others (a card that is shown moves there)."""
    return put(layout, card_id, len(layout.shown))


def hide(layout: Layout, card_id: str) -> Layout:
    """Take a card off the dashboard (nothing changes when it is not shown)."""
    if card_id not in layout.shown:
        return layout
    return Layout(_as_shown([other for other in layout.shown if other != card_id]), layout.hidden | {card_id})


def gallery(layout: Layout) -> list[tuple[CardGroup, list[CardInfo]]]:
    """The cards that can be added, under the headings of a gallery.

    Parameters
    ----------
    layout : Layout
        The layout; its hidden cards are the ones to list.

    Returns
    -------
    list[tuple[CardGroup, list[CardInfo]]]
        Each group that has a hidden card, with those cards, both in the order of the registry.
    """
    found: dict[CardGroup, list[CardInfo]] = {}
    for card in CARDS:
        if card.id in layout.hidden:
            found.setdefault(card.group, []).append(card)
    return [(group, found[group]) for group in CardGroup if group in found]


def encode(layout: Layout) -> Optional[str]:
    """Write a layout as text for the project file.

    Parameters
    ----------
    layout : Layout
        The layout.

    Returns
    -------
    Optional[str]
        A JSON object with the ids shown (in order) and the ids taken off, or ``None`` for the default layout, which
        is not kept.
    """
    if layout == default_layout():
        return None
    return json.dumps({"shown": list(layout.shown), "hidden": sorted(layout.hidden)}, separators=(",", ":"))


def decode(text: Optional[str]) -> Layout:
    """Read a layout that ``encode`` wrote.

    Parameters
    ----------
    text : Optional[str]
        The text from the project file, or ``None`` when it has none.

    Returns
    -------
    Layout
        The layout, brought up to date with the registry (``resolve``). Text that is no layout gives the default one:
        a dashboard is never lost to a damaged setting.
    """
    if not text:
        return default_layout()
    try:
        body = json.loads(text)
    except ValueError:
        return default_layout()
    if not isinstance(body, dict):
        return default_layout()
    shown, hidden = _ids(body.get("shown")), _ids(body.get("hidden", []))
    if shown is None or hidden is None:
        return default_layout()
    return resolve(shown, hidden)


def _ids(value: object) -> Optional[list[str]]:
    """``value`` as a list of texts, or ``None`` when it is something else."""
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return [str(item) for item in value]
    return None


__all__ = ["Layout", "SETTING", "decode", "default_layout", "encode", "gallery", "hide", "put", "resolve", "show",
           "widths"]
