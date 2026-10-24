from dataclasses import dataclass

from budgie.ids import PersonId


@dataclass(frozen=True)
class PersonRecord:
    """Objective, immutable record of a household member. Owns accounts."""
    id: PersonId
    name: str
    color: str
