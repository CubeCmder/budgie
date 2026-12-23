"""
budgie/interchange/exporter.py

Export a part of the ledger as a project of its own.

An export is a function from the ledger to a smaller ledger: ``extract(state, selection)`` picks the records the user
asked for, adds what they cannot do without (the owners of the accounts, the parents of a category) and drops what would
point at something that is left out. It changes nothing and writes nothing, so a page can call it for every click to show
what an export would hold. ``export_project`` writes the result as a project file.

What to take is one ``Scope``, the same conditions that filter the transactions of the Transactions page, and it decides
three things at once: which transactions are taken, which accounts (the ones it names, with or without transactions in
them) and which category definitions (the ones it names). So there is one choice of accounts and one of categories, and the
export is never a set of transactions whose account or category is missing.

Ids are kept, so a record in the export is the same record as in the source.
"""
from __future__ import annotations

import os
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Optional
from uuid import UUID

from budgie.analysis.entries import CategoryKey, CategoryView, build_entries
from budgie.analysis.scope import InCategories, Scope, UnderCategory
from budgie.ledger.ids import AnyGoalId, CategoryId, GroupId, Id, RuleId, TransactionId
from budgie.ledger.records.categories import CategoryRecord
from budgie.ledger.records.categorization import Categorization
from budgie.ledger.records.goals import AnyGoal
from budgie.ledger.records.groups import GroupRecord, MembershipRecord
from budgie.ledger.records.rules import RuleRecord
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.state import LedgerState
from budgie.project import ProjectError, ProjectFile
from budgie.project.violations import WouldOverwriteOpenProject


@dataclass(frozen=True)
class ExportSelection:
    """What to take from the ledger. The default takes all of it.

    Attributes
    ----------
    scope : Scope
        The conditions on the transactions, all of which must hold. It also says which accounts and which categories come:
        the accounts that an ``InAccounts`` criterion names (also those that no transaction is left in), the categories
        that an ``InCategories`` or ``UnderCategory`` criterion names, and every account and every category when no
        criterion names any. The parents of a category that is named come too, because a category cannot exist without
        them, and the owners of the accounts come with them.
    keep_transactions : bool
        Whether the transactions come. When false the export holds accounts, categories and rules only (to share a
        category tree with its rules, for instance).
    keep_categorizations : bool
        Whether the transactions keep their category. When false they are all uncategorized.
    keep_rules : bool
        Whether the rules of the categories that come with them.
    keep_groups : bool
        Whether the groups come, with the members that are left.
    keep_goals : bool
        Whether the goals come: those on the categories that are exported, and those on the groups that are exported.
    """

    scope: Scope = Scope()
    keep_transactions: bool = True
    keep_categorizations: bool = True
    keep_rules: bool = True
    keep_groups: bool = True
    keep_goals: bool = True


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
    goals: int = 0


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
    named_accounts = selection.scope.named_accounts()
    accounts = {a.id: a for a in state.accounts.values() if named_accounts is None or a.id in named_accounts}
    owners = {a.owner_id for a in accounts.values()}
    persons = {p.id: p for p in state.persons.values() if named_accounts is None or p.id in owners}
    categories = _categories(state, selection.scope, notes)
    transactions = _transactions(state, selection)
    rules = ({r.id: r for r in state.rules.values() if r.category_id in categories} if selection.keep_rules else {})
    categorizations = _categorizations(state, selection, transactions, rules, notes)
    groups, memberships = (_groups(state, transactions) if selection.keep_groups else ({}, []))
    goals = _goals(state, categories, groups, notes) if selection.keep_goals else {}
    _note_split_transfers(state, transactions, notes)

    # All the records go in together: the pieces are consistent with each other by construction, and ``load`` runs
    # every check of a commit over the whole of them once, which is what a ledger of its own needs.
    result = LedgerState.load([
        *persons.values(), *accounts.values(), *transactions.values(), *categories.values(), *rules.values(),
        *(filing.for_transaction(transaction_id) for transaction_id, filing in categorizations.items()),
        *groups.values(), *memberships, *goals.values(),
    ])
    return Extraction(result, _count(result), tuple(notes))


