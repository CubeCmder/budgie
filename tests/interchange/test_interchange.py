import tempfile
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from unittest import TestCase
from uuid import uuid4

from budgie.ledger.ids import AccountId
from budgie.interchange import Batch, Export, Import, Plan, Problem, StalePlanError, Verdict, plan_batch
from budgie.interchange.formats.csv_format import CsvFormat
from budgie.interchange.subjects.transactions import DEFAULT_MIN_RUN, TransactionSubject
from budgie.readers.parsed import ColumnMapping, ParsedTransaction
from budgie.ledger.records.account import AccountRecord, AccountType, SignConvention
from budgie.session.session import Session
from budgie.ledger.state import LedgerState


def row(day: int, amount: str, description: str, ext_id: str = "", line: int = 0) -> ParsedTransaction:
    """A parsed row in March 2025."""
    return ParsedTransaction(datetime(2025, 3, day), Decimal(amount), description, "", "", ext_id, ["raw"], line)


def make_state(kind: AccountType = AccountType.CHECKING) -> tuple[LedgerState, AccountId]:
    account_id: AccountId = uuid4()
    return LedgerState().with_accounts([AccountRecord(account_id, "Main", kind)]), account_id


def plan_of(state: LedgerState, account_id: AccountId, rows: list[ParsedTransaction], **kw: object) -> Plan:
    return plan_batch(TransactionSubject(account_id, **kw), state, Batch(tuple(rows)))  # type: ignore[arg-type]


def loaded(rows: list[ParsedTransaction], kind: AccountType = AccountType.CHECKING) -> tuple[LedgerState, AccountId]:
    """A state whose account already holds ``rows``."""
    state, account_id = make_state(kind)
    return plan_of(state, account_id, rows).verdict()(state), account_id


def descriptions(placed) -> list[str]:
    return [p.record.description for p in placed]


FILE = [row(1, "-4.50", "COFFEE"), row(2, "-20.00", "GROCER"), row(3, "-9.99", "STREAMING"), row(4, "1000", "PAY")]


class TestBuild(TestCase):
    def build(self, item, kind=AccountType.CHECKING, **kw):
        state, account_id = make_state(kind)
        return TransactionSubject(account_id, **kw).build(state, item), account_id

    def test_copies_fields_and_strips_text(self):
        item = ParsedTransaction(datetime(2025, 3, 1), Decimal("-4.50"), " COFFEE ", " Joe ", " n ", "", ["raw"])
        record, account_id = self.build(item)
        self.assertEqual((account_id, datetime(2025, 3, 1, tzinfo=timezone.utc), Decimal("-4.50"), "COFFEE", "Joe", "n"),
                         (record.account_id, record.date, record.amount, record.description, record.merchant, record.notes))

    def test_external_id_is_carried_and_blank_means_none(self):
        self.assertEqual("R-1", self.build(row(1, "1", "X", ext_id=" R-1 "))[0].external_id)
        self.assertIsNone(self.build(row(1, "1", "X"))[0].external_id)

    def test_credit_card_accounts_flip_the_sign(self):
        self.assertEqual(Decimal("-12.00"), self.build(row(1, "12.00", "SHOP"), AccountType.CREDIT_CARD)[0].amount)
        self.assertEqual(Decimal("5.00"), self.build(row(1, "-5.00", "REFUND"), AccountType.CREDIT_CARD)[0].amount)

    def test_sign_convention_can_be_overridden(self):
        record, _ = self.build(row(1, "12.00", "SHOP"), AccountType.CREDIT_CARD, sign_convention=SignConvention.NegativeIsExpense)
        self.assertEqual(Decimal("12.00"), record.amount)

    def test_the_accounts_own_sign_convention_beats_its_type(self):
        state = LedgerState().with_accounts([AccountRecord(
            uuid4(), "Visa", AccountType.CREDIT_CARD, sign_convention=SignConvention.NegativeIsExpense)])
        (account_id,) = state.accounts
        self.assertEqual(Decimal("12.00"), TransactionSubject(account_id).build(state, row(1, "12.00", "SHOP")).amount)

    def test_the_importers_convention_beats_the_accounts_own(self):
        state = LedgerState().with_accounts([AccountRecord(
            uuid4(), "Visa", AccountType.CREDIT_CARD, sign_convention=SignConvention.NegativeIsExpense)])
        (account_id,) = state.accounts
        subject = TransactionSubject(account_id, SignConvention.PositiveIsExpense)
        self.assertEqual(Decimal("-12.00"), subject.build(state, row(1, "12.00", "SHOP")).amount)

    def test_zero_stays_plain_zero(self):
        self.assertEqual("0.00", str(self.build(row(1, "0.00", "X"), AccountType.CREDIT_CARD)[0].amount))

    def test_every_record_gets_its_own_id(self):
        state, account_id = make_state()
        subject = TransactionSubject(account_id)
        self.assertNotEqual(subject.build(state, row(1, "1", "X")).id, subject.build(state, row(1, "1", "X")).id)


