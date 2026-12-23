"""The kernel's primitives of failure: one class for each thing that can be wrong (design 3.13).

A violation is data, not text. It holds every fact its sentence needs, ``render()`` reads only those fields (never a
graph or a state, so it can be drawn later, elsewhere, or after the graph is gone), and ``code`` says which kind it is
without anyone parsing a sentence. The kernel says what is wrong in the graph's own terms; the layer above catches
the primitives and turns them into its own (``budgie.ledger.refusals``).

Two other things follow the same protocol (``code`` and ``render()``): ``DataProblem`` (raw data that cannot be
decoded, found before there is a record) and the violations a schema's rule yields (subclasses of ``RuleBroken``,
with codes of their own).
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum
from typing import ClassVar, Final, TypeAlias
from uuid import UUID

#: How many sentences the text of an error gives before it only counts the rest: enough to see what is going on, and a
#: file with a thousand bad rows still makes a message that can be read. The error's data always holds all of them.
SENTENCES_SHOWN: Final = 5
#: How many other holders the sentence of a clash names.
HOLDERS_SHOWN: Final = 3


def listed(sentences: Sequence[str]) -> str:
    """The first few sentences as one text, with the count of the rest.

    Parameters
    ----------
    sentences : Sequence[str]
        The sentences, in the order they are to be read.

    Returns
    -------
    str
        At most ``SENTENCES_SHOWN`` of them joined with ``"; "``, then ``" (and 12 more)"`` when some are left out.
    """
    more = len(sentences) - SENTENCES_SHOWN
    return "; ".join(sentences[:SENTENCES_SHOWN]) + (f" (and {more} more)" if more > 0 else "")


class ViolationCode(Enum):
    """Which primitive a violation is. The values are stable names (for a form, a test, a web client)."""

    CONSTRAINT_BROKEN = "constraint_broken"
    REFERENCE_MISSING = "reference_missing"
    REFERENCE_DANGLING = "reference_dangling"
    REFERENCE_WRONG_TYPE = "reference_wrong_type"
    REFERENCE_INVALID = "reference_invalid"
    DUPLICATE_KEY = "duplicate_key"
    REFERENCE_CYCLE = "reference_cycle"
    DELETE_RESTRICTED = "delete_restricted"
    IDENTITY_MISMATCH = "identity_mismatch"
    ID_REUSED = "id_reused"
    CONFLICTING_WRITES = "conflicting_writes"
    TYPE_UNKNOWN = "type_unknown"
    RULE_BROKEN = "rule_broken"


class DataCode(Enum):
    """Why raw data (a stored row, before it is a record) is refused. See ``DataProblem``."""

    UNKNOWN_TYPE = "unknown_type"
    BAD_ID = "bad_id"
    NOT_AN_OBJECT = "not_an_object"
    MISSING_FIELD = "missing_field"
    UNKNOWN_FIELD = "unknown_field"
    WRONG_TYPE = "wrong_type"
    #: Right type, not an allowed value: a malformed UUID, date or decimal.
    BAD_VALUE = "bad_value"
    NON_FINITE = "non_finite"
    NAIVE_DATETIME = "naive_datetime"
    UNKNOWN_KIND = "unknown_kind"
    UNKNOWN_MEMBER = "unknown_member"
    UNKNOWN_TAG = "unknown_tag"
    DUPLICATE_ITEM = "duplicate_item"
    #: The class's own checks refused the values.
    REJECTED = "rejected"
    # Found by ``validate_data`` once the shape of every record is sound:
    IDENTITY = "identity"
    CONSTRAINT = "constraint"
    ID_COLLISION = "id_collision"
    UNIQUE = "unique"
    #: The manifest names a constraint this code does not have.
    UNKNOWN_CONSTRAINT = "unknown_constraint"
    DANGLING = "dangling"
    WRONG_KIND = "wrong_kind"


class WriteConflict(Enum):
    """The two ways one transaction can contradict itself about one record (``ConflictingWrites``)."""

    #: Two puts of one id with different content.
    DIFFERENT_PUTS = "different_puts"
    #: One id both put and deleted.
    PUT_AND_DELETE = "put_and_delete"


@dataclass(frozen=True, slots=True)
class Violation(ABC):
    """One failed check on one record: the base of every primitive.

    Attributes
    ----------
    node_type : type
        The node type of the record at fault.
    id : UUID
        The id of the record at fault.
    code : ViolationCode or Enum
        (class attribute) Which kind of violation it is. A subclass of ``RuleBroken`` has a code of its own.
    is_misuse : bool
        (class attribute) True for a mistake of the caller (or of a damaged file) and not of a person: a record that
        cannot be placed in the graph at all.
    """

    node_type: type
    id: UUID

    code: ClassVar[Enum]
    is_misuse: ClassVar[bool] = False

    @abstractmethod
    def render(self) -> str:
        """One sentence, made from the violation's own fields only."""

    @property
    def _of(self) -> str:
        """The name of the type, for a sentence."""
        return getattr(self.node_type, "__qualname__", str(self.node_type))


