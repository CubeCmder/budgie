"""The project file: a ledger state in a kernel container, saved incrementally, with its own signature and a draft format."""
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
from budgie.graph.container import ContainerSpec
from budgie.interchange.exporter import ExportSelection, export_project
from budgie.matching.categorizer import categorize
from budgie.project import AutoSave, ProjectError, ProjectFile, SaveResult, SCHEMA_VERSION
from budgie.project.format import APPLICATION_ID, LEGACY_APPLICATION_ID, SPEC, UI_TABLES

from budgie.ledger.records.account import AccountRecord, AccountType, SignConvention
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord
from budgie.ledger.records.goals import CategoryGoalRecord, GoalUnit, GroupGoalRecord
from budgie.ledger.records.groups import GroupRecord, MembershipRecord, MembershipSource
from budgie.ledger.records.person import PersonRecord
from budgie.ledger.records.rules import (
    AllOf, AmountConstraint, AnyOf, DateConstraint, Direction, KeywordSpec, MatchField, Not, RegexSpec, RuleRecord,
)
from budgie.ledger.records.transaction import TransactionRecord
from budgie.session.session import Session
from budgie.ledger.state import LedgerState
from budgie.utils.timeutil import UTC

STORES = ("persons", "accounts", "transactions", "categories", "categorizations", "rules", "groups", "memberships",
          "category_goals", "group_goals")


def contents(state: LedgerState) -> dict[str, dict]:
    """Every store as a plain dict, for comparing states (states themselves compare by identity)."""
    return {name: dict(getattr(state, name)) for name in STORES}


def rich_state() -> LedgerState:
    """A state that uses every kind of field and value the file has to keep."""
    pat, sam = PersonRecord(uuid4(), "Pat", "#112233"), PersonRecord(uuid4(), "Sam", "#abcdef")
    main = AccountRecord(uuid4(), "Main", AccountType.CHECKING, "RBC", "1234", "everyday", True, pat.id)
    card = AccountRecord(uuid4(), "Visa", AccountType.CREDIT_CARD, "", "", "", False, None, SignConvention.NegativeIsExpense)
    expense = CategoryRecord(uuid4(), "Expense")
    food = CategoryRecord(uuid4(), "Food", expense.id, "Eating")
    groceries = CategoryRecord(uuid4(), "Groceries", food.id, "Café & épicerie")
    income = CategoryRecord(uuid4(), "Income")
    detached = RuleRecord(uuid4(), None, RegexSpec("orphan"))                      # its category is gone: detached
    r_regex = RuleRecord(uuid4(), groceries.id, RegexSpec("DÉPÔT", MatchField.MERCHANT), 90.5, 3, False)
    r_nested = RuleRecord(uuid4(), food.id, AllOf((RegexSpec("a"), Not(KeywordSpec("b", 55.5)), AnyOf((RegexSpec("c"), KeywordSpec("d"))))))
    r_limited = RuleRecord(uuid4(), groceries.id, KeywordSpec("iga", 60.0), 80.0, 2, True, (
        AmountConstraint(Decimal("20"), Decimal("100.50"), Direction.EXPENSE),
        DateConstraint(frozenset({0, 4}), frozenset({1, 15}), date(2026, 1, 1), date(2026, 12, 31))))
    t1 = TransactionRecord(uuid4(), main.id, datetime(2025, 3, 4, tzinfo=UTC), Decimal("-4.50"), "COFFEE ☕", "Joe", "n", "T-1", "BANK-1")
    t2 = TransactionRecord(uuid4(), main.id, datetime(2025, 3, 5, 13, 45, 7, 123456, tzinfo=timezone(timedelta(hours=-5))),
                           Decimal("0.10"), "", "", "", None, None)
    t3 = TransactionRecord(uuid4(), card.id, datetime(2025, 3, 6, tzinfo=UTC), Decimal("1E+2"), "BIG")
    state = (LedgerState().with_(pat, sam).with_(main, card)
             .with_(expense, food, groceries, income).with_(detached, r_regex, r_nested, r_limited)
             .with_(t1, t2, t3))
    condo = GroupRecord(uuid4(), "Condo – été", "#7F77DD", "closing & furniture")
    renos = GroupRecord(uuid4(), "Renos")
    state = state.with_(condo, renos).with_(MembershipRecord(condo.id, t1.id), MembershipRecord(condo.id, t3.id), MembershipRecord(renos.id, t1.id, MembershipSource.RULE))
    state = state.with_(CategoryGoalRecord(food.id, Decimal("500.25"), GoalUnit.MONTH),
        CategoryGoalRecord(groceries.id, Decimal("1E+3"), GoalUnit.YEAR),
        GroupGoalRecord(condo.id, Decimal("20000.00"), None),                     # a total: no unit
        GroupGoalRecord(renos.id, Decimal("9007199254740993.01"), GoalUnit.QUARTER))   # more digits than a float keeps
    return state.with_(Categorization(groceries.id, CategorizationSource.AUTO_REGEX, 87.25, "DÉPÔT", r_regex.id).for_transaction(t1.id), Categorization(food.id, CategorizationSource.MANUAL).for_transaction(t2.id))




