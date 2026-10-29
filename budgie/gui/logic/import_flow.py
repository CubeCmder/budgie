"""
budgie/gui/logic/import_flow.py

The logic behind the import wizard, without any Qt: read a statement under a column layout, plan it
against the ledger, and describe the result row by row for the preview table.

Kept apart from the dialog so it can be tested on plain files.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from budgie.ledger.ids import AccountId
from budgie.interchange.core import Batch, Plan, Problem
from budgie.interchange import Import
from budgie.interchange.formats.csv_format import CsvFormat
from budgie.interchange.subjects.transactions import TransactionSubject
from budgie.readers import csv_data_parser
from budgie.readers.parsed import AmbiguousDateFormatError, ColumnMapping, MappingError, ParsedTransaction
from budgie.ledger.records.account import SignConvention
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.state import LedgerState

#: What the preview says about a row.
NEW, KNOWN, HELD, PROBLEM = "new", "already imported", "held back", "problem"


@dataclass(frozen=True)
class PreviewRow:
    """One line of the preview table.

    Attributes
    ----------
    line : int or None
        The line of the file the row is on (``None`` when unknown).
    date, description, merchant : str
        The row as it would be stored (a date as ``YYYY-MM-DD``); for a problem row, what could be told
        of it (the offending value in ``description``).
    amount : float
        The signed amount, after the account's sign convention; 0 for a problem row.
    status : str
        ``NEW``, ``KNOWN``, ``HELD`` or ``PROBLEM``.
    detail : str
        For a problem row, what is wrong with it; otherwise empty.
    """

    line: Optional[int]
    date: str
    description: str
    merchant: str
    amount: float
    status: str
    detail: str = ""


@dataclass(frozen=True)
class DraftPreview:
    """What reading a file under one layout and plan would do.

    Attributes
    ----------
    plan : Plan or None
        The plan against the ledger; ``None`` when the file cannot be read under this layout.
    rows : tuple[PreviewRow, ...]
        Every row and problem of the file in file order (the dialog shows the first ones).
    error : str
        Why the file cannot be read (empty when it can).
    date_candidates : tuple[str, ...]
        When the day/month order of the dates is ambiguous: the formats that fit, to choose from.
    notes : tuple[str, ...]
        Decisions the reader wants confirmed (an inferred date format, a skipped preamble).
    """

    plan: Optional[Plan[TransactionRecord]]
    rows: tuple[PreviewRow, ...] = ()
    error: str = ""
    date_candidates: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()

    @property
    def total(self) -> int:
        """Rows and problems of the file."""
        return len(self.rows)

    def count(self, status: str) -> int:
        """How many rows have this status."""
        return sum(1 for row in self.rows if row.status == status)

    @property
    def importable(self) -> bool:
        """Whether Continue makes sense: there is something to add, or held-back rows the user may release."""
        return self.plan is not None and bool(self.plan.fresh or self.plan.suspected)


def read_headers(path: Path, delimiter: Optional[str] = None) -> tuple[list[str], str]:
    """Read the header row of a CSV file.

    Parameters
    ----------
    path : Path
        The file.
    delimiter : str, optional
        The delimiter; detected when omitted.

    Returns
    -------
    tuple[list[str], str]
        The column names and the delimiter used.

    Raises
    ------
    ValueError
        If the file cannot be read as a table, or has no header row. (``OSError`` for an unreadable file.)
    """
    data = csv_data_parser.parse(str(path), delimiter=delimiter)
    if not data.header:
        raise ValueError("The file has no header row.")
    return data.header, data.delimiter


def _problem_row(problem: Problem) -> PreviewRow:
    """The preview row of an unreadable part of the file."""
    line = problem.where if isinstance(problem.where, int) else None
    field = f"{problem.field}: " if problem.field else ""
    return PreviewRow(line, "", problem.value, "", 0.0, PROBLEM, f"{field}{problem.message}")


def build_preview(
    state: LedgerState,
    account_id: AccountId,
    path: Path,
    layout: ColumnMapping,
    delimiter: Optional[str] = None,
    sign: Optional[SignConvention] = None,
) -> DraftPreview:
    """Read ``path`` under ``layout`` and plan it into the account.

    Parameters
    ----------
    state : LedgerState
        The ledger to plan against.
    account_id : AccountId
        The account the transactions would go to; it must be in ``state``.
    path : Path
        The statement file.
    layout : ColumnMapping
        Which column holds which field.
    delimiter : str, optional
        The delimiter; detected when omitted.
    sign : SignConvention, optional
        How the file writes expenses; the account's own convention when omitted.

    Returns
    -------
    DraftPreview
        The plan and the rows. A file that cannot be read under this layout (wrong column names,
        ambiguous date order, no header) gives an ``error`` and no plan, never an exception.
    """
    fmt = CsvFormat(layout, delimiter)
    try:
        batch = fmt.read(path)
    except AmbiguousDateFormatError as error:
        return DraftPreview(None, error=str(error), date_candidates=error.candidates)
    except (MappingError, ValueError, LookupError, OSError) as error:
        return DraftPreview(None, error=str(error))

    plan = Import(TransactionSubject(account_id, sign), fmt).prepare_batch(state, batch)
    return DraftPreview(plan, _rows(batch, plan), notes=plan.notes)


def _rows(batch: Batch[ParsedTransaction], plan: Plan[TransactionRecord]) -> tuple[PreviewRow, ...]:
    """Describe every item and problem of a planned batch, in file order."""
    status: dict[int, tuple[str, TransactionRecord]] = {}
    for placed in plan.fresh:
        status[placed.position] = (NEW, placed.record)
    for known in plan.known:
        status[known.position] = (KNOWN, known.record)
    for run in plan.suspected:
        for placed in run.placed:
            status[placed.position] = (HELD, placed.record)

    rows: list[PreviewRow] = []
    for position, item in enumerate(batch.items):
        line = batch.origin(position)
        line = line if isinstance(line, int) else None
        if position in status:
            kind, record = status[position]
            rows.append(PreviewRow(line, record.date.strftime("%Y-%m-%d"), record.description, record.merchant,
                                   float(record.amount), kind))
        else:   # the planner rejected it: its reason is among the plan's problems
            rows.append(PreviewRow(line, item.date.strftime("%Y-%m-%d"), item.description, item.merchant,
                                   float(item.amount), PROBLEM, "not imported"))
    # Problems of the file itself (unreadable rows) have no item; the planner's own are already shown above.
    rows.extend(_problem_row(p) for p in batch.problems)
    rows.sort(key=lambda r: (r.line is None, r.line or 0))
    return tuple(rows)


__all__ = ["DraftPreview", "HELD", "KNOWN", "NEW", "PROBLEM", "PreviewRow", "build_preview", "read_headers"]
