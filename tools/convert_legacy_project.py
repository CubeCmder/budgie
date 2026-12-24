"""Convert a Budgie project file of the old format (before the graph kernel) into a file of the new format, once.

Usage::

    uv run --no-sync python tools/convert_legacy_project.py SOURCE [TARGET] [--check]

The tool reads ``SOURCE`` (version 7 or 8 of the old format; see ``legacy_v7.py``) and never changes it. It then

1. **checks** the data against the new model and lists *every* problem that needs a person, in one report, and stops
   with nothing written when there is one (exit code 1); among them, two accounts of one owner (the shared accounts
   are one owner), or two categories below one parent, with one name, ignoring case and the spaces around it;
2. **repairs** what has one safe answer and lists each repair: a rule whose category is gone is detached, a missing
   kind root is made, a root's name is stored in its canonical form, and several roots of one kind become one (the one
   with the most categories stays, the children of the others move under it, nothing is merged);
3. **writes** a new file with ``ProjectFile.create`` under a temporary name, with the named filters, the last filter
   and the interface's settings carried over unchanged;
4. **proves** the new file before it gets its name: it is opened again and compared with the source record by record and
   field by field, allowing exactly the listed repairs and nothing else, and the counts per type and the sum of the
   amounts per account are compared too. If anything differs the new file is removed (exit code 2).

**The level of a category is not stored in the new format.** It is derived from the tree (``LedgerState.level_of``), so
the new record has no such column and the tool does not write one. A level of the old file that contradicts the tree is
still a problem of step 1 (the tool cannot know which of the two the person meant). The proof still compares the level:
the *derived* level of every converted category must equal the level the source held, so a category that came out at
another depth (a wrong parent) is a difference like any other.

``--check`` stops before the write: it reports what a conversion would do and writes nothing at all.

Exit codes: 0 converted (or a clean check), 1 problems that need a person, 2 a refusal or an error. The report goes to
standard output and is not kept anywhere; it names the person's accounts, transactions and categories, so the tool keeps
no log and no copy. The tool reads and writes no setting of the app.

The decoder of the old file is ``legacy_v7.py`` (standard library only). This module is the other half: it knows the
new model, and imports it.
"""
from __future__ import annotations

import argparse
import os
import sys
import uuid
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Final

import legacy_v7
from legacy_v7 import DecodeProblem, LegacyData, Refusal, Row

from budgie.graph import CommitRejected, Graph, Node
from budgie.ledger.records.account import AccountRecord, AccountType, SignConvention
from budgie.ledger.records.categories import CategoryRecord, CategoryType, canonical_kind
from budgie.ledger.records.categorization import Categorization, CategorizationSource
from budgie.ledger.records.goals import CategoryGoalRecord, GoalUnit, GroupGoalRecord
from budgie.ledger.records.groups import GroupRecord, MembershipRecord, MembershipSource
from budgie.ledger.records.person import PersonRecord
from budgie.ledger.records.rules import (
    AllOf, AmountConstraint, AnyOf, DateConstraint, KeywordSpec, MatchField, Not, RegexSpec, RuleRecord,
)
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.refusals import refuse_invalid
from budgie.ledger.schema import BUDGIE
from budgie.ledger.state import LedgerState
from budgie.project import specs
from budgie.project.file import ProjectError, ProjectFile

#: The four kinds of level-One category, in the order they are listed and created.
KINDS: Final[tuple[str, ...]] = tuple(kind.value for kind in CategoryType)

#: Fixed namespace of the ids of the roots this tool makes, so converting the same file twice gives the same ids.
_ROOT_NAMESPACE: Final = uuid.UUID("0f1d7a52-3b0c-4a53-9c1e-5d8b6c1f2a44")

#: Where a person looks, per old table: the singular noun used in the report.
_NOUN: Final[dict[str, str]] = {
    "persons": "person", "accounts": "account", "categories": "category", "rules": "rule",
    "transactions": "transaction", "categorizations": "categorization", "groups": "group",
    "memberships": "membership", "goals": "goal", "saved_filters": "saved filter", "meta": "setting",
}

#: How many differences the proof prints before it says "and n more".
_SHOWN_DIFFERENCES: Final = 20

_DAMAGED: Final = ("The build of Budgie that made this file refuses a file like this too. Restore a backup copy of the "
                   "project from before it was damaged, then run this tool again.")


# ---- what the report is made of --------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Problem:
    """A finding that needs a person.

    Attributes
    ----------
    code : str
        A short stable name of the kind of problem (``"root_name"``, ``"dangling"``, ...), for tests.
    what : str
        The thing, as the person sees it in the app.
    ident : str
        Its id in the file.
    why : str
        What is wrong.
    todo : str
        What to do about it in the app that made the file.
    """

    code: str
    what: str
    ident: str
    why: str
    todo: str


@dataclass(frozen=True)
class Change:
    """One difference between the source and the new file that a repair is allowed to make.

    A change with a ``field`` sets that field of an existing row; with no ``field`` and no ``before`` it makes the row
    ``after`` (a whole row); with no ``field`` and no ``after`` it removes the row ``before``.

    Attributes
    ----------
    table : str
        The old table.
    key : str
        The row's key (see ``_key``).
    field : str or None
        The field changed.
    before, after : Any
        The value (or whole row) before and after.
    """

    table: str
    key: str
    field: str | None
    before: Any
    after: Any


@dataclass(frozen=True)
class Repair:
    """A repair, said to the person, and the changes it makes (the proof allows exactly those)."""

    code: str
    text: str
    changes: tuple[Change, ...]


@dataclass
class Analysis:
    """The outcome of the checks and the repairs.

    Attributes
    ----------
    problems : list[Problem]
        Everything that needs a person.
    repairs : list[Repair]
        Everything that was repaired.
    notes : list[str]
        What is worth saying and needs nobody.
    rows : dict[str, list[Row]]
        The rows after the repairs (a copy; the source rows are untouched).
    """

    problems: list[Problem] = field(default_factory=list)
    repairs: list[Repair] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    rows: dict[str, list[Row]] = field(default_factory=dict)

    @property
    def changes(self) -> list[Change]:
        """Every change of every repair, in order."""
        return [change for repair in self.repairs for change in repair.changes]


def _key(table: str, row: Row) -> str:
    """The key of a row, as text: the id; for a categorization the transaction; for a membership the pair."""
    if table == "categorizations":
        return str(row["transaction_id"])
    if table == "memberships":
        return f"{row['group_id']}/{row['transaction_id']}"
    return str(row["id"])


# ---- naming things the way the app shows them ------------------------------------------------------------------------