class TestSubjectValidation(TestCase):
    def test_unknown_account_raises(self):
        with self.assertRaises(LookupError):
            plan_of(LedgerState(), uuid4(), FILE)

    def test_min_run_must_be_positive(self):
        with self.assertRaises(ValueError):
            TransactionSubject(uuid4(), min_run=0)


class TestPlanBasics(TestCase):
    def test_everything_is_new_in_an_empty_account(self):
        state, account_id = make_state()
        plan = plan_of(state, account_id, FILE)
        self.assertEqual(4, len(plan.fresh))
        self.assertFalse(plan.needs_decision)

    def test_positions_follow_the_batch(self):
        state, account_id = make_state()
        self.assertEqual([0, 1, 2, 3], [p.position for p in plan_of(state, account_id, FILE).fresh])

    def test_applying_adds_the_records_to_the_account(self):
        state, account_id = loaded(FILE)
        self.assertEqual(4, len(list(state.index.txns_for_account(account_id))))

    def test_empty_batch_changes_nothing(self):
        state, account_id = make_state()
        self.assertIs(state, plan_of(state, account_id, []).verdict()(state))

    def test_identical_rows_in_one_file_are_all_kept(self):
        state, account_id = make_state()
        plan = plan_of(state, account_id, [row(1, "-4.50", "COFFEE")] * 3)
        self.assertEqual(3, len(plan.fresh))
        self.assertFalse(plan.needs_decision)


class TestOverlapDetection(TestCase):
    def setUp(self) -> None:
        self.state, self.account_id = loaded(FILE)

    def plan(self, rows, **kw):
        return plan_of(self.state, self.account_id, rows, **kw)

    def test_reimporting_the_same_file_quarantines_everything(self):
        plan = self.plan(FILE)
        self.assertEqual((), plan.fresh)
        self.assertEqual([4], [len(run) for run in plan.suspected])
        self.assertTrue(plan.needs_decision)

    def test_a_run_points_at_the_transactions_it_matched(self):
        run = self.plan(FILE).suspected[0]
        self.assertEqual(["COFFEE", "GROCER", "STREAMING", "PAY"], [self.state.transactions[i].description for i in run.existing])

    def test_overlapping_file_splits_into_new_and_suspected(self):
        plan = self.plan(FILE[1:] + [row(5, "-3.00", "BUS"), row(6, "-8.00", "LUNCH")])
        self.assertEqual(["BUS", "LUNCH"], descriptions(plan.fresh))
        self.assertEqual((0, 3), (plan.suspected[0].start, len(plan.suspected[0])))

    def test_new_rows_before_the_overlap_stay_new(self):
        plan = self.plan([row(7, "-1.00", "NEW"), *FILE[:3]])
        self.assertEqual(["NEW"], descriptions(plan.fresh))
        self.assertEqual(1, plan.suspected[0].start)

    def test_a_short_coincidence_is_not_suspected(self):
        plan = self.plan([FILE[0], row(9, "-1.00", "OTHER"), FILE[1], FILE[2]])
        self.assertEqual(4, len(plan.fresh))
        self.assertFalse(plan.needs_decision)

    def test_run_length_threshold_is_configurable(self):
        rows = [FILE[0], row(9, "-1.00", "OTHER"), FILE[1]]
        self.assertFalse(self.plan(rows).needs_decision)
        self.assertTrue(self.plan(rows, min_run=1).needs_decision)
        self.assertEqual(3, DEFAULT_MIN_RUN)

    def test_run_detection_can_be_switched_off(self):
        plan = self.plan(FILE, min_run=None)
        self.assertEqual(4, len(plan.fresh))
        self.assertFalse(plan.needs_decision)

    def test_matching_ignores_case_whitespace_and_time_of_day(self):
        loose = [ParsedTransaction(datetime(2025, 3, 1, 13, 5), Decimal("-4.5"), "  coffee ", "", "", "", ["raw"]),
                 row(2, "-20", "Grocer"), row(3, "-9.99", "STREAMING")]
        self.assertTrue(self.plan(loose).needs_decision)

    def test_a_different_amount_or_day_is_a_different_transaction(self):
        for changed in (row(1, "-4.51", "COFFEE"), row(2, "-4.50", "COFFEE")):
            with self.subTest(changed=changed):
                plan = self.plan([changed, FILE[1], FILE[2], FILE[3]])
                self.assertEqual(1, len(plan.fresh))

    def test_a_stored_transaction_is_matched_by_at_most_one_row(self):
        state, account_id = loaded([row(1, "-4.50", "COFFEE")])
        plan = plan_of(state, account_id, [row(1, "-4.50", "COFFEE")] * 3)
        self.assertEqual(3, len(plan.fresh))
        self.assertFalse(plan.needs_decision)

    def test_other_accounts_are_not_compared(self):
        other: AccountId = uuid4()
        state = self.state.with_accounts([AccountRecord(other, "Other", AccountType.SAVINGS)])
        self.assertFalse(plan_of(state, other, FILE).needs_decision)


