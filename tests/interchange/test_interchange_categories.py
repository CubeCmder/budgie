import json
import tempfile
from pathlib import Path
from unittest import TestCase, skipUnless
from uuid import uuid4

from budgie.interchange import Batch, Export, Import, Problem, StalePlanError, Verdict, plan_batch
from budgie.interchange.formats.json_format import JsonCategoryFormat
from budgie.interchange.subjects.categories import CategoryItem, CategorySubject
from budgie.project import specs
from budgie.ledger.records.categories import CategoryLevel
from budgie.ledger.records.rules import AllOf, KeywordSpec, MatchField, RegexSpec, RuleBody
from budgie.session.session import Session
from budgie.ledger.state import LedgerState

REAL_FILE = Path(__file__).resolve().parents[2] / "dev_files" / "categories.json"

def item(path, description="", keys=(), regex=()):
    """A category node whose patterns and keywords become plain rules, as the JSON file does."""
    rules = (*(RuleBody(KeywordSpec(k)) for k in keys), *(RuleBody(RegexSpec(p)) for p in regex))      # the order of an export
    return CategoryItem(path, description, rules)


def rules_json(regex=(), keys=()):
    """The ``rules`` list of a category file holding these plain patterns and keywords."""
    return [{"spec": specs.to_data(spec)} for spec in (*map(KeywordSpec, keys), *map(RegexSpec, regex))]


SMALL = [
    item(("Expense",)),
    item(("Expense", "Food"), "Eating"),
    item(("Expense", "Food", "Groceries"), "Supermarkets", ("grocery",), ("GROCER",)),
    item(("Income",)),
]


def import_items(state: LedgerState, items: list[CategoryItem]) -> LedgerState:
    return plan_batch(CategorySubject(), state, Batch(tuple(items))).verdict()(state)


def paths_in(state: LedgerState) -> set[tuple[str, ...]]:
    return {entry.path for _, entry in CategorySubject().existing(state)}


class TestCategoryItem(TestCase):
    def test_a_path_has_one_to_three_names(self):
        for path in ((), ("a", "b", "c", "d")):
            with self.subTest(path=path):
                with self.assertRaises(ValueError):
                    CategoryItem(path)

    def test_blank_names_are_refused(self):
        for path in (("",), ("a", "  ")):
            with self.subTest(path=path):
                with self.assertRaises(ValueError):
                    CategoryItem(path)