class Namer:
    """Says what a record is, in words a person knows from the app, from the rows as they were read.

    Parameters
    ----------
    rows : dict[str, list[Row]]
        The decoded source rows.
    """

    def __init__(self, rows: dict[str, list[Row]]) -> None:
        self._rows = rows
        self._by_id: dict[str, dict[uuid.UUID, Row]] = {
            table: {row["id"]: row for row in rows.get(table, [])}
            for table in ("persons", "accounts", "categories", "rules", "transactions", "groups", "goals")}

    def person(self, ident: uuid.UUID | None) -> str:
        """An owner as a sentence says it: ``Alex``, or ``the household (no owner)`` for none."""
        if ident is None:
            return "the household (shared accounts, no owner)"
        row = self._by_id["persons"].get(ident)
        return f'"{row["name"]}"' if row is not None else f"an unknown person ({ident})"

    def account(self, ident: uuid.UUID) -> str:
        """An account by its name and its owner: ``Chequing (Alex)``."""
        row = self._by_id["accounts"].get(ident)
        if row is None:
            return f"an unknown account ({ident})"
        owner = self._by_id["persons"].get(row["owner_id"]) if row["owner_id"] is not None else None
        return f'account "{row["name"]}" ({owner["name"] if owner else "shared"})'

    def category(self, ident: uuid.UUID) -> str:
        """A category by its path, ``Expense > Food > Coffee`` (a loop or a missing parent ends the path)."""
        names: list[str] = []
        seen: set[uuid.UUID] = set()
        current: uuid.UUID | None = ident
        while current is not None and current not in seen:
            seen.add(current)
            row = self._by_id["categories"].get(current)
            if row is None:
                names.append("?")
                break
            names.append(row["name"])
            current = row["parent_id"]
        return 'category "' + " > ".join(reversed(names)) + '"'

    def group(self, ident: uuid.UUID) -> str:
        row = self._by_id["groups"].get(ident)
        return f'group "{row["name"]}"' if row else f"an unknown group ({ident})"

    def transaction(self, ident: uuid.UUID) -> str:
        """A transaction by its date, amount and description: ``2026-03-02, -45.10, "COFFEE" in account ...``."""
        row = self._by_id["transactions"].get(ident)
        if row is None:
            return f"an unknown transaction ({ident})"
        return (f'transaction {row["date"].date().isoformat()}, {row["amount"]}, "{row["description"]}" in '
                f'{self.account(row["account_id"])}')

    def rule(self, row: Row) -> str:
        return f"rule {_describe_spec(row['spec'])}"

    def goal(self, row: Row) -> str:
        unit = f' {row["per"]}' if row["per"] else " in total"
        target = self.category(row["category_id"]) if row["category_id"] else self.group(row["group_id"])
        if row["category_id"] is None and row["group_id"] is None:
            target = "nothing"
        return f'goal of {row["amount"]}{unit} on {target}'

    def row(self, table: str, row: Row) -> str:
        """Any row, in words."""
        if table == "persons":
            return f'person "{row["name"]}"'
        if table == "accounts":
            return self.account(row["id"])
        if table == "categories":
            return self.category(row["id"])
        if table == "rules":
            return self.rule(row)
        if table == "transactions":
            return self.transaction(row["id"])
        if table == "categorizations":
            return f'categorization of {self.transaction(row["transaction_id"])}'
        if table == "groups":
            return self.group(row["id"])
        if table == "memberships":
            return f'{self.transaction(row["transaction_id"])} in {self.group(row["group_id"])}'
        return self.goal(row)

    def anything(self, ident: uuid.UUID) -> str:
        """Whatever record has this id (a categorization or a membership is not found: its id is derived)."""
        for table in ("persons", "accounts", "categories", "rules", "transactions", "groups", "goals"):
            row = self._by_id[table].get(ident)
            if row is not None:
                return self.row(table, row)
        for row in self._rows.get("categorizations", []):
            if row["transaction_id"] == ident:
                return self.row("categorizations", row)
        return f"record {ident}"


def _describe_spec(spec: Row) -> str:
    """A rule spec in a few words."""
    kind = spec["kind"]
    if kind == "regex":
        return f'matching /{spec["pattern"]}/'
    if kind == "keyword":
        return f'with keyword "{spec["keyword"]}"'
    if kind == "not":
        return f'not ({_describe_spec(spec["spec"])})'
    return f'{kind.replace("_", " ")} ({", ".join(_describe_spec(s) for s in spec["specs"])})'


# ---- the checks and the repairs --------------------------------------------------------------------------------------

#: References that the old model refused to leave dangling: (table, field, table it points at, what the field is called).
_STRICT_REFERENCES: Final[tuple[tuple[str, str, str, str], ...]] = (
    ("accounts", "owner_id", "persons", "owner"),
    ("transactions", "account_id", "accounts", "account"),
    ("categories", "parent_id", "categories", "parent category"),
    ("categorizations", "transaction_id", "transactions", "transaction"),
    ("categorizations", "target_id", "categories", "category"),
    ("categorizations", "matched_rule_id", "rules", "rule that made it"),
    ("memberships", "group_id", "groups", "group"),
    ("memberships", "transaction_id", "transactions", "transaction"),
    ("goals", "category_id", "categories", "category"),
    ("goals", "group_id", "groups", "group"),
)


def _decode_problems(data: LegacyData) -> list[Problem]:
    """The rows that could not be read, as problems."""
    return [Problem("undecodable", f'{_NOUN[p.table]} "{p.label}"', p.key,
                    f"it cannot be read: {p.message}", _DAMAGED) for p in data.problems]


def check_references(data: LegacyData, namer: Namer) -> list[Problem]:
    """Every reference that dangles where the old model would not have allowed it, plus the levels of the tree.

    The new model does not store the level (it is derived from the parents), so a level of the old file that
    contradicts its parent cannot be carried over as it is: the person must say which one was meant.

    A reference to a row that is in the file but could not be decoded is not reported again: that row is a problem of
    its own. A rule whose category is gone is not a problem (it is repaired).

    Parameters
    ----------
    data : LegacyData
        The decoded file.
    namer : Namer
        Names the rows for the report.

    Returns
    -------
    list[Problem]
        One problem for each dangling reference and for each category whose level does not follow its parent.
    """
    found: list[Problem] = []
    ids = {table: {row["id"] for row in data.rows[table]} for table in data.rows if table != "categorizations"}
    ids["transactions"] = {row["id"] for row in data.rows["transactions"]}
    ids["rules"] = {row["id"] for row in data.rows["rules"]}
    for table, name, target, label in _STRICT_REFERENCES:
        for row in data.rows[table]:
            value = row[name]
            if value is None or value in ids[target] or str(value) in data.bad_keys.get(target, ()):
                continue
            found.append(Problem("dangling", namer.row(table, row), _key(table, row),
                                 f"its {label} is not in the file ({value})", _DAMAGED))
    levels = {row["id"]: row["level"] for row in data.rows["categories"]}
    for row in data.rows["categories"]:
        parent = row["parent_id"]
        if parent is None:
            expected = 1
        elif parent in levels:
            expected = levels[parent] + 1
        else:
            continue                     # a dangling parent is reported above
        if row["level"] != expected:
            found.append(Problem("level", namer.category(row["id"]), str(row["id"]),
                                 f"its level is {row['level']}, which does not follow its parent (it should be {expected}; "
                                 f"the new format does not store a level, the tree decides)",
                                 _DAMAGED))
    return found


def check_id_clashes(data: LegacyData, namer: Namer) -> list[Problem]:
    """An id that two different kinds of record share (the new model refuses it; the old one never looked)."""
    owner: dict[uuid.UUID, list[str]] = {}
    for table in ("persons", "accounts", "transactions", "categories", "rules", "groups", "goals"):
        for row in data.rows[table]:
            owner.setdefault(row["id"], []).append(table)
    return [Problem("id_clash", " and ".join(_NOUN[t] for t in tables), str(ident),
                    f"one id ({ident}) is used by a {' and a '.join(_NOUN[t] for t in tables)}",
                    _DAMAGED)
            for ident, tables in owner.items() if len(tables) > 1]


#: What to do about several goals on one category, in the words of the old app. Its Goal section shows one goal, the one with the
#: shortest unit (the lower id when two have one unit); a change of that goal, to another amount or another unit, keeps it and deletes
#: the others, so changing it to what is wanted is the way to one goal. (Its x button deletes the shown goal and then shows the next,
#: so it cannot tell when one is left.)
_TODO_CATEGORY_GOALS: Final = (
    "In the app that made the file, open Categories, select the category and look at its Goal section: it shows one goal, "
    "the one with the shortest unit. Change that goal to the amount and unit that should stay (change the amount, or pick "
    "another unit; if it already is what should stay, change the amount to another number and then back). The change "
    "deletes the other goals of the category and keeps one.")

