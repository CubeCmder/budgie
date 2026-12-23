from budgie.graph import Node, Normalize, node, norm
from budgie.ledger.ids import PersonId


@node
class PersonRecord(Node, unique=[(norm("name", Normalize.CASEFOLD_STRIP),)]):
    """Objective, immutable record of a household member. Owns accounts.

    The name is unique in the ledger, ignoring case and the spaces around it: an account is told apart by its owner's name.
    """
    id: PersonId
    name: str
    color: str
