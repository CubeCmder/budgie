"""Errors raised by the graph kernel's declarations."""


class SchemaError(Exception):
    """A declaration (a node type, a field, a constraint or the schema itself) is not valid.

    The message always names the class and, when one is at fault, the field, so the author of the
    schema can find the line without a search.
    """
