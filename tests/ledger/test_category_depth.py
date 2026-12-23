"""The depth of the category tree: ``LedgerState.level_of`` and the rule that the tree is at most three deep.

The level of a category is not stored. These tests pin the derived answer, every way a commit can make the tree too
deep (a leaf added below the third level, a branch moved, a branch written whole in any order, a parent that moves in
the commit of its child), the sentence, the cost of the rule, and, with a random walk, that the rule agrees with a
plain scan of the end state.
"""
from __future__ import annotations

import random
from dataclasses import replace
from typing import Optional
from unittest import TestCase, mock
from uuid import UUID, uuid4

from budgie.graph import CommitRejected
from budgie.graph.index import Index
from budgie.ledger.ids import CategoryId, Id
from budgie.ledger.records.categories import DEEPEST_LEVEL, CategoryLevel, CategoryRecord
from budgie.ledger.schema import KIND_NAMES
from budgie.ledger.state import LedgerState
from budgie.ledger.violations import CategoryTooDeep, LedgerRefused

NO_PARENT: Optional[CategoryId] = None


def cat(name: str, parent: Optional[CategoryRecord] = None) -> CategoryRecord:
    """A category named ``name`` below ``parent`` (a root when there is none)."""
    return CategoryRecord(Id.new(CategoryRecord), name, parent.id if parent else NO_PARENT)


def deep_violations(error: LedgerRefused) -> list[CategoryTooDeep]:
    """The depth violations of a refusal."""
    return [v for v in error.violations if isinstance(v, CategoryTooDeep)]


class Tree(TestCase):
    """A ledger with Expense > Food > Groceries, Expense > Rent, and Income."""

    def setUp(self) -> None:
        self.expense, self.income = cat("Expense"), cat("Income")
        self.food, self.rent = cat("Food", self.expense), cat("Rent", self.expense)
        self.groceries = cat("Groceries", self.food)
        self.state = LedgerState().with_(self.expense, self.income, self.food, self.rent, self.groceries)

    def refused(self, call) -> LedgerRefused:
        with self.assertRaises(LedgerRefused) as caught:
            call()
        return caught.exception


class TestLevelOf(Tree):
    def test_a_root_is_one_its_child_two_and_that_childs_child_three(self):
        self.assertEqual([CategoryLevel.One, CategoryLevel.Two, CategoryLevel.Three],
                         [self.state.level_of(c.id) for c in (self.expense, self.food, self.groceries)])

    def test_an_unknown_id_is_a_key_error(self):
        with self.assertRaises(KeyError):
            self.state.level_of(Id.new(CategoryRecord))

    def test_the_level_follows_a_move_with_no_second_edit(self):
        moved = self.state.with_(replace(self.groceries, parent_id=self.expense.id))
        self.assertEqual(CategoryLevel.Two, moved.level_of(self.groceries.id))
        self.assertEqual(CategoryLevel.Three, self.state.level_of(self.groceries.id))   # the old state is unchanged

    def test_a_branch_changes_level_together(self):
        income_food = cat("Food", self.income)
        state = self.state.with_(income_food)
        moved = state.with_(replace(self.groceries, parent_id=income_food.id))
        self.assertEqual(CategoryLevel.Three, moved.level_of(self.groceries.id))

    def test_the_level_is_not_a_field_of_the_record(self):
        self.assertFalse(hasattr(self.food, "level"))