def _goals(state: LedgerState, categories: Mapping[CategoryId, CategoryRecord], groups: Mapping[GroupId, GroupRecord],
           notes: list[str]) -> dict[AnyGoalId, AnyGoal]:
    """The goals that can come: the ones on exported categories and on exported groups.

    A goal on a category is a part of what the person chose, like the rules of that category. A goal on a group comes with
    the group; when the group is left out (it has no member in the export, or the groups are not taken) its goal cannot
    stay, and a note says so.

    Parameters
    ----------
    state : LedgerState
        The ledger.
    categories : Mapping[CategoryId, CategoryRecord]
        The categories that are exported.
    groups : Mapping[GroupId, GroupRecord]
        The groups that are exported.
    notes : list[str]
        Where a note about goals that were left out is added.

    Returns
    -------
    dict[AnyGoalId, AnyGoal]
        The goals by id.
    """
    taken: dict[AnyGoalId, AnyGoal] = {}
    left_out = 0
    for category_goal in state.category_goals.values():
        if category_goal.category_id in categories:
            taken[category_goal.id] = category_goal
    for group_goal in state.group_goals.values():
        if group_goal.group_id in groups:
            taken[group_goal.id] = group_goal
        else:
            left_out += 1
    if left_out:
        notes.append(f"{left_out} {'goal' if left_out == 1 else 'goals'} on groups that are not in the export "
                     f"{'was' if left_out == 1 else 'were'} left out")
    return taken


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
                        len(state.categorizations), len(state.rules), len(state.groups), len(state.memberships),
                        len(state.category_goals) + len(state.group_goals))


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
        raise ProjectError([WouldOverwriteOpenProject(target)])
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


def _transactions(state: LedgerState, selection: ExportSelection) -> dict[TransactionId, TransactionRecord]:
    """The transactions that meet the scope, or none when the selection leaves them out.

    Parameters
    ----------
    state : LedgerState
        The ledger to read.
    selection : ExportSelection
        What to take.

    Returns
    -------
    dict[TransactionId, TransactionRecord]
        The transactions to take, by id.
    """
    if not selection.keep_transactions:
        return {}
    if not selection.scope.criteria:
        return dict(state.transactions.items())
    return {entry.txn.id: entry.txn for entry in selection.scope.select(build_entries(state))}


def _categories(state: LedgerState, scope: Scope, notes: list[str]) -> dict[CategoryId, CategoryRecord]:
    """The categories that the scope names, with their parents.

    Parameters
    ----------
    state : LedgerState
        The ledger to read.
    scope : Scope
        The conditions. Every ``InCategories`` and ``UnderCategory`` criterion names categories; the ones that all of them
        name come. With none, every category comes.
    notes : list[str]
        Gets a note when parents were added to what the scope names.

    Returns
    -------
    dict[CategoryId, CategoryRecord]
        The categories to take, by id.
    """
    named = categories_named_by(state, scope)
    if named is None:
        return dict(state.categories.items())
    wanted = set(named)
    for category_id in named:
        parent = state.categories[category_id].parent_id
        while parent is not None and parent not in wanted:
            wanted.add(parent)
            parent = state.categories[parent].parent_id
    if len(wanted) > len(named):
        notes.append(f"{len(wanted) - len(named)} categories came with the ones you chose, because they are their parents.")
    return {category_id: state.categories[category_id] for category_id in wanted}