class TestIdentity(TestCase):
    """A bank id settles it on its own: no run is needed and no run can override it."""

    def setUp(self) -> None:
        self.state, self.account_id = loaded([row(1, "-4.50", "COFFEE", "A1"), row(2, "-20", "GROCER", "A2")])

    def plan(self, rows, **kw):
        return plan_of(self.state, self.account_id, rows, **kw)

    def test_a_single_known_id_is_a_certain_duplicate(self):
        plan = self.plan([row(1, "-4.50", "COFFEE", "A1")])
        self.assertEqual((0, 1), (len(plan.fresh), len(plan.known)))
        self.assertFalse(plan.needs_decision)

    def test_known_points_at_the_stored_transaction(self):
        known = self.plan([row(1, "-4.50", "COFFEE", "A1")]).known[0]
        self.assertEqual("A1", self.state.transactions[known.existing].external_id)

    def test_known_rows_are_never_imported_even_if_released(self):
        plan = self.plan([row(1, "-4.50", "COFFEE", "A1"), row(5, "-1", "NEW", "A9")])
        self.assertEqual(["NEW"], [r.description for r in plan.verdict(Verdict()).records])

    def test_a_new_id_is_new_even_when_the_content_matches(self):
        plan = self.plan([row(1, "-4.50", "COFFEE", "A7")] * 1 + [row(2, "-20", "GROCER", "A8")] + [row(3, "-1", "X", "A9")])
        self.assertEqual(3, len(plan.fresh))
        self.assertEqual((), plan.known)

    def test_rows_without_ids_still_use_runs(self):
        state, account_id = loaded(FILE)
        self.assertTrue(plan_of(state, account_id, FILE).needs_decision)

    def test_a_repeated_id_within_a_file_is_rejected_with_its_line(self):
        batch = Batch((row(1, "-1", "A", "Z1", 2), row(2, "-2", "B", "Z1", 3), row(3, "-3", "C", "Z2", 4)),
                      origins=(2, 3, 4))
        plan = plan_batch(TransactionSubject(self.account_id), self.state, batch)
        self.assertEqual(["A", "C"], descriptions(plan.fresh))
        self.assertEqual([3], [p.where for p in plan.problems])
        self.assertIn("Z1", plan.problems[0].value)

    def test_a_known_id_with_different_content_is_flagged_and_left_alone(self):
        plan = self.plan([row(1, "-4.99", "COFFEE", "A1"), row(2, "-20", "GROCER", "A2")])
        self.assertEqual([True, False], [k.differs for k in plan.known])
        resolution = plan.verdict()
        self.assertEqual(1, resolution.report.differing)
        self.assertIs(self.state, resolution(self.state))

    def test_a_known_row_breaks_a_run(self):
        state, account_id = loaded(FILE + [row(5, "-2", "X", "K1")])
        rows = [FILE[0], FILE[1], row(5, "-2", "X", "K1"), FILE[2], FILE[3]]
        plan = plan_of(state, account_id, rows)
        self.assertEqual((1, 4, 0), (len(plan.known), len(plan.fresh), len(plan.suspected)))  # 2 + 2 < 3
        split = plan_of(state, account_id, rows, min_run=2)
        self.assertEqual([2, 2], [len(run) for run in split.suspected])


