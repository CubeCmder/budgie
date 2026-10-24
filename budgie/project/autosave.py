"""Saving a project automatically after every change of a session."""
from __future__ import annotations

from typing import Callable, Optional

from budgie.project.file import ProjectFile, SaveResult
from budgie.session import Session
from budgie.state import LedgerState


class AutoSave:
    """Saves a project after every commit, undo, redo and reset of a session.

    A failed save does not break the session: the change stays in memory, ``last_error`` holds the
    problem (and ``on_error`` is called), and the next change tries again.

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
        self._stop = session.subscribe(self._saved)

    def _saved(self, state: LedgerState) -> None:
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
