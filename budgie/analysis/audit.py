"""
budgie/analysis/audit.py

Checks on the ledger as a whole: things that are probably wrong, found by reading the entries. A check only reads;
the fix of a check, when it has one, is a *change* that the caller applies (so it is saved and can be undone).

Three checks exist now:

* ``find_duplicate_pairs``: the same line in more than one account (a file imported into two accounts). Fix:
  ``remove_copies``.
* ``find_repeated_runs``: a stretch of lines that all repeat inside one account (a statement imported twice, or
  overlapping). Fix: ``remove_surplus``.
* ``match_transfers``: the transfers that have no other half in another account. No fix: the other half is an
  account that is not in the project, or a line the user has to file.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from math import gcd
from functools import reduce
from decimal import Decimal
from typing import Callable, Iterable

from budgie.analysis.entries import Entry, Origin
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


# ── Repeated lines in a stretch ──────────────────────────────────────────────

#: A stretch needs at least this many different descriptions to be called a doubled statement: a habit (the same coffee,
#: twice a day, every day) repeats one description many times and is not a sign of a copy.
MIN_RUN_DESCRIPTIONS = 4


@dataclass(frozen=True)
class RepeatedLine:
    """One line (day, amount, description) that an account holds several times.

    Attributes
    ----------
    day : date
        The date of the line.
    amount : Decimal
        Its amount.
    description : str
        Its description, as the first copy has it.
    copies : tuple[Entry, ...]
        Every copy in the account; the ones filed by hand come first.
    keep : int
        How many copies are probably real: ``len(copies)`` divided by the factor of the stretch.
    """

    day: date
    amount: Decimal
    description: str
    copies: tuple[Entry, ...]
    keep: int

    @property
    def surplus(self) -> tuple[Entry, ...]:
        """The copies that are probably not real (the last ones, so hand-filed copies stay)."""
        return self.copies[self.keep:]


@dataclass(frozen=True)
class RepeatedRun:
    """A stretch of days in one account where lines repeat by a common factor, as a statement imported twice does.

    Attributes
    ----------
    account : AccountId
        The account that holds the lines.
    factor : int
        The greatest common divisor of how many times each line is seen (2 for a statement imported twice).
    lines : tuple[RepeatedLine, ...]
        The lines of the stretch, oldest first.
    """

    account: AccountId
    factor: int
    lines: tuple[RepeatedLine, ...]

    @property
    def first(self) -> date:
        """The first day of the stretch."""
        return self.lines[0].day

    @property
    def last(self) -> date:
        """The last day of the stretch."""
        return self.lines[-1].day

    @property
    def surplus(self) -> list[Entry]:
        """Every copy that is probably not real."""
        return [copy for line in self.lines for copy in line.surplus]


def _primes_up_to(limit: int) -> list[int]:
    """The primes from 2 to ``limit``."""
    return [n for n in range(2, limit + 1) if all(n % d for d in range(2, int(n ** 0.5) + 1))]


def find_repeated_runs(entries: Iterable[Entry], min_descriptions: int = MIN_RUN_DESCRIPTIONS) -> list[RepeatedRun]:
    """Find the stretches of an account where lines repeat together.

    A line that is seen twice is normal (two coffees), and a habit (the same coffee twice a day) is too, even when
    other expenses come between. What is not normal is several *different* lines seen twice, day after day, with no
    ordinary expense among them: that is what a statement imported twice looks like. For each prime ``p`` the
    account's days are walked in order. A day is part of a run when every line of it is seen a multiple of ``p``
    times; a day with a line that is not (one seen once, or ``3`` for ``p = 2``) ends the run, so counts ``3 4 2 2``
    give the run ``4 2 2`` for 2. A run is reported when it has at least ``min_descriptions`` different
    descriptions: a habit repeats one description, so it never counts as a run by itself. Inside a day the order of
    the lines is not known, so a day is taken whole.

    The factor of a run is the gcd of the counts: each line should be seen ``count / factor`` times. The first
    lines found claim their copies; a later prime does not reuse them.

    Parameters
    ----------
    entries : Iterable[Entry]
        Every entry of the ledger.
    min_descriptions : int
        The fewest different descriptions in a run (see ``MIN_RUN_DESCRIPTIONS``).

    Returns
    -------
    list[RepeatedRun]
        The runs found, by account label and first day.
    """
    by_account: dict[AccountId, dict[tuple[date, Decimal, str], list[Entry]]] = defaultdict(lambda: defaultdict(list))
    for entry in entries:
        by_account[entry.account.id][(entry.txn.date.date(), entry.txn.amount, entry.txn.description.strip().upper())].append(entry)

    runs: list[RepeatedRun] = []
    for account, lines in by_account.items():
        days: dict[date, list[tuple[Decimal, str]]] = defaultdict(list)
        for day, amount, text in lines:
            days[day].append((amount, text))
        claimed: set[tuple[date, Decimal, str]] = set()
        biggest = max(len(copies) for copies in lines.values())
        for prime in _primes_up_to(biggest):
            current: list[tuple[date, Decimal, str]] = []
            for when in [*sorted(days), None]:                    # ``None`` closes the last run
                fits = []
                if when is not None:
                    todo = [(when, amount, text) for amount, text in days[when] if (when, amount, text) not in claimed]
                    # the day is part of the run only when every line of it repeats by this factor: a line seen once
                    # (an ordinary expense) shows the day was not doubled
                    if todo and all(len(lines[key]) > 1 and len(lines[key]) % prime == 0 for key in todo):
                        fits = sorted(todo)
                if fits:
                    current.extend(fits)
                    continue
                if len({text for _, _, text in current}) >= min_descriptions:
                    factor = reduce(gcd, (len(lines[key]) for key in current))
                    runs.append(RepeatedRun(account, factor, tuple(
                        RepeatedLine(d, a, _ordered(lines[(d, a, t)])[0].txn.description, _ordered(lines[(d, a, t)]),
                                     len(lines[(d, a, t)]) // factor) for d, a, t in current)))
                    claimed.update(current)
                current = []
    runs.sort(key=lambda r: (r.lines[0].copies[0].account_label, r.first))
    return runs


def _ordered(copies: list[Entry]) -> tuple[Entry, ...]:
    """Copies of one line, those filed by hand (or by import) first, so a fix removes the others."""
    return tuple(sorted(copies, key=lambda e: (e.origin is not Origin.MANUAL, str(e.txn.id))))


def remove_surplus(runs: Iterable[RepeatedRun]) -> Change:
    """The change that deletes the surplus copies of one or more runs.

    Parameters
    ----------
    runs : Iterable[RepeatedRun]
        The runs to put right.

    Returns
    -------
    Change
        A function from a state to the state without the surplus copies.
    """
    return remove_copies([copy for run in runs for copy in run.surplus])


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


__all__ = ["Change", "DuplicateLine", "DuplicatePair", "MIN_RUN_DESCRIPTIONS", "RepeatedLine", "RepeatedRun",
           "TRANSFER_WINDOW_DAYS", "TransferMatch", "find_duplicate_pairs", "find_repeated_runs", "match_transfers",
           "remove_copies", "remove_surplus"]