#: What to do about several goals on one group and unit. No page of the app, old or new, shows or removes a goal on a group.
_TODO_GROUP_GOALS: Final = (
    "No page of the app shows or removes the goals of a group, so they cannot be corrected there. Either delete the group in the app "
    "(Groups, select it, Delete: this removes the group with all of its goals and its list of transactions, never the "
    "transactions, so add the group again and put the transactions back in it if it is wanted), or ask the developer of "
    "Budgie to remove the extra goals from a copy of the file.")


def check_goals(data: LegacyData, namer: Namer) -> list[Problem]:
    """Two goals that the new model would make one: it has one for a category, and one for a group and unit.

    The new model derives the id of a goal from what it is set on, so two old goals for one category (whatever their units
    or amounts), two for one group and unit, or two for the level-One categories of one kind that become one category
    (``repair_roots``) would be one record. The tool stops here, before anything is built, and says which goals they
    are; ``build_records`` and ``prove`` check once more that none slipped through.

    Parameters
    ----------
    data : LegacyData
        The decoded file.
    namer : Namer
        Names the rows for the report.

    Returns
    -------
    list[Problem]
        ``"goals_category"``, ``"goals_group"`` and ``"goals_roots"`` problems, one for each set of goals that clash.
    """
    found: list[Problem] = []
    by_category: dict[uuid.UUID, list[Row]] = {}
    by_group: dict[tuple[uuid.UUID, str | None], list[Row]] = {}
    for goal in data.rows["goals"]:
        if goal["category_id"] is not None:
            by_category.setdefault(goal["category_id"], []).append(goal)
        if goal["group_id"] is not None:
            by_group.setdefault((goal["group_id"], goal["per"]), []).append(goal)
    for category, goals in by_category.items():
        if len(goals) > 1:
            found.append(Problem(
                "goals_category", namer.category(category), str(category),
                f"it has {len(goals)} goals ({'; '.join(f'{g['amount']} {g['per']}' for g in goals)}); the new model "
                f"keeps one",
                _TODO_CATEGORY_GOALS))
    for (group, per), goals in by_group.items():
        if len(goals) > 1:
            unit = per if per else "no unit (a total)"
            found.append(Problem(
                "goals_group", namer.group(group), str(group),
                f"it has {len(goals)} goals for the same unit ({unit}: {'; '.join(str(g['amount']) for g in goals)}); "
                f"the new model keeps one for each unit",
                _TODO_GROUP_GOALS))
    roots = [row for row in data.rows["categories"] if row["parent_id"] is None]
    for kind in KINDS:
        carrying = [row for row in roots if canonical_kind(row["name"]) == kind and row["id"] in by_category]
        if len(carrying) > 1:
            names = "; ".join(f'"{row["name"]}" ({row["id"]}: {by_category[row["id"]][0]["amount"]} '
                              f'{by_category[row["id"]][0]["per"]})' for row in carrying)
            found.append(Problem(
                "goals_roots", f'the level-One categories called {kind}', ", ".join(str(r["id"]) for r in carrying),
                f"{len(carrying)} of them carry a goal: {names}. They become one category, which can hold one goal",
                f"In the app that made the file, open Categories, select each of the level-One categories called {kind} "
                f"except the one whose goal should stay, and press the x beside its goal in the Goal section."))
    return found


def check_roots(data: LegacyData, namer: Namer) -> list[Problem]:
    """A level-One category whose name is none of the four kinds (ignoring case and the spaces around the name)."""
    found: list[Problem] = []
    for row in data.rows["categories"]:
        if row["parent_id"] is None and canonical_kind(row["name"]) is None:
            found.append(Problem(
                "root_name", namer.category(row["id"]), str(row["id"]),
                f'it is a top-level category, and its name is none of {", ".join(KINDS)}',
                f'In the app, open Categories and rename "{row["name"]}" to one of {", ".join(KINDS)}, or move its '
                f"categories under one of them and delete it."))
    return found


def check_names(data: LegacyData, namer: Namer) -> list[Problem]:
    """Two accounts of one owner, two categories under one parent, two persons or two groups that have one name (the new
    model refuses them).

    Names are compared as the new model does: without case and without the spaces around them. The accounts that have
    no owner are one group. A category is compared with the others under the same parent *as the file has it*: two
    roots are not compared here, since roots of one kind become one root (``repair_roots``), and a clash that only that
    merge makes (``Food`` under one root, ``food`` under another) is solved by the merge itself with a suffix, not
    reported. The two names of a clash that the file already has stay a problem however the roots are merged.

    Parameters
    ----------
    data : LegacyData
        The decoded file.
    namer : Namer
        Names the rows for the report.

    Returns
    -------
    list[Problem]
        One problem for each set of accounts, categories, persons and groups that share a name; ``"account_name"``,
        ``"category_name"``, ``"person_name"`` and ``"group_name"``. The names are said as the person sees them, with the owner or the path of the parent.
    """
    found: list[Problem] = []
    accounts: dict[tuple[uuid.UUID | None, str], list[Row]] = defaultdict(list)
    for row in data.rows["accounts"]:
        accounts[(row["owner_id"], _fold(row["name"]))].append(row)
    for (owner_id, _), rows in accounts.items():
        if len(rows) > 1:
            owner = namer.person(owner_id)
            shown = " and ".join(f'"{row["name"]}"' for row in sorted(rows, key=lambda r: (r["name"], str(r["id"]))))
            found.append(Problem(
                "account_name", f"{len(rows)} accounts of {owner}" if owner_id is not None else f"{len(rows)} shared accounts", ", ".join(sorted(str(r["id"]) for r in rows)),
                f"they have one name, ignoring case and the spaces around it: {shown}. An owner's accounts cannot share a "
                f"name in the new model",
                f"In the app, open Accounts & Persons and rename all but one of these accounts"
                f"{'' if owner_id is None else f' of {owner}'}, or delete the ones that are not needed, then run this "
                f"tool again."))
    categories: dict[tuple[uuid.UUID, str], list[Row]] = defaultdict(list)
    for row in data.rows["categories"]:
        if row["parent_id"] is not None:
            categories[(row["parent_id"], _fold(row["name"]))].append(row)
    for (parent_id, _), rows in categories.items():
        if len(rows) > 1:
            parent = namer.category(parent_id)
            shown = " and ".join(f'"{row["name"]}"' for row in sorted(rows, key=lambda r: (r["name"], str(r["id"]))))
            found.append(Problem(
                "category_name", f"{len(rows)} categories under {parent[len('category '):]}",
                ", ".join(sorted(str(r["id"]) for r in rows)),
                f"they have one name, ignoring case and the spaces around it: {shown}. The categories under one category "
                f"cannot share a name in the new model",
                f"In the app, open Categories and rename all but one of them, or delete the ones that are not needed, then "
                f"run this tool again."))
    for table, code, noun, page in (("persons", "person_name", "persons", "Accounts & Persons"),
                                    ("groups", "group_name", "groups", "Groups")):
        named: dict[str, list[Row]] = defaultdict(list)
        for row in data.rows[table]:
            named[_fold(row["name"])].append(row)
        for rows in named.values():
            if len(rows) > 1:
                shown = " and ".join(f'"{row["name"]}"' for row in sorted(rows, key=lambda r: (r["name"], str(r["id"]))))
                found.append(Problem(
                    code, f"{len(rows)} {noun}", ", ".join(sorted(str(r["id"]) for r in rows)),
                    f"they have one name, ignoring case and the spaces around it: {shown}. Two {noun} cannot share a name "
                    f"in the new model",
                    f"In the app, open {page} and rename all but one of them, then run this tool again."))
    return found


