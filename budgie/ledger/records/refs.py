"""The reference annotation of the ledger's records, as the callers see it.

The graph kernel reads ``Ref[T]`` as "a reference to a ``T``" and, for the type checker, as exactly ``Id[T]``.
The ledger's callers (the interface, the importers, the tests) have always held plain ``UUID``s, and the kernel
accepts those for a single-target reference (the field gives the kind), so for the type checker only
``Ref[T]`` is the plain ``UUID`` here. At run time it is the kernel's own ``Ref``, so the schema sees every
reference.

When the ids of the callers become ``Id[T]`` (design phase 4), this module is deleted and the records import
``Ref`` from ``budgie.graph``: nothing else changes.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from uuid import UUID

    type Ref[T] = UUID
else:
    from budgie.graph import Ref

__all__ = ["Ref"]
