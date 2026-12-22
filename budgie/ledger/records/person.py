from budgie.graph import Node, node
from budgie.ledger.ids import PersonId


@node
class PersonRecord(Node):
    """Objective, immutable record of a household member. Owns accounts."""
    id: PersonId  # type: ignore[assignment]  # Node types its id Id[Any]; a caller passes a plain UUID (see Node)
    name: str
    color: str
