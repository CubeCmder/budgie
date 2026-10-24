"""Strict date parsing and column-level format inference for CSV imports.

Why not ``dateparser``
----------------------
``dateparser.parse`` is built for free text. For a bank file that is the wrong tool:
it silently picks day/month order from a locale guess, ignores any format you give it,
accepts relative words ("yesterday"), fills missing parts from today's date, and costs
about a millisecond per call. Here every date either parses unambiguously or raises.

Design
------
* ``infer_date_format`` looks at a whole **column** and returns a single ``strptime``
  format, because only the column can resolve ``03/04/2025``: one value of ``25/03/2025``
  elsewhere proves day-first. It reports *how* it decided and never guesses silently.
* ``parse_date`` parses one cell with that format. Without a format it still refuses to
  guess: an order-ambiguous value such as ``03/04/2025`` raises ``AmbiguousDateError``.
* The time of day is handled separately from the date, so the stored format stays a clean
  date-only string like ``%d/%m/%Y`` that can be saved per account.

Standard library only. Month names are English (``strptime`` uses the C locale).
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum
from typing import Optional

__all__ = [
    "AmbiguousDateError",
    "CANDIDATE_FORMATS",
    "DateFormatConfidence",
    "DateFormatGuess",
    "infer_date_format",
    "parse_date",
]


class AmbiguousDateError(ValueError):
    """A numeric date whose day/month order cannot be determined from the value alone."""


# ---------------------------------------------------------------------------
# Candidate formats
# ---------------------------------------------------------------------------

# Year first: the order is always year, month, day, so these are never ambiguous.
_YEAR_FIRST = ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d", "%Y%m%d")

# Month names: unambiguous because the month is spelled out.
_NAMED = (
    "%d %b %Y", "%d %B %Y", "%b %d, %Y", "%B %d, %Y", "%b %d %Y", "%B %d %Y",
    "%d-%b-%Y", "%d-%b-%y", "%d %b %y", "%d/%b/%Y", "%b %d, %y",
)

# Year last, numeric: day-first and month-first both exist, so a column must decide.
_YEAR_LAST = tuple(
    f"{first}{sep}{second}{sep}{year}"
    for sep in "/-."
    for first, second in (("%d", "%m"), ("%m", "%d"))
    for year in ("%Y", "%y")
)

#: Every date-only format ``infer_date_format`` will consider, in tie-break order.
CANDIDATE_FORMATS: tuple[str, ...] = _YEAR_FIRST + _NAMED + _YEAR_LAST

# Some banks print a period after an abbreviated month ("19 Jan. 2026") and "Sept" for September, neither of
# which strptime accepts. Only a period right after a letter goes, so "2025.03.04" and "4.3.2025" are untouched.
_DOT_AFTER_LETTER = re.compile(r"(?<=[A-Za-z])\.")
_SEPT = re.compile(r"\bSept\b", re.IGNORECASE)

_NUMERIC_YEAR_LAST = re.compile(r"(\d{1,2})([/.\-])(\d{1,2})\2(\d{4}|\d{2})")
_HAS_TIME_DIRECTIVE = re.compile(r"%[HIMSpfzZ]")

# date text, then an optional time (with an optional zone that is discarded). The lazy date
# group makes the *shortest* date whose remainder is exactly an optional time win.
_TIME_TAIL = re.compile(
    r"""^(?P<date>.*?)
        (?:[T\s]+(?P<time>\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:\s*[AaPp]\.?[Mm]\.?)?)
           (?:\s*(?:Z|UTC|[+-]\d{2}:?\d{2}))?)?
        $""",
    re.VERBOSE,
)
_TIME = re.compile(r"(\d{1,2}):(\d{2})(?::(\d{2}))?(?:\.\d+)?(?:\s*([AaPp])\.?[Mm]\.?)?")


# ---------------------------------------------------------------------------
# Parsing one value
# ---------------------------------------------------------------------------


def _split_time(text: str) -> tuple[str, Optional[str]]:
    """Split ``"<date> [<time> [zone]]"`` into its date text and optional time text.

    Parameters
    ----------
    text : str
        A stripped, non-empty cell value.

    Returns
    -------
    tuple[str, str or None]
        The date part, and the ``HH:MM[:SS][ AM/PM]`` part if there is one. Any
        timezone designator is dropped: dates are kept as written by the bank, not converted.
    """
    match = _TIME_TAIL.match(text)
    assert match is not None  # the lazy date group can always absorb the whole string
    return match["date"].strip(), match["time"]


def _apply_time(day: datetime, time_text: str) -> datetime:
    """Return ``day`` with the time of day from ``time_text``.

    Parameters
    ----------
    day : datetime
        A midnight datetime.
    time_text : str
        ``H:MM``, ``HH:MM:SS`` or either followed by AM/PM.

    Returns
    -------
    datetime
        ``day`` at that time.

    Raises
    ------
    ValueError
        If the hour, minute or second is out of range.
    """
    match = _TIME.fullmatch(time_text.strip())
    if match is None:
        raise ValueError(f"Invalid time {time_text!r}")
    hour, minute, second = int(match[1]), int(match[2]), int(match[3] or 0)
    meridiem = match[4]
    if meridiem:
        if not 1 <= hour <= 12:
            raise ValueError(f"Invalid 12-hour time {time_text!r}")
        hour = hour % 12 + (12 if meridiem.lower() == "p" else 0)
    return day.replace(hour=hour, minute=minute, second=second)  # raises ValueError if out of range


def _plain_month_names(text: str) -> str:
    """Spell abbreviated months the way ``strptime`` reads them.

    Parameters
    ----------
    text : str
        The date part of a cell, e.g. ``"19 Jan. 2026"`` or ``"Sept. 5, 2025"``.

    Returns
    -------
    str
        The text without the period after a month abbreviation and with ``Sept`` as ``Sep``
        (``"19 Jan 2026"``, ``"Sep 5, 2025"``). Text without either is returned unchanged.
    """
    return _SEPT.sub("Sep", _DOT_AFTER_LETTER.sub("", text))


def _parse_without_format(date_text: str) -> datetime:
    """Parse a date text that carries its own order, or raise.

    Parameters
    ----------
    date_text : str
        The date part of a cell (no time).

    Returns
    -------
    datetime
        Midnight of the parsed day.

    Raises
    ------
    AmbiguousDateError
        If both leading numbers are 12 or below and differ (``03/04/2025``).
    ValueError
        If the text matches no known shape or is not a real calendar date.
    """
    date_text = _plain_month_names(date_text)
    for fmt in _YEAR_FIRST + _NAMED:
        try:
            return datetime.strptime(date_text, fmt)
        except ValueError:
            continue

    match = _NUMERIC_YEAR_LAST.fullmatch(date_text)
    if match is None:
        raise ValueError(f"Unrecognised date {date_text!r}")

    first, second, year_text = int(match[1]), int(match[3]), match[4]
    if first > 12 >= second:
        day, month = first, second
    elif second > 12 >= first:
        month, day = first, second
    elif first == second:
        day = month = first
    elif first <= 12 and second <= 12:
        raise AmbiguousDateError(
            f"{date_text!r} could be day/month or month/day; pass fmt= or use infer_date_format() on the column."
        )
    else:
        raise ValueError(f"Invalid date {date_text!r}: neither part can be a month")

    year = int(year_text)
    if len(year_text) == 2:
        year += 2000 if year < 69 else 1900  # same pivot as strptime's %y
    return datetime(year, month, day)  # raises ValueError for e.g. 31/02


def parse_date(value: str, *, fmt: Optional[str] = None) -> datetime:
    """Parse one date cell strictly.

    Parameters
    ----------
    value : str
        The raw cell, e.g. ``"2025-03-04"``, ``"4 Mar 2025"``, ``"03/04/2025 14:05"``.
    fmt : str, optional
        A ``strptime`` format, normally from ``infer_date_format``. When given it is
        applied exactly (a time of day after the date is still accepted). When omitted,
        only self-describing dates parse: year-first, month-name, or numeric dates in
        which one part is above 12.

    Returns
    -------
    datetime
        A naive datetime. Midnight when the cell has no time; a timezone designator is
        discarded without converting, so the date stays what the bank printed.

    Raises
    ------
    AmbiguousDateError
        If ``fmt`` is omitted and the order cannot be told from this value (a ``ValueError``).
    ValueError
        If the cell is empty, matches no format, or is not a real calendar date.
    """
    text = value.strip()
    if not text:
        raise ValueError("Empty date")

    # A format that includes time directives owns the whole cell.
    if fmt is not None and _HAS_TIME_DIRECTIVE.search(fmt):
        try:
            return datetime.strptime(text, fmt)
        except ValueError as error:
            raise ValueError(f"Cannot parse date {value!r} with format {fmt!r}") from error

    date_text, time_text = _split_time(text)
    if fmt is None:
        day = _parse_without_format(date_text)
    else:
        try:
            day = datetime.strptime(date_text, fmt)
        except ValueError:
            # The format may not spell the period a bank prints after a month ("%d %b %Y" for "19 Jan. 2026").
            try:
                day = datetime.strptime(_plain_month_names(date_text), fmt)
            except ValueError as error:
                raise ValueError(f"Cannot parse date {value!r} with format {fmt!r}") from error

    return _apply_time(day, time_text) if time_text else day


# ---------------------------------------------------------------------------
# Inferring a column's format
# ---------------------------------------------------------------------------


class DateFormatConfidence(str, Enum):
    """How a column's date format was decided."""

    CERTAIN = "certain"      # exactly one format fits every sampled value
    INFERRED = "inferred"    # several fit; the data itself clearly favours one
    ASSUMED = "assumed"      # several fit and the data is silent; the caller's preference decided
    AMBIGUOUS = "ambiguous"  # several fit and nothing decides; the caller must choose
    NONE = "none"            # no known format fits


