"""References between nodes: the ``Ref[T]`` annotation and the ``ref(...)`` field specifier."""
from __future__ import annotations

import dataclasses
from enum import Enum
from typing import Any

from budgie.graph.ids import Id

#: Metadata key under which ``ref(on_delete=...)`` records its override on a dataclass field.
ON_DELETE_KEY = "graph.on_delete"

#: A reference to a node of type ``T``. For the type checker it is exactly ``Id[T]``; at run time
#: ``typing.get_origin(Ref[T]) is Ref`` and ``get_args`` gives ``(T,)``, so the schema can read it.
#: Unions (``Ref[A] | Ref[B]``, ``Ref[A] | SomeEnum``), ``| None`` and ``tuple[Ref[T], ...]`` all work.
type Ref[T] = Id[T]


class OnDelete(Enum):
    """What happens to a referring record when the node it points at is deleted."""

    CASCADE = "cascade"    # the referring record is deleted too
    UNLINK = "unlink"      # the reference is dropped: set to None, or removed from the collection
    RESTRICT = "restrict"  # the delete is refused while the reference exists


def ref(
    *,
    on_delete: OnDelete | None = None,
    default: Any = dataclasses.MISSING,
    default_factory: Any = dataclasses.MISSING,
) -> Any:
    """Declare a reference field whose delete policy differs from the one derived from the field.

    The derived policy (identity and required: cascade; optional or a collection: unlink) is right for
    almost every field, so an override is a hint that the model may be wrong. ``UNLINK`` is refused on a
    required field and ``RESTRICT`` or ``UNLINK`` on a field that is part of ``identity=``, when the schema
    is built.

    Parameters
    ----------
    on_delete : OnDelete | None
        The override, or ``None`` to keep the derived policy.
    default : Any
        The default value of the field, as for ``dataclasses.field``; absent means the field is required.
    default_factory : Any
        A zero-argument factory for the default, as for ``dataclasses.field``.

    Returns
    -------
    Any
        A dataclass field; typed ``Any`` so the annotation decides the type.
    """
    if on_delete is not None and not isinstance(on_delete, OnDelete):
        raise TypeError(f"on_delete must be an OnDelete member, not {on_delete!r}")
    metadata = {ON_DELETE_KEY: on_delete} if on_delete is not None else {}
    return dataclasses.field(default=default, default_factory=default_factory, metadata=metadata)