class TestDepthRule(Tree):
    def test_a_category_below_the_third_level_is_refused_with_its_path(self):
        beans = cat("Beans", self.groceries)
        (violation,) = deep_violations(self.refused(lambda: self.state.with_(beans)))
        self.assertEqual((violation.id, violation.path, violation.level, violation.deepest),
                         (beans.id, "Expense > Food > Groceries > Beans", 4, int(DEEPEST_LEVEL)))
        self.assertEqual("'Expense > Food > Groceries > Beans' would be at level 4: categories go no deeper than level 3.",
                         str(self.refused(lambda: self.state.with_(beans))))

    def test_a_category_with_subcategories_moved_below_a_category_is_refused_for_what_hangs_below(self):
        error = self.refused(lambda: self.state.with_(replace(self.food, parent_id=self.rent.id)))
        (violation,) = deep_violations(error)
        self.assertEqual((violation.id, violation.path), (self.groceries.id, "Expense > Rent > Food > Groceries"))

    def test_a_whole_branch_moved_in_one_edit_is_refused(self):
        # Food and its child written again, both under Rent.
        error = self.refused(lambda: self.state.with_(replace(self.food, parent_id=self.rent.id), self.groceries))
        self.assertEqual([self.groceries.id], [v.id for v in deep_violations(error)])

    def test_a_branch_moved_to_where_it_fits_is_accepted(self):
        state = self.state.with_(replace(self.food, parent_id=self.income.id))
        self.assertEqual(CategoryLevel.Three, state.level_of(self.groceries.id))

    def test_a_parent_and_child_written_together_in_any_order(self):
        for order in (0, 1):
            with self.subTest(order=order):
                parent = cat("Gifts", self.expense)
                child = cat("Cards", parent)
                grandchild = cat("Paper", child)
                batch = [parent, child] if order == 0 else [child, parent]
                self.assertEqual(CategoryLevel.Three, self.state.with_(*batch).level_of(child.id))
                too_deep = batch + [grandchild] if order == 0 else [grandchild, *batch]
                error = self.refused(lambda: self.state.with_(*too_deep))
                self.assertEqual([grandchild.id], [v.id for v in deep_violations(error)])

    def test_a_category_whose_parent_moves_in_the_same_commit(self):
        # Groceries is not written; its parent Food moves below Rent: Groceries would be at level 4.
        error = self.refused(lambda: self.state.with_(replace(self.food, parent_id=self.rent.id)))
        self.assertEqual([self.groceries.id], [v.id for v in deep_violations(error)])
        # The same move together with the child moving up to Expense is fine.
        state = self.state.with_(replace(self.food, parent_id=self.rent.id), replace(self.groceries, parent_id=self.expense.id))
        self.assertEqual((CategoryLevel.Three, CategoryLevel.Two),
                         (state.level_of(self.food.id), state.level_of(self.groceries.id)))

    def test_every_category_too_deep_is_one_fact_however_many_records_lead_to_it(self):
        extra = cat("Eggs", self.food)
        state = self.state.with_(extra)
        # Food moves below Rent: Groceries and Eggs are each one fact; Food, Rent and Expense touch both.
        error = self.refused(lambda: state.with_(replace(self.food, parent_id=self.rent.id), replace(self.rent, description="x")))
        self.assertEqual({self.groceries.id, extra.id}, {v.id for v in deep_violations(error)})
        self.assertEqual(2, len(error.violations))

    def test_a_branch_six_deep_names_only_the_first_level_below_the_deepest(self):
        a, b = cat("Deep A", self.groceries), None
        b = cat("Deep B", a)
        error = self.refused(lambda: self.state.with_(a, b))
        self.assertEqual([a.id], [v.id for v in deep_violations(error)])

    def test_a_rename_or_a_new_description_of_a_deepest_category_is_fine(self):
        state = self.state.with_(replace(self.groceries, name="Food shop", description="x"))
        self.assertEqual("Food shop", state.categories[self.groceries.id].name)

    def test_deleting_never_makes_a_tree_too_deep(self):
        self.assertEqual(CategoryLevel.Two, self.state.without(self.food.id).level_of(self.rent.id))

    def test_load_checks_the_depth_too(self):
        beans = cat("Beans", self.groceries)
        records = [*self.state.categories.values(), beans]
        with self.assertRaises(LedgerRefused) as caught:
            LedgerState.load(records)
        self.assertEqual([beans.id], [v.id for v in deep_violations(caught.exception)])

    def test_a_cycle_is_the_kernels_to_refuse_and_the_depth_rule_does_not_hang(self):
        error = self.refused(lambda: self.state.with_(replace(self.expense, parent_id=self.groceries.id, name="Expense")))
        self.assertIsInstance(error, LedgerRefused)


class TestCostOfTheRule(Tree):
    def lookups_during(self, change) -> int:
        real = Index.lookup
        with mock.patch.object(Index, "lookup", autospec=True, side_effect=real) as spy:
            change()
        return sum(1 for call in spy.call_args_list if call.args[1] is CategoryRecord)

    def test_a_rename_asks_the_index_nothing(self):
        self.assertEqual(0, self.lookups_during(lambda: self.state.with_(replace(self.food, name="Eating"))))

    def test_adding_a_leaf_costs_one_lookup_of_children_and_not_the_size_of_the_ledger(self):
        many = LedgerState().with_(self.expense, self.food)
        many = many.with_(*(cat(f"Food {i}", self.expense) for i in range(2000)))
        leaf = cat("Beans", self.food)
        self.assertLessEqual(self.lookups_during(lambda: many.with_(leaf)), 3)

    def test_a_move_asks_for_the_children_of_the_moved_branch_only(self):
        self.assertLessEqual(self.lookups_during(lambda: self.state.with_(replace(self.groceries, parent_id=self.expense.id))), 3)


