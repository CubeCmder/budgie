"""The Excel report: what the rows say, and how the workbook is built."""
import tempfile
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from unittest import TestCase
from uuid import uuid4

from openpyxl import load_workbook

from budgie.ledger.records.categorization import Categorization, CategorizationSource
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord
from budgie.ledger.records.transaction import TransactionRecord
from budgie.reports import ExcelReport, build_rows
from budgie.reports.excel import _range_name
from budgie.ledger.state import LedgerState
from budgie.utils.timeutil import as_utc


def cat(name, level, parent=None):
    return CategoryRecord(uuid4(), name, level, parent.id if parent else None)


EXPENSE = cat("Expense", CategoryLevel.One)
INCOME = cat("Income", CategoryLevel.One)
FOOD = cat("Food & Drink", CategoryLevel.Two, EXPENSE)
GROCERIES = cat("Groceries", CategoryLevel.Three, FOOD)
COFFEE = cat("Coffee", CategoryLevel.Three, FOOD)
EMPLOYMENT = cat("Employment", CategoryLevel.Two, INCOME)
SALARY = cat("Salary", CategoryLevel.Three, EMPLOYMENT)

CHECKING = AccountRecord(uuid4(), "Checking", AccountType.CHECKING)
CARD = AccountRecord(uuid4(), "Card", AccountType.CREDIT_CARD)


class Dangling:
    """A stand-in for a state whose categorization points at no category (a ``LedgerState`` cannot hold one):
    ``categorizations`` is the given mapping, and everything else is read from the real state."""

    def __init__(self, state, categorizations):
        self._state = state
        self.categorizations = categorizations

    def __getattr__(self, name):
        return getattr(self._state, name)


def txn(account, day, amount, description="X", **kw):
    return TransactionRecord(uuid4(), account.id, as_utc(datetime(2026, 1, day)), Decimal(amount), description, **kw)


def file_under(state, record, target, source=CategorizationSource.MANUAL, confidence=100.0):
    return state.with_categorizations({record.id: Categorization(target.id, source, confidence)})


def ledger(*transactions):
    state = LedgerState().with_categories([EXPENSE, INCOME, FOOD, GROCERIES, COFFEE, EMPLOYMENT, SALARY])
    state = state.with_accounts([CHECKING, CARD])
    return state.with_transactions(transactions)


