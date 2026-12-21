"""Normalizers: the closed, named, versioned functions that may appear in a ``unique=`` key (design 3.5).

A key such as "the name of an account, ignoring case, for one owner" must be recorded in the manifest, and
a manifest cannot hold a lambda. So a key names a normalizer from this registry. Changing what a
normalizer does means adding a new version next to the old one; a migration may call either, because it is
kernel code, not schema code.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final

from budgie.graph.errors import SchemaError


@dataclass(frozen=True, slots=True)
class Normalizer:
    """One version of one normalizer.

    Attributes
    ----------
    name : str
        The stable name, for example ``"casefold_strip"``.
    version : int
        The version, from 1.
    apply : Callable[[str], str]
        The pure function on text.
    """

    name: str
    version: int
    apply: Callable[[str], str]

    @property
    def key(self) -> str:
        """The identifier a manifest records, such as ``"casefold_strip.v1"``."""
        return f"{self.name}.v{self.version}"


def _casefold_strip_v1(text: str) -> str:
    """Strip the surrounding spaces, then casefold (so "STRASSE" and "straße" meet)."""
    return text.strip().casefold()


_ALL = (Normalizer("casefold_strip", 1, _casefold_strip_v1),)

#: Every normalizer by ``key``. Read-only: the set is closed.
NORMALIZERS: Final[Mapping[str, Normalizer]] = MappingProxyType({n.key: n for n in _ALL})

_VERSIONED = re.compile(r"^(?P<name>[a-z][a-z0-9_]*)\.v(?P<version>[1-9][0-9]*)$")


def get_normalizer(spec: str) -> Normalizer:
    """Find a normalizer by name.

    Parameters
    ----------
    spec : str
        ``"casefold_strip.v1"`` for an exact version, or ``"casefold_strip"`` for the newest version.

    Returns
    -------
    Normalizer
        The registered normalizer.

    Raises
    ------
    SchemaError
        When no such normalizer is registered.
    """
    if _VERSIONED.match(spec):
        found = NORMALIZERS.get(spec)
    else:
        versions = [n for n in NORMALIZERS.values() if n.name == spec]
        found = max(versions, key=lambda n: n.version, default=None)
    if found is None:
        raise SchemaError(f"unknown normalizer {spec!r}; registered: {', '.join(sorted(NORMALIZERS))}")
    return found


@dataclass(frozen=True, slots=True)
class Norm:
    """A field passed through a named normalizer, as one part of a ``unique=`` key.

    Attributes
    ----------
    field : str
        The name of a ``str`` field.
    normalizer : str
        The normalizer's name, with or without a version (see ``get_normalizer``).
    """

    field: str
    normalizer: str


def norm(field: str, normalizer: str) -> Norm:
    """Name a field and the normalizer its value passes through in a ``unique=`` key.

    Parameters
    ----------
    field : str
        The name of a ``str`` field of the class.
    normalizer : str
        A registered normalizer's name (``"casefold_strip"``) or exact key (``"casefold_strip.v1"``).
        A function is never accepted: the registry is closed so a manifest can describe the key.

    Returns
    -------
    Norm
        The key part. An unknown name is reported when the schema is built.
    """
    if not isinstance(field, str) or not isinstance(normalizer, str):
        raise TypeError("norm(field, normalizer) takes two strings; normalizers are a closed registry, "
                        "not functions")
    return Norm(field, normalizer)