class TestAgainstAScan(TestCase):
    """The rule agrees with a plain scan of the end state over thousands of random edits."""

    def scan(self, end: dict[UUID, tuple[str, Optional[UUID]]]) -> tuple[str, set[UUID]]:
        """The verdict a person would give by reading the whole end state: ``ok``, ``cycle``, ``dangling``, ``root`` or a set
        of the records at the first level below the deepest."""
        for cid, (_, parent) in end.items():
            if parent is not None and parent not in end:
                return "dangling", set()
        depth: dict[UUID, int] = {}
        for cid in end:
            seen, here, steps = set(), cid, 0
            while here is not None:
                if here in seen:
                    return "cycle", set()
                seen.add(here)
                steps += 1
                here = end[here][1]
            depth[cid] = steps
        for cid, (name, parent) in end.items():
            if parent is None and name not in KIND_NAMES:
                return "root", set()
        return "deep" if any(d > 3 for d in depth.values()) else "ok", {c for c, d in depth.items() if d == 4}

    def test_random_edits(self) -> None:
        rng = random.Random(20261223)
        roots = [cat("Expense"), cat("Income"), cat("Savings")]
        state = LedgerState().with_(*roots)
        model = {r.id: (r.name, r.parent_id) for r in roots}
        names = iter(f"c{i}" for i in range(10**6))
        accepted = refused_deep = 0
        for step in range(4000):
            ids = list(model)
            kind = rng.choice(("add", "add", "move", "move", "delete", "batch", "branch"))
            puts: list[CategoryRecord] = []
            deletes: list[CategoryId] = []
            end = dict(model)
            if kind == "add":
                parent = rng.choice(ids)
                puts = [CategoryRecord(Id.new(CategoryRecord), next(names), parent)]
            elif kind == "move":
                moved = rng.choice(ids)
                parent = rng.choice(ids)
                puts = [CategoryRecord(moved, model[moved][0], parent)]
            elif kind == "delete":
                inner = [c for c in ids if model[c][1] is not None]      # the roots stay, so the model is never empty
                deletes = [rng.choice(inner)] if inner else []
            elif kind == "batch":
                for _ in range(rng.randint(2, 4)):
                    pool = ids + [p.id for p in puts]
                    new = CategoryRecord(Id.new(CategoryRecord), next(names), rng.choice(pool))
                    puts.append(new)
                rng.shuffle(puts)
            else:  # branch: move a category with whatever is below it, rewriting its descendants too
                moved = rng.choice(ids)
                parent = rng.choice(ids)
                below = [moved]
                for each in below:
                    below.extend(c for c, (_, p) in model.items() if p == each and c not in below)
                puts = [CategoryRecord(c, model[c][0], parent if c == moved else model[c][1]) for c in below]
                rng.shuffle(puts)
            for record in puts:
                end[record.id] = (record.name, record.parent_id)
            if deletes:
                gone = set(deletes)
                for each in list(gone):
                    gone |= {c for c, (_, p) in model.items() if p == each}
                for _ in range(3):
                    gone |= {c for c, (_, p) in model.items() if p in gone}
                end = {c: v for c, v in model.items() if c not in gone}
            verdict, offenders = self.scan(end)
            try:
                after = state.edit(put=puts, delete=deletes)
            except LedgerRefused as error:
                self.assertNotEqual("ok", verdict, f"step {step}: refused but the scan accepts: {error}")
                if verdict == "deep":
                    refused_deep += 1
                    self.assertEqual(offenders, {v.id for v in deep_violations(error)}, f"step {step}")
                self.assertTrue(state.edit() is state)
                continue
            self.assertEqual("ok", verdict, f"step {step}: accepted but the scan says {verdict}")
            accepted += 1
            state, model = after, end
            self.assertEqual(set(model), set(state.categories))
            if step % 200 == 0:
                state.verify_index()
                for cid in model:
                    expected, here = 0, cid
                    while here is not None:
                        expected, here = expected + 1, model[here][1]
                    self.assertEqual(expected, int(state.level_of(cid)))
        self.assertGreater(accepted, 500)
        self.assertGreater(refused_deep, 100)
