"""
budgie/interchange/exporter.py

Export a part of the ledger as a project of its own.

An export is a function from the ledger to a smaller ledger: ``extract(state, selection)`` picks the records the user
asked for, adds what they cannot do without (the owners of the accounts, the parents of a category) and drops what would
point at something that is left out. It changes nothing and writes nothing, so a page can call it for every click to show
what an export would hold. ``export_project`` writes the result as a project file.

Ids are kept, so a record in the export is the same record as in the source.
"""
from __future__ import annotations

import os
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from typing import Optional

from budgie.analysis.entries import build_entries
from budgie.analysis.scope import Criterion, DateRange, InAccounts, Scope
from budgie.ledger.ids import AccountId, CategoryId, GroupId, RuleId, TransactionId
from budgie.ledger.records.account import AccountRecord
from budgie.ledger.records.categories import CategoryRecord
from budgie.ledger.records.categorization import Categorization
from budgie.ledger.records.groups import GroupRecord, MembershipRecord
from budgie.ledger.records.rules import RuleRecord
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.state import LedgerState
from budgie.project import ProjectError, ProjectFile


@dataclass(frozen=True)
class ExportSelection:
    """What to take from the ledger. The default takes all of it.

    Attributes
    ----------
    accounts : frozenset[AccountId], optional
        The accounts to take, with their transactions and their owners. ``None`` takes all of them, and all persons
        too, also one who owns no account; an empty set takes none (and so no transaction and no person).
    first, last : date, optional
        The first and the last UTC day of the transactions to take, both included. ``None`` leaves that side open.
    categories : frozenset[CategoryId], optional
        The category definitions to take, exactly these: choosing a category does not choose the ones below it. The
        parents of a chosen category come too, because a category cannot exist without them. ``None`` takes all of
        them; an empty set takes none. The choice is of definitions only: a transaction that is filed under a category
        that is left out stays in the export, without a category.
    scope : Scope
        More conditions on the transactions, all of which must hold (the filter of the Transactions page is one).
    keep_categorizations : bool
        Whether the transactions keep their category. When false they are all uncategorized.
    keep_rules : bool
        Whether the rules of the chosen categories come with them.
    keep_groups : bool
        Whether the groups come with the members that are left.
    """

    accounts: Optional[frozenset[AccountId]] = None
    first: Optional[date] = None
    last: Optional[date] = None
    categories: Optional[frozenset[CategoryId]] = None
    scope: Scope = Scope()
    keep_categorizations: bool = True
    keep_rules: bool = True
    keep_groups: bool = True


@dataclass(frozen=True)
class ExportCounts:
    """How many records of each kind an export holds."""

    persons: int = 0
    accounts: int = 0
    transactions: int = 0
    categories: int = 0
    categorizations: int = 0
    rules: int = 0
    groups: int = 0
    memberships: int = 0


@dataclass(frozen=True)
class Extraction:
    """The result of ``extract``.

    Attributes
    ----------
    state : LedgerState
        The smaller ledger: a valid ledger of its own.
    counts : ExportCounts
        How many records of each kind it holds.
    notes : tuple[str, ...]
        What the user should know about the choice: what was added or left out that they did not ask for. Empty when
        the export is exactly what the selection says.
    """

    state: LedgerState
    counts: ExportCounts
    notes: tuple[str, ...] = ()


def extract(state: LedgerState, selection: ExportSelection) -> Extraction:
    """Pick the part of a ledger that a selection describes.

    Parameters
    ----------
    state : LedgerState
        The ledger to read. It is never changed.
    selection : ExportSelection
        What to take.

    Returns
    -------
    Extraction
        The smaller ledger, its counts and the notes about what the selection implied.
    """
    if selection == ExportSelection():
        # nothing is narrowed and nothing dropped, so the part is the whole: no need to build a copy of it
        return Extraction(state, _count(state))
    notes: list[str] = []
    accounts = {a.id: a for a in state.accounts.values() if selection.accounts is None or a.id in selection.accounts}
    owners = {a.owner_id for a in accounts.values()}
    persons = {p.id: p for p in state.persons.values() if selection.accounts is None or p.id in owners}
    transactions = _transactions(state, selection, accounts)
    categories = _categories(state, selection, notes)
    rules = ({r.id: r for r in state.rules.values() if selection.categories is None or r.category_id in categories}
             if selection.keep_rules else {})
    categorizations = _categorizations(state, selection, transactions, categories, rules, notes)
    groups, memberships = (_groups(state, transactions) if selection.keep_groups else ({}, []))
    _note_split_transfers(state, transactions, notes)

    result = (LedgerState().with_persons(persons.values()).with_accounts(accounts.values())
              .with_transactions(transactions.values()).with_categories(categories.values())
              .with_rules(rules.values()).with_categorizations(categorizations)
              .with_groups(groups.values()).with_memberships(memberships))
    return Extraction(result, _count(result), tuple(notes))