class TestRows(TestCase):
    def test_the_level_of_the_category_decides_the_cells(self):
        a, b, c, d = (txn(CHECKING, i, "-1") for i in (1, 2, 3, 4))
        state = ledger(a, b, c, d)
        state = file_under(state, a, GROCERIES)
        state = file_under(state, b, FOOD)
        state = file_under(state, c, EXPENSE)
        rows = {r.day.day: r for r in build_rows(state)}
        self.assertEqual((None, "Food & Drink", "Groceries"), (rows[1].type_name, rows[1].category, rows[1].subcategory))
        self.assertEqual((None, "Food & Drink", "—"), (rows[2].type_name, rows[2].category, rows[2].subcategory))
        self.assertEqual(("Expense", "", ""), (rows[3].type_name, rows[3].category, rows[3].subcategory))
        self.assertEqual((None, "", "", "", 0.0), (rows[4].type_name, rows[4].category, rows[4].subcategory, rows[4].source, rows[4].confidence))

    def test_source_and_confidence_are_shown_as_a_fraction(self):
        a = txn(CHECKING, 1, "-1")
        state = file_under(ledger(a), a, GROCERIES, CategorizationSource.AUTO_KEYWORD, 87.5)
        (row,) = build_rows(state)
        self.assertEqual(("auto_keyword", 0.875), (row.source, row.confidence))

    def test_a_categorization_whose_category_is_gone_reads_as_uncategorized(self):
        a = txn(CHECKING, 1, "-1")
        state = ledger(a)
        # The ledger never lets this happen (it refuses the write, and deleting a category deletes its
        # categorizations); a stand-in state that answers ``categorizations`` with one is the only way to build it.
        dangling = Dangling(state, {a.id: Categorization(uuid4())})
        (row,) = build_rows(dangling)
        self.assertEqual((None, "", ""), (row.type_name, row.category, row.subcategory))

    def test_fields_of_the_record_are_carried(self):
        a = txn(CHECKING, 5, "-12.30", "COFFEE SHOP", merchant="Joe", notes="n", external_id="B-1")
        (row,) = build_rows(ledger(a))
        self.assertEqual(("Checking", date(2026, 1, 5), Decimal("-12.30"), "COFFEE SHOP", "Joe", "n", "B-1"),
                         (row.account, row.day, row.amount, row.description, row.merchant, row.notes, row.bank_id))

    def test_rows_are_grouped_by_account_in_the_order_given_and_then_by_date(self):
        state = ledger(txn(CHECKING, 9, "1"), txn(CARD, 2, "1"), txn(CHECKING, 3, "1"), txn(CARD, 8, "1"))
        order = [(r.account, r.day.day) for r in build_rows(state, [CARD, CHECKING])]
        self.assertEqual([("Card", 2), ("Card", 8), ("Checking", 3), ("Checking", 9)], order)

    def test_without_accounts_given_all_are_reported_by_name(self):
        state = ledger(txn(CHECKING, 1, "1"), txn(CARD, 1, "1"))
        self.assertEqual(["Card", "Checking"], [r.account for r in build_rows(state)])

    def test_the_date_range_includes_both_ends_and_ignores_the_time_of_day(self):
        state = ledger(*(txn(CHECKING, d, "1") for d in (1, 2, 3, 4)))
        days = lambda rng: [r.day.day for r in build_rows(state, [CHECKING], rng)]
        self.assertEqual([2, 3], days((date(2026, 1, 2), date(2026, 1, 3))))
        self.assertEqual([2, 3], days((datetime(2026, 1, 2, 23, 59), datetime(2026, 1, 3, 0, 1))))
        self.assertEqual([], days((date(2027, 1, 1), date(2027, 1, 2))))

    def test_the_day_is_the_utc_calendar_day(self):
        (row,) = build_rows(ledger(txn(CHECKING, 5, "1")))
        self.assertEqual(date(2026, 1, 5), row.day)


class TestRangeNames(TestCase):
    def test_names_are_valid_excel_identifiers(self):
        cases = {"Food & Drink": "Food_And_Drink", "Health & Personal Care": "Health_And_Personal_Care",
                 "Credit Cards": "Credit_Cards", "2nd home": "Cat_2nd_home", "***": "Unknown", "a--b": "a_b"}
        for text, expected in cases.items():
            with self.subTest(text):
                self.assertEqual(expected, _range_name(text))


