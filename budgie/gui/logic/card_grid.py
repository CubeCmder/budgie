"""
budgie/gui/logic/card_grid.py

Where the cards of the Overview go: they flow left to right, a card that does not fit in what is left of a row
starts the next one. No Qt here, so the rule is tested without a window.
"""
from __future__ import annotations

from collections.abc import Sequence


def place(widths: Sequence[int], columns: int = 2) -> list[tuple[int, int, int]]:
    """Give every card a cell of the grid.

    Parameters
    ----------
    widths : Sequence[int]
        How many columns each card takes, in order. A card wider than the grid is cut to its width.
    columns : int
        The columns of the grid.

    Returns
    -------
    list[tuple[int, int, int]]
        ``(row, column, column span)`` for each card, in the order of ``widths``.
    """
    cells = []
    row = column = 0
    for width in widths:
        width = max(1, min(width, columns))
        if column + width > columns:
            row, column = row + 1, 0
        cells.append((row, column, width))
        column += width
    return cells


__all__ = ["place"]
