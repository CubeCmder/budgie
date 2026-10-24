"""CSV transaction reader.

Pipeline: ``csv_data_parser`` turns a file into rows (with physical line numbers), a
``ColumnMapping`` picks the fields, the date format is decided once for the whole column, and each
row becomes a ``ParsedTransaction``. Nothing here knows about accounts, sign conventions or the
ledger state: the output is plain parsed values for a later stage to turn into records.

Two entry points share one implementation:

* ``read_csv_transactions`` returns a ``ParseResult`` and, by default, keeps going past bad rows,
  collecting a ``RowError`` (with its line number) for each.
* ``parse_csv_transactions`` is the strict form: it returns just the transactions and raises
  ``CSVRowError`` at the first bad row.
"""
from __future__ import annotations

from collections.abc import Sequence
from typing import Optional

from budgie.readers import csv_data_parser
from budgie.readers.dates import DateFormatConfidence, DateFormatGuess, infer_date_format, parse_date
from budgie.readers.parsed import (
    AmbiguousDateFormatError,
    ColumnMapping,
    CSVRowError,
    ParsedTransaction,
    ParseResult,
    RowError,
    RowShapeError,
)
from budgie.readers.utils import parse_money

# Share of date cells (at least one) a footer or stray row may break before the column is declared unusable.
_DATE_TOLERANCE_SHARE = 20


