"""What a viewmodel says that a person must see or answer, as data in the snapshot (``prompt``).

A **notice** says that something could not be done. A **question** asks before something is done, and the intent that raised it
changes nothing until ``answer`` is called. The view shows either as it likes (a box on the desktop, a dialog on the web)
and gives the answer back; the rule of *when* to ask, and the words, are the viewmodel's, so they are tested without a window.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Final

from budgie.app.workspace import ListenersFailed
from budgie.utils.errors import Refused

#: The title of the notice for a refusal (the person can act on it).
REFUSED_TITLE: Final = "Cannot apply change"
#: The title and the words of the notice for a fault of Budgie itself (the person cannot act on it).
FAULT_TITLE: Final = "Unexpected error"
FAULT_TEXT: Final = "Something went wrong in Budgie. Nothing was changed."
#: The same when the fault came after the change was made (a listener that failed): the change stands, and can be undone.
FAULT_AFTER_TEXT: Final = "Your change was made, but something went wrong in Budgie afterwards."


class ChoiceRole(Enum):
    """What a choice of a question means, so that a view can order, colour and default its buttons."""

    ACCEPT = "accept"
    REJECT = "reject"


@dataclass(frozen=True, slots=True)
class Choice:
    """One answer to a question.

    Attributes
    ----------
    text : str
        The words on its button.
    role : ChoiceRole
        What it means.
    """

    text: str
    role: ChoiceRole


@dataclass(frozen=True, slots=True)
class Notice:
    """Something that could not be done, or went wrong.

    Attributes
    ----------
    title : str
        A few words.
    text : str
        The sentence for the person.
    """

    title: str
    text: str


@dataclass(frozen=True, slots=True)
class Question:
    """A question that must be answered before an intent goes on.

    Attributes
    ----------
    title : str
        A few words.
    text : str
        The question.
    choices : tuple[Choice, ...]
        The answers, in the order to show them.
    default : int
        The index of the choice that is taken when the person closes the question without choosing: the safe one.
    """

    title: str
    text: str
    choices: tuple[Choice, ...]
    default: int


type Prompt = Notice | Question


def refusal_notice(refusal: Refused) -> Notice:
    """The notice for a refusal of the application: the sentences of its violations.

    Parameters
    ----------
    refusal : Refused
        What the application declined to do.

    Returns
    -------
    Notice
        ``REFUSED_TITLE`` and the text of the refusal.
    """
    return Notice(REFUSED_TITLE, str(refusal))


def fault_notice(error: Exception) -> Notice:
    """The notice for a fault of Budgie: anything raised that is not a refusal. The view's adapter shows it.

    Parameters
    ----------
    error : Exception
        What was raised. ``ListenersFailed`` is the one that comes after a change that was made: the workspace gathers
        whatever goes wrong once the change stands.

    Returns
    -------
    Notice
        ``FAULT_TITLE`` with the words that say whether the change stands.
    """
    return Notice(FAULT_TITLE, FAULT_AFTER_TEXT if isinstance(error, ListenersFailed) else FAULT_TEXT)


__all__ = ["Choice", "ChoiceRole", "FAULT_AFTER_TEXT", "FAULT_TEXT", "FAULT_TITLE", "Notice", "Prompt", "Question",
           "REFUSED_TITLE", "fault_notice", "refusal_notice"]