class TestFixedKinds(TestCase):
    """A level-One category is one of the four kinds: the importer matches the name loosely and stores it canonical."""

    def test_an_item_names_its_root_by_the_canonical_kind(self):
        self.assertEqual(("Expense", "Food"), CategoryItem((" expense ", "Food")).path)
        self.assertEqual(("Income",), CategoryItem(("INCOME",)).path)

    def test_an_item_with_another_root_is_refused_with_a_clear_message(self):
        with self.assertRaisesRegex(ValueError, "Income, Savings, Expense, Transfer"):
            CategoryItem(("Hobbies", "Models"))

    def test_the_file_may_spell_the_kind_loosely(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "loose.json"
        path.write_text(json.dumps({" expense": {"subs": {"Food": {}}}}), encoding="utf-8")
        batch = JsonCategoryFormat().read(path)
        self.assertEqual([("Expense",), ("Expense", "Food")], [i.path for i in batch.items])
        self.assertEqual((), batch.problems)

    def test_an_imported_root_is_stored_under_the_canonical_name(self):
        state = import_items(LedgerState(), [item(("expense",)), item(("expense", "Food"))])
        self.assertEqual({("Expense",), ("Expense", "Food")}, paths_in(state))

    def test_a_file_with_a_root_that_is_not_a_kind_reports_it_and_imports_the_rest(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "odd.json"
        path.write_text(json.dumps({"Hobbies": {}, "Income": {}}), encoding="utf-8")
        batch = JsonCategoryFormat().read(path)
        self.assertEqual([("Income",)], [i.path for i in batch.items])
        self.assertEqual(["Hobbies"], [p.where for p in batch.problems])
        self.assertIn("Income, Savings, Expense, Transfer", str(batch.problems[0]))


class TestBuild(TestCase):
    def test_levels_and_parents_follow_the_paths(self):
        entries = CategorySubject().build_all(LedgerState(), SMALL)
        by_path = {e.path: e.record for e in entries}
        built = LedgerState().with_(*(e.record for e in entries))    # the level is the tree's: read it from a ledger
        self.assertEqual([CategoryLevel.One, CategoryLevel.Two, CategoryLevel.Three, CategoryLevel.One],
                         [built.level_of(e.record.id) for e in entries])
        self.assertIsNone(by_path[("Expense",)].parent_id)
        self.assertEqual(by_path[("Expense",)].id, by_path[("Expense", "Food")].parent_id)
        self.assertEqual(by_path[("Expense", "Food")].id, by_path[("Expense", "Food", "Groceries")].parent_id)

    def test_content_is_carried(self):
        entry = CategorySubject().build_all(LedgerState(), SMALL)[2]
        self.assertEqual(("Groceries", "Supermarkets"), (entry.record.name, entry.record.description))
        self.assertEqual([KeywordSpec("grocery"), RegexSpec("GROCER")], [rule.spec for rule in entry.rules])
        self.assertEqual({entry.record.id}, {rule.category_id for rule in entry.rules})

    def test_a_child_before_its_parent_is_refused(self):
        with self.assertRaises(ValueError):
            CategorySubject().build_all(LedgerState(), [SMALL[1], SMALL[0]])

    def test_a_known_path_keeps_the_stored_id(self):
        state = import_items(LedgerState(), SMALL)
        stored = {e.path: e.record.id for _, e in CategorySubject().existing(state)}
        rebuilt = CategorySubject().build_all(state, SMALL[:3])
        self.assertEqual([stored[e.path] for e in rebuilt], [e.record.id for e in rebuilt])

    def test_a_new_child_attaches_to_a_stored_parent(self):
        state = import_items(LedgerState(), SMALL)
        stored = {e.path: e.record.id for _, e in CategorySubject().existing(state)}
        entry = CategorySubject().build_all(state, [item(("Expense", "Food", "Dining"))])[0]
        self.assertEqual(stored[("Expense", "Food")], entry.record.parent_id)
        self.assertNotIn(entry.record.id, stored.values())


class TestPlanning(TestCase):
    def plan(self, state, items):
        return plan_batch(CategorySubject(), state, Batch(tuple(items)))

    def test_everything_is_new_in_an_empty_ledger(self):
        plan = self.plan(LedgerState(), SMALL)
        self.assertEqual((4, 0, False), (len(plan.fresh), len(plan.known), plan.needs_decision))

    def test_applying_builds_a_valid_tree(self):
        state = import_items(LedgerState(), SMALL)
        self.assertEqual(4, len(state.categories))
        self.assertEqual({("Expense",), ("Expense", "Food"), ("Expense", "Food", "Groceries"), ("Income",)}, paths_in(state))
        state.verify_index()

    def test_reimporting_the_same_tree_is_all_known_and_changes_nothing(self):
        state = import_items(LedgerState(), SMALL)
        plan = self.plan(state, SMALL)
        self.assertEqual((0, 4), (len(plan.fresh), len(plan.known)))
        self.assertFalse(any(k.differs for k in plan.known))
        self.assertIs(state, plan.verdict()(state))

    def test_only_the_missing_branch_is_added(self):
        state = import_items(LedgerState(), SMALL)
        plan = self.plan(state, [*SMALL, item(("Expense", "Food", "Dining")), item(("Savings",))])
        self.assertEqual([("Expense", "Food", "Dining"), ("Savings",)], [p.record.path for p in plan.fresh])
        after = plan.verdict()(state)
        self.assertEqual(6, len(after.categories))
        after.verify_index()

    def test_a_changed_known_category_is_reported_and_left_alone(self):
        state = import_items(LedgerState(), SMALL)
        edited = [*SMALL[:2], item(("Expense", "Food", "Groceries"), "NEW TEXT", ("grocery",), ("GROCER",)), SMALL[3]]
        plan = self.plan(state, edited)
        self.assertEqual([("Expense", "Food", "Groceries")], [k.record.path for k in plan.known if k.differs])
        resolution = plan.verdict()
        self.assertEqual(1, resolution.report.differing)
        self.assertIn("differ", str(resolution.report))
        self.assertIs(state, resolution(state))
        stored = next(e for _, e in CategorySubject().existing(state) if e.path[-1] == "Groceries")
        self.assertEqual("Supermarkets", stored.record.description)

    def test_each_kind_of_content_change_is_noticed(self):
        state = import_items(LedgerState(), SMALL)
        path = ("Expense", "Food", "Groceries")
        changes = {
            "description": item(path, "other", ("grocery",), ("GROCER",)),
            "keys": item(path, "Supermarkets", ("other",), ("GROCER",)),
            "regex": item(path, "Supermarkets", ("grocery",), ("OTHER",)),
            "fewer rules": item(path, "Supermarkets", (), ("GROCER",)),
        }
        for field, changed in changes.items():
            with self.subTest(field):
                plan = self.plan(state, [*SMALL[:2], changed, SMALL[3]])
                self.assertEqual(1, sum(k.differs for k in plan.known))

    def test_export_order_is_by_path_with_parents_first(self):
        items = [item((top, middle)) if middle else item((top,))
                 for top in ("Savings", "Income", "Expense", "Transfer") for middle in (None, "B", "A")]
        state = import_items(LedgerState(), items)
        paths = [entry.path for entry in CategorySubject().select(state, None)]
        self.assertEqual(sorted(paths), paths)
        self.assertEqual(12, len(paths))
        for path in paths:
            if len(path) > 1:
                self.assertLess(paths.index(path[:-1]), paths.index(path))

    def test_the_same_name_under_different_parents_is_two_categories(self):
        items = [item(("Expense",)), item(("Expense", "Misc")),
                 item(("Income",)), item(("Income", "Misc"))]
        self.assertEqual(4, len(self.plan(LedgerState(), items).fresh))

    def test_a_path_repeated_in_one_file_is_a_problem(self):
        batch = Batch((*SMALL, SMALL[1]), origins=("a", "b", "c", "d", "Expense > Food"))
        plan = plan_batch(CategorySubject(), LedgerState(), batch)
        self.assertEqual(4, len(plan.fresh))
        self.assertEqual(["Expense > Food"], [p.where for p in plan.problems])

    def test_a_plan_is_stale_after_the_tree_changes(self):
        state = import_items(LedgerState(), SMALL)
        resolution = self.plan(state, [item(("Savings",))]).verdict()
        with self.assertRaises(StalePlanError):
            resolution(import_items(state, [item(("Transfer",))]))


class TestJsonRead(TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "categories.json"

    def read(self, data, **kw):
        text = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False)
        self.path.write_text(text, encoding="utf-8")
        return JsonCategoryFormat(**kw).read(self.path)

    def test_nested_tree_becomes_items_parents_first(self):
        batch = self.read({"Expense": {"subs": {"Food": {"description": "Eating", "subs": {
            "Groceries": {"description": "Shops", "rules": rules_json(["GROCER"], ["grocery"])}}}}}, "Income": {}})
        self.assertEqual([("Expense",), ("Expense", "Food"), ("Expense", "Food", "Groceries"), ("Income",)],
                         [i.path for i in batch.items])
        self.assertEqual("Shops", batch.items[2].description)
        self.assertEqual((RuleBody(KeywordSpec("grocery")), RuleBody(RegexSpec("GROCER"))), batch.items[2].rules)
        self.assertEqual(((), ()), (batch.problems, batch.notes))

    def test_origins_are_node_paths(self):
        batch = self.read({"Expense": {"subs": {"B": {}}}})
        self.assertEqual(("Expense", "Expense > B"), batch.origins)

    def test_bom_and_accents_are_read(self):
        self.path.write_bytes(b"\xef\xbb\xbf" + json.dumps({"Income": {"description": "DÉPÔT"}}, ensure_ascii=False).encode("utf-8"))
        item = JsonCategoryFormat().read(self.path).items[0]
        self.assertEqual("DÉPÔT", item.description)

    def test_a_bad_node_is_a_problem_and_its_children_are_skipped(self):
        cases = {
            "not an object": ({"Expense": 5}, "Expense", None),
            "rules not a list": ({"Expense": {"rules": "x"}}, "Expense", "rules"),
            "rule not an object": ({"Expense": {"rules": [1]}}, "Expense", "rules"),
            "description not text": ({"Expense": {"description": 3}}, "Expense", "description"),
            "subs not an object": ({"Expense": {"subs": []}}, "Expense", "subs"),
            "broken regex": ({"Expense": {"rules": rules_json(["ok", "("])}}, "Expense", "rules"),
            "a root that is not a kind": ({"Hobbies": {}}, "Hobbies", None),
            "blank name": ({" ": {}}, " ", None),
        }
        for label, (data, where, field) in cases.items():
            with self.subTest(label):
                batch = self.read(data)
                self.assertEqual([], list(batch.items))
                self.assertEqual([(where, field)], [(p.where, p.field) for p in batch.problems])

    def test_children_of_a_bad_node_are_not_read(self):
        batch = self.read({"Expense": {"rules": "x", "subs": {"B": {}}}, "Income": {}})
        self.assertEqual([("Income",)], [i.path for i in batch.items])
        self.assertEqual(1, len(batch.problems))

    def test_a_bad_sibling_does_not_stop_the_others(self):
        batch = self.read({"Expense": 1, "Income": {}, "Savings": {"subs": {"D": 2, "E": {}}}})
        self.assertEqual([("Income",), ("Savings",), ("Savings", "E")], [i.path for i in batch.items])
        self.assertEqual(["Expense", "Savings > D"], [p.where for p in batch.problems])

    def test_more_than_three_levels_is_a_problem(self):
        batch = self.read({"Expense": {"subs": {"B": {"subs": {"C": {"subs": {"D": {}}}}}}}})
        self.assertEqual(3, len(batch.items))
        self.assertEqual(["Expense > B > C > D"], [p.where for p in batch.problems])

    def test_unknown_fields_are_noted_not_failed(self):
        batch = self.read({"Expense": {"colour": "red", "icon": "x"}})
        self.assertEqual(1, len(batch.items))
        self.assertEqual(1, len(batch.notes))
        self.assertIn("'colour', 'icon'", batch.notes[0])

    def test_problem_text_names_the_node(self):
        problem = self.read({"Expense": {"subs": {"B": 1}}}).problems[0]
        self.assertTrue(str(problem).startswith("at Expense > B:"))

    def test_a_file_that_is_not_json_raises_naming_the_file(self):
        with self.assertRaises(ValueError) as context:
            self.read("{not json")
        self.assertIn("categories.json", str(context.exception))

    def test_a_repeated_key_raises(self):
        with self.assertRaises(ValueError) as context:
            self.read('{"A": {}, "A": {}}')
        self.assertIn("'A'", str(context.exception))

    def test_a_top_level_list_raises(self):
        with self.assertRaises(ValueError):
            self.read("[]")

    def test_a_missing_file_raises(self):
        with self.assertRaises(OSError):
            JsonCategoryFormat().read(Path(self.directory.name) / "nope.json")


class TestJsonWrite(TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "out.json"

    def written(self, items):
        JsonCategoryFormat().write(self.path, items)
        return json.loads(self.path.read_text(encoding="utf-8"))

    def test_items_become_a_nested_tree(self):
        self.assertEqual({
            "Expense": {"subs": {"Food": {"description": "Eating", "subs": {
                "Groceries": {"description": "Supermarkets", "rules": rules_json(["GROCER"], ["grocery"])}}}}},
            "Income": {},
        }, self.written(SMALL))

    def test_empty_fields_are_left_out(self):
        self.assertEqual({"Expense": {}}, self.written([item(("Expense",))]))

    def test_fields_are_written_in_a_fixed_order(self):
        self.written([item(("Expense",), "d", ("k",), ("r",)), item(("Expense", "B"))])
        data = json.loads(self.path.read_text(encoding="utf-8"), object_pairs_hook=lambda pairs: pairs)
        self.assertEqual(["description", "rules", "subs"], [key for key, _ in data[0][1]])

    def test_a_missing_parent_is_written_as_an_empty_node(self):
        self.assertEqual({"Expense": {"subs": {"B": {"description": "x"}}}}, self.written([item(("Expense", "B"), "x")]))

    def test_accents_are_not_escaped(self):
        self.written([item(("Income", "Catégorie"))])
        self.assertIn("Catégorie", self.path.read_text(encoding="utf-8"))

    def test_an_existing_file_is_replaced(self):
        self.path.write_text("stale" * 100, encoding="utf-8")
        self.written(SMALL)
        self.assertNotIn("stale", self.path.read_text(encoding="utf-8"))


class TestImportExportCycle(TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.source = Path(self.directory.name) / "in.json"
        self.sink = Path(self.directory.name) / "out.json"
        self.importer = Import(CategorySubject(), JsonCategoryFormat())

    def test_file_to_ledger_and_back(self):
        JsonCategoryFormat().write(self.source, SMALL)
        state = LedgerState()
        state = self.importer.prepare(state, self.source).verdict()(state)
        Export(CategorySubject(), JsonCategoryFormat()).run(state, self.sink)
        self.assertEqual(json.loads(self.source.read_text(encoding="utf-8")), json.loads(self.sink.read_text(encoding="utf-8")))

    def test_export_counts_and_filters(self):
        state = import_items(LedgerState(), SMALL)
        export = Export(CategorySubject(), JsonCategoryFormat())
        self.assertEqual(4, export.run(state, self.sink).written)
        self.assertEqual(1, export.run(state, self.sink, where=lambda e: e.path == ("Income",)).written)

    def test_import_goes_through_a_session_with_a_report_and_one_undo(self):
        JsonCategoryFormat().write(self.source, SMALL)
        session = Session(LedgerState())
        resolution = self.importer.prepare(session.state, self.source).verdict()
        preview = session.preview(resolution)
        self.assertEqual("Import 4 categories", preview.label)
        self.assertEqual(4, preview.report.added)
        session.commit(preview)
        self.assertEqual(4, len(session.state.categories))
        session.undo()
        self.assertEqual(0, len(session.state.categories))

    def test_problems_in_the_file_reach_the_report_and_the_rest_imports(self):
        self.source.write_text(json.dumps({"Expense": {"subs": {"B": 1, "C": {}}}}), encoding="utf-8")
        resolution = self.importer.prepare(LedgerState(), self.source).verdict()
        self.assertEqual(["Expense > B"], [p.where for p in resolution.report.problems])
        self.assertEqual({("Expense",), ("Expense", "C")}, paths_in(resolution(resolution.base)))


@skipUnless(REAL_FILE.exists(), "dev_files/categories.json not present")
class TestRealCategoryFile(TestCase):
    """The category file the project ships with, end to end."""

    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.sink = Path(self.directory.name) / "out.json"

    def test_reads_cleanly(self):
        batch = JsonCategoryFormat().read(REAL_FILE)
        self.assertEqual((40, (), ()), (len(batch.items), batch.problems, batch.notes))
        self.assertEqual(["Income", "Savings", "Expense", "Transfer"], [i.path[0] for i in batch.items if len(i.path) == 1])

    def test_imports_into_a_valid_ledger(self):
        state = LedgerState()
        plan = Import(CategorySubject(), JsonCategoryFormat()).prepare(state, REAL_FILE)
        after = plan.verdict()(state)
        self.assertEqual(40, len(after.categories))
        self.assertEqual({1: 4, 2: 20, 3: 16}, {level: sum(1 for c in after.categories.values() if after.level_of(c.id) == level) for level in (1, 2, 3)})
        after.verify_index()

    def test_importing_twice_is_a_no_op(self):
        state = LedgerState()
        importer = Import(CategorySubject(), JsonCategoryFormat())
        state = importer.prepare(state, REAL_FILE).verdict()(state)
        again = importer.prepare(state, REAL_FILE)
        self.assertEqual((0, 40), (len(again.fresh), len(again.known)))
        self.assertIs(state, again.verdict()(state))

    def test_export_gives_back_the_same_data(self):
        state = LedgerState()
        state = Import(CategorySubject(), JsonCategoryFormat()).prepare(state, REAL_FILE).verdict()(state)
        Export(CategorySubject(), JsonCategoryFormat()).run(state, self.sink)
        original = json.loads(REAL_FILE.read_text(encoding="utf-8"))
        written = json.loads(self.sink.read_text(encoding="utf-8"))
        self.assertEqual(self.canonical(original), self.canonical(written))

    @classmethod
    def canonical(cls, level):
        """The tree with empty fields dropped and rule lists sorted: their order carries no meaning."""
        result = {}
        for name, node in level.items():
            entry = {field: value for field, value in node.items() if value and field != "subs"}
            if "rules" in entry:
                entry["rules"] = sorted(entry["rules"], key=json.dumps)
            if node.get("subs"):
                entry["subs"] = cls.canonical(node["subs"])
            result[name] = entry
        return result

    @classmethod
    def without_empty_fields(cls, level):
        """The tree as the writer spells it: an empty list or text means the same as no field."""
        return {name: {field: (cls.without_empty_fields(value) if field == "subs" else value)
                       for field, value in node.items() if value}
                for name, node in level.items()}

    def test_the_helper_drops_empty_fields_at_every_level(self):
        """Guards ``without_empty_fields``, which the export comparison relies on."""
        tree = {"Expense": {"description": "", "rules": rules_json(keys=["k"]), "subs": {"B": {"rules": [], "subs": {}}}}}
        self.assertNotEqual(tree, self.without_empty_fields(tree))
        self.assertEqual({"Expense": {"rules": rules_json(keys=["k"]), "subs": {"B": {}}}}, self.without_empty_fields(tree))


class TestCategoryRules(TestCase):
    """The rules of a category travel with it."""

    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.sink = Path(self.directory.name) / "out.json"

    def category_id(self, state, path):
        return next(e.record.id for _, e in CategorySubject().existing(state) if e.path == path)

    def test_importing_a_category_creates_its_rules(self):
        state = import_items(LedgerState(), SMALL)
        groceries = self.category_id(state, ("Expense", "Food", "Groceries"))
        self.assertEqual([RegexSpec("GROCER"), KeywordSpec("grocery")],
                         sorted((r.spec for r in state.rules.values()), key=lambda s: type(s).__name__ != "RegexSpec"))
        self.assertEqual({groceries}, {r.category_id for r in state.rules.values()})
        self.assertEqual(2, len(set(state.index.rules_for_category(groceries))))
        state.verify_index()

    def test_a_category_without_rules_creates_none(self):
        self.assertEqual(0, len(import_items(LedgerState(), [item(("Expense",))]).rules))

    def test_reimporting_adds_no_second_copy_of_the_rules(self):
        state = import_items(LedgerState(), SMALL)
        again = import_items(state, SMALL)
        self.assertIs(state, again)
        self.assertEqual(set(state.rules), set(again.rules))

    def test_a_new_branch_brings_only_its_own_rules(self):
        state = import_items(LedgerState(), SMALL)
        grown = import_items(state, [*SMALL, item(("Expense", "Food", "Dining"), "", ("restaurant",), ("DINER",))])
        self.assertEqual(4, len(grown.rules))
        self.assertTrue(set(state.rules) < set(grown.rules))

    def test_every_rule_of_the_real_file_is_created_under_its_category(self):
        if not REAL_FILE.exists():
            self.skipTest("needs dev_files/categories.json")
        file_rules = 0
        def count(level):
            nonlocal file_rules
            for node in level.values():
                file_rules += len(node.get("rules", []))
                count(node.get("subs", {}))
        count(json.loads(REAL_FILE.read_text(encoding="utf-8")))
        state = LedgerState()
        state = Import(CategorySubject(), JsonCategoryFormat()).prepare(state, REAL_FILE).verdict()(state)
        self.assertEqual(file_rules, len(state.rules))
        self.assertTrue(all(rule.category_id in state.categories for rule in state.rules.values()))
        state.verify_index()

    def test_one_undo_removes_the_categories_and_their_rules(self):
        session = Session(LedgerState())
        session.apply(plan_batch(CategorySubject(), session.state, Batch(tuple(SMALL))).verdict())
        self.assertEqual((4, 2), (len(session.state.categories), len(session.state.rules)))
        session.undo()
        self.assertEqual((0, 0), (len(session.state.categories), len(session.state.rules)))

    def test_exported_patterns_come_in_a_stable_order(self):
        state = import_items(LedgerState(), [item(("Expense",), "", ("zeta", "alpha"), ("B", "A"))])
        Export(CategorySubject(), JsonCategoryFormat()).run(state, self.sink)
        node = json.loads(self.sink.read_text(encoding="utf-8"))["Expense"]
        self.assertEqual(rules_json(["A", "B"], ["alpha", "zeta"]), node["rules"])

    def test_rules_with_every_setting_are_written_and_read_back(self):
        state = import_items(LedgerState(), [item(("Expense",), "", (), ("PLAIN",))])
        target = self.category_id(state, ("Expense",))
        richer = [
            RuleBody(RegexSpec("merchant only", MatchField.MERCHANT)),
            RuleBody(KeywordSpec("fuzzy", threshold=50)),
            RuleBody(AllOf((RegexSpec("a"), RegexSpec("b")))),
            RuleBody(RegexSpec("weak"), confidence=70),
            RuleBody(RegexSpec("ranked"), priority=1),
            RuleBody(RegexSpec("off"), enabled=False),
        ]
        state = state.with_(*[body.to_record(uuid4(), target) for body in richer])
        result = Export(CategorySubject(), JsonCategoryFormat()).run(state, self.sink)
        self.assertEqual((), result.notes)
        written = json.loads(self.sink.read_text(encoding="utf-8"))["Expense"]
        self.assertEqual(7, len(written["rules"]))
        read_back = JsonCategoryFormat().read(self.sink).items[0].rules
        self.assertCountEqual([RegexSpec("PLAIN"), *(body.spec for body in richer)], [body.spec for body in read_back])
        self.assertCountEqual([RuleBody(RegexSpec("PLAIN")), *richer], read_back)

    def test_exporting_with_everything_expressible_has_no_notes(self):
        state = import_items(LedgerState(), SMALL)
        self.assertEqual((), Export(CategorySubject(), JsonCategoryFormat()).run(state, self.sink).notes)

    def test_detached_rules_do_not_appear_in_an_export(self):
        state = import_items(LedgerState(), SMALL)
        food = self.category_id(state, ("Expense", "Food"))
        state = state.without(food)
        self.assertEqual(2, len(state.rules))
        result = Export(CategorySubject(), JsonCategoryFormat()).run(state, self.sink)
        self.assertEqual((2, ()), (result.written, result.notes))
        self.assertNotIn("GROCER", self.sink.read_text(encoding="utf-8"))

    def test_the_rules_of_a_stored_category_are_what_the_subject_sees(self):
        state = import_items(LedgerState(), SMALL)
        stored = {e.path: e for _, e in CategorySubject().existing(state)}
        self.assertEqual(2, len(stored[("Expense", "Food", "Groceries")].rules))
        self.assertEqual(0, len(stored[("Income",)].rules))