class _Rows:
    """The rows being repaired, found by key, with the changes recorded as they are made.

    Parameters
    ----------
    rows : dict[str, list[Row]]
        The rows to repair; each row is copied, so the caller's rows stay as they were read.
    """

    def __init__(self, rows: dict[str, list[Row]]) -> None:
        self.rows: dict[str, list[Row]] = {table: [dict(row) for row in part] for table, part in rows.items()}
        self.by_key: dict[str, dict[str, Row]] = {t: {_key(t, r): r for r in part} for t, part in self.rows.items()}

    def set(self, table: str, row: Row, name: str, value: Any, changes: list[Change]) -> None:
        """Set one field of a row and record the change."""
        changes.append(Change(table, _key(table, row), name, row[name], value))
        row[name] = value

    def remove(self, table: str, row: Row, changes: list[Change]) -> None:
        """Remove a row and record it."""
        changes.append(Change(table, _key(table, row), None, dict(row), None))
        key = _key(table, row)
        self.rows[table] = [r for r in self.rows[table] if _key(table, r) != key]
        del self.by_key[table][key]

    def add(self, table: str, row: Row, changes: list[Change]) -> None:
        """Add a row and record it."""
        changes.append(Change(table, _key(table, row), None, None, dict(row)))
        self.rows[table].append(row)
        self.by_key[table][_key(table, row)] = row


def repair_rules(work: _Rows, namer: Namer) -> list[Repair]:
    """Detach every rule whose category is not in the file (the old app kept such rules, for a later re-pointing).

    Returns
    -------
    list[Repair]
        One repair for each such rule; the rule keeps everything but its category.
    """
    known = {row["id"] for row in work.rows["categories"]}
    repairs: list[Repair] = []
    for rule in work.rows["rules"]:
        if rule["category_id"] is not None and rule["category_id"] not in known:
            changes: list[Change] = []
            gone = rule["category_id"]
            work.set("rules", rule, "category_id", None, changes)
            repairs.append(Repair("rule_detached", f"{namer.rule(rule)} (id {rule['id']}): its category ({gone}) is not in "
                                  f"the file; the rule is kept, with no category (detached).", tuple(changes)))
    return repairs


def _plural(count: int, one: str, many: str) -> str:
    """``1 category``, ``2 categories``."""
    return f"{count} {one if count == 1 else many}"


def _fold(name: str) -> str:
    """A name as sibling names are compared: without case and without the spaces around it."""
    return name.strip().casefold()


def repair_roots(work: _Rows, namer: Namer, data: LegacyData) -> tuple[list[Repair], list[str]]:
    """Make the level-One categories the four kinds, one of each.

    * A root whose name is a kind but not written as stored (``expense``, ``Expense ``) is stored as the kind.
    * Of several roots of one kind, the one with the most categories under it (all depths) stays; a tie goes to the
      smallest id as text. The categories directly under the others move under it, in the order of their ids; one whose
      name (ignoring case and the spaces around it) is taken under the root that stays gets " (2)", the first free
      number. Categorizations, rules and the goal that pointed at a removed root point at the one that stays. A removed
      root is not merged into anything: it held no category of its own once its children moved.
    * A kind that has no root gets one (its id is derived from the kind, so a second conversion makes the same one).

    Parameters
    ----------
    work : _Rows
        The rows being repaired (changed in place).
    namer : Namer
        Names the rows as read.
    data : LegacyData
        The decoded file (for the filters that may name a removed root).

    Returns
    -------
    tuple[list[Repair], list[str]]
        The repairs, and notes (a saved filter that mentions a removed root).
    """
    repairs: list[Repair] = []
    notes: list[str] = []
    children: dict[uuid.UUID, list[Row]] = {}
    for row in work.rows["categories"]:
        if row["parent_id"] is not None:
            children.setdefault(row["parent_id"], []).append(row)

    def size(root: uuid.UUID) -> int:
        count, stack, seen = 0, [root], {root}
        while stack:
            for child in children.get(stack.pop(), []):
                if child["id"] not in seen:
                    seen.add(child["id"])
                    stack.append(child["id"])
                    count += 1
        return count

    roots: dict[str, list[Row]] = {}
    for row in work.rows["categories"]:
        kind = canonical_kind(row["name"]) if row["parent_id"] is None else None
        if kind is not None:
            roots.setdefault(kind, []).append(row)
    for kind in KINDS:
        group = roots.get(kind, [])
        if not group:
            made = {"id": uuid.uuid5(_ROOT_NAMESPACE, kind), "name": kind, "level": 1, "parent_id": None, "description": ""}
            changes: list[Change] = []
            work.add("categories", made, changes)
            repairs.append(Repair("root_created", f'There was no top-level category "{kind}"; one was made (id {made["id"]}).',
                                  tuple(changes)))
            continue
        keep = min(group, key=lambda r: (-size(r["id"]), str(r["id"])))
        if keep["name"] != kind:
            changes = []
            before = keep["name"]
            work.set("categories", keep, "name", kind, changes)
            repairs.append(Repair("root_renamed", f'Category "{before}" (id {keep["id"]}) is a top-level category: its name '
                                  f'is stored as "{kind}".', tuple(changes)))
        removed = sorted((r for r in group if r is not keep), key=lambda r: str(r["id"]))
        if removed:
            repairs.append(_merge_roots(work, namer, data, kind, keep, removed, children, size, notes))
    return repairs, notes


def _merge_roots(work: _Rows, namer: Namer, data: LegacyData, kind: str, keep: Row, removed: list[Row],
                 children: dict[uuid.UUID, list[Row]], size: Callable[[uuid.UUID], int], notes: list[str]) -> Repair:
    """Make several roots of one kind one root (see ``repair_roots``); the repair that says so."""
    changes: list[Change] = []
    gone = {row["id"] for row in removed}
    taken = {_fold(c["name"]) for c in children.get(keep["id"], [])}
    moving = sorted((c for root in removed for c in children.get(root["id"], [])), key=lambda c: str(c["id"]))
    renamed: list[str] = []
    for child in moving:
        original = child["name"]
        if _fold(original) in taken:
            base, number = original.strip(), 2
            while _fold(f"{base} ({number})") in taken:
                number += 1
            work.set("categories", child, "name", f"{base} ({number})", changes)
            renamed.append(f'"{original}" is now "{base} ({number})"')
        taken.add(_fold(child["name"]))
        work.set("categories", child, "parent_id", keep["id"], changes)
    counts = Counter[str]()
    for table, name in (("categorizations", "target_id"), ("rules", "category_id"), ("goals", "category_id")):
        for row in work.rows[table]:
            if row[name] in gone:
                work.set(table, row, name, keep["id"], changes)
                counts[table] += 1
    dropped = [f'"{row["name"]}" (id {row["id"]}) had the description {row["description"]!r}, which goes with it'
               for row in removed if row["description"]]
    for row in removed:
        work.remove("categories", row, changes)
        mentions = [name for name, body in [*data.saved_filters, ("the last filter", data.last_filter or ""),
                                            *data.view_settings.items()] if str(row["id"]) in body.lower()]
        if mentions:
            notes.append(f'The top-level category "{row["name"]}" (id {row["id"]}) was removed, and this holds its id: '
                         f'{", ".join(repr(m) for m in mentions)}. The text is carried over as it is; check that filter in '
                         f'the new app.')
    text = (f'There were {len(removed) + 1} top-level categories called {kind} ({keep["id"]}, '
            f'{", ".join(str(r["id"]) for r in removed)}). The one with the most categories under it ({keep["id"]}, '
            f'{_plural(size(keep["id"]), "category", "categories")} under it) stays. {_plural(len(moving), "category", "categories")} moved under it'
            + (f' ({"; ".join(renamed)})' if renamed else "")
            + f'; {_plural(counts["categorizations"], "categorization", "categorizations")}, '
            f'{_plural(counts["rules"], "rule", "rules")} and {_plural(counts["goals"], "goal", "goals")} now point at it. The other root(s) were removed' + ("; " + "; ".join(dropped) if dropped else "") + ".")
    return Repair("roots_merged", text, tuple(changes))


