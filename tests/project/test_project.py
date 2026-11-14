"""The project file: a ledger state in SQLite, saved incrementally, versioned and migratable."""
import json
import sqlite3
import tempfile
from contextlib import closing
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from uuid import UUID, uuid4

from budgie.ledger.records.categorization import Categorization, CategorizationSource
from budgie.project import AutoSave, ProjectError, ProjectFile, SaveResult, SCHEMA_VERSION
from budgie.project import migrations, specs
from budgie.project.tables import TABLES
from budgie.ledger.records.account import AccountRecord, AccountType, SignConvention
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord, Necessity
from budgie.ledger.records.goals import GoalRecord, GoalUnit
from budgie.ledger.records.groups import GroupRecord, MembershipRecord, MembershipSource
from budgie.ledger.records.person import PersonRecord
from budgie.ledger.records.rules import (
    AllOf, AmountConstraint, AnyOf, DateConstraint, Direction, KeywordSpec, MatchField, Not, RegexSpec, RuleRecord,
)
from budgie.ledger.records.transaction import TransactionRecord
from budgie.session.session import Session
from budgie.ledger.state import LedgerState
from budgie.utils.timeutil import UTC

STORES = ("persons", "accounts", "transactions", "categories", "categorizations", "rules", "groups", "memberships", "goals")


def contents(state: LedgerState) -> dict[str, dict]:
    """Every store as a plain dict, for comparing states (states themselves compare by identity)."""
    return {name: dict(getattr(state, name)) for name in STORES}


def rich_state() -> LedgerState:
    """A state that uses every kind of field and value the file has to keep."""
    pat, sam = PersonRecord(uuid4(), "Pat", "#112233"), PersonRecord(uuid4(), "Sam", "#abcdef")
    main = AccountRecord(uuid4(), "Main", AccountType.CHECKING, "RBC", "1234", "everyday", True, pat.id)
    card = AccountRecord(uuid4(), "Visa", AccountType.CREDIT_CARD, "", "", "", False, None)
    expense = CategoryRecord(uuid4(), "Expense", CategoryLevel.One)
    food = CategoryRecord(uuid4(), "Food", CategoryLevel.Two, expense.id, "Eating")
    groceries = CategoryRecord(uuid4(), "Groceries", CategoryLevel.Three, food.id, "Café & épicerie")
    income = CategoryRecord(uuid4(), "Income", CategoryLevel.One)
    detached = RuleRecord(uuid4(), uuid4(), RegexSpec("orphan"))                      # its category does not exist
    r_regex = RuleRecord(uuid4(), groceries.id, RegexSpec("DÉPÔT", MatchField.MERCHANT), 90.5, 3, False)
    r_nested = RuleRecord(uuid4(), food.id, AllOf((RegexSpec("a"), Not(KeywordSpec("b", 55.5)), AnyOf((RegexSpec("c"), KeywordSpec("d"))))))
    r_limited = RuleRecord(uuid4(), groceries.id, KeywordSpec("iga", 60.0), 80.0, 2, True, (
        AmountConstraint(Decimal("20"), Decimal("100.50"), Direction.EXPENSE),
        DateConstraint(frozenset({0, 4}), frozenset({1, 15}), date(2026, 1, 1), date(2026, 12, 31))))
    t1 = TransactionRecord(uuid4(), main.id, datetime(2025, 3, 4, tzinfo=UTC), Decimal("-4.50"), "COFFEE ☕", "Joe", "n", "T-1", "BANK-1")
    t2 = TransactionRecord(uuid4(), main.id, datetime(2025, 3, 5, 13, 45, 7, 123456, tzinfo=timezone(timedelta(hours=-5))),
                           Decimal("0.10"), "", "", "", None, None)
    t3 = TransactionRecord(uuid4(), card.id, datetime(2025, 3, 6, tzinfo=UTC), Decimal("1E+2"), "BIG")
    state = (LedgerState().with_persons([pat, sam]).with_accounts([main, card])
             .with_categories([expense, food, groceries, income]).with_rules([detached, r_regex, r_nested, r_limited])
             .with_transactions([t1, t2, t3]))
    condo = GroupRecord(uuid4(), "Condo – été", "#7F77DD", "closing & furniture")
    renos = GroupRecord(uuid4(), "Renos")
    state = state.with_groups([condo, renos]).with_memberships([
        MembershipRecord(condo.id, t1.id), MembershipRecord(condo.id, t3.id), MembershipRecord(renos.id, t1.id, MembershipSource.RULE)])
    state = state.with_goals([
        GoalRecord(uuid4(), Decimal("500.25"), category_id=food.id, per=GoalUnit.MONTH),
        GoalRecord(uuid4(), Decimal("1E+3"), category_id=groceries.id, per=GoalUnit.YEAR),
        GoalRecord(uuid4(), Decimal("20000.00"), group_id=condo.id),                     # a total: no unit
        GoalRecord(uuid4(), Decimal("9007199254740993.01"), group_id=renos.id, per=GoalUnit.QUARTER)])   # more digits than a float keeps
    return state.with_categorizations({
        t1.id: Categorization(groceries.id, CategorizationSource.AUTO_REGEX, 87.25, "DÉPÔT", r_regex.id),
        t2.id: Categorization(food.id, CategorizationSource.MANUAL),
    })