class ProjectCase(TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "ledger.budgie"

    def rows(self, type_name: str) -> list[tuple]:
        """``(id, fields)`` of the records of one type, as stored."""
        with closing(sqlite3.connect(self.path)) as connection:
            return connection.execute("SELECT id, fields FROM nodes WHERE type = ? ORDER BY id", (type_name,)).fetchall()

    def every_row(self) -> list[tuple]:
        """Every stored record, as ``(type, id, fields)``."""
        with closing(sqlite3.connect(self.path)) as connection:
            return connection.execute("SELECT type, id, fields FROM nodes ORDER BY type, id").fetchall()

    def sql(self, statement: str, *parameters) -> None:
        with closing(sqlite3.connect(self.path)) as connection:
            connection.execute(statement, parameters)
            connection.commit()

    def reopen(self) -> LedgerState:
        return ProjectFile.open(self.path)[1]

    def names(self) -> list[str]:
        """What is in the folder of the project: a refusal must leave no backup, journal or side file."""
        return sorted(p.name for p in self.path.parent.iterdir())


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
        stored = [json.loads(fields)["date"] for _, fields in self.rows("transaction")]
        self.assertEqual(3, len(stored))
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
        self.assertIsNone(detached[0].category_id)           # detached is None, never a stand-in id

    def test_floats_booleans_and_enums(self):
        state = rich_state()
        ProjectFile.create(self.path, state)
        loaded = self.reopen()
        self.assertEqual(87.25, next(z.confidence for z in loaded.categorizations.values() if z.matched_rule_id))
        self.assertEqual({True, False}, {a.is_active for a in loaded.accounts.values()})
        self.assertEqual({AccountType.CHECKING, AccountType.CREDIT_CARD}, {a.type for a in loaded.accounts.values()})
        self.assertEqual({CategoryLevel.One, CategoryLevel.Two, CategoryLevel.Three}, {loaded.level_of(c.id) for c in loaded.categories.values()})

    def test_the_loaded_state_is_fully_usable(self):
        ProjectFile.create(self.path, rich_state())
        loaded = self.reopen()
        loaded.verify_index()
        self.assertEqual(2, len(loaded.index.txns_for_account(next(a.id for a in loaded.accounts.values() if a.name == "Main"))))
        again = loaded.without(next(iter(loaded.persons)))   # cascades work on a loaded state
        again.verify_index()

    def test_open_returns_a_clean_project(self):
        ProjectFile.create(self.path, rich_state())
        project, state = ProjectFile.open(self.path)
        self.assertIs(state, project.saved_state)
        self.assertFalse(project.is_dirty(state))

    def test_a_sign_convention_survives_a_round_trip_and_none_stays_none(self):
        explicit = AccountRecord(uuid4(), "A", AccountType.CHECKING, sign_convention=SignConvention.PositiveIsExpense)
        implicit = AccountRecord(uuid4(), "B", AccountType.CHECKING)
        ProjectFile.create(self.path, LedgerState().with_(explicit, implicit))
        loaded = self.reopen()
        self.assertEqual(SignConvention.PositiveIsExpense, loaded.accounts[explicit.id].sign_convention)
        self.assertIsNone(loaded.accounts[implicit.id].sign_convention)

    def test_every_record_type_with_every_optional_field_set_and_empty(self):
        """The rich ledger holds each optional field both ways; check that it really does, so the round trip means it."""
        state = rich_state()
        self.assertEqual({None, "T-1"}, {t.transfer_id for t in state.transactions.values()})
        self.assertEqual({None, "BANK-1"}, {t.external_id for t in state.transactions.values()})
        self.assertEqual({None, "DÉPÔT"}, {z.matched_pattern for z in state.categorizations.values()})
        self.assertEqual(2, len({z.matched_rule_id is None for z in state.categorizations.values()}))
        self.assertEqual(2, len({a.owner_id is None for a in state.accounts.values()}))
        self.assertEqual(2, len({a.sign_convention is None for a in state.accounts.values()}))
        self.assertEqual(2, len({c.parent_id is None for c in state.categories.values()}))
        self.assertEqual(2, len({r.category_id is None for r in state.rules.values()}))
        self.assertEqual(2, len({g.color is None for g in state.groups.values()}))
        self.assertEqual({GoalUnit.MONTH, GoalUnit.YEAR}, {g.per for g in state.category_goals.values()})
        self.assertEqual({None, GoalUnit.QUARTER}, {g.per for g in state.group_goals.values()})
        self.assertEqual({MembershipSource.MANUAL, MembershipSource.RULE}, {m.source for m in state.memberships.values()})


def samples_state() -> LedgerState:
    """The scrambled ``samples/`` imported as the app imports them, then categorized (a real, varied ledger)."""
    from budgie.interchange import Import
    from budgie.interchange.formats.csv_format import CsvFormat
    from budgie.interchange.formats.json_format import JsonCategoryFormat
    from budgie.interchange.subjects.categories import CategorySubject
    from budgie.interchange.subjects.transactions import TransactionSubject
    from budgie.readers.parsed import ColumnMapping
    import dataclasses

    folder = Path(__file__).resolve().parents[2] / "samples"
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    state = LedgerState()
    state = Import(CategorySubject(), JsonCategoryFormat()).prepare(state, folder / manifest["categories"]).verdict()(state)
    people = {p["name"]: PersonRecord(uuid4(), p["name"], p["color"]) for p in manifest["people"]}
    state = state.with_(*people.values())
    for entry in manifest["accounts"]:
        convention = SignConvention[entry["sign"]] if entry["sign"] else None
        account = AccountRecord(uuid4(), entry["name"], AccountType[entry["type"]], institution=entry["institution"],
                                owner_id=people[entry["person"]].id, sign_convention=convention)
        state = state.with_(account)
        skip = [s.upper() for s in entry["skip"]]
        csv_format = CsvFormat(ColumnMapping(**entry["columns"]))
        batch = csv_format.read(folder / entry["file"])
        keep = [i for i, row in enumerate(batch.items) if not any(s in row.description.upper() for s in skip)]
        batch = dataclasses.replace(batch, items=tuple(batch.items[i] for i in keep),
                                    origins=tuple(batch.origins[i] for i in keep))
        state = Import(TransactionSubject(account.id), csv_format).prepare_batch(state, batch).verdict()(state)
    return categorize(state)(state)


class TestRoundTripOfRealisticData(ProjectCase):
    def test_the_imported_samples_come_back_equal(self):
        state = samples_state()
        self.assertGreater(len(state.transactions), 100)
        self.assertGreater(len(state.categorizations), 50)
        ProjectFile.create(self.path, state)
        loaded = self.reopen()
        self.assertEqual(contents(state), contents(loaded))
        loaded.verify_index()

    def test_every_rule_spec_and_limit_survives_the_file(self):
        groceries = CategoryRecord(uuid4(), "Expense")
        specs_ = TestSpecsEveryKind.specs
        limits = TestSpecsEveryKind.limits
        rules = [RuleRecord(uuid4(), groceries.id, spec, 55.5, 7, bool(i % 2), limit)
                 for i, (spec, limit) in enumerate((s, l) for s in specs_ for l in limits)]
        state = LedgerState().with_(groceries).with_(*rules)
        ProjectFile.create(self.path, state)
        loaded = self.reopen()
        self.assertEqual(len(specs_) * len(limits), len(loaded.rules))
        self.assertEqual(dict(state.rules), dict(loaded.rules))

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
        project.save(state.with_(replace(limited, constraints=())))
        self.assertEqual((), self.reopen().rules[limited.id].constraints)


class TestSpecsEveryKind:
    """The specs and limits that the round trip of the rules uses (every kind, nested)."""

    specs = [
        RegexSpec("x"), RegexSpec("x", MatchField.MERCHANT), KeywordSpec("k"), KeywordSpec("k", 12.5),
        AllOf((RegexSpec("a"), KeywordSpec("b"))), AnyOf((RegexSpec("a"),)), Not(RegexSpec("a")), AllOf(()),
        AllOf((Not(AnyOf((KeywordSpec("deep"), AllOf((RegexSpec("deeper"),))))), RegexSpec("é"))),
    ]
    limits = (
        (), (AmountConstraint(Decimal("788.42"), Decimal("788.42")),),
        (AmountConstraint(maximum=Decimal("0.10"), direction=Direction.INCOME), DateConstraint(weekdays=frozenset({6}))),
        (DateConstraint(days_of_month=frozenset({31}), start=date(2026, 1, 1)), DateConstraint(end=date(2026, 2, 28))),
    )


class TestIncrementalSave(ProjectCase):
    def setUp(self) -> None:
        super().setUp()
        self.state = rich_state()
        self.project = ProjectFile.create(self.path, self.state)
        self.main = next(a for a in self.state.accounts.values() if a.name == "Main")

    def added_transaction(self, state: LedgerState, description: str = "NEW") -> tuple[LedgerState, TransactionRecord]:
        t = TransactionRecord(uuid4(), self.main.id, datetime(2025, 4, 1, tzinfo=UTC), Decimal("-1"), description)
        return state.with_(t), t

    def test_saving_an_unchanged_state_writes_and_opens_nothing(self):
        with patch("budgie.graph.container.connect", side_effect=AssertionError("the file must not be opened")):
            self.assertEqual(SaveResult(), self.project.save(self.state))

    def test_a_state_with_the_same_records_writes_nothing_and_keeps_the_revision(self):
        again = self.state.with_(next(iter(self.state.transactions.values())))
        self.assertIs(self.state, again)      # a no-op change is the same state; a rebuilt one is tested next
        rebuilt = LedgerState.load([record for store in (
            self.state.persons, self.state.accounts, self.state.transactions, self.state.categories,
            self.state.categorizations, self.state.rules, self.state.groups, self.state.memberships, self.state.category_goals,
            self.state.group_goals)
            for record in store.values()])
        self.assertIsNot(self.state, rebuilt)
        with patch("budgie.graph.container.connect", side_effect=AssertionError("the file must not be opened")):
            self.assertEqual(SaveResult(), self.project.save(rebuilt))
        self.assertEqual(0, ProjectFile.info(self.path).revision)
        self.assertFalse(self.project.is_dirty(rebuilt))

    def test_only_the_changed_rows_are_written(self):
        before = self.every_row()
        after, new = self.added_transaction(self.state)
        result = self.project.save(after)
        self.assertEqual(SaveResult(inserted=1), result)
        rows = self.every_row()
        self.assertEqual(set(before), set(rows) - {row for row in rows if row[1] == str(new.id)})   # every other row is as it was
        self.assertEqual(len(before) + 1, len(rows))
        self.assertEqual(contents(after), contents(self.reopen()))

    def test_one_edit_writes_one_row(self):
        target = next(t for t in self.state.transactions.values() if t.description == "BIG")
        before = self.every_row()
        result = self.project.save(self.state.with_(replace(target, notes="edited")))
        self.assertEqual(SaveResult(updated=1), result)
        changed = set(self.every_row()) ^ set(before)
        self.assertEqual({str(target.id)}, {row[1] for row in changed})
        self.assertEqual(2, len(changed))                     # the old text and the new text of the one row
        self.assertEqual(1, ProjectFile.info(self.path).revision)

    def test_insert_update_and_delete_are_counted_separately(self):
        t = next(iter(self.state.transactions.values()))
        gone = next(t2 for t2 in self.state.transactions.values() if t2.id != t.id)
        after, new = self.added_transaction(self.state)
        after = after.with_(replace(t, description="EDITED")).without(gone.id)
        result = self.project.save(after)
        self.assertEqual((1, 1), (result.inserted, result.updated))
        self.assertGreaterEqual(result.deleted, 1)
        self.assertEqual(contents(after), contents(self.reopen()))

    def test_a_cascading_delete_removes_the_dependent_rows(self):
        after = self.state.without(self.main.id)
        result = self.project.save(after)
        self.assertEqual(1 + 2 + 2 + 2, result.deleted)   # the account, its two transactions, their two categorizations, their two memberships
        self.assertEqual(contents(after), contents(self.reopen()))
        self.assertEqual(1, len(self.rows("account")))

    def test_a_change_to_a_categorization_is_one_updated_row(self):
        key = next(k for k, z in self.state.categorizations.items() if z.matched_rule_id is not None)   # the rule-made one
        food = next(c for c in self.state.categories.values() if c.name == "Food")
        after = self.state.with_(Categorization(food.id, CategorizationSource.MANUAL).for_transaction(key))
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
        after = self.state.with_(replace(pat, name="CHANGED")).with_(replace(main, name="CHANGED"))
        before = self.every_row()
        # The revision is the last thing a save writes: the rows of both records are in the transaction by then.
        with patch("budgie.graph.container._set_meta", side_effect=RuntimeError("disk on fire")):
            with self.assertRaises(RuntimeError):
                self.project.save(after)
        self.assertEqual(before, self.every_row())
        self.assertEqual(contents(self.state), contents(self.reopen()))
        self.assertIs(self.state, self.project.saved_state)
        self.assertEqual(0, ProjectFile.info(self.path).revision)

    def test_after_a_failed_save_the_next_one_works(self):
        pat = next(iter(self.state.persons.values()))
        after = self.state.with_(replace(pat, name="X"))
        with patch("budgie.graph.container._set_meta", side_effect=sqlite3.OperationalError("database is locked")):
            with self.assertRaises(ProjectError) as context:
                self.project.save(after)
        self.assertIn("locked", str(context.exception))
        self.assertEqual(SaveResult(updated=1), self.project.save(after))
        self.assertEqual(contents(after), contents(self.reopen()))

    def test_a_file_changed_behind_the_back_is_not_overwritten(self):
        other, other_state = ProjectFile.open(self.path)
        pat = next(iter(self.state.persons.values()))
        theirs = other_state.with_(replace(pat, name="THEIRS"))
        other.save(theirs)
        mine = self.state.with_(replace(pat, name="MINE"))
        with self.assertRaises(ProjectError) as context:
            self.project.save(mine)
        self.assertIn("changed by something else", str(context.exception))
        self.assertIn("nothing was saved", str(context.exception))
        self.assertEqual("THEIRS", self.reopen().persons[pat.id].name)
        self.assertIs(self.state, self.project.saved_state)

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

        def two_rows_then_fail(graph):
            yield "person", str(uuid4()), '{"color":"#000000","name":"A"}'
            raise RuntimeError("boom")

        with patch("budgie.graph.container._rows", two_rows_then_fail):
            with self.assertRaises(RuntimeError):
                ProjectFile.create(target, self.state)
        self.assertEqual([], [p.name for p in Path(self.directory.name).iterdir() if p.name.startswith("new")])

    def test_a_failed_overwrite_keeps_the_old_project(self):
        def one_row_then_fail(graph):
            yield "person", str(uuid4()), '{"color":"#000000","name":"A"}'
            raise RuntimeError("boom")

        with patch("budgie.graph.container._rows", one_row_then_fail):
            with self.assertRaises(RuntimeError):
                ProjectFile.create(self.path, LedgerState(), overwrite=True)
        self.assertEqual(contents(self.state), contents(self.reopen()))

    def test_save_as_makes_a_second_project_and_leaves_the_first(self):
        other = Path(self.directory.name) / "copy.budgie"
        copy = self.project.save_as(other, self.state)
        self.assertEqual(other, copy.path)
        self.assertEqual(contents(self.state), contents(ProjectFile.open(other)[1]))
        self.assertEqual(contents(self.state), contents(self.reopen()))
        self.assertEqual(self.path, self.project.path)

    def test_save_as_writes_from_memory_not_from_the_file(self):
        pat = next(iter(self.state.persons.values()))
        changed = self.state.with_(replace(pat, name="NOT SAVED YET"))
        copy = self.project.save_as(Path(self.directory.name) / "copy.budgie", changed)
        self.assertIs(changed, copy.saved_state)
        self.assertEqual("NOT SAVED YET", ProjectFile.open(copy.path)[1].persons[pat.id].name)
        self.assertEqual(pat.name, self.reopen().persons[pat.id].name)

    def test_save_as_works_when_this_file_is_gone(self):
        self.path.unlink()
        copy = self.project.save_as(Path(self.directory.name) / "copy.budgie", self.state)
        self.assertEqual(contents(self.state), contents(ProjectFile.open(copy.path)[1]))

    def test_save_as_refuses_an_existing_file_and_this_file(self):
        other = Path(self.directory.name) / "copy.budgie"
        other.write_bytes(b"mine")
        with self.assertRaises(ProjectError):
            self.project.save_as(other, self.state)
        self.assertEqual(b"mine", other.read_bytes())
        with self.assertRaises(ProjectError):
            self.project.save_as(self.path, self.state, overwrite=True)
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
        for attempt in (ProjectFile.open, ProjectFile.info):
            with self.assertRaises(ProjectError):
                attempt(self.path)
        self.assertEqual("this is not sqlite", self.path.read_text(encoding="utf-8"))

    def test_a_database_that_is_not_a_budgie_project(self):
        with closing(sqlite3.connect(self.path)) as connection:
            connection.execute("CREATE TABLE other (x)")
            connection.commit()
        original = self.path.read_bytes()
        for attempt in (ProjectFile.open, ProjectFile.info):
            with self.assertRaises(ProjectError) as context:
                attempt(self.path)
            self.assertIn("not a Budgie project", str(context.exception))
        self.assertEqual(original, self.path.read_bytes())
        self.assertEqual([self.path.name], self.names())

    def test_a_project_from_a_newer_program(self):
        from budgie.graph.container import Container
        Container.create(self.path, ContainerSpec(APPLICATION_ID, SPEC.schema, SCHEMA_VERSION + 1))
        for attempt in (ProjectFile.open, ProjectFile.info):
            with self.assertRaises(ProjectError) as context:
                attempt(self.path)
            self.assertIn("newer version", str(context.exception))

    def test_a_file_with_a_damaged_header(self):
        ProjectFile.create(self.path, rich_state())
        self.sql("DELETE FROM graph_meta WHERE key = 'manifest_hash'")
        with self.assertRaises(ProjectError) as context:
            ProjectFile.open(self.path)
        self.assertIn("damaged project header", str(context.exception))

    def test_a_file_that_cannot_be_read_to_the_end_is_damaged(self):
        ProjectFile.create(self.path, samples_state())
        data = bytearray(self.path.read_bytes())
        for offset in range(len(data) // 2, len(data) // 2 + 4096):    # trash the middle of the file
            data[offset] = 0xFF
        self.path.write_bytes(bytes(data))
        with self.assertRaises(ProjectError):
            ProjectFile.open(self.path)

    def test_a_row_that_cannot_be_a_record_is_refused_and_named(self):
        ProjectFile.create(self.path, rich_state())
        cases = {
            "account": "UPDATE nodes SET fields = json_set(fields, '$.type', 'SPACESHIP') WHERE type = 'account'",
            "transaction": "UPDATE nodes SET fields = json_set(fields, '$.date', 'yesterday') WHERE type = 'transaction'",
            "transaction ": "UPDATE nodes SET fields = json_set(fields, '$.amount', 'lots') WHERE type = 'transaction'",
            "rule": "UPDATE nodes SET fields = '{not json' WHERE type = 'rule'",
            "rule ": "UPDATE nodes SET fields = json_set(fields, '$.spec.type', 'telepathy') WHERE type = 'rule'",
            "category": "UPDATE nodes SET fields = json_set(fields, '$.level', 'Nine') WHERE type = 'category'",
            "category_goal": "UPDATE nodes SET fields = json_set(fields, '$.amount', '-5') WHERE type = 'category_goal'",
            "group_goal": "UPDATE nodes SET fields = json_set(fields, '$.amount', '-5') WHERE type = 'group_goal'",
            "person": "UPDATE nodes SET fields = json_set(fields, '$.surprise', 1) WHERE type = 'person'",
            # a goal of a category with no unit: the type has no way to say it
            "category_goal ": "UPDATE nodes SET fields = json_set(fields, '$.per', NULL) WHERE type = 'category_goal'",
            # a goal that is not the goal its category (or its group and unit) gives: the id is derived, so it is refused
            "category_goal  ": "UPDATE nodes SET fields = json_set(fields, '$.category_id', (SELECT c.id FROM nodes c WHERE c.type = 'category' AND c.id <> json_extract(nodes.fields, '$.category_id') LIMIT 1)) WHERE type = 'category_goal' AND id = (SELECT id FROM nodes WHERE type = 'category_goal' LIMIT 1)",
            "group_goal ": "UPDATE nodes SET fields = json_set(fields, '$.per', 'MONTH') WHERE type = 'group_goal' AND json_extract(fields, '$.per') IS NULL",
            # two goals for one category: a copy of the goal under another id (the id of a goal is its category's)
            "category_goal   ": "INSERT INTO nodes SELECT type, 'b2a4bb9f-7c31-4d57-9b0a-3c0a2d9f9a11', fields FROM nodes WHERE type = 'category_goal' LIMIT 1",
        }
        original = self.path.read_bytes()
        for label, statement in cases.items():
            with self.subTest(label.strip(), statement=statement):
                self.path.write_bytes(original)
                self.sql(statement)
                victims = {row[0] for row in self.rows(label.strip())}
                with self.assertRaises(ProjectError) as context:
                    ProjectFile.open(self.path)
                message = str(context.exception)
                kind = label.strip()                                        # the type: by its name, or by its class
                self.assertTrue(kind in message or kind.title().replace("_", "") + "Record" in message, message)
                if "'$.amount', '-5'" in statement and kind.endswith("_goal"):
                    # the kernel's check of an amount (``positive``) says the type, the field and the value, and not the id
                    self.assertIn(f"{kind.title().replace('_', '')}Record.amount must be positive, not -5", message)
                else:
                    self.assertTrue(any(id_ in message for id_ in victims), message)   # and at least one record, by id

    def test_damage_that_reading_the_records_does_not_meet_is_found_too(self):
        project = ProjectFile.create(self.path)
        for number in range(40):
            project.save_filter(f"filter {number}", "FILLER " * 100)
        content = bytearray(self.path.read_bytes())
        size = int.from_bytes(content[16:18], "big")
        page = content.index(b"FILLER", size) // size      # a page of the interface's table: no record is on it
        content[page * size:page * size + 8] = b"\xff" * 8
        self.path.write_bytes(content)
        with self.assertRaises(ProjectError) as context:
            ProjectFile.open(self.path)
        self.assertIn("damaged", str(context.exception))

    def test_a_damaged_row_names_its_type_id_and_field(self):
        state = rich_state()
        ProjectFile.create(self.path, state)
        target = next(t for t in state.transactions.values() if t.description == "BIG")
        self.sql("UPDATE nodes SET fields = json_set(fields, '$.amount', 'lots') WHERE type = 'transaction' AND id = ?",
                 str(target.id))
        with self.assertRaises(ProjectError) as context:
            ProjectFile.open(self.path)
        message = str(context.exception)
        for part in ("transaction", str(target.id), "amount"):
            self.assertIn(part, message)

    def test_a_date_without_a_zone_is_refused_not_guessed(self):
        ProjectFile.create(self.path, rich_state())
        self.sql("UPDATE nodes SET fields = json_set(fields, '$.date', '2025-03-04T00:00:00') WHERE type = 'transaction'")
        with self.assertRaises(ProjectError) as context:
            ProjectFile.open(self.path)
        self.assertIn("no time zone", str(context.exception))

    def test_data_that_breaks_a_reference_is_refused_whole(self):
        ProjectFile.create(self.path, rich_state())
        self.sql("UPDATE nodes SET fields = json_set(fields, '$.account_id', ?) WHERE type = 'transaction'", str(uuid4()))
        with self.assertRaises(ProjectError) as context:
            ProjectFile.open(self.path)
        self.assertIn("refused", str(context.exception))
        self.assertIn("account", str(context.exception))

    def test_a_categorization_citing_a_missing_rule_is_refused(self):
        ProjectFile.create(self.path, rich_state())
        self.sql("DELETE FROM nodes WHERE type = 'rule'")
        with self.assertRaises(ProjectError) as context:
            ProjectFile.open(self.path)
        self.assertIn("rule", str(context.exception))

    def test_a_membership_row_with_a_wrong_id_is_refused(self):
        ProjectFile.create(self.path, rich_state())
        self.sql("UPDATE nodes SET id = ? WHERE type = 'membership' AND id = (SELECT MIN(id) FROM nodes WHERE type = 'membership')",
                 str(uuid4()))
        with self.assertRaises(ProjectError) as context:
            ProjectFile.open(self.path)
        self.assertIn("MembershipRecord", str(context.exception))
        self.assertIn("derived id", str(context.exception))

    def test_a_refusal_leaves_the_file_as_it_was(self):
        ProjectFile.create(self.path, rich_state())
        self.sql("UPDATE nodes SET fields = json_set(fields, '$.amount', 'lots') WHERE type = 'transaction'")
        original = self.path.read_bytes()
        with self.assertRaises(ProjectError):
            ProjectFile.open(self.path)
        self.assertEqual(original, self.path.read_bytes())
        self.assertEqual([self.path.name], self.names())

    def test_tables_of_other_tools_are_ignored_and_a_stray_key_in_a_record_is_not(self):
        state = rich_state()
        ProjectFile.create(self.path, state)
        self.sql("CREATE TABLE notes (id TEXT, text TEXT)")
        self.sql("CREATE TABLE ui_extra (x)")           # a table of the interface that this build does not know
        self.assertEqual(contents(state), contents(self.reopen()))


class TestTheSignature(ProjectCase):
    """The file has an identity of its own, so builds that do not know it refuse it and this code refuses theirs."""

    def old_format_file(self) -> bytes:
        """A file as the builds before the kernel wrote it: their application id, version 7, one table per store."""
        with closing(sqlite3.connect(self.path)) as connection:
            connection.execute(f"PRAGMA application_id = {LEGACY_APPLICATION_ID}")
            connection.execute("PRAGMA user_version = 7")
            connection.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            connection.execute("INSERT INTO meta VALUES ('revision', '12')")
            connection.execute("CREATE TABLE persons (id TEXT PRIMARY KEY, name TEXT NOT NULL, color TEXT NOT NULL)")
            connection.execute("INSERT INTO persons VALUES (?, 'Pat', '#112233')", (str(uuid4()),))
            connection.commit()
        return self.path.read_bytes()

    def test_a_new_file_carries_its_own_application_id_and_version_one(self):
        ProjectFile.create(self.path)
        with closing(sqlite3.connect(self.path)) as connection:
            self.assertEqual(APPLICATION_ID, connection.execute("PRAGMA application_id").fetchone()[0])
            self.assertEqual(1, connection.execute("PRAGMA user_version").fetchone()[0])
            self.assertEqual("1", connection.execute("SELECT value FROM graph_meta WHERE key = 'version'").fetchone()[0])
        self.assertEqual((1, 0), (SCHEMA_VERSION, SPEC.version_offset))
        self.assertNotEqual(LEGACY_APPLICATION_ID, APPLICATION_ID)

    def test_the_application_id_is_documented_and_is_the_four_letters(self):
        self.assertEqual(b"BDG2", APPLICATION_ID.to_bytes(4, "big"))
        self.assertEqual(b"BUDG", LEGACY_APPLICATION_ID.to_bytes(4, "big"))

    def test_the_old_application_id_is_the_one_the_old_build_checks(self):
        """The old build reads ``PRAGMA application_id`` and refuses any file that is not ``0x42554447``; ours is not."""
        ProjectFile.create(self.path)
        with closing(sqlite3.connect(self.path)) as connection:
            self.assertNotEqual(0x42554447, connection.execute("PRAGMA application_id").fetchone()[0])

    def test_a_file_in_the_old_format_is_refused_with_the_way_to_convert_it(self):
        original = self.old_format_file()
        for attempt in (ProjectFile.open, ProjectFile.info):
            with self.assertRaises(ProjectError) as context:
                attempt(self.path)
            message = str(context.exception)
            self.assertIn("old format", message)
            self.assertIn("tools/convert_legacy_project.py", message)
            self.assertIn(str(self.path), message)
        self.assertEqual(original, self.path.read_bytes())          # byte for byte
        self.assertEqual([self.path.name], self.names())            # no backup, no journal, no side file

    def test_a_file_in_the_old_format_is_refused_whatever_its_version(self):
        self.old_format_file()
        for version in (1, 3, 7):
            with self.subTest(version=version):
                self.sql(f"PRAGMA user_version = {version}")
                with self.assertRaises(ProjectError) as context:
                    ProjectFile.open(self.path)
                self.assertIn("old format", str(context.exception))

    def test_a_file_that_is_no_budgie_file_at_all_is_refused_as_before(self):
        with closing(sqlite3.connect(self.path)) as connection:
            connection.execute("PRAGMA application_id = 12345")
            connection.execute("CREATE TABLE persons (id TEXT)")
            connection.commit()
        with self.assertRaises(ProjectError) as context:
            ProjectFile.open(self.path)
        self.assertIn("not a Budgie project file", str(context.exception))
        self.assertNotIn("old format", str(context.exception))

    def test_a_current_file_is_not_touched_or_backed_up_by_opening_it(self):
        ProjectFile.create(self.path, rich_state())
        before = self.path.read_bytes()
        ProjectFile.open(self.path)
        ProjectFile.info(self.path)
        self.assertEqual(before, self.path.read_bytes())
        self.assertEqual([self.path.name], self.names())


class TestTheFormatIsADraft(ProjectCase):
    """A file whose data has another shape than this code's is refused; nothing is migrated, backed up or locked."""

    def draft_file(self) -> bytes:
        """A file that claims this code's signature and version but was written by a build with another schema."""
        from budgie.graph import Schema
        from budgie.graph.container import Container
        from budgie.ledger.schema import NAMESPACES
        other = ContainerSpec(APPLICATION_ID, Schema(nodes={"person": PersonRecord},
                                                    namespaces={"person": NAMESPACES["person"]}), SCHEMA_VERSION)
        Container.create(self.path, other)
        return self.path.read_bytes()

    def test_a_draft_from_another_build_is_refused_with_a_clear_message(self):
        original = self.draft_file()
        for attempt in (ProjectFile.open, ProjectFile.info):
            with self.assertRaises(ProjectError) as context:
                attempt(self.path)
            message = str(context.exception)
            self.assertIn("another shape", message)
            self.assertIn("draft", message)
            self.assertIn("convert the original project again", message)
            self.assertIn("tools/convert_legacy_project.py", message)
        self.assertEqual(original, self.path.read_bytes())
        self.assertEqual([self.path.name], self.names())

    def test_a_draft_says_what_differs(self):
        self.draft_file()
        with self.assertRaises(ProjectError) as context:
            ProjectFile.open(self.path)
        self.assertIn("account", str(context.exception))     # the record types this build has and the draft lacks

    def test_the_manifest_of_the_file_is_the_one_of_the_code(self):
        ProjectFile.create(self.path)
        with closing(sqlite3.connect(self.path)) as connection:
            stored = connection.execute("SELECT value FROM graph_meta WHERE key = 'manifest_hash'").fetchone()[0]
        self.assertEqual(SPEC.manifest_hash, stored)

    def test_nothing_of_a_snapshot_a_lock_or_a_migration_is_written(self):
        ProjectFile.create(self.path, rich_state())
        with closing(sqlite3.connect(self.path)) as connection:
            tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        self.assertEqual({"nodes", "graph_meta", "graph_owners"}, tables)      # the ui tables come with the first use

    def test_the_file_is_the_container_and_nothing_per_store(self):
        ProjectFile.create(self.path, rich_state())
        with closing(sqlite3.connect(self.path)) as connection:
            tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        for old in ("persons", "accounts", "transactions", "categories", "categorizations", "rules", "groups",
                    "memberships", "goals", "meta", "saved_filters"):
            self.assertNotIn(old, tables)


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

    def test_the_filters_are_in_the_tables_of_the_ui_owner_with_their_own_version(self):
        self.project.save_filter("A", "x")
        with closing(sqlite3.connect(self.path)) as connection:
            self.assertEqual([("A", "x")], connection.execute("SELECT name, body FROM ui_saved_filters").fetchall())
            self.assertEqual([("ui", 1)], connection.execute("SELECT owner, version FROM graph_owners").fetchall())
            names = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        self.assertEqual({f"ui_{name}" for name in UI_TABLES}, {n for n in names if n.startswith("ui_")})

    def test_filters_of_a_newer_interface_are_refused_not_overwritten(self):
        self.project.save_filter("A", "x")
        self.sql("UPDATE graph_owners SET version = 2 WHERE owner = 'ui'")
        fresh, _ = ProjectFile.open(self.path)         # the ledger opens: the tables of the interface are not its business
        with self.assertRaises(ProjectError) as context:
            fresh.saved_filters()
        self.assertIn("version 2", str(context.exception))
        self.assertEqual([("A", "x")], [tuple(r) for r in self.table_rows("ui_saved_filters")])

    def table_rows(self, table: str) -> list[tuple]:
        with closing(sqlite3.connect(self.path)) as connection:
            return connection.execute(f"SELECT * FROM {table}").fetchall()

    def test_a_file_without_the_tables_gets_them_on_first_use(self):
        self.path.unlink()
        ProjectFile.create(self.path)
        fresh, _ = ProjectFile.open(self.path)
        self.assertEqual(({}, None, {}), (fresh.saved_filters(), fresh.last_filter(), fresh.view_settings()))
        fresh.save_filter("A", "x")
        self.assertEqual({"A": "x"}, ProjectFile.open(self.path)[0].saved_filters())

    def test_reading_the_settings_never_writes(self):
        for name, prepare in (("without the tables", lambda p: None), ("with them", lambda p: p.save_filter("A", "x"))):
            with self.subTest(file=name):
                self.path.unlink(missing_ok=True)
                prepare(ProjectFile.create(self.path))
                before = self.path.read_bytes()
                project, _ = ProjectFile.open(self.path)
                # Any lock for writing would now have to wait for this one, and fail: a reader needs none.
                with closing(sqlite3.connect(self.path, isolation_level=None)) as other:
                    other.execute("BEGIN IMMEDIATE")
                    with patch("budgie.graph.container.Owner.ensure_tables", side_effect=AssertionError("a read wrote")):
                        project.saved_filters(), project.last_filter(), project.view_settings(), project.view_setting("a")
                    other.execute("ROLLBACK")
                self.assertEqual(before, self.path.read_bytes())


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
        project = ProjectFile.create(self.path, rich_state(), overwrite=True)
        before_rows, before = self.every_row(), ProjectFile.info(self.path)
        with closing(sqlite3.connect(self.path)) as connection:
            meta_before = connection.execute("SELECT key, value FROM graph_meta ORDER BY key").fetchall()
        project.set_view_setting("a", "one")
        project.save_filter("f", "g")
        project.set_last_filter("h")
        with closing(sqlite3.connect(self.path)) as connection:
            meta_after = connection.execute("SELECT key, value FROM graph_meta ORDER BY key").fetchall()
        self.assertEqual(before.revision, ProjectFile.info(self.path).revision)
        self.assertEqual(before_rows, self.every_row())            # not one record row changed
        self.assertEqual(meta_before, meta_after)                  # nor the revision, nor the dates

    def test_save_as_takes_the_settings_along(self):
        self.project.set_view_setting("a", "one")
        self.project.set_view_setting("b", "two")
        copy = self.project.save_as(self.path.with_name("copy.budgie"), LedgerState())
        self.assertEqual({"a": "one", "b": "two"}, copy.view_settings())

    def test_an_export_copies_none_of_them(self):
        project = ProjectFile.create(self.path, rich_state(), overwrite=True)
        project.set_view_setting("dashboard_layout", "mine")
        project.save_filter("f", "g")
        project.set_last_filter("h")
        sink = self.path.with_name("part.budgie")
        export_project(project.saved_state, ExportSelection(), sink)
        with closing(sqlite3.connect(sink)) as connection:
            tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            owners = connection.execute("SELECT * FROM graph_owners").fetchall()
        self.assertEqual({"nodes", "graph_meta", "graph_owners"}, tables)
        self.assertEqual([], owners)
        opened, state = ProjectFile.open(sink)
        self.assertEqual(contents(project.saved_state), contents(state))
        self.assertEqual(({}, None, {}), (opened.saved_filters(), opened.last_filter(), opened.view_settings()))


class TestGroupsInTheFile(ProjectCase):
    def setUp(self) -> None:
        super().setUp()
        self.account = AccountRecord(uuid4(), "Main", AccountType.CHECKING)
        self.txns = [TransactionRecord(uuid4(), self.account.id, datetime(2026, 1, i + 1, tzinfo=timezone.utc), Decimal("-5"), f"T{i}")
                     for i in range(3)]
        self.group = GroupRecord(uuid4(), "Condo")
        self.state = (LedgerState().with_(self.account).with_(*self.txns).with_(self.group)
                      .with_(*[MembershipRecord(self.group.id, t.id) for t in self.txns[:2]]))
        self.project = ProjectFile.create(self.path, self.state)

    def test_groups_and_memberships_survive_a_reopen(self):
        loaded = self.reopen()
        self.assertEqual(self.group, loaded.groups[self.group.id])
        self.assertEqual(set(self.state.memberships), set(loaded.memberships))
        self.assertEqual(MembershipSource.MANUAL, next(iter(loaded.memberships.values())).source)

    def test_an_edit_to_a_group_writes_only_that_row(self):
        renamed = replace(self.group, name="Condo 2026")
        result = self.project.save(self.state.with_(renamed))
        self.assertEqual((0, 1, 0), (result.inserted, result.updated, result.deleted))
        self.assertEqual("Condo 2026", self.reopen().groups[self.group.id].name)

    def test_taking_a_transaction_out_deletes_one_row(self):
        membership = MembershipRecord(self.group.id, self.txns[0].id)
        result = self.project.save(self.state.without(membership.id))
        self.assertEqual((0, 0, 1), (result.inserted, result.updated, result.deleted))
        self.assertEqual({self.txns[1].id}, {m.transaction_id for m in self.reopen().memberships.values()})

    def test_deleting_a_group_or_a_transaction_removes_its_memberships_from_the_file(self):
        self.project.save(self.state.without(self.group.id))
        loaded = self.reopen()
        self.assertEqual((0, 0, 3), (len(loaded.groups), len(loaded.memberships), len(loaded.transactions)))

    def test_info_counts_the_group_records(self):
        info = ProjectFile.info(self.path)
        self.assertEqual((1, 2), (info.counts["groups"], info.counts["memberships"]))


class TestInfo(ProjectCase):
    def test_counts_and_times(self):
        state = rich_state()
        ProjectFile.create(self.path, state)
        info = ProjectFile.info(self.path)
        self.assertEqual(
            {"persons": 2, "accounts": 2, "categories": 4, "rules": 4, "transactions": 3, "categorizations": 2,
             "groups": 2, "memberships": 3, "category_goals": 2, "group_goals": 2}, info.counts)
        self.assertEqual((SCHEMA_VERSION, 0), (info.version, info.revision))
        self.assertTrue(info.created_at and info.saved_at)
        self.assertEqual(self.path, info.path)

    def test_an_empty_project(self):
        ProjectFile.create(self.path)
        info = ProjectFile.info(self.path)
        self.assertEqual(0, sum(info.counts.values()))
        self.assertEqual(set(STORES), set(info.counts))     # a store with no row still has its count


class TestAutoSave(ProjectCase):
    def setUp(self) -> None:
        super().setUp()
        self.state = rich_state()
        self.project = ProjectFile.create(self.path, self.state)
        self.session = Session(self.state)
        self.main = next(a for a in self.state.accounts.values() if a.name == "Main")

    def add(self, description: str):
        t = TransactionRecord(uuid4(), self.main.id, datetime(2025, 5, 1, tzinfo=UTC), Decimal("-2"), description)
        return self.session.apply(lambda s: s.with_(t), f"add {description}")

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