def analyse(data: LegacyData) -> Analysis:
    """Check the decoded file, and repair what has one safe answer.

    Everything is looked at before anything is reported, so the person sees every problem in one report.

    Parameters
    ----------
    data : LegacyData
        The decoded old file.

    Returns
    -------
    Analysis
        The problems (they decide whether anything may be written), the repairs with their changes, the notes, and the
        rows after the repairs. The rows of ``data`` are not changed.
    """
    namer = Namer(data.rows)
    result = Analysis()
    result.problems += _decode_problems(data)
    result.problems += check_references(data, namer)
    result.problems += check_id_clashes(data, namer)
    result.problems += check_roots(data, namer)
    result.problems += check_names(data, namer)
    result.problems += check_goals(data, namer)
    work = _Rows(data.rows)
    result.repairs += repair_rules(work, namer)
    roots, notes = repair_roots(work, namer, data)
    result.repairs += roots
    result.notes += notes
    if data.extra_tables:
        result.notes.append(f"Tables that are not part of the old format are not carried over: {', '.join(data.extra_tables)}.")
    if data.ignored_meta:
        result.notes.append(f"Settings of the file that are not the interface's are not carried over: "
                            f"{', '.join(data.ignored_meta)}.")
    result.rows = work.rows
    return result


# ---- building the new records ----------------------------------------------------------------------------------------

def _build(table: str, row: Row) -> Node:
    """The record of the new model for one (repaired) row.

    Raises
    ------
    ValueError
        (or ``TypeError``, ``ArithmeticError``) when the new model refuses the record on its own, for example a goal with
        an amount of zero or an amount limit whose largest amount is below its smallest.
    """
    if table == "persons":
        return PersonRecord(row["id"], row["name"], row["color"])
    if table == "accounts":
        convention = None if row["sign_convention"] is None else SignConvention(row["sign_convention"])
        return AccountRecord(row["id"], row["name"], AccountType(row["type"]), row["institution"],
                             row["account_number_last4"], row["description"], row["is_active"], row["owner_id"], convention)
    if table == "categories":
        return CategoryRecord(row["id"], row["name"], row["parent_id"], row["description"])
    if table == "rules":
        return RuleRecord(row["id"], row["category_id"], specs.from_data(row["spec"]), row["confidence"], row["priority"],
                          row["enabled"], specs.constraints_from_data(row["constraints"]))
    if table == "transactions":
        return TransactionRecord(row["id"], row["account_id"], row["date"], row["amount"], row["description"],
                                 row["merchant"], row["notes"], row["transfer_id"], row["external_id"])
    if table == "categorizations":
        return Categorization(row["target_id"], CategorizationSource(row["source"]), row["confidence"],
                              row["matched_pattern"], row["matched_rule_id"], row["transaction_id"])
    if table == "groups":
        return GroupRecord(row["id"], row["name"], row["color"], row["note"])
    if table == "memberships":
        return MembershipRecord(row["group_id"], row["transaction_id"], MembershipSource(row["source"]))
    return _build_goal(row)


def _build_goal(row: Row) -> CategoryGoalRecord | GroupGoalRecord:
    """The goal of the new model for one (repaired) row of the old table: its id is derived, so the old id is not kept.

    Parameters
    ----------
    row : Row
        An old goal: an amount, a category or a group, and a unit.

    Returns
    -------
    CategoryGoalRecord or GroupGoalRecord
        A goal on a category (it needs a unit) or on a group (the unit may be none: a total).

    Raises
    ------
    ValueError
        When the goal is on both or on neither, a goal on a category has no unit, or the amount is not a positive number
        (the ledger's own sentence).
    """
    category_id, group_id = row["category_id"], row["group_id"]
    per = None if row["per"] is None else GoalUnit(row["per"])
    goal: CategoryGoalRecord | GroupGoalRecord
    if (category_id is None) == (group_id is None):
        raise ValueError("a goal is set on a category or on a group, and on exactly one of them")
    if category_id is not None:
        if per is None:
            raise ValueError("a goal on a category needs a unit of time (per week, month, quarter or year)")
        goal = CategoryGoalRecord(category_id, row["amount"], per)
    else:
        goal = GroupGoalRecord(group_id, row["amount"], per)
    refuse_invalid(goal)       # the amount: the kernel's check, in the ledger's sentence
    return goal


def build_records(rows: dict[str, list[Row]], namer: Namer) -> tuple[list[Node], list[Problem]]:
    """Make the records of the new model from the repaired rows, each in a try of its own.

    Parameters
    ----------
    rows : dict[str, list[Row]]
        The rows after the repairs.
    namer : Namer
        Names the rows (as they were read) for the report.

    Returns
    -------
    tuple[list[Node], list[Problem]]
        The records that could be made, and a problem for each that could not (the new model refuses it).
    """
    records: list[Node] = []
    problems: list[Problem] = []
    goal_rows: dict[uuid.UUID, Row] = {}                     # the goal that made each derived id, to see two make one
    for table in legacy_v7.TABLE_COLUMNS:
        for row in rows[table]:
            try:
                record = _build(table, row)
            except (ValueError, TypeError, ArithmeticError, KeyError) as error:
                problems.append(Problem(
                    "refused", namer.row(table, row), _key(table, row), f"the new model refuses it: {error}",
                    "In the app, open it and correct the value the message names (or delete it if it is not needed), then "
                    "run this tool again."))
                continue
            if table == "goals":
                earlier = goal_rows.setdefault(record.id, row)
                if earlier is not row:                       # ``check_goals`` stops this first; this is its second lock
                    problems.append(Problem(
                        "goals_clash", namer.row(table, row), _key(table, row),
                        f"it would be the same goal as {namer.row(table, earlier)} ({_key(table, earlier)}): the new model "
                        f"has one goal for a category, and one for a group and unit",
                        _TODO_GROUP_GOALS if row["group_id"] is not None else _TODO_CATEGORY_GOALS))
                    continue
            records.append(record)
    return records, problems


def load_graph(records: Sequence[Node], namer: Namer) -> tuple[Graph | None, list[Problem]]:
    """Load the records into a graph, with every check of the new model; list every refusal.

    Parameters
    ----------
    records : Sequence[Node]
        The records of the whole ledger.
    namer : Namer
        Names the records for the report.

    Returns
    -------
    tuple[Graph or None, list[Problem]]
        The graph and no problems, or ``None`` and one problem for each violation the kernel found.
    """
    try:
        return Graph.load(BUDGIE, records), []
    except CommitRejected as error:
        found = []
        for violation in error.violations:
            what = namer.anything(violation.id)
            found.append(Problem("model", what, str(violation.id), f"the new model refuses it: {violation.render()}",
                                 "In the app, correct what the message names, then run this tool again."))
        return None, found


# ---- reading the new file back, and the proof ------------------------------------------------------------------------

