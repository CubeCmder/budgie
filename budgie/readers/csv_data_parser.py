import csv
from collections import Counter
from dataclasses import dataclass
from typing import Optional


class MissingHeaderError(ValueError):
    pass


# Delimiter detection looks at this much of the file ...
_SAMPLE_CHARS = 8192
# ... and judges windows of this many non-empty lines.
_SAMPLE_LINES = 10
# A window needs at least this many lines to be trusted (a smaller file is judged whole).
_MIN_WINDOW = 3
# How many leading lines may be skipped as preamble when the first window is inconclusive.
_MAX_PREAMBLE = 15
# How many trailing lines of a window may be dropped as a footer.
_MAX_FOOTER = 2


def _pick_delimiter(window: list[str], candidate_delimiters: str) -> Optional[str]:
    """Pick the one delimiter that appears consistently on every line of a window.

    Parameters
    ----------
    window : list[str]
        Stripped, non-empty lines.
    candidate_delimiters : str
        Each character is a candidate delimiter.

    Returns
    -------
    str or None
        The winning delimiter, or ``None`` when no candidate appears on every line or two candidates tie.
    """
    counts = {d: [line.count(d) for line in window] for d in candidate_delimiters}

    best_delimiter = None
    highest_score = -1
    for d, line_counts in counts.items():
        # A valid delimiter shouldn't completely disappear down the line matching sequence
        if not line_counts or any(c == 0 for c in line_counts):
            continue

        count_frequencies = Counter(line_counts)
        most_common_count, frequency = count_frequencies.most_common(1)[0]

        # Robustness heuristic score = line frequency consistency * occurrences per line
        score = frequency * most_common_count

        if score > highest_score:
            highest_score = score
            best_delimiter = d
        elif score == highest_score:
            best_delimiter = None

    return best_delimiter


def detect_delimiter(file_path: str, candidate_delimiters: str = ",\t;|", *, encoding: str = 'utf-8-sig') -> str:
    """
    Detects the delimiter of a file in a single pass over its initial chunk.
    Looks for the character with the most consistent, non-zero frequency per line.

    A delimiter must appear on every line of the window being judged. Bank exports often start with
    title lines or end with totals that contain no delimiter, so when the first window is
    inconclusive the search is repeated on windows that skip up to a few leading and trailing
    lines. A clean file is always decided by its first window, exactly as before.

    Parameters
    ----------
    file_path : str
        The file to inspect.
    candidate_delimiters : str, default ",\\t;|"
        Each character is a candidate.
    encoding : str, default "utf-8-sig"
        How to decode the sample; undecodable bytes are ignored.

    Returns
    -------
    str
        The detected delimiter.

    Raises
    ------
    ValueError
        If the file has no lines, or no window yields a single clear winner.
    """

    # Peak at the first 8 Kilobytes to preserve I/O memory bounds
    with open(file_path, mode='r', encoding=encoding, errors='ignore') as f:
        sample_chunk = f.read(_SAMPLE_CHARS)

    raw_lines = sample_chunk.splitlines()
    if not raw_lines:
        raise ValueError(f"File {file_path} has no lines.")

    if len(sample_chunk) >= _SAMPLE_CHARS:
        raw_lines = raw_lines[:-1]  # the chunk probably cut the last line in half
    lines = [line.strip() for line in raw_lines if line.strip()]
    if not lines:
        raise ValueError(f"File {file_path} has no valid lines.")

    # Fewest dropped lines first, so a clean file never reaches the fallbacks.
    attempts = sorted(
        ((skip, trim) for skip in range(min(len(lines), _MAX_PREAMBLE + 1)) for trim in range(_MAX_FOOTER + 1)),
        key=lambda attempt: (sum(attempt), attempt[0]),
    )
    minimum = min(_MIN_WINDOW, len(lines))
    for skip, trim in attempts:
        window = lines[skip:skip + _SAMPLE_LINES]
        if trim:
            window = window[:-trim]
        if len(window) < minimum:
            continue
        winner = _pick_delimiter(window, candidate_delimiters)
        if winner is not None:
            return winner

    raise ValueError(f"File {file_path} is malformed.")


