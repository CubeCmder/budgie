"""The Export page without Qt: the panel and the boxes become a selection, and the words of the summary."""
from dataclasses import replace
from datetime import date
from unittest import TestCase
from uuid import uuid4

from budgie.analysis.scope import AmountBetween, DateRange, InAccounts, InCategories, TextContains
from budgie.gui.logic.export_form import Include, count_lines, default_file_name, export_scope, to_selection
from budgie.gui.logic.filter_state import FilterState
from budgie.gui.logic.saved_filter import Universe
from budgie.interchange.exporter import ExportCounts, ExportSelection

SPAN = (date(2026, 1, 1), date(2026, 12, 31))
AMOUNTS = (-500.0, 2000.0)


class FormCase(TestCase):
    def setUp(self):
        self.a, self.b = uuid4(), uuid4()
        self.universe = Universe(accounts=frozenset({self.a, self.b}), statuses=frozenset({"auto", "manual", "review"}),
                                 categories=frozenset({"uncat", ("cat", uuid4())}), groups=frozenset(),
                                 dates=SPAN, amounts=AMOUNTS)
        # what the panel reports when the person touched nothing: the whole span and the whole range
        self.untouched = FilterState(date_from=SPAN[0], date_to=SPAN[1], amount=AMOUNTS)

    def scope(self, state):
        return export_scope(state, self.universe)


class TestExportScope(FormCase):
    def test_a_panel_that_narrows_nothing_gives_the_empty_scope(self):
        self.assertEqual((), self.scope(self.untouched).criteria)

    def test_a_date_at_an_end_of_the_span_is_no_limit_and_one_inside_it_is(self):
        scope = self.scope(replace(self.untouched, date_from=date(2026, 3, 1)))
        self.assertEqual((DateRange(date(2026, 3, 1), None),), scope.criteria)

    def test_both_ends_can_be_narrowed(self):
        scope = self.scope(replace(self.untouched, date_from=date(2026, 3, 1), date_to=date(2026, 4, 1)))
        self.assertEqual((DateRange(date(2026, 3, 1), date(2026, 4, 1)),), scope.criteria)

    def test_an_amount_range_that_is_the_whole_range_is_no_limit(self):
        self.assertEqual((), self.scope(replace(self.untouched, amount=AMOUNTS)).criteria)

    def test_a_narrower_amount_range_is_a_limit(self):
        (criterion,) = self.scope(replace(self.untouched, amount=(-100.0, 100.0))).criteria
        self.assertIsInstance(criterion, AmountBetween)

    def test_the_other_dimensions_pass_through(self):
        state = replace(self.untouched, search="rent", accounts={self.a}, categories={"uncat"})
        kinds = {type(c) for c in self.scope(state).criteria}
        self.assertEqual({TextContains, InAccounts, InCategories}, kinds)

    def test_without_data_there_is_no_span_to_compare_with(self):
        universe = Universe(frozenset(), frozenset(), frozenset(), frozenset(), None, None)
        scope = export_scope(FilterState(date_from=SPAN[0], date_to=SPAN[1], amount=None), universe)
        self.assertEqual((DateRange(SPAN[0], SPAN[1]),), scope.criteria)


class TestToSelection(FormCase):
    def test_a_panel_that_narrows_nothing_and_all_the_boxes_give_the_default_selection(self):
        self.assertEqual(ExportSelection(), to_selection(self.untouched, self.universe, Include()))

    def test_the_boxes_pass_through(self):
        selection = to_selection(self.untouched, self.universe, Include(transactions=False, categorizations=False,
                                                                        rules=False, groups=False, goals=False))
        self.assertEqual((False, False, False, False, False),
                         (selection.keep_transactions, selection.keep_categorizations, selection.keep_rules,
                          selection.keep_groups, selection.keep_goals))

    def test_each_box_reaches_its_own_switch(self):
        for name in ("transactions", "categorizations", "rules", "groups", "goals"):
            with self.subTest(name):
                selection = to_selection(self.untouched, self.universe, Include(**{name: False}))
                switches = {"transactions": selection.keep_transactions, "categorizations": selection.keep_categorizations,
                            "rules": selection.keep_rules, "groups": selection.keep_groups, "goals": selection.keep_goals}
                self.assertEqual({key for key in switches if key != name}, {key for key, on in switches.items() if on})

    def test_goals_are_counted_in_words(self):
        self.assertEqual(["1 goal"], count_lines(ExportCounts(goals=1)))
        self.assertEqual(["3 goals"], count_lines(ExportCounts(goals=3)))

    def test_the_filter_becomes_the_scope(self):
        selection = to_selection(replace(self.untouched, accounts={self.a}), self.universe, Include())
        self.assertEqual(frozenset({self.a}), selection.scope.named_accounts())


class TestWords(TestCase):
    def test_only_the_kinds_that_are_not_empty_are_named(self):
        self.assertEqual(["1 account", "120 transactions", "2 categories"],
                         count_lines(ExportCounts(accounts=1, transactions=120, categories=2)))

    def test_nothing_gives_no_line(self):
        self.assertEqual([], count_lines(ExportCounts()))

    def test_the_file_name_starts_from_the_project_name(self):
        self.assertEqual("household - part", default_file_name("household"))
