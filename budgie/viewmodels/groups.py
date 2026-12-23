"""The Groups page and the two dialogs it opens: the pattern that every other page copies.

* ``GroupsViewModel``: the groups on the left and the chosen one on the right. Its intents choose, edit, delete, take
  transactions out, and make the other two (``new_form``, ``edit_form``, ``add_transactions``).
* ``GroupForm``: the name and note of a group, to make one (alone, or with the transactions picked on the Transactions
  page) or to edit one.
* ``TransactionPicker``: the search and the check boxes of the transactions to put in a group.

A snapshot holds text, numbers, tuples and ``Key``s, and nothing of the domain. Every edit is a command of
``budgie.app.commands``, so its label in the undo history is the command's.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Final, Optional

from budgie.analysis.entries import Entry, build_entries
from budgie.analysis.groups import GroupSummary, group_lines, summarize
from budgie.app import commands
from budgie.app.events import Event
from budgie.app.workspace import Workspace
from budgie.ledger.grouping import members_of
from budgie.ledger.ids import GroupId, TransactionId
from budgie.ledger.state import LedgerState
from budgie.viewmodels.base import LEDGER_EVENTS, ViewModel
from budgie.viewmodels.keys import Key, group_id_of, key_of, transaction_id_of
from budgie.viewmodels.money import fmt_cents, fmt_money
from budgie.viewmodels.presentation import pill_text
from budgie.viewmodels.prompts import Choice, ChoiceRole, Notice, Prompt, Question
from budgie.viewmodels.text import plural

#: What the page says when no project is open.
NO_PROJECT: Final = "No project open"
#: What the detail column says when the project has no group.
WHAT_A_GROUP_IS: Final = "Groups collect the transactions you want to see together, such as the costs of a condo."
#: The title of the notice for a name that is empty.
INVALID_NAME_TITLE: Final = "Invalid name"
INVALID_NAME_TEXT: Final = "Name cannot be empty."
#: The question that asks before a group is deleted.
DELETE_TITLE: Final = "Delete group"
YES: Final = Choice("Yes", ChoiceRole.ACCEPT)
NO: Final = Choice("No", ChoiceRole.REJECT)
DELETE_CHOICES: Final = (YES, NO)
#: The most rows the picker draws at once; a search narrows it. Keeps a project of tens of thousands responsive.
SHOWN_LIMIT: Final = 500


@dataclass(frozen=True, slots=True)
class TransactionRow:
    """One transaction in a table, as text, with its amount as a number for the view to colour by its sign.

    Attributes
    ----------
    key : Key
        The transaction.
    date : str
        ``"2026-01-03"``.
    description : str
        As the bank wrote it.
    account : str
        The account's label (with its owner when another account has the same name).
    category : str
        ``"Food › Coffee"`` or ``"Uncategorized"``.
    amount_text : str
        Sign, dollars and cents (``"-$2.50"``).
    amount : float
        The signed amount (money out is negative).
    """

    key: Key
    date: str
    description: str
    account: str
    category: str
    amount_text: str
    amount: float


def transaction_row(entry: Entry) -> TransactionRow:
    """The row of a transaction.

    Parameters
    ----------
    entry : Entry
        The transaction with its account and category.

    Returns
    -------
    TransactionRow
        Plain text and numbers.
    """
    return TransactionRow(key_of(entry.id), entry.txn.date.strftime("%Y-%m-%d"), entry.txn.description,
                          entry.account_label, pill_text(entry), fmt_cents(entry.txn.amount), float(entry.txn.amount))


# -- the page ----------------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class GroupItem:
    """One group in the list on the left.

    Attributes
    ----------
    key : Key
        The group.
    name : str
        Its name.
    color : str or None
        The colour of its dot as it was given when the group was made, or ``None`` for the view's default.
    count_text : str
        ``"5 transactions"``.
    total_text : str
        The signed total (``"+$440"``), empty for a group with no transaction.
    """

    key: Key
    name: str
    color: Optional[str]
    count_text: str
    total_text: str


@dataclass(frozen=True, slots=True)
class GroupDetail:
    """The chosen group.

    Attributes
    ----------
    key, name, color
        As in ``GroupItem``.
    note : str
        Free text, empty when there is none.
    facts : str
        One line: how many transactions, from when to when, and the total.
    count : int
        Transactions in the group.
    rows : tuple[TransactionRow, ...]
        Them, newest first.
    """

    key: Key
    name: str
    color: Optional[str]
    note: str
    facts: str
    count: int
    rows: tuple[TransactionRow, ...]


@dataclass(frozen=True, slots=True)
class GroupsState:
    """Everything the Groups page shows.

    Attributes
    ----------
    is_open : bool
        Whether a project is open.
    subtitle : str
        Under the title: how many groups, or that no project is open.
    groups : tuple[GroupItem, ...]
        The list, by name.
    selected : Key or None
        The chosen group (the first when the person has not chosen one that still exists).
    detail : GroupDetail or None
        The chosen group; ``None`` when there is none.
    empty_text : str
        What the detail column says when ``detail`` is ``None``.
    prompt : Notice or Question or None
        What waits for the person.
    """

    is_open: bool
    subtitle: str
    groups: tuple[GroupItem, ...]
    selected: Optional[Key]
    detail: Optional[GroupDetail]
    empty_text: str
    prompt: Optional[Prompt] = None


class GroupsViewModel(ViewModel[GroupsState]):
    """The Groups page: the groups, the chosen one and what can be done with it.

    Parameters
    ----------
    workspace : Workspace
        The open project.
    colors : Sequence[str]
        The colours that new groups take in turn, as the view's palette gave them (the dot of a group is a colour that its
        data holds; the viewmodel does not know a palette).
    analyze : Callable[[Key], None]
        What to do to show a group alone on the Overview: going to another page is the composition root's to do.
    """

    WATCHES = LEDGER_EVENTS

    def __init__(self, workspace: Workspace, colors: Sequence[str], analyze: Callable[[Key], None]) -> None:
        super().__init__(workspace)
        self._colors = tuple(colors)
        self._analyze = analyze
        self._selected: Optional[GroupId] = None        # what the person chose last; it may not exist any more
        self._before: Optional[GroupId] = None          # what was on the screen before the last change

    def _chosen(self, ledger: LedgerState) -> Optional[GroupId]:
        """The group to show: the person's choice, else the one that was on the screen, else the first by name.

        ``None`` with no group. Reading it changes nothing, so a choice whose delete is undone is there again.
        """
        for each in (self._selected, self._before):
            if each is not None and each in ledger.groups:
                return each
        first = min(ledger.groups.values(), key=lambda group: (group.name.lower(), group.id.int), default=None)
        return first.id if first is not None else None

    def _on_event(self, event: Event) -> None:
        """The ledger changed: what is on the screen stays there (a new group that sorts first does not take its place)."""
        if self._snapshot is not None and self._snapshot.selected is not None:
            self._before = group_id_of(self._snapshot.selected)
        super()._on_event(event)

    def _build(self) -> GroupsState:
        ledger = self._workspace.state
        if ledger is None:
            return GroupsState(False, NO_PROJECT, (), None, None, NO_PROJECT, self._prompt)
        entries = build_entries(ledger)
        lines = group_lines(ledger.groups.values(), entries)
        items = tuple(GroupItem(key_of(line.group.id), line.group.name, line.group.color, plural(line.count, "transaction"),
                                fmt_money(line.total, signed=True) if line.count else "") for line in lines)
        chosen = self._chosen(ledger)
        group = ledger.groups[chosen] if chosen is not None else None
        detail = _detail(summarize(group, entries)) if group is not None else None
        return GroupsState(True, plural(len(lines), "group"), items, key_of(group.id) if group is not None else None,
                           detail, WHAT_A_GROUP_IS, self._prompt)

    def select(self, key: Key) -> None:
        """Choose a group. A key that names no group (it was deleted) is ignored.

        Parameters
        ----------
        key : Key
            A group of ``state.groups``.
        """
        current, ledger, chosen = self.state.selected, self._workspace.state, group_id_of(key)
        if ledger is not None and chosen in ledger.groups and key_of(chosen) != current:
            self._selected, self._before = chosen, None
            self._touch()

    def analyze(self) -> None:
        """Ask for the Overview of the chosen group alone."""
        selected = self.state.selected
        if selected is not None:
            self._analyze(selected)

    def new_form(self) -> Optional[GroupForm]:
        """The form for a new group, which will be the chosen one once it is made.

        Returns
        -------
        GroupForm or None
            ``None`` when no project is open.
        """
        if not self._workspace.is_open:
            return None
        return GroupForm(self._workspace, self._colors, will_create=self._expect)

    def edit_form(self) -> Optional[GroupForm]:
        """The form for the name and note of the chosen group.

        Returns
        -------
        GroupForm or None
            ``None`` when there is no chosen group.
        """
        selected = self.state.selected
        return GroupForm(self._workspace, self._colors, group=selected) if selected is not None else None

    def delete_group(self) -> None:
        """Ask before deleting the chosen group; ``answer`` with the choice ``YES`` deletes it. Nothing happens with none chosen."""
        detail = self.state.detail
        if detail is None:
            return
        group = group_id_of(detail.key)
        text = (f"Delete “{detail.name}”?\n\nIts {plural(detail.count, 'transaction')} stay where they are; "
                "only the group is removed.")
        question = Question(DELETE_TITLE, text, DELETE_CHOICES, default=DELETE_CHOICES.index(NO))
        self._say(question, lambda choice: self._delete(group, question.choices[choice]))

    def _delete(self, group: GroupId, answer: Choice) -> None:
        """The answer to the delete question: only a yes deletes."""
        if answer.role is ChoiceRole.ACCEPT:
            self._attempt(lambda: self._workspace.run(commands.delete_group(self._ledger(), group)))

    def remove(self, transactions: Sequence[Key]) -> None:
        """Take transactions out of the chosen group (they and the group stay).

        Parameters
        ----------
        transactions : Sequence[Key]
            Rows of the chosen group's detail.
        """
        selected = self.state.selected
        if selected is None or not transactions:
            return
        group, ids = group_id_of(selected), [transaction_id_of(key) for key in transactions]
        self._attempt(lambda: self._workspace.run(commands.remove_from_group(self._ledger(), group, ids)))

    def add_transactions(self) -> Optional[TransactionPicker]:
        """The picker for the transactions that are not yet in the chosen group.

        Returns
        -------
        TransactionPicker or None
            ``None`` when there is no chosen group.
        """
        ledger, selected = self._workspace.state, self.state.selected
        if ledger is None or selected is None:
            return None
        group = group_id_of(selected)
        members = members_of(ledger, group)
        return TransactionPicker(self._workspace, group, [e for e in build_entries(ledger) if e.id not in members])

    def _expect(self, key: Key) -> None:
        """A form is about to make this group: choose it once it exists. If it is refused, the present choice stays."""
        ledger = self._workspace.state
        self._before = self._chosen(ledger) if ledger is not None else None
        self._selected = group_id_of(key)

    def _ledger(self) -> LedgerState:
        """The state to read now (a command that names a record reads its name from it)."""
        ledger = self._workspace.state
        assert ledger is not None, "an intent that edits runs only with a project open"
        return ledger


def _detail(summary: GroupSummary) -> GroupDetail:
    """What the page shows of the chosen group."""
    group = summary.group
    span = ""
    if summary.first is not None and summary.last is not None:
        span = f" · {summary.first:%b %d, %Y}" + (f" – {summary.last:%b %d, %Y}" if summary.last != summary.first else "")
    facts = f"{plural(summary.count, 'transaction')}{span} · total {fmt_money(summary.total, signed=True)}"
    return GroupDetail(key_of(group.id), group.name, group.color, group.note, facts, summary.count,
                       tuple(transaction_row(entry) for entry in summary.entries))


# -- the form ----------------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class GroupFormState:
    """What the group form shows.

    Attributes
    ----------
    is_new : bool
        Whether it makes a group (otherwise it edits one).
    name, note : str
        What is in the boxes: what the group has, then what the person typed (also after a refusal, so it is not lost).
    prompt : Notice or Question or None
        What waits for the person.
    """

    is_new: bool
    name: str
    note: str
    prompt: Optional[Prompt] = None


def _ignore(key: Key) -> None:
    """Does nothing with the key of a group about to be made."""


class GroupForm(ViewModel[GroupFormState]):
    """Name and note of a group: make one, make one with transactions in it, or edit one.

    Parameters
    ----------
    workspace : Workspace
        The open project.
    colors : Sequence[str]
        The colours that new groups take in turn; the form takes the next one.
    group : Key, optional
        The group to edit; a blank form for a new one when omitted.
    transactions : Sequence[Key]
        For a new group: the transactions to put in it, made in the same step (one undo removes both).
    will_create : Callable[[Key], None]
        Told the key of the group just before it is made, so that the screen that lists the groups can choose it.
    """

    def __init__(self, workspace: Workspace, colors: Sequence[str], group: Optional[Key] = None,
                 transactions: Sequence[Key] = (), will_create: Callable[[Key], None] = _ignore) -> None:
        super().__init__(workspace)
        self._colors = tuple(colors)
        self._group = group_id_of(group) if group is not None else None
        self._transactions = tuple(transaction_id_of(key) for key in transactions)
        self._will_create = will_create
        ledger = workspace.state
        held = ledger.groups.get(self._group) if ledger is not None and self._group is not None else None
        self._name, self._note = (held.name, held.note) if held is not None else ("", "")

    def _build(self) -> GroupFormState:
        return GroupFormState(self._group is None, self._name, self._note, self._prompt)

    def submit(self, name: str, note: str) -> bool:
        """Make or change the group with what was typed.

        Parameters
        ----------
        name : str
            The name (the spaces around it do not count); it must not be empty or another group's.
        note : str
            The note.

        Returns
        -------
        bool
            ``True`` when it was done. ``False`` when it was refused: a notice is in the snapshot, and the form keeps what
            was typed.
        """
        self._name, self._note = name, note
        name, note = name.strip(), note.strip()
        if not name:
            self._say(Notice(INVALID_NAME_TITLE, INVALID_NAME_TEXT))
            return False
        ledger, group = self._workspace.state, self._group
        if group is not None:
            return self._attempt(lambda: self._workspace.run(commands.edit_group(group, name, note)))
        color = self._colors[(len(ledger.groups) if ledger is not None else 0) % len(self._colors)] if self._colors else None
        command = (commands.create_group_with(name, color, note, self._transactions) if self._transactions
                   else commands.add_group(name, color, note))
        self._will_create(key_of(command.created[0]))
        return self._attempt(lambda: self._workspace.run(command))


# -- the picker --------------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PickerState:
    """What the transaction picker shows.

    Attributes
    ----------
    group_name : str
        The group the transactions go to.
    search : str
        The text being searched for.
    rows : tuple[TransactionRow, ...]
        The rows that match the search, newest first, at most ``SHOWN_LIMIT``.
    checked : frozenset[Key]
        Every transaction that is checked, also those a later search hides.
    summary : str
        How many are checked, and how many of the matches are shown when there are more than the limit.
    """

    group_name: str
    search: str
    rows: tuple[TransactionRow, ...]
    checked: frozenset[Key]
    summary: str
    prompt: Optional[Prompt] = None


def matching_rows(rows: Sequence[Entry], text: str, limit: int = SHOWN_LIMIT) -> tuple[list[Entry], int]:
    """The rows whose description or merchant contains ``text``, newest first.

    Parameters
    ----------
    rows : Sequence[Entry]
        The candidates.
    text : str
        What to look for (ignoring case); empty matches everything.
    limit : int
        Most rows to return.

    Returns
    -------
    tuple[list[Entry], int]
        At most ``limit`` rows, and how many matched in all.
    """
    needle = text.strip().lower()
    found = [r for r in rows if not needle or needle in f"{r.txn.description} {r.txn.merchant}".lower()]
    found.sort(key=lambda r: (r.txn.date, str(r.txn.id)), reverse=True)
    return found[:limit], len(found)


class TransactionPicker(ViewModel[PickerState]):
    """Pick transactions to put in a group.

    Parameters
    ----------
    workspace : Workspace
        The open project.
    group : GroupId
        The group they go to.
    candidates : Sequence[Entry]
        The transactions that are not in the group yet.
    """

    def __init__(self, workspace: Workspace, group: GroupId, candidates: Sequence[Entry]) -> None:
        super().__init__(workspace)
        self._group = group
        self._candidates = tuple(candidates)
        self._ids = frozenset(entry.id for entry in self._candidates)
        ledger = workspace.state
        held = ledger.groups.get(group) if ledger is not None else None
        self._group_name = held.name if held is not None else ""
        self._search = ""
        self._checked: set[TransactionId] = set()
        self._shown: list[Entry] = []
        self._total = 0
        self._find()

    def _find(self) -> None:
        """Pick the rows that match the search."""
        self._shown, self._total = matching_rows(self._candidates, self._search)

    def _build(self) -> PickerState:
        more = (f" (the newest {len(self._shown)} of {self._total:,} are shown; search to narrow)"
                if self._total > len(self._shown) else "")
        summary = f"{plural(len(self._checked), 'transaction')} checked{more}"
        return PickerState(self._group_name, self._search, tuple(transaction_row(entry) for entry in self._shown),
                           frozenset(key_of(each) for each in self._checked), summary, self._prompt)

    def search(self, text: str) -> None:
        """Show the transactions whose description or merchant contains the text. What was checked stays checked."""
        self._search = text
        self._find()
        self._touch()

    def check(self, key: Key, checked: bool) -> None:
        """Check or uncheck a transaction. A key that is not among the candidates is ignored."""
        transaction = transaction_id_of(key)
        if transaction not in self._ids:
            return
        (self._checked.add if checked else self._checked.discard)(transaction)
        self._touch()

    def check_shown(self, checked: bool) -> None:
        """Check or uncheck every transaction that is shown."""
        for entry in self._shown:
            (self._checked.add if checked else self._checked.discard)(entry.id)
        self._touch()

    def submit(self) -> bool:
        """Put the checked transactions in the group (one undo step).

        Returns
        -------
        bool
            ``True`` when it was done; ``False`` when nothing is checked or the application refused (a notice is in the snapshot).
        """
        ids = [entry.id for entry in self._candidates if entry.id in self._checked]
        if not ids or self._workspace.state is None:
            return False
        ledger = self._workspace.state
        return self._attempt(lambda: self._workspace.run(commands.add_to_group(ledger, self._group, ids)))


__all__ = ["DELETE_CHOICES", "DELETE_TITLE", "GroupDetail", "GroupForm", "GroupFormState", "GroupItem", "GroupsState", "GroupsViewModel",
           "INVALID_NAME_TEXT", "INVALID_NAME_TITLE", "NO", "NO_PROJECT", "PickerState", "SHOWN_LIMIT", "TransactionPicker",
           "TransactionRow", "WHAT_A_GROUP_IS", "YES", "matching_rows", "transaction_row"]
