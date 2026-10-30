"""
budgie/gui/logic/group_filter.py

The groups of the filter panel without any Qt: which rows there are and how many transactions each holds.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Optional

from budgie.analysis.entries import Entry
from budgie.ledger.ids import GroupId
from budgie.ledger.records.groups import GroupRecord


@dataclass(frozen=True)
class GroupLine:
    """One group in the filter panel.

    Attributes
    ----------
    id : GroupId
        The group.
    name : str
        Its name.
    color : str or None
        Its colour, ``None`` for the default.
    count : int
        Transactions in it (0 when it has none).
    """

    id: GroupId
    name: str
    color: Optional[str]
    count: int


def build_group_lines(groups: Iterable[GroupRecord], entries: Iterable[Entry]) -> tuple[list[GroupLine], int]:
    """The rows of the Groups section.

    Parameters
    ----------
    groups : Iterable[GroupRecord]
        Every group of the ledger, also the ones with no transaction.
    entries : Iterable[Entry]
        Every entry of the ledger.

    Returns
    -------
    tuple[list[GroupLine], int]
        The groups by name (ignoring case), and the number of transactions that are in no group.
    """
    counts: dict[GroupId, int] = {}
    ungrouped = 0
    for entry in entries:
        if not entry.groups:
            ungrouped += 1
        for group in entry.groups:
            counts[group.id] = counts.get(group.id, 0) + 1
    lines = [GroupLine(g.id, g.name, g.color, counts.get(g.id, 0)) for g in groups]
    lines.sort(key=lambda line: (line.name.lower(), str(line.id)))
    return lines, ungrouped


__all__ = ["GroupLine", "build_group_lines"]
