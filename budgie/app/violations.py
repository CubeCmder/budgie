"""What the application layer declines to do, as typed violations (design 3.13).

The kernel and the ledger refuse what breaks the ledger's own rules (``budgie.ledger.violations``). The rules that
used to live in the pages, and the failures of the workspace itself (no project is open, a file cannot be written),
are refused here. Every class follows the one protocol: it holds the facts its sentence needs, ``render()`` reads only
those, and ``code`` is a member of ``AppCode``, so a form, a test or a web client never parses a sentence.
Raise them inside a ``budgie.utils.errors.Refused``.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import ClassVar
from uuid import UUID

from budgie.ledger.violations import said


class AppCode(Enum):
    """Which violation of the application layer it is. The values are stable names."""

    NO_PROJECT_OPEN = "no_project_open"
    FILE_UNUSABLE = "file_unusable"
    PERSON_NAME_TAKEN = "person_name_taken"
    GROUP_NAME_TAKEN = "group_name_taken"
    RECORD_GONE = "record_gone"
    PERSON_OWNS_ACCOUNTS = "person_owns_accounts"
    GOAL_NOT_AVAILABLE = "goal_not_available"


class RecordKind(Enum):
    """The kinds of record a person can name; the value is the noun of a sentence."""

    PERSON = "person"
    ACCOUNT = "account"
    TRANSACTION = "transaction"
    CATEGORY = "category"
    CATEGORIZATION = "categorization"
    RULE = "rule"
    GROUP = "group"
    MEMBERSHIP = "membership"
    GOAL = "goal"


@dataclass(frozen=True, slots=True)
class NoProjectOpen:
    """An operation that needs an open project was asked for while none is open."""

    code: ClassVar[Enum] = AppCode.NO_PROJECT_OPEN

    def render(self) -> str:
        return "No project is open"


@dataclass(frozen=True, slots=True)
class FileUnusable:
    """The operating system refused to read or write a project file.

    Attributes
    ----------
    path : Path
        The file.
    reason : str
        What the system said.
    """

    path: Path
    reason: str
    code: ClassVar[Enum] = AppCode.FILE_UNUSABLE

    def render(self) -> str:
        return f"{self.path} cannot be used: {self.reason}"


@dataclass(frozen=True, slots=True)
class PersonNameTaken:
    """Another person already has the name (without regard to case and the spaces around it).

    Attributes
    ----------
    held : str
        The name that is held.
    asked : str
        The name that was asked for.
    """

    held: str
    asked: str
    code: ClassVar[Enum] = AppCode.PERSON_NAME_TAKEN

    def render(self) -> str:
        return f"There is already a person called {said(self.held, self.asked)}"


@dataclass(frozen=True, slots=True)
class GroupNameTaken:
    """Another group already has the name (without regard to case and the spaces around it).

    Attributes
    ----------
    held : str
        The name that is held.
    asked : str
        The name that was asked for.
    """

    held: str
    asked: str
    code: ClassVar[Enum] = AppCode.GROUP_NAME_TAKEN

    def render(self) -> str:
        return f"There is already a group called {said(self.held, self.asked)}"


@dataclass(frozen=True, slots=True)
class RecordGone:
    """An edit names a record that is not in the ledger (it was deleted since the caller looked).

    Attributes
    ----------
    what : RecordKind
        The kind of record.
    id : UUID
        Its id.
    """

    what: RecordKind
    id: UUID
    code: ClassVar[Enum] = AppCode.RECORD_GONE

    def render(self) -> str:
        return f"This {self.what.value} no longer exists"


@dataclass(frozen=True, slots=True)
class PersonOwnsAccounts:
    """A person who still owns accounts cannot be deleted: the accounts, and their transactions, would go too.

    Attributes
    ----------
    name : str
        The person.
    accounts : int
        How many accounts they own.
    """

    name: str
    accounts: int
    code: ClassVar[Enum] = AppCode.PERSON_OWNS_ACCOUNTS

    def render(self) -> str:
        noun = "account" if self.accounts == 1 else "accounts"
        return f"{self.name!r} still owns {self.accounts} {noun}; reassign or delete them first"


@dataclass(frozen=True, slots=True)
class GoalNotAvailable:
    """A category of this kind takes no goal (an expense is capped, income and savings have targets, a transfer has none).

    Attributes
    ----------
    path : str
        The category, as its path (``"Transfer > Card payment"``).
    """

    path: str
    code: ClassVar[Enum] = AppCode.GOAL_NOT_AVAILABLE

    def render(self) -> str:
        return f"{self.path!r} takes no goal: only expense, income and savings categories do"


#: Every violation of this module, for a test that proves each one follows the protocol.
ALL: tuple[type, ...] = (NoProjectOpen, FileUnusable, PersonNameTaken, GroupNameTaken, RecordGone, PersonOwnsAccounts,
                         GoalNotAvailable)

__all__ = ["ALL", "AppCode", "FileUnusable", "GoalNotAvailable", "GroupNameTaken", "NoProjectOpen",
           "PersonNameTaken", "PersonOwnsAccounts", "RecordGone", "RecordKind"]
