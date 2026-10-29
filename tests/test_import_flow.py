"""The logic behind the import wizard: reading a statement, planning it, describing its rows."""
import tempfile
from decimal import Decimal
from pathlib import Path
from unittest import TestCase
from uuid import uuid4

from budgie.gui.logic.import_flow import HELD, KNOWN, NEW, PROBLEM, build_preview, read_headers
from budgie.readers.parsed import ColumnMapping
from budgie.ledger.records.account import AccountRecord, AccountType, SignConvention
from budgie.ledger.state import LedgerState

LAYOUT = ColumnMapping(date="Date", amount="Amount", description="Description", merchant="Merchant")

STATEMENT = (
    "Date,Description,Amount,Merchant\n"
    "2026-01-02,COFFEE,-4.50,Joe\n"
    "2026-01-03,GROCER,-30.00,Shop\n"
    "2026-01-04,STREAMING,-9.99,Net\n"
    "2026-01-05,PAY,1000.00,Boss\n"
)


class FlowCase(TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.account = AccountRecord(uuid4(), "Main", AccountType.CHECKING)
        self.state = LedgerState().with_accounts([self.account])

    def write(self, text, name="statement.csv", encoding="utf-8"):
        path = Path(self.folder.name) / name
        path.write_text(text, encoding=encoding)
        return path

    def preview(self, text=STATEMENT, layout=LAYOUT, **kw):
        return build_preview(self.state, self.account.id, self.write(text), layout, **kw)

    def import_all(self, text=STATEMENT):
        plan = self.preview(text).plan
        self.state = plan.verdict()(self.state)


class TestHeaders(FlowCase):
    def test_the_header_and_the_detected_delimiter(self):
        headers, delimiter = read_headers(self.write("A;B;C\n1;2;3\n4;5;6\n"))
        self.assertEqual((["A", "B", "C"], ";"), (headers, delimiter))

    def test_an_explicit_delimiter_is_used(self):
        headers, delimiter = read_headers(self.write("A,B\n1,2\n"), ",")
        self.assertEqual((["A", "B"], ","), (headers, delimiter))

    def test_a_missing_file_raises_an_oserror(self):
        with self.assertRaises(OSError):
            read_headers(Path(self.folder.name) / "nope.csv")


class TestPreview(FlowCase):
    def test_a_clean_statement_is_all_new(self):
        preview = self.preview()
        self.assertEqual(("", 4, 4), (preview.error, preview.total, preview.count(NEW)))
        self.assertTrue(preview.importable)
        self.assertEqual(["COFFEE", "GROCER", "STREAMING", "PAY"], [r.description for r in preview.rows])
        self.assertEqual("2026-01-02", preview.rows[0].date)

    def test_amounts_follow_the_accounts_sign_convention(self):
        self.account = AccountRecord(uuid4(), "Card", AccountType.CREDIT_CARD)
        self.state = LedgerState().with_accounts([self.account])
        rows = self.preview("Date,Description,Amount\n2026-01-02,SHOP,12.00\n",
                            ColumnMapping(date="Date", amount="Amount", description="Description")).rows
        self.assertEqual(-12.0, rows[0].amount)   # a card file writes expenses as positive

    def test_a_sign_chosen_in_the_dialog_beats_the_account(self):
        self.account = AccountRecord(uuid4(), "Card", AccountType.CREDIT_CARD)
        self.state = LedgerState().with_accounts([self.account])
        rows = self.preview("Date,Description,Amount\n2026-01-02,SHOP,12.00\n",
                            ColumnMapping(date="Date", amount="Amount", description="Description"),
                            sign=SignConvention.NegativeIsExpense).rows
        self.assertEqual(12.0, rows[0].amount)

    def test_rows_already_in_the_ledger_are_known_by_bank_id(self):
        text = "Date,Description,Amount,Ref\n2026-01-02,COFFEE,-4.50,A1\n2026-01-03,GROCER,-30.00,A2\n"
        layout = ColumnMapping(date="Date", amount="Amount", description="Description", ext_id="Ref")
        plan = self.preview(text, layout).plan
        self.state = plan.verdict()(self.state)
        again = self.preview(text + "2026-01-04,NEW ONE,-1.00,A3\n", layout)
        self.assertEqual([KNOWN, KNOWN, NEW], [r.status for r in again.rows])
        self.assertEqual(1, len(again.plan.fresh))

    def test_a_run_of_rows_already_imported_is_held_back(self):
        self.import_all()
        again = self.preview()
        self.assertEqual(4, again.count(HELD))
        self.assertTrue(again.importable)   # nothing is new, but the user may release the held-back rows
        self.assertEqual(0, len(again.plan.fresh))
        self.assertEqual(1, len(again.plan.suspected))

    def test_a_file_with_nothing_to_add_and_nothing_held_back_is_not_importable(self):
        text = "Date,Description,Amount,Ref\n2026-01-02,COFFEE,-4.50,A1\n"
        layout = ColumnMapping(date="Date", amount="Amount", description="Description", ext_id="Ref")
        self.state = self.preview(text, layout).plan.verdict()(self.state)
        only_known = self.preview(text, layout)
        self.assertEqual([KNOWN], [r.status for r in only_known.rows])
        self.assertFalse(only_known.importable)
        self.assertFalse(self.preview("Date,Description,Amount,Merchant\n").importable)   # a header and nothing else

    def test_a_bad_row_is_shown_with_its_line_and_reason_not_raised(self):
        text = STATEMENT + "2026-01-06,BROKEN,abc,Shop\n"
        preview = self.preview(text)
        bad = [r for r in preview.rows if r.status == PROBLEM]
        self.assertEqual(1, len(bad))
        self.assertEqual((6, "abc"), (bad[0].line, bad[0].description))
        self.assertIn("Amount", bad[0].detail)
        self.assertTrue(preview.importable)   # the good rows can still be imported

    def test_rows_and_problems_come_in_file_order(self):
        text = ("Date,Description,Amount,Merchant\n"
                "2026-01-02,A,-1.00,\n"
                "2026-01-03,B,oops,\n"
                "2026-01-04,C,-3.00,\n")
        preview = self.preview(text)
        self.assertEqual([2, 3, 4], [r.line for r in preview.rows])
        self.assertEqual([NEW, PROBLEM, NEW], [r.status for r in preview.rows])

    def test_a_wrong_column_name_is_an_error_not_an_exception(self):
        preview = self.preview(layout=ColumnMapping(date="When", amount="Amount", description="Description"))
        self.assertIsNone(preview.plan)
        self.assertIn("When", preview.error)
        self.assertFalse(preview.importable)
        self.assertEqual((), preview.rows)

    def test_an_ambiguous_date_order_offers_the_candidates(self):
        text = "Date,Description,Amount\n03/04/2026,A,-1.00\n05/06/2026,B,-2.00\n"
        layout = ColumnMapping(date="Date", amount="Amount", description="Description")
        preview = self.preview(text, layout)
        self.assertIsNone(preview.plan)
        self.assertEqual({"%d/%m/%Y", "%m/%d/%Y"}, set(preview.date_candidates))

    def test_choosing_a_date_format_settles_the_ambiguity(self):
        text = "Date,Description,Amount\n03/04/2026,A,-1.00\n05/06/2026,B,-2.00\n"
        layout = ColumnMapping(date="Date", amount="Amount", description="Description", date_format="%d/%m/%Y")
        preview = self.preview(text, layout)
        self.assertEqual("2026-04-03", preview.rows[0].date)

    def test_a_file_that_is_not_a_table_is_an_error(self):
        preview = self.preview("")
        self.assertIsNone(preview.plan)
        self.assertTrue(preview.error)

    def test_planning_never_changes_the_ledger(self):
        before = self.state
        self.preview()
        self.assertIs(before, self.state)

    def test_the_plan_applies_to_the_state_it_was_made_for(self):
        preview = self.preview()
        self.assertTrue(preview.plan.is_current(self.state))
        after = preview.plan.verdict()(self.state)
        self.assertEqual(4, len(after.transactions))
        self.assertEqual(Decimal("-4.50"), min(t.amount for t in after.transactions.values() if t.description == "COFFEE"))
