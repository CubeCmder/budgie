"""One vocabulary for moving data in and out of the ledger.

* **Format** - how bytes look on disk (CSV today; OFX, QIF, XLSX, JSON later). Reads a ``Batch``
  and writes items. Only formats know about files, encodings and delimiters.
* **Subject** - what kind of entity moves (transactions, categories, ...). Builds records from
  items, says what makes two records "the same", and applies records to a state. Only subjects
  know about the ledger.
* **Batch** - the items in flight, plus the problems and notes found while reading them.
* **Plan** - what a batch would do to a state: which items are new, which are certainly known,
  which are suspected re-imports waiting for a decision.
* **Verdict** - the user's decision about a plan. ``plan.verdict(v)`` yields a ``Resolution``, a
  ``Session`` change that also carries the report shown in the preview.

``Import`` and ``Export`` put a subject and a format together; both directions use the same words.
Nothing here mutates anything: plans and resolutions are values, applying one is a pure function.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Hashable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Generic, NamedTuple, Optional, Protocol, TypeVar, Union

from budgie.utils.errors import StalePlanError
from budgie.ledger.state import LedgerState

# Where something is in a source: a line number for line-based files, a path such as "Expense > Food" for trees.
Location = Union[int, str]

T = TypeVar("T")  # an item as it appears in a file
R = TypeVar("R")  # a record as it lives in the ledger


# --- batch -----------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Problem:
    """Something wrong with one part of a source, reported instead of raised.

    Attributes
    ----------
    where : int or str or None
        Where in the source: a line number for CSV, a node path for JSON; ``None`` when unknown.
    field : str or None
        The column or field concerned, if any.
    value : str
        The offending text, empty when there is none.
    message : str
        What was wrong.
    """

    where: Optional[Location]
    field: Optional[str]
    value: str
    message: str

    def __str__(self) -> str:
        if self.where is None:
            place = "source"
        else:
            place = f"line {self.where}" if isinstance(self.where, int) else f"at {self.where}"
        place += f", {self.field!r}" if self.field else ""
        return f"{place}: {self.message}" + (f" (value {self.value!r})" if self.value else "")


@dataclass(frozen=True)
class Batch(Generic[T]):
    """The items read from a source, with everything that went wrong or needs confirming.

    Attributes
    ----------
    items : tuple[T, ...]
        The items that read cleanly, in source order.
    problems : tuple[Problem, ...]
        Parts of the source that could not be read; those items are absent from ``items``.
    notes : tuple[str, ...]
        Decisions the user should confirm (an inferred date format, a skipped preamble).
    origins : tuple[int or str or None, ...]
        For each item, its place in the source (CSV: the line number); empty when unknown.
    """

    items: tuple[T, ...]
    problems: tuple[Problem, ...] = ()
    notes: tuple[str, ...] = ()
    origins: tuple[Optional[Location], ...] = ()

    def origin(self, index: int) -> Optional[Location]:
        """Source position of ``items[index]``, or ``None`` when the format does not track it."""
        return self.origins[index] if index < len(self.origins) else None


# --- protocols -------------------------------------------------------------------------------------

class Format(Protocol[T]):
    """A file format for items of type ``T``."""

    def read(self, source: Path) -> Batch[T]:
        """Read ``source`` into a batch, reporting bad parts as problems."""
        ...

    def write(self, sink: Path, items: Sequence[T]) -> Sequence[str]:
        """Write ``items`` to ``sink``, replacing it.

        Returns
        -------
        Sequence[str]
            One note for each thing the format could not hold and therefore left out; empty when
            the file says everything the items say.
        """
        ...


class Subject(Protocol[T, R]):
    """One kind of entity: how items become records, how records are matched, how they are stored."""

    @property
    def noun(self) -> str:
        """Plural name used in labels, e.g. ``"transactions"``."""
        ...

    @property
    def min_run(self) -> Optional[int]:
        """Adjacent already-known items that make a match a suspected re-import; ``None`` disables it."""
        ...

    def check(self, state: LedgerState) -> None:
        """Raise ``LookupError`` if the subject's target (an account, say) is not in ``state``."""
        ...

    def build_all(self, state: LedgerState, items: Sequence[T]) -> Sequence[R]:
        """Make one record per item, in order.

        Done for the whole batch at once because records can depend on each other: a new category
        needs the id of its parent, which may be new in the same batch.
        """
        ...

    def identity(self, record: R) -> Optional[Hashable]:
        """A source-assigned id that is certain to name one thing (a bank id), or ``None``."""
        ...

    def content(self, record: R) -> Hashable:
        """Everything the record says apart from its ledger id; tells a known item that differs."""
        ...

    def fingerprint(self, record: R) -> Hashable:
        """What two records must share to be considered the same, absent an identity."""
        ...

    def existing(self, state: LedgerState) -> Iterable[tuple[Hashable, R]]:
        """The records already in the ledger for this subject, each with its ledger id."""
        ...

    def apply(self, state: LedgerState, records: Sequence[R]) -> LedgerState:
        """Add ``records`` to ``state``."""
        ...

    def select(self, state: LedgerState, where: Optional[Callable[[R], bool]]) -> Iterable[R]:
        """Records to export, in a stable order, optionally filtered."""
        ...

    def to_item(self, state: LedgerState, record: R) -> T:
        """The item a record is written as (the inverse of ``build``)."""
        ...


