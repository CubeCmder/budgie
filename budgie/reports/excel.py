"""Excel report of a ledger: every transaction in one editable table, plus a summary sheet per category type.

Requires Excel 365 (``XLOOKUP``). The report reads a ``LedgerState`` and never changes it.

Workbook layout
---------------
Transactions
    The master table (``TxnAll``). Two editable columns per transaction: ``Category`` (a dropdown of
    parent categories) and ``Subcategory`` (a dropdown that depends on ``Category``, through ``INDIRECT``
    and a named range on the ``Lists`` sheet). ``Type`` is computed with ``XLOOKUP`` on the ``CatTypes``
    table; a transaction filed under a type only (no category) carries the type as plain text.
Categories
    A read-only table (``CatTypes``): ``Category Path | Category | Subcategory | Type``.
Income, Expenses, Savings, Transfers
    A category summary and a subcategory summary each, with
    ``Transactions | Total ($) | % of Total | Avg/Week ($) | Avg/Month ($)``. The figures are formulas over
    ``TxnAll``, so they follow the user's edits in the table; grand totals use ``SUBTOTAL(9, ...)`` and
    follow the table's filters.
Lists
    Hidden. Parent names, range names, one column of subcategory names per parent, the accounts, and
    metadata about the period.

How a categorization is shown
-----------------------------
The level of the category a transaction is filed under decides its cells:
level Three fills ``Category`` and ``Subcategory``; level Two fills ``Category`` and writes an em dash as
the subcategory; level One (a type) leaves both empty. A transaction with no categorization has empty
cells and is counted as an ``Uncategorized`` row of the ``Expense`` type, as before.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Optional, Union

from openpyxl import Workbook  # type: ignore[import-untyped]
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side  # type: ignore[import-untyped]
from openpyxl.utils import get_column_letter  # type: ignore[import-untyped]
from openpyxl.workbook.defined_name import DefinedName  # type: ignore[import-untyped]
from openpyxl.worksheet.datavalidation import DataValidation  # type: ignore[import-untyped]
from openpyxl.worksheet.table import Table, TableStyleInfo  # type: ignore[import-untyped]

from budgie.analysis.entries import Entry, build_entries
from budgie.ledger.accounts import account_labels
from budgie.analysis.scope import Criterion, InAccounts, Scope
from budgie.analysis.scope import DateRange as DaysBetween
from budgie.ledger.ids import AccountId
from budgie.interchange.core import ExportResult
from budgie.ledger.records.account import AccountRecord
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord
from budgie.ledger.state import LedgerState

DateRange = tuple[Union[date, datetime], Union[date, datetime]]

_INCOME, _EXPENSE, _SAVINGS, _TRANSFER = "Income", "Expense", "Savings", "Transfer"
_TYPES = [_INCOME, _EXPENSE, _SAVINGS, _TRANSFER]

_THEMES = {
    _INCOME:   {"header": "1E6B3C", "total": "D4EDDA", "table": "TableStyleMedium7"},
    _EXPENSE:  {"header": "2F4F8F", "total": "D9E1F2", "table": "TableStyleMedium2"},
    _SAVINGS:  {"header": "5C4A8F", "total": "E8E0F5", "table": "TableStyleMedium4"},
    _TRANSFER: {"header": "8B4513", "total": "F5DEB3", "table": "TableStyleMedium3"},
}

_SHEET_NAMES = {_INCOME: "Income", _EXPENSE: "Expenses", _SAVINGS: "Savings", _TRANSFER: "Transfers"}

_NO_SUBCATEGORY = "—"   # em dash: filed under a category, not under one of its subcategories
_PATH_SEPARATOR = " > "

# The Type column of a row that is not typed at the type level: look the category up in CatTypes.
_TYPE_LOOKUP = '=IFERROR(_xlfn.XLOOKUP({cat}{row},CatTypes[Category],CatTypes[Type]),"N/A")'


# --- data -------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class ReportRow:
    """One transaction as the Transactions sheet shows it.

    Attributes
    ----------
    account : str
        The label of the account that owns the transaction: its name, with the owner when two accounts share a name.
    day : date
        The calendar day (UTC) of the transaction.
    amount : Decimal
        Signed amount; expenses are negative.
    description, merchant, notes, bank_id : str
        As on the record; ``bank_id`` is the record's ``external_id`` (empty when it has none).
    type_name : str or None
        The type as text when the transaction is filed at the type level; ``None`` when the cell
        must be a formula (everything else).
    category, subcategory : str
        The cells of the two dropdown columns (see the module docstring); empty when not filed that deep.
    source : str
        How it was categorized (``"manual"``, ``"auto_regex"``, ...); empty when it is not.
    confidence : float
        0 to 1; 0 when it is not categorized.
    """

    account: str
    day: date
    amount: Decimal
    description: str
    merchant: str
    notes: str
    bank_id: str
    type_name: Optional[str]
    category: str
    subcategory: str
    source: str
    confidence: float


@dataclass(frozen=True)
class _Catalog:
    """What the report needs to know about the category tree.

    Attributes
    ----------
    path_to_type : dict[str, str]
        ``"Category > Subcategory"`` to the type's name, for every level-Three category.
    parent_to_subs : dict[str, list[str]]
        Category name to its sorted subcategory names (only categories that have subcategories).
    """

    path_to_type: dict[str, str]
    parent_to_subs: dict[str, list[str]]


def _root(state: LedgerState, category: CategoryRecord) -> CategoryRecord:
    """The level-One ancestor of a category (itself when it is level One)."""
    while category.parent_id is not None and category.parent_id in state.categories:
        category = state.categories[category.parent_id]
    return category


def _catalog(state: LedgerState) -> _Catalog:
    """Read the category tree into the shape the sheets need."""
    path_to_type: dict[str, str] = {}
    parent_to_subs: dict[str, list[str]] = {}
    for sub in state.categories.values():
        if sub.level != CategoryLevel.Three or sub.parent_id is None or sub.parent_id not in state.categories:
            continue
        parent = state.categories[sub.parent_id]
        path_to_type[f"{parent.name}{_PATH_SEPARATOR}{sub.name}"] = _root(state, sub).name
        parent_to_subs.setdefault(parent.name, []).append(sub.name)
    return _Catalog(path_to_type, {name: sorted(subs) for name, subs in parent_to_subs.items()})


def _cells_of(entry: Entry) -> tuple[Optional[str], str, str]:
    """The ``(type_name, category, subcategory)`` cells for an entry (see the module docstring)."""
    target = entry.target   # None for a dangling target: it reads as uncategorized
    if target is None:
        return None, "", ""
    if target.level == CategoryLevel.Three and len(entry.path) >= 2:   # a shorter path: the parent is gone
        return None, entry.path[-2], target.name
    if target.level == CategoryLevel.Two:
        return None, target.name, _NO_SUBCATEGORY
    return target.name, "", ""


def build_rows(
    state: LedgerState,
    accounts: Optional[Sequence[AccountRecord]] = None,
    date_range: Optional[DateRange] = None,
) -> list[ReportRow]:
    """Make the rows of the Transactions sheet.

    Parameters
    ----------
    state : LedgerState
        The ledger to read.
    accounts : Sequence[AccountRecord], optional
        The accounts to include, in this order. Default: all accounts, by name.
    date_range : tuple of date or datetime, optional
        ``(first, last)``, both ends included, compared as calendar days. Default: no limit.

    Returns
    -------
    list[ReportRow]
        Grouped by account in the order given; inside an account oldest first, then by description
        and amount so the report is reproducible (the ledger keeps no order).
    """
    chosen = list(accounts) if accounts is not None else sorted(state.accounts.values(), key=lambda a: a.name)
    criteria: list[Criterion] = [InAccounts(frozenset(a.id for a in chosen))]
    if date_range is not None:
        first, last = (d.date() if isinstance(d, datetime) else d for d in date_range)
        criteria.append(DaysBetween(first, last))
    entries = Scope(tuple(criteria)).select(build_entries(state))

    by_account: dict[AccountId, list[Entry]] = {account.id: [] for account in chosen}
    for entry in entries:
        by_account[entry.account.id].append(entry)

    rows: list[ReportRow] = []
    for account in chosen:
        for entry in sorted(by_account[account.id], key=lambda e: (e.txn.date, e.txn.description, e.txn.amount)):
            txn, categorization = entry.txn, entry.categorization
            type_name, category, subcategory = _cells_of(entry)
            rows.append(ReportRow(
                account=entry.account_label, day=txn.date.date(), amount=txn.amount, description=txn.description,
                merchant=txn.merchant, notes=txn.notes, bank_id=txn.external_id or "",
                type_name=type_name, category=category, subcategory=subcategory,
                source=categorization.source.value if categorization else "",
                confidence=(categorization.confidence or 0.0) / 100.0 if categorization else 0.0,
            ))
    return rows


def _range_name(display_name: str) -> str:
    """Turn a category name into a valid Excel named-range identifier.

    Parameters
    ----------
    display_name : str
        For example ``"Food & Drink"``.

    Returns
    -------
    str
        Letters, digits and underscores only, not starting with a digit (``"Food_And_Drink"``);
        ``"Unknown"`` when nothing is left.
    """
    name = display_name.replace(" & ", "_And_")
    name = re.sub(r"[^A-Za-z0-9_]", "_", name)
    name = re.sub(r"_+", "_", name).strip("_")
    if name and name[0].isdigit():
        name = "Cat_" + name
    return name or "Unknown"


def _split_path(path: str) -> tuple[str, str]:
    """Split ``"Category > Subcategory"`` into its two names (the second empty when there is no separator)."""
    if _PATH_SEPARATOR in path:
        category, sub = path.split(_PATH_SEPARATOR, 1)
        return category.strip(), sub.strip()
    return path, ""


# --- styles -----------------------------------------------------------------------------------------

_BODY_FONT = Font(name="Arial", size=10)
_BOLD_FONT = Font(name="Arial", bold=True, size=10)
_GREY_FONT = Font(name="Arial", size=10, color="888888")
_TITLE_FONT = Font(name="Arial", bold=True, size=13, color="2F4F8F")

_CENTER = Alignment(horizontal="center", vertical="center")
_LEFT = Alignment(horizontal="left", vertical="center")
_RIGHT = Alignment(horizontal="right", vertical="center")

_thin = Side(style="thin", color="CCCCCC")
_medium = Side(style="medium", color="9999BB")
_THIN_BORDER = Border(left=_thin, right=_thin, top=_thin, bottom=_thin)
_HEAD_BORDER = Border(left=_medium, right=_medium, top=_medium, bottom=_medium)

_LOCK_FILL = PatternFill("solid", start_color="F5F5F5")
_ALT_FILL = PatternFill("solid", start_color="F0F4FA")

_AMOUNT_FMT = "#,##0.00;[Red]-#,##0.00"
_DATE_FMT = "YYYY-MM-DD"
_PCT_FMT = "0.0%"
_INT_FMT = "#,##0"


def _fill(color: str) -> PatternFill:
    """A solid fill of a hex colour such as ``"1E6B3C"``."""
    return PatternFill("solid", start_color=color)


def _style_header(ws: Any, row: int, ncols: int, color: str) -> None:
    """Style the first ``ncols`` cells of a row as a table header of the given colour."""
    font = Font(name="Arial", bold=True, color="FFFFFF", size=10)
    fill = _fill(color)
    for c in range(1, ncols + 1):
        cell = ws.cell(row=row, column=c)
        cell.font, cell.fill, cell.alignment, cell.border = font, fill, _CENTER, _HEAD_BORDER


def _total_cell(ws: Any, row: int, col: int, value: Any = None, fmt: Optional[str] = None,
                align: Alignment = _RIGHT, color: str = "D9E1F2") -> None:
    """Write one cell of a grand-total row."""
    cell = ws.cell(row=row, column=col, value=value)
    cell.font, cell.fill, cell.border, cell.alignment = _BOLD_FONT, _fill(color), _THIN_BORDER, align
    if fmt:
        cell.number_format = fmt


def _make_table(ws: Any, ref: str, name: str, style: str) -> None:
    """Turn a range (header row included) into a striped Excel table."""
    table = Table(displayName=name, ref=ref)
    table.tableStyleInfo = TableStyleInfo(
        name=style, showFirstColumn=False, showLastColumn=False, showRowStripes=True, showColumnStripes=False)
    ws.add_table(table)


def _set_formula(cell: Any, formula: str) -> None:
    """Write a formula cell directly (openpyxl's type inference mishandles some of them)."""
    cell._value = formula
    cell.data_type = "f"


# --- the report -------------------------------------------------------------------------------------

class ExcelReport:
    """Writes the workbook described in the module docstring. It has no state: one call, one file."""

    def export(
        self,
        state: LedgerState,
        sink: Path | str,
        accounts: Optional[Sequence[AccountRecord]] = None,
        date_range: Optional[DateRange] = None,
        *,
        title: Optional[str] = None,
        include_account_column: Optional[bool] = None,
    ) -> ExportResult:
        """Write the report.

        Parameters
        ----------
        state : LedgerState
            The ledger to report on; never modified.
        sink : Path or str
            The ``.xlsx`` file to write, replaced if it exists. Missing folders are created.
        accounts : Sequence[AccountRecord], optional
            The accounts to include. Default: all accounts, by name.
        date_range : tuple of date or datetime, optional
            ``(first, last)``, both days included. Default: no limit.
        title : str, optional
            Heading of the summary sheets. Default: ``"All Accounts"``, or ``"Account: <name>"`` for one account.
        include_account_column : bool, optional
            Whether the Transactions sheet has an ``Account`` column. Default: yes unless exactly one
            account is reported.

        Returns
        -------
        ExportResult
            ``written`` is the number of transactions in the workbook; ``notes`` is empty.

        Raises
        ------
        LookupError
            If an account in ``accounts`` is not in ``state``.
        """
        chosen = list(accounts) if accounts is not None else sorted(state.accounts.values(), key=lambda a: a.name)
        for account in chosen:
            if account.id not in state.accounts:
                raise LookupError(f"account {account.name!r} is not in the ledger")
        labels = account_labels(state)
        if title is None:
            title = f"Account: {labels[chosen[0].id]}" if len(chosen) == 1 else "All Accounts"
        if include_account_column is None:
            include_account_column = len(chosen) != 1

        rows = build_rows(state, chosen, date_range)
        workbook = _Workbook(_catalog(state), rows, [labels[a.id] for a in chosen], title, include_account_column)
        out = Path(sink)
        out.parent.mkdir(parents=True, exist_ok=True)
        workbook.build().save(out)
        return ExportResult(len(rows))


class _Workbook:
    """Builds the sheets from prepared rows. Single use: ``build()`` returns the openpyxl workbook."""

    def __init__(self, catalog: _Catalog, rows: list[ReportRow], account_names: list[str],
                 title: str, include_account_column: bool) -> None:
        self.rows = rows
        self.account_names = account_names
        self.title = title
        self.with_account = include_account_column

        self.path_to_type = catalog.path_to_type
        self.parent_to_subs = catalog.parent_to_subs
        self.sorted_parents = sorted(self.parent_to_subs)
        self.range_names = {p: _range_name(p) for p in self.sorted_parents}

        # Sub-paths and parents per type, for the summary sheets.
        self.type_sub_paths: dict[str, list[str]] = {t: [] for t in _TYPES}
        for path in sorted(self.path_to_type):
            kind = self.path_to_type[path]
            if kind in self.type_sub_paths:
                self.type_sub_paths[kind].append(path)
        self.type_parents = {t: sorted({_split_path(p)[0] for p in paths}) for t, paths in self.type_sub_paths.items()}

        # Column numbers on the Transactions sheet.
        o = 1 if self.with_account else 0
        self.offset = o
        self.date_col, self.amount_col, self.desc_col = 1 + o, 2 + o, 3 + o
        self.type_col, self.cat_col, self.sub_col = 5 + o, 6 + o, 7 + o
        self.info_cols = {9 + o, 10 + o, 11 + o}
        self.cat_letter = get_column_letter(self.cat_col)
        self.sub_letter = get_column_letter(self.sub_col)

    def build(self) -> Any:
        """Make the workbook.

        Returns
        -------
        openpyxl.Workbook
            With sheets Transactions, Categories, Income, Expenses, Savings, Transfers and a hidden Lists.
        """
        wb = Workbook()
        lists_last_row = self._lists_sheet(wb)
        self._transactions_sheet(wb, lists_last_row)
        self._categories_sheet(wb)
        for index, kind in enumerate(_TYPES):
            self._summary_sheet(wb, kind, index)
        wb.calculation.calcMode = "auto"
        wb.calculation.fullCalcOnLoad = True   # Excel computes every formula when the file opens
        return wb

    # -- Lists ---------------------------------------------------------------------------------------

    def _period(self) -> tuple[date, date, float, int]:
        """First day, last day, weeks and months of the period the rows cover (a week and a month at least)."""
        days = [row.day for row in self.rows]
        if not days:
            today = datetime.now().date()
            return today, today, 1.0, 1
        first, last = min(days), max(days)
        weeks = max(((last - first).days + 1) / 7.0, 1.0) if len(days) >= 2 else 1.0
        months = max((last.year - first.year) * 12 + (last.month - first.month) + 1, 1) if len(days) >= 2 else 1
        return first, last, weeks, months

    def _lists_sheet(self, wb: Any) -> int:
        """Fill the hidden Lists sheet and define one named range per parent category.

        Returns
        -------
        int
            The last row of the parent-name list (the dropdown ranges end there).
        """
        ws = wb.active
        ws.title = "Lists"
        for col, head in enumerate(("Category", "RangeName", "Accounts"), start=1):
            ws.cell(row=1, column=col, value=head).font = _BOLD_FONT
        for i, parent in enumerate(self.sorted_parents, start=2):
            ws.cell(row=i, column=1, value=parent)
            ws.cell(row=i, column=2, value=self.range_names[parent])
        for i, name in enumerate(self.account_names, start=2):
            ws.cell(row=i, column=3, value=name)

        first, last, weeks, months = self._period()
        meta = [("Weeks in period", weeks), ("Months in period", months), ("From", first.strftime("%Y-%m-%d")),
                ("To", last.strftime("%Y-%m-%d")), ("Exported", datetime.now().strftime("%Y-%m-%d %H:%M"))]
        for i, (label, value) in enumerate(meta, start=2):
            ws.cell(row=i, column=5, value=label).font = _BOLD_FONT
            ws.cell(row=i, column=6, value=value)

        # One column per parent (from D), named as its range; INDIRECT() on the Subcategory dropdown resolves them.
        for offset, parent in enumerate(self.sorted_parents):
            col = 4 + offset
            letter = get_column_letter(col)
            name = self.range_names[parent]
            subs = self.parent_to_subs[parent]
            ws.cell(row=1, column=col, value=name).font = _BOLD_FONT
            for r, sub in enumerate(subs, start=2):
                ws.cell(row=r, column=col, value=sub)
            wb.defined_names[name] = DefinedName(name=name, attr_text=f"'Lists'!${letter}$2:${letter}${len(subs) + 1}")
        ws.sheet_state = "hidden"
        return len(self.sorted_parents) + 1

    # -- Transactions --------------------------------------------------------------------------------

    def _transactions_sheet(self, wb: Any, lists_last_row: int) -> None:
        """Fill the Transactions sheet: header, dropdowns, rows, table and column widths."""
        base_headers = ["Date", "Amount ($)", "Description", "Merchant", "Type", "Category", "Subcategory",
                        "Notes", "Bank ID", "Cat. Source", "Confidence"]
        base_aligns = [_CENTER, _RIGHT, _LEFT, _LEFT, _LEFT, _LEFT, _CENTER, _LEFT, _LEFT, _CENTER, _RIGHT]
        headers = (["Account"] + base_headers) if self.with_account else base_headers
        aligns = ([_LEFT] + base_aligns) if self.with_account else base_aligns

        ws = wb.create_sheet("Transactions", 0)
        wb.active = ws
        ws.freeze_panes = "A2"
        for c, head in enumerate(headers, start=1):
            ws.cell(row=1, column=c, value=head)
        _style_header(ws, 1, len(headers), "374151")
        ws.row_dimensions[1].height = 22

        dv_cat = DataValidation(
            type="list", formula1=f"Lists!$A$2:$A${lists_last_row}", allow_blank=True, showDropDown=False,
            showErrorMessage=True, errorTitle="Invalid category", error="Please choose a parent category from the dropdown.")
        # The subcategory list is the named range of the row's category: INDEX/MATCH finds its name on Lists,
        # INDIRECT turns the name into the range. The reference to the category cell is relative, so it
        # follows each row.
        dv_sub = DataValidation(
            type="list", allow_blank=True, showDropDown=False, showErrorMessage=False,
            formula1=(f"INDIRECT(INDEX(Lists!$B$2:$B${lists_last_row},"
                      f"MATCH({self.cat_letter}2,Lists!$A$2:$A${lists_last_row},0)))"))
        ws.add_data_validation(dv_cat)
        ws.add_data_validation(dv_sub)

        for idx, row in enumerate(self.rows):
            r = idx + 2
            type_cell = row.type_name if row.type_name is not None else _TYPE_LOOKUP.format(cat=self.cat_letter, row=r)
            values: list[Any] = [row.day, row.amount, row.description, row.merchant, type_cell, row.category,
                                 row.subcategory, row.notes, row.bank_id, row.source, row.confidence]
            if self.with_account:
                values.insert(0, row.account)
            for c, value in enumerate(values, start=1):
                cell = ws.cell(row=r, column=c)
                if isinstance(value, str) and value.startswith("="):
                    _set_formula(cell, value)
                else:
                    cell.value = float(value) if isinstance(value, Decimal) else value
            ws.row_dimensions[r].height = 18
            for c, align in enumerate(aligns, start=1):
                cell = ws.cell(row=r, column=c)
                locked = c in self.info_cols or c == self.type_col
                cell.font = _GREY_FONT if locked else _BODY_FONT
                cell.alignment = align
                cell.border = _THIN_BORDER
                cell.fill = _LOCK_FILL if locked else (_ALT_FILL if idx % 2 else PatternFill())
            ws.cell(r, self.date_col).number_format = _DATE_FMT
            ws.cell(r, self.amount_col).number_format = _AMOUNT_FMT
            ws.cell(r, 11 + self.offset).number_format = _PCT_FMT

        last_row = max(len(self.rows) + 1, 2)
        if self.rows:
            dv_cat.add(f"{self.cat_letter}2:{self.cat_letter}{last_row}")
            dv_sub.add(f"{self.sub_letter}2:{self.sub_letter}{last_row}")
            _make_table(ws, f"A1:{get_column_letter(len(headers))}{last_row}", "TxnAll", "TableStyleMedium9")

        for column in ws.columns:
            longest = max(len(str(c.value)) if c.value else 0 for c in column)
            ws.column_dimensions[get_column_letter(column[0].column)].width = min(max(longest + 3, 8), 50)
        ws.column_dimensions[get_column_letter(self.desc_col)].width = 40
        ws.column_dimensions[self.cat_letter].width = 26
        ws.column_dimensions[self.sub_letter].width = 22
        ws.column_dimensions[get_column_letter(self.type_col)].width = 12
        if self.with_account:
            ws.column_dimensions["A"].width = 20

    # -- Categories ----------------------------------------------------------------------------------

    def _categories_sheet(self, wb: Any) -> None:
        """Fill the Categories sheet: the ``CatTypes`` reference table the Type formulas look up."""
        ws = wb.create_sheet("Categories", 1)
        ws.freeze_panes = "A3"
        ws.sheet_view.showGridLines = False
        ws.cell(row=1, column=1, value="Category Type Reference").font = _TITLE_FONT
        ws.row_dimensions[1].height = 26
        ws.merge_cells("A1:D1")
        for c, head in enumerate(["Category Path", "Category", "Subcategory", "Type"], start=1):
            ws.cell(row=2, column=c, value=head)
        _style_header(ws, 2, 4, "374151")
        ws.row_dimensions[2].height = 22

        for i, (path, kind) in enumerate(sorted(self.path_to_type.items()), start=3):
            category, sub = _split_path(path)
            for c, value in enumerate([path, category, sub, kind], start=1):
                cell = ws.cell(row=i, column=c, value=value)
                cell.font, cell.border = _BODY_FONT, _THIN_BORDER
                if c == 4:
                    cell.alignment = _CENTER
        if self.path_to_type:
            _make_table(ws, f"A2:D{2 + len(self.path_to_type)}", "CatTypes", "TableStyleMedium9")
        for col, width in {"A": 36, "B": 24, "C": 24, "D": 14}.items():
            ws.column_dimensions[col].width = width

    # -- Income / Expenses / Savings / Transfers -------------------------------------------------------

    def _summary_sheet(self, wb: Any, kind: str, index: int) -> None:
        """Fill the summary sheet of one category type: a category table, then a subcategory table.

        All figures are formulas over ``TxnAll`` (structured references), so they follow edits made in
        Excel and need no row numbers of the data.
        """
        theme = _THEMES[kind]
        name = _SHEET_NAMES[kind]
        ws = wb.create_sheet(name, 2 + index)
        ws.sheet_view.showGridLines = False

        r_cat, r_sub, r_type, r_amt = "TxnAll[Category]", "TxnAll[Subcategory]", "TxnAll[Type]", "TxnAll[Amount ($)]"
        weeks = "(MAX(TxnAll[Date])-MIN(TxnAll[Date]))*7"
        months = "(MAX(TxnAll[Date])-MIN(TxnAll[Date]))*(365/12)"
        section_font = Font(name="Arial", bold=True, size=11, color=theme["header"])
        total = theme["total"]

        ws.cell(row=1, column=1, value=f"{self.title} — {name}").font = _TITLE_FONT
        ws.merge_cells("A1:G1")
        ws.row_dimensions[1].height = 28
        cur = 3

        # -- category table: Category | Transactions | Total | % | Avg/Week | Avg/Month
        ws.cell(row=cur, column=1, value="Category Summary").font = section_font
        ws.row_dimensions[cur].height = 22
        cur += 1
        head_row = cur
        for c, head in enumerate(["Category", "Transactions", "Total ($)", "% of Total", "Avg/Week ($)", "Avg/Month ($)"], 1):
            ws.cell(row=cur, column=c, value=head)
        _style_header(ws, cur, 6, theme["header"])
        ws.row_dimensions[cur].height = 22
        cur += 1

        first = cur
        parents = self.type_parents[kind] + ["Uncategorized"]   # "Uncategorized" matches an empty Category cell
        grand = first + len(parents)
        for parent in parents:
            match = f'({r_cat}="")' if parent == "Uncategorized" else f"({r_cat}=A{cur})"
            ws.append([parent,
                       f'=SUMPRODUCT(({r_type}="{kind}")*{match})',
                       f'=SUMPRODUCT(({r_type}="{kind}")*{match}*{r_amt})',
                       f"=IFERROR(C{cur}/$C${grand},0)",
                       f"=IFERROR(C{cur}/{weeks},0)",
                       f"=IFERROR(C{cur}/{months},0)"])
            self._format_summary_row(ws, ws.max_row, [(2, _INT_FMT), (3, _AMOUNT_FMT), (4, _PCT_FMT),
                                                      (5, _AMOUNT_FMT), (6, _AMOUNT_FMT)])
            cur += 1
        assert cur == grand
        _total_cell(ws, cur, 1, "GRAND TOTAL", align=_LEFT, color=total)
        _total_cell(ws, cur, 2, f"=SUBTOTAL(9,B{first}:B{cur - 1})", _INT_FMT, _CENTER, total)
        _total_cell(ws, cur, 3, f"=SUBTOTAL(9,C{first}:C{cur - 1})", _AMOUNT_FMT, _RIGHT, total)
        _total_cell(ws, cur, 4, f"=IFERROR(C{cur}/C{cur},1)", _PCT_FMT, _RIGHT, total)
        _total_cell(ws, cur, 5, f"=IFERROR(C{cur}/{weeks},0)", _AMOUNT_FMT, _RIGHT, total)
        _total_cell(ws, cur, 6, f"=IFERROR(C{cur}/{months},0)", _AMOUNT_FMT, _RIGHT, total)
        ws.row_dimensions[cur].height = 22
        _make_table(ws, f"A{head_row}:F{grand - 1}", f"Cat{kind}{index}", theme["table"])
        cur += 3

        # -- subcategory table: Category | Subcategory | Transactions | Total | % | Avg/Week | Avg/Month
        ws.cell(row=cur, column=1, value="Subcategory Summary").font = section_font
        ws.row_dimensions[cur].height = 22
        cur += 1
        head_row = cur
        heads = ["Category", "Subcategory", "Transactions", "Total ($)", "% of Total", "Avg/Week ($)", "Avg/Month ($)"]
        for c, head in enumerate(heads, 1):
            ws.cell(row=cur, column=c, value=head)
        _style_header(ws, cur, 7, theme["header"])
        ws.row_dimensions[cur].height = 22
        cur += 1

        first = cur
        sub_rows = [_split_path(p) for p in self.type_sub_paths[kind]] + [("", "Uncategorized")]
        grand = first + len(sub_rows)
        for category, sub in sub_rows:
            match = (f'({r_cat}="")' if (category, sub) == ("", "Uncategorized")
                     else f"({r_cat}=A{cur})*({r_sub}=B{cur})")
            ws.append([category, sub,
                       f'=SUMPRODUCT(({r_type}="{kind}")*{match})',
                       f'=SUMPRODUCT(({r_type}="{kind}")*{match}*{r_amt})',
                       f"=IFERROR(D{cur}/$D${grand},0)",
                       f"=IFERROR(D{cur}/{weeks},0)",
                       f"=IFERROR(D{cur}/{months},0)"])
            self._format_summary_row(ws, ws.max_row, [(3, _INT_FMT), (4, _AMOUNT_FMT), (5, _PCT_FMT),
                                                      (6, _AMOUNT_FMT), (7, _AMOUNT_FMT)])
            cur += 1
        assert cur == grand
        _total_cell(ws, cur, 1, "GRAND TOTAL", align=_LEFT, color=total)
        _total_cell(ws, cur, 2, None, color=total)
        _total_cell(ws, cur, 3, f"=SUBTOTAL(9,C{first}:C{cur - 1})", _INT_FMT, _CENTER, total)
        _total_cell(ws, cur, 4, f"=SUBTOTAL(9,D{first}:D{cur - 1})", _AMOUNT_FMT, _RIGHT, total)
        _total_cell(ws, cur, 5, f"=IFERROR(D{cur}/D{cur},1)", _PCT_FMT, _RIGHT, total)
        _total_cell(ws, cur, 6, f"=IFERROR(D{cur}/{weeks},0)", _AMOUNT_FMT, _RIGHT, total)
        _total_cell(ws, cur, 7, f"=IFERROR(D{cur}/{months},0)", _AMOUNT_FMT, _RIGHT, total)
        ws.row_dimensions[cur].height = 22
        _make_table(ws, f"A{head_row}:G{grand - 1}", f"Sub{kind}{index}", theme["table"])

        for col, width in {"A": 24, "B": 24, "C": 12, "D": 16, "E": 12, "F": 16, "G": 16}.items():
            ws.column_dimensions[col].width = width

    @staticmethod
    def _format_summary_row(ws: Any, row: int, formats: Iterable[tuple[int, str]]) -> None:
        """Set the row height and the number format of the given ``(column, format)`` cells."""
        ws.row_dimensions[row].height = 18
        for col, fmt in formats:
            ws.cell(row, col).number_format = fmt


__all__ = ["DateRange", "ExcelReport", "ReportRow", "build_rows"]
