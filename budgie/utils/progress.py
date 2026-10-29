"""Progress reporting and cancellation for long computations, without any dependency on a UI.

A long function takes an optional ``progress`` callback and calls it as it goes. The caller can stop the
work by raising ``Cancelled`` from that callback, so the function needs no separate cancel flag.
"""
from __future__ import annotations

from typing import Callable, Optional

#: ``progress(done, total)``: ``done`` of ``total`` units are finished. May raise ``Cancelled``.
ProgressCallback = Callable[[int, int], None]


class Cancelled(Exception):
    """Raised from a progress callback to stop the work in progress. Nothing is changed by a stopped run."""


def report(progress: Optional[ProgressCallback], done: int, total: int) -> None:
    """Call ``progress`` when there is one.

    Parameters
    ----------
    progress : ProgressCallback or None
        The callback, if any.
    done : int
        Units finished.
    total : int
        Units in all.

    Raises
    ------
    Cancelled
        If the callback asks to stop.
    """
    if progress is not None:
        progress(done, total)