# --- plan ------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Placed(Generic[R]):
    """A record together with the position of the item it came from."""

    position: int
    record: R


@dataclass(frozen=True)
class Known(Generic[R]):
    """A record whose identity already exists in the ledger: a certain duplicate, never imported.

    ``differs`` is true when the source says something different from the ledger (a changed
    description, say). The ledger is not updated; the report says so.
    """

    position: int
    record: R
    existing: Hashable
    differs: bool = False


@dataclass(frozen=True)
class SuspectedRun(Generic[R]):
    """Adjacent items that the ledger already holds, quarantined until the user decides.

    Attributes
    ----------
    start : int
        Position of the first item; this identifies the run in a ``Verdict``.
    placed : tuple[Placed[R], ...]
        The would-be records, in source order.
    existing : tuple[Hashable, ...]
        For each record, the ledger id of the one it matched.
    """

    start: int
    placed: tuple[Placed[R], ...]
    existing: tuple[Hashable, ...]

    def __len__(self) -> int:
        return len(self.placed)

    @property
    def records(self) -> tuple[R, ...]:
        """The would-be records of the run."""
        return tuple(p.record for p in self.placed)


@dataclass(frozen=True)
class Verdict:
    """The user's decision about a plan.

    Attributes
    ----------
    keep : frozenset[int]
        ``start`` of each quarantined run to import after all. Every other run stays out. Plain
        data, so a verdict can be stored or sent. Subclass to add decisions for a particular subject.
    """

    keep: frozenset[int] = frozenset()

    @classmethod
    def keeping(cls, runs: Iterable[SuspectedRun[Any]]) -> "Verdict":
        """A verdict that releases the given runs."""
        return cls(keep=frozenset(run.start for run in runs))


@dataclass(frozen=True)
class Report:
    """What an import would do, in a form fit for a preview dialog.

    Attributes
    ----------
    added : int
        Records the change adds.
    known : int
        Items left out because the ledger already has their identity.
    quarantined : int
        Items left out because they look like a re-import and were not released.
    differing : int
        Known items whose content differs from the ledger. They are left unchanged.
    problems : tuple[Problem, ...]
        Parts of the source that could not be read, plus items rejected by the planner.
    notes : tuple[str, ...]
        Decisions to confirm.
    """

    added: int
    known: int = 0
    quarantined: int = 0
    differing: int = 0
    problems: tuple[Problem, ...] = ()
    notes: tuple[str, ...] = ()

    def __str__(self) -> str:
        parts = [f"{self.added} to add"]
        if self.known:
            parts.append(f"{self.known} already known")
        if self.differing:
            parts.append(f"{self.differing} differ from the ledger and stay unchanged")
        if self.quarantined:
            parts.append(f"{self.quarantined} quarantined as probable duplicates")
        if self.problems:
            parts.append(f"{len(self.problems)} problem(s)")
        return ", ".join(parts)


@dataclass(frozen=True)
class Resolution(Generic[R]):
    """A plan under a verdict: a ``Session`` change that carries its own report.

    Calling it with a state returns the state with the records added. The records, and their ids,
    are fixed when the resolution is made, so previewing and committing add the same things.
    The duplicate checks were made against ``base``, so it refuses any other state.
    """

    subject: Subject[Any, R]
    base: LedgerState
    records: tuple[R, ...]
    label: str
    report: Report

    def __call__(self, state: LedgerState) -> LedgerState:
        """Add the records to ``state``.

        Parameters
        ----------
        state : LedgerState
            Must be the state the plan was made for. Undo brings that state back, so a resolution
            is valid again after the undo of its own commit.

        Returns
        -------
        LedgerState
            The extended state, or ``state`` itself when there are no records.

        Raises
        ------
        StalePlanError
            If ``state`` is not the plan's base state.
        """
        if state is not self.base:
            raise StalePlanError("the ledger changed since this import was planned; plan it again")
        return self.subject.apply(state, self.records) if self.records else state


