"""A tiny second schema for what the shaped test model lacks: a RESTRICT reference, collections of references,
and an optional self-reference (a tree that may end). No Budgie imports."""
from __future__ import annotations

from uuid import UUID

from budgie.graph import Node, OnDelete, Ref, Schema, node, ref


@node
class Shelf(Node):
    name: str


@node
class Book(Node):
    title: str
    shelf: Ref[Shelf] = ref(on_delete=OnDelete.RESTRICT)


@node
class Tag(Node):
    label: str


@node
class Note(Node):
    text: str
    tags: tuple[Ref[Tag], ...] = ()
    pinned: frozenset[Ref[Tag]] = frozenset()


@node
class Folder(Node):
    name: str
    parent: Ref[Folder] | None = None


@node
class Pair(Node):
    """Two types that point at each other (a cycle across two types) through optional links."""

    partner: Ref[Mate] | None = None


@node
class Mate(Node):
    partner: Ref[Pair] | None = None


NAMESPACES = {name: UUID(int=0x5000 + i) for i, name in enumerate(
    ["shelf", "book", "tag", "note", "folder", "pair", "mate"])}
NODES = {"shelf": Shelf, "book": Book, "tag": Tag, "note": Note, "folder": Folder, "pair": Pair, "mate": Mate}


def build_small(**overrides: object) -> Schema:
    """The small schema; keyword arguments replace registrations."""
    arguments: dict[str, object] = {"nodes": NODES, "namespaces": NAMESPACES}
    arguments.update(overrides)
    return Schema(**arguments)  # type: ignore[arg-type]
