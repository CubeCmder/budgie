"""
budgie/analysis/audit.py

Checks on the ledger as a whole: things that are probably wrong, found by reading the entries. A check only reads;
the fix of a check, when it has one, is a *change* that the caller applies (so it is saved and can be undone).

Two checks exist now:

* ``find_duplicate_pairs``: the same line in more than one account (a file imported into two accounts). Fix:
  ``remove_copies``.
* ``match_transfers``: the transfers that have no other half in another account. No fix: the other half is an
  account that is not in the project, or a line the user has to file.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Callable, Iterable

from budgie.analysis.entries import Entry
from budgie.ledger.ids import AccountId, TransactionId
from budgie.ledger.records.categories import CategoryType
from budgie.ledger.state import LedgerState

#: A change of the ledger (see ``Session``): a function from a state to a state.
Change = Callable[[LedgerState], LedgerState]

#: How many days apart the two halves of a transfer may be booked.
TRANSFER_WINDOW_DAYS = 5


# ── Duplicates across accounts ───────────────────────────────────────────────

@dataclass(frozen=True)
class DuplicateLine:
    """One bank line that sits in more than one account.

    Attributes
    ----------
    day : date
        The date of the line.
    amount : Decimal
        Its amount (the same in every copy).
    description : str
        Its description, as the first copy has it.
    copies : tuple[Entry, ...]
        The copies, one or more in each of at least two accounts, by account label.
    """

    day: date
    amount: Decimal
    description: str
    copies: tuple[Entry, ...]


@dataclass(frozen=True)
class DuplicatePair:
    """The lines that two (or more) accounts have in common.

    Attributes
    ----------
    accounts : tuple[AccountId, ...]
        The accounts that hold the copies, in the order of their labels.
    labels : dict[AccountId, str]
        The label of each of these accounts.
    sizes : dict[AccountId, int]
        How many transactions each of these accounts holds in all.
    lines : tuple[DuplicateLine, ...]
        The shared lines, oldest first.
    """

    accounts: tuple[AccountId, ...]
    labels: dict[AccountId, str]
    sizes: dict[AccountId, int]
    lines: tuple[DuplicateLine, ...]

    @property
    def suggested_keep(self) -> AccountId:
        """The account that most likely owns the lines: the one with the fewest transactions (a savings account that
        a card statement repeats, not the other way round). The user can pick another."""
        return min(self.accounts, key=lambda a: (self.sizes[a], self.labels[a]))

    def copies_to_remove(self, keep: AccountId) -> list[Entry]:
        """The copies that are not in the account to keep.

        Parameters
        ----------
        keep : AccountId
            The account whose copies stay.

        Returns
        -------
        list[Entry]
            Every copy of the lines in the other accounts, oldest first.
        """
        return [copy for line in self.lines for copy in line.copies if copy.account.id != keep]


def find_duplicate_pairs(entries: Iterable[Entry]) -> list[DuplicatePair]:
    """Find the lines that appear in more than one account, grouped by the accounts that share them.

    A line is the same when its day, its signed amount and its description (trimmed, upper case) are the same. Equal
    lines inside one account are not reported: a file may hold the same coffee twice. The two halves of a transfer
    have opposite amounts, so they are not mistaken for copies.

    Parameters
    ----------
    entries : Iterable[Entry]
        Every entry of the ledger.

    Returns
    -------
    list[DuplicatePair]
        One per set of accounts that share lines, the largest first.
    """
    entries = list(entries)
    sizes: dict[AccountId, int] = defaultdict(int)
    by_line: dict[tuple[date, Decimal, str], list[Entry]] = defaultdict(list)
    for entry in entries:
        sizes[entry.account.id] += 1
        by_line[(entry.txn.date.date(), entry.txn.amount, entry.txn.description.strip().upper())].append(entry)

    shared: dict[frozenset[AccountId], list[DuplicateLine]] = defaultdict(list)
    labels: dict[AccountId, str] = {}
    for (day, amount, _), copies in by_line.items():
        accounts = frozenset(c.account.id for c in copies)
        if len(accounts) < 2:
            continue
        copies.sort(key=lambda c: (c.account_label, str(c.txn.id)))
        labels.update({c.account.id: c.account_label for c in copies})
        shared[accounts].append(DuplicateLine(day, amount, copies[0].txn.description, tuple(copies)))

    pairs = []
    for accounts, lines in shared.items():
        ordered = tuple(sorted(accounts, key=lambda a: labels[a]))
        lines.sort(key=lambda l: (l.day, l.description))
        pairs.append(DuplicatePair(ordered, {a: labels[a] for a in ordered}, {a: sizes[a] for a in ordered}, tuple(lines)))
    pairs.sort(key=lambda p: (-len(p.lines), [p.labels[a] for a in p.accounts]))
    return pairs


def remove_copies(copies: Iterable[Entry]) -> Change:
    """The change that deletes copies (with their categorizations and group memberships).

    Parameters
    ----------
    copies : Iterable[Entry]
        The entries to delete, e.g. ``DuplicatePair.copies_to_remove(keep)``.

    Returns
    -------
    Change
        A function from a state to the state without them.
    """
    ids: list[TransactionId] = [c.id for c in copies]
    return lambda state: state.without_transactions(ids)


# ── Transfers ────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class TransferMatch:
    """The transfers of the ledger, matched in pairs.

    Attributes
    ----------
    pairs : tuple[tuple[Entry, Entry], ...]
        The two halves of each transfer found: opposite amounts, two accounts, a few days apart.
    unmatched : tuple[Entry, ...]
        The transfers with no other half, oldest first.
    """

    pairs: tuple[tuple[Entry, Entry], ...]
    unmatched: tuple[Entry, ...]

    @property
    def unmatched_total(self) -> Decimal:
        """The sum of the unmatched transfers: how much money left or came in with no other half to show for it."""
        return sum((e.txn.amount for e in self.unmatched), Decimal(0))


def match_transfers(entries: Iterable[Entry], window_days: int = TRANSFER_WINDOW_DAYS) -> TransferMatch:
    """Pair up the transfers: one out of an account, one into another, the same amount.

    Two transfers that share a ``transfer_id`` are a pair. The others are paired by amount (opposite), accounts
    (different) and date (within ``window_days``), the nearest date first; each transfer joins one pair at most.

    Parameters
    ----------
    entries : Iterable[Entry]
        Every entry of the ledger; only those filed under the Transfer type are looked at.
    window_days : int
        The most days between the two halves.

    Returns
    -------
    TransferMatch
        The pairs and the transfers left over.
    """
    transfers = sorted((e for e in entries if e.flow is CategoryType.Transfer), key=lambda e: (e.txn.date, str(e.txn.id)))
    used: set[TransactionId] = set()
    pairs: list[tuple[Entry, Entry]] = []

    by_link: dict[str, list[Entry]] = defaultdict(list)
    for entry in transfers:
        if entry.txn.transfer_id:
            by_link[entry.txn.transfer_id].append(entry)
    for halves in by_link.values():
        if len(halves) == 2 and halves[0].account.id != halves[1].account.id:
            pairs.append((halves[0], halves[1]))
            used.update(h.id for h in halves)

    by_amount: dict[Decimal, list[Entry]] = defaultdict(list)
    for entry in transfers:
        if entry.id not in used:
            by_amount[entry.txn.amount].append(entry)
    reach = timedelta(days=window_days)
    for entry in transfers:
        if entry.id in used:
            continue
        best = None
        for other in by_amount.get(-entry.txn.amount, ()):
            if other.id in used or other.account.id == entry.account.id:
                continue
            gap = abs(other.txn.date - entry.txn.date)
            if gap <= reach and (best is None or gap < best[0]):
                best = (gap, other)
        if best is not None:
            used.update((entry.id, best[1].id))
            pairs.append((entry, best[1]))
    return TransferMatch(tuple(pairs), tuple(e for e in transfers if e.id not in used))


__all__ = ["Change", "DuplicateLine", "DuplicatePair", "TRANSFER_WINDOW_DAYS", "TransferMatch",
           "find_duplicate_pairs", "match_transfers", "remove_copies"]
