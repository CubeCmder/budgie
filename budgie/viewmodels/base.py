"""``ViewModel``: the base of every viewmodel, and the whole of the pattern a page follows.

* **One immutable snapshot.** A viewmodel's ``state`` is a frozen dataclass of plain values (text, numbers, tuples, enums,
  ``Key``s). It is **built when it is read**, after something changed, and kept until the next change, so a view that is
  not on screen costs nothing: it is told *that* something changed and reads when it is shown.
* **Told that, not what.** ``subscribe(callback)`` calls ``callback()`` after each change and returns the function that ends
  the subscription. A viewmodel that follows the workspace listens to it only while somebody is subscribed to it, so a
  viewmodel nobody shows is not kept alive by the workspace.
* **Intents** are the methods a subclass adds. An edit goes through ``_attempt``, which turns a ``Refused`` of the
  application into a ``Notice`` in the snapshot and lets anything else through: that is a bug, and the view's adapter
  tells the person (``prompts.fault_notice``).
* **Prompts.** A notice or a question is data in the snapshot (``prompt``); ``answer`` and ``dismiss`` end it.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import ClassVar, Optional, Protocol

from budgie.app.events import Event, ProjectClosed, ProjectOpened, StateChanged
from budgie.app.workspace import Workspace
from budgie.ledger.state import LedgerState
from budgie.utils.errors import Refused
from budgie.viewmodels.prompts import Prompt, Question, refusal_notice


def _nothing() -> None:
    """Does nothing: the end of a subscription that was never begun."""


def _no_answer(choice: int) -> None:
    """What a question with nothing waiting does with a choice."""


class Prompted(Protocol):
    """What every snapshot has: the prompt that waits for the person, if any."""

    @property
    def prompt(self) -> Optional[Prompt]:
        """The notice or question that is waiting, or ``None``."""
        ...


class ViewModel[S: Prompted](ABC):
    """The base of a viewmodel.

    Parameters
    ----------
    workspace : Workspace
        The open project that it reads and edits (never the desktop's manager).

    Attributes
    ----------
    WATCHES : tuple[type, ...]
        The events of the workspace that change this viewmodel's snapshot; it follows the workspace only when it has some.
        A page lists ``ProjectOpened``, ``ProjectClosed`` and ``StateChanged``; a dialog's viewmodel lists none, because
        what it shows is its own.
    """

    WATCHES: ClassVar[tuple[type, ...]] = ()

    def __init__(self, workspace: Workspace) -> None:
        self._workspace = workspace
        self._snapshot: Optional[S] = None
        self._built_from: Optional[LedgerState] = None      # the version of the ledger the snapshot was built from
        self._callbacks: list[Callable[[], None]] = []
        self._unwatch: Callable[[], None] = _nothing
        self._prompt: Optional[Prompt] = None
        self._answer: Callable[[int], None] = _no_answer     # what the pending question does with the choice

    @property
    def state(self) -> S:
        """The snapshot: built now when something changed since it was last read.

        A ledger never changes in place, so a snapshot built from another version of it is out of date by definition. That
        keeps the answer right also while nobody is subscribed (the workspace is not listened to then).
        """
        ledger = self._workspace.state
        if self._snapshot is None or self._built_from is not ledger:
            self._snapshot, self._built_from = self._build(), ledger
        return self._snapshot

    @abstractmethod
    def _build(self) -> S:
        """Make the snapshot from what the viewmodel holds and the workspace's state. Pure: it changes nothing."""

    def subscribe(self, callback: Callable[[], None]) -> Callable[[], None]:
        """Be told after every change of the snapshot.

        Parameters
        ----------
        callback : Callable[[], None]
            Called with no argument; read ``state`` to see what is new.

        Returns
        -------
        Callable[[], None]
            Call it to end the subscription (calling it twice is harmless).
        """
        self._callbacks.append(callback)
        if len(self._callbacks) == 1 and self.WATCHES:
            self._unwatch = self._workspace.subscribe(self._on_event)

        def unsubscribe() -> None:
            if callback in self._callbacks:
                self._callbacks.remove(callback)
                if not self._callbacks:
                    self._unwatch()
                    self._unwatch = _nothing

        return unsubscribe

    def _on_event(self, event: Event) -> None:
        """An event of the workspace: the snapshot is out of date when it is one that this viewmodel watches."""
        if isinstance(event, self.WATCHES):
            self._touch()

    def _touch(self) -> None:
        """Something changed: forget the snapshot and tell the subscribers (they read it when they need it)."""
        self._snapshot = None
        for callback in tuple(self._callbacks):
            callback()

    # -- editing and prompts ---------------------------------------------------------------------------------------

    def _attempt(self, action: Callable[[], object]) -> bool:
        """Run an edit. A refusal of the application becomes a ``Notice`` and ``False``; any other error goes through.

        Parameters
        ----------
        action : Callable[[], object]
            Builds and runs a command (a refusal can come from either).

        Returns
        -------
        bool
            ``True`` when the edit was made.
        """
        try:
            action()
        except Refused as refusal:
            self._say(refusal_notice(refusal))
            return False
        return True

    def _say(self, prompt: Prompt, on_answer: Callable[[int], None] = _no_answer) -> None:
        """Put a prompt in the snapshot (a question says what to do with the choice)."""
        self._prompt = prompt
        self._answer = on_answer
        self._touch()

    def dismiss(self) -> None:
        """The person has seen the notice (or closed the question): take the prompt out of the snapshot."""
        if self._prompt is not None:
            self._prompt = None
            self._answer = _no_answer
            self._touch()

    def answer(self, choice: int) -> None:
        """Give the answer to the pending question; nothing is done for a question that is not there.

        Parameters
        ----------
        choice : int
            The index in ``Question.choices``; an index out of range is a bug of the view.
        """
        prompt, on_answer = self._prompt, self._answer
        if not isinstance(prompt, Question):
            return
        if not 0 <= choice < len(prompt.choices):
            raise IndexError(f"the question has {len(prompt.choices)} choices, not {choice}")
        self._prompt = None
        self._answer = _no_answer
        self._touch()
        on_answer(choice)                       # may raise another prompt (a refusal): it comes after this one is gone


#: The events that every page of the ledger watches: a project opened or closed, and the ledger changed.
LEDGER_EVENTS: tuple[type, ...] = (ProjectOpened, ProjectClosed, StateChanged)

__all__ = ["LEDGER_EVENTS", "Prompted", "ViewModel"]
