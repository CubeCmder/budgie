"""The structured form of a failed check, shared by the constraint checks and (later) the commit checks."""
from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True, slots=True)
class Violation:
    """One failed check on one record.

    A violation is data, not text, so a caller (the GUI, a migration report) can list blockers without
    parsing a message.

    Attributes
    ----------
    kind : str
        What was checked. Written by the checks of a record: ``"constraint"``, ``"identity"`` (a wrong or
        missing id), ``"unknown_type"``, ``"duplicate_identity"`` (two different puts of one id),
        ``"id_collision"`` (one UUID in two types), ``"conflicting_ops"`` (one id both put and deleted),
        ``"required"``, ``"dangling"``, ``"wrong_kind"``, ``"bad_reference"``, ``"unique"``, ``"cycle"``,
        ``"restrict"`` (a delete that a referrer forbids) and ``"rule"`` (a schema rule; a rule may use
        any kind it likes).
    node_type : type | None
        The node type of the record at fault.
    id : UUID | None
        The id of the record at fault.
    field : str | None
        The field at fault, as a path inside the record (``"amount"``, ``"constraints[0].lo"``); ``None``
        when the check concerns the record as a whole.
    target : object | None
        What the check named: the constraint's stable name, the referenced id, the unique key...
    message : str
        A sentence for a person.
    """

    kind: str
    node_type: type | None
    id: UUID | None
    field: str | None
    target: object | None
    message: str