def categories_named_by(state: LedgerState, scope: Scope) -> Optional[frozenset[CategoryId]]:
    """The category records that the category criteria of a scope stand for.

    A criterion names buckets of transactions (``Entry.filter_key``): ``("sub", id)`` and ``("cat", id)`` are the category
    of that id, ``("type", name)`` is the type with that name, ``"uncat"`` is no category. ``UnderCategory`` of a category
    also takes the subcategories.

    Parameters
    ----------
    state : LedgerState
        The ledger.
    scope : Scope
        The conditions to read.

    Returns
    -------
    frozenset[CategoryId] or None
        The categories that every category criterion allows, or ``None`` when the scope has no category criterion.
    """
    view = CategoryView(state)
    named: list[frozenset[CategoryId]] = []
    for criterion in scope.criteria:
        if isinstance(criterion, InCategories):
            named.append(_records_of(state, view, criterion.keys, below=False))
        elif isinstance(criterion, UnderCategory):
            named.append(_records_of(state, view, {criterion.key}, below=True))
    return frozenset.intersection(*named) if named else None


def _records_of(state: LedgerState, view: CategoryView, keys: Collection[CategoryKey], below: bool) -> frozenset[CategoryId]:
    """The category records that some buckets stand for.

    Parameters
    ----------
    state : LedgerState
        The ledger.
    view : CategoryView
        Its categories, which know the type of a root.
    keys : Collection[CategoryKey]
        The buckets.
    below : bool
        Whether a category also stands for its subcategories (``UnderCategory``) or only for itself (``InCategories``).

    Returns
    -------
    frozenset[CategoryId]
        The ids of the records.
    """
    found: set[CategoryId] = set()
    for key in keys:
        if not isinstance(key, tuple):
            continue                                    # "uncat": the transactions with no category name no record
        kind, ref = key
        if kind in ("cat", "sub") and isinstance(ref, UUID) and ref in state.categories:
            category_id: CategoryId = Id(ref, CategoryRecord)   # a key decoded from text holds a plain UUID
            found.add(category_id)
            if below and kind == "cat":
                found.update(c.id for c in state.categories.values() if c.parent_id == category_id)
        elif kind == "type":
            for record in state.categories.values():
                if record.parent_id is None and _type_name(view, record) == ref:
                    found.add(record.id)
    return frozenset(found)


def _type_name(view: CategoryView, record: CategoryRecord) -> str:
    """The name of the type bucket of a root category: its ``CategoryType``, or its own name when it has none.

    Parameters
    ----------
    view : CategoryView
        The categories of the ledger.
    record : CategoryRecord
        A category without a parent.

    Returns
    -------
    str
        The name that ``Entry.category_key`` gives to a transaction filed at this root.
    """
    cat_type = view.type_of(record.id)
    return cat_type.value if cat_type is not None else record.name


def _categorizations(state: LedgerState, selection: ExportSelection, transactions: dict[TransactionId, TransactionRecord],
                     rules: dict[RuleId, RuleRecord], notes: list[str]) -> dict[TransactionId, Categorization]:
    """The categories of the transactions that are taken, without a link to a rule that is left out.

    Parameters
    ----------
    state : LedgerState
        The ledger to read.
    selection : ExportSelection
        What to take.
    transactions : dict[TransactionId, TransactionRecord]
        The transactions that were chosen.
    rules : dict[RuleId, RuleRecord]
        The rules that were chosen.
    notes : list[str]
        Gets a note for the transactions that lose the link to the rule that categorized them.

    Returns
    -------
    dict[TransactionId, Categorization]
        The categorizations to take, by transaction id.
    """
    if not selection.keep_categorizations:
        return {}
    kept: dict[TransactionId, Categorization] = {}
    unlinked = 0
    for txn_id in transactions:
        categorization = state.categorizations.get(txn_id)
        if categorization is None:
            continue
        rule_id: Optional[RuleId] = categorization.matched_rule_id
        if rule_id is not None and rule_id not in rules:
            categorization = replace(categorization, matched_rule_id=None)
            unlinked += 1
        kept[txn_id] = categorization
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


__all__ = ["ExportCounts", "ExportSelection", "ExportedProject", "Extraction", "categories_named_by", "export_project",
           "extract"]
