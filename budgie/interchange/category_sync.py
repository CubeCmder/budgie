"""Bring the categories of a ledger up to date with a category file.

``Import(CategorySubject(), ...)`` only adds: a category whose path exists is "known" and never touched,
whatever the file says about it. This module is the other half. It reads the same file and, for the
categories that already exist, adds the rules the file has and the ledger lacks, takes over a changed
description, and (only when asked) removes the rules the file does not have.

Rules are compared by their *spec* (what they match), not by confidence, priority or enabled. A rule the
user tuned or disabled in the app is therefore still "the same rule" and is left as it is.

Nothing is renamed, moved or deleted here: a path is the identity of a category, so a renamed category
looks like a new one. Deleting a category stays a deliberate act in the app.

A path is compared the way the ledger compares names (``path_key``: without case and the spaces around each name), since
the ledger refuses two siblings that differ only so. ``Food`` in the file is the stored ``food``, which is kept under its
own spelling, and two nodes of the file for one category are folded into one (``merge_repeats``), so a plan never holds
two records of one id and always applies.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Optional, Union

from budgie.utils.errors import StalePlanError
from budgie.ledger.ids import Id, RuleId
from budgie.interchange.core import Problem
from budgie.interchange.formats.json_format import JsonCategoryFormat
from budgie.interchange.subjects.categories import CategoryEntry, CategoryItem, CategoryPath, CategorySubject, keyed_paths, merge_repeats, path_key
from budgie.matching.matcher import describe_rule
from budgie.ledger.records.rules import RuleBody, RuleRecord
from budgie.ledger.state import LedgerState


@dataclass(frozen=True)
class CategoryDiff:
    """How one existing category differs from the file.

    Attributes
    ----------
    path : tuple[str, ...]
        The category.
    description : str or None
        The file's description when it is not empty and differs from the stored one; else ``None``.
    added : tuple[RuleRecord, ...]
        Rules of the file the category lacks, already made (ids fixed) and aimed at the category.
    removed : tuple[RuleRecord, ...]
        Stored rules the file does not have. Empty unless the plan was made to remove them.
    """

    path: CategoryPath
    description: Optional[str] = None
    added: tuple[RuleRecord, ...] = ()
    removed: tuple[RuleRecord, ...] = ()

    @property
    def is_change(self) -> bool:
        """Whether applying this diff changes anything."""
        return bool(self.description is not None or self.added or self.removed)


@dataclass(frozen=True)
class CategorySync:
    """A category file read against a ledger: what to add and what to update. It is a ledger change.

    Calling it with the state it was planned for returns the updated state. Previewing and committing
    give the same result, because every id was fixed when the plan was made.

    Attributes
    ----------
    base : LedgerState
        The state the plan is valid for; any other state is refused with ``StalePlanError``.
    new : tuple[CategoryEntry, ...]
        Categories of the file the ledger lacks, with their rules, parents first.
    diffs : tuple[CategoryDiff, ...]
        One per existing category that the file changes. Categories that already agree are left out.
    unchanged : int
        Existing categories the file says nothing new about.
    problems : tuple[Problem, ...]
        Parts of the file that could not be read.
    label : str
        Name of the change for the undo history.
    """

    base: LedgerState
    new: tuple[CategoryEntry, ...] = ()
    diffs: tuple[CategoryDiff, ...] = ()
    unchanged: int = 0
    problems: tuple[Problem, ...] = ()
    label: str = "Update categories"

    @property
    def rules_added(self) -> int:
        """Rules added to existing categories (not counting the rules of new categories)."""
        return sum(len(d.added) for d in self.diffs)

    @property
    def rules_removed(self) -> int:
        """Rules removed from existing categories."""
        return sum(len(d.removed) for d in self.diffs)

    @property
    def descriptions_changed(self) -> int:
        """Existing categories that take a new description."""
        return sum(1 for d in self.diffs if d.description is not None)

    @property
    def is_empty(self) -> bool:
        """Whether applying the plan would change nothing."""
        return not self.new and not self.diffs

    def summary(self) -> str:
        """One line for a preview: what would be added, updated and removed.

        Returns
        -------
        str
            For example ``"3 new categories · 2 updated (5 rules added, 1 removed, 1 description) · 40 unchanged"``.
        """
        parts: list[str] = []
        if self.new:
            parts.append(f"{len(self.new)} new categor{'y' if len(self.new) == 1 else 'ies'}")
        if self.diffs:
            what = [f"{self.rules_added} rule{'s' * (self.rules_added != 1)} added"]
            if self.rules_removed:
                what.append(f"{self.rules_removed} removed")
            if self.descriptions_changed:
                what.append(f"{self.descriptions_changed} description{'s' * (self.descriptions_changed != 1)}")
            parts.append(f"{len(self.diffs)} updated ({', '.join(what)})")
        if self.unchanged:
            parts.append(f"{self.unchanged} unchanged")
        if self.problems:
            parts.append(f"{len(self.problems)} problem(s)")
        return " · ".join(parts) if parts else "Nothing to change"

    def details(self, limit: int = 12) -> list[str]:
        """The updated categories as short lines, for a preview list.

        Parameters
        ----------
        limit : int
            Most lines to return; a last line says how many more there are.

        Returns
        -------
        list[str]
            One line per updated category, ``"Expense > Food > Groceries: +2 rules, -1 rule"``.
        """
        lines = []
        for diff in self.diffs:
            bits = []
            if diff.added:
                bits.append(f"+{len(diff.added)} rule{'s' * (len(diff.added) != 1)}")
            if diff.removed:
                bits.append(f"-{len(diff.removed)} rule{'s' * (len(diff.removed) != 1)}")
            if diff.description is not None:
                bits.append("new description")
            lines.append(f"{' > '.join(diff.path)}: {', '.join(bits)}")
        if len(lines) > limit:
            lines = lines[:limit] + [f"… and {len(lines) - limit} more"]
        return lines

    def __call__(self, state: LedgerState) -> LedgerState:
        """Apply the plan.

        Parameters
        ----------
        state : LedgerState
            Must be ``base``. Undo brings that state back, so the plan is valid again after the undo of its own commit.

        Returns
        -------
        LedgerState
            The updated state, or ``state`` itself when the plan is empty.

        Raises
        ------
        StalePlanError
            If ``state`` is not the state the plan was made for.
        """
        if state is not self.base:
            raise StalePlanError("the ledger changed since this update was planned; plan it again")
        if self.is_empty:
            return state
        if self.new:
            state = CategorySubject().apply(state, self.new)
        records = keyed_paths(self.base)
        described = [replace(records[path_key(d.path)][1], description=d.description)
                     for d in self.diffs if d.description is not None]
        if described:
            state = state.with_categories(described)
        added = [rule for d in self.diffs for rule in d.added]
        if added:
            state = state.with_rules(added)
        removed = [rule.id for d in self.diffs for rule in d.removed]
        if removed:
            state = state.without_rules(removed)
        return state


def _rule_key(rule: Union[RuleRecord, RuleBody]) -> str:
    """A hashable identity for what a rule matches, spec and limits (their text form), so two equal rules compare equal."""
    return describe_rule(rule)


def _new_rule_id() -> RuleId:
    """A fresh id for a rule that a sync adds.

    Returns
    -------
    RuleId
        A random id of kind ``RuleRecord``.
    """
    return Id.new(RuleRecord)


def diff_category(
    entry: CategoryEntry, item: CategoryItem, *, remove_missing: bool, make_id: Callable[[], RuleId] = _new_rule_id,
) -> CategoryDiff:
    """Compare one stored category with the file's node for the same path.

    Parameters
    ----------
    entry : CategoryEntry
        The stored category with its rules.
    item : CategoryItem
        The file's node with the same path.
    remove_missing : bool
        Whether stored rules that the file lacks are to be removed.
    make_id : Callable[[], RuleId]
        Gives the id of each added rule (random by default; tests pass a counter).

    Returns
    -------
    CategoryDiff
        What to change; ``is_change`` is false when the category already agrees with the file.
    """
    stored = {_rule_key(rule): rule for rule in entry.rules}
    wanted: dict[str, RuleBody] = {}
    for body in item.rules:
        wanted.setdefault(_rule_key(body), body)      # a rule written twice in the file counts once
    added = tuple(body.to_record(make_id(), entry.record.id) for key, body in wanted.items() if key not in stored)
    removed = tuple(rule for key, rule in stored.items() if key not in wanted) if remove_missing else ()
    text = item.description if item.description and item.description != entry.record.description else None
    return CategoryDiff(entry.path, text, added, removed)


def _repeat_problems(items: Iterable[CategoryItem]) -> tuple[Problem, ...]:
    """What to tell about the nodes of a file that name a category an earlier node already named.

    Parameters
    ----------
    items : Iterable[CategoryItem]
        The nodes in source order.

    Returns
    -------
    tuple[Problem, ...]
        One for each repeat, saying it was folded into the first node and, when both describe the category and differ,
        which description is not used (nothing of a file is dropped without a word).
    """
    first: dict[CategoryPath, tuple[str, str]] = {}      # key -> (the path as first written, the description in use)
    problems: list[Problem] = []
    for item in items:
        key, path = path_key(item.path), " > ".join(item.path)
        if key not in first:
            first[key] = (path, item.description)
            continue
        kept_path, kept = first[key]
        message = f"names the same category as {kept_path!r}; the two were taken as one"
        if kept and item.description and item.description != kept:
            message += f", and the description {item.description!r} was not used"
        first[key] = (kept_path, kept or item.description)
        problems.append(Problem(path, None, path, message))
    return tuple(problems)


def plan_sync(
    state: LedgerState, source: Path, *, update_existing: bool = True, remove_missing: bool = False,
    label: str = "Update categories", format: Optional[JsonCategoryFormat] = None,
) -> CategorySync:
    """Read a category file and plan how to bring ``state`` in line with it.

    Parameters
    ----------
    state : LedgerState
        The ledger to update.
    source : Path
        The category file.
    update_existing : bool
        ``True`` to update categories that exist (add their missing rules, take a changed description).
        ``False`` plans only the categories that are new, like a plain import.
    remove_missing : bool
        ``True`` to also remove stored rules the file does not have. Ignored unless ``update_existing``.
        Categorizations those rules made stay; their link to the rule is cleared.
    label : str
        Label of the change.
    format : JsonCategoryFormat, optional
        How to read the file; the default reads JSON.

    Returns
    -------
    CategorySync
        The plan, callable as a change on ``state``. A node of the file that names a stored category by another
        spelling (case, the spaces around a name) updates that category; two nodes that name one category are one.
    """
    batch = (format or JsonCategoryFormat()).read(source)
    subject = CategorySubject()
    stored = {path_key(entry.path): entry for _, entry in subject.existing(state)}
    items = merge_repeats(batch.items)
    fresh = [item for item in items if path_key(item.path) not in stored]
    new = tuple(subject.build_all(state, fresh)) if fresh else ()
    diffs: list[CategoryDiff] = []
    unchanged = 0
    for item in items:
        entry = stored.get(path_key(item.path))
        if entry is None:
            continue
        diff = diff_category(entry, item, remove_missing=remove_missing and update_existing) if update_existing else None
        if diff is not None and diff.is_change:
            diffs.append(diff)
        else:
            unchanged += 1
    return CategorySync(state, new, tuple(diffs), unchanged, (*batch.problems, *_repeat_problems(batch.items)), label)