@dataclass(frozen=True)
class DateFormatGuess:
    """Result of ``infer_date_format``.

    Attributes
    ----------
    fmt : str or None
        The chosen date-only ``strptime`` format, or ``None`` when ambiguous or nothing fits.
    confidence : DateFormatConfidence
        How ``fmt`` was decided. Only ``CERTAIN`` is proof; surface ``INFERRED`` and
        ``ASSUMED`` to the user for confirmation.
    candidates : tuple[str, ...]
        The distinct readings that fit every sampled value (one representative format
        each). More than one means the column is order-ambiguous.
    reason : str
        A human-readable explanation, suitable for an import wizard.
    sampled : int
        How many values were examined.
    unparsed : int
        How many sampled values the chosen format could not parse (within ``tolerate``).
    """

    fmt: Optional[str]
    confidence: DateFormatConfidence
    candidates: tuple[str, ...]
    reason: str
    sampled: int
    unparsed: int = 0

    @property
    def is_usable(self) -> bool:
        """True when a format was chosen."""
        return self.fmt is not None


def _even_sample(items: list[str], size: int) -> list[str]:
    """Pick ``size`` items spread evenly across ``items``, keeping order and both endpoints."""
    if len(items) <= size:
        return items
    last = len(items) - 1
    return [items[round(i * last / (size - 1))] for i in range(size)]