@dataclass(frozen=True, slots=True)
class ConstraintBroken(Violation):
    """A field or a record fails a constraint declared in the vocabulary (design 3.12).

    Attributes
    ----------
    field : str or None
        The path of the field inside the record (``"amount"``, ``"constraints[0].lo"``); ``None`` for a class check.
    constraint : str
        The constraint's stable name.
    detail : str
        What the constraint says is wrong.
    """

    field: str | None
    constraint: str
    detail: str
    code: ClassVar[Enum] = ViolationCode.CONSTRAINT_BROKEN

    def render(self) -> str:
        if self.field is None:
            return f"{self._of}: {self.detail}"
        return f"{self._of}.{self.field} {self.detail}"


@dataclass(frozen=True, slots=True)
class ReferenceMissing(Violation):
    """A required reference is ``None``.

    Attributes
    ----------
    field : str
        The reference field.
    """

    field: str
    code: ClassVar[Enum] = ViolationCode.REFERENCE_MISSING

    def render(self) -> str:
        return f"{self._of}.{self.field} is required and holds None"


@dataclass(frozen=True, slots=True)
class ReferenceDangling(Violation):
    """A reference to a record that does not exist.

    Attributes
    ----------
    field : str
        The reference field.
    target : UUID
        The id it points at.
    """

    field: str
    target: UUID
    code: ClassVar[Enum] = ViolationCode.REFERENCE_DANGLING

    def render(self) -> str:
        return f"{self._of}.{self.field} points at {self.target}, which does not exist"


@dataclass(frozen=True, slots=True)
class ReferenceWrongType(Violation):
    """A reference to a record of a type the field cannot hold.

    Attributes
    ----------
    field : str
        The reference field.
    target : UUID
        The id it points at.
    target_type : type
        The type of the record found there.
    """

    field: str
    target: UUID
    target_type: type
    code: ClassVar[Enum] = ViolationCode.REFERENCE_WRONG_TYPE

    def render(self) -> str:
        return (f"{self._of}.{self.field} points at {self.target}, a {self.target_type.__qualname__}, "
                f"which this field cannot hold")


@dataclass(frozen=True, slots=True)
class ReferenceInvalid(Violation):
    """A value in a reference field that is not an id, or an enum member the field cannot hold.

    Attributes
    ----------
    field : str
        The reference field.
    value : object
        What it holds.
    """

    field: str
    value: object
    code: ClassVar[Enum] = ViolationCode.REFERENCE_INVALID

    def render(self) -> str:
        if isinstance(self.value, Enum):
            return (f"{self._of}.{self.field} cannot hold the member {self.value!r}: "
                    f"{type(self.value).__qualname__} is not allowed here")
        return f"{self._of}.{self.field} holds {self.value!r}, which is not an id"


@dataclass(frozen=True, slots=True)
class DuplicateKey(Violation):
    """Two or more records hold one unique key. Reported once for a clash, whoever caused it.

    ``id`` is the first record the commit wrote among the holders.

    Attributes
    ----------
    fields : tuple[str, ...]
        The fields of the key.
    key : object
        The normalized key every holder has.
    written : tuple[UUID, ...]
        The holders the commit wrote, in the order it wrote them (never empty).
    existing : tuple[UUID, ...]
        The holders that were already in the graph and the commit left alone, sorted by id.
    """

    fields: tuple[str, ...]
    key: object
    written: tuple[UUID, ...]
    existing: tuple[UUID, ...]
    code: ClassVar[Enum] = ViolationCode.DUPLICATE_KEY

    @property
    def holders(self) -> tuple[UUID, ...]:
        """Every holder: the ones that were already there first, then the ones written, in order."""
        return (*self.existing, *self.written)

    def render(self) -> str:
        others = [each for each in self.holders if each != self.id]
        shown = ", ".join(str(each) for each in others[:HOLDERS_SHOWN])
        more = " and more" if len(others) > HOLDERS_SHOWN else ""
        return f"{self._of} {self.id}: {', '.join(self.fields)} = {self.key!r} is already held by {shown}{more}"