def _resolve_date_format(
    dates: list[str], mapping: ColumnMapping, override: Optional[str]
) -> tuple[Optional[str], Optional[DateFormatGuess], list[str]]:
    """Decide the date format of a column and say how confident the decision is.

    Parameters
    ----------
    dates : list[str]
        The raw date cells of every structurally valid row, in file order.
    mapping : ColumnMapping
        Supplies ``date_format`` and ``prefer_day_first``.
    override : str, optional
        A caller-supplied ``strptime`` format; wins over the mapping and skips inference.

    Returns
    -------
    tuple[str or None, DateFormatGuess or None, list[str]]
        The format to parse with (``None`` means "parse each cell on its own"), the inference
        result (``None`` when a format was given), and warnings to show the user.

    Raises
    ------
    AmbiguousDateFormatError
        If several formats fit and nothing decides (e.g. only ``03/04/2025``-style dates).
    """
    explicit = override or mapping.date_format
    if explicit:
        return explicit, None, []

    cells = [cell for cell in dates if cell.strip()]
    if not cells:
        return None, None, []

    guess = infer_date_format(cells, prefer_day_first=mapping.prefer_day_first)
    if guess.confidence is DateFormatConfidence.NONE:
        # One footer or stray row must not make the whole column unreadable: retry with some slack.
        tolerance = max(1, min(len(cells), 300) // _DATE_TOLERANCE_SHARE)
        retry = infer_date_format(cells, prefer_day_first=mapping.prefer_day_first, tolerate=tolerance)
        if retry.confidence is not DateFormatConfidence.NONE:
            guess = retry

    warnings: list[str] = []
    if guess.confidence is DateFormatConfidence.AMBIGUOUS:
        raise AmbiguousDateFormatError(
            f"The date column is ambiguous between {', '.join(guess.candidates)}. "
            "Set date_format on the mapping, or prefer_day_first to break ties.",
            guess.candidates,
        )
    if guess.confidence in (DateFormatConfidence.INFERRED, DateFormatConfidence.ASSUMED):
        warnings.append(
            f"Date format {guess.fmt} was {guess.confidence.value} ({guess.reason}); "
            "confirm it, or set date_format on the mapping."
        )
    if guess.confidence is DateFormatConfidence.NONE:
        warnings.append(
            "No single date format fits the date column; each cell is parsed on its own, "
            "so ambiguous or unusual dates will be reported as errors."
        )
        return None, guess, warnings
    if guess.unparsed:
        warnings.append(f"{guess.unparsed} date cell(s) did not match {guess.fmt}; they are reported as errors.")
    return guess.fmt, guess, warnings


def read_csv_transactions(
    path: str,
    column_mapping: ColumnMapping,
    has_header: Optional[bool] = None,
    header: Optional[Sequence[str]] = None,
    delimiter: Optional[str] = None,
    encoding: Optional[str] = None,
    date_format: Optional[str] = None,
    *,
    strict: bool = False,
) -> ParseResult:
    """Read a CSV file of transactions, reporting what worked and what did not.

    Parameters
    ----------
    path : str
        The file to read.
    column_mapping : ColumnMapping
        Which column holds which field, and how to read dates and amounts.
    has_header : bool, optional
        Whether the file has a header row. ``None`` decides by heuristic.
    header : Sequence[str], optional
        Column names to use instead of the file's header (for header-less files).
    delimiter : str, optional
        The delimiter. ``None`` detects it.
    encoding : str, optional
        The encoding. ``None`` tries UTF-8 (BOM or not) and falls back to Windows-1252.
    date_format : str, optional
        A ``strptime`` date format that overrides ``column_mapping.date_format`` and skips inference.
    strict : bool, default False
        If true, raise ``CSVRowError`` at the first bad row instead of collecting it.

    Returns
    -------
    ParseResult
        The parsed rows in file order, the ``RowError`` for each bad row (each with its physical
        line number), warnings for decisions worth confirming, and what was detected.

    Raises
    ------
    FileNotFoundError, LookupError, ValueError
        For an unreadable file (see ``csv_data_parser.parse``).
    TypeError
        If ``column_mapping`` is not a ``ColumnMapping``.
    MissingHeaderError
        If there is no header row and no ``header`` was given.
    MappingError
        If the mapping does not fit the header.
    AmbiguousDateFormatError
        If the date column's day/month order cannot be determined.
    CSVRowError
        In strict mode, for the first bad row.
    """
    parsed = csv_data_parser.parse(path, has_header, delimiter, encoding)

    if not isinstance(column_mapping, ColumnMapping):
        raise TypeError(f"column_mapping must be a ColumnMapping, not {type(column_mapping).__name__}")

    columns: Optional[Sequence[str]] = header or parsed.header
    if columns is None:
        raise csv_data_parser.MissingHeaderError(
            "The file has no header row. Pass header=[...] with the column names, or has_header=True."
        )

    # Raises MappingError listing every mapped column that is missing or ambiguous.
    solver = column_mapping.resolver(columns)

    errors: list[RowError] = []

    def fail(error: RowError) -> None:
        if strict:
            raise CSVRowError(error)
        errors.append(error)

    # Map columns to values; rows too short for a mapped column are reported, blank rows ignored.
    mapped: list[tuple[int, Sequence[str], dict[str, str]]] = []
    skipped_blank = 0
    for line, row in zip(parsed.data_lines, parsed.data):
        if not any(cell.strip() for cell in row):
            skipped_blank += 1
            continue
        try:
            mapped.append((line, row, solver(row)))
        except RowShapeError as error:
            fail(RowError(line, None, "", str(error)))

    # Decide the date format from the whole column, then parse every row with it.
    date_fmt, guess, warnings = _resolve_date_format([f["date"] for _, _, f in mapped], column_mapping, date_format)
    if parsed.preamble_lines:
        warnings.insert(0, f"Skipped {parsed.preamble_lines} leading line(s) before the table.")

    transactions: list[ParsedTransaction] = []
    for line, cells, fields in mapped:
        row_errors: list[RowError] = []
        date = amount = None
        try:
            date = parse_date(fields["date"], fmt=date_fmt)
        except ValueError as error:
            row_errors.append(RowError(line, column_mapping.date, fields["date"], str(error)))
        try:
            amount = parse_money(fields["amount"], decimal=column_mapping.decimal_separator)
        except ValueError as error:
            row_errors.append(RowError(line, column_mapping.amount, fields["amount"], str(error)))

        if row_errors or date is None or amount is None:
            for problem in row_errors:
                fail(problem)
            continue

        transactions.append(ParsedTransaction(
            date=date,
            amount=amount,
            description=fields["description"],
            merchant=fields["merchant"],
            notes=fields["notes"],
            ext_id=fields["ext_id"].strip(),
            raw_row=cells,
            line=line,
        ))

    return ParseResult(
        transactions=tuple(transactions),
        errors=tuple(errors),
        warnings=tuple(warnings),
        date_format=guess,
        delimiter=parsed.delimiter,
        encoding=parsed.encoding,
        skipped_blank=skipped_blank,
    )


def parse_csv_transactions(
    path: str,
    column_mapping: ColumnMapping,
    has_header: Optional[bool] = None,
    header: Optional[Sequence[str]] = None,
    delimiter: Optional[str] = None,
    encoding: Optional[str] = None,
    date_format: Optional[str] = None,
) -> tuple[ParsedTransaction, ...]:
    """Read a CSV file of transactions, failing on the first bad row.

    The strict counterpart of ``read_csv_transactions``; see it for the parameters.

    Returns
    -------
    tuple[ParsedTransaction, ...]
        Every row, in file order.

    Raises
    ------
    CSVRowError
        For the first bad row; its message includes the line number and column.
    """
    return read_csv_transactions(
        path, column_mapping, has_header, header, delimiter, encoding, date_format, strict=True
    ).transactions