class TestVerdict(TestCase):
    def setUp(self) -> None:
        self.state, self.account_id = loaded(FILE)
        self.rows = [row(8, "-1.00", "NEW1"), *FILE[:3], row(9, "-2.00", "NEW2")]
        self.plan = plan_of(self.state, self.account_id, self.rows)

    def count(self, state):
        return len(list(state.index.txns_for_account(self.account_id)))

    def test_default_verdict_leaves_the_run_out(self):
        self.assertEqual(6, self.count(self.plan.verdict()(self.state)))

    def test_keeping_a_run_imports_it(self):
        resolution = self.plan.verdict(Verdict(keep=frozenset({1})))
        self.assertEqual(9, self.count(resolution(self.state)))

    def test_verdict_can_be_built_from_runs(self):
        self.assertEqual(frozenset({1}), Verdict.keeping(self.plan.suspected).keep)

    def test_released_records_keep_batch_order(self):
        records = self.plan.verdict(Verdict.keeping(self.plan.suspected)).records
        self.assertEqual(["NEW1", "COFFEE", "GROCER", "STREAMING", "NEW2"], [r.description for r in records])

    def test_a_verdict_naming_a_missing_run_is_rejected(self):
        with self.assertRaises(ValueError):
            self.plan.verdict(Verdict(keep=frozenset({7})))

    def test_report_counts_what_happens_to_every_item(self):
        report = self.plan.verdict().report
        self.assertEqual((2, 0, 3), (report.added, report.known, report.quarantined))
        released = self.plan.verdict(Verdict.keeping(self.plan.suspected)).report
        self.assertEqual((5, 0, 0), (released.added, released.known, released.quarantined))

    def test_report_text_mentions_quarantine(self):
        self.assertIn("quarantined", str(self.plan.verdict().report))

    def test_label_describes_the_import(self):
        self.assertEqual("Import 2 transactions", self.plan.verdict().label)
        self.assertEqual("Mine", self.plan.verdict(label="Mine").label)

    def test_problems_are_reported_but_never_block(self):
        batch = Batch(tuple(self.rows), problems=(Problem(12, "Amount", "N/A", "Cannot parse money"),), notes=("date format guessed",))
        resolution = plan_batch(TransactionSubject(self.account_id), self.state, batch).verdict()
        self.assertEqual(6, self.count(resolution(self.state)))
        self.assertEqual(("date format guessed",), resolution.report.notes)
        self.assertEqual("line 12, 'Amount': Cannot parse money (value 'N/A')", str(resolution.report.problems[0]))
        self.assertIn("1 problem", str(resolution.report))


class TestSessionIntegration(TestCase):
    def setUp(self) -> None:
        self.state, self.account_id = loaded(FILE)
        self.plan = plan_of(self.state, self.account_id, [row(8, "-1.00", "NEW1"), *FILE[:3]])
        self.session = Session(self.state)

    def test_preview_carries_the_report_and_label(self):
        preview = self.session.preview(self.plan.verdict())
        self.assertEqual("Import 1 transactions", preview.label)
        self.assertEqual(self.plan.verdict().report, preview.report)

    def test_preview_of_an_ordinary_change_has_no_report(self):
        self.assertIsNone(self.session.preview(lambda s: s, "noop").report)

    def test_previewing_and_committing_add_the_same_records(self):
        resolution = self.plan.verdict()
        committed = self.session.commit(self.session.preview(resolution))
        added = set(committed.transactions) - set(self.state.transactions)
        self.assertEqual({r.id for r in resolution.records}, added)

    def test_one_undo_removes_the_whole_import(self):
        self.session.apply(self.plan.verdict())
        self.session.undo()
        self.assertIs(self.state, self.session.state)


