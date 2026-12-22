"""The toy schema of a library, version 1 (the oldest of the three that the migration tests use).

It exists to give the migration engine something to migrate: a reference, a union reference, a derived identity
that includes an enum and a union reference, a second derived identity that points at the first (so ids change
transitively), a union of value types, a value type inside a tuple, a set, constraints of the vocabulary and a type
that a later version drops. Each version is a module of its own, as Budgie's will be: the classes of an old
version are kept only to write test files of that version. No Budgie imports.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from uuid import UUID

from budgie.graph import Node, Ref, Schema, field, in_range, node, non_blank, non_negative, positive

VERSION = 1


class Genre(Enum):
    NOVEL = "novel"
    FACT = "fact"


class Mode(Enum):
    SHORT = "short"
    LONG = "long"


@dataclass(frozen=True, slots=True)
class Note:
    text: str
    stars: int = field(check=in_range(0, 10))


@dataclass(frozen=True, slots=True)
class Hardback:
    cover: str


@dataclass(frozen=True, slots=True)
class Paperback:
    glue: str


type Binding = Hardback | Paperback


@node
class Shelf(Node):
    name: str = field(check=non_blank)


@node
class Scrap(Node):
    text: str


@node
class Book(Node):
    title: str
    shelf: Ref[Shelf]
    genre: Genre
    binding: Binding
    pages: int = field(check=non_negative)
    notes: tuple[Note, ...] = ()
    tags: frozenset[str] = frozenset()


@node
class Borrower(Node):
    name: str


@node
class Guest(Node):
    name: str


@node
class Loan(Node, identity=("book", "who", "mode")):
    book: Ref[Book]
    who: Ref[Borrower] | Ref[Guest]
    mode: Mode
    days: int = field(check=positive)


@node
class Renewal(Node, identity=("loan",)):
    loan: Ref[Loan]
    extra_days: int = field(check=non_negative)


NODES = {"shelf": Shelf, "scrap": Scrap, "book": Book, "borrower": Borrower, "guest": Guest, "loan": Loan,
         "renewal": Renewal}
VALUES = {"note": Note, "hardback": Hardback, "paperback": Paperback}
ENUMS = {"genre": Genre, "mode": Mode}
# Namespaces never change from one version to the next, whatever a type is called: a derived id depends on them.
_UUIDS = {name: UUID(int=0x9000 + i) for i, name in enumerate([
    "shelf", "scrap", "book", "borrower", "guest", "loan", "renewal", "genre", "mode", "summary"])}
NAMESPACES = {name: _UUIDS[name] for name in [*NODES, *ENUMS]}


def build_schema() -> Schema:
    """The schema of this version."""
    return Schema(nodes=NODES, values=VALUES, enums=ENUMS, namespaces=NAMESPACES)