@dataclass(frozen=True)
class Plan(Generic[R]):
    """What a batch would do to a state, before anything is decided or applied.

    Attributes
    ----------
    subject : Subject
        The subject the plan was made for; it applies the records.
    fresh : tuple[Placed[R], ...]
        Records not suspected of being duplicates, in source order.
    known : tuple[Known[R], ...]
        Items whose identity the ledger already has.
    suspected : tuple[SuspectedRun[R], ...]
        Quarantined runs, in source order.
    problems : tuple[Problem, ...]
        Unreadable parts of the source plus items the planner rejected.
    notes : tuple[str, ...]
        Decisions to confirm.
    """

    subject: Subject[Any, R]
    base: LedgerState
    fresh: tuple[Placed[R], ...]
    known: tuple[Known[R], ...] = ()
    suspected: tuple[SuspectedRun[R], ...] = ()
    problems: tuple[Problem, ...] = ()
    notes: tuple[str, ...] = ()

    def is_current(self, state: LedgerState) -> bool:
        """Whether ``state`` is the state this plan was made for (so a verdict can be applied to it)."""
        return state is self.base

    @property
    def needs_decision(self) -> bool:
        """Whether any run is quarantined and waiting for the user."""
        return bool(self.suspected)

    def verdict(self, v: Optional[Verdict] = None, label: str = "") -> Resolution[R]:
        """Apply the user's decision, producing the change to preview or commit.

        Parameters
        ----------
        v : Verdict, optional
            Which quarantined runs to release. Default: release none.
        label : str, optional
            History label. Default: ``"Import N <noun>"``.

        Returns
        -------
        Resolution[R]
            A ``LedgerState -> LedgerState`` change with ``label`` and ``report``; it raises
            ``StalePlanError`` when applied to any state but the plan's own. Problems never block
            it: they are reported, and the rows involved are simply not part of the change.

        Raises
        ------
        ValueError
            If ``v`` names a run that is not in this plan.
        """
        verdict = v if v is not None else Verdict()
        runs = {run.start: run for run in self.suspected}
        unknown = verdict.keep - runs.keys()
        if unknown:
            raise ValueError(f"verdict names runs that are not in this plan: {sorted(unknown)}")

        released = [p for start in sorted(verdict.keep) for p in runs[start].placed]
        placed = sorted((*self.fresh, *released), key=lambda p: p.position)
        records = tuple(p.record for p in placed)
        held_back = sum(len(run) for start, run in runs.items() if start not in verdict.keep)
        report = Report(len(records), len(self.known), held_back, sum(k.differs for k in self.known),
                        self.problems, self.notes)
        return Resolution(self.subject, self.base, records, label or f"Import {len(records)} {self.subject.noun}", report)


class _Decision(NamedTuple, Generic[R]):
    """How the planner sees one item: ``new``, ``known`` (by identity) or ``matched`` (by fingerprint)."""

    kind: str
    record: R
    ledger_id: Optional[Hashable]
    differs: bool = False