class TestWorkbook(TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "out" / "report.xlsx"

    def make(self, state, accounts=None, **kw):
        result = ExcelReport().export(state, self.path, accounts, **kw)
        return result, load_workbook(self.path)

    def full_state(self):
        a, b, c = txn(CHECKING, 1, "-5", "A"), txn(CHECKING, 2, "-6", "B"), txn(CARD, 3, "100", "C")
        state = ledger(a, b, c)
        state = file_under(state, a, GROCERIES, CategorizationSource.AUTO_REGEX, 90)
        return file_under(state, c, SALARY)

    def test_the_sheets_and_their_order(self):
        result, wb = self.make(self.full_state())
        self.assertEqual(["Transactions", "Categories", "Income", "Expenses", "Savings", "Transfers", "Lists"], wb.sheetnames)
        self.assertEqual("hidden", wb["Lists"].sheet_state)
        self.assertEqual(3, result.written)
        self.assertEqual((), result.notes)

    def test_missing_folders_are_created_and_an_existing_file_replaced(self):
        self.make(self.full_state())
        self.make(LedgerState())
        self.assertEqual(1, len([p for p in self.path.parent.iterdir()]))
        self.assertEqual(0, load_workbook(self.path)["Transactions"].max_row - 1)

    def test_the_transactions_table_covers_header_and_rows(self):
        _, wb = self.make(self.full_state())
        ws = wb["Transactions"]
        self.assertEqual("A1:L4", ws.tables["TxnAll"].ref)
        self.assertEqual("A2", ws.freeze_panes)
        self.assertEqual(["Account", "Date", "Amount ($)", "Description", "Merchant", "Type", "Category", "Subcategory",
                          "Notes", "Bank ID", "Cat. Source", "Confidence"], [c.value for c in ws[1]])

    def test_a_row_is_written_cell_by_cell(self):
        _, wb = self.make(self.full_state(), [CHECKING])
        ws = wb["Transactions"]
        self.assertEqual("A1:K3", ws.tables["TxnAll"].ref)   # one account: no Account column
        self.assertEqual("Date", ws["A1"].value)
        row = {ws.cell(1, c).value: ws.cell(2, c).value for c in range(1, 12)}
        self.assertEqual(datetime(2026, 1, 1), row["Date"])
        self.assertEqual(-5, row["Amount ($)"])
        self.assertEqual(("Food & Drink", "Groceries", "auto_regex", 0.9),
                         (row["Category"], row["Subcategory"], row["Cat. Source"], row["Confidence"]))
        self.assertEqual("YYYY-MM-DD", ws["A2"].number_format)
        self.assertEqual("0.0%", ws["K2"].number_format)

    def test_the_type_is_a_formula_unless_the_row_is_filed_by_type(self):
        a, b = txn(CHECKING, 1, "-5"), txn(CHECKING, 2, "-6")
        state = file_under(ledger(a, b), b, EXPENSE)
        _, wb = self.make(state, [CHECKING])
        ws = wb["Transactions"]
        self.assertEqual('=IFERROR(_xlfn.XLOOKUP(F2,CatTypes[Category],CatTypes[Type]),"N/A")', ws["E2"].value)
        self.assertEqual("f", ws["E2"].data_type)
        self.assertEqual("Expense", ws["E3"].value)
        self.assertEqual("s", ws["E3"].data_type)

    def test_the_formula_follows_the_category_column_when_there_is_an_account_column(self):
        _, wb = self.make(self.full_state())
        self.assertIn("XLOOKUP(G2,", wb["Transactions"]["F2"].value)

    def test_the_dropdowns(self):
        _, wb = self.make(self.full_state(), [CHECKING])
        ws = wb["Transactions"]
        by_range = {str(dv.sqref): dv for dv in ws.data_validations.dataValidation}
        self.assertEqual({"F2:F3", "G2:G3"}, set(by_range))
        self.assertEqual("Lists!$A$2:$A$3", by_range["F2:F3"].formula1)
        self.assertEqual("INDIRECT(INDEX(Lists!$B$2:$B$3,MATCH(F2,Lists!$A$2:$A$3,0)))", by_range["G2:G3"].formula1)

    def test_the_lists_sheet_feeds_the_dropdowns(self):
        _, wb = self.make(self.full_state())
        lists = wb["Lists"]
        self.assertEqual(["Employment", "Food & Drink"], [lists["A2"].value, lists["A3"].value])
        self.assertEqual(["Employment", "Food_And_Drink"], [lists["B2"].value, lists["B3"].value])
        self.assertEqual("'Lists'!$E$2:$E$3", wb.defined_names["Food_And_Drink"].attr_text)   # Coffee, Groceries
        self.assertEqual(["Coffee", "Groceries"], [lists["E2"].value, lists["E3"].value])
        self.assertEqual("'Lists'!$D$2:$D$2", wb.defined_names["Employment"].attr_text)
        self.assertEqual(["Card", "Checking"], [lists["C2"].value, lists["C3"].value])
        self.assertEqual(("2026-01-01", "2026-01-03"), (lists["F4"].value, lists["F5"].value))

    def test_the_subcategories_of_a_parent_are_listed_in_name_order(self):
        # Many names, so that the ledger's arbitrary order cannot happen to be the sorted one.
        names = [f"Sub {letter}" for letter in "QWERTYUIOPASDFGHJKL"]
        subs = [cat(name, CategoryLevel.Three, FOOD) for name in names]
        state = ledger().with_categories(subs)
        _, wb = self.make(state)
        lists = wb["Lists"]
        column = [lists.cell(r, 5).value for r in range(2, 2 + len(names) + 2) if lists.cell(r, 5).value]   # Food & Drink
        self.assertEqual(sorted(names + ["Coffee", "Groceries"]), column)

    def test_the_period_metadata(self):
        state = ledger(txn(CHECKING, 1, "1"), txn(CHECKING, 15, "1"))
        _, wb = self.make(state, [CHECKING])
        lists = wb["Lists"]
        self.assertEqual((15 / 7, 1), (lists["F2"].value, lists["F3"].value))

    def test_the_categories_table_lists_every_subcategory_with_its_type(self):
        _, wb = self.make(self.full_state())
        ws = wb["Categories"]
        self.assertEqual("A2:D5", ws.tables["CatTypes"].ref)
        rows = [tuple(c.value for c in r) for r in ws.iter_rows(min_row=3, max_row=5)]
        self.assertEqual([("Employment > Salary", "Employment", "Salary", "Income"),
                          ("Food & Drink > Coffee", "Food & Drink", "Coffee", "Expense"),
                          ("Food & Drink > Groceries", "Food & Drink", "Groceries", "Expense")], rows)

    def test_a_summary_sheet_has_a_category_table_and_a_subcategory_table(self):
        _, wb = self.make(self.full_state())
        ws = wb["Expenses"]
        self.assertEqual({"CatExpense1", "SubExpense1"}, set(ws.tables))
        # Category table: header on row 4, Food & Drink, Uncategorized, then the grand total.
        self.assertEqual("A4:F6", ws.tables["CatExpense1"].ref)
        self.assertEqual(["Food & Drink", "Uncategorized", "GRAND TOTAL"], [ws.cell(r, 1).value for r in (5, 6, 7)])
        self.assertEqual('=SUMPRODUCT((TxnAll[Type]="Expense")*(TxnAll[Category]=A5))', ws["B5"].value)
        self.assertEqual('=SUMPRODUCT((TxnAll[Type]="Expense")*(TxnAll[Category]="")*TxnAll[Amount ($)])', ws["C6"].value)
        self.assertEqual("=SUBTOTAL(9,C5:C6)", ws["C7"].value)
        self.assertEqual("=IFERROR(C5/$C$7,0)", ws["D5"].value)
        # Subcategory table follows: Coffee, Groceries, Uncategorized, total.
        self.assertEqual("A11:G14", ws.tables["SubExpense1"].ref)
        self.assertEqual([("Food & Drink", "Coffee"), ("Food & Drink", "Groceries"), (None, "Uncategorized")],   # an empty cell reads back as None
                         [(ws.cell(r, 1).value, ws.cell(r, 2).value) for r in (12, 13, 14)])
        self.assertEqual("=SUBTOTAL(9,D12:D14)", ws["D15"].value)
        self.assertIn("(TxnAll[Subcategory]=B12)", ws["C12"].value)

    def test_each_type_has_its_own_sheet_and_filter(self):
        _, wb = self.make(self.full_state())
        for sheet, kind in {"Income": "Income", "Expenses": "Expense", "Savings": "Savings", "Transfers": "Transfer"}.items():
            with self.subTest(sheet):
                self.assertIn(f'TxnAll[Type]="{kind}"', wb[sheet]["B5"].value)
        self.assertEqual("Employment", wb["Income"]["A5"].value)
        self.assertEqual("Uncategorized", wb["Savings"]["A5"].value)   # no savings categories: only the catch-all row

    def test_titles(self):
        _, wb = self.make(self.full_state())
        self.assertEqual("All Accounts — Income", wb["Income"]["A1"].value)
        _, wb = self.make(self.full_state(), [CARD])
        self.assertEqual("Account: Card — Income", wb["Income"]["A1"].value)
        _, wb = self.make(self.full_state(), [CARD], title="Mine")
        self.assertEqual("Mine — Income", wb["Income"]["A1"].value)

    def test_the_account_column_can_be_forced(self):
        _, wb = self.make(self.full_state(), [CARD], include_account_column=True)
        self.assertEqual("Account", wb["Transactions"]["A1"].value)
        _, wb = self.make(self.full_state(), include_account_column=False)
        self.assertEqual("Date", wb["Transactions"]["A1"].value)

    def test_the_date_range_limits_the_rows_and_the_count(self):
        result, wb = self.make(self.full_state(), date_range=(date(2026, 1, 2), date(2026, 1, 3)))
        self.assertEqual(2, result.written)
        self.assertEqual("A1:L3", wb["Transactions"].tables["TxnAll"].ref)

    def test_an_empty_ledger_still_makes_a_valid_workbook(self):
        result, wb = self.make(LedgerState())
        self.assertEqual(0, result.written)
        self.assertEqual({}, dict(wb["Transactions"].tables))
        self.assertEqual({}, dict(wb["Categories"].tables))
        self.assertEqual("Uncategorized", wb["Expenses"]["A5"].value)

    def test_an_account_that_is_not_in_the_ledger_is_refused(self):
        stranger = AccountRecord(uuid4(), "Stranger", AccountType.CASH)
        with self.assertRaises(LookupError):
            ExcelReport().export(ledger(), self.path, [stranger])
        self.assertFalse(self.path.exists())

    def test_the_report_leaves_the_ledger_alone(self):
        state = self.full_state()
        before = (state.transactions, state.categorizations, state.categories)
        self.make(state)
        self.assertEqual(before, (state.transactions, state.categorizations, state.categories))
        self.assertTrue(all(a is b for a, b in zip(before, (state.transactions, state.categorizations, state.categories))))

    def test_formulas_are_recalculated_when_the_file_opens(self):
        _, wb = self.make(self.full_state())
        self.assertTrue(wb.calculation.fullCalcOnLoad)


class TestSharedAccountNames(TestCase):
    def setUp(self):
        from budgie.ledger.records.person import PersonRecord
        self.ana, self.ben = PersonRecord(uuid4(), "Ana", "#1D9E75"), PersonRecord(uuid4(), "Ben", "#378ADD")
        self.mine = AccountRecord(uuid4(), "Checking", AccountType.CHECKING, owner_id=self.ana.id)
        self.theirs = AccountRecord(uuid4(), "Checking", AccountType.CHECKING, owner_id=self.ben.id)
        state = LedgerState().with_persons([self.ana, self.ben]).with_accounts([self.mine, self.theirs])
        self.state = state.with_transactions([txn(self.mine, 1, "-1"), txn(self.theirs, 2, "-2")])

    def test_rows_carry_the_label_so_two_accounts_of_one_name_stay_apart(self):
        rows = build_rows(self.state, [self.mine, self.theirs])
        self.assertEqual(["Checking (Ana)", "Checking (Ben)"], [r.account for r in rows])

    def test_the_title_of_a_one_account_report_and_the_account_list_use_the_label(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "report.xlsx"
            ExcelReport().export(self.state, path, [self.theirs])
            workbook = load_workbook(path)
        self.assertEqual("Account: Checking (Ben) — Income", workbook["Income"]["A1"].value)
        self.assertEqual(["Checking (Ben)"], [c.value for c in workbook["Lists"]["C"][1:] if c.value])