def _canon(value: Any) -> Any:
    """A value in a form that two sides can be compared in without a normalisation hiding a difference.

    A decimal is its text (``10.50`` is not ``10.5``), an id its text, a moment its UTC text; lists and dicts are
    taken apart. Floats stay floats and are compared exactly.
    """
    if isinstance(value, Decimal):
        return ("decimal", str(value))
    if isinstance(value, uuid.UUID):
        return str(value)
    if hasattr(value, "astimezone") and hasattr(value, "utcoffset"):      # a datetime
        return value.astimezone(timezone.utc).isoformat()
    if isinstance(value, dict):
        return {k: _canon(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_canon(v) for v in value]
    return value


def _canon_row(table: str, row: Row) -> Row:
    """A source row as the proof compares it. A membership's id and a categorization have no id of their own to keep."""
    shown = {k: _canon(v) for k, v in row.items()}
    if table == "memberships":
        del shown["id"]            # derived again by the new model, from the pair
    return shown


def _spec_plain(spec: object) -> Row:
    """A spec of the new model in the shape of the old file (written here, not taken from ``specs``)."""
    if isinstance(spec, RegexSpec):
        return {"kind": "regex", "pattern": spec.pattern, "field": MatchField(spec.field).value}
    if isinstance(spec, KeywordSpec):
        return {"kind": "keyword", "keyword": spec.keyword, "threshold": float(spec.threshold)}
    if isinstance(spec, AllOf):
        return {"kind": "all_of", "specs": [_spec_plain(s) for s in spec.specs]}
    if isinstance(spec, AnyOf):
        return {"kind": "any_of", "specs": [_spec_plain(s) for s in spec.specs]}
    assert isinstance(spec, Not)
    return {"kind": "not", "spec": _spec_plain(spec.spec)}


def _limit_plain(limit: object) -> Row:
    """A rule limit of the new model in the shape of the old file."""
    if isinstance(limit, AmountConstraint):
        return {"kind": "amount", "minimum": str(limit.minimum),
                "maximum": None if limit.maximum is None else str(limit.maximum), "direction": limit.direction.value}
    assert isinstance(limit, DateConstraint)
    return {"kind": "date", "weekdays": sorted(limit.weekdays), "days_of_month": sorted(limit.days_of_month),
            "start": None if limit.start is None else limit.start.isoformat(),
            "end": None if limit.end is None else limit.end.isoformat()}


def rows_of_state(state: LedgerState) -> dict[str, dict[str, Row]]:
    """The content of a ledger state as plain rows, in the shape the proof compares: ``{table: {key: row}}``.

    Written here, with its own code, so the proof does not lean on the code that wrote the file. A membership has no
    ``id`` (it is derived by the new model), and a goal is keyed by what it is set on (``_goal_target``), also without an
    ``id``: the ids of the old goals are not kept. A category's ``level`` is not in the file: it is the derived one
    (``LedgerState.level_of``), so the proof compares it with the level the source held.

    Parameters
    ----------
    state : LedgerState
        The state read back from the new file.

    Returns
    -------
    dict[str, dict[str, Row]]
        For each old table, its rows by key (see ``_key``).
    """
    out: dict[str, dict[str, Row]] = {table: {} for table in legacy_v7.TABLE_COLUMNS}
    for p in state.persons.values():
        out["persons"][str(p.id)] = _canon({"id": p.id, "name": p.name, "color": p.color})
    for a in state.accounts.values():
        out["accounts"][str(a.id)] = _canon({
            "id": a.id, "name": a.name, "type": a.type.value, "institution": a.institution,
            "account_number_last4": a.account_number_last4, "description": a.description, "is_active": a.is_active,
            "owner_id": a.owner_id, "sign_convention": None if a.sign_convention is None else int(a.sign_convention)})
    for c in state.categories.values():
        out["categories"][str(c.id)] = _canon({"id": c.id, "name": c.name,
                                               "level": int(state.level_of(c.id)), "parent_id": c.parent_id,
                                               "description": c.description})
    for r in state.rules.values():
        out["rules"][str(r.id)] = _canon({
            "id": r.id, "category_id": r.category_id, "spec": _spec_plain(r.spec), "confidence": r.confidence,
            "priority": r.priority, "enabled": r.enabled, "constraints": [_limit_plain(x) for x in r.constraints]})
    for t in state.transactions.values():
        out["transactions"][str(t.id)] = _canon({
            "id": t.id, "account_id": t.account_id, "date": t.date, "amount": t.amount, "description": t.description,
            "merchant": t.merchant, "notes": t.notes, "transfer_id": t.transfer_id, "external_id": t.external_id})
    for txn, z in state.categorizations.items():
        out["categorizations"][str(txn)] = _canon({
            "transaction_id": txn, "target_id": z.target_id, "source": z.source.value, "confidence": z.confidence,
            "matched_pattern": z.matched_pattern, "matched_rule_id": z.matched_rule_id})
    for g in state.groups.values():
        out["groups"][str(g.id)] = _canon({"id": g.id, "name": g.name, "color": g.color, "note": g.note})
    for m in state.memberships.values():
        out["memberships"][f"{m.group_id}/{m.transaction_id}"] = _canon({
            "group_id": m.group_id, "transaction_id": m.transaction_id, "source": m.source.value})
    for category_goal in state.category_goals.values():
        out["goals"][_goal_target(category_goal.category_id, None, category_goal.per.value)] = _canon({
            "amount": category_goal.amount, "category_id": category_goal.category_id, "group_id": None,
            "per": category_goal.per.value})
    for group_goal in state.group_goals.values():
        out["goals"][_goal_target(None, group_goal.group_id, None if group_goal.per is None else group_goal.per.value)] = _canon({
            "amount": group_goal.amount, "category_id": None, "group_id": group_goal.group_id,
            "per": None if group_goal.per is None else group_goal.per.value})
    return out


def _goal_target(category_id: uuid.UUID | None, group_id: uuid.UUID | None, per: str | None) -> str:
    """What a goal is set on, as the new model tells goals apart: a category, or a group and a unit (none is a total).

    The ids of the old goals are not kept (the new ones derive from this), so this is what pairs an old goal with a new one.
    """
    if category_id is not None:
        return f"category {category_id}"
    return f"group {group_id} {per or 'total'}"


def pair_goals(goals: dict[str, Row]) -> tuple[dict[str, Row], list[str]]:
    """The expected goals, by what each is set on instead of by the id of the old goal.

    Parameters
    ----------
    goals : dict[str, Row]
        The goals of the source after the log of changes (``expected_rows``), by old id, in the proof's form.

    Returns
    -------
    tuple[dict[str, Row], list[str]]
        The goals by target, without their old ids, and one line for each set of goals that would be one: the new
        model could not hold them apart, so the new file would hold fewer goals than the source.
    """
    paired: dict[str, Row] = {}
    first: dict[str, str] = {}                              # the old id of the goal that took each target
    clashes: list[str] = []
    for old_id in sorted(goals):
        row = goals[old_id]
        target = _goal_target(None if row["category_id"] is None else uuid.UUID(row["category_id"]),
                              None if row["group_id"] is None else uuid.UUID(row["group_id"]), row["per"])
        if target in paired:
            clashes.append(f"two goals of the source are one goal in the new model ({target}): {first[target]} and {old_id}")
            continue
        first[target] = old_id
        paired[target] = {name: value for name, value in row.items() if name != "id"}
    return paired, clashes



def expected_rows(data: LegacyData, changes: Iterable[Change]) -> tuple[dict[str, dict[str, Row]], list[str]]:
    """What the new file must hold: the rows as read, with the listed changes applied and nothing else.

    This is computed from the rows as they were read and the log of changes, never from the rows that were written, so a
    repair that does something other than what it says (or a builder that changes a value) shows up as a difference.

    Parameters
    ----------
    data : LegacyData
        The decoded old file.
    changes : Iterable[Change]
        The changes the repairs said they made, in order.

    Returns
    -------
    tuple[dict[str, dict[str, Row]], list[str]]
        The rows by table and key, and the messages for a change that does not fit the rows (a log that disagrees with the
        source), which the proof counts as a failure.
    """
    table_rows = {t: {_key(t, r): _canon_row(t, r) for r in rows} for t, rows in data.rows.items()}
    errors: list[str] = []
    for change in changes:
        part = table_rows[change.table]
        if change.field is None and change.after is None:
            if part.pop(change.key, None) is None:
                errors.append(f"the log removes {change.table} {change.key}, which is not in the source")
        elif change.field is None:
            if change.key in part:
                errors.append(f"the log makes {change.table} {change.key}, which is in the source")
            part[change.key] = _canon_row(change.table, change.after)
        else:
            row = part.get(change.key)
            if row is None or row.get(change.field) != _canon(change.before):
                errors.append(f"the log changes {change.field} of {change.table} {change.key} from a value it does not have")
                continue
            row[change.field] = _canon(change.after)
    return table_rows, errors


def prove(data: LegacyData, changes: Sequence[Change], project: Path) -> list[str]:
    """Open the new file again and compare it with the source: nothing may differ but the listed repairs.

    The file is read back through ``ProjectFile.open`` (so the new model's checks run once more), and compared

    * record by record and field by field with the source rows plus the log of changes (decimals by their text, floats
      exactly, moments as UTC);
    * by the count of each type, which is also read from the file's own table (``ProjectFile.info``);
    * by the sum of the amounts of each account;
    * on the interface's data: the named filters in their order, the last filter and the settings, as text.

    Parameters
    ----------
    data : LegacyData
        The decoded old file.
    changes : Sequence[Change]
        What the repairs changed.
    project : Path
        The new file.

    Returns
    -------
    list[str]
        One line for each difference; empty when the new file is exactly the source plus the listed repairs.
    """
    differences: list[str] = []
    try:
        handle, state = ProjectFile.open(project)
        info = ProjectFile.info(project)
    except ProjectError as error:
        return [f"the new file cannot be opened again: {error}"]
    expected, errors = expected_rows(data, changes)
    differences += errors
    actual = rows_of_state(state)
    old_goals = len(expected["goals"])
    expected["goals"], clashes = pair_goals(expected["goals"])      # the ids of the goals are not kept: pair them by target
    differences += clashes
    for table in legacy_v7.TABLE_COLUMNS:
        want, have = expected[table], actual[table]
        for key in sorted(want.keys() - have.keys()):
            differences.append(f"missing from the new file: {_NOUN[table]} {key}")
        for key in sorted(have.keys() - want.keys()):
            differences.append(f"in the new file and not in the source: {_NOUN[table]} {key}")
        for key in sorted(want.keys() & have.keys()):
            if want[key] != have[key]:
                for name in sorted(want[key].keys() | have[key].keys()):
                    if want[key].get(name) != have[key].get(name):
                        differences.append(f"{_NOUN[table]} {key}: {name} is {have[key].get(name)!r} in the new file, "
                                           f"expected {want[key].get(name)!r}")
        if len(want) != len(have) or (table == "goals" and old_goals != len(have)):
            differences.append(f"count of {table}: {len(have)} in the new file, {old_goals if table == 'goals' else len(want)} expected")
    stored = {"persons": info.counts["persons"], "accounts": info.counts["accounts"],
              "transactions": info.counts["transactions"], "categories": info.counts["categories"],
              "categorizations": info.counts["categorizations"], "rules": info.counts["rules"],
              "groups": info.counts["groups"], "memberships": info.counts["memberships"],
              "goals": info.counts["category_goals"] + info.counts["group_goals"]}
    for table, count in stored.items():
        wanted = old_goals if table == "goals" else len(expected[table])
        if count != wanted:
            differences.append(f"the file's own count of {table} is {count}, expected {wanted}")
    sums: defaultdict[str, Decimal] = defaultdict(Decimal)
    for row in data.rows["transactions"]:
        sums[str(row["account_id"])] += row["amount"]
    new_sums: defaultdict[str, Decimal] = defaultdict(Decimal)
    for transaction in state.transactions.values():
        new_sums[str(transaction.account_id)] += transaction.amount
    for account in sorted(sums.keys() | new_sums.keys()):
        if sums[account] != new_sums[account]:
            differences.append(f"sum of the amounts of account {account}: {new_sums[account]} in the new file, "
                               f"{sums[account]} in the source")
    if handle.saved_filters() != dict(data.saved_filters) or list(handle.saved_filters()) != [n for n, _ in data.saved_filters]:
        differences.append("the named filters differ (their text or their order)")
    if handle.last_filter() != data.last_filter:
        differences.append("the last filter differs")
    if handle.view_settings() != data.view_settings:
        differences.append("the interface's settings differ")
    return differences


# ---- writing ---------------------------------------------------------------------------------------------------------

def default_target(source: Path) -> Path:
    """The file a conversion writes when none is named: next to the source, with ``.converted`` before the suffix.

    Parameters
    ----------
    source : Path
        The old project file.

    Returns
    -------
    Path
        ``project.budgie`` becomes ``project.converted.budgie``.
    """
    return source.with_name(f"{source.stem}.converted{source.suffix}")


def temporary_of(target: Path) -> Path:
    """The name the new file has until the proof has passed."""
    return target.with_name(target.name + ".converting")


def check_target(source: Path, target: Path) -> None:
    """Refuse a target the tool must not write to.

    The new file is made under a temporary name and given its own name only at the end, without replacing anything, so
    these are the places where something of the person's could be in the way.

    Parameters
    ----------
    source : Path
        The old project file.
    target : Path
        Where the new file will be.

    Raises
    ------
    Refusal
        If the target (or the temporary name, or the file the project code would clear next to it) exists in any form,
        even as a broken link; if it is the source under another spelling or through a link; or its folder is missing.
    """
    temporary = temporary_of(target)
    for each in (target, temporary, temporary.with_name(temporary.name + ".new")):
        if os.path.lexists(each):
            if each is target and os.path.samefile(each, source):      # same file: another spelling, a link, a hard link
                raise Refusal("the target is the source file (under another spelling or through a link). The source is "
                              "never written to.")
            raise Refusal(f"{each} exists already. The tool never replaces a file; name another target, or move that "
                          f"file away.")
    if not target.parent.is_dir():
        raise Refusal(f"the folder {target.parent} does not exist.")


def _publish(temporary: Path, target: Path) -> None:
    """Give the finished file its name without ever replacing a file.

    A hard link fails when the name exists; where links are not possible a rename is used after a last look.
    """
    try:
        os.link(temporary, target)
    except FileExistsError:
        raise Refusal(f"{target} appeared while the tool worked. It was not replaced; the finished file is not kept.") from None
    except OSError:
        if os.path.lexists(target):
            raise Refusal(f"{target} appeared while the tool worked. It was not replaced.") from None
        os.rename(temporary, target)
        return
    os.unlink(temporary)


def write_project(temporary: Path, graph: Graph, data: LegacyData) -> None:
    """Write the new file under its temporary name, with the interface's data.

    Parameters
    ----------
    temporary : Path
        The temporary name (must not exist).
    graph : Graph
        The loaded ledger.
    data : LegacyData
        Where the named filters, the last filter and the settings come from; they are written as the text they were.
    """
    project = ProjectFile.create(temporary, LedgerState(graph))
    for name, body in data.saved_filters:
        project.save_filter(name, body)
    if data.last_filter is not None:
        project.set_last_filter(data.last_filter)
    for name, body in data.view_settings.items():
        project.set_view_setting(name, body)


# ---- the report ------------------------------------------------------------------------------------------------------

def render_report(source: Path, data: LegacyData, analysis: Analysis, *, target: Path | None, check_only: bool,
                  proof_lines: Sequence[str] | None = None, written: bool = False) -> str:
    """The report, as text.

    Parameters
    ----------
    source : Path
        The old file.
    data : LegacyData
        The decoded file (for the counts).
    analysis : Analysis
        The problems, repairs and notes.
    target : Path or None
        Where the new file goes, or ``None`` for a check.
    check_only : bool
        Whether this is a check (nothing is written).
    proof_lines : Sequence[str] or None
        The differences the proof found; ``None`` when the proof did not run.
    written : bool
        Whether the new file now exists under its name.

    Returns
    -------
    str
        The report; it ends with the result in one line.
    """
    out: list[str] = [f"Source: {source}", "Mode:   " + ("check only, nothing is written" if check_only
                                                         else f"convert into {target}")]
    counts = ", ".join(f"{len(data.rows[t])} {t}" for t in legacy_v7.TABLE_COLUMNS)
    out += [f"Read:   {counts}", f"        {len(data.saved_filters)} saved filters"
            + (", a last filter" if data.last_filter is not None else "") + f", {len(data.view_settings)} settings", ""]
    if analysis.problems:
        out += [f"PROBLEMS: {len(analysis.problems)}. Each needs a person. Fix them in the build of Budgie that made this "
                f"file, then run this tool again. Nothing was written.", ""]
        for number, problem in enumerate(analysis.problems, 1):
            out += [f"  {number}. {problem.what} (id {problem.ident})", f"     Problem: {problem.why}.",
                    f"     To do:   {problem.todo}"]
        out.append("")
    made = "would be made in the new file; nothing is written" if analysis.problems or check_only else \
        "made in the new file, not in the source"
    out.append(f"REPAIRS: {len(analysis.repairs)}" + (f" ({made})" if analysis.repairs else ""))
    out += [f"  {number}. {repair.text}" for number, repair in enumerate(analysis.repairs, 1)]
    if analysis.repairs:
        out.append("")
    if analysis.notes:
        out += ["NOTES"] + [f"  - {note}" for note in analysis.notes] + [""]
    if analysis.problems:
        out.append("The checks of the new model itself run on the rest once these problems are fixed; more can follow.")
        out.append(f"RESULT: {len(analysis.problems)} problem(s). Nothing was written.")
    elif check_only:
        out.append("RESULT: no problems. A conversion would work (nothing was written).")
    elif proof_lines is None:
        out.append("RESULT: the conversion did not run.")
    elif proof_lines:
        out += ["PROOF FAILED: the new file differs from the source in more than the listed repairs:"]
        out += [f"  - {line}" for line in proof_lines[:_SHOWN_DIFFERENCES]]
        if len(proof_lines) > _SHOWN_DIFFERENCES:
            out.append(f"  ... and {len(proof_lines) - _SHOWN_DIFFERENCES} more")
        out.append("RESULT: failed. The new file was removed.")
    elif written:
        out += ["PROOF: the new file was opened again and compared with the source, record by record and field by field;",
                "       the only differences are the listed repairs. Counts per type and the sum of the amounts of each",
                "       account are equal. Memberships and categorizations are compared by their group and transaction (their",
                "       ids are made again by the new model).",
                f"RESULT: converted. The new file is {target}"]
    return "\n".join(out)


# ---- the whole conversion --------------------------------------------------------------------------------------------

def examine(source: Path) -> tuple[LegacyData, Analysis, Graph | None]:
    """Read and check an old project: everything a conversion does before it writes.

    Parameters
    ----------
    source : Path
        The old project file (never changed).

    Returns
    -------
    tuple[LegacyData, Analysis, Graph or None]
        The decoded file, the problems, repairs and notes, and the loaded graph of the new model when there is no problem
        (the checks of the new model run on the repaired rows only when the checks before them found nothing).

    Raises
    ------
    Refusal
        When the file cannot be read (see ``legacy_v7.open_legacy``).
    """
    data = legacy_v7.open_legacy(source)
    analysis = analyse(data)
    graph: Graph | None = None
    if not analysis.problems:
        namer = Namer(data.rows)
        records, built = build_records(analysis.rows, namer)
        analysis.problems += built
        if not built:
            graph, loaded = load_graph(records, namer)
            analysis.problems += loaded
    return data, analysis, graph


def convert(source: Path, target: Path | None, *, check_only: bool) -> tuple[int, str]:
    """Check a legacy project and, unless ``check_only``, convert it.

    Parameters
    ----------
    source : Path
        The old project file (never changed).
    target : Path or None
        The new file; ``None`` means ``default_target(source)``. Ignored by a check.
    check_only : bool
        Stop after the checks, with nothing written.

    Returns
    -------
    tuple[int, str]
        The exit code (0 converted or a clean check, 1 problems that need a person, 2 the proof failed) and the report.

    Raises
    ------
    Refusal
        When the file cannot be read or the target cannot be used (the caller prints the message and exits with 2).
    """
    destination = None if check_only else (target if target is not None else default_target(source))
    if destination is not None:
        check_target(source, destination)
    data, analysis, graph = examine(source)
    if analysis.problems:
        return 1, render_report(source, data, analysis, target=destination, check_only=check_only)
    if check_only or destination is None or graph is None:
        return 0, render_report(source, data, analysis, target=destination, check_only=True)
    temporary = temporary_of(destination)
    published = False
    try:
        write_project(temporary, graph, data)
        differences = prove(data, analysis.changes, temporary)
        if legacy_v7.file_digest(source) != data.digest:
            differences.append("the source file changed while it was converted")
        if differences:
            return 2, render_report(source, data, analysis, target=destination, check_only=False, proof_lines=differences)
        _publish(temporary, destination)
        published = True
    finally:
        if not published and os.path.lexists(temporary):
            os.unlink(temporary)
    return 0, render_report(source, data, analysis, target=destination, check_only=False, proof_lines=[], written=True)


def main(argv: Sequence[str] | None = None) -> int:
    """The command line.

    Parameters
    ----------
    argv : Sequence[str] or None
        The arguments after the program name; ``None`` reads ``sys.argv``.

    Returns
    -------
    int
        0 converted (or a clean check), 1 problems that need a person, 2 a refusal or an error.
    """
    parser = argparse.ArgumentParser(
        prog="convert_legacy_project.py",
        description="Convert a Budgie project file of the old format (before the graph kernel) into the new format. "
                    "The source is never changed.")
    parser.add_argument("source", type=Path, help="the old project file")
    parser.add_argument("target", type=Path, nargs="?",
                        help="the new file (default: next to the source, with .converted before the suffix)")
    parser.add_argument("--check", action="store_true", help="report what a conversion would find and do; write nothing")
    args = parser.parse_args(argv)
    if args.check and args.target is not None:
        print("convert_legacy_project.py: --check writes nothing, so it takes no target.", file=sys.stderr)
        return 2
    try:
        code, report = convert(args.source, args.target, check_only=args.check)
    except Refusal as error:
        print(f"convert_legacy_project.py: {error}", file=sys.stderr)
        return 2
    except (OSError, ProjectError) as error:
        print(f"convert_legacy_project.py: {type(error).__name__}: {error}. Nothing was written.", file=sys.stderr)
        return 2
    except Exception as error:   # an unforeseen failure: no traceback (it could show the person's data), a short line
        print(f"convert_legacy_project.py: unexpected {type(error).__name__}: {error}. Nothing was written.", file=sys.stderr)
        return 2
    print(report)
    return code


if __name__ == "__main__":
    sys.exit(main())
