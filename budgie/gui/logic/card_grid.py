"""
budgie/gui/logic/card_grid.py

Where the cards of the Overview go. A row is always full: the cards flow left to right, a card that does not fit in
what is left of a row waits, and the next card that does fit comes up beside the one before (two half cards with a whole
one between them share a row, the whole one follows). A row that nothing more fits in gives its room to its last card,
so a half card with no other half card to sit beside takes the whole width.

Here too: the rectangles of the cells when every row has the same height (the folded cards of customize mode), and
which place a card that is dragged would take. No Qt here, so the rules are tested without a window.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

#: A rectangle as ``(x, y, width, height)``, in pixels.
Rect = tuple[int, int, int, int]


@dataclass(frozen=True)
class Cell:
    """The place of one card in the grid.

    Attributes
    ----------
    index : int
        Which card: its place in the widths that ``place`` was given.
    row : int
        The row, from 0.
    column : int
        The first column the card takes, from 0.
    span : int
        How many columns it takes. More than the card asked for when it has the rest of a row to itself.
    """

    index: int
    row: int
    column: int
    span: int


def place(widths: Sequence[int], columns: int = 2) -> list[Cell]:
    """Give every card a cell of the grid, with no row left part empty.

    Parameters
    ----------
    widths : Sequence[int]
        How many columns each card asks for, in the order the person keeps them. A card wider than the grid is cut to
        its width, and a card has at least one column.
    columns : int
        The columns of the grid.

    Returns
    -------
    list[Cell]
        One cell for each card, in the order the grid shows them (row by row, left to right). That order differs from
        the order of ``widths`` when a card came up to fill a row.
    """
    asked = [max(1, min(width, columns)) for width in widths]
    waiting = list(range(len(asked)))
    cells: list[Cell] = []
    row = 0
    while waiting:
        room = columns
        taken: list[int] = []
        for index in list(waiting):        # the first one always fits, so every pass places a card
            if asked[index] <= room:
                taken.append(index)
                waiting.remove(index)
                room -= asked[index]
                if room == 0:
                    break
        column = 0
        for index in taken:
            span = asked[index] + (room if index == taken[-1] else 0)      # the last card takes what nothing else fills
            cells.append(Cell(index, row, column, span))
            column += span
        row += 1
    return cells


def cell_rects(cells: Sequence[Cell], width: int, row_height: int, gap: int, columns: int = 2) -> list[Rect]:
    """The rectangle of every cell when all rows are as tall as each other.

    Parameters
    ----------
    cells : Sequence[Cell]
        The cells, as ``place`` gives them.
    width : int
        The width of the whole grid, in pixels.
    row_height : int
        The height of a row.
    gap : int
        The room between two columns and between two rows.
    columns : int
        The columns of the grid.

    Returns
    -------
    list[Rect]
        ``(x, y, width, height)`` for each cell, in the order of ``cells``. The last column ends at ``width``.
    """
    step = (width + gap) / columns      # a column and the gap after it
    rects: list[Rect] = []
    for cell in cells:
        left = round(cell.column * step)
        right = round((cell.column + cell.span) * step) - gap
        rects.append((left, cell.row * (row_height + gap), max(right - left, 0), row_height))
    return rects


def grid_height(cells: Sequence[Cell], row_height: int, gap: int) -> int:
    """The height of the rows of ``cells`` with the gaps between them (0 with no cell)."""
    rows = max((cell.row for cell in cells), default=-1) + 1
    return rows * row_height + max(rows - 1, 0) * gap


def drop_index(others: Sequence[int], dragged: int, point: tuple[int, int], width: int, row_height: int, gap: int,
               columns: int = 2) -> int:
    """Where a card that is dragged goes: the place among the other cards that brings its cell nearest to the pointer.

    Every place is tried and the grid is laid out with the card there, because one more card can move the others (a
    half card pulls the next half card up beside it). The answer depends on the pointer alone, not on what is drawn
    now, so the cards do not jump back and forth under a pointer that stands still.

    Parameters
    ----------
    others : Sequence[int]
        The widths of the other cards, in their order.
    dragged : int
        The width of the card that is dragged.
    point : tuple[int, int]
        The pointer as ``(x, y)``, from the top left corner of the grid.
    width, row_height, gap, columns : int
        The geometry of the grid, as for ``cell_rects``.

    Returns
    -------
    int
        The index to put the card at, from 0 (before every other card) to ``len(others)`` (after them all). Of two
        places that are as near, the first.
    """
    x, y = point
    best, best_distance = 0, None
    for index in range(len(others) + 1):
        cells = place([*others[:index], dragged, *others[index:]], columns)
        rects = cell_rects(cells, width, row_height, gap, columns)
        left, top, wide, high = next(rect for cell, rect in zip(cells, rects) if cell.index == index)
        across = max(left - x, 0, x - (left + wide))
        down = max(top - y, 0, y - (top + high))
        distance = across * across + down * down
        if best_distance is None or distance < best_distance:
            best, best_distance = index, distance
    return best


__all__ = ["Cell", "Rect", "cell_rects", "drop_index", "grid_height", "place"]