def csv_has_header(rows: list[list[str]], sample_size: int = 6) -> tuple[bool, tuple[float, float]]:
    """
    High-performance heuristic header detector for pre-parsed data.
    Accepts a list of rows (list of strings). Evaluates with zero-allocation slicing.

    Parameters
    ----------
    rows : list[list[str]]
        Parsed rows, first row being the header candidate.
    sample_size : int, default 6
        How many rows after the first to examine.

    Returns
    -------
    tuple[bool, tuple[float, float]]
        Whether the first row looks like a header, and the ``(votes_for, votes_against)`` behind it.
        Index with ``[0]`` for the decision: the tuple itself is always truthy.
    """
    if not rows or len(rows) < 2:
        return False, (0, 0)

    first_row = rows[0]
    if not first_row:
        return False, (0, 0)

    num_cols = len(first_row)
    votes_for_header: float = 0
    votes_against_header: float = 0

    # Fast Check: Duplicate cell names are highly unusual for table headers
    if num_cols != len(set(first_row)):
        votes_against_header += 2

    # Cap evaluation range to sample_size to maintain deterministic performance bounds
    max_check = min(len(rows), sample_size + 1)

    # Keep track of average column lengths
    avr_col_lengths = []

    # Use a range index loop to avoid memory allocation from slicing rows[1:max_check]
    for r_idx in range(1, max_check):
        row = rows[r_idx]
        if not row:
            continue

        # Evaluate intersecting columns
        current_cols = min(num_cols, len(row))

        col_lengths = []

        for i in range(current_cols):
            hdr_cell = first_row[i].strip()
            dat_cell = row[i].strip()

            col_lengths.append(len(dat_cell))
            if not dat_cell or not hdr_cell:
                continue

            # 1. Type Divergence (Fast native C-backed checks)
            hdr_is_digit = hdr_cell.isdigit()
            dat_is_digit = dat_cell.isdigit()

            if dat_is_digit and not hdr_is_digit:
                votes_for_header += 3  # Classic indicator: 'Age' vs '25'
            elif hdr_is_digit and not dat_is_digit:
                votes_against_header += 3  # Top cell looks like uniform data row

            # 2. Case Variance (Cheap Text Signatures)
            if hdr_cell.isupper() and dat_cell.islower():
                votes_for_header += 1

        avr_col_lengths.append(col_lengths)

    mean_list = [sum(elements) / len(elements) for elements in zip(*avr_col_lengths)]
    for idx, mean_length in enumerate(mean_list):
        if mean_length == 0:  # the column is empty in every sampled row: no length evidence either way
            continue
        ratio = len(first_row[idx].strip()) / mean_length
        if not (0.5 < ratio < 2):
            votes_for_header += 0.5

    return votes_for_header > votes_against_header, (votes_for_header, votes_against_header)


@dataclass
class CSVData:
    """A parsed CSV file.

    Attributes
    ----------
    header : list[str] or None
        The header row, or ``None`` when the file has none.
    data : tuple[list[str], ...]
        The data rows (non-blank, after any preamble).
    delimiter : str
        The delimiter used.
    data_lines : tuple[int, ...]
        The physical line number each data row starts on, aligned with ``data``.
    header_line : int or None
        The physical line number of the header row.
    encoding : str
        The encoding that decoded the file.
    preamble_lines : int
        How many leading title/metadata rows were skipped before the table.
    """

    header: Optional[list[str]]
    data: tuple[list[str], ...]
    delimiter: str
    data_lines: tuple[int, ...] = ()
    header_line: Optional[int] = None
    encoding: str = 'utf-8-sig'
    preamble_lines: int = 0


