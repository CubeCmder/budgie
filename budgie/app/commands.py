"""The edits a person can make, one function for each: plain values and ids in, a labelled ``Command`` out.

A ``Command`` is a change (``LedgerState -> LedgerState``) with the label of the undo history, the ids it will create
and, when it has one, its report. It is a callable, so ``Workspace.run`` / ``Workspace.preview`` take it as it is.
Each command is **one commit**, so one undo step brings back the very state object that was there before.

**What a command knows.** It is built from ids and plain values. A command that needs a name for its label (a person
being renamed, a group being added to) takes the ``state`` the caller is looking at as its first argument and reads the
names from it; the change itself looks at the state it is *run* on, so it stays correct when the ledger has moved, and
refuses with ``RecordGone`` when the record it edits is no longer there. Ids that a command creates are made when it is
built (not when it runs), so preview, commit and redo write the same ids; they are in ``Command.created``.

**What refuses.** Every refusal is a ``Refused`` with typed violations: the ledger's (``budgie.ledger.violations``: a
name taken by an account, a category, a person or a group, a reference to nothing, a category below the deepest level...) and the
application's (``budgie.app.violations``: a record gone, a person who still owns
accounts, a category that takes no goal). A refusal that can be seen from the arguments and the state given is raised when the command is built;
the others when it runs.

**Labels** are the words of the undo history, written here once. A page that shows the history shows them as they are.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from typing import Any, Final, Never, Optional, cast
from uuid import UUID

from budgie.analysis.entries import CategoryView
from budgie.analysis.goal_progress import GoalKind, kind_of
from budgie.app.violations import (
    GoalNotAvailable, PersonOwnsAccounts, RecordGone, RecordKind,
)
from budgie.interchange.category_sync import CategorySync
from budgie.interchange.core import Resolution
from budgie.ledger import goals as goal_changes
from budgie.ledger import grouping
from budgie.ledger.ids import (
    AccountId, AnyGoalId, CategoryGoalId, CategoryId, GroupGoalId, GroupId, Id, PersonId, RuleId, TransactionId,
)
from budgie.ledger.records.account import AccountRecord, AccountType, SignConvention
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord, CategoryType
from budgie.ledger.records.categorization import Categorization
from budgie.ledger.records.goals import CategoryGoalRecord, GoalUnit
from budgie.ledger.records.groups import GroupRecord
from budgie.ledger.records.person import PersonRecord
from budgie.ledger.records.rules import RuleBody, RuleRecord
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.state import LedgerState
from budgie.matching.categorizer import CategorizationRun
from budgie.matching.matcher import describe_rule
from budgie.session.session import Change
from budgie.utils.errors import Refused
from budgie.utils.timeutil import as_utc

#: What a goal on a category is called in a label, by its kind (an expense is capped, income and savings have targets).
_GOAL_NOUN: Final[Mapping[GoalKind, str]] = {GoalKind.CAP: "limit", GoalKind.TARGET: "target"}

#: What a goal is called in a label when the category takes no kind of goal (only a goal that is already there can be removed).
_GOAL_NOUN_PLAIN: Final = "goal"

#: What a goal on a group is called in a label: a limit on what the group costs, and a total limit when it has no unit.
_GROUP_NOUN: Final = "limit"
_GROUP_NOUN_TOTAL: Final = "total limit"

#: How a unit reads after an amount in a label (``"a month"``).
_UNIT_PHRASE: Final[Mapping[GoalUnit, str]] = {
    GoalUnit.WEEK: "a week", GoalUnit.MONTH: "a month", GoalUnit.QUARTER: "a quarter", GoalUnit.YEAR: "a year",
}


#: The label of a categories file brought in, by whether it updates the categories that exist or only adds.
_SYNC_LABELS: Final[Mapping[bool, str]] = {True: "Update categories", False: "Import categories"}

#: The label of a categorization run that the person applied.
_AUTO_CATEGORIZE_LABEL: Final = "Auto-categorize"


@dataclass(frozen=True)
class Command[I = Never]:
    """A labelled change, ready for ``Workspace.run`` or ``Workspace.preview``.

    Attributes
    ----------
    label : str
        What it does, in the words of the undo history.
    change : Callable[[LedgerState], LedgerState]
        The change: pure, and one commit of the ledger.
    created : tuple[I, ...]
        The ids of the records it creates, made when the command was built (empty for a command that creates none).
    report : object
        What the change says about itself beyond the diff (an import's problems, a categorization run's counts), or ``None``.
    """

    label: str
    change: Change
    created: tuple[I, ...] = ()
    report: object = None

    def __call__(self, state: LedgerState) -> LedgerState:
        """Apply the change to ``state``."""
        return self.change(state)


# -- helpers -----------------------------------------------------------------------------------------------------------


def _found[K: UUID, V](store: Mapping[K, V], key: K, what: RecordKind) -> V:
    """The record under ``key``, or ``Refused`` with ``RecordGone``."""
    found = store.get(key)
    if found is None:
        raise Refused([RecordGone(what, key)])
    return found


def _unique(ids: Iterable[Any]) -> tuple[Any, ...]:
    """The ids without repeats, in the order given."""
    return tuple(dict.fromkeys(ids))


def _money(amount: Decimal) -> str:
    """An amount in dollars for a label: no cents for a whole number, two decimals otherwise (``$500``, ``$12.50``)."""
    return f"${amount:,.0f}" if amount == amount.to_integral_value() else f"${amount:,.2f}"


# -- persons -----------------------------------------------------------------------------------------------------------


def add_person(name: str, color: str) -> Command[PersonId]:
    """A new person.

    Parameters
    ----------
    name : str
        Their name; no other person may have it (case and the spaces around it do not count).
    color : str
        The colour of their dot, as the interface chose it (``"#1D9E75"``).

    Returns
    -------
    Command[PersonId]
        ``created`` holds the person's id. Refuses with ``PersonNameTaken`` when it runs.
    """
    person = PersonRecord(Id.new(PersonRecord), name, color)
    return Command(f"Add person {name}", lambda state: state.with_(person), (person.id,))


def rename_person(state: LedgerState, person_id: PersonId, name: str) -> Command:
    """Rename a person.

    Parameters
    ----------
    state : LedgerState
        The ledger the caller is looking at (the label names the person by their present name).
    person_id : PersonId
        The person.
    name : str
        The new name; no other person may have it.

    Returns
    -------
    Command
        Refuses with ``RecordGone`` (when built, or when run if the person was deleted since) or ``PersonNameTaken``.
    """
    old = _found(state.persons, person_id, RecordKind.PERSON).name

    def change(state: LedgerState) -> LedgerState:
        return state.with_(replace(_found(state.persons, person_id, RecordKind.PERSON), name=name))

    return Command(f"Rename {old} to {name}", change)


def delete_person(state: LedgerState, person_id: PersonId) -> Command:
    """Delete a person who owns no account.

    Parameters
    ----------
    state : LedgerState
        The ledger the caller is looking at (for the name).
    person_id : PersonId
        The person.

    Returns
    -------
    Command
        Refuses with ``RecordGone`` or, when the person still owns accounts, ``PersonOwnsAccounts``: the ledger would
        delete the accounts and their transactions with them, and a person must say so first by deleting or
        reassigning them.
    """
    name = _found(state.persons, person_id, RecordKind.PERSON).name

    def change(state: LedgerState) -> LedgerState:
        _found(state.persons, person_id, RecordKind.PERSON)
        owned = len(state.index.accounts_for_person(person_id))
        if owned:
            raise Refused([PersonOwnsAccounts(name, owned)])
        return state.without(person_id)

    return Command(f"Delete person {name}", change)


# -- accounts ----------------------------------------------------------------------------------------------------------


def add_account(name: str, type: AccountType, owner_id: Optional[PersonId] = None, institution: str = "",
                sign_convention: Optional[SignConvention] = None) -> Command[AccountId]:
    """A new account.

    Parameters
    ----------
    name : str
        Its name; unique for one owner (case and the spaces around it do not count).
    type : AccountType
        What kind of account it is.
    owner_id : PersonId, optional
        Its owner; ``None`` for a shared account.
    institution : str
        The bank or card company.
    sign_convention : SignConvention, optional
        How its files write expenses; ``None`` follows the account type.

    Returns
    -------
    Command[AccountId]
        ``created`` holds the id. Refuses with the ledger's ``AccountNameTaken``, or ``RecordMissing`` for an unknown owner.
    """
    account = AccountRecord(Id.new(AccountRecord), name, type, institution=institution, owner_id=owner_id,
                            sign_convention=sign_convention)
    return Command(f"Add account {name}", lambda state: state.with_(account), (account.id,))


def edit_account(account_id: AccountId, name: str, type: AccountType, institution: str, owner_id: Optional[PersonId],
                 sign_convention: Optional[SignConvention]) -> Command:
    """Change what the account dialog shows of an account; what it does not show (the notes, the last four digits) stays.

    Parameters
    ----------
    account_id : AccountId
        The account.
    name, type, institution, owner_id, sign_convention
        The new values, as for ``add_account`` (``None`` for the sign convention follows the type).

    Returns
    -------
    Command
        Refuses with ``RecordGone``, ``AccountNameTaken`` or ``RecordMissing`` (an unknown owner).
    """
    def change(state: LedgerState) -> LedgerState:
        current = _found(state.accounts, account_id, RecordKind.ACCOUNT)
        return state.with_(replace(current, name=name, type=type, institution=institution, owner_id=owner_id,
                                   sign_convention=sign_convention))

    return Command(f"Edit account {name}", change)


def assign_account(state: LedgerState, account_id: AccountId, owner_id: PersonId) -> Command:
    """Give an account to a person.

    Parameters
    ----------
    state : LedgerState
        The ledger the caller is looking at (for the names in the label).
    account_id : AccountId
        The account.
    owner_id : PersonId
        The new owner.

    Returns
    -------
    Command
        Refuses with ``RecordGone``, or ``AccountNameTaken`` when the new owner has an account of that name.
    """
    account = _found(state.accounts, account_id, RecordKind.ACCOUNT)
    owner = _found(state.persons, owner_id, RecordKind.PERSON)

    def change(state: LedgerState) -> LedgerState:
        current = _found(state.accounts, account_id, RecordKind.ACCOUNT)
        return state.with_(replace(current, owner_id=owner_id))

    return Command(f"Assign {account.name} to {owner.name}", change)


def delete_account(state: LedgerState, account_id: AccountId) -> Command:
    """Delete an account with its transactions (and what hangs on them: categorizations, group memberships).

    Parameters
    ----------
    state : LedgerState
        The ledger the caller is looking at (for the name).
    account_id : AccountId
        The account.

    Returns
    -------
    Command
        Refuses with ``RecordGone`` when built. ``queries.delete_impact`` says what it takes.
    """
    name = _found(state.accounts, account_id, RecordKind.ACCOUNT).name
    return Command(f"Delete account {name}", lambda state: state.without(account_id))


# -- transactions ------------------------------------------------------------------------------------------------------


def add_transaction(account_id: AccountId, date: datetime, amount: Decimal, description: str, merchant: str = "",
                    notes: str = "") -> Command[TransactionId]:
    """A new transaction, uncategorized.

    Parameters
    ----------
    account_id : AccountId
        Its account.
    date : datetime
        When it happened; a date without a zone is read as a UTC calendar stamp, any other is converted to UTC.
    amount : Decimal
        Negative for an expense.
    description : str
        The bank's text.
    merchant, notes : str
        The merchant and the person's notes.

    Returns
    -------
    Command[TransactionId]
        ``created`` holds the id. Refuses with ``RecordMissing`` for an unknown account.
    """
    record = TransactionRecord(Id.new(TransactionRecord), account_id, as_utc(date), amount, description, merchant, notes)
    return Command(f"Add transaction {description}", lambda state: state.with_(record), (record.id,))


def edit_transaction(transaction_id: TransactionId, account_id: AccountId, date: datetime, amount: Decimal,
                     description: str, merchant: str, notes: str) -> Command:
    """Change what the transaction editor shows of a transaction; the bank id, the transfer link and the category stay.

    Parameters
    ----------
    transaction_id : TransactionId
        The transaction.
    account_id, date, amount, description, merchant, notes
        The new values, as for ``add_transaction``.

    Returns
    -------
    Command
        Refuses with ``RecordGone`` or ``RecordMissing`` (an unknown account).
    """
    def change(state: LedgerState) -> LedgerState:
        current = _found(state.transactions, transaction_id, RecordKind.TRANSACTION)
        return state.with_(replace(current, account_id=account_id, date=as_utc(date), amount=amount,
                                   description=description, merchant=merchant, notes=notes))

    return Command(f"Edit transaction {description}", change)


def delete_transactions(transaction_ids: Sequence[TransactionId]) -> Command:
    """Delete transactions, with their categorizations and group memberships.

    Parameters
    ----------
    transaction_ids : Sequence[TransactionId]
        The transactions; one that is not there is ignored.

    Returns
    -------
    Command
        One commit for all of them.
    """
    ids = _unique(transaction_ids)
    return Command(f"Delete {len(ids)} transaction(s)", lambda state: state.without(*ids))


def categorize(state: LedgerState, transaction_ids: Sequence[TransactionId], category_id: CategoryId) -> Command:
    """File transactions under a category by hand: the source is ``MANUAL`` at full confidence, so no automatic run replaces it.

    Parameters
    ----------
    state : LedgerState
        The ledger the caller is looking at (for the category's name).
    transaction_ids : Sequence[TransactionId]
        The transactions; each replaces its present categorization, whatever made it.
    category_id : CategoryId
        The category, at any level.

    Returns
    -------
    Command
        Refuses with ``RecordGone`` for the category, or ``RecordMissing`` for a transaction that is not there.
    """
    name = _found(state.categories, category_id, RecordKind.CATEGORY).name
    ids = _unique(transaction_ids)
    filing = Categorization(category_id)

    def change(state: LedgerState) -> LedgerState:
        return state.with_(*(filing.for_transaction(each) for each in ids))

    return Command(f"Categorize {len(ids)} transaction(s) as {name}", change)


def clear_category(transaction_ids: Sequence[TransactionId]) -> Command:
    """Take the category off transactions; the transactions stay.

    A categorization has an id of its own, and ``state.without(transaction.id)`` would delete the *transaction*; this
    goes through ``state.categorizations.ids_of``.

    Parameters
    ----------
    transaction_ids : Sequence[TransactionId]
        The transactions; one that has no category is skipped.

    Returns
    -------
    Command
        One commit.
    """
    ids = _unique(transaction_ids)
    return Command(f"Clear category of {len(ids)} transaction(s)",
                   lambda state: state.without(*state.categorizations.ids_of(ids)))


# -- categories --------------------------------------------------------------------------------------------------------


def add_category(cat_type: CategoryType, name: str) -> Command[CategoryId]:
    """A category (level Two) under a type; the first category of a type makes the type's root in the same commit.

    Parameters
    ----------
    cat_type : CategoryType
        Income, Savings, Expense or Transfer.
    name : str
        Its name; unique below the type (case and the spaces around it do not count).

    Returns
    -------
    Command[CategoryId]
        ``created`` holds the id of the category (not of the root). Refuses with ``CategoryNameTaken`` when it runs.
    """
    new_id = Id.new(CategoryRecord)
    root_id = Id.new(CategoryRecord)           # used only when the type has no root yet

    def change(state: LedgerState) -> LedgerState:
        root = next((c for c in state.categories.values() if c.parent_id is None and c.name == cat_type.value), None)
        made = [] if root is not None else [CategoryRecord(root_id, cat_type.value)]
        parent_id = root.id if root is not None else root_id
        return state.with_(*made, CategoryRecord(new_id, name, parent_id))

    return Command(f"Add category {name}", change, (new_id,))


def add_subcategory(parent_id: CategoryId, name: str) -> Command[CategoryId]:
    """A category one level below another.

    Parameters
    ----------
    parent_id : CategoryId
        The parent; it must be a level-One or level-Two category (a tree is at most three deep).
    name : str
        Its name; unique below the parent.

    Returns
    -------
    Command[CategoryId]
        ``created`` holds the id. Refuses with ``RecordGone``, ``CategoryTooDeep`` or ``CategoryNameTaken`` when it runs.
    """
    new_id = Id.new(CategoryRecord)

    def change(state: LedgerState) -> LedgerState:
        _found(state.categories, parent_id, RecordKind.CATEGORY)   # a parent that is gone is "record gone", not a bare reference
        return state.with_(CategoryRecord(new_id, name, parent_id))

    return Command(f"Add subcategory {name}", change, (new_id,))


def rename_category(state: LedgerState, category_id: CategoryId, name: str) -> Command:
    """Rename a category or subcategory.

    Parameters
    ----------
    state : LedgerState
        The ledger the caller is looking at (for the present name).
    category_id : CategoryId
        The category.
    name : str
        The new name; unique below its parent. Its transactions, rules and goals stay with it.

    Returns
    -------
    Command
        Refuses with ``RecordGone``, ``CategoryNameTaken`` or ``RootNotAKind`` (a root is one of the four types).
    """
    old = _found(state.categories, category_id, RecordKind.CATEGORY).name

    def change(state: LedgerState) -> LedgerState:
        return state.with_(replace(_found(state.categories, category_id, RecordKind.CATEGORY), name=name))

    return Command(f"Rename {old} to {name}", change)


def move_subcategory(state: LedgerState, category_id: CategoryId, new_parent_id: CategoryId) -> Command:
    """Move a subcategory below another category. It keeps its id, so its transactions and rules follow it.

    Parameters
    ----------
    state : LedgerState
        The ledger the caller is looking at (for the names).
    category_id : CategoryId
        The subcategory.
    new_parent_id : CategoryId
        The new parent. The subcategory takes the level below it (a category moved under a type becomes a category),
        and what hangs below it goes with it.

    Returns
    -------
    Command
        Refuses with ``RecordGone``, ``CategoryTooDeep`` (it, or something below it, would sit below level Three),
        ``CategoryNameTaken`` (the parent has a subcategory of that name) or ``ReferenceLoop``.
    """
    sub = _found(state.categories, category_id, RecordKind.CATEGORY).name
    target = _found(state.categories, new_parent_id, RecordKind.CATEGORY).name

    def change(state: LedgerState) -> LedgerState:
        return state.with_(replace(_found(state.categories, category_id, RecordKind.CATEGORY), parent_id=new_parent_id))

    return Command(f"Move {sub} to {target}", change)


def delete_category(state: LedgerState, category_id: CategoryId) -> Command:
    """Delete a category with its whole subtree and the categorizations filed under it; its rules stay, detached.

    Parameters
    ----------
    state : LedgerState
        The ledger the caller is looking at (for the name and the level).
    category_id : CategoryId
        The category or subcategory.

    Returns
    -------
    Command
        Refuses with ``RecordGone`` when built. ``queries.delete_impact`` says what it takes.
    """
    category = _found(state.categories, category_id, RecordKind.CATEGORY)
    noun = "subcategory" if state.level_of(category_id) == CategoryLevel.Three else "category"
    return Command(f"Delete {noun} {category.name}", lambda state: state.without(category_id))


# -- rules -------------------------------------------------------------------------------------------------------------


def add_rule(state: LedgerState, category_id: CategoryId, body: RuleBody) -> Command[RuleId]:
    """A rule that files transactions under a category.

    Parameters
    ----------
    state : LedgerState
        The ledger the caller is looking at (for the category's name).
    category_id : CategoryId
        The category the rule files under.
    body : RuleBody
        What the rule matches and how it ranks (``RuleBody(spec)`` for a rule with no limits).

    Returns
    -------
    Command[RuleId]
        ``created`` holds the id. Refuses with ``RecordGone``, or the ledger's violations for a limit that is wrong.
    """
    category = _found(state.categories, category_id, RecordKind.CATEGORY)
    rule = body.to_record(Id.new(RuleRecord), category_id)
    return Command(f"Add rule {describe_rule(rule)} to {category.name}", lambda state: state.with_(rule), (rule.id,))


def remove_rule(state: LedgerState, rule_id: RuleId) -> Command:
    """Delete a rule. The categorizations it made stay, and lose only the link to it.

    Parameters
    ----------
    state : LedgerState
        The ledger the caller is looking at (for the rule's description).
    rule_id : RuleId
        The rule.

    Returns
    -------
    Command
        Refuses with ``RecordGone`` when built.
    """
    rule = _found(state.rules, rule_id, RecordKind.RULE)
    return Command(f"Remove rule {describe_rule(rule)}", lambda state: state.without(rule_id))


# -- groups ------------------------------------------------------------------------------------------------------------


def add_group(name: str, color: Optional[str], note: str = "") -> Command[GroupId]:
    """A new, empty group.

    Parameters
    ----------
    name : str
        Its name; no other group may have it (case and the spaces around it do not count).
    color : str or None
        The colour of its dot, as the interface chose it.
    note : str
        Free text.

    Returns
    -------
    Command[GroupId]
        ``created`` holds the id. Refuses with ``GroupNameTaken`` when it runs.
    """
    group = GroupRecord(Id.new(GroupRecord), name, color, note)
    return Command(f"New group {name}", lambda state: state.with_(group), (group.id,))


def create_group_with(name: str, color: Optional[str], note: str,
                      transaction_ids: Sequence[TransactionId]) -> Command[GroupId]:
    """A new group with transactions in it, in one commit (one undo removes both).

    Parameters
    ----------
    name, color, note
        As for ``add_group``.
    transaction_ids : Sequence[TransactionId]
        The transactions to put in it, each once.

    Returns
    -------
    Command[GroupId]
        ``created`` holds the id. Refuses with ``GroupNameTaken``, or ``RecordMissing`` for a transaction that is not there.
    """
    group = GroupRecord(Id.new(GroupRecord), name, color, note)
    ids = _unique(transaction_ids)
    return Command(f"New group {name} with {len(ids)} transaction(s)", grouping.create_group_with(group, ids), (group.id,))


def edit_group(group_id: GroupId, name: str, note: str) -> Command:
    """Change a group's name and note; its colour and members stay.

    Parameters
    ----------
    group_id : GroupId
        The group.
    name : str
        The new name; no other group may have it.
    note : str
        The new note.

    Returns
    -------
    Command
        Refuses with ``RecordGone`` or ``GroupNameTaken``.
    """
    def change(state: LedgerState) -> LedgerState:
        current = _found(state.groups, group_id, RecordKind.GROUP)
        return state.with_(replace(current, name=name, note=note))

    return Command(f"Edit group {name}", change)


def delete_group(state: LedgerState, group_id: GroupId) -> Command:
    """Delete a group. Its memberships and goals go with it; its transactions stay where they are.

    Parameters
    ----------
    state : LedgerState
        The ledger the caller is looking at (for the name).
    group_id : GroupId
        The group.

    Returns
    -------
    Command
        Refuses with ``RecordGone`` when built.
    """
    name = _found(state.groups, group_id, RecordKind.GROUP).name
    return Command(f"Delete group {name}", lambda state: state.without(group_id))


def add_to_group(state: LedgerState, group_id: GroupId, transaction_ids: Sequence[TransactionId]) -> Command:
    """Put transactions in a group; those already in it stay as they are.

    Parameters
    ----------
    state : LedgerState
        The ledger the caller is looking at (for the group's name).
    group_id : GroupId
        The group.
    transaction_ids : Sequence[TransactionId]
        The transactions.

    Returns
    -------
    Command
        Refuses with ``RecordGone`` when built, or ``RecordMissing`` for a transaction that is not there.
    """
    group = _found(state.groups, group_id, RecordKind.GROUP)
    ids = _unique(transaction_ids)
    return Command(f"Add {len(ids)} transaction(s) to {group.name}", grouping.add_to_group(group_id, ids))


def remove_from_group(state: LedgerState, group_id: GroupId, transaction_ids: Sequence[TransactionId]) -> Command:
    """Take transactions out of a group; the transactions and the group stay.

    Parameters
    ----------
    state : LedgerState
        The ledger the caller is looking at (for the group's name).
    group_id : GroupId
        The group.
    transaction_ids : Sequence[TransactionId]
        The transactions; one that is not in the group is ignored.

    Returns
    -------
    Command
        Refuses with ``RecordGone`` when built.
    """
    group = _found(state.groups, group_id, RecordKind.GROUP)
    ids = _unique(transaction_ids)
    return Command(f"Remove {len(ids)} transaction(s) from {group.name}", grouping.remove_from_group(group_id, ids))


# -- goals -------------------------------------------------------------------------------------------------------------


def set_category_goal(state: LedgerState, category_id: CategoryId, amount: Decimal, per: GoalUnit) -> Command:
    """Give a category its goal: a new one, or a new amount or unit for the one it has (it keeps its id).

    Parameters
    ----------
    state : LedgerState
        The ledger the caller is looking at (for the name, the kind of goal, and whether there is a goal already).
    category_id : CategoryId
        The category; an expense is capped, income and savings have a target, a transfer has none.
    amount : Decimal
        The size, positive.
    per : GoalUnit
        What the amount is per.

    Returns
    -------
    Command
        The label says "Set a limit of ..." for a first goal and "Change the limit of ..." for an edit. Refuses with
        ``RecordGone``, ``GoalNotAvailable`` (a transfer) or the ledger's ``GoalInvalid`` (an amount that is not positive)
        when built.
    """
    category = _found(state.categories, category_id, RecordKind.CATEGORY)
    view = CategoryView(state)
    kind = kind_of(view.type_of(category_id))
    if kind is None:
        raise Refused([GoalNotAvailable(" > ".join(view.path(category_id)))])
    noun = _GOAL_NOUN[kind]
    change = goal_changes.set_category_goal(category_id, amount, per)           # refuses a bad amount at once
    if goal_changes.goal_of(state, category_id) is None:
        label = f"Set a {noun} of {_money(amount)} {_UNIT_PHRASE[per]} on {category.name}"
    else:
        label = f"Change the {noun} of {category.name} to {_money(amount)} {_UNIT_PHRASE[per]}"
    return Command(label, change)


def set_group_goal(state: LedgerState, group_id: GroupId, amount: Decimal, per: Optional[GoalUnit] = None) -> Command:
    """Give a group a limit for a unit, or a total with no unit: a new one, or a new amount for the one it has.

    A group has one goal for each unit and one with no unit. Another unit is another goal, so the same call with a new
    unit adds a goal and never edits one. (No page sets a goal on a group yet.)

    Parameters
    ----------
    state : LedgerState
        The ledger the caller is looking at (for the name of the group and whether it has this goal already).
    group_id : GroupId
        The group.
    amount : Decimal
        The size, positive: what the group's expenses may cost in a unit, or in all.
    per : Optional[GoalUnit]
        What the amount is per; ``None`` for a total over the whole group, whenever its transactions are.

    Returns
    -------
    Command
        The label says "Set a limit of $500 a month on Condo" for a goal that is new and "Change the limit of Condo to
        $600 a month" for one that exists; a total reads "Set a total limit of $5,000 on Condo" and "Change the total
        limit of Condo to $6,000". Refuses with ``RecordGone`` (the group) or the ledger's ``GoalInvalid`` (an amount
        that is not positive) when built.
    """
    group = _found(state.groups, group_id, RecordKind.GROUP)
    change = goal_changes.set_group_goal(group_id, amount, per)                 # refuses a bad amount at once
    noun = _group_limit(per)
    howmuch = f"{_money(amount)}{_unit_after(per)}"
    if goal_changes.group_goal_of(state, group_id, per) is None:
        label = f"Set a {noun} of {howmuch} on {group.name}"
    else:
        label = f"Change the {noun} of {group.name} to {howmuch}"
    return Command(label, change)


def _unit_after(per: Optional[GoalUnit]) -> str:
    """The unit as it follows an amount in a label (``" a month"``), or nothing for a total."""
    return f" {_UNIT_PHRASE[per]}" if per is not None else ""


def _group_limit(per: Optional[GoalUnit]) -> str:
    """What a goal on a group is called in a label: a limit (the analysis caps what a group costs), and a total when it has no unit."""
    return _GROUP_NOUN if per is not None else _GROUP_NOUN_TOTAL


def remove_goal(state: LedgerState, goal_id: AnyGoalId) -> Command:
    """Delete a goal, of a category or of a group.

    Parameters
    ----------
    state : LedgerState
        The ledger the caller is looking at (for what the goal is on and its amount).
    goal_id : AnyGoalId
        The goal.

    Returns
    -------
    Command
        Refuses with ``RecordGone`` when built.
    """
    if goal_id.kind is CategoryGoalRecord:
        category_goal = _found(state.category_goals, goal_id, RecordKind.GOAL)
        category = _found(state.categories, category_goal.category_id, RecordKind.CATEGORY)
        kind = kind_of(CategoryView(state).type_of(category_goal.category_id))
        noun = _GOAL_NOUN[kind] if kind is not None else _GOAL_NOUN_PLAIN
        label = f"Remove the {noun} of {_money(category_goal.amount)}{_unit_after(category_goal.per)} on {category.name}"
    else:
        group_goal = _found(state.group_goals, cast(GroupGoalId, goal_id), RecordKind.GOAL)
        name = _found(state.groups, group_goal.group_id, RecordKind.GROUP).name
        label = (f"Remove the {_group_limit(group_goal.per)} of {_money(group_goal.amount)}{_unit_after(group_goal.per)}"
                 f" on {name}")
    return Command(label, goal_changes.remove_goal(goal_id))


# -- audit fixes -------------------------------------------------------------------------------------------------------


def remove_duplicate_lines(transaction_ids: Sequence[TransactionId], from_where: str) -> Command:
    """Delete the copies that an audit found in more than one account (the fix of ``find_duplicate_pairs``).

    Parameters
    ----------
    transaction_ids : Sequence[TransactionId]
        The copies to delete (``DuplicatePair.copies_to_remove``).
    from_where : str
        The account labels the copies are removed from, as the person reads them (``"Chequing (Ana)"``).

    Returns
    -------
    Command
        One commit.
    """
    ids = _unique(transaction_ids)
    return Command(f"Remove {len(ids)} duplicate line(s) from {from_where}", lambda state: state.without(*ids))


def remove_repeated_lines(transaction_ids: Sequence[TransactionId], from_where: str) -> Command:
    """Delete the surplus copies of a stretch that an audit found repeated (the fix of ``find_repeated_runs``).

    Parameters
    ----------
    transaction_ids : Sequence[TransactionId]
        The surplus copies (``RepeatedRun.surplus``).
    from_where : str
        The account label they are removed from.

    Returns
    -------
    Command
        One commit.
    """
    ids = _unique(transaction_ids)
    return Command(f"Remove {len(ids)} repeated line(s) from {from_where}", lambda state: state.without(*ids))


# -- plans computed elsewhere ------------------------------------------------------------------------------------------


def apply_import(resolution: Resolution[Any], file_name: Optional[str] = None) -> Command:
    """Apply an import plan under the person's verdict (``plan.verdict(...)``).

    Parameters
    ----------
    resolution : Resolution
        What ``Plan.verdict`` returned: the records, fixed when it was made, its label and its report.
    file_name : str, optional
        The file the rows were read from, as the person knows it (``"march.csv"``); the label is then ``"Import march.csv"``.
        ``None``: the label the plan gave (``"Import 12 transactions"``).

    Returns
    -------
    Command
        ``report`` is the import's report. Refuses with ``StalePlanError`` when the ledger is not the one the plan was made for.
    """
    label = f"Import {file_name}" if file_name is not None else resolution.label
    return Command(label, resolution, report=resolution.report)


def sync_categories(sync: CategorySync, updating: bool) -> Command:
    """Bring the existing categories up to date with a file (``plan_sync``): new categories, rules and descriptions.

    Parameters
    ----------
    sync : CategorySync
        The plan.
    updating : bool
        Whether the plan was made to update the categories that exist (``update_existing``): the label says ``"Update
        categories"``; otherwise the file only adds, and it says ``"Import categories"``.

    Returns
    -------
    Command
        Refuses with ``StalePlanError`` when the ledger is not the one the plan was made for.
    """
    return Command(_SYNC_LABELS[updating], sync)


def apply_categorization(run: CategorizationRun) -> Command:
    """Apply a categorization run (``categorize(state, ...)``), which the person has seen.

    Parameters
    ----------
    run : CategorizationRun
        The decided run.

    Returns
    -------
    Command
        Labelled ``"Auto-categorize"`` whatever label the run has. ``report`` is the run's report. Refuses with
        ``StalePlanError`` when the ledger is not the one the run was made for.
    """
    return Command(_AUTO_CATEGORIZE_LABEL, run, report=run.report)


__all__ = [
    "Command", "add_account", "add_category", "add_group", "add_person", "add_rule", "add_subcategory",
    "add_to_group", "add_transaction", "apply_categorization", "apply_import", "assign_account", "categorize",
    "clear_category", "create_group_with", "delete_account", "delete_category", "delete_group", "delete_person",
    "delete_transactions", "edit_account", "edit_group", "edit_transaction", "move_subcategory", "remove_duplicate_lines",
    "remove_from_group", "remove_goal", "remove_repeated_lines", "remove_rule", "rename_category", "rename_person",
    "set_category_goal", "set_group_goal", "sync_categories",
]
