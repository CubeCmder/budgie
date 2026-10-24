"""Guessing which column of a bank file holds which transaction field, from the header names."""
from __future__ import annotations

import re
from collections.abc import Sequence

# Field -> header words that suggest it, strongest first. A word matches a header as a whole word,
# ignoring case ("date" fits "Transaction Date" and "Date de l'opération" but not "Update").
_PATTERNS: dict[str, tuple[str, ...]] = {
    "date": ("transaction date", "trans date", "posted date", "date"),
    "amount": ("amount", "montant", "cad$", "usd$", "debit", "credit"),
    "description": ("description", "memo", "details"),
    "merchant": ("merchant", "payee", "vendor", "name"),
    "ext_id": ("reference", "ref", "transaction id", "id"),
}


def suggest_column_mapping(headers: Sequence[str]) -> dict[str, str]:
    """Guess the column of each field from the header names.

    Parameters
    ----------
    headers : Sequence[str]
        The file's column names.

    Returns
    -------
    dict[str, str]
        Field (``"date"``, ``"amount"``, ``"description"``, ``"merchant"``, ``"ext_id"``) to the
        header it probably is. A field with no likely header is absent, and a header is suggested
        for one field only (the order of the fields above decides). Only a guess: show it, let the
        user change it.
    """
    taken: set[int] = set()
    suggestion: dict[str, str] = {}
    for field, patterns in _PATTERNS.items():
        for pattern in patterns:
            word = re.compile(rf"(?<![\w$]){re.escape(pattern)}(?![\w$])", re.IGNORECASE)
            index = next((i for i, h in enumerate(headers) if i not in taken and word.search(h)), None)
            if index is not None:
                taken.add(index)
                suggestion[field] = headers[index]
                break
    return suggestion