class ProjectCase(TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "ledger.budgie"

    def rows(self, table: str) -> list[tuple]:
        with closing(sqlite3.connect(self.path)) as connection:
            return connection.execute(f"SELECT * FROM {table}").fetchall()

    def sql(self, statement: str, *parameters) -> None:
        with closing(sqlite3.connect(self.path)) as connection:
            connection.execute(statement, parameters)
            connection.commit()

    def reopen(self) -> LedgerState:
        return ProjectFile.open(self.path)[1]


class TestRoundTrip(ProjectCase):
    def test_every_store_comes_back_equal(self):
        state = rich_state()
        ProjectFile.create(self.path, state)
        self.assertEqual(contents(state), contents(self.reopen()))

    def test_an_empty_ledger(self):
        ProjectFile.create(self.path)
        loaded = self.reopen()
        self.assertEqual({name: {} for name in STORES}, contents(loaded))

    def test_decimals_keep_their_exact_form(self):
        state = rich_state()
        ProjectFile.create(self.path, state)
        amounts = sorted(str(t.amount) for t in self.reopen().transactions.values())
        self.assertEqual(sorted(str(t.amount) for t in state.transactions.values()), amounts)
        self.assertIn("0.10", amounts)       # the trailing zero survives
        self.assertIn("1E+2", amounts)

    def test_dates_keep_their_instant_to_the_microsecond_and_are_utc(self):
        state = rich_state()
        ProjectFile.create(self.path, state)
        for loaded in self.reopen().transactions.values():
            original = state.transactions[loaded.id]
            self.assertEqual(original.date, loaded.date)
            self.assertEqual(UTC, loaded.date.tzinfo)
        self.assertIn(123456, {t.date.microsecond for t in self.reopen().transactions.values()})

    def test_dates_are_stored_as_sortable_utc_text(self):
        ProjectFile.create(self.path, rich_state())
        stored = [row[2] for row in self.rows("transactions")]
        self.assertTrue(all(text.endswith("+00:00") for text in stored))

    def test_unicode_and_empty_text(self):
        state = rich_state()
        ProjectFile.create(self.path, state)
        loaded = self.reopen()
        self.assertEqual({"COFFEE ☕", "", "BIG"}, {t.description for t in loaded.transactions.values()})
        self.assertIn("Café & épicerie", {c.description for c in loaded.categories.values()})

    def test_none_and_empty_text_stay_different(self):
        state = rich_state()
        ProjectFile.create(self.path, state)
        loaded = self.reopen()
        by_description = {t.description: t for t in loaded.transactions.values()}
        self.assertIsNone(by_description[""].transfer_id)
        self.assertEqual("T-1", by_description["COFFEE ☕"].transfer_id)
        self.assertIsNone(loaded.categorizations[by_description[""].id].matched_pattern)

    def test_rules_of_every_kind_and_a_detached_one_survive(self):
        state = rich_state()
        ProjectFile.create(self.path, state)
        loaded = self.reopen()
        self.assertEqual(state.rules, loaded.rules)
        detached = [r for r in loaded.rules.values() if r.category_id not in loaded.categories]
        self.assertEqual(1, len(detached))

    def test_floats_booleans_and_enums(self):
        state = rich_state()
        ProjectFile.create(self.path, state)
        loaded = self.reopen()
        self.assertEqual(87.25, next(z.confidence for z in loaded.categorizations.values() if z.matched_rule_id))
        self.assertEqual({True, False}, {a.is_active for a in loaded.accounts.values()})
        self.assertEqual({AccountType.CHECKING, AccountType.CREDIT_CARD}, {a.type for a in loaded.accounts.values()})
        self.assertEqual({CategoryLevel.One, CategoryLevel.Two, CategoryLevel.Three}, {c.level for c in loaded.categories.values()})

    def test_the_loaded_state_is_fully_usable(self):
        ProjectFile.create(self.path, rich_state())
        loaded = self.reopen()
        loaded.verify_index()
        self.assertEqual(2, len(loaded.index.txns_for_account(next(a.id for a in loaded.accounts.values() if a.name == "Main"))))
        again = loaded.without_persons([next(iter(loaded.persons))])   # cascades work on a loaded state
        again.verify_index()

    def test_open_returns_a_clean_project(self):
        ProjectFile.create(self.path, rich_state())
        project, state = ProjectFile.open(self.path)
        self.assertIs(state, project.saved_state)
        self.assertFalse(project.is_dirty(state))


class TestIncrementalSave(ProjectCase):
    def setUp(self) -> None:
        super().setUp()
        self.state = rich_state()
        self.project = ProjectFile.create(self.path, self.state)
        self.main = next(a for a in self.state.accounts.values() if a.name == "Main")

    def added_transaction(self, state: LedgerState, description: str = "NEW") -> tuple[LedgerState, TransactionRecord]:
        t = TransactionRecord(uuid4(), self.main.id, datetime(2025, 4, 1, tzinfo=UTC), Decimal("-1"), description)
        return state.with_transactions([t]), t

    def test_saving_an_unchanged_state_writes_and_opens_nothing(self):
        with patch("budgie.project.file._connect", side_effect=AssertionError("the file must not be opened")):
            self.assertEqual(SaveResult(), self.project.save(self.state))

    def test_only_the_changed_rows_are_written(self):
        after, new = self.added_transaction(self.state)
        with patch("budgie.project.file._write", wraps=__import__("budgie.project.file", fromlist=["_write"])._write) as spy:
            result = self.project.save(after)
        changes = spy.call_args.args[1]
        self.assertEqual({new.id}, set(changes.transactions.added))
        self.assertEqual((0, 0), (len(changes.persons.added), len(changes.accounts.added)))
        self.assertEqual(SaveResult(inserted=1), result)
        self.assertEqual(contents(after), contents(self.reopen()))

    def test_insert_update_and_delete_are_counted_separately(self):
        t = next(iter(self.state.transactions.values()))
        gone = next(t2 for t2 in self.state.transactions.values() if t2.id != t.id)
        after, new = self.added_transaction(self.state)
        after = after.with_transactions([replace(t, description="EDITED")]).without_transactions([gone.id])
        result = self.project.save(after)
        self.assertEqual((1, 1), (result.inserted, result.updated))
        self.assertGreaterEqual(result.deleted, 1)
        self.assertEqual(contents(after), contents(self.reopen()))

    def test_a_cascading_delete_removes_the_dependent_rows(self):
        after = self.state.without_accounts([self.main.id])
        result = self.project.save(after)
        self.assertEqual(1 + 2 + 2 + 2, result.deleted)   # the account, its two transactions, their two categorizations, their two memberships
        self.assertEqual(contents(after), contents(self.reopen()))
        self.assertEqual(1, len(self.rows("accounts")))

    def test_a_change_to_a_categorization_is_one_updated_row(self):
        key = next(k for k, z in self.state.categorizations.items() if z.matched_rule_id is not None)   # the rule-made one
        food = next(c for c in self.state.categories.values() if c.name == "Food")
        after = self.state.with_categorizations({key: Categorization(food.id, CategorizationSource.MANUAL)})
        self.assertEqual(SaveResult(updated=1), self.project.save(after))
        self.assertEqual(contents(after), contents(self.reopen()))

    def test_successive_saves_build_on_each_other(self):
        state = self.state
        for i in range(5):
            state, _ = self.added_transaction(state, f"T{i}")
            self.assertEqual(1, self.project.save(state).written)
        self.assertEqual(contents(state), contents(self.reopen()))
        self.assertEqual(5, ProjectFile.info(self.path).revision)

    def test_saving_a_state_from_an_earlier_point_writes_the_reverse(self):
        later, new = self.added_transaction(self.state)
        self.project.save(later)
        result = self.project.save(self.state)          # back to the original (as an undo would)
        self.assertEqual(SaveResult(deleted=1), result)
        self.assertEqual(contents(self.state), contents(self.reopen()))

    def test_dirty_follows_the_last_save(self):
        after, _ = self.added_transaction(self.state)
        self.assertFalse(self.project.is_dirty(self.state))
        self.assertTrue(self.project.is_dirty(after))
        self.project.save(after)
        self.assertFalse(self.project.is_dirty(after))
        self.assertTrue(self.project.is_dirty(self.state))
        self.assertIs(after, self.project.saved_state)

    def test_a_save_survives_closing_and_opening_again(self):
        after, new = self.added_transaction(self.state)
        self.project.save(after)
        reopened, loaded = ProjectFile.open(self.path)
        self.assertIn(new.id, loaded.transactions)
        after2, _ = self.added_transaction(loaded, "LATER")
        self.assertEqual(1, reopened.save(after2).written)

    def test_the_timestamp_moves_on_each_save(self):
        before = ProjectFile.info(self.path)
        after, _ = self.added_transaction(self.state)
        self.project.save(after)
        info = ProjectFile.info(self.path)
        self.assertEqual(before.created_at, info.created_at)
        self.assertGreaterEqual(info.saved_at, before.saved_at)
        self.assertEqual(before.revision + 1, info.revision)


class TestSafety(ProjectCase):
    def setUp(self) -> None:
        super().setUp()
        self.state = rich_state()
        self.project = ProjectFile.create(self.path, self.state)

    def test_a_save_that_fails_halfway_leaves_the_file_as_it_was(self):
        pat = next(iter(self.state.persons.values()))
        main = next(a for a in self.state.accounts.values() if a.name == "Main")
        after = self.state.with_persons([replace(pat, name="CHANGED")]).with_accounts([replace(main, name="CHANGED")])

        def explode(key, record):
            raise RuntimeError("disk on fire")

        broken = tuple(replace(t, encode=explode) if t.name == "accounts" else t for t in TABLES)
        with patch("budgie.project.file.TABLES", broken):
            with self.assertRaises(RuntimeError):
                self.project.save(after)               # persons were written before accounts failed
        self.assertEqual(contents(self.state), contents(self.reopen()))
        self.assertIs(self.state, self.project.saved_state)
        self.assertEqual(0, ProjectFile.info(self.path).revision)

    def test_after_a_failed_save_the_next_one_works(self):
        pat = next(iter(self.state.persons.values()))
        after = self.state.with_persons([replace(pat, name="X")])
        with patch("budgie.project.file._write", side_effect=sqlite3.OperationalError("database is locked")):
            with self.assertRaises(ProjectError):
                self.project.save(after)
        self.assertEqual(SaveResult(updated=1), self.project.save(after))
        self.assertEqual(contents(after), contents(self.reopen()))

    def test_a_file_changed_behind_the_back_is_not_overwritten(self):
        other, other_state = ProjectFile.open(self.path)
        pat = next(iter(self.state.persons.values()))
        theirs = other_state.with_persons([replace(pat, name="THEIRS")])
        other.save(theirs)
        mine = self.state.with_persons([replace(pat, name="MINE")])
        with self.assertRaises(ProjectError) as context:
            self.project.save(mine)
        self.assertIn("changed by something else", str(context.exception))
        self.assertEqual("THEIRS", self.reopen().persons[pat.id].name)

    def test_create_refuses_to_replace_a_file(self):
        with self.assertRaises(ProjectError):
            ProjectFile.create(self.path, self.state)
        self.assertEqual(contents(self.state), contents(self.reopen()))

    def test_create_can_replace_when_asked(self):
        ProjectFile.create(self.path, LedgerState(), overwrite=True)
        self.assertEqual(0, len(self.reopen().transactions))

    def test_create_needs_an_existing_folder(self):
        with self.assertRaises(ProjectError):
            ProjectFile.create(Path(self.directory.name) / "missing" / "p.budgie")

    def test_a_failed_create_leaves_nothing_behind(self):
        target = Path(self.directory.name) / "new.budgie"
        with patch("budgie.project.file._write", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                ProjectFile.create(target, self.state)
        self.assertEqual([], [p.name for p in Path(self.directory.name).iterdir() if p.name.startswith("new")])

    def test_a_failed_overwrite_keeps_the_old_project(self):
        with patch("budgie.project.file._write", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                ProjectFile.create(self.path, LedgerState(), overwrite=True)
        self.assertEqual(contents(self.state), contents(self.reopen()))

    def test_save_as_makes_a_second_project_and_leaves_the_first(self):
        other = Path(self.directory.name) / "copy.budgie"
        copy = self.project.save_as(other, self.state)
        self.assertEqual(other, copy.path)
        self.assertEqual(contents(self.state), contents(ProjectFile.open(other)[1]))
        self.assertEqual(contents(self.state), contents(self.reopen()))

    def test_backup_copies_what_is_on_disk(self):
        copy = self.project.backup(Path(self.directory.name) / "backup.budgie")
        self.assertEqual(contents(self.state), contents(ProjectFile.open(copy)[1]))


class TestRefusingBadFiles(ProjectCase):
    def test_a_missing_file(self):
        with self.assertRaises(ProjectError):
            ProjectFile.open(self.path)
        with self.assertRaises(ProjectError):
            ProjectFile.info(self.path)

    def test_looking_for_a_missing_file_does_not_create_it(self):
        for attempt in (ProjectFile.open, ProjectFile.info):
            with self.assertRaises(ProjectError):
                attempt(self.path)
        self.assertFalse(self.path.exists())

    def test_a_file_that_is_not_a_database(self):
        self.path.write_text("this is not sqlite", encoding="utf-8")
        with self.assertRaises(ProjectError):
            ProjectFile.open(self.path)

    def test_a_database_that_is_not_a_budgie_project(self):
        with closing(sqlite3.connect(self.path)) as connection:
            connection.execute("CREATE TABLE other (x)")
            connection.commit()
        with self.assertRaises(ProjectError) as context:
            ProjectFile.open(self.path)
        self.assertIn("not a Budgie project", str(context.exception))

    def test_a_project_from_a_newer_program(self):
        ProjectFile.create(self.path, rich_state())
        self.sql(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
        with self.assertRaises(ProjectError) as context:
            ProjectFile.open(self.path)
        self.assertIn("newer version", str(context.exception))
        with self.assertRaises(ProjectError):
            ProjectFile.info(self.path)

    def test_a_row_that_cannot_be_a_record(self):
        ProjectFile.create(self.path, rich_state())
        cases = {
            "accounts": "UPDATE accounts SET type = 'spaceship'",
            "transactions": "UPDATE transactions SET date = 'yesterday'",
            "transactions ": "UPDATE transactions SET amount = 'lots'",
            "rules": "UPDATE rules SET spec = '{not json'",
            "rules ": "UPDATE rules SET spec = '{\"kind\": \"telepathy\"}'",
            "categories": "UPDATE categories SET level = 9",
        }
        original = self.path.read_bytes()
        for label, statement in cases.items():
            with self.subTest(label.strip(), statement=statement):
                self.path.write_bytes(original)
                self.sql(statement)
                with self.assertRaises(ProjectError) as context:
                    ProjectFile.open(self.path)
                self.assertIn(label.strip(), str(context.exception))

    def test_a_date_without_a_zone_is_refused_not_guessed(self):
        ProjectFile.create(self.path, rich_state())
        self.sql("UPDATE transactions SET date = '2025-03-04T00:00:00'")
        with self.assertRaises(ProjectError) as context:
            ProjectFile.open(self.path)
        self.assertIn("timezone-aware", str(context.exception))

    def test_data_that_breaks_a_reference_is_refused_whole(self):
        ProjectFile.create(self.path, rich_state())
        self.sql("UPDATE transactions SET account_id = ?", str(uuid4()))
        with self.assertRaises(ProjectError) as context:
            ProjectFile.open(self.path)
        self.assertIn("inconsistent", str(context.exception))
        self.assertIn("unknown accounts", str(context.exception))

    def test_a_categorization_citing_a_missing_rule_is_refused(self):
        ProjectFile.create(self.path, rich_state())
        self.sql("DELETE FROM rules")
        with self.assertRaises(ProjectError) as context:
            ProjectFile.open(self.path)
        self.assertIn("unknown rules", str(context.exception))

    def test_extra_tables_and_columns_from_other_tools_are_ignored(self):
        state = rich_state()
        ProjectFile.create(self.path, state)
        self.sql("CREATE TABLE notes (id TEXT, text TEXT)")
        self.sql("ALTER TABLE persons ADD COLUMN nickname TEXT")
        self.assertEqual(contents(state), contents(self.reopen()))


V = SCHEMA_VERSION   # the version the files made by these tests have


class TestMigrations(ProjectCase):
    def make_old_project(self) -> LedgerState:
        state = rich_state()
        ProjectFile.create(self.path, state)
        return state

    def test_a_current_file_is_not_touched_or_backed_up(self):
        self.make_old_project()
        before = self.path.read_bytes()
        ProjectFile.open(self.path)
        self.assertEqual(before, self.path.read_bytes())
        self.assertEqual([self.path.name], sorted(p.name for p in self.path.parent.iterdir()))

    def test_an_older_file_is_upgraded_after_a_backup(self):
        state = self.make_old_project()
        ran = []

        def to_two(connection):
            ran.append(V)
            connection.execute("INSERT INTO meta (key, value) VALUES ('migrated', 'yes')")

        with patch.object(migrations, "SCHEMA_VERSION", V + 1), patch.object(migrations, "MIGRATIONS", {V: to_two}):
            project, loaded = ProjectFile.open(self.path)
            self.assertEqual(contents(state), contents(loaded))
        self.assertEqual([V], ran)
        with closing(sqlite3.connect(self.path)) as connection:
            self.assertEqual(V + 1, connection.execute("PRAGMA user_version").fetchone()[0])
            self.assertEqual("yes", connection.execute("SELECT value FROM meta WHERE key='migrated'").fetchone()[0])
        backup = self.path.with_name(self.path.name + f".v{V}.bak")
        self.assertTrue(backup.exists())
        with closing(sqlite3.connect(backup)) as connection:
            self.assertEqual(V, connection.execute("PRAGMA user_version").fetchone()[0])
            self.assertEqual(0, connection.execute("SELECT COUNT(*) FROM meta WHERE key='migrated'").fetchone()[0])

    def test_steps_run_in_order(self):
        self.make_old_project()
        order = []
        steps = {V + k: (lambda c, k=k: order.append(k)) for k in range(3)}
        with patch.object(migrations, "SCHEMA_VERSION", V + 3), patch.object(migrations, "MIGRATIONS", steps):
            ProjectFile.open(self.path)
        self.assertEqual([0, 1, 2], order)

    def test_a_partly_upgraded_file_continues_from_where_it_is(self):
        self.make_old_project()
        self.sql(f"PRAGMA user_version = {V + 1}")
        order = []
        steps = {V: lambda c: order.append(0), V + 1: lambda c: order.append(1)}
        with patch.object(migrations, "SCHEMA_VERSION", V + 2), patch.object(migrations, "MIGRATIONS", steps):
            ProjectFile.open(self.path)
        self.assertEqual([1], order)

    def test_a_failing_migration_leaves_the_file_unchanged_and_says_where_the_backup_is(self):
        state = self.make_old_project()
        before = contents(state)

        def half_done_then_fail(connection):
            connection.execute("CREATE TABLE half (x)")
            connection.execute("DELETE FROM transactions")
            raise RuntimeError("cannot convert")

        with patch.object(migrations, "SCHEMA_VERSION", V + 1), patch.object(migrations, "MIGRATIONS", {V: half_done_then_fail}):
            with self.assertRaises(ProjectError) as context:
                ProjectFile.open(self.path)
        self.assertIn("unchanged", str(context.exception))
        self.assertIn(f".v{V}.bak", str(context.exception))
        with closing(sqlite3.connect(self.path)) as connection:
            self.assertEqual(V, connection.execute("PRAGMA user_version").fetchone()[0])
            self.assertEqual(0, connection.execute("SELECT COUNT(*) FROM sqlite_master WHERE name='half'").fetchone()[0])
        self.assertEqual(before, contents(self.reopen()))

    def test_a_missing_step_is_reported(self):
        self.make_old_project()
        with patch.object(migrations, "SCHEMA_VERSION", V + 2), patch.object(migrations, "MIGRATIONS", {V + 1: lambda c: None}):
            with self.assertRaises(ProjectError) as context:
                ProjectFile.open(self.path)
        self.assertIn(f"no migration from version {V}", str(context.exception))

    def test_a_second_upgrade_does_not_overwrite_the_first_backup(self):
        self.make_old_project()
        with patch.object(migrations, "SCHEMA_VERSION", V + 1), patch.object(migrations, "MIGRATIONS", {V: lambda c: None}):
            ProjectFile.open(self.path)
        self.sql(f"PRAGMA user_version = {V}")
        with patch.object(migrations, "SCHEMA_VERSION", V + 1), patch.object(migrations, "MIGRATIONS", {V: lambda c: None}):
            ProjectFile.open(self.path)
        names = sorted(p.name for p in self.path.parent.iterdir() if p.name.endswith(".bak"))
        self.assertEqual(2, len(names))

    def test_info_describes_an_old_file_without_upgrading_it(self):
        self.make_old_project()
        with patch.object(migrations, "SCHEMA_VERSION", V + 1), patch.object(migrations, "MIGRATIONS", {V: lambda c: None}):
            info = ProjectFile.info(self.path)
        self.assertEqual(V, info.version)
        with closing(sqlite3.connect(self.path)) as connection:
            self.assertEqual(V, connection.execute("PRAGMA user_version").fetchone()[0])

    def test_a_new_file_carries_the_current_version_and_identity(self):
        ProjectFile.create(self.path)
        with closing(sqlite3.connect(self.path)) as connection:
            self.assertEqual(SCHEMA_VERSION, connection.execute("PRAGMA user_version").fetchone()[0])
            self.assertEqual(migrations.APPLICATION_ID, connection.execute("PRAGMA application_id").fetchone()[0])

    def test_the_schema_in_the_file_matches_the_tables_declared_in_code(self):
        ProjectFile.create(self.path)
        with closing(sqlite3.connect(self.path)) as connection:
            for table in TABLES:
                columns = tuple(row[1] for row in connection.execute(f"PRAGMA table_info({table.name})"))
                self.assertEqual(table.columns, columns, table.name)



def take_necessity_off(connection: sqlite3.Connection) -> None:
    """Drop the label column of the categories table (version 8 added it), unless an earlier helper did."""
    columns = [row[1] for row in connection.execute("PRAGMA table_info(categories)")]
    if "necessity" in columns:
        connection.execute("ALTER TABLE categories DROP COLUMN necessity")

#: The rules table as versions 1 to 3 had it, before a rule could carry limits.
V3_RULES = ("CREATE TABLE rules (id TEXT PRIMARY KEY, category_id TEXT NOT NULL, spec TEXT NOT NULL, confidence REAL NOT NULL, "
            "priority INTEGER NOT NULL, enabled INTEGER NOT NULL)")


def put_rules_back_to_version_three(connection: sqlite3.Connection) -> None:
    """Take the limits column off the rules table of a file made by the current code (the rows stay)."""
    connection.execute("DROP TABLE IF EXISTS saved_filters")     # version 6 added it
    connection.execute("DROP TABLE IF EXISTS goals")             # version 7 added it
    take_necessity_off(connection)                               # version 8 added it
    connection.execute("ALTER TABLE rules RENAME TO rules_now")
    connection.execute(V3_RULES)
    connection.execute("INSERT INTO rules SELECT id, category_id, spec, confidence, priority, enabled FROM rules_now")
    connection.execute("DROP TABLE rules_now")


def put_groups_back_to_version_four(connection: sqlite3.Connection) -> None:
    """Give the groups table of a file made by the current code the flag column it had until version 4."""
    connection.execute("DROP TABLE IF EXISTS saved_filters")     # version 6 added it
    connection.execute("DROP TABLE IF EXISTS goals")             # version 7 added it
    take_necessity_off(connection)                               # version 8 added it
    connection.execute("ALTER TABLE groups ADD COLUMN hide_from_totals INTEGER NOT NULL DEFAULT 0")


class TestVersionOneToTwo(ProjectCase):
    """The real first migration: an account can carry its own sign convention."""

    V1_ACCOUNTS = ("CREATE TABLE accounts (id TEXT PRIMARY KEY, name TEXT NOT NULL, type TEXT NOT NULL, institution TEXT NOT NULL, "
                   "account_number_last4 TEXT NOT NULL, description TEXT NOT NULL, is_active INTEGER NOT NULL, owner_id TEXT)")

    def make_version_one(self, account_id):
        """A genuine version 1 file: made by the current code, then its accounts table put back as it was."""
        ProjectFile.create(self.path)
        with closing(sqlite3.connect(self.path)) as connection:
            connection.execute("DROP TABLE groups")             # version 1 had no groups yet
            connection.execute("DROP TABLE memberships")
            put_rules_back_to_version_three(connection)
            connection.execute("DROP TABLE accounts")
            connection.execute(self.V1_ACCOUNTS)
            connection.execute("INSERT INTO accounts VALUES (?, 'Old card', 'credit_card', 'Bank', '', '', 1, NULL)", (str(account_id),))
            connection.execute("PRAGMA user_version = 1")
            connection.commit()

    def test_a_version_one_file_opens_with_every_account_following_its_type(self):
        account_id = uuid4()
        self.make_version_one(account_id)
        project, state = ProjectFile.open(self.path)
        account = state.accounts[account_id]
        self.assertEqual(("Old card", None), (account.name, account.sign_convention))
        self.assertEqual(SignConvention.PositiveIsExpense, account.effective_sign_convention)   # a credit card
        self.assertTrue(self.path.with_name(self.path.name + ".v1.bak").exists())
        with closing(sqlite3.connect(self.path)) as connection:
            self.assertEqual(SCHEMA_VERSION, connection.execute("PRAGMA user_version").fetchone()[0])

    def test_the_upgraded_file_can_keep_a_sign_convention(self):
        account_id = uuid4()
        self.make_version_one(account_id)
        project, state = ProjectFile.open(self.path)
        changed = replace(state.accounts[account_id], sign_convention=SignConvention.NegativeIsExpense)
        project.save(state.with_accounts([changed]))
        reopened = self.reopen()
        self.assertEqual(SignConvention.NegativeIsExpense, reopened.accounts[account_id].sign_convention)

    def test_a_sign_convention_survives_a_round_trip_and_none_stays_none(self):
        explicit = AccountRecord(uuid4(), "A", AccountType.CHECKING, sign_convention=SignConvention.PositiveIsExpense)
        implicit = AccountRecord(uuid4(), "B", AccountType.CHECKING)
        ProjectFile.create(self.path, LedgerState().with_accounts([explicit, implicit]))
        loaded = self.reopen()
        self.assertEqual(SignConvention.PositiveIsExpense, loaded.accounts[explicit.id].sign_convention)
        self.assertIsNone(loaded.accounts[implicit.id].sign_convention)


class TestVersionTwoToThree(ProjectCase):
    """The second migration: groups and their memberships."""

    def make_version_two(self, state):
        """A genuine version 2 file: made by the current code, then the group tables taken away."""
        ProjectFile.create(self.path, state)
        with closing(sqlite3.connect(self.path)) as connection:
            connection.execute("DROP TABLE groups")
            connection.execute("DROP TABLE memberships")
            put_rules_back_to_version_three(connection)
            connection.execute("PRAGMA user_version = 2")
            connection.commit()

    def test_a_version_two_file_opens_with_no_groups_and_gets_a_backup(self):
        account = AccountRecord(uuid4(), "Main", AccountType.CHECKING)
        self.make_version_two(LedgerState().with_accounts([account]))
        project, state = ProjectFile.open(self.path)
        self.assertEqual(({account.id}, 0, 0), (set(state.accounts), len(state.groups), len(state.memberships)))
        self.assertTrue(self.path.with_name(self.path.name + ".v2.bak").exists())
        with closing(sqlite3.connect(self.path)) as connection:
            self.assertEqual(SCHEMA_VERSION, connection.execute("PRAGMA user_version").fetchone()[0])

    def test_the_upgraded_file_can_keep_groups(self):
        account = AccountRecord(uuid4(), "Main", AccountType.CHECKING)
        txn = TransactionRecord(uuid4(), account.id, datetime(2026, 1, 1, tzinfo=timezone.utc), Decimal("-5"), "X")
        self.make_version_two(LedgerState().with_accounts([account]).with_transactions([txn]))
        project, state = ProjectFile.open(self.path)
        group = GroupRecord(uuid4(), "Condo", "#7F77DD", "closing costs")
        project.save(state.with_groups([group]).with_memberships([MembershipRecord(group.id, txn.id)]))
        reopened = self.reopen()
        self.assertEqual(group, reopened.groups[group.id])
        self.assertEqual({(group.id, txn.id)}, {(m.group_id, m.transaction_id) for m in reopened.memberships.values()})


class TestVersionThreeToFour(ProjectCase):
    """The third migration: a rule can carry amount and date limits."""

    def make_version_three(self, state):
        """A genuine version 3 file: made by the current code, then the limits column taken away."""
        ProjectFile.create(self.path, state)
        with closing(sqlite3.connect(self.path)) as connection:
            put_rules_back_to_version_three(connection)
            put_groups_back_to_version_four(connection)
            connection.execute("PRAGMA user_version = 3")
            connection.commit()

    def old_rule(self):
        return RuleRecord(uuid4(), uuid4(), KeywordSpec("iga", 70.0), 90.0, 4, False)

    def test_a_version_three_file_opens_with_its_rules_unchanged_and_without_limits(self):
        rule = self.old_rule()
        self.make_version_three(LedgerState().with_rules([rule]))
        project, state = ProjectFile.open(self.path)
        self.assertEqual(rule, state.rules[rule.id])
        self.assertEqual((), state.rules[rule.id].constraints)
        self.assertTrue(self.path.with_name(self.path.name + ".v3.bak").exists())
        with closing(sqlite3.connect(self.path)) as connection:
            self.assertEqual(SCHEMA_VERSION, connection.execute("PRAGMA user_version").fetchone()[0])

    def test_the_upgraded_file_can_keep_limits(self):
        rule = self.old_rule()
        self.make_version_three(LedgerState().with_rules([rule]))
        project, state = ProjectFile.open(self.path)
        limited = replace(rule, constraints=(AmountConstraint(Decimal("788.42"), Decimal("788.42")),))
        project.save(state.with_rules([limited]))
        self.assertEqual(limited, self.reopen().rules[rule.id])


class TestVersionFourToFive(ProjectCase):
    """The fourth migration: a group no longer has the flag that hid it from the totals."""

    def make_version_four(self, state):
        """A genuine version 4 file: made by the current code, then the flag column put back on the groups."""
        ProjectFile.create(self.path, state)
        with closing(sqlite3.connect(self.path)) as connection:
            put_groups_back_to_version_four(connection)
            connection.execute("UPDATE groups SET hide_from_totals = 1")
            connection.execute("PRAGMA user_version = 4")
            connection.commit()

    def test_a_version_four_file_keeps_its_groups_and_loses_the_flag(self):
        group = GroupRecord(uuid4(), "Condo", "#7F77DD", "closing costs")
        self.make_version_four(LedgerState().with_groups([group]))
        project, state = ProjectFile.open(self.path)
        self.assertEqual(group, state.groups[group.id])
        self.assertTrue(self.path.with_name(self.path.name + ".v4.bak").exists())
        with closing(sqlite3.connect(self.path)) as connection:
            columns = [row[1] for row in connection.execute("PRAGMA table_info(groups)")]
            self.assertNotIn("hide_from_totals", columns)
            self.assertEqual(SCHEMA_VERSION, connection.execute("PRAGMA user_version").fetchone()[0])


class TestVersionFiveToSix(ProjectCase):
    """The fifth migration: filters the user named."""

    def make_version_five(self, state):
        """A genuine version 5 file: made by the current code, then the filters table taken away."""
        ProjectFile.create(self.path, state)
        with closing(sqlite3.connect(self.path)) as connection:
            connection.execute("DROP TABLE saved_filters")
            connection.execute("DROP TABLE goals")
            take_necessity_off(connection)                               # version 8 added it
            connection.execute("PRAGMA user_version = 5")
            connection.commit()

    def test_a_version_five_file_opens_with_no_filters_and_can_keep_some(self):
        group = GroupRecord(uuid4(), "Condo", "#7F77DD", "")
        self.make_version_five(LedgerState().with_groups([group]))
        project, state = ProjectFile.open(self.path)
        self.assertEqual(group, state.groups[group.id])
        self.assertEqual({}, project.saved_filters())
        self.assertTrue(self.path.with_name(self.path.name + ".v5.bak").exists())
        project.save_filter("Trip", "{}")
        self.assertEqual({"Trip": "{}"}, ProjectFile.open(self.path)[0].saved_filters())


class TestVersionSixToSeven(ProjectCase):
    """The sixth migration: goals, for the categories and groups that a person holds to an amount."""

    def make_version_six(self, state):
        """A genuine version 6 file: made by the current code, then the goals table taken away."""
        ProjectFile.create(self.path, state)
        with closing(sqlite3.connect(self.path)) as connection:
            connection.execute("DROP TABLE goals")
            take_necessity_off(connection)                               # version 8 added it
            connection.execute("PRAGMA user_version = 6")
            connection.commit()

    def test_a_version_six_file_keeps_its_ledger_and_has_no_goals(self):
        group = GroupRecord(uuid4(), "Condo", "#7F77DD", "")
        self.make_version_six(LedgerState().with_groups([group]))
        project, state = ProjectFile.open(self.path)
        self.assertEqual(group, state.groups[group.id])
        self.assertEqual({}, dict(state.goals))
        self.assertTrue(self.path.with_name(self.path.name + ".v6.bak").exists())
        with closing(sqlite3.connect(self.path)) as connection:
            self.assertEqual(SCHEMA_VERSION, connection.execute("PRAGMA user_version").fetchone()[0])

    def test_the_upgraded_file_can_keep_goals(self):
        group = GroupRecord(uuid4(), "Condo", "#7F77DD", "")
        self.make_version_six(LedgerState().with_groups([group]))
        project, state = ProjectFile.open(self.path)
        goal = GoalRecord(uuid4(), Decimal("20000.50"), group_id=group.id)
        project.save(state.with_goals([goal]))
        self.assertEqual(goal, self.reopen().goals[goal.id])


class TestVersionSevenToEight(ProjectCase):
    """The seventh migration: a category can carry a label, essential or discretionary."""

    def make_version_seven(self, state):
        """A genuine version 7 file: made by the current code, then the label column taken away."""
        ProjectFile.create(self.path, state)
        with closing(sqlite3.connect(self.path)) as connection:
            take_necessity_off(connection)
            connection.execute("PRAGMA user_version = 7")
            connection.commit()

    def test_a_version_seven_file_keeps_its_categories_and_none_has_a_label(self):
        root = CategoryRecord(uuid4(), "Expense", CategoryLevel.One)
        food = CategoryRecord(uuid4(), "Food", CategoryLevel.Two, root.id, "Eating")
        self.make_version_seven(LedgerState().with_categories([root, food]))
        project, state = ProjectFile.open(self.path)
        self.assertEqual(food, state.categories[food.id])
        self.assertIsNone(state.categories[food.id].necessity)
        self.assertTrue(self.path.with_name(self.path.name + ".v7.bak").exists())
        with closing(sqlite3.connect(self.path)) as connection:
            self.assertEqual(SCHEMA_VERSION, connection.execute("PRAGMA user_version").fetchone()[0])

    def test_the_upgraded_file_can_keep_labels(self):
        root = CategoryRecord(uuid4(), "Expense", CategoryLevel.One)
        self.make_version_seven(LedgerState().with_categories([root]))
        project, state = ProjectFile.open(self.path)
        labelled = CategoryRecord(root.id, "Expense", CategoryLevel.One, necessity=Necessity.ESSENTIAL)
        project.save(state.with_categories([labelled]))
        self.assertEqual(Necessity.ESSENTIAL, self.reopen().categories[root.id].necessity)

    def test_a_label_and_its_removal_survive_a_save(self):
        root = CategoryRecord(uuid4(), "Expense", CategoryLevel.One, necessity=Necessity.DISCRETIONARY)
        ProjectFile.create(self.path, LedgerState().with_categories([root]))
        self.assertEqual(Necessity.DISCRETIONARY, self.reopen().categories[root.id].necessity)


class TestSavedFilters(ProjectCase):
    """Named filters and the last filter live in the file but are no part of the ledger."""

    def setUp(self):
        super().setUp()
        self.project = ProjectFile.create(self.path)

    def test_a_filter_survives_a_reopen_and_keeps_its_place_when_updated(self):
        self.project.save_filter("B", "one")
        self.project.save_filter("A", "two")
        self.project.save_filter("B", "three")
        reopened, _ = ProjectFile.open(self.path)
        self.assertEqual([("B", "three"), ("A", "two")], list(reopened.saved_filters().items()))

    def test_a_filter_can_be_deleted(self):
        self.project.save_filter("A", "x")
        self.project.delete_filter("A")
        self.project.delete_filter("nothing")           # no error
        self.assertEqual({}, self.project.saved_filters())

    def test_saving_a_filter_is_no_change_of_the_ledger(self):
        before = ProjectFile.info(self.path).revision
        self.project.save_filter("A", "x")
        self.project.set_last_filter("y")
        self.assertEqual(before, ProjectFile.info(self.path).revision)
        self.project.save(LedgerState())                # and the next ledger save still works

    def test_the_last_filter_can_be_set_and_forgotten(self):
        self.assertIsNone(self.project.last_filter())
        self.project.set_last_filter("body")
        self.assertEqual("body", ProjectFile.open(self.path)[0].last_filter())
        self.project.set_last_filter(None)
        self.assertIsNone(self.project.last_filter())

    def test_save_as_takes_the_filters_along(self):
        self.project.save_filter("A", "x")
        self.project.set_last_filter("y")
        copy = self.project.save_as(self.path.with_name("copy.budgie"), LedgerState())
        self.assertEqual(({"A": "x"}, "y"), (copy.saved_filters(), copy.last_filter()))


class TestViewSettings(ProjectCase):
    """Texts that the interface keeps with a project. The file stores them and does not read them."""

    def setUp(self):
        super().setUp()
        self.project = ProjectFile.create(self.path)

    def test_a_setting_survives_a_reopen(self):
        self.assertIsNone(self.project.view_setting("dashboard_layout"))
        self.project.set_view_setting("dashboard_layout", '{"any": "text"}')
        self.assertEqual('{"any": "text"}', ProjectFile.open(self.path)[0].view_setting("dashboard_layout"))

    def test_a_setting_is_replaced_and_forgotten(self):
        self.project.set_view_setting("a", "one")
        self.project.set_view_setting("a", "two")
        self.assertEqual("two", self.project.view_setting("a"))
        self.project.set_view_setting("a", None)
        self.project.set_view_setting("never set", None)        # no error
        self.assertIsNone(self.project.view_setting("a"))
        self.assertEqual({}, self.project.view_settings())

    def test_settings_are_kept_apart_by_name(self):
        self.project.set_view_setting("a", "one")
        self.project.set_view_setting("b", "two")
        self.project.set_view_setting("a", None)
        self.assertEqual({"b": "two"}, self.project.view_settings())

    def test_a_setting_cannot_touch_a_value_of_the_file(self):
        before = ProjectFile.info(self.path)
        for name in ("revision", "saved_at", "created_at", "last_filter"):
            self.project.set_view_setting(name, "999")
        self.project.set_last_filter("the filter")
        after = ProjectFile.info(self.path)
        self.assertEqual((before.revision, before.created_at, before.saved_at),
                         (after.revision, after.created_at, after.saved_at))
        self.assertEqual("the filter", self.project.last_filter())
        self.assertEqual("999", self.project.view_setting("last_filter"))
        for name in ("revision", "saved_at", "created_at"):
            self.project.set_view_setting(name, None)
        self.assertEqual(before.revision, ProjectFile.info(self.path).revision)
        self.project.save(LedgerState())                         # the ledger still saves

    def test_the_values_of_the_file_are_no_settings(self):
        self.project.set_last_filter("the filter")
        self.assertEqual({}, self.project.view_settings())

    def test_keeping_a_setting_is_no_change_of_the_ledger(self):
        before = ProjectFile.info(self.path).revision
        self.project.set_view_setting("a", "one")
        self.assertEqual(before, ProjectFile.info(self.path).revision)

    def test_save_as_takes_the_settings_along(self):
        self.project.set_view_setting("a", "one")
        self.project.set_view_setting("b", "two")
        copy = self.project.save_as(self.path.with_name("copy.budgie"), LedgerState())
        self.assertEqual({"a": "one", "b": "two"}, copy.view_settings())


class TestLimitsInTheFile(ProjectCase):
    def test_a_rule_with_limits_survives_a_reopen_exactly(self):
        state = rich_state()
        ProjectFile.create(self.path, state)
        limited = next(r for r in state.rules.values() if r.constraints)
        loaded = self.reopen().rules[limited.id]
        self.assertEqual(limited, loaded)
        self.assertEqual(Decimal("100.50"), loaded.constraints[0].maximum)

    def test_removing_the_limits_of_a_rule_is_saved(self):
        state = rich_state()
        project = ProjectFile.create(self.path, state)
        limited = next(r for r in state.rules.values() if r.constraints)
        project.save(state.with_rules([replace(limited, constraints=())]))
        self.assertEqual((), self.reopen().rules[limited.id].constraints)


class TestGroupsInTheFile(ProjectCase):
    def setUp(self) -> None:
        super().setUp()
        self.account = AccountRecord(uuid4(), "Main", AccountType.CHECKING)
        self.txns = [TransactionRecord(uuid4(), self.account.id, datetime(2026, 1, i + 1, tzinfo=timezone.utc), Decimal("-5"), f"T{i}")
                     for i in range(3)]
        self.group = GroupRecord(uuid4(), "Condo")
        self.state = (LedgerState().with_accounts([self.account]).with_transactions(self.txns).with_groups([self.group])
                      .with_memberships([MembershipRecord(self.group.id, t.id) for t in self.txns[:2]]))
        self.project = ProjectFile.create(self.path, self.state)

    def test_groups_and_memberships_survive_a_reopen(self):
        loaded = self.reopen()
        self.assertEqual(self.group, loaded.groups[self.group.id])
        self.assertEqual(set(self.state.memberships), set(loaded.memberships))
        self.assertEqual(MembershipSource.MANUAL, next(iter(loaded.memberships.values())).source)

    def test_an_edit_to_a_group_writes_only_that_row(self):
        renamed = replace(self.group, name="Condo 2026")
        result = self.project.save(self.state.with_groups([renamed]))
        self.assertEqual((0, 1, 0), (result.inserted, result.updated, result.deleted))
        self.assertEqual("Condo 2026", self.reopen().groups[self.group.id].name)

    def test_taking_a_transaction_out_deletes_one_row(self):
        membership = MembershipRecord(self.group.id, self.txns[0].id)
        result = self.project.save(self.state.without_memberships([membership.id]))
        self.assertEqual((0, 0, 1), (result.inserted, result.updated, result.deleted))
        self.assertEqual({self.txns[1].id}, {m.transaction_id for m in self.reopen().memberships.values()})

    def test_deleting_a_group_or_a_transaction_removes_its_memberships_from_the_file(self):
        self.project.save(self.state.without_groups([self.group.id]))
        loaded = self.reopen()
        self.assertEqual((0, 0, 3), (len(loaded.groups), len(loaded.memberships), len(loaded.transactions)))

    def test_a_membership_row_with_a_wrong_id_is_refused(self):
        with closing(sqlite3.connect(self.path)) as connection:
            connection.execute("UPDATE memberships SET id = ? WHERE rowid = (SELECT MIN(rowid) FROM memberships)", (str(uuid4()),))
            connection.commit()
        with self.assertRaises(ProjectError):
            ProjectFile.open(self.path)

    def test_info_counts_the_group_tables(self):
        info = ProjectFile.info(self.path)
        self.assertEqual((1, 2), (info.counts["groups"], info.counts["memberships"]))


class TestInfo(ProjectCase):
    def test_counts_and_times(self):
        state = rich_state()
        ProjectFile.create(self.path, state)
        info = ProjectFile.info(self.path)
        self.assertEqual(
            {"persons": 2, "accounts": 2, "categories": 4, "rules": 4, "transactions": 3, "categorizations": 2,
             "groups": 2, "memberships": 3, "goals": 4}, info.counts)
        self.assertEqual((SCHEMA_VERSION, 0), (info.version, info.revision))
        self.assertTrue(info.created_at and info.saved_at)

    def test_an_empty_project(self):
        ProjectFile.create(self.path)
        self.assertEqual(0, sum(ProjectFile.info(self.path).counts.values()))


class TestAutoSave(ProjectCase):
    def setUp(self) -> None:
        super().setUp()
        self.state = rich_state()
        self.project = ProjectFile.create(self.path, self.state)
        self.session = Session(self.state)
        self.main = next(a for a in self.state.accounts.values() if a.name == "Main")

    def add(self, description: str):
        t = TransactionRecord(uuid4(), self.main.id, datetime(2025, 5, 1, tzinfo=UTC), Decimal("-2"), description)
        return self.session.apply(lambda s: s.with_transactions([t]), f"add {description}")

    def test_every_change_is_saved(self):
        auto = AutoSave(self.session, self.project)
        self.add("A")
        self.assertEqual(contents(self.session.state), contents(self.reopen()))
        self.assertEqual(SaveResult(inserted=1), auto.last_result)
        self.assertFalse(self.project.is_dirty(self.session.state))

    def test_undo_and_redo_are_saved_too(self):
        AutoSave(self.session, self.project)
        self.add("A")
        self.session.undo()
        self.assertEqual(contents(self.state), contents(self.reopen()))
        self.session.redo()
        self.assertEqual(4, len(self.reopen().transactions))

    def test_reset_is_saved(self):
        AutoSave(self.session, self.project)
        self.session.reset(LedgerState())
        self.assertEqual(0, len(self.reopen().transactions))

    def test_a_paused_session_keeps_changes_in_memory_only(self):
        auto = AutoSave(self.session, self.project)
        auto.pause()
        self.add("A")
        self.add("B")
        self.assertTrue(auto.paused and auto.is_dirty)
        self.assertEqual(3, len(self.reopen().transactions))      # nothing reached the file
        self.assertEqual(5, len(self.session.state.transactions))

    def test_resume_saves_everything_made_while_paused_in_one_write(self):
        auto = AutoSave(self.session, self.project)
        auto.pause()
        self.add("A")
        self.add("B")
        self.session.undo()                                        # B is undone: only A remains
        self.assertTrue(auto.resume())
        self.assertFalse(auto.paused or auto.is_dirty)
        self.assertEqual(SaveResult(inserted=1), auto.last_result)
        self.assertEqual(contents(self.session.state), contents(self.reopen()))

    def test_after_resume_every_change_is_saved_again(self):
        auto = AutoSave(self.session, self.project)
        auto.pause()
        auto.resume()
        self.add("A")
        self.assertEqual(4, len(self.reopen().transactions))

    def test_save_now_works_while_paused_and_stays_paused(self):
        auto = AutoSave(self.session, self.project)
        auto.pause()
        self.add("A")
        self.assertTrue(auto.save_now())
        self.assertEqual(4, len(self.reopen().transactions))
        self.assertTrue(auto.paused)
        self.add("B")                                              # still not saved on its own
        self.assertEqual(4, len(self.reopen().transactions))

    def test_save_now_with_nothing_to_save_is_a_success(self):
        auto = AutoSave(self.session, self.project)
        self.assertTrue(auto.save_now())
        self.assertEqual(SaveResult(), auto.last_result)

    def test_a_failed_manual_save_is_reported_and_keeps_the_changes(self):
        reported = []
        auto = AutoSave(self.session, self.project, on_error=reported.append)
        auto.pause()
        self.add("A")
        with patch.object(self.project, "save", side_effect=ProjectError("disk full")):
            self.assertFalse(auto.save_now())
        self.assertEqual(1, len(reported))
        self.assertTrue(auto.is_dirty)
        self.assertTrue(auto.save_now())                           # the next try works

    def test_stopping_leaves_later_changes_unsaved_and_visible_as_dirty(self):
        auto = AutoSave(self.session, self.project)
        auto.stop()
        self.add("A")
        self.assertTrue(self.project.is_dirty(self.session.state))
        self.assertEqual(3, len(self.reopen().transactions))

    def test_a_failed_save_does_not_break_the_session(self):
        reported = []
        auto = AutoSave(self.session, self.project, on_error=reported.append)
        with patch.object(self.project, "save", side_effect=ProjectError("disk full")):
            self.add("A")
        self.assertEqual(4, len(self.session.state.transactions))     # the change itself went through
        self.assertEqual(1, len(reported))
        self.assertIsInstance(auto.last_error, ProjectError)

    def test_the_next_change_after_a_failure_saves_everything_missed(self):
        auto = AutoSave(self.session, self.project)
        with patch.object(self.project, "save", side_effect=ProjectError("disk full")):
            self.add("A")
        self.add("B")
        self.assertIsNone(auto.last_error)
        self.assertEqual(contents(self.session.state), contents(self.reopen()))
        self.assertEqual(5, len(self.reopen().transactions))


class TestSpecCodec(TestCase):
    specs = [
        RegexSpec("x"), RegexSpec("x", MatchField.DESCRIPTION), KeywordSpec("k"), KeywordSpec("k", 12.5),
        AllOf((RegexSpec("a"), KeywordSpec("b"))), AnyOf((RegexSpec("a"),)), Not(RegexSpec("a")), AllOf(()),
        AllOf((Not(AnyOf((KeywordSpec("deep"), AllOf((RegexSpec("deeper"),))))), RegexSpec("é"))),
    ]

    def test_every_kind_round_trips(self):
        for spec in self.specs:
            with self.subTest(spec):
                self.assertEqual(spec, specs.loads(specs.dumps(spec)))

    def test_all_of_and_any_of_are_not_confused(self):
        children = (RegexSpec("a"), RegexSpec("b"))
        self.assertIsInstance(specs.loads(specs.dumps(AllOf(children))), AllOf)
        self.assertIsInstance(specs.loads(specs.dumps(AnyOf(children))), AnyOf)
        self.assertNotEqual(specs.dumps(AllOf(children)), specs.dumps(AnyOf(children)))

    def test_equal_specs_give_equal_text(self):
        self.assertEqual(specs.dumps(KeywordSpec("k", 5.0)), specs.dumps(KeywordSpec("k", 5.0)))

    def test_every_stored_spec_names_its_kind(self):
        self.assertEqual({"regex", "keyword", "all_of", "any_of", "not"}, {specs.to_data(s)["kind"] for s in self.specs})

    def test_bad_input_is_a_value_error(self):
        for text in ("[]", '{"kind": "nope"}', '{"pattern": "x"}', '{"kind": "regex"}', '{"kind": "all_of", "specs": 5}',
                     '{"kind": "regex", "pattern": "x", "field": "nowhere"}', "{oops"):
            with self.subTest(text):
                with self.assertRaises(ValueError):
                    specs.loads(text)

    def test_a_spec_of_an_unknown_type_cannot_be_stored(self):
        with self.assertRaises(TypeError):
            specs.to_data(object())      # type: ignore[arg-type]


class TestConstraintCodec(TestCase):
    limits = (
        (), (AmountConstraint(Decimal("788.42"), Decimal("788.42")),),
        (AmountConstraint(maximum=Decimal("0.10"), direction=Direction.INCOME), DateConstraint(weekdays=frozenset({6}))),
        (DateConstraint(days_of_month=frozenset({31}), start=date(2026, 1, 1)), DateConstraint(end=date(2026, 2, 28))),
    )

    def test_every_kind_round_trips(self):
        for limits in self.limits:
            with self.subTest(limits):
                self.assertEqual(limits, specs.loads_constraints(specs.dumps_constraints(limits)))

    def test_money_is_stored_as_text_and_sets_in_sorted_order(self):
        data = json.loads(specs.dumps_constraints((AmountConstraint(Decimal("788.42"), None, Direction.EXPENSE),
                                                   DateConstraint(frozenset({4, 0}), frozenset({15, 1})))))
        self.assertEqual({"kind": "amount", "minimum": "788.42", "maximum": None, "direction": "expense"}, data[0])
        self.assertEqual([0, 4], data[1]["weekdays"])
        self.assertEqual([1, 15], data[1]["days_of_month"])

    def test_equal_limits_give_equal_text_whatever_the_set_order(self):
        a, b = DateConstraint(weekdays=frozenset({1, 2, 3})), DateConstraint(weekdays=frozenset({3, 2, 1}))
        self.assertEqual(specs.dumps_constraints((a,)), specs.dumps_constraints((b,)))

    def test_stored_values_that_make_no_sense_are_value_errors(self):
        amount = {"kind": "amount", "minimum": "1", "maximum": None, "direction": "any"}
        date_limit = {"kind": "date", "weekdays": [], "days_of_month": [], "start": None, "end": None}
        broken = [
            "{oops", "{}", '"text"', "[5]", "[{}]",
            json.dumps([{"kind": "weather"}]),
            json.dumps([{"kind": "amount"}]),
            json.dumps([{**amount, "minimum": "abc"}]),
            json.dumps([{**amount, "maximum": "0.5"}]),
            json.dumps([{**amount, "direction": "sideways"}]),
            json.dumps([{**date_limit, "start": "yesterday"}]),
            json.dumps([{**date_limit, "weekdays": [9]}]),
            json.dumps([date_limit]),                     # a date limit that limits nothing
        ]
        self.assertEqual((AmountConstraint(Decimal(1)),), specs.loads_constraints(json.dumps([amount])))   # the base case is sound
        for text in broken:
            with self.subTest(text), self.assertRaises(ValueError):
                specs.loads_constraints(text)

    def test_a_limit_is_refused_where_a_spec_belongs(self):
        """Limits are not specs: stored in the spec column, or inside a combination, they are an unknown kind."""
        amount = {"kind": "amount", "minimum": "1", "maximum": None, "direction": "any"}
        for data in (amount, {"kind": "all_of", "specs": [amount]}, {"kind": "not", "spec": amount}):
            with self.subTest(data), self.assertRaises(ValueError):
                specs.loads(json.dumps(data))

    def test_a_limit_of_an_unknown_type_cannot_be_stored(self):
        with self.assertRaises(TypeError):
            specs.dumps_constraints((object(),))      # type: ignore[arg-type]


class TestTableRegistry(TestCase):
    def test_every_store_of_the_ledger_has_a_table(self):
        self.assertEqual(set(STORES), {t.store for t in TABLES})

    def test_names_are_unique_and_keys_come_first(self):
        self.assertEqual(len(TABLES), len({t.name for t in TABLES}))
        for table in TABLES:
            self.assertEqual(table.columns[0], table.key)

    def test_rules_load_before_the_categorizations_that_cite_them(self):
        order = [t.name for t in TABLES]
        self.assertLess(order.index("rules"), order.index("categorizations"))
        self.assertLess(order.index("categories"), order.index("categorizations"))
        self.assertLess(order.index("accounts"), order.index("transactions"))
        self.assertLess(order.index("persons"), order.index("accounts"))

    def test_encode_and_decode_are_inverse_for_every_table(self):
        state = rich_state()
        for table in TABLES:
            for key, record in getattr(state, table.store).items():
                with self.subTest(table.name):
                    self.assertEqual((key, record), table.decode(table.encode(key, record)))
