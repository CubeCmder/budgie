"""Value types shared by the transaction readers: the column mapping, parsed rows and results."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Callable, Optional

from budgie.readers.dates import DateFormatGuess

__all__ = [
    "AmbiguousDateFormatError",
    "ColumnMapping",
    "CSVRowError",
    "MappingError",
    "ParseResult",
    "ParsedTransaction",
    "RowError",
    "RowShapeError",
]


class MappingError(ValueError):
    """The column mapping does not fit the file's header."""


class RowShapeError(ValueError):
    """A data row is too short to contain a mapped column."""


class AmbiguousDateFormatError(ValueError):
    """A date column fits several formats and nothing decides between them.

    Attributes
    ----------
    candidates : tuple[str, ...]
        The ``strptime`` formats that fit every value, to offer the user.
    """

    def __init__(self, message: str, candidates: tuple[str, ...] = ()) -> None:
        super().__init__(message)
        self.candidates = candidates


_FIELDS = ("date", "amount", "description", "merchant", "ext_id", "notes")


def _normalise_name(name: str) -> str:
    """Normalise a column name for matching: drop a BOM, collapse whitespace, ignore case."""
    return " ".join(name.replace("\ufeff", "").split()).casefold()


@dataclass(frozen=True)
class ColumnMapping:
    """Which CSV column holds which transaction field, plus how to read the values.

    Column names are matched ignoring case, surrounding and repeated whitespace, and a BOM.
    A mapped column that is missing from the file (or appears twice) is an error: a typo
    is never silently treated as an empty column.

    Attributes
    ----------
    date, amount, description : str
        Required columns.
    merchant, notes : str, optional
        Optional columns. ``None`` means "not mapped"; a name that is absent from the file is an error.
    ext_id : str, optional
        A bank-supplied transaction reference, kept so imports can be made idempotent.
    date_format : str, optional
        A ``strptime`` date format. When set, the date column is not inferred.
    prefer_day_first : bool, optional
        Tie-breaker used only when the dates themselves cannot say day/month order.
    decimal_separator : {".", ","}, optional
        The file's decimal separator. ``None`` infers it per cell (see ``parse_money``).
    """

    date: str
    amount: str
    description: str
    merchant: Optional[str] = None
    ext_id: Optional[str] = None  # If an id is provided externally, store it
    notes: Optional[str] = None
    date_format: Optional[str] = None
    prefer_day_first: Optional[bool] = None
    decimal_separator: Optional[str] = None

    def resolver(self, header: Sequence[str]) -> Callable[[Sequence[str]], dict[str, str]]:
        """Validate this mapping against a header and return a row-to-fields function.

        Parameters
        ----------
        header : Sequence[str]
            The file's column names.

        Returns
        -------
        Callable[[Sequence[str]], dict[str, str]]
            Maps one data row to ``{"date", "amount", "description", "merchant", "ext_id",
            "notes"}``. Unmapped optional fields are ``""``. The function raises
            ``RowShapeError`` for a row too short to contain a mapped column.

        Raises
        ------
        MappingError
            If any mapped column is missing from the header or matches more than one column
            (a ``ValueError``). The message lists every problem and the available columns.
        """
        normalised = [_normalise_name(h) for h in header]
        positions: dict[str, Optional[int]] = {}
        names: dict[str, str] = {}
        problems: list[str] = []

        for key in _FIELDS:
            wanted = getattr(self, key)
            if wanted is None:
                positions[key] = None
                continue
            hits = [i for i, h in enumerate(normalised) if h == _normalise_name(wanted)]
            if not hits:
                problems.append(f"{key}: column {wanted!r} not found")
            elif len(hits) > 1:
                where = ", ".join(str(h + 1) for h in hits)
                problems.append(f"{key}: column {wanted!r} appears {len(hits)} times (positions {where}); header names must be unique")
            else:
                positions[key], names[key] = hits[0], wanted

        if problems:
            available = [h.replace("\ufeff", "") for h in header]
            raise MappingError(
                "Column mapping does not match the file header:\n  - " + "\n  - ".join(problems)
                + f"\nAvailable columns: {available}"
            )

        fields = tuple(positions.items())

        def solver(data: Sequence[str]) -> dict[str, str]:
            row: dict[str, str] = {}
            for key, position in fields:
                if position is None:
                    row[key] = ""
                elif position < len(data):
                    row[key] = data[position]
                else:
                    raise RowShapeError(
                        f"row has {len(data)} column(s) but {names[key]!r} is at position {position + 1}"
                    )
            return row

        return solver


@dataclass(frozen=True)
class ParsedTransaction:
    """Raw transaction data extracted from one CSV row.

    ``line`` is provenance only (the physical line the row starts on) and is ignored by equality.
    """

    date: datetime
    amount: Decimal
    description: str
    merchant: str
    notes: str
    ext_id: str
    raw_row: Sequence[str]
    line: int = field(default=0, compare=False)


@dataclass(frozen=True)
class RowError:
    """A row that could not be parsed.

    Attributes
    ----------
    line : int
        The physical line number in the file where the row starts.
    column : str or None
        The mapped column that failed, or ``None`` for a whole-row problem.
    value : str
        The offending cell text (empty for whole-row problems).
    message : str
        What was wrong.
    """

    line: int
    column: Optional[str]
    value: str
    message: str

    def __str__(self) -> str:
        where = f"line {self.line}" + (f", column {self.column!r}" if self.column else "")
        return f"{where}: {self.message}" + (f" (value {self.value!r})" if self.value else "")


class CSVRowError(ValueError):
    """Raised in strict mode for the first bad row.

    Attributes
    ----------
    error : RowError
        The structured error, including the line number.
    """

    def __init__(self, error: RowError) -> None:
        super().__init__(str(error))
        self.error = error


@dataclass(frozen=True)
class ParseResult:
    """Everything a CSV read produced, including what went wrong and how it was decided.

    Attributes
    ----------
    transactions : tuple[ParsedTransaction, ...]
        The rows that parsed, in file order.
    errors : tuple[RowError, ...]
        The rows that did not (always empty in strict mode, which raises instead).
    warnings : tuple[str, ...]
        Decisions the user should confirm, such as an inferred date format.
    date_format : DateFormatGuess or None
        How the date format was decided; ``None`` when it came from the mapping or the caller.
    delimiter, encoding : str
        What was detected or used for the file.
    skipped_blank : int
        Rows whose cells were all empty, which are ignored.
    """

    transactions: tuple[ParsedTransaction, ...]
    errors: tuple[RowError, ...] = ()
    warnings: tuple[str, ...] = ()
    date_format: Optional[DateFormatGuess] = None
    delimiter: str = ","
    encoding: str = "utf-8-sig"
    skipped_blank: int = 0

    @property
    def ok(self) -> bool:
        """True when every row parsed."""
        return not self.errors
