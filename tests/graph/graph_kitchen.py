"""A schema that uses every field type of the closed tree at least once, for the encoding and manifest tests.

Scalars of every kind, a single reference, a union of two node types, a node-or-enum reference, enums (one with an
alias), value types, a recursive union of value types, tuples, frozensets of scalars, enums and values, and an
optional version of each. No Budgie imports.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from uuid import UUID

from budgie.graph import Node, Ref, Schema, node, ref


class Color(Enum):
    RED = "red"
    GREEN = "green"
    BLUE = "blue"
    CRIMSON = "red"  # an alias of RED: it is stored as RED


class Mood(Enum):
    CALM = 1
    ANGRY = 2


@dataclass(frozen=True, slots=True)
class Dot:
    x: int
    y: int


@dataclass(frozen=True, slots=True)
class Label:
    text: str
    weight: float = 1.0


@dataclass(frozen=True, slots=True)
class Box:
    """Holds more shapes: recursive through the union below."""

    items: tuple[Shape, ...]
    tag: str | None = None


@dataclass(frozen=True, slots=True)
class Span:
    """A value type that checks itself (outside the vocabulary), so decoding can meet a refusal."""

    low: int
    high: int

    def __post_init__(self) -> None:
        if self.low > self.high:
            raise ValueError(f"low {self.low} is above high {self.high}")


type Shape = Dot | Label | Box


@node
class Owner(Node):
    name: str


@node
class Gadget(Node):
    name: str


@node
class Thing(Node):
    s: str
    i: int
    f: float
    b: bool
    d: Decimal
    at: datetime
    day: date
    uid: UUID
    owner: Ref[Owner]
    maybe_owner: Ref[Owner] | None
    either: Ref[Owner] | Ref[Gadget]
    tinted: Ref[Owner] | Mood
    maybe_tinted: Ref[Owner] | Mood | None
    color: Color
    maybe_color: Color | None
    dot: Dot
    span: Span
    shape: Shape
    maybe_shape: Shape | None
    nums: tuple[int, ...]
    owners: tuple[Ref[Owner], ...]
    shapes: tuple[Shape, ...]
    tags: frozenset[str]
    colors: frozenset[Color]
    dots: frozenset[Dot]
    opt_s: str | None = None
    opt_d: Decimal | None = None
    opt_at: datetime | None = None
    opt_f: float | None = None
    watchers: frozenset[Ref[Owner]] = ref(default=frozenset())


NAMESPACES = {name: UUID(int=0x7000 + i) for i, name in enumerate(["owner", "gadget", "thing", "color", "mood"])}
NODES = {"owner": Owner, "gadget": Gadget, "thing": Thing}
VALUES = {"dot": Dot, "label": Label, "box": Box, "span": Span}
ENUMS = {"color": Color, "mood": Mood}


def build_kitchen(**overrides: object) -> Schema:
    """The schema; keyword arguments replace registrations (for the failure tests)."""
    arguments: dict[str, object] = {
        "nodes": NODES, "values": VALUES, "enums": ENUMS, "namespaces": NAMESPACES,
        "indexes": {"thing": ("s",)},
    }
    arguments.update(overrides)
    return Schema(**arguments)  # type: ignore[arg-type]
