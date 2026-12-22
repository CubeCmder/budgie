"""The toy schema of a library, version 2: see ``toy_v1``.

Changes from version 1: ``Scrap`` is dropped, ``Book.title`` is ``Book.name``, ``Book.isbn`` is new, the genre
``NOVEL`` is ``FICTION``, a ``Note`` has a ``private`` flag and 1 to 5 stars (it was 0 to 10), a book has at least
one page and a renewal at least one day (they could be 0).
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from uuid import UUID

from budgie.graph import Node, Ref, Schema, field, in_range, node, non_blank, positive

VERSION = 2


class Genre(Enum):
    FICTION = "novel"
    FACT = "fact"


class Mode(Enum):
    SHORT = "short"
    LONG = "long"


@dataclass(frozen=True, slots=True)
class Note:
    text: str
    stars: int = field(check=in_range(1, 5))
    private: bool = False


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
class Book(Node):
    name: str
    shelf: Ref[Shelf]
    genre: Genre
    binding: Binding
    pages: int = field(check=positive)
    notes: tuple[Note, ...] = ()
    tags: frozenset[str] = frozenset()
    isbn: str | None = None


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
    extra_days: int = field(check=positive)


NODES = {"shelf": Shelf, "book": Book, "borrower": Borrower, "guest": Guest, "loan": Loan, "renewal": Renewal}
VALUES = {"note": Note, "hardback": Hardback, "paperback": Paperback}
ENUMS = {"genre": Genre, "mode": Mode}
# Namespaces never change from one version to the next, whatever a type is called: a derived id depends on them.
_UUIDS = {name: UUID(int=0x9000 + i) for i, name in enumerate([
    "shelf", "scrap", "book", "borrower", "guest", "loan", "renewal", "genre", "mode", "summary"])}
NAMESPACES = {name: _UUIDS[name] for name in [*NODES, *ENUMS]}


def build_schema() -> Schema:
    """The schema of this version."""
    return Schema(nodes=NODES, values=VALUES, enums=ENUMS, namespaces=NAMESPACES)