def plan_batch(subject: Subject[T, R], state: LedgerState, batch: Batch[T]) -> Plan[R]:
    """Decide which items of a batch are new, certainly known, or suspected re-imports.

    Items inside one batch are never duplicates of each other, except by identity: an id that
    repeats within a batch is a problem and the repeats are rejected. Items with an identity are
    decided by it alone (known or new). Items without one are matched on their fingerprint against
    the ledger, each ledger record matching at most one item, and a run of at least
    ``subject.min_run`` adjacent matches is quarantined. Shorter matches are coincidences.

    Parameters
    ----------
    subject : Subject[T, R]
        Says how to build and match records.
    state : LedgerState
        The current ledger; read only.
    batch : Batch[T]
        Items in source order; adjacency means adjacency in this order.

    Returns
    -------
    Plan[R]
        The classification, with the batch's problems and notes carried over.

    Raises
    ------
    LookupError
        If the subject's target is not in ``state``.
    """
    subject.check(state)
    problems = list(batch.problems)

    by_identity: dict[Hashable, tuple[Hashable, R]] = {}
    available: dict[Hashable, list[Hashable]] = defaultdict(list)
    for ledger_id, record in subject.existing(state):
        identity = subject.identity(record)
        if identity is not None:
            by_identity[identity] = (ledger_id, record)
        available[subject.fingerprint(record)].append(ledger_id)

    seen: set[Hashable] = set()
    decided: list[Optional[_Decision[R]]] = []  # None marks a rejected item
    for index, record in enumerate(subject.build_all(state, batch.items)):
        identity = subject.identity(record)
        if identity is None:
            candidates = available.get(subject.fingerprint(record))
            decided.append(_Decision("matched" if candidates else "new", record, candidates.pop() if candidates else None))
        elif identity in seen:
            problems.append(Problem(batch.origin(index), None, str(identity),
                                    "id appears more than once in the source; repeat rejected"))
            decided.append(None)
        else:
            seen.add(identity)
            if identity in by_identity:
                ledger_id, stored = by_identity[identity]
                decided.append(_Decision("known", record, ledger_id, subject.content(stored) != subject.content(record)))
            else:
                decided.append(_Decision("new", record, None))

    fresh: list[Placed[R]] = []
    known: list[Known[R]] = []
    suspected: list[SuspectedRun[R]] = []
    min_run = subject.min_run
    position = 0
    while position < len(decided):
        entry = decided[position]
        if entry is None:
            position += 1
        elif entry.kind == "known":
            known.append(Known(position, entry.record, entry.ledger_id, entry.differs))
            position += 1
        elif entry.kind == "matched" and min_run is not None:
            end = position
            while end < len(decided) and (e := decided[end]) is not None and e.kind == "matched":
                end += 1
            if end - position >= min_run:
                run = [(i, decided[i]) for i in range(position, end)]
                suspected.append(SuspectedRun(
                    position,
                    tuple(Placed(i, d.record) for i, d in run if d is not None),
                    tuple(d.ledger_id for _, d in run if d is not None),
                ))
                position = end
            else:
                # A short stretch is ordinary new data, however it matched.
                fresh.append(Placed(position, entry.record))
                position += 1
        else:
            fresh.append(Placed(position, entry.record))
            position += 1
    return Plan(subject, state, tuple(fresh), tuple(known), tuple(suspected), tuple(problems), batch.notes)


# --- import / export -------------------------------------------------------------------------------

@dataclass(frozen=True)
class Import(Generic[T, R]):
    """Reads a source in some format and plans it against a ledger, as one operation."""

    subject: Subject[T, R]
    format: Format[T]

    def prepare(self, state: LedgerState, source: Path) -> Plan[R]:
        """Read ``source`` and plan it.

        Parameters
        ----------
        state : LedgerState
            The current ledger; read only.
        source : Path
            The file to read.

        Returns
        -------
        Plan[R]
            Ready for ``plan.verdict(...)``; unreadable parts of the file are in ``plan.problems``.
        """
        return plan_batch(self.subject, state, self.format.read(source))

    def prepare_batch(self, state: LedgerState, batch: Batch[T]) -> Plan[R]:
        """Plan a batch that was already read (pasted data, a test, another pipeline)."""
        return plan_batch(self.subject, state, batch)


@dataclass(frozen=True)
class ExportResult:
    """What an export did.

    Attributes
    ----------
    written : int
        How many records were written.
    notes : tuple[str, ...]
        What the format could not hold and left out.
    """

    written: int
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class Export(Generic[T, R]):
    """Selects records of a subject and writes them in some format, the mirror of ``Import``."""

    subject: Subject[T, R]
    format: Format[T]

    def run(self, state: LedgerState, sink: Path, where: Optional[Callable[[R], bool]] = None) -> ExportResult:
        """Write the subject's records to ``sink``.

        Parameters
        ----------
        state : LedgerState
            The ledger to read; never modified.
        sink : Path
            The file to write, replaced if it exists.
        where : callable, optional
            Keeps only the records for which it returns true.

        Returns
        -------
        ExportResult
            How many records were written, and what the format could not hold.
        """
        self.subject.check(state)
        items = [self.subject.to_item(state, record) for record in self.subject.select(state, where)]
        return ExportResult(len(items), tuple(self.format.write(sink, items)))


__all__ = [
    "Batch", "Location", "Export", "ExportResult", "Format", "Import", "Known", "Placed", "Plan", "Problem", "Report",
    "Resolution", "StalePlanError", "Subject", "SuspectedRun", "Verdict", "plan_batch",
]
