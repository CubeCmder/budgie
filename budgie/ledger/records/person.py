from budgie.graph import Node, node
from budgie.ledger.ids import PersonId


@node
class PersonRecord(Node):
    """Objective, immutable record of a household member. Owns accounts."""
    id: PersonId
    name: str
    color: str