def _count(state: LedgerState) -> ExportCounts:
    """How many records of each kind a ledger holds.

    Parameters
    ----------
    state : LedgerState
        The ledger.

    Returns
    -------
    ExportCounts
        The size of each of its stores.
    """
    return ExportCounts(len(state.persons), len(state.accounts), len(state.transactions), len(state.categories),
                        len(state.categorizations), len(state.rules), len(state.groups), len(state.memberships))


@dataclass(frozen=True)
class ExportedProject:
    """What ``export_project`` wrote.

    Attributes
    ----------
    path : Path
        The project file.
    counts : ExportCounts
        How many records of each kind it holds.
    notes : tuple[str, ...]
        The notes of the extraction (see ``Extraction.notes``).
    """

    path: Path
    counts: ExportCounts
    notes: tuple[str, ...] = ()


def export_project(state: LedgerState, selection: ExportSelection, sink: Path | str, *, overwrite: bool = False,
                   protect: Iterable[Path | str] = ()) -> ExportedProject:
    """Write the part of a ledger that a selection describes as a new project file.

    The file is a project like any other: Budgie can open it. It holds the records only. The saved filters, the import
    layouts and the undo history belong to the person and the machine, so they stay behind. The file appears whole or
    not at all (``ProjectFile.create`` writes it aside and renames it), so a failed export leaves an older file as it was.

    Parameters
    ----------
    state : LedgerState
        The ledger to read. It is never changed.
    selection : ExportSelection
        What to take.
    sink : Path or str
        The file to write.
    overwrite : bool, optional
        Replace ``sink`` when it exists. Default false: an existing file is an error.
    protect : Iterable[Path or str], optional
        Files that must never be written, such as the project that is open. Two spellings of one file count as the same.

    Returns
    -------
    ExportedProject
        Where the file is, what is in it and what the user should know about the choice.

    Raises
    ------
    ProjectError
        If ``sink`` is one of the ``protect`` files, exists while ``overwrite`` is false, or is in a folder that does not
        exist.
    """
    target = Path(sink)
    if any(_same_file(target, Path(other)) for other in protect):
        raise ProjectError(f"{target} is the project that is open; export to another file")
    extraction = extract(state, selection)
    ProjectFile.create(target, extraction.state, overwrite=overwrite)
    return ExportedProject(target, extraction.counts, extraction.notes)


def _same_file(a: Path, b: Path) -> bool:
    """Whether two paths name one file, even when one of them is spelled differently or does not exist yet.

    Parameters
    ----------
    a, b : Path
        The paths to compare.

    Returns
    -------
    bool
        True for one file. A path that does not exist is compared by its absolute, case-folded spelling.
    """
    if a.exists() and b.exists():
        return os.path.samefile(a, b)
    return os.path.normcase(a.resolve()) == os.path.normcase(b.resolve())


def _transactions(state: LedgerState, selection: ExportSelection,
                  accounts: dict[AccountId, AccountRecord]) -> dict[TransactionId, TransactionRecord]:
    """The transactions of the chosen accounts that meet the date range and the scope.

    Parameters
    ----------
    state : LedgerState
        The ledger to read.
    selection : ExportSelection
        What to take.
    accounts : dict[AccountId, AccountRecord]
        The accounts that were chosen, by id.

    Returns
    -------
    dict[TransactionId, TransactionRecord]
        The transactions to take, by id.
    """
    criteria: list[Criterion] = [InAccounts(frozenset(accounts))]
    if selection.first is not None or selection.last is not None:
        criteria.append(DateRange(selection.first, selection.last))
    scope = Scope(tuple(criteria)).and_(*selection.scope.criteria)
    return {entry.txn.id: entry.txn for entry in scope.select(build_entries(state))}