def _preamble_length(rows: list[list[str]]) -> int:
    """Count the leading rows that are clearly not part of the table.

    Titles and metadata ("Account Statement", "Account:,1234") have far fewer cells than the
    table below them. A row is preamble only while it has at most half the typical width, so a
    header that is merely one column narrower than its data is never dropped.

    Parameters
    ----------
    rows : list[list[str]]
        All non-blank rows of the file.

    Returns
    -------
    int
        The number of leading rows to skip (0 for an ordinary file).
    """
    if len(rows) < 2:
        return 0
    widths = Counter(len(row) for row in rows[:200])
    typical = max(widths, key=lambda width: (widths[width], width))
    skipped = 0
    for row in rows[:-1]:
        if len(row) * 2 <= typical and typical >= 2:
            skipped += 1
        else:
            break
    return skipped


def _parse_with(p: str, has_header: Optional[bool], delimiter: Optional[str], encoding: str) -> CSVData:
    """Parse ``p`` assuming one specific encoding (see ``parse``)."""
    try:
        # 1. Dynamically scan and catch structural file boundaries
        delim = detect_delimiter(p, encoding=encoding) if delimiter is None else delimiter
        rows: list[list[str]] = []
        lines: list[int] = []

        # 2. Extract layout content cleanly, remembering which physical line each row starts on
        with open(p, mode='r', encoding=encoding, newline='') as file:
            reader = csv.reader(file, delimiter=delim)
            previous_end = 0

            for row in reader:
                start, previous_end = previous_end + 1, reader.line_num
                if len(row):
                    rows.append(row)
                    lines.append(start)

    except FileNotFoundError as e:
        raise FileNotFoundError(f"File {p} does not exist.") from e

    except LookupError:
        raise LookupError(f"Encoding {encoding} is unknown.")

    preamble = _preamble_length(rows)
    rows, lines = rows[preamble:], lines[preamble:]

    # 3. Execute Header / Data matrix split evaluations
    if len(rows) and (has_header or (has_header is None and csv_has_header(rows)[0])):
        header, data, header_line, data_lines = rows[0], rows[1:], lines[0], lines[1:]
    else:
        header, data, header_line, data_lines = None, rows, None, lines

    return CSVData(header, tuple(data), delim, tuple(data_lines), header_line, encoding, preamble)


def parse(p: str, has_header: Optional[bool] = None, delimiter: Optional[str] = None,
          encoding: Optional[str] = None) -> CSVData:
    """Read a delimited file into a header and rows.

    Blank lines are ignored and leading title/metadata lines are skipped. Every kept row remembers
    the physical line it started on, so later errors can point at the file.

    Parameters
    ----------
    p : str
        Path of the file.
    has_header : bool, optional
        Whether the first table row is a header. ``None`` decides by heuristic.
    delimiter : str, optional
        The delimiter. ``None`` detects it.
    encoding : str, optional
        The encoding. ``None`` tries UTF-8 (with or without a BOM) and falls back to Windows-1252,
        which is what Excel on Windows writes; ``CSVData.encoding`` reports which was used. An
        explicit encoding is used as given, with no fallback.

    Returns
    -------
    CSVData
        The parsed file.

    Raises
    ------
    FileNotFoundError
        If the file does not exist.
    LookupError
        If an explicit ``encoding`` is not a known codec.
    ValueError
        If the file cannot be decoded, has no lines, or no delimiter can be determined.
    """
    if encoding is not None:
        try:
            return _parse_with(p, has_header, delimiter, encoding)
        except UnicodeDecodeError as error:
            raise ValueError(f"File {p} cannot be decoded as {encoding}: {error}") from error

    try:
        return _parse_with(p, has_header, delimiter, 'utf-8-sig')
    except UnicodeDecodeError:
        pass
    try:
        return _parse_with(p, has_header, delimiter, 'cp1252')
    except UnicodeDecodeError as error:
        raise ValueError(f"File {p} is neither valid UTF-8 nor Windows-1252 text: {error}") from error