class TestStalePlans(TestCase):
    """A plan is only true for the state it was made against."""

    def setUp(self) -> None:
        self.state, self.account_id = loaded(FILE)
        self.plan = plan_of(self.state, self.account_id, [row(8, "-1.00", "NEW1")])
        self.session = Session(self.state)

    def test_a_plan_is_current_for_its_own_state_only(self):
        self.assertTrue(self.plan.is_current(self.state))
        self.assertFalse(self.plan.is_current(self.state.with_accounts([AccountRecord(uuid4(), "Other", AccountType.SAVINGS)])))
        self.assertFalse(self.plan.is_current(LedgerState()))

    def test_applying_to_another_state_raises(self):
        resolution = self.plan.verdict()
        after = resolution(self.state)
        with self.assertRaises(StalePlanError):
            resolution(after)

    def test_a_change_made_since_planning_makes_the_plan_stale(self):
        self.session.apply(lambda s: s.with_accounts([AccountRecord(uuid4(), "Other", AccountType.SAVINGS)]))
        with self.assertRaises(StalePlanError):
            self.session.preview(self.plan.verdict())

    def test_a_stale_preview_changes_nothing(self):
        self.session.apply(lambda s: s.with_accounts([AccountRecord(uuid4(), "Other", AccountType.SAVINGS)]))
        current = self.session.state
        with self.assertRaises(StalePlanError):
            self.session.apply(self.plan.verdict())
        self.assertIs(current, self.session.state)

    def test_undoing_the_import_makes_the_resolution_valid_again(self):
        resolution = self.plan.verdict()
        self.session.apply(resolution)
        self.session.undo()
        self.assertEqual(1, len(resolution(self.session.state).transactions) - len(self.state.transactions))

    def test_verdict_itself_does_not_check(self):
        """Making the verdict is pure; only applying it needs the right state."""
        self.session.apply(lambda s: s.with_accounts([AccountRecord(uuid4(), "Other", AccountType.SAVINGS)]))
        self.plan.verdict()  # must not raise

    def test_replanning_against_the_new_state_works(self):
        self.session.apply(lambda s: s.with_accounts([AccountRecord(uuid4(), "Other", AccountType.SAVINGS)]))
        fresh = plan_of(self.session.state, self.account_id, [row(8, "-1.00", "NEW1")])
        self.session.apply(fresh.verdict())
        self.assertEqual(5, len(self.session.state.transactions))

    def test_an_empty_resolution_is_checked_too(self):
        empty = plan_of(self.state, self.account_id, []).verdict()
        with self.assertRaises(StalePlanError):
            empty(LedgerState())


class CsvCase(TestCase):
    """Real files in a temp directory."""

    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "file.csv"

    def write(self, text: str) -> Path:
        self.path.write_text(text, encoding="utf-8")
        return self.path


LAYOUT = ColumnMapping(date="Date", description="Description", amount="Amount", ext_id="Ref")


class TestCsvImport(CsvCase):
    def setUp(self) -> None:
        super().setUp()
        self.state, self.account_id = make_state()
        self.importer = Import(TransactionSubject(self.account_id), CsvFormat(LAYOUT))

    def test_file_to_ledger(self):
        path = self.write("Date,Description,Amount,Ref\n2025-03-01,COFFEE,-4.50,A1\n2025-03-02,GROCER,-20.00,A2\n")
        after = self.importer.prepare(self.state, path).verdict()(self.state)
        found = sorted((t.description, t.amount, t.external_id) for t in after.transactions.values())
        self.assertEqual([("COFFEE", Decimal("-4.50"), "A1"), ("GROCER", Decimal("-20.00"), "A2")], found)

    def test_bad_rows_show_up_in_the_report_and_good_rows_still_import(self):
        path = self.write("Date,Description,Amount,Ref\n2025-03-01,COFFEE,-4.50,A1\n2025-03-02,GROCER,N/A,A2\n2025-03-03,PAY,100,A3\n")
        resolution = self.importer.prepare(self.state, path).verdict()
        self.assertEqual(2, len(resolution(self.state).transactions))
        self.assertEqual([3], [p.where for p in resolution.report.problems])
        self.assertEqual("Amount", resolution.report.problems[0].field)

    def test_reader_warnings_become_notes(self):
        path = self.write("Date,Description,Amount,Ref\n03/04/2025,A,-1,A1\n03/05/2025,B,-1,A2\n")
        self.assertTrue(self.importer.prepare(self.state, path).notes)

    def test_reimporting_a_file_with_ids_is_all_known(self):
        path = self.write("Date,Description,Amount,Ref\n2025-03-01,COFFEE,-4.50,A1\n2025-03-02,GROCER,-20.00,A2\n")
        state = self.importer.prepare(self.state, path).verdict()(self.state)
        again = self.importer.prepare(state, path)
        self.assertEqual((0, 2, False), (len(again.fresh), len(again.known), again.needs_decision))
        self.assertIs(state, again.verdict()(state))

    def test_a_layout_that_does_not_fit_the_file_raises(self):
        path = self.write("Posted,Memo,Value\n2025-03-01,A,1\n")
        with self.assertRaises(ValueError):
            self.importer.prepare(self.state, path)

    def test_a_missing_file_raises(self):
        with self.assertRaises(OSError):
            self.importer.prepare(self.state, Path(self.directory.name) / "nope.csv")

    def test_prepare_batch_plans_an_already_read_batch(self):
        plan = self.importer.prepare_batch(self.state, Batch((row(1, "-1", "X"),)))
        self.assertEqual(1, len(plan.fresh))