def _is_sorted(days: list[datetime]) -> bool:
    """True when ``days`` is non-decreasing or non-increasing (bank exports are date-ordered)."""
    return all(a <= b for a, b in zip(days, days[1:])) or all(a >= b for a, b in zip(days, days[1:]))


def _span(days: list[datetime]) -> timedelta:
    """Distance between the earliest and latest date (zero for an empty list)."""
    return max(days) - min(days) if days else timedelta(0)


def infer_date_format(
    values: Iterable[str],
    *,
    prefer_day_first: Optional[bool] = None,
    sample_size: int = 300,
    tolerate: int = 0,
) -> DateFormatGuess:
    """Infer one date format for a whole column.

    Every candidate format is tested against a sample of the column. A numeric column
    such as ``03/04/2025`` fits both day-first and month-first until some value (say
    ``25/03/2025``) rules one out. If several readings survive, the column's own shape
    is used as evidence, because a bank export is ordered by date:

    1. exactly one reading yields dates in sorted order -> that one (``INFERRED``);
    2. otherwise one reading gives a date range at least three times tighter -> that one
       (``INFERRED``);
    3. otherwise ``prefer_day_first`` decides (``ASSUMED``);
    4. otherwise the result is ``AMBIGUOUS`` and the caller must ask.

    Parameters
    ----------
    values : Iterable[str]
        The raw cells of the date column, in file order. Blank cells are ignored, and any
        time of day is stripped before testing.
    prefer_day_first : bool, optional
        Tie-breaker used only when the data cannot decide, e.g. from the account's
        or user's locale. ``None`` leaves such columns ``AMBIGUOUS``.
    sample_size : int, default 300
        Maximum values examined, spread evenly over the column (both ends included).
    tolerate : int, default 0
        Sampled values allowed to fail a format, for files with a stray footer row.

    Returns
    -------
    DateFormatGuess
        The chosen format (or ``None``), how it was decided, and the surviving candidates.
    """
    texts = [_plain_month_names(_split_time(cell.strip())[0]) for cell in values if cell and cell.strip()]
    if not texts:
        return DateFormatGuess(None, DateFormatConfidence.NONE, (), "no values to inspect", 0)
    sample = _even_sample(texts, sample_size)

    # Parse the sample under every candidate; a candidate dies as soon as it exceeds `tolerate`.
    readings: dict[str, list[Optional[datetime]]] = {}
    failures: dict[str, int] = {}
    for fmt in CANDIDATE_FORMATS:
        parsed: list[Optional[datetime]] = []
        failed = 0
        for text in sample:
            try:
                parsed.append(datetime.strptime(text, fmt))
            except ValueError:
                parsed.append(None)
                failed += 1
                if failed > tolerate:
                    break
        else:
            readings[fmt] = parsed
            failures[fmt] = failed

    if not readings:
        return DateFormatGuess(
            None, DateFormatConfidence.NONE, (),
            f"no known date format fits (for example {sample[0]!r})", len(sample),
        )

    # Formats that read every value identically (e.g. %b and %B on "May") are one reading.
    groups: dict[tuple[Optional[datetime], ...], str] = {}
    for fmt, parsed in readings.items():
        groups.setdefault(tuple(parsed), fmt)
    reps = tuple(groups.values())

    if len(reps) == 1:
        return DateFormatGuess(
            reps[0], DateFormatConfidence.CERTAIN, reps,
            f"{reps[0]} is the only known format that fits", len(sample), failures[reps[0]],
        )

    def guess(fmt: str, confidence: DateFormatConfidence, reason: str) -> DateFormatGuess:
        return DateFormatGuess(fmt, confidence, reps, reason, len(sample), failures[fmt])

    # Several readings fit every value: let the shape of the column decide.
    days = {fmt: [d for d in readings[fmt] if d is not None] for fmt in reps}
    ordered = [fmt for fmt in reps if _is_sorted(days[fmt])]
    if len(ordered) == 1:
        return guess(ordered[0], DateFormatConfidence.INFERRED, f"only {ordered[0]} gives dates in sorted order")

    by_span = sorted(reps, key=lambda fmt: _span(days[fmt]))
    best, runner_up = by_span[0], by_span[1]
    # A tie (e.g. a single value, where every reading has a zero-day span) is not evidence.
    if _span(days[runner_up]) > _span(days[best]) and _span(days[best]) * 3 <= _span(days[runner_up]):
        return guess(best, DateFormatConfidence.INFERRED, f"{best} gives a much tighter date range")

    if prefer_day_first is not None:
        wanted = "%d" if prefer_day_first else "%m"
        preferred = [fmt for fmt in reps if fmt.startswith(wanted)]
        if preferred:
            return guess(preferred[0], DateFormatConfidence.ASSUMED,
                         f"day/month order is ambiguous; assumed {'day' if prefer_day_first else 'month'}-first")

    return DateFormatGuess(
        None, DateFormatConfidence.AMBIGUOUS, reps,
        "day/month order is ambiguous in this column; choose one of the candidates", len(sample),
    )
