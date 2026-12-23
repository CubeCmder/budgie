"""
budgie/gui/logic/money.py

How money is written. It lives in ``budgie.viewmodels.money`` now, so that every front end says the same; this module
stays for the pages that have not moved to a viewmodel.
"""
from __future__ import annotations

from budgie.viewmodels.money import fmt_cents, fmt_money, fmt_money_short

__all__ = ["fmt_cents", "fmt_money", "fmt_money_short"]