def _categories(state: LedgerState, selection: ExportSelection, notes: list[str]) -> dict[CategoryId, CategoryRecord]:
    """The chosen categories and their parents.

    Parameters
    ----------
    state : LedgerState
        The ledger to read.
    selection : ExportSelection
        What to take.
    notes : list[str]
        Gets a note when parents were added to the choice.

    Returns
    -------
    dict[CategoryId, CategoryRecord]
        The categories to take, by id.
    """
    if selection.categories is None:
        return dict(state.categories.items())
    chosen = {cid for cid in selection.categories if cid in state.categories}
    wanted = set(chosen)
    for cid in chosen:
        parent = state.categories[cid].parent_id
        while parent is not None and parent not in wanted:
            wanted.add(parent)
            parent = state.categories[parent].parent_id
    if len(wanted) > len(chosen):
        notes.append(f"{len(wanted) - len(chosen)} categories came with the ones you chose, because they are their parents.")
    return {cid: state.categories[cid] for cid in wanted}


def _categorizations(state: LedgerState, selection: ExportSelection, transactions: dict[TransactionId, TransactionRecord],
                     categories: dict[CategoryId, CategoryRecord], rules: dict[RuleId, RuleRecord],
                     notes: list[str]) -> dict[TransactionId, Categorization]:
    """The categories of the transactions that are taken, without the ones that would point at something left out.

    Parameters
    ----------
    state : LedgerState
        The ledger to read.
    selection : ExportSelection
        What to take.
    transactions : dict[TransactionId, TransactionRecord]
        The transactions that were chosen.
    categories : dict[CategoryId, CategoryRecord]
        The categories that were chosen.
    rules : dict[RuleId, RuleRecord]
        The rules that were chosen.
    notes : list[str]
        Gets a note for the transactions that lose their category, and for the ones that lose the link to their rule.

    Returns
    -------
    dict[TransactionId, Categorization]
        The categorizations to take, by transaction id.
    """
    if not selection.keep_categorizations:
        return {}
    kept: dict[TransactionId, Categorization] = {}
    lost = 0
    unlinked = 0
    for txn_id in transactions:
        categorization = state.categorizations.get(txn_id)
        if categorization is None:
            continue
        if categorization.target_id not in categories:
            lost += 1
            continue
        rule_id: Optional[RuleId] = categorization.matched_rule_id
        if rule_id is not None and rule_id not in rules:
            categorization = replace(categorization, matched_rule_id=None)
            unlinked += 1
        kept[txn_id] = categorization
    if lost:
        notes.append(f"{lost} transactions lose their category, because it is not in the export.")
    if unlinked:
        notes.append(f"{unlinked} transactions lose the link to the rule that categorized them, because it is not in the export.")
    return kept


def _groups(state: LedgerState,
            transactions: dict[TransactionId, TransactionRecord]) -> tuple[dict[GroupId, GroupRecord], list[MembershipRecord]]:
    """The groups that still have a member, with the memberships of the transactions that are taken.

    A group that had no member in the ledger to begin with stays, as it was.

    Parameters
    ----------
    state : LedgerState
        The ledger to read.
    transactions : dict[TransactionId, TransactionRecord]
        The transactions that were chosen.

    Returns
    -------
    tuple[dict[GroupId, GroupRecord], list[MembershipRecord]]
        The groups by id, and the memberships.
    """
    memberships = [m for m in state.memberships.values() if m.transaction_id in transactions]
    with_members = {m.group_id for m in state.memberships.values()}
    surviving = {m.group_id for m in memberships}
    groups = {g.id: g for g in state.groups.values() if g.id in surviving or g.id not in with_members}
    return groups, memberships


def _note_split_transfers(state: LedgerState, transactions: dict[TransactionId, TransactionRecord],
                          notes: list[str]) -> None:
    """Add a note when a transfer has one half in the export and the other half out of it.

    Parameters
    ----------
    state : LedgerState
        The ledger to read.
    transactions : dict[TransactionId, TransactionRecord]
        The transactions that were chosen.
    notes : list[str]
        Gets the note.
    """
    by_transfer: dict[str, list[bool]] = defaultdict(list)
    for txn in state.transactions.values():
        if txn.transfer_id:
            by_transfer[txn.transfer_id].append(txn.id in transactions)
    split = sum(1 for halves in by_transfer.values() if any(halves) and not all(halves))
    if split:
        notes.append(f"{split} transfers have only one side in the export.")


__all__ = ["ExportCounts", "ExportSelection", "ExportedProject", "Extraction", "export_project", "extract"]
