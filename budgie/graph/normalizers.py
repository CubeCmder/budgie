"""Normalizers: the closed, named, versioned functions that may appear in a ``unique=`` key (design 3.5).

A key such as "the name of an account, ignoring case, for one owner" must be recorded in the manifest, and
a manifest cannot hold a lambda. So a key names a normalizer with a member of ``Normalize``, and this registry
holds its versions. Changing what a normalizer does means adding a new version next to the old one; a migration
may call either, because it is kernel code, not schema code.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType
from typing import Final


class Normalize(Enum):
    """The normalizers a ``unique=`` key may name. The value is the stable name that a manifest records.

    Attributes
    ----------
    CASEFOLD_STRIP
        Names are the same whatever their case and the spaces around them.
    """

    CASEFOLD_STRIP = "casefold_strip"


@dataclass(frozen=True, slots=True)
class Normalizer:
    """One version of one normalizer.

    Attributes
    ----------
    name : Normalize
        Which normalizer this is a version of.
    version : int
        The version, from 1.
    apply : Callable[[str], str]
        The pure function on text.
    """

    name: Normalize
    version: int
    apply: Callable[[str], str]

    @property
    def key(self) -> str:
        """The identifier a manifest records, such as ``"casefold_strip.v1"``."""
        return f"{self.name.value}.v{self.version}"


def _casefold_strip_v1(text: str) -> str:
    """Strip the surrounding spaces, then casefold (so "STRASSE" and "straße" meet)."""
    return text.strip().casefold()


_ALL = (Normalizer(Normalize.CASEFOLD_STRIP, 1, _casefold_strip_v1),)

#: Every normalizer by ``key``. Read-only: the set is closed.
NORMALIZERS: Final[Mapping[str, Normalizer]] = MappingProxyType({n.key: n for n in _ALL})


def get_normalizer(name: Normalize) -> Normalizer:
    """The newest version of a normalizer.

    Parameters
    ----------
    name : Normalize
        Which one. An exact version is found by its key in ``NORMALIZERS``.

    Returns
    -------
    Normalizer
        The registered normalizer with the highest version (every member has at least one).
    """
    return max((n for n in NORMALIZERS.values() if n.name is name), key=lambda n: n.version)


@dataclass(frozen=True, slots=True)
class Norm:
    """A field passed through a named normalizer, as one part of a ``unique=`` key.

    Attributes
    ----------
    field : str
        The name of a ``str`` field.
    normalizer : Normalize
        The normalizer; its newest version is the one used.
    """

    field: str
    normalizer: Normalize


def norm(field: str, normalizer: Normalize) -> Norm:
    """Name a field and the normalizer its value passes through in a ``unique=`` key.

    Parameters
    ----------
    field : str
        The name of a ``str`` field of the class, checked when the class is described. It is text because a class
        header is read before the fields of the class exist.
    normalizer : Normalize
        A member of the closed set. A function or a bare string is refused, so that a manifest can describe the
        key and a misspelt name cannot exist.

    Returns
    -------
    Norm
        The key part.

    Raises
    ------
    TypeError
        When either argument is of another type.
    """
    if not isinstance(field, str) or not isinstance(normalizer, Normalize):
        raise TypeError("norm(field, normalizer) takes the name of a field and a member of Normalize")
    return Norm(field, normalizer)
