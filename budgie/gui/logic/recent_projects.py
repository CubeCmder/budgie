"""
budgie/gui/logic/recent_projects.py

What the welcome window says about each recent project, without any Qt: its name, its folder, whether the file is
still there and how long ago it was last saved.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional


@dataclass(frozen=True)
class RecentProject:
    """One line of the recent list.

    Attributes
    ----------
    path : Path
        The project file.
    name : str
        The file name without its suffix.
    folder : str
        The folder that holds the file.
    modified : datetime or None
        When the file was last written (local time); ``None`` when the file is gone.
    """

    path: Path
    name: str
    folder: str
    modified: Optional[datetime]

    @property
    def exists(self) -> bool:
        """Whether the file is still on the disk."""
        return self.modified is not None


def age_text(then: datetime, now: datetime) -> str:
    """Say how long ago something happened, in a few words.

    Parameters
    ----------
    then, now : datetime
        Both naive local times, or both aware.

    Returns
    -------
    str
        ``"just now"``, ``"5 minutes ago"``, ``"3 hours ago"``, ``"yesterday"`` or ``"4 days ago"``; the date
        (``YYYY-MM-DD``) from 30 days on. A time in the future reads as ``"just now"``.
    """
    delta = now - then
    if delta < timedelta(minutes=1):
        return "just now"
    if delta < timedelta(hours=1):
        minutes = int(delta.total_seconds() // 60)
        return f"{minutes} minute{'s' if minutes != 1 else ''} ago"
    if delta < timedelta(days=1):
        hours = int(delta.total_seconds() // 3600)
        return f"{hours} hour{'s' if hours != 1 else ''} ago"
    days = (now.date() - then.date()).days
    if days == 1:
        return "yesterday"
    if days < 30:
        return f"{days} days ago"
    return then.strftime("%Y-%m-%d")


def describe_recent(paths: Iterable[Path]) -> list[RecentProject]:
    """Look up the files of a recent list.

    Parameters
    ----------
    paths : Iterable[Path]
        Project files, most recent first.

    Returns
    -------
    list[RecentProject]
        One per path, in the same order; a file that cannot be read has ``modified=None``.
    """
    described = []
    for path in paths:
        try:
            modified: Optional[datetime] = datetime.fromtimestamp(path.stat().st_mtime)
        except OSError:
            modified = None
        described.append(RecentProject(path, path.stem, str(path.parent), modified))
    return described


def line_text(project: RecentProject, now: datetime) -> str:
    """The second line of a recent project: when it was saved and where it is.

    Returns
    -------
    str
        ``"Saved <age> · <folder>"``, or ``"File not found · <folder>"`` when the file is gone. The folder comes
        last because it is the part that gets cut when the line is too long.
    """
    if project.modified is None:
        return f"File not found · {project.folder}"
    return f"Saved {age_text(project.modified, now)} · {project.folder}"


def project_in_drop(urls: Iterable[str], suffix: str) -> Optional[Path]:
    """Pick the project file out of a drag and drop.

    Parameters
    ----------
    urls : Iterable[str]
        The local file paths of the dropped items.
    suffix : str
        The project suffix, with its dot (``".budgie"``).

    Returns
    -------
    Path or None
        The first dropped file with that suffix; ``None`` when there is none.
    """
    for url in urls:
        path = Path(url)
        if path.suffix.lower() == suffix.lower():
            return path
    return None


__all__ = ["RecentProject", "age_text", "describe_recent", "line_text", "project_in_drop"]
