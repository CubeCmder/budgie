"""
budgie/viewmodels/text.py

Small pieces of wording that several pages need, without any Qt.
"""
from __future__ import annotations


def plural(count: int, word: str, many: str = "", text: str = "") -> str:
    """A count with its noun: ``1 line``, ``2 lines``.

    Parameters
    ----------
    count : int
        How many.
    word : str
        The noun in the singular.
    many : str
        The plural when it is not the word with an ``s`` (``"copies"`` for ``"copy"``).
    text : str
        The count as it should be written when it is not the bare number (``"1,204"``, ``"12 of 40"``).

    Returns
    -------
    str
        For example ``"1 transaction"`` or ``"3 extra copies"``.
    """
    return f"{text or count} {word if count == 1 else many or word + 's'}"


__all__ = ["plural"]