class TestCsvExport(CsvCase):
    def setUp(self) -> None:
        super().setUp()
        self.state, self.account_id = loaded(
            [row(2, "-20.00", "GROCER", "A2"), row(1, "-4.50", "COFFEE", "A1"), row(3, "1000", "PAY, MARCH", "A3")]
        )

    def export(self, layout=LAYOUT, **kw):
        return Export(TransactionSubject(self.account_id), CsvFormat(layout, **kw))

    def test_writes_the_layout_header_and_rows_oldest_first(self):
        count = self.export().run(self.state, self.path).written
        lines = self.path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(3, count)
        self.assertEqual("Date,Description,Amount,Ref", lines[0])
        self.assertEqual(["2025-03-01,COFFEE,-4.50,A1", "2025-03-02,GROCER,-20.00,A2", '2025-03-03,"PAY, MARCH",1000,A3'], lines[1:])

    def test_what_is_written_can_be_imported_again_unchanged(self):
        self.export().run(self.state, self.path)
        fresh_state, account_id = make_state()
        importer = Import(TransactionSubject(account_id), CsvFormat(LAYOUT))
        after = importer.prepare(fresh_state, self.path).verdict()(fresh_state)
        key = lambda t: (t.date, t.description, t.amount, t.external_id)
        self.assertEqual(sorted(map(key, self.state.transactions.values())), sorted(map(key, after.transactions.values())))

    def test_round_trip_through_a_credit_card_keeps_the_sign(self):
        """The file shows what the bank shows (positive purchases); the ledger stores expenses negative."""
        state, account_id = make_state(AccountType.CREDIT_CARD)
        subject = TransactionSubject(account_id)
        state = Import(subject, CsvFormat(LAYOUT)).prepare_batch(state, Batch((row(1, "12.00", "SHOP", "C1"),))).verdict()(state)
        self.assertEqual(Decimal("-12.00"), next(iter(state.transactions.values())).amount)
        Export(subject, CsvFormat(LAYOUT)).run(state, self.path)
        self.assertIn("2025-03-01,SHOP,12.00,C1", self.path.read_text(encoding="utf-8"))

    def test_where_filters_and_the_count_says_how_many(self):
        count = self.export().run(self.state, self.path, where=lambda t: t.amount < 0).written
        self.assertEqual(2, count)
        self.assertNotIn("PAY", self.path.read_text(encoding="utf-8"))

    def test_optional_columns_follow_the_layout(self):
        bare = ColumnMapping(date="When", description="What", amount="HowMuch")
        self.export(bare).run(self.state, self.path)
        self.assertEqual("When,What,HowMuch", self.path.read_text(encoding="utf-8").splitlines()[0])

    def test_decimal_comma_layout_and_delimiter(self):
        euro = ColumnMapping(date="Date", description="Description", amount="Amount", decimal_separator=",", date_format="%d/%m/%Y")
        self.export(euro, delimiter=";").run(self.state, self.path)
        lines = self.path.read_text(encoding="utf-8").splitlines()
        self.assertEqual("Date;Description;Amount", lines[0])
        self.assertEqual("01/03/2025;COFFEE;-4,50", lines[1])

    def test_an_existing_file_is_replaced(self):
        self.path.write_text("old\n" * 50, encoding="utf-8")
        self.export().run(self.state, self.path)
        self.assertNotIn("old", self.path.read_text(encoding="utf-8"))

    def test_exporting_an_unknown_account_raises(self):
        with self.assertRaises(LookupError):
            Export(TransactionSubject(uuid4()), CsvFormat(LAYOUT)).run(self.state, self.path)
