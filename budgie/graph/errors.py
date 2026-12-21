"""Errors raised by the graph kernel: invalid declarations (``SchemaError``) and refused commits."""
from __future__ import annotations

from collections.abc import Sequence

from budgie.graph.violations import Violation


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
        The failed checks, in a deterministic order (kind, type, id, field, message).

    Attributes
    ----------
    violations : tuple[Violation, ...]
        The failed checks.
    """

    def __init__(self, violations: Sequence[Violation]) -> None:
        self.violations: tuple[Violation, ...] = tuple(violations)
        shown = "; ".join(v.message for v in self.violations[:3])
        more = len(self.violations) - 3
        suffix = f" (and {more} more)" if more > 0 else ""
        super().__init__(f"commit rejected, {len(self.violations)} violation(s): {shown}{suffix}")

    def kinds(self) -> frozenset[str]:
        """The distinct ``kind`` values among the violations (handy in tests and for grouping)."""
        return frozenset(v.kind for v in self.violations)
