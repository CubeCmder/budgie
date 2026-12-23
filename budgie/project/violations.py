"""Why a project file cannot be used: the typed violations of ``ProjectError``.

Each class says one really different thing and holds the facts its sentence needs. The container (``budgie.graph``)
words its own failures as text; the classes here that wrap such a sentence (``FileRefused``, ``ChangedOutside``,
``UnsupportedVersion``, ``NotAProjectFile``) keep it as the fact they carry and say what *kind* of failure it is, which
is what a caller can act on (offer ``save_as`` for a file changed outside, a converter for an old one).
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import ClassVar, Final

#: How many differences the sentence about another build's draft names before it only counts the rest.
DIFFERENCES_SHOWN: Final = 5


class ProjectCode(Enum):
    """Which violation of a project file it is. The values are stable names."""

    NOT_A_PROJECT_FILE = "not_a_project_file"
    OLD_FORMAT = "old_format"
    UNSUPPORTED_VERSION = "unsupported_version"
    DRAFT_FROM_ANOTHER_BUILD = "draft_from_another_build"
    CHANGED_OUTSIDE = "changed_outside"
    CANNOT_BE_READ = "cannot_be_read"
    FILE_REFUSED = "file_refused"
    INTERFACE_DATA_FAILED = "interface_data_failed"
    INTERFACE_TABLES_TOO_NEW = "interface_tables_too_new"
    WOULD_OVERWRITE_OPEN_PROJECT = "would_overwrite_open_project"


@dataclass(frozen=True, slots=True)
class NotAProjectFile:
    """The file is missing, is not a database, or is not a project of this application.

    Attributes
    ----------
    path : Path
        The file.
    reason : str
        The sentence that says which of these it is; empty for a database of another application.
    """

    path: Path
    reason: str = ""
    code: ClassVar[Enum] = ProjectCode.NOT_A_PROJECT_FILE

    def render(self) -> str:
        return self.reason or f"{self.path} is not a Budgie project file"


@dataclass(frozen=True, slots=True)
class OldFormat:
    """The file is a project of the format before the graph kernel. It is left as it is.

    Attributes
    ----------
    path : Path
        The file.
    """

    path: Path
    code: ClassVar[Enum] = ProjectCode.OLD_FORMAT

    def render(self) -> str:
        return (f"{self.path} is a project file in the old format (made before the graph kernel). It was not opened and is "
                f"left as it is; convert it to the new format with tools/convert_legacy_project.py")


@dataclass(frozen=True, slots=True)
class UnsupportedVersion:
    """The file was written by a newer program, or by an older one that must migrate it first.

    Attributes
    ----------
    reason : str
        The container's sentence.
    """

    reason: str
    code: ClassVar[Enum] = ProjectCode.UNSUPPORTED_VERSION

    def render(self) -> str:
        return self.reason


@dataclass(frozen=True, slots=True)
class DraftFromAnotherBuild:
    """The file claims this program's version but holds the shape of another build of the draft format.

    Attributes
    ----------
    path : Path
        The file.
    differences : tuple[str, ...]
        Where the two shapes differ (``"enums.goal_unit"``); empty when the file does not carry its manifest.
    """

    path: Path
    differences: tuple[str, ...]
    code: ClassVar[Enum] = ProjectCode.DRAFT_FROM_ANOTHER_BUILD

    def render(self) -> str:
        shown = ", ".join(self.differences[:DIFFERENCES_SHOWN])
        more = len(self.differences) - DIFFERENCES_SHOWN
        if more > 0:
            shown += f" and {more} more"
        return (f"{self.path} was written by another build of the draft file format, whose data has another shape "
                f"than this program's. Drafts are not kept compatible between builds, so it was not opened: convert "
                f"the original project again with tools/convert_legacy_project.py"
                + (f" (what differs: {shown})" if shown else ""))


@dataclass(frozen=True, slots=True)
class ChangedOutside:
    """The file was changed by something else since this program last read or wrote it; nothing was saved.

    Attributes
    ----------
    reason : str
        The container's sentence.
    """

    reason: str
    code: ClassVar[Enum] = ProjectCode.CHANGED_OUTSIDE

    def render(self) -> str:
        return self.reason


@dataclass(frozen=True, slots=True)
class CannotBeRead:
    """A page of the file cannot be read: the file is damaged.

    Attributes
    ----------
    path : Path
        The file.
    detail : str
        What the database said.
    """

    path: Path
    detail: str
    code: ClassVar[Enum] = ProjectCode.CANNOT_BE_READ

    def render(self) -> str:
        return f"{self.path} cannot be read: {self.detail}"


@dataclass(frozen=True, slots=True)
class FileRefused:
    """The container refused, for a reason that has no class of its own (data it refuses, a file that exists...).

    Attributes
    ----------
    reason : str
        The container's sentence.
    """

    reason: str
    code: ClassVar[Enum] = ProjectCode.FILE_REFUSED

    def render(self) -> str:
        return self.reason


@dataclass(frozen=True, slots=True)
class InterfaceDataFailed:
    """The interface's own tables in the file could not be used.

    Attributes
    ----------
    path : Path
        The file.
    detail : str
        What failed.
    """

    path: Path
    detail: str
    code: ClassVar[Enum] = ProjectCode.INTERFACE_DATA_FAILED

    def render(self) -> str:
        return f"could not use {self.path}: {self.detail}"


@dataclass(frozen=True, slots=True)
class InterfaceTablesTooNew:
    """The file holds tables of a newer version of the interface.

    Attributes
    ----------
    owner : str
        The owner of the tables.
    path : Path
        The file.
    stored : int
        The version in the file.
    supported : int
        The newest version this program reads.
    """

    owner: str
    path: Path
    stored: int
    supported: int
    code: ClassVar[Enum] = ProjectCode.INTERFACE_TABLES_TOO_NEW

    def render(self) -> str:
        return (f"the {self.owner!r} tables in {self.path} are version {self.stored}; this program reads up to "
                f"version {self.supported}")


@dataclass(frozen=True, slots=True)
class WouldOverwriteOpenProject:
    """A write was asked for the file of the project that is open (or another file that must never be written).

    Attributes
    ----------
    path : Path
        The file.
    """

    path: Path
    code: ClassVar[Enum] = ProjectCode.WOULD_OVERWRITE_OPEN_PROJECT

    def render(self) -> str:
        return f"{self.path} is the project that is open; export to another file"


__all__ = [
    "CannotBeRead", "ChangedOutside", "DraftFromAnotherBuild", "FileRefused", "InterfaceDataFailed",
    "InterfaceTablesTooNew", "NotAProjectFile", "OldFormat", "ProjectCode", "UnsupportedVersion",
    "WouldOverwriteOpenProject",
]
