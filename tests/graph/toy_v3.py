"""The toy schema of a library, version 3 (the current one): see ``toy_v1``.

Changes from version 2: ``Borrower`` is ``Reader``, ``Paperback`` is ``Softback``, ``Hardback.cover`` is ``jacket``,
the genre ``FACT`` is ``NONFICTION``, the mode ``SHORT`` is ``BRIEF`` (it is in the identity of a loan, so the ids of
loans and of renewals change) and its enum is called ``loan_mode``, a book has no ``tags``, a shelf has a ``room``,
and a ``Summary`` of the books on each shelf is new.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from uuid import UUID

from budgie.graph import Node, Ref, Schema, field, in_range, node, non_blank, non_negative, positive

VERSION = 3


class Genre(Enum):
    FICTION = "novel"
    NONFICTION = "nonfiction"


class LoanMode(Enum):
    BRIEF = "short"
    LONG = "long"


@dataclass(frozen=True, slots=True)
class Note:
    text: str
    stars: int = field(check=in_range(1, 5))
    private: bool = False


@dataclass(frozen=True, slots=True)
class Hardback:
    jacket: str


@dataclass(frozen=True, slots=True)
class Softback:
    glue: str


type Binding = Hardback | Softback


@node
class Shelf(Node):
    name: str = field(check=non_blank)
    room: str = "main"


@node
class Book(Node):
    name: str
    shelf: Ref[Shelf]
    genre: Genre
    binding: Binding
    pages: int = field(check=positive)
    notes: tuple[Note, ...] = ()
    isbn: str | None = None


@node
class Reader(Node):
    name: str


@node
class Guest(Node):
    name: str


@node
class Loan(Node, identity=("book", "who", "mode")):
    book: Ref[Book]
    who: Ref[Reader] | Ref[Guest]
    mode: LoanMode
    days: int = field(check=positive)


@node
class Renewal(Node, identity=("loan",)):
    loan: Ref[Loan]
    extra_days: int = field(check=positive)


@node
class Summary(Node):
    shelf: Ref[Shelf]
    books: int = field(check=non_negative)


NODES = {"shelf": Shelf, "book": Book, "reader": Reader, "guest": Guest, "loan": Loan, "renewal": Renewal,
         "summary": Summary}
VALUES = {"note": Note, "hardback": Hardback, "softback": Softback}
ENUMS = {"genre": Genre, "loan_mode": LoanMode}
# Namespaces never change from one version to the next, whatever a type or an enum is called: a derived id depends on them.
_UUIDS = {name: UUID(int=0x9000 + i) for i, name in enumerate([
    "shelf", "scrap", "book", "reader", "guest", "loan", "renewal", "genre", "loan_mode", "summary"])}
NAMESPACES = {name: _UUIDS[name] for name in [*NODES, *ENUMS]}


def build_schema() -> Schema:
    """The schema of this version."""
    return Schema(nodes=NODES, values=VALUES, enums=ENUMS, namespaces=NAMESPACES)
