"""Errors raised by the graph kernel: invalid declarations (``SchemaError``) and refused commits."""
from __future__ import annotations

from collections.abc import Sequence

from budgie.graph.violations import Violation, listed


class SchemaError(Exception):
    """A declaration (a node type, a field, a constraint or the schema itself) is not valid.

    The message always names the class and, when one is at fault, the field, so the author of the
    schema can find the line without a search.
    """


class CommitRejected(Exception):
    """A transaction was refused: at least one check failed, and nothing was written.

    The graph the transaction started from is untouched (graphs are immutable). The error carries every
    violation found, as data, so a caller can list the blockers without parsing the message.

    Parameters
    ----------
    violations : Sequence[Violation]
        The failed checks, in a deterministic order (code, type, id, sentence).

    Attributes
    ----------
    violations : tuple[Violation, ...]
        The failed checks.
    """

    def __init__(self, violations: Sequence[Violation]) -> None:
        self.violations: tuple[Violation, ...] = tuple(violations)
        shown = listed([v.render() for v in self.violations])
        super().__init__(f"commit rejected, {len(self.violations)} violation(s): {shown}")
