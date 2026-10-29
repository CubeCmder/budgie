"""Saving a project automatically after every change of a session."""
from __future__ import annotations

from typing import Callable, Optional

from budgie.project.file import ProjectFile, SaveResult
from budgie.session.session import Session
from budgie.ledger.state import LedgerState


class AutoSave:
    """Saves a project after every commit, undo, redo and reset of a session.

    A failed save does not break the session: the change stays in memory, ``last_error`` holds the
    problem (and ``on_error`` is called), and the next change tries again.

    ``pause`` turns saving off while the session goes on (changes stay in memory and ``is_dirty`` says
    so); ``resume`` and ``save_now`` write everything made since the last save in one step, because a
    save writes the difference to the last saved state, however many changes lie between.

    Attributes
    ----------
    last_error : Exception or None
        The error of the latest save, ``None`` when it succeeded.
    last_result : SaveResult or None
        What the latest successful save wrote.
    """

    def __init__(
        self, session: Session, project: ProjectFile, on_error: Optional[Callable[[Exception], None]] = None
    ) -> None:
        self.project = project
        self.last_error: Optional[Exception] = None
        self.last_result: Optional[SaveResult] = None
        self._on_error = on_error
        self._session = session
        self._paused = False
        self._stop = session.subscribe(self._on_change)

    @property
    def paused(self) -> bool:
        """Whether saving after each change is turned off."""
        return self._paused

    @property
    def is_dirty(self) -> bool:
        """Whether the session holds changes that are not saved."""
        return self.project.is_dirty(self._session.state)

    def pause(self) -> None:
        """Stop saving after each change. Changes stay in memory until ``resume`` or ``save_now``."""
        self._paused = True

    def resume(self) -> bool:
        """Start saving after each change again, and save what was made while paused.

        Returns
        -------
        bool
            ``True`` when everything is saved; ``False`` when the save failed (see ``last_error``).
        """
        self._paused = False
        return self.save_now()

    def save_now(self) -> bool:
        """Save the current state at once, paused or not.

        Returns
        -------
        bool
            ``True`` when the state is saved (also when there was nothing to save); ``False`` when the
            save failed. The error is in ``last_error`` and ``on_error`` was called.
        """
        self._save(self._session.state)
        return self.last_error is None

    def _on_change(self, state: LedgerState) -> None:
        """Session listener: save the new state unless paused."""
        if not self._paused:
            self._save(state)

    def _save(self, state: LedgerState) -> None:
        """Save ``state``; keep the error instead of raising it into the session."""
        try:
            self.last_result = self.project.save(state)
            self.last_error = None
        except Exception as error:
            self.last_error = error
            if self._on_error is not None:
                self._on_error(error)

    def stop(self) -> None:
        """Stop saving. Changes made from now on stay unsaved (``project.is_dirty`` says so)."""
        self._stop()
