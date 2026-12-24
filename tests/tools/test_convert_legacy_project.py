"""The one-time conversion of an old project file (``tools/convert_legacy_project.py``, ``tools/legacy_v7.py``).

The old files are made here from the frozen old DDL (``legacy_old_files``), never by the code of the app. Every check,
every repair and the final proof is covered by a test that was seen to fail when the code was broken on purpose.
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import random
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from decimal import Decimal
from pathlib import Path
from uuid import UUID
from unittest import TestCase, mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import convert_legacy_project as tool  # noqa: E402
import legacy_v7  # noqa: E402
from legacy_old_files import (  # noqa: E402
    OLD_APPLICATION_ID, OldBuilder, make_old_file, membership_row_id, new_id, rows_from_state, samples_state,
)

from budgie.project.file import ProjectFile  # noqa: E402

NIL = "00000000-0000-0000-0000-000000000000"


def digest_of(directory: Path) -> dict[str, str]:
    """Every file of a folder (name -> SHA-256), to see that nothing was added, removed or changed."""
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(directory.iterdir()) if p.is_file()}


class Case(TestCase):
    """A scratch folder for each test, and a way to run the tool as the command line does."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="budgie-conv-")
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)

    def run_tool(self, *args: str | Path) -> tuple[int, str, str]:
        """Run ``main`` with these arguments; the exit code, what it printed, what it printed on stderr."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = tool.main([str(a) for a in args])
        return code, out.getvalue(), err.getvalue()

    def old(self, builder: OldBuilder, name: str = "old.budgie", **options: object) -> Path:
        return builder.write(self.dir / name, **options)

    def problems_of(self, path: Path) -> list[tool.Problem]:
        return tool.examine(path)[1].problems

    def codes_of(self, path: Path) -> list[str]:
        return sorted(p.code for p in self.problems_of(path))

    def repairs_of(self, path: Path) -> list[tool.Repair]:
        return tool.examine(path)[1].repairs

    def convert_ok(self, path: Path, name: str = "new.budgie") -> tuple[Path, str]:
        """Convert and expect success; the new file and the report."""
        target = self.dir / name
        code, out, err = self.run_tool(path, target)
        self.assertEqual((0, ""), (code, err), out)
        self.assertTrue(target.exists())
        return target, out


def basic() -> tuple[OldBuilder, dict[str, str]]:
    """A small valid old ledger: the four kinds, two levels, an account of a person, a rule, a goal, a group."""
    b = OldBuilder()
    ids: dict[str, str] = {}
    ids["alex"] = b.person("Alex Morin")
    ids["acct"] = b.account("Chequing", ids["alex"])
    for kind in ("Income", "Savings", "Expense", "Transfer"):
        ids[kind] = b.category(kind)
    ids["food"] = b.category("Food", ids["Expense"])
    ids["coffee"] = b.category("Coffee", ids["food"])
    ids["rule"] = b.rule(ids["coffee"])
    ids["t1"] = b.transaction(ids["acct"], amount="-4.50", description="COFFEE")
    b.categorize(ids["t1"], ids["coffee"], "auto_regex", 90.0, "COFFEE", ids["rule"])
    ids["group"] = b.group("Condo")
    b.member(ids["group"], ids["t1"])
    ids["goal"] = b.goal("300", ids["food"])
    return b, ids


def rich() -> tuple[OldBuilder, dict[str, str]]:
    """A valid old ledger with every record type, every spec and limit, every optional field set and empty."""
    b = OldBuilder()
    ids: dict[str, str] = {}
    ids["alex"] = b.person("Alex Morin", "#1D9E75")
    ids["sam"] = b.person("Sam Roy", "#7F77DD")
    ids["full"] = b.account("Chequing", ids["alex"], type="checking", institution="RBC", last4="1234",
                            description="main", active=1, sign=-1)
    ids["bare"] = b.account("Cash", None, type="cash", active=0)
    ids["card"] = b.account("Chequing", ids["sam"], type="credit_card")
    for kind in ("Income", "Savings", "Expense", "Transfer"):
        ids[kind] = b.category(kind)
    ids["food"] = b.category("Food", ids["Expense"], description="what we eat")
    ids["coffee"] = b.category("Coffee", ids["food"])
    ids["pay"] = b.category("Salary", ids["Income"])
    ids["rainy"] = b.category("Rainy day", ids["Savings"])
    keyword = {"kind": "keyword", "keyword": "coffee", "threshold": 72.5}
    rules = [
        b.rule(ids["coffee"], {"kind": "regex", "pattern": "COFFEE", "field": "description"}, confidence=50.5, priority=-3),
        b.rule(ids["coffee"], {"kind": "regex", "pattern": "[", "field": "merchant"}, enabled=0),
        b.rule(ids["food"], keyword),
        b.rule(ids["food"], {"kind": "keyword", "keyword": "x", "threshold": 0}),
        b.rule(ids["pay"], {"kind": "all_of", "specs": [keyword, {"kind": "not", "spec": {
            "kind": "regex", "pattern": "REFUND", "field": "any"}}]}),
        b.rule(ids["pay"], {"kind": "any_of", "specs": [keyword, {"kind": "all_of", "specs": []}]}),
        b.rule(ids["coffee"], constraints=[
            {"kind": "amount", "minimum": "1.50", "maximum": "9.99", "direction": "expense"},
            {"kind": "amount", "minimum": "100", "maximum": None, "direction": "income"},
            {"kind": "date", "weekdays": [0, 6], "days_of_month": [1, 15, 31], "start": "2026-01-01", "end": "2026-12-31"},
            {"kind": "date", "weekdays": [], "days_of_month": [], "start": "2026-01-01", "end": None},
        ]),
    ]
    ids["rules"] = ",".join(rules)
    t_full = b.transaction(ids["full"], "2026-03-02T13:45:10+00:00", "-10.50", "COFFEE SHOP", "Joe's", "a note", "T-1", "BANK-1")
    t_bare = b.transaction(ids["bare"], "2026-03-03T00:00:00+00:00", "1234567890.123456", "")
    t_zero = b.transaction(ids["card"], "2026-03-04T09:00:00-05:00", "0.00", "ZERO")
    ids.update(t_full=t_full, t_bare=t_bare, t_zero=t_zero)
    b.categorize(t_full, ids["coffee"], "auto_regex", 87.5, "COFFEE", rules[0])
    b.categorize(t_bare, ids["pay"], "manual")
    b.categorize(t_zero, ids["rainy"], "imported", 100.0)
    ids["g1"] = b.group("Condo", "#FF0000", "the condo")
    ids["g2"] = b.group("Trip")
    b.member(ids["g1"], t_full)
    b.member(ids["g1"], t_bare, "rule")
    b.member(ids["g2"], t_full)
    b.goal("500", ids["coffee"], per="weekly")
    b.goal("1200.50", ids["food"], per="monthly")
    b.goal("3000", ids["pay"], per="quarterly")
    b.goal("9000", ids["rainy"], per="yearly")
    b.goal("800", None, ids["g1"], "monthly")
    b.goal("100", None, ids["g1"], "yearly")
    b.goal("5000", None, ids["g2"], None)
    ids["rule_ids"] = ",".join(rules)
    return b, ids


def merge_ledger() -> tuple[OldBuilder, dict[str, str]]:
    """``basic`` plus two more roots of the kind Expense, with fewer categories than the first (which has five).

    The ids of the two clashing "food" categories are fixed, so the order in which the tool moves them is known.
    """
    b, ids = basic()
    for name in ("Rent", "Fun", "Pets"):
        b.category(name, ids["Expense"])
    ids["twin"] = b.category("expense")
    ids["twin_food"] = b.category("food", ids["twin"], id="10000000-0000-4000-8000-000000000000")
    ids["twin_gas"] = b.category("Gas", ids["twin"])
    ids["twin_gas2"] = b.category("Pumps", ids["twin_gas"])
    ids["third"] = b.category(" EXPENSE ", description="the third")
    ids["third_food"] = b.category("FOOD ", ids["third"], id="20000000-0000-4000-8000-000000000000")
    t2 = b.transaction(ids["acct"], amount="-7.00", description="ON TWIN")
    t3 = b.transaction(ids["acct"], amount="-8.00", description="ON ROOT")
    b.categorize(t2, ids["twin_gas"])
    b.categorize(t3, ids["twin"])
    ids["twin_rule"] = b.rule(ids["twin"], {"kind": "regex", "pattern": "TWIN", "field": "any"})
    ids["t2"], ids["t3"] = t2, t3
    return b, ids


FILTERS = [("Zebra", '{"a": 1}'), ("Apple", "plain text"), ("Mid", "")]
META = {"last_filter": '{"accounts": []}', "view.dashboard_layout": '{"shown": ["x"]}', "view.density": "compact",
        "unknown_key": "kept nowhere"}


# ---- the source file --------------------------------------------------------------------------------------------------

class TestReadingHalf(Case):
    """The decoder of the old file is stand-alone and refuses what it cannot read."""

    def test_it_imports_nothing_of_the_new_code(self):
        script = (
            "import sys; sys.path.insert(0, r'%s'); import legacy_v7; "
            "b = [m for m in sys.modules if m == 'budgie' or m.startswith('budgie.')]; "
            "assert not b, b; print('ok')" % (ROOT / "tools"))
        done = subprocess.run([sys.executable, "-I", "-c", script], capture_output=True, text=True, cwd=self.dir)
        self.assertEqual(("ok", 0), (done.stdout.strip(), done.returncode), done.stderr)

    def test_it_reads_a_whole_file_into_plain_dicts(self):
        b, ids = rich()
        path = self.old(b, filters=FILTERS, meta=META)
        data = legacy_v7.open_legacy(path)
        self.assertEqual([], data.problems)
        self.assertEqual({t: len(rows) for t, rows in b.rows.items()}, {t: len(r) for t, r in data.rows.items()})
        self.assertEqual(FILTERS, data.saved_filters)
        self.assertEqual('{"accounts": []}', data.last_filter)
        self.assertEqual({"dashboard_layout": '{"shown": ["x"]}', "density": "compact"}, data.view_settings)
        self.assertEqual(["unknown_key"], data.ignored_meta)
        amounts = {str(r["amount"]) for r in data.rows["transactions"]}
        self.assertIn("1234567890.123456", amounts)

    def test_refusals_say_what_to_do(self):
        cases = {
            "not a database": (lambda p: p.write_bytes(b"hello"), "not a SQLite database"),
            "new format": (lambda p: make_old_file(p, application_id=0x42444732), "already a project of the new format"),
            "another app": (lambda p: make_old_file(p, application_id=1234), "not a Budgie project"),
            "older": (lambda p: make_old_file(p, version=6), "Open it once in the build of Budgie that made it"),
            "newer": (lambda p: make_old_file(p, version=9), "newer than the old format"),
            "missing column": (lambda p: self._without_column(p), "does not have the columns"),
        }
        for name, (make, message) in cases.items():
            with self.subTest(name):
                path = self.dir / f"{name.replace(' ', '_')}.budgie"
                make(path)
                before = digest_of(self.dir)
                code, out, err = self.run_tool(path, "--check")
                self.assertEqual(2, code)
                self.assertIn(message, err)
                self.assertEqual("", out)
                self.assertNotIn("Traceback", err)
                self.assertEqual(before, digest_of(self.dir))

    def _without_column(self, path: Path) -> None:
        make_old_file(path)
        with closing(sqlite3.connect(path)) as connection:
            connection.execute("ALTER TABLE goals DROP COLUMN per")
            connection.commit()

    def test_a_missing_file_is_refused(self):
        code, out, err = self.run_tool(self.dir / "nope.budgie", "--check")
        self.assertEqual(2, code)
        self.assertIn("does not exist", err)

    def test_a_journal_beside_the_file_is_refused_and_left_alone(self):
        for suffix in ("-journal", "-wal", "-shm"):
            with self.subTest(suffix):
                path = make_old_file(self.dir / f"j{suffix[1:]}.budgie")
                beside = path.with_name(path.name + suffix)
                beside.write_bytes(b"\x00" * 64)
                before = digest_of(self.dir)
                code, out, err = self.run_tool(path, "--check")
                self.assertEqual(2, code)
                self.assertIn(suffix, err)
                self.assertEqual(before, digest_of(self.dir))

    def test_a_damaged_file_is_refused_with_nothing_changed(self):
        b, _ = basic()
        path = self.old(b)
        raw = bytearray(path.read_bytes())
        for page in range(1, len(raw) // 4096):                       # a wrong page type on every page but the first
            raw[page * 4096] = 0xFF
        path.write_bytes(bytes(raw))
        before = digest_of(self.dir)
        code, out, err = self.run_tool(path, "--check")
        self.assertEqual(2, code)
        self.assertEqual("", out)
        self.assertNotIn("Traceback", err)
        self.assertEqual(before, digest_of(self.dir))

    def test_damage_that_only_sqlites_own_check_sees_is_refused(self):
        """An index page is wrecked; every row can still be read from its table, so only ``quick_check`` can tell."""
        b, _ = rich()
        path = self.old(b)
        with closing(sqlite3.connect(path)) as connection:
            page = connection.execute("SELECT rootpage FROM sqlite_master WHERE name = 'sqlite_autoindex_persons_1'").fetchone()[0]
            size = connection.execute("PRAGMA page_size").fetchone()[0]
        raw = bytearray(path.read_bytes())
        raw[(page - 1) * size] = 0x00                                              # not a b-tree page type
        path.write_bytes(bytes(raw))
        with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as connection:
            self.assertEqual(2, len(connection.execute("SELECT * FROM persons").fetchall()))     # the rows are fine
        code, out, err = self.run_tool(path, "--check")
        self.assertEqual(2, code)
        self.assertIn("damaged", err)

    def test_a_path_with_query_characters_opens(self):
        b, _ = basic()
        path = self.old(b, name="what? #1 100%.budgie")
        code, out, err = self.run_tool(path, "--check")
        self.assertEqual((0, ""), (code, err), out)

    def test_reading_never_changes_the_source_or_its_folder(self):
        b, _ = rich()
        path = self.old(b, filters=FILTERS, meta=META)
        before = digest_of(self.dir)
        stat = path.stat()
        legacy_v7.open_legacy(path)
        self.run_tool(path, "--check")
        self.assertEqual(before, digest_of(self.dir))
        self.assertEqual(stat.st_mtime_ns, path.stat().st_mtime_ns)
        self.assertEqual(sorted(before), sorted(p.name for p in self.dir.iterdir()))

    def test_the_connection_cannot_write(self):
        b, _ = basic()
        path = self.old(b)
        with closing(sqlite3.connect(legacy_v7._readonly_uri(path), uri=True)) as connection:
            with self.assertRaises(sqlite3.OperationalError):
                connection.execute("CREATE TABLE intruder (a)")
            with self.assertRaises(sqlite3.OperationalError):
                connection.execute("UPDATE persons SET name = 'x'")

    def test_a_read_only_source_can_be_checked(self):
        b, _ = basic()
        path = self.old(b)
        path.chmod(0o444)
        self.addCleanup(path.chmod, 0o644)
        code, out, err = self.run_tool(path, "--check")
        self.assertEqual((0, ""), (code, err), out)


class TestUndecodableRows(Case):
    """A row that cannot be read is a problem, listed with the others, never a crash."""

    def break_one(self, table: str, index: int, column: int, value: object) -> Path:
        b, _ = basic()
        row = list(b.rows[table][index])
        row[column] = value
        b.rows[table][index] = tuple(row)
        self.count = getattr(self, "count", 0) + 1
        return self.old(b, name=f"{table}-{column}-{self.count}.budgie")

    def test_each_kind_of_bad_value_is_one_problem(self):
        cases = [
            ("persons", 0, 0, "not-an-id"), ("persons", 0, 1, b"bytes"),
            ("accounts", 0, 2, "piggy bank"), ("accounts", 0, 6, 2), ("accounts", 0, 6, 1.5), ("accounts", 0, 8, 7), ("accounts", 0, 7, "zz"),
            ("categories", 4, 2, 9), ("categories", 4, 2, 2.5), ("categories", 4, 3, "zz"),
            ("rules", 0, 2, "not json"), ("rules", 0, 2, '{"kind": "mystery"}'),
            ("rules", 0, 2, '{"kind": "regex", "pattern": 1, "field": "any"}'),
            ("rules", 0, 2, '{"kind": "regex", "pattern": "a", "field": "everywhere"}'),
            ("rules", 0, 2, '{"kind": "keyword", "keyword": "a", "threshold": "high"}'),
            ("rules", 0, 6, '{"kind": "amount"}'), ("rules", 0, 6, '[{"kind": "amount", "minimum": "x", "maximum": null, '
                                                                    '"direction": "any"}]'),
            ("rules", 0, 6, '[{"kind": "date", "weekdays": "mon", "days_of_month": [], "start": null, "end": null}]'),
            ("rules", 0, 3, "high"), ("rules", 0, 5, 3), ("rules", 0, 4, "first"),
            ("transactions", 0, 2, "2026-03-02T00:00:00"), ("transactions", 0, 2, "yesterday"),
            ("transactions", 0, 3, "twelve"), ("transactions", 0, 3, "NaN"), ("transactions", 0, 3, "Infinity"),
            ("transactions", 0, 4, b"blob"),
            ("categorizations", 0, 2, "guessed"), ("categorizations", 0, 3, "high"),
            ("groups", 0, 1, b"blob"), ("memberships", 0, 0, new_id()), ("memberships", 0, 3, "automatic"),
            ("goals", 0, 1, "lots"), ("goals", 0, 4, "daily"),
        ]
        for table, index, column, value in cases:
            with self.subTest(table=table, column=column, value=value):
                path = self.break_one(table, index, column, value)
                data = legacy_v7.open_legacy(path)
                self.assertEqual([table], [p.table for p in data.problems], data.problems)
                code, out, err = self.run_tool(path, "--check")
                self.assertEqual((1, ""), (code, err))
                self.assertIn("PROBLEMS: ", out)
                self.assertIn("cannot be read", out)
                self.assertEqual(len(basic()[0].rows[table]) - 1, len(data.rows[table]))

    def test_two_rows_with_one_id_are_a_problem(self):
        b, ids = basic()
        b.rows["persons"].append((ids["alex"].upper(), "Twin", "#000000"))     # the same id, written in capitals
        path = self.old(b)
        data = legacy_v7.open_legacy(path)
        self.assertEqual(["another row has the same id"], [p.message for p in data.problems])

    def test_rows_that_the_bad_row_owns_are_not_reported_twice(self):
        b, ids = basic()
        row = list(b.rows["categories"][4])
        row[2] = 9                                                       # Coffee becomes unreadable
        b.rows["categories"][4] = tuple(row)
        codes = self.codes_of(self.old(b))
        self.assertEqual(["undecodable"], codes)                       # the rule and the categorization are not "dangling"


# ---- a clean conversion -----------------------------------------------------------------------------------------------

class TestConversion(Case):
    """A file with nothing to say converts, and the new file holds the same ledger."""

    def test_the_samples_convert_with_a_clean_report(self):
        state = samples_state()
        path = make_old_file(self.dir / "samples.budgie", rows_from_state(state), filters=FILTERS, meta=META)
        code, out, err = self.run_tool(path, "--check")
        self.assertEqual((0, ""), (code, err), out)
        self.assertIn("RESULT: no problems", out)
        self.assertNotIn("PROBLEMS", out)
        self.assertIn("REPAIRS: 0", out)
        target, out = self.convert_ok(path)
        self.assertIn("RESULT: converted", out)
        _, loaded = ProjectFile.open(target)
        for store in ("persons", "accounts", "transactions", "categories", "rules", "groups", "memberships",
                      "category_goals", "group_goals"):
            self.assertEqual(len(getattr(state, store)), len(getattr(loaded, store)), store)
        self.assertEqual(len(state.categorizations), len(loaded.categorizations))
        self.assertEqual({t.id: t.amount for t in state.transactions.values()},
                         {t.id: t.amount for t in loaded.transactions.values()})
        self.assertEqual({t: (z.target_id, z.source, z.confidence, z.matched_pattern, z.matched_rule_id)
                          for t, z in state.categorizations.items()},
                         {t: (z.target_id, z.source, z.confidence, z.matched_pattern, z.matched_rule_id)
                          for t, z in loaded.categorizations.items()})

    def test_a_rich_ledger_converts_with_every_field_and_the_ui_data(self):
        b, ids = rich()
        path = self.old(b, filters=FILTERS, meta=META)
        target, out = self.convert_ok(path)
        self.assertIn("REPAIRS: 0", out)
        self.assertIn("2 settings", out)
        project, state = ProjectFile.open(target)
        self.assertEqual(["Zebra", "Apple", "Mid"], list(project.saved_filters()))
        self.assertEqual(dict(FILTERS), project.saved_filters())
        self.assertEqual('{"accounts": []}', project.last_filter())
        self.assertEqual({"dashboard_layout": '{"shown": ["x"]}', "density": "compact"}, project.view_settings())
        by_desc = {t.description: t for t in state.transactions.values()}
        self.assertEqual("-10.50", str(by_desc["COFFEE SHOP"].amount))
        self.assertEqual("1234567890.123456", str(by_desc["".strip()].amount))
        self.assertEqual("BANK-1", by_desc["COFFEE SHOP"].external_id)
        self.assertEqual("T-1", by_desc["COFFEE SHOP"].transfer_id)
        self.assertEqual(14, by_desc["ZERO"].date.hour)                  # 09:00 at -05:00 is 14:00 UTC, the same moment
        goals = sorted((g.amount, g.per.value if g.per else None) for g in (*state.category_goals.values(), *state.group_goals.values()))
        self.assertIn((Decimal("5000"), None), goals)
        self.assertIn((Decimal("1200.50"), "monthly"), goals)
        self.assertEqual(7, len(state.rules))
        self.assertEqual(3, len(state.accounts))

    def test_the_source_is_byte_identical_after_a_conversion(self):
        b, _ = rich()
        path = self.old(b, filters=FILTERS, meta=META)
        before = path.read_bytes()
        stat = path.stat()
        self.convert_ok(path)
        self.assertEqual(before, path.read_bytes())
        self.assertEqual(stat.st_mtime_ns, path.stat().st_mtime_ns)
        self.assertEqual({"old.budgie", "new.budgie"}, {p.name for p in self.dir.iterdir()})

    def test_the_default_target_is_next_to_the_source(self):
        b, _ = basic()
        path = self.old(b, name="home.budgie")
        code, out, err = self.run_tool(path)
        self.assertEqual((0, ""), (code, err), out)
        self.assertEqual({"home.budgie", "home.converted.budgie"}, {p.name for p in self.dir.iterdir()})
        self.assertIn("home.converted.budgie", out)

    def test_an_empty_old_project_gets_the_four_kinds(self):
        path = make_old_file(self.dir / "empty.budgie")
        target, out = self.convert_ok(path)
        self.assertIn("REPAIRS: 4", out)
        _, state = ProjectFile.open(target)
        self.assertEqual(["Expense", "Income", "Savings", "Transfer"], sorted(c.name for c in state.categories.values()))

    def test_a_file_of_version_8_with_no_label_converts_like_one_of_version_7(self):
        b, _ = basic()
        seven, _ = self.convert_ok(self.old(b, "seven.budgie"), "seven_new.budgie")
        eight, _ = self.convert_ok(self.old(b, "eight.budgie", version=8), "eight_new.budgie")
        self.assertEqual(tool.rows_of_state(ProjectFile.open(seven)[1]), tool.rows_of_state(ProjectFile.open(eight)[1]))

    def test_a_label_that_is_set_stops_the_conversion_and_names_the_category(self):
        b, _ = basic()
        food = b.category("Labelled", next(r[0] for r in b.rows["categories"] if r[1] == "Expense"))
        path = self.old(b, version=8, labels={food: "essential"})
        (problem,) = legacy_v7.open_legacy(path).problems
        self.assertEqual((food, "Labelled"), (problem.key, problem.label))
        self.assertIn("the label 'essential'", problem.message)
        code, out, _ = self.run_tool(path)
        self.assertEqual(1, code)
        self.assertIn("Nothing was written", out)

    def test_a_file_that_says_8_without_the_column_is_refused(self):
        path = make_old_file(self.dir / "old.budgie")
        with closing(sqlite3.connect(path)) as connection:
            connection.execute("PRAGMA user_version = 8")
        with self.assertRaises(legacy_v7.Refusal):
            legacy_v7.open_legacy(path)

    def test_a_second_conversion_makes_the_same_roots(self):
        path = make_old_file(self.dir / "empty.budgie")
        first, _ = self.convert_ok(path, "one.budgie")
        second, _ = self.convert_ok(path, "two.budgie")
        ids = [sorted(str(c.id) for c in ProjectFile.open(f)[1].categories.values()) for f in (first, second)]
        self.assertEqual(ids[0], ids[1])

    def test_the_new_file_opens_like_any_project_and_is_not_marked_old(self):
        b, _ = basic()
        target, _ = self.convert_ok(self.old(b))
        with closing(sqlite3.connect(f"file:{target}?mode=ro", uri=True)) as connection:
            self.assertEqual(0x42444732, connection.execute("PRAGMA application_id").fetchone()[0])
        code, out, err = self.run_tool(target, "--check")
        self.assertEqual(2, code)
        self.assertIn("already a project of the new format", err)


# ---- problems ---------------------------------------------------------------------------------------------------------

class TestProblems(Case):
    """Everything that needs a person is listed, by what the person sees, and nothing is written."""

    def assert_stops(self, path: Path, code_name: str, *words: str) -> str:
        """The check finds this problem; a conversion writes nothing; the report holds the words."""
        self.assertIn(code_name, self.codes_of(path))
        before = digest_of(self.dir)
        code, out, err = self.run_tool(path, self.dir / "new.budgie")
        self.assertEqual((1, ""), (code, err), out)
        self.assertEqual(before, digest_of(self.dir))              # nothing written, source unchanged
        self.assertIn("Nothing was written", out)
        self.assertNotIn("PROOF", out)
        for word in words:
            self.assertIn(word, out)
        return out

    def test_a_root_that_is_not_a_kind(self):
        b, ids = basic()
        misc = b.category("Misc")
        b.category("Odds", misc)
        out = self.assert_stops(self.old(b), "root_name", 'category "Misc"', misc, "rename", "Income, Savings, Expense")
        self.assertEqual(1, out.count("Problem: it is a top-level"))

    def test_kind_names_ignore_case_and_spaces(self):
        b, ids = basic()
        b.category("  EXPENSE ")
        b.category("transfer")
        self.assertNotIn("root_name", self.codes_of(self.old(b)))

    def test_two_roots_of_one_kind_that_both_carry_a_goal(self):
        b, ids = basic()
        twin = b.category("expense")
        b.goal("100", twin)                                                  # the other Expense has its Food goal only
        b.goal("900", ids["Expense"])
        out = self.assert_stops(self.old(b), "goals_roots", "level-One categories called Expense", twin)
        self.assertNotIn("goals_category", self.codes_of(self.dir / "old.budgie"))

    def test_a_goal_on_a_root_and_a_goal_below_it_is_no_conflict(self):
        b, ids = basic()
        b.goal("900", ids["Expense"])
        self.assertEqual([], self.codes_of(self.old(b)))

    def test_two_goals_for_one_category(self):
        b, ids = basic()
        b.goal("400", ids["food"], per="weekly")
        out = self.assert_stops(self.old(b), "goals_category", 'category "Expense > Food"', "Goal section", "shortest unit",
                                "300", "400", "deletes the other goals")
        self.assertNotIn("remove its goal", out)       # the old advice: the section shows one goal, so it cannot be followed

    def test_two_goals_for_one_group_and_unit(self):
        b, ids = basic()
        b.goal("10", None, ids["group"], "monthly")
        b.goal("20", None, ids["group"], "monthly")
        out = self.assert_stops(self.old(b), "goals_group", 'group "Condo"', "monthly", "No page of the app",
                                "delete the group", "ask the developer")
        self.assertNotIn("open Groups, select the group and remove the extra goals", out)   # no page does that

    def test_two_totals_for_one_group_are_two_goals_for_one_unit(self):
        b, ids = basic()
        b.goal("10", None, ids["group"], None)
        b.goal("20", None, ids["group"], None)
        self.assert_stops(self.old(b), "goals_group", "a total")

    def test_one_goal_for_each_unit_of_a_group_is_fine(self):
        b, ids = basic()
        b.goal("10", None, ids["group"], "monthly")
        b.goal("20", None, ids["group"], "yearly")
        b.goal("30", None, ids["group"], None)
        self.assertEqual([], self.codes_of(self.old(b)))

    def test_every_dangling_reference_where_the_old_model_refused_it(self):
        gone = new_id()
        cases = {
            "owner": lambda b, i: b.rows["accounts"].__setitem__(0, (*b.rows["accounts"][0][:7], gone, None)),
            "account": lambda b, i: b.transaction(gone),
            "parent": lambda b, i: b.category("Lost", gone, 2),
            "categorization transaction": lambda b, i: b.categorize(gone, i["food"]),
            "categorization target": lambda b, i: b.categorize(b.transaction(i["acct"]), gone),
            "categorization rule": lambda b, i: b.categorize(b.transaction(i["acct"]), i["food"], rule=gone),
            "membership group": lambda b, i: b.member(gone, i["t1"]),
            "membership transaction": lambda b, i: b.member(i["group"], gone),
            "goal category": lambda b, i: b.goal("5", gone),
            "goal group": lambda b, i: b.goal("5", None, gone),
        }
        for name, break_it in cases.items():
            with self.subTest(name):
                b, ids = basic()
                break_it(b, ids)
                path = self.old(b, name=f"d-{name.replace(' ', '_')}.budgie")
                problems = self.problems_of(path)
                self.assertEqual(["dangling"], [p.code for p in problems], problems)
                self.assertIn(gone, problems[0].why)
                self.assertIn("backup", problems[0].todo)

    def test_a_category_whose_level_does_not_follow_its_parent(self):
        b, ids = basic()
        b.category("Deep", ids["coffee"], 2)                           # a child of a level-3 category, said level 2
        b.category("Transfer", None, 2)
        problems = self.problems_of(self.old(b))
        self.assertEqual(["level", "level"], sorted(p.code for p in problems))
        self.assertTrue(any("should be 4" in p.why for p in problems))

    def test_one_id_used_by_two_kinds_of_record(self):
        b, ids = basic()
        b.group("Shared id", id=ids["alex"])
        self.assertEqual(["id_clash"], self.codes_of(self.old(b)))

    def test_records_the_new_model_refuses_on_their_own(self):
        cases = {
            "goal of zero": lambda b, i: b.goal("0", i["coffee"]),
            "goal of a negative amount": lambda b, i: b.goal("-5", i["coffee"]),
            "goal on nothing": lambda b, i: b.goal("5", None, None),
            "goal on both": lambda b, i: b.goal("5", i["coffee"], i["group"]),
            "category goal without a unit": lambda b, i: b.goal("5", i["coffee"], None, None),
            "rule above 100": lambda b, i: b.rule(i["coffee"], confidence=150),
            "limit upside down": lambda b, i: b.rule(i["coffee"], constraints=[
                {"kind": "amount", "minimum": "10", "maximum": "5", "direction": "any"}]),
            "limit that lets everything through": lambda b, i: b.rule(i["coffee"], constraints=[
                {"kind": "amount", "minimum": "0", "maximum": None, "direction": "any"}]),
            "weekday out of range": lambda b, i: b.rule(i["coffee"], constraints=[
                {"kind": "date", "weekdays": [9], "days_of_month": [], "start": None, "end": None}]),
        }
        for name, break_it in cases.items():
            with self.subTest(name):
                b, ids = basic()
                break_it(b, ids)
                path = self.old(b, name=f"r-{name.replace(' ', '_')}.budgie")
                problems = self.problems_of(path)
                self.assertTrue(any(p.code == "refused" for p in problems), (name, problems))

    def test_several_problems_come_in_one_report(self):
        b, ids = basic()
        misc = b.category("Misc")
        b.goal("400", ids["food"], per="weekly")
        b.transaction(new_id(), description="LOST")
        broken = list(b.rows["groups"][0])
        broken[1] = b"blob"
        b.rows["groups"][0] = tuple(broken)
        path = self.old(b)
        before = digest_of(self.dir)
        code, out, err = self.run_tool(path, self.dir / "new.budgie")
        self.assertEqual((1, ""), (code, err))
        self.assertEqual(before, digest_of(self.dir))
        for needle in ("Misc", "goals", "LOST", "group", "PROBLEMS: 4"):
            self.assertIn(needle, out)
        self.assertEqual(4, len(self.problems_of(path)))

    def test_problems_and_repairs_are_reported_together(self):
        b, ids = basic()
        b.category("Misc")
        b.rule(NIL)
        code, out, err = self.run_tool(self.old(b), "--check")
        self.assertEqual(1, code)
        self.assertIn("PROBLEMS: 1", out)
        self.assertIn("REPAIRS: 1", out)
        self.assertIn("(detached)", out)

    def test_a_problem_names_things_the_way_the_app_does(self):
        b = OldBuilder()
        alex = b.person("Alex Morin")
        sam = b.person("Sam Roy")
        mine = b.account("Chequing", alex)
        theirs = b.account("Chequing", sam)
        shared = b.account("Cash", None)
        expense = b.category("Expense")
        food = b.category("Food", expense)
        b.transaction(mine, "2026-03-02T00:00:00+00:00", "-45.10", "COFFEE SHOP")
        orphan = b.transaction(theirs, "2026-04-05T00:00:00+00:00", "-9.99", "BAGEL")
        b.member(new_id(), orphan)
        b.categorize(b.transaction(shared, "2026-05-06T00:00:00+00:00", "7.00", "REFUND"), new_id())
        path = self.old(b)
        data, analysis, _ = tool.examine(path)
        out = tool.render_report(path, data, analysis, target=None, check_only=True)
        self.assertIn('transaction 2026-04-05, -9.99, "BAGEL" in account "Chequing" (Sam Roy)', out)
        self.assertIn('transaction 2026-05-06, 7.00, "REFUND" in account "Cash" (shared)', out)
        self.assertIn(orphan, out)

    def test_two_accounts_of_one_owner_with_one_name_in_any_spelling(self):
        for first, second in (("Chequing", "Chequing"), ("Chequing", "CHEQUING"), ("Chequing", "  chequing "),
                              ("Straße", "STRASSE")):
            with self.subTest(first=first, second=second):
                b, ids = basic()
                b.account(first, ids["alex"])
                dup = b.account(second, ids["alex"])
                path = self.old(b, name=f"{abs(hash((first, second)))}.budgie")
                out = self.assert_stops(path, "account_name", "accounts of", '"Alex Morin"', "Accounts & Persons",
                                        "run this tool again", dup)
                self.assertEqual(1, out.count("Problem: they have one name"))
                self.assertIn(f'"{second}"', out)

    def test_three_accounts_of_one_name_are_one_problem(self):
        b, ids = basic()
        b.account("chequing", ids["alex"])
        b.account("CHEQUING", ids["alex"])
        problems = [p for p in self.problems_of(self.old(b)) if p.code == "account_name"]
        self.assertEqual(1, len(problems))
        self.assertIn("3 accounts of", problems[0].what)

    def test_two_shared_accounts_with_one_name_are_a_problem(self):
        b, ids = basic()
        b.account("Cash")
        b.account(" cash ")
        out = self.assert_stops(self.old(b), "account_name", "2 shared accounts", "rename all but one of these accounts,")
        self.assertNotIn("of no owner", out)

    def test_two_persons_or_two_groups_with_one_name_are_a_problem_each(self):
        b, ids = basic()
        for name in ("Sam Roy", " SAM roy "):
            b.person(name)
        for name in ("Wedding", "wedding", "Wedding "):
            b.group(name)
        path = self.old(b)
        self.assertEqual(["group_name", "person_name"], self.codes_of(path))
        self.assert_stops(path, "person_name", "2 persons", "Accounts & Persons", '" SAM roy "')
        self.assert_stops(path, "group_name", "3 groups", "open Groups and rename all but one of them")

    def test_one_account_name_for_two_owners_or_for_an_owner_and_none_is_fine(self):
        b, ids = basic()
        sam = b.person("Sam Roy")
        b.account("Chequing", sam)
        b.account("Chequing")
        b.account("chequing", None, type="cash")                       # a third group: the shared ones, a duplicate of the line above
        codes = self.codes_of(self.old(b))
        self.assertEqual(["account_name"], codes)                      # only the two shared ones

    def test_a_name_that_differs_by_more_than_case_and_outer_spaces_is_another_name(self):
        b, ids = basic()
        b.account("Cheq uing", ids["alex"])
        b.account("Chequing 2", ids["alex"])
        self.assertEqual([], self.codes_of(self.old(b)))

    def test_two_categories_below_one_category_with_one_name(self):
        for first, second in (("Rent", "Rent"), ("Rent", "RENT"), ("Rent", " rent  "), ("Straße", "strasse")):
            with self.subTest(first=first, second=second):
                b, ids = basic()
                b.category(first, ids["Expense"])
                dup = b.category(second, ids["Expense"])
                path = self.old(b, name=f"{abs(hash((first, second)))}.budgie")
                out = self.assert_stops(path, "category_name", 'categories under "Expense"', "Categories", "rename all but one", dup)
                self.assertEqual(1, out.count("Problem: they have one name"))

    def test_subcategories_of_one_name_below_a_category_are_named_by_its_path(self):
        b, ids = basic()
        b.category("Tea", ids["food"])
        b.category("tea", ids["food"])
        problems = [p for p in self.problems_of(self.old(b)) if p.code == "category_name"]
        self.assertEqual(['2 categories under "Expense > Food"'], [p.what for p in problems])

    def test_one_category_name_below_two_parents_is_fine(self):
        b, ids = basic()
        fun = b.category("Fun", ids["Expense"])
        b.category("Coffee", fun)                                      # Food has a Coffee too
        b.category("food", ids["Income"])
        self.assertEqual([], self.codes_of(self.old(b)))

    def test_a_clash_below_a_root_that_is_not_written_as_a_kind_is_found_before_the_merge(self):
        b, ids = basic()
        twin = b.category(" expense ")
        b.category("Gas", twin)
        b.category("GAS", twin)                                        # both are below the root that is merged away
        self.assert_stops(self.old(b), "category_name", 'categories under " expense "', '"GAS" and "Gas"')

    def test_a_clash_that_only_the_merge_makes_is_not_a_problem(self):
        b, ids = merge_ledger()
        self.assertEqual([], self.codes_of(self.old(b)))

    def test_a_clash_the_file_has_stays_a_problem_though_the_merge_would_give_a_suffix(self):
        b, ids = merge_ledger()
        b.category("Rent", ids["twin"])
        b.category("rent", ids["twin"])
        self.assertEqual(["category_name"], self.codes_of(self.old(b)))

    def test_a_clash_below_the_kept_root_is_a_problem_next_to_the_roots_that_merge(self):
        b, ids = merge_ledger()
        b.category("fun", ids["Expense"])                              # the Fun of the same root
        self.assertEqual(["category_name"], self.codes_of(self.old(b)))

    def test_name_problems_come_with_the_other_problems_in_one_report(self):
        b, ids = basic()
        b.category("Misc")
        b.account("chequing", ids["alex"])
        b.category("food", ids["Expense"])
        code, out, err = self.run_tool(self.old(b), "--check")
        self.assertEqual(1, code)
        self.assertIn("PROBLEMS: 3", out)
        self.assertEqual(["account_name", "category_name", "root_name"], self.codes_of(self.dir / "old.budgie"))

    def test_the_model_s_own_refusal_stays_as_the_last_line_of_defence(self):
        # A clash that no check names would still stop the conversion: every record goes through the kernel.
        b, ids = basic()
        b.category("food", ids["Expense"])
        data, analysis, _ = tool.examine(self.old(b))
        analysis.problems.clear()
        records, _ = tool.build_records(analysis.rows, tool.Namer(data.rows))
        graph, problems = tool.load_graph(records, tool.Namer(data.rows))
        self.assertIsNone(graph)
        self.assertEqual(["model"], [p.code for p in problems])      # a clash of two records is one violation

    def test_a_goal_is_named_by_its_category_path(self):
        b, ids = basic()
        b.goal("400", ids["coffee"], per="weekly")
        b.goal("500", ids["coffee"], per="monthly")
        problems = self.problems_of(self.old(b))
        self.assertEqual('category "Expense > Food > Coffee"', problems[0].what)


# ---- repairs ----------------------------------------------------------------------------------------------------------

class TestRepairs(Case):
    """What has one safe answer is repaired, listed, and loses nothing."""

    def test_a_rule_with_no_category_is_detached(self):
        b, ids = basic()
        stray = b.rule(new_id(), {"kind": "regex", "pattern": "STRAY", "field": "any"}, confidence=70.0, priority=4,
                       constraints=[{"kind": "amount", "minimum": "1", "maximum": None, "direction": "any"}])
        nil = b.rule(NIL)
        target, out = self.convert_ok(self.old(b))
        self.assertIn("REPAIRS: 2", out)
        self.assertEqual(2, out.count("(detached)"))
        _, state = ProjectFile.open(target)
        by_id = {str(r.id): r for r in state.rules.values()}
        self.assertIsNone(by_id[stray].category_id)
        self.assertIsNone(by_id[nil].category_id)
        self.assertEqual((70.0, 4, 1), (by_id[stray].confidence, by_id[stray].priority, len(by_id[stray].constraints)))
        self.assertIsNotNone(by_id[ids["rule"]].category_id)

    def test_missing_kind_roots_are_made(self):
        b = OldBuilder()
        b.category("Income")
        target, out = self.convert_ok(self.old(b))
        self.assertIn("REPAIRS: 3", out)
        _, state = ProjectFile.open(target)
        self.assertEqual(["Expense", "Income", "Savings", "Transfer"], sorted(c.name for c in state.categories.values()))
        self.assertTrue(all(state.level_of(c.id) == 1 and c.parent_id is None for c in state.categories.values()))

    def test_a_root_name_is_stored_in_its_canonical_form(self):
        b, ids = basic()
        for index, name in enumerate(["INCOME", " savings ", "expense", "Transfer\t"]):
            row = list(b.rows["categories"][index])
            row[1] = name
            b.rows["categories"][index] = tuple(row)
        target, out = self.convert_ok(self.old(b))
        self.assertIn("REPAIRS: 4", out)
        _, state = ProjectFile.open(target)
        roots = {c.name: str(c.id) for c in state.categories.values() if c.parent_id is None}
        self.assertEqual({"Income", "Savings", "Expense", "Transfer"}, set(roots))
        self.assertEqual(ids["Expense"], roots["Expense"])                       # same id, new spelling

    def merge_case(self):
        return merge_ledger()

    def test_duplicate_roots_become_one_without_losing_anything(self):
        b, ids = self.merge_case()
        path = self.old(b, filters=[("mine", f'{{"cats": ["{ids["twin"]}"]}}')], meta={"last_filter": ids["third"]})
        target, out = self.convert_ok(path)
        self.assertIn("The one with the most categories under it", out)
        self.assertIn(ids["Expense"], out.split("The one with the most")[1].split("stays")[0])
        self.assertIn("this holds its id", out)
        _, state = ProjectFile.open(target)
        by_id = {str(c.id): c for c in state.categories.values()}
        roots = [c for c in state.categories.values() if c.parent_id is None]
        self.assertEqual(sorted(["Income", "Savings", "Expense", "Transfer"]), sorted(c.name for c in roots))
        self.assertNotIn(ids["twin"], by_id)
        self.assertNotIn(ids["third"], by_id)
        keep = ids["Expense"]
        self.assertEqual(keep, str(by_id[ids["twin_gas"]].parent_id))
        self.assertEqual(keep, str(by_id[ids["twin_food"]].parent_id))
        self.assertEqual("food (2)", by_id[ids["twin_food"]].name)                # clashes with Food (case ignored)
        self.assertEqual("FOOD (3)", by_id[ids["third_food"]].name)               # (2) is taken: the next free number
        self.assertEqual("Gas", by_id[ids["twin_gas"]].name)
        self.assertEqual(ids["twin_gas"], str(by_id[ids["twin_gas2"]].parent_id))  # a grandchild keeps its parent
        self.assertEqual(3, state.level_of(by_id[ids["twin_gas2"]].id))
        self.assertEqual(str(state.categorizations[UUID(ids["t3"])].target_id), keep)
        self.assertEqual(ids["twin_gas"], str(state.categorizations[UUID(ids["t2"])].target_id))
        rule = next(r for r in state.rules.values() if str(r.id) == ids["twin_rule"])
        self.assertEqual(keep, str(rule.category_id))
        self.assertEqual(len(b.rows["transactions"]), len(state.transactions))
        project = ProjectFile.open(target)[0]
        self.assertEqual({"mine": f'{{"cats": ["{ids["twin"]}"]}}'}, project.saved_filters())   # carried unchanged
        self.assertEqual(ids["third"], project.last_filter())

    def test_the_kept_root_is_the_one_with_most_categories_whatever_its_id(self):
        for seed in range(6):
            with self.subTest(seed=seed):
                b = OldBuilder()
                small = b.category("expense", id=new_id())
                big = b.category("Expense", id=new_id())
                for n in range(3):
                    b.category(f"C{n}", big)
                b.category("Only", small)
                path = self.old(b, name=f"m{seed}.budgie")
                kept = {r.code for r in self.repairs_of(path)}
                self.assertIn("roots_merged", kept)
                target, _ = self.convert_ok(path, f"n{seed}.budgie")
                ids = {str(c.id) for c in ProjectFile.open(target)[1].categories.values()}
                self.assertIn(big, ids)
                self.assertNotIn(small, ids)

    def test_a_tie_goes_to_the_smallest_id_as_text(self):
        b = OldBuilder()
        low = b.category("Expense", id="00000000-0000-4000-8000-000000000001")
        high = b.category("EXPENSE", id="ffffffff-0000-4000-8000-000000000001")
        b.category("A", low)
        b.category("B", high)
        target, _ = self.convert_ok(self.old(b))
        ids = {str(c.id) for c in ProjectFile.open(target)[1].categories.values()}
        self.assertIn(low, ids)
        self.assertNotIn(high, ids)

    def test_the_one_goal_of_a_removed_root_follows_to_the_root_that_stays(self):
        b, ids = self.merge_case()
        goal = b.goal("77", ids["twin"], per="yearly")
        target, out = self.convert_ok(self.old(b))
        _, state = ProjectFile.open(target)
        moved = next(iter(g for g in state.category_goals.values() if g.amount == 77))
        self.assertEqual(ids["Expense"], str(moved.category_id))
        self.assertNotEqual(goal, str(moved.id))                         # the id derives from the category now
        self.assertIn("1 goal now point at it", out)

    def test_a_removed_roots_description_is_said(self):
        b, ids = self.merge_case()
        out = self.convert_ok(self.old(b))[1]
        self.assertIn("the third", out)

    def test_a_merge_does_not_merge_categories(self):
        b, ids = self.merge_case()
        before = len(b.rows["categories"])
        target, _ = self.convert_ok(self.old(b))
        self.assertEqual(before - 2, len(ProjectFile.open(target)[1].categories))     # only the two removed roots

    def test_every_repair_together(self):
        b, ids = self.merge_case()
        b.rule(NIL)
        for index in (0, 1):
            row = list(b.rows["categories"][index])
            row[1] = row[1].lower()
            b.rows["categories"][index] = tuple(row)
        b.rows["categories"] = [r for r in b.rows["categories"] if r[1] != "transfer"]
        b.rows["categories"] = [r for r in b.rows["categories"] if r[0] != ids["Transfer"]]
        target, out = self.convert_ok(self.old(b))
        codes = {r.code for r in self.repairs_of(self.dir / "old.budgie")}
        self.assertEqual({"rule_detached", "root_renamed", "roots_merged", "root_created"}, codes)
        self.assertIn("RESULT: converted", out)


# ---- the proof --------------------------------------------------------------------------------------------------------

class TestProof(Case):
    """The proof catches a loss, a change and a repair that does more than it says."""

    def path(self) -> Path:
        b, _ = rich()
        return self.old(b, filters=FILTERS, meta=META)

    def run_broken(self, path: Path, *, patch_name: str, replacement) -> tuple[int, str, str]:
        before = digest_of(self.dir)
        with mock.patch.object(tool, patch_name, replacement):
            code, out, err = self.run_tool(path, self.dir / "new.budgie")
        self.assertEqual(2, code, out)
        self.assertIn("PROOF FAILED", out)
        self.assertIn("The new file was removed", out)
        self.assertEqual(before, digest_of(self.dir))                              # nothing left behind, source intact
        return code, out, err

    def test_a_builder_that_changes_an_amount_by_normalising_it(self):
        original = tool._build

        def build(table, row):
            if table == "transactions" and str(row["amount"]) == "-10.50":
                row = {**row, "amount": Decimal("-10.5")}                         # equal as numbers, not as written
            return original(table, row)

        out = self.run_broken(self.path(), patch_name="_build", replacement=build)[1]
        self.assertIn("amount is ('decimal', '-10.5')", out)

    def test_a_builder_that_drops_a_record_nobody_points_at(self):
        real = tool.build_records

        def build_records(rows, namer):
            records, problems = real(rows, namer)
            return [r for r in records if type(r).__name__ not in ("CategoryGoalRecord", "GroupGoalRecord")], problems

        out = self.run_broken(self.path(), patch_name="build_records", replacement=build_records)[1]
        self.assertIn("missing from the new file: goal", out)

    def test_a_builder_that_adds_a_record(self):
        real = tool.build_records

        def build_records(rows, namer):
            records, problems = real(rows, namer)
            extra = tool.PersonRecord(UUID(int=7), "Stranger", "#000000")
            return [*records, extra], problems

        out = self.run_broken(self.path(), patch_name="build_records", replacement=build_records)[1]
        self.assertIn("in the new file and not in the source: person", out)

    def test_a_builder_that_changes_a_text(self):
        original = tool._build

        def build(table, row):
            if table == "transactions" and row["description"] == "COFFEE SHOP":
                row = {**row, "description": "COFFEE SHOP "}
            return original(table, row)

        out = self.run_broken(self.path(), patch_name="_build", replacement=build)[1]
        self.assertIn("description is 'COFFEE SHOP '", out)

    def test_a_builder_that_changes_a_rule(self):
        original = tool._build

        def build(table, row):
            if table == "rules" and row["priority"] == -3:
                row = {**row, "priority": 3}
            return original(table, row)

        out = self.run_broken(self.path(), patch_name="_build", replacement=build)[1]
        self.assertIn("priority is 3", out)

    def test_a_builder_that_changes_a_limit(self):
        original = tool._build

        def build(table, row):
            if table == "rules" and row["constraints"]:
                row = {**row, "constraints": [{**row["constraints"][0], "minimum": "1.5"}, *row["constraints"][1:]]}
            return original(table, row)

        out = self.run_broken(self.path(), patch_name="_build", replacement=build)[1]
        self.assertIn("constraints", out)

    def test_filters_written_in_another_order(self):
        real = tool.write_project

        def write(temporary, graph, data):
            from dataclasses import replace
            real(temporary, graph, replace(data, saved_filters=list(reversed(data.saved_filters))))

        self.run_broken(self.path(), patch_name="write_project", replacement=write)

    def test_a_lost_setting(self):
        real = tool.write_project

        def write(temporary, graph, data):
            from dataclasses import replace
            real(temporary, graph, replace(data, view_settings={}))

        out = self.run_broken(self.path(), patch_name="write_project", replacement=write)[1]
        self.assertIn("settings differ", out)

    def test_a_lost_last_filter(self):
        real = tool.write_project

        def write(temporary, graph, data):
            from dataclasses import replace
            real(temporary, graph, replace(data, last_filter=None))

        out = self.run_broken(self.path(), patch_name="write_project", replacement=write)[1]
        self.assertIn("last filter differs", out)

    def corrupt_file(self, sql: str, *parameters: object):
        real = tool.write_project

        def write(temporary, graph, data):
            real(temporary, graph, data)
            with closing(sqlite3.connect(temporary)) as connection:
                connection.execute(sql, parameters)
                connection.commit()

        return write

    def test_a_row_deleted_from_the_written_file(self):
        write = self.corrupt_file("DELETE FROM nodes WHERE type = 'category_goal'")
        out = self.run_broken(self.path(), patch_name="write_project", replacement=write)[1]
        self.assertIn("missing from the new file: goal", out)

    def test_an_amount_altered_in_the_written_file(self):
        write = self.corrupt_file("UPDATE nodes SET fields = replace(fields, '1234567890.123456', '1234567890.12346') "
                                  "WHERE type = 'transaction'")
        out = self.run_broken(self.path(), patch_name="write_project", replacement=write)[1]
        self.assertIn("amount", out)

    def test_a_written_file_that_cannot_be_opened_again(self):
        write = self.corrupt_file("UPDATE nodes SET fields = 'garbage' WHERE type = 'person'")
        out = self.run_broken(self.path(), patch_name="write_project", replacement=write)[1]
        self.assertIn("cannot be opened again", out)

    def test_a_repair_that_does_more_than_it_says(self):
        """The log says a rule was detached; another rule loses its category as well."""
        b, ids = basic()
        b.rule(NIL)
        path = self.old(b)
        real = tool.repair_rules

        def repair(work, namer):
            repairs = real(work, namer)
            other = next(r for r in work.rows["rules"] if r["id"] != repairs[0].changes[0].key and r["category_id"])
            other["category_id"] = None                                             # changed, and not in the log
            return repairs

        out = self.run_broken(path, patch_name="repair_rules", replacement=repair)[1]
        self.assertIn("category_id is None", out)

    def test_a_repair_that_says_more_than_it_does(self):
        b, ids = basic()
        b.rule(NIL)
        path = self.old(b)
        real = tool.repair_rules

        def repair(work, namer):
            repairs = real(work, namer)
            lie = tool.Change("rules", str(ids["rule"]), "priority", 0, 5)           # in the log, never made
            return [tool.Repair("rule_detached", "x", (*repairs[0].changes, lie))]

        out = self.run_broken(path, patch_name="repair_rules", replacement=repair)[1]
        self.assertIn("priority", out)

    def test_a_removed_root_that_the_log_does_not_mention(self):
        b, ids = merge_ledger()
        path = self.old(b)
        real = tool.repair_roots

        def repair(work, namer, data):
            repairs, notes = real(work, namer, data)
            return [tool.Repair(r.code, r.text, tuple(c for c in r.changes if c.field is not None or c.after is not None
                                                      or c.table != "categories")) for r in repairs], notes

        self.run_broken(path, patch_name="repair_roots", replacement=repair)

    def test_the_source_changing_during_the_conversion_fails_it(self):
        b, _ = basic()
        path = self.old(b)
        real = tool.write_project

        def write(temporary, graph, data):
            real(temporary, graph, data)
            with closing(sqlite3.connect(path)) as connection:
                connection.execute("UPDATE persons SET name = 'Someone else'")
                connection.commit()

        before = digest_of(self.dir)
        with mock.patch.object(tool, "write_project", write):
            code, out, err = self.run_tool(path, self.dir / "new.budgie")
        self.assertEqual(2, code)
        self.assertIn("source file changed", out)
        self.assertFalse((self.dir / "new.budgie").exists())
        self.assertFalse((self.dir / "new.budgie.converting").exists())
        self.assertNotEqual(before, digest_of(self.dir))                           # we changed it ourselves, on purpose

    def test_the_sum_of_the_amounts_is_checked_on_its_own(self):
        """With the record comparison made blind, a changed amount still shows in the sum of its account."""
        original = tool._build

        def build(table, row):
            if table == "transactions" and str(row["amount"]) == "-10.50":
                row = {**row, "amount": Decimal("-10.51")}
            return original(table, row)

        path = self.path()
        data = tool.examine(path)[0]
        blind = lambda state: tool.expected_rows(data, tool.analyse(data).changes)[0]  # noqa: E731
        with mock.patch.object(tool, "rows_of_state", blind):
            out = self.run_broken(path, patch_name="_build", replacement=build)[1]
        self.assertIn("sum of the amounts of account", out)

    def test_the_count_of_the_file_is_checked_on_its_own(self):
        write = self.corrupt_file("DELETE FROM nodes WHERE type = 'group_goal'")
        path = self.path()
        data = tool.examine(path)[0]
        blind = lambda state: tool.expected_rows(data, tool.analyse(data).changes)[0]  # noqa: E731
        with mock.patch.object(tool, "rows_of_state", blind):
            out = self.run_broken(path, patch_name="write_project", replacement=write)[1]
        self.assertIn("the file's own count of goals", out)

    def test_an_amount_of_a_goal_altered_in_the_written_file(self):
        write = self.corrupt_file("UPDATE nodes SET fields = json_set(fields, '$.amount', '501') "
                                  "WHERE type = 'category_goal' AND json_extract(fields, '$.per') = 'WEEK'")
        out = self.run_broken(self.path(), patch_name="write_project", replacement=write)[1]
        self.assertIn("goal category ", out)
        self.assertIn("amount is ('decimal', '501') in the new file, expected ('decimal', '500')", out)

    def test_a_unit_of_a_category_goal_altered_in_the_written_file(self):
        write = self.corrupt_file("UPDATE nodes SET fields = json_set(fields, '$.per', 'MONTH') "
                                  "WHERE type = 'category_goal' AND json_extract(fields, '$.per') = 'WEEK'")
        out = self.run_broken(self.path(), patch_name="write_project", replacement=write)[1]
        self.assertIn("per is 'monthly' in the new file, expected 'weekly'", out)

    def test_a_goal_of_a_group_whose_unit_was_altered_is_not_the_goal_its_id_says(self):
        write = self.corrupt_file("UPDATE nodes SET fields = json_set(fields, '$.per', 'QUARTER') "
                                  "WHERE type = 'group_goal' AND json_extract(fields, '$.per') = 'YEAR'")
        out = self.run_broken(self.path(), patch_name="write_project", replacement=write)[1]
        self.assertIn("the new file cannot be opened again", out)

    def test_a_goal_that_a_builder_moves_to_another_unit_is_missing_and_extra(self):
        """A builder that gives a group goal another unit (a consistent record, with the id of its new unit)."""
        original = tool._build_goal

        def build_goal(row):
            if row["group_id"] is not None and row["per"] == "monthly":
                row = {**row, "per": "quarterly"}
            return original(row)

        out = self.run_broken(self.path(), patch_name="_build_goal", replacement=build_goal)[1]
        self.assertIn("missing from the new file: goal group ", out)
        self.assertIn("monthly", out)
        self.assertIn("in the new file and not in the source: goal group ", out)
        self.assertIn("quarterly", out)

    def test_a_goal_that_a_builder_adds_is_found(self):
        real = tool.build_records

        def build_records(rows, namer):
            records, problems = real(rows, namer)
            from budgie.ledger.records.goals import GroupGoalRecord
            group = next(r for r in records if type(r).__name__ == "GroupRecord")
            return [*records, GroupGoalRecord(group.id, Decimal("1"), tool.GoalUnit.WEEK)], problems

        out = self.run_broken(self.path(), patch_name="build_records", replacement=build_records)[1]
        self.assertIn("in the new file and not in the source: goal group ", out)
        self.assertIn("count of goals: 8 in the new file, 7 expected", out)

    def test_a_clean_run_prints_the_proof(self):
        target, out = self.convert_ok(self.path())
        self.assertIn("PROOF: the new file was opened again", out)

    def test_the_derived_level_of_every_category_is_compared_with_the_level_of_the_source(self):
        """The new record holds no level, so the proof reads the derived one: a category that lands at another depth shows."""
        original = tool._build
        b, ids = basic()
        grandparent = ids["Expense"]

        def build(table, row):
            if table == "categories" and row["id"] == UUID(ids["coffee"]):
                row = {**row, "parent_id": UUID(grandparent)}               # a level-3 category comes out at level 2
            return original(table, row)

        out = self.run_broken(self.old(b), patch_name="_build", replacement=build)[1]
        self.assertIn("level is 2 in the new file, expected 3", out)

    def test_a_level_that_contradicts_the_tree_is_reported_as_a_problem_that_says_the_tree_decides(self):
        b, ids = basic()
        b.rows["categories"] = [(*r[:2], 3 if r[0] == ids["food"] else r[2], *r[3:]) for r in b.rows["categories"]]
        problems = [p for p in self.problems_of(self.old(b)) if p.code == "level"]
        self.assertTrue(problems)
        self.assertIn("the new format does not store a level, the tree decides", problems[0].why)


# ---- the command line -------------------------------------------------------------------------------------------------

class TestGoalsOfTheNewModel(Case):
    """The ids of the goals are derived from their targets, so the tool pairs old and new goals by target and makes sure that
    two old goals can never become one."""

    def converted(self):
        b, ids = rich()
        target, out = self.convert_ok(self.old(b, filters=FILTERS, meta=META))
        return b, ids, ProjectFile.open(target)[1], out

    def test_each_old_goal_becomes_the_goal_of_its_target_with_the_id_the_target_derives(self):
        from budgie.ledger.records.goals import CategoryGoalRecord, GoalUnit, GroupGoalRecord
        b, ids, state, out = self.converted()
        old_ids = {row[0] for row in b.rows["goals"]}
        self.assertEqual(4, len(state.category_goals))
        self.assertEqual(3, len(state.group_goals))
        for goal in state.category_goals.values():
            self.assertEqual(CategoryGoalRecord(goal.category_id, goal.amount, goal.per).id, goal.id)
            self.assertNotIn(str(goal.id), old_ids)
        for group_goal in state.group_goals.values():
            self.assertEqual(GroupGoalRecord(group_goal.group_id, group_goal.amount, group_goal.per).id, group_goal.id)
            self.assertNotIn(str(group_goal.id), old_ids)
        by_unit = {(str(g.group_id), g.per): g.amount for g in state.group_goals.values()}
        self.assertEqual({(ids["g1"], GoalUnit.MONTH): Decimal(800), (ids["g1"], GoalUnit.YEAR): Decimal(100),
                          (ids["g2"], None): Decimal(5000)}, by_unit)
        self.assertIn("PROOF: the new file was opened again", out)

    def test_the_proof_counts_every_goal_once_and_says_so(self):
        _, _, _, out = self.converted()
        self.assertNotIn("PROOF FAILED", out)
        self.assertIn("7 goals", out)

    def test_the_proof_pairs_by_target_and_reports_two_goals_that_would_be_one(self):
        rows = {
            "a": {"id": "a", "amount": ("decimal", "1"), "category_id": "00000000-0000-0000-0000-000000000001",
                  "group_id": None, "per": "monthly"},
            "b": {"id": "b", "amount": ("decimal", "2"), "category_id": "00000000-0000-0000-0000-000000000001",
                  "group_id": None, "per": "yearly"},                       # another unit, the same category: one goal
            "c": {"id": "c", "amount": ("decimal", "3"), "category_id": None,
                  "group_id": "00000000-0000-0000-0000-000000000002", "per": None},
            "d": {"id": "d", "amount": ("decimal", "4"), "category_id": None,
                  "group_id": "00000000-0000-0000-0000-000000000002", "per": "monthly"},      # another unit: another goal
            "e": {"id": "e", "amount": ("decimal", "5"), "category_id": None,
                  "group_id": "00000000-0000-0000-0000-000000000002", "per": None},           # a second total: one goal
        }
        paired, clashes = tool.pair_goals(rows)
        self.assertEqual(3, len(paired))
        self.assertEqual(2, len(clashes))
        self.assertIn("a and b", clashes[0])
        self.assertIn("c and e", clashes[1])
        self.assertNotIn("id", next(iter(paired.values())))

    def test_if_the_check_missed_them_the_build_stops_on_the_same_id(self):
        b, ids = basic()
        b.goal("400", ids["food"], per="yearly")
        b.goal("10", None, ids["group"], "monthly")
        b.goal("20", None, ids["group"], "monthly")
        path = self.old(b)
        before = digest_of(self.dir)
        with mock.patch.object(tool, "check_goals", lambda data, namer: []):
            code, out, err = self.run_tool(path, self.dir / "new.budgie")
        self.assertEqual((1, ""), (code, err), out)
        self.assertEqual(2, out.count("would be the same goal"), out)
        self.assertIn("Nothing was written", out)
        self.assertFalse((self.dir / "new.budgie").exists())
        self.assertEqual(before, digest_of(self.dir))

    def test_if_the_build_missed_them_too_the_proof_fails(self):
        b, ids = basic()
        b.goal("400", ids["food"], per="yearly")
        real = tool.build_records

        def build_records(rows, namer):
            records, problems = real(rows, namer)
            seen, kept = set(), []
            for record in records:                                           # a broken build: keeps one of two equal ids
                if type(record).__name__ == "CategoryGoalRecord" and record.id in seen:
                    continue
                seen.add(record.id)
                kept.append(record)
            return kept, [p for p in problems if p.code != "goals_clash"]

        # ``real`` reports the clash; the broken one drops the report and the second goal, as a build that forgot to look would
        with mock.patch.object(tool, "check_goals", lambda data, namer: []), \
                mock.patch.object(tool, "build_records", build_records):
            code, out, err = self.run_tool(self.old(b), self.dir / "new.budgie")
        self.assertEqual(2, code, out)
        self.assertIn("PROOF FAILED", out)
        self.assertIn("two goals of the source are one goal in the new model", out)
        self.assertIn("count of goals", out)
        self.assertFalse((self.dir / "new.budgie").exists())

    def test_the_advice_for_goals_on_a_group_says_what_a_person_can_do(self):
        text = tool._TODO_GROUP_GOALS
        self.assertIn("No page of the app shows or removes the goals of a group", text)
        self.assertIn("delete the group", text)
        self.assertIn("ask the developer", text)
        self.assertNotIn("remove the extra goals until", text)

    def test_the_advice_for_goals_on_a_category_is_what_the_old_goal_section_offers(self):
        text = tool._TODO_CATEGORY_GOALS
        for part in ("Categories", "Goal section", "shortest unit", "change the amount, or pick another unit",
                     "deletes the other goals"):
            self.assertIn(part, text)
        self.assertNotIn("until one is left", text)


class TestCommandLine(Case):
    """Exit codes, targets that are refused, and what the tool does not touch."""

    def test_exit_codes(self):
        b, _ = basic()
        good = self.old(b)
        self.assertEqual(0, self.run_tool(good, "--check")[0])
        self.assertEqual(0, self.run_tool(good, self.dir / "ok.budgie")[0])
        b.category("Misc")
        self.assertEqual(1, self.run_tool(self.old(b, name="bad.budgie"), "--check")[0])
        self.assertEqual(2, self.run_tool(self.dir / "missing.budgie")[0])
        self.assertEqual(2, self.run_tool(good, self.dir / "x", "--check")[0])

    def test_check_writes_nothing(self):
        b, _ = rich()
        path = self.old(b, filters=FILTERS, meta=META)
        before = digest_of(self.dir)
        code, out, err = self.run_tool(path, "--check")
        self.assertEqual(0, code)
        self.assertEqual(before, digest_of(self.dir))
        self.assertEqual(["old.budgie"], sorted(p.name for p in self.dir.iterdir()))

    def test_an_existing_target_is_never_replaced(self):
        b, _ = basic()
        path = self.old(b)
        target = self.dir / "mine.budgie"
        target.write_bytes(b"precious")
        code, out, err = self.run_tool(path, target)
        self.assertEqual(2, code)
        self.assertIn("exists already", err)
        self.assertEqual(b"precious", target.read_bytes())

    def test_a_target_that_is_the_source_by_any_route(self):
        b, _ = basic()
        path = self.old(b)
        link = self.dir / "link.budgie"
        link.symlink_to(path)
        hard = self.dir / "hard.budgie"
        os.link(path, hard)
        (self.dir / "sub").mkdir()
        before = digest_of(self.dir)
        for target in (path, self.dir / "." / "old.budgie", link, hard, self.dir / "sub" / ".." / "old.budgie"):
            with self.subTest(target=str(target)):
                code, out, err = self.run_tool(path, target)
                self.assertEqual(2, code)
                self.assertEqual("", out)
                self.assertIn("is the source file", err)
        self.assertEqual(before, digest_of(self.dir))

    def test_a_broken_link_at_the_target_is_not_followed_or_replaced(self):
        b, _ = basic()
        path = self.old(b)
        link = self.dir / "dangling.budgie"
        link.symlink_to(self.dir / "nowhere")
        code, out, err = self.run_tool(path, link)
        self.assertEqual(2, code)
        self.assertTrue(link.is_symlink())
        self.assertFalse((self.dir / "nowhere").exists())

    def test_a_file_the_project_code_would_clear_is_left_alone(self):
        b, _ = basic()
        path = self.old(b)
        for name in ("new.budgie.converting", "new.budgie.converting.new"):
            with self.subTest(name):
                other = self.dir / name
                other.write_bytes(b"someone's file")
                code, out, err = self.run_tool(path, self.dir / "new.budgie")
                self.assertEqual(2, code)
                self.assertEqual(b"someone's file", other.read_bytes())
                other.unlink()

    def test_a_missing_target_folder_is_refused(self):
        b, _ = basic()
        code, out, err = self.run_tool(self.old(b), self.dir / "nofolder" / "x.budgie")
        self.assertEqual(2, code)
        self.assertIn("does not exist", err)

    def test_a_target_published_during_the_run_is_not_replaced(self):
        b, _ = basic()
        path = self.old(b)
        target = self.dir / "new.budgie"
        real = tool.prove

        def prove(*args):
            result = real(*args)
            target.write_bytes(b"appeared")
            return result

        with mock.patch.object(tool, "prove", prove):
            code, out, err = self.run_tool(path, target)
        self.assertEqual(2, code)
        self.assertEqual(b"appeared", target.read_bytes())
        self.assertFalse((self.dir / "new.budgie.converting").exists())

    def test_an_unexpected_error_leaves_nothing_and_shows_no_traceback(self):
        b, _ = basic()
        path = self.old(b)
        with mock.patch.object(tool, "prove", side_effect=RuntimeError("boom")):
            code, out, err = self.run_tool(path, self.dir / "new.budgie")
        self.assertEqual(2, code)
        self.assertIn("boom", err)
        self.assertNotIn("Traceback", err)
        self.assertEqual(["old.budgie"], sorted(p.name for p in self.dir.iterdir()))

    def test_it_runs_as_a_script_and_touches_no_setting(self):
        b, _ = basic()
        path = self.old(b)
        settings = self.dir / "settings.ini"
        env = {**os.environ, "BUDGIE_SETTINGS_FILE": str(settings), "PYTHONPATH": str(ROOT)}
        done = subprocess.run([sys.executable, str(ROOT / "tools" / "convert_legacy_project.py"), str(path), "--check"],
                              capture_output=True, text=True, env=env, cwd=self.dir)
        self.assertEqual((0, ""), (done.returncode, done.stderr), done.stdout)
        self.assertFalse(settings.exists())
        script = ("import sys; sys.path[:0] = [r'%s', r'%s']; import convert_legacy_project as c; c.main([r'%s', '--check']); "
                  "print([m for m in sys.modules if m.startswith(('PyQt5', 'budgie.gui'))])"
                  % (ROOT / "tools", ROOT, path))
        done = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, env=env, cwd=self.dir)
        self.assertTrue(done.stdout.rstrip().endswith("[]"), done.stdout + done.stderr)
        self.assertFalse(settings.exists())

    def test_the_report_holds_the_private_data_only_on_standard_output(self):
        b, _ = basic()
        b.category("Misc")
        code, out, err = self.run_tool(self.old(b), "--check")
        self.assertIn("Misc", out)
        self.assertEqual("", err)


# ---- messy but valid ledgers ------------------------------------------------------------------------------------------

class TestRandomLedgers(Case):
    """Messy ledgers that the new model accepts after the repairs; nothing may be lost."""

    KINDS = ("Income", "Savings", "Expense", "Transfer")

    def messy(self, seed: int) -> tuple[OldBuilder, dict[str, list[str]]]:
        rng = random.Random(seed)
        b = OldBuilder()
        people = [b.person(f"P{n}") for n in range(rng.randint(1, 3))]
        accounts: list[str] = []
        taken_accounts: set[tuple[str | None, str]] = set()          # one name for each owner: the new model needs it
        for _ in range(rng.randint(1, 4)):
            owner, name = rng.choice([*people, None]), rng.choice(["Chequing", "Visa", "Cash"])
            if (owner, name) not in taken_accounts:
                taken_accounts.add((owner, name))
                accounts.append(b.account(name, owner))
        if not accounts:
            accounts.append(b.account("Chequing", None))
        roots: list[str] = []
        for kind in self.KINDS:
            for _ in range(rng.choice([0, 1, 1, 2, 3])):                               # none, one, or several of a kind
                name = rng.choice([kind, kind.lower(), kind.upper(), f" {kind} ", kind])
                roots.append(b.category(name, description=rng.choice(["", "d"])))
        categories = list(roots)
        for _ in range(rng.randint(0, 40)):
            parent = rng.choice(categories) if categories else None
            if parent is None:
                break
            level = next(r[2] for r in b.rows["categories"] if r[0] == parent)
            name = rng.choice(["Food", "food", "Gas", "Fun", "A", "a "])
            siblings = {row[1].strip().casefold() for row in b.rows["categories"] if row[3] == parent}
            if level < 3 and name.strip().casefold() not in siblings:        # one name below one parent, as the new model needs
                categories.append(b.category(name, parent))
        rules = []
        for _ in range(rng.randint(0, 12)):
            target = rng.choice([*categories, NIL, new_id()]) if categories else NIL
            rules.append(b.rule(target, {"kind": rng.choice(["regex", "keyword"]), **{}} if False else
                                rng.choice([{"kind": "regex", "pattern": "x", "field": "any"},
                                            {"kind": "keyword", "keyword": "y", "threshold": rng.random() * 100},
                                            {"kind": "all_of", "specs": [{"kind": "regex", "pattern": "z", "field": "merchant"}]}]),
                                confidence=rng.choice([0.0, 50.5, 100.0]), priority=rng.randint(-5, 5), enabled=rng.randint(0, 1)))
        groups = [b.group(f"G{n}") for n in range(rng.randint(0, 3))]
        transactions = []
        for n in range(rng.randint(0, 60)):
            transactions.append(b.transaction(
                rng.choice(accounts), f"2026-0{rng.randint(1, 9)}-{rng.randint(10, 28)}T{rng.randint(10, 23)}:00:00+00:00",
                f"{rng.choice(['-', ''])}{rng.randint(0, 99999)}.{rng.randint(0, 99):02d}", f"D{n % 7}",
                external=rng.choice([None, f"E{n}"])))
        for txn in transactions:
            if categories and rng.random() < 0.6:
                b.categorize(txn, rng.choice(categories), rng.choice(["manual", "auto_regex", "imported"]),
                             rng.choice([100.0, 63.25]), rng.choice([None, "x"]), rng.choice([None, *rules]) if rules else None)
            for group in groups:
                if rng.random() < 0.3:
                    b.member(group, txn)
        goal_targets = set()
        kinds_with_goal: set[str] = set()
        for category in rng.sample(categories, min(len(categories), 4)):
            row = next(r for r in b.rows["categories"] if r[0] == category)
            kind = tool.canonical_kind(row[1]) if row[3] is None else None
            if kind is not None:
                if kind in kinds_with_goal:
                    continue
                kinds_with_goal.add(kind)
            b.goal(f"{rng.randint(1, 9999)}.{rng.randint(0, 99):02d}", category, per=rng.choice(["weekly", "monthly", "yearly"]))
            goal_targets.add(category)
        for group in groups:
            b.goal(str(rng.randint(1, 999)), None, group, rng.choice([None, "monthly"]))
        return b, {"accounts": accounts, "roots": roots}

    def test_nothing_is_lost_in_random_messy_ledgers(self):
        seen: set[str] = set()
        for seed in range(60):
            with self.subTest(seed=seed):
                b, _ = self.messy(seed)
                path = self.old(b, name=f"r{seed}.budgie", filters=[("f", f"seed {seed}")], meta={"view.x": str(seed)})
                codes = self.codes_of(path)
                self.assertEqual([], codes, (seed, codes))
                target, out = self.convert_ok(path, f"r{seed}.new")
                self.assertIn("RESULT: converted", out)
                seen |= {r.code for r in self.repairs_of(path)}
                if '" is now "' in out:
                    seen.add("renamed child")
                self.check_nothing_lost(b, ProjectFile.open(target))
        # The seeds are fixed; this says that they do exercise every repair, so the test cannot pass by being easy.
        self.assertEqual({"rule_detached", "root_renamed", "roots_merged", "root_created", "renamed child"}, seen)

    def check_nothing_lost(self, b: OldBuilder, opened) -> None:
        """Invariants that do not use the tool's proof: counts, sums, ids, parents, references."""
        project, state = opened
        rows = b.rows
        removed_roots = {str(c.id) for c in []}
        new_ids = {str(c.id): c for c in state.categories.values()}
        old_cats = {r[0]: r for r in rows["categories"]}
        kind_of = {r[0]: tool.canonical_kind(r[1]) for r in rows["categories"] if r[3] is None}
        gone = {i for i in kind_of if i not in new_ids}                                   # the roots that were removed
        keeper = {kind: next(i for i, c in new_ids.items() if c.parent_id is None and c.name == kind) for kind in self.KINDS}
        mapped = {i: (keeper[kind_of[i]] if i in gone else i) for i in old_cats}
        self.assertEqual(len(rows["persons"]), len(state.persons))
        self.assertEqual(len(rows["accounts"]), len(state.accounts))
        self.assertEqual(len(rows["transactions"]), len(state.transactions))
        self.assertEqual(len(rows["groups"]), len(state.groups))
        self.assertEqual(len(rows["memberships"]), len(state.memberships))
        self.assertEqual(len(rows["rules"]), len(state.rules))
        self.assertEqual(len(rows["goals"]), len(state.category_goals) + len(state.group_goals))
        self.assertEqual(len(rows["categorizations"]), len(state.categorizations))
        self.assertEqual(len(old_cats) - len(gone) + (4 - len({k for k in kind_of.values()})), len(state.categories))
        for account in {r[0] for r in rows["accounts"]}:
            old = sum((Decimal(r[3]) for r in rows["transactions"] if r[1] == account), Decimal(0))
            new = sum((t.amount for t in state.transactions.values() if str(t.account_id) == account), Decimal(0))
            self.assertEqual(old, new)
        for txn in rows["transactions"]:
            new = next(t for t in state.transactions.values() if str(t.id) == txn[0])
            self.assertEqual((txn[3], txn[4], txn[7], txn[8]), (str(new.amount), new.description, new.transfer_id, new.external_id))
        for cid, row in old_cats.items():
            if cid in gone:
                continue
            new = new_ids[cid]
            self.assertEqual((row[4], row[2]), (new.description, int(state.level_of(new.id))))
            if row[3] is not None:
                self.assertEqual(mapped[row[3]], str(new.parent_id))
                self.assertTrue(new.name == row[1] or new.name.startswith(row[1].strip() + " ("), (row, new.name))
        for row in rows["categorizations"]:
            z = state.categorizations[UUID(row[0])]
            self.assertEqual(mapped[row[1]], str(z.target_id))
            self.assertEqual((row[2], row[3], row[4]), (z.source.value, z.confidence, z.matched_pattern))
            self.assertEqual(row[5], None if z.matched_rule_id is None else str(z.matched_rule_id))
        by_rule = {str(r.id): r for r in state.rules.values()}
        for row in rows["rules"]:
            rule = by_rule[row[0]]
            expected = mapped.get(row[1])
            self.assertEqual(expected, None if rule.category_id is None else str(rule.category_id))
            self.assertEqual((row[3], row[4], bool(row[5])), (rule.confidence, rule.priority, rule.enabled))
        for row in rows["goals"]:                          # the new ids derive from the target: pair the goals by it
            if row[2] is not None:
                goal = next(g for g in state.category_goals.values() if str(g.category_id) == mapped[row[2]])
                self.assertEqual(row[4], goal.per.value)
            else:
                goal = next(g for g in state.group_goals.values()
                            if str(g.group_id) == row[3] and (None if g.per is None else g.per.value) == row[4])
            self.assertEqual(str(goal.amount), row[1])
        self.assertEqual({"f": project.saved_filters()["f"]}, project.saved_filters())
