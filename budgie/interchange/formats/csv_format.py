"""CSV as an interchange format for transactions, built on ``budgie.readers``."""
from __future__ import annotations

import csv
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from budgie.interchange.core import Batch, Problem
from budgie.readers.csv_transaction_reader import read_csv_transactions
from budgie.readers.parsed import ColumnMapping, ParsedTransaction

_ISO_DATE = "%Y-%m-%d"


@dataclass(frozen=True)
class CsvFormat:
    """Transactions in a CSV file whose columns are described by a ``ColumnMapping`` (the layout).

    The same layout reads and writes, so a saved bank mapping also drives an export in that shape.

    Attributes
    ----------
    layout : ColumnMapping
        Which column holds which field; also fixes the header written on export.
    delimiter : str, optional
        Field separator; detected when reading if omitted, a comma when writing.
    encoding : str, optional
        File encoding; detected when reading if omitted, UTF-8 when writing.
    """

    layout: ColumnMapping
    delimiter: Optional[str] = None
    encoding: Optional[str] = None

    def read(self, source: Path) -> Batch[ParsedTransaction]:
        """Read a transaction CSV, collecting bad rows instead of raising on them.

        Parameters
        ----------
        source : Path
            The file to read.

        Returns
        -------
        Batch[ParsedTransaction]
            Good rows with their line numbers, a ``Problem`` per bad row, and the reader's warnings
            as notes. A header that does not fit the layout still raises ``MappingError``: nothing
            in the file can be read then.
        """
        result = read_csv_transactions(
            str(source), self.layout, delimiter=self.delimiter, encoding=self.encoding, strict=False
        )
        problems = tuple(Problem(e.line, e.column, e.value, e.message) for e in result.errors)
        return Batch(result.transactions, problems, result.warnings, tuple(t.line for t in result.transactions))

    def write(self, sink: Path, items: Sequence[ParsedTransaction]) -> tuple[str, ...]:
        """Write transactions with the layout's column names.

        Parameters
        ----------
        sink : Path
            The file to write, replaced if it exists.
        items : Sequence[ParsedTransaction]
            The rows, written in order. Optional columns absent from the layout are not written.

        Returns
        -------
        tuple[str, ...]
            Always empty: every field of a row has a column or is deliberately optional.
        """
        layout = self.layout
        columns: list[tuple[str, Callable[[ParsedTransaction], str]]] = [
            (layout.date, lambda t: t.date.strftime(layout.date_format or _ISO_DATE)),
            (layout.description, lambda t: t.description),
            (layout.amount, self._amount),
        ]
        if layout.merchant:
            columns.append((layout.merchant, lambda t: t.merchant))
        if layout.ext_id:
            columns.append((layout.ext_id, lambda t: t.ext_id))
        if layout.notes:
            columns.append((layout.notes, lambda t: t.notes))
        with open(sink, "w", newline="", encoding=self.encoding or "utf-8") as handle:
            writer = csv.writer(handle, delimiter=self.delimiter or ",")
            writer.writerow([name for name, _ in columns])
            for item in items:
                writer.writerow([getter(item) for _, getter in columns])
        return ()

    def _amount(self, item: ParsedTransaction) -> str:
        """The amount as text in the layout's decimal convention, never in scientific notation."""
        text = format(item.amount, "f")
        return text.replace(".", ",") if self.layout.decimal_separator == "," else text