@dataclass(frozen=True, slots=True)
class ReferenceCycle(Violation):
    """References form a circle.

    ``id`` is the record whose reference closes it.

    Attributes
    ----------
    field : str
        The field of that record that closes the circle.
    members : tuple[UUID, ...]
        The records of the circle, in order.
    """

    field: str
    members: tuple[UUID, ...]
    code: ClassVar[Enum] = ViolationCode.REFERENCE_CYCLE

    def render(self) -> str:
        return f"{self._of} {self.id}: {self.field!r} closes a cycle through {len(self.members)} record(s)"


@dataclass(frozen=True, slots=True)
class DeleteRestricted(Violation):
    """A delete that a referrer forbids. ``node_type`` and ``id`` are the referrer's.

    Attributes
    ----------
    field : str
        The restricting field of the referrer.
    target : UUID
        The record that would be deleted.
    """

    field: str
    target: UUID
    code: ClassVar[Enum] = ViolationCode.DELETE_RESTRICTED

    def render(self) -> str:
        return f"{self._of} {self.id} holds {self.target} in {self.field!r}, which forbids deleting it"


@dataclass(frozen=True, slots=True)
class IdentityMismatch(Violation):
    """An id that is missing, or is not the one the record's identity gives. A misuse.

    Attributes
    ----------
    expected : UUID or None
        The id the identity gives; ``None`` when the type has no identity and the record simply has no id.
    problem : str
        Why no id could be derived at all (a value that is not what its field declares), in a sentence; empty
        when ``expected`` says it.
    """

    expected: UUID | None
    problem: str = ""
    code: ClassVar[Enum] = ViolationCode.IDENTITY_MISMATCH
    is_misuse: ClassVar[bool] = True

    def render(self) -> str:
        if self.problem:
            return self.problem
        if self.expected is None:
            return f"{self._of}: the record has no id"
        return f"{self._of}: id {self.id} disagrees with the derived id {self.expected}"


@dataclass(frozen=True, slots=True)
class IdReused(Violation):
    """One id for records of two types. A misuse.

    Attributes
    ----------
    other_type : type
        The type of the other record that has the id (one written in the same commit or one already stored).
    """

    other_type: type
    code: ClassVar[Enum] = ViolationCode.ID_REUSED
    is_misuse: ClassVar[bool] = True

    def render(self) -> str:
        return f"id {self.id} names both a {self.other_type.__qualname__} and a {self._of}"


@dataclass(frozen=True, slots=True)
class ConflictingWrites(Violation):
    """One transaction writes one record twice, differently, or writes and deletes it. A misuse.

    Attributes
    ----------
    conflict : WriteConflict
        Which of the two.
    """

    conflict: WriteConflict
    code: ClassVar[Enum] = ViolationCode.CONFLICTING_WRITES
    is_misuse: ClassVar[bool] = True

    def render(self) -> str:
        if self.conflict is WriteConflict.PUT_AND_DELETE:
            return f"{self._of} {self.id} is both put and deleted in one transaction"
        return f"{self._of} {self.id} is put twice with different content in one transaction"


@dataclass(frozen=True, slots=True)
class TypeUnknown(Violation):
    """A type the schema does not have. A misuse."""

    code: ClassVar[Enum] = ViolationCode.TYPE_UNKNOWN
    is_misuse: ClassVar[bool] = True

    def render(self) -> str:
        return f"{self._of} is not a node type of this schema"


@dataclass(frozen=True, slots=True)
class RuleBroken(Violation):
    """The base of what a schema's graph-level rule yields. The schema's author subclasses it.

    A subclass is typed from the start (the ledger's ``LevelInconsistent``), carries what its sentence needs and
    gives its own ``code`` (an enum of the layer that owns the rule).
    """

    code: ClassVar[Enum] = ViolationCode.RULE_BROKEN


#: Every primitive a commit or a load can report, as one closed type: a ``match`` over it that ends in
#: ``assert_never`` fails mypy when a class is added and a translation forgets it.
KernelViolation: TypeAlias = (
    ConstraintBroken | ReferenceMissing | ReferenceDangling | ReferenceWrongType | ReferenceInvalid | DuplicateKey
    | ReferenceCycle | DeleteRestricted | IdentityMismatch | IdReused | ConflictingWrites | TypeUnknown | RuleBroken
)

__all__ = [
    "HOLDERS_SHOWN", "SENTENCES_SHOWN",
    "ConflictingWrites", "ConstraintBroken", "DataCode", "DeleteRestricted", "DuplicateKey", "IdReused",
    "IdentityMismatch", "KernelViolation", "ReferenceCycle", "ReferenceDangling", "ReferenceInvalid",
    "ReferenceMissing", "ReferenceWrongType", "RuleBroken", "TypeUnknown", "Violation", "ViolationCode",
    "WriteConflict", "listed",
]
