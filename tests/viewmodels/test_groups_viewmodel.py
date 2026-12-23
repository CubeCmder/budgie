"""The Groups viewmodels, without Qt: what they say, what they edit, what they refuse."""
from __future__ import annotations

from budgie.app.commands import Command, add_group
from budgie.ledger.grouping import members_of
from budgie.viewmodels.groups import (
    DELETE_CHOICES, GroupForm, GroupsViewModel, INVALID_NAME_TEXT, NO, NO_PROJECT, SHOWN_LIMIT, TransactionPicker, YES,
)
from budgie.viewmodels.keys import group_id_of, key_of
from budgie.viewmodels.prompts import Notice, Question
from tests.viewmodels.support import COLORS, Ledger, leaks


class Page(Ledger):
    def setUp(self) -> None:
        super().setUp()
        self.went: list = []
        self.vm = GroupsViewModel(self.workspace, COLORS, self.went.append)

    def labels(self) -> list[str]:
        return [entry.label for entry in self.workspace.history().entries]


class TestWhatThePageSays(Page):
    def test_with_no_project_it_says_so(self):
        self.workspace.close()
        state = self.vm.state
        self.assertEqual((False, NO_PROJECT, (), None, None), (state.is_open, state.subtitle, state.groups, state.selected,
                                                               state.detail))

    def test_the_groups_are_listed_by_name_and_the_first_is_chosen(self):
        self.make_group("Trip", self.txns[0])
        self.make_group("Condo", self.txns[1], self.txns[2])
        state = self.vm.state
        self.assertEqual(["Condo", "Trip"], [g.name for g in state.groups])
        self.assertEqual(("2 groups", "2 transactions", "1 transaction"),
                         (state.subtitle, state.groups[0].count_text, state.groups[1].count_text))
        self.assertEqual(state.groups[0].key, state.selected)
        self.assertEqual(["SHOP 2", "SHOP 1"], [row.description for row in state.detail.rows])      # newest first
        self.assertIn("total -$6", state.detail.facts)

    def test_an_empty_group_has_no_total(self):
        self.workspace.run(add_group("Empty", None))
        self.assertEqual(("0 transactions", ""), (self.vm.state.groups[0].count_text, self.vm.state.groups[0].total_text))

    def test_the_snapshot_holds_nothing_of_the_domain_even_when_full(self):
        self.make_group("Condo", self.txns[0], self.txns[1])
        self.vm.delete_group()                                   # a question in the snapshot too
        picker = self.vm.add_transactions()
        picker.check(key_of(self.txns[3].id), True)
        for snapshot in (self.vm.state, picker.state, GroupForm(self.workspace, COLORS).state):
            self.assertEqual([], leaks(snapshot))
        self.assertIsInstance(self.vm.state.prompt, Question)

    def test_the_leak_detector_sees_an_id_and_a_record(self):
        self.assertTrue(leaks((self.txns[0].id,)))
        self.assertTrue(leaks({"x": self.person}))


class TestChoosing(Page):
    def test_a_key_that_names_no_group_is_ignored(self):
        self.make_group("Condo")
        before = self.vm.state
        self.vm.select(key_of(self.txns[0].id))
        self.assertIs(before, self.vm.state)

    def test_choosing_changes_the_detail_and_the_choice_survives_an_edit(self):
        a, b = self.make_group("Alpha"), self.make_group("Beta")
        self.vm.select(key_of(b))
        self.assertEqual("Beta", self.vm.state.detail.name)
        self.workspace.run(add_group("Gamma", None))
        self.assertEqual("Beta", self.vm.state.detail.name)

    def test_a_choice_that_was_deleted_falls_back_to_the_first(self):
        a, b = self.make_group("Alpha"), self.make_group("Beta")
        self.vm.select(key_of(b))
        self.workspace.run(Command("Delete", lambda s: s.without(b)))
        self.assertEqual(key_of(a), self.vm.state.selected)

    def test_analyze_tells_the_callback_the_chosen_key(self):
        group = self.make_group("Condo")
        self.vm.analyze()
        self.assertEqual([key_of(group)], self.went)


class TestDeleting(Page):
    def test_it_asks_and_changes_nothing_until_it_is_answered(self):
        group = self.make_group("Condo", self.txns[0])
        self.vm.delete_group()
        question = self.vm.state.prompt
        self.assertIsInstance(question, Question)
        self.assertIn("Delete “Condo”?", question.text)
        self.assertEqual((DELETE_CHOICES, DELETE_CHOICES.index(NO)), (question.choices, question.default))
        self.assertIn(group, self.workspace.state.groups)

    def test_no_keeps_it_and_yes_deletes_it_with_its_label(self):
        group = self.make_group("Condo", self.txns[0])
        self.vm.delete_group()
        self.vm.answer(DELETE_CHOICES.index(NO))
        self.assertIsNone(self.vm.state.prompt)
        self.assertIn(group, self.workspace.state.groups)
        self.vm.delete_group()
        self.vm.answer(DELETE_CHOICES.index(YES))
        self.assertEqual((0, 0, self.count), (len(self.workspace.state.groups), len(self.workspace.state.memberships),
                                              len(self.workspace.state.transactions)))
        self.assertEqual("Delete group Condo", self.workspace.history().entries[-1].label)

    def test_a_group_that_was_deleted_meanwhile_is_a_notice_not_a_crash(self):
        group = self.make_group("Condo")
        self.vm.delete_group()
        self.workspace.run(Command("Delete", lambda s: s.without(group)))
        self.vm.answer(DELETE_CHOICES.index(YES))
        self.assertIsInstance(self.vm.state.prompt, Notice)

    def test_an_answer_out_of_range_is_a_bug_of_the_view(self):
        self.make_group("Condo")
        self.vm.delete_group()
        with self.assertRaises(IndexError):
            self.vm.answer(5)


class TestTakingOut(Page):
    def test_remove_takes_the_transactions_out_and_the_label_says_how_many(self):
        group = self.make_group("Condo", self.txns[0], self.txns[1])
        self.vm.remove([key_of(self.txns[0].id)])
        self.assertEqual({self.txns[1].id}, set(members_of(self.workspace.state, group)))
        self.assertEqual("Remove 1 transaction(s) from Condo", self.workspace.history().entries[-1].label)


class TestTheForm(Page):
    def test_a_new_group_takes_the_next_colour_and_becomes_the_chosen_one(self):
        self.make_group("Alpha")
        form = self.vm.new_form()
        self.assertTrue(form.state.is_new)
        self.assertTrue(form.submit("  Beta ", " a note "))
        group = next(g for g in self.workspace.state.groups.values() if g.name == "Beta")
        self.assertEqual((COLORS[1], "a note"), (group.color, group.note))
        self.assertEqual("Beta", self.vm.state.detail.name)
        self.assertEqual("New group Beta", self.workspace.history().entries[-1].label)

    def test_a_name_that_is_taken_is_refused_and_the_form_keeps_what_was_typed(self):
        self.make_group("Condo")
        form = self.vm.new_form()
        self.assertFalse(form.submit("condo ", "keep me"))
        state = form.state
        self.assertEqual(("condo ", "keep me"), (state.name, state.note))
        self.assertIsInstance(state.prompt, Notice)
        self.assertIn("There is already a group called", state.prompt.text)
        self.assertEqual(1, len(self.workspace.state.groups))

    def test_a_refused_new_group_leaves_the_choice_where_it_was(self):
        self.make_group("Alpha")
        beta = self.make_group("Beta")
        self.vm.select(key_of(beta))
        form = self.vm.new_form()
        self.assertFalse(form.submit("ALPHA", ""))
        self.workspace.run(add_group("Gamma", None))            # the page builds its snapshot again
        self.assertEqual(key_of(beta), self.vm.state.selected)
        self.assertTrue(form.submit("Delta", ""))               # and the same form can go on
        self.assertEqual("Delta", self.vm.state.detail.name)

    def test_the_group_on_the_screen_stays_when_one_that_sorts_before_it_arrives(self):
        self.addCleanup(self.vm.subscribe(lambda: None))        # a page is showing it
        condo = self.make_group("Condo")
        self.assertEqual(key_of(condo), self.vm.state.selected)     # nobody chose it: it is the first
        self.make_group("Big")
        self.assertEqual(key_of(condo), self.vm.state.selected)

    def test_reading_the_snapshot_changes_nothing(self):
        alpha, beta = self.make_group("Alpha"), self.make_group("Beta")
        self.vm.select(key_of(beta))
        self.workspace.run(Command("Delete", lambda s: s.without(beta)))
        self.assertEqual(key_of(alpha), self.vm.state.selected)
        self.workspace.undo()                                   # what the person chose is there again
        self.assertEqual(key_of(beta), self.vm.state.selected)

    def test_an_empty_name_is_a_notice(self):
        form = self.vm.new_form()
        self.assertFalse(form.submit("   ", ""))
        self.assertEqual(INVALID_NAME_TEXT, form.state.prompt.text)
        self.assertEqual(0, len(self.workspace.state.groups))

    def test_editing_changes_name_and_note_and_starts_from_what_the_group_has(self):
        group = self.make_group("Condo", self.txns[0])
        form = self.vm.edit_form()
        self.assertEqual((False, "Condo"), (form.state.is_new, form.state.name))
        self.assertTrue(form.submit("Condo 2026", "closing"))
        saved = self.workspace.state.groups[group]
        self.assertEqual(("Condo 2026", "closing", "#7F77DD"), (saved.name, saved.note, saved.color))
        self.assertEqual("Edit group Condo 2026", self.workspace.history().entries[-1].label)

    def test_renaming_to_its_own_name_in_another_case_is_allowed(self):
        self.make_group("Condo")
        self.assertTrue(self.vm.edit_form().submit("CONDO", ""))

    def test_with_transactions_the_group_and_its_members_are_one_undo_step(self):
        form = GroupForm(self.workspace, COLORS, transactions=[key_of(self.txns[0].id), key_of(self.txns[1].id)])
        self.assertTrue(form.submit("Trip", ""))
        (group,) = self.workspace.state.groups
        self.assertEqual(2, len(members_of(self.workspace.state, group)))
        self.assertEqual("New group Trip with 2 transaction(s)", self.workspace.history().entries[-1].label)
        self.workspace.undo()
        self.assertEqual((0, 0), (len(self.workspace.state.groups), len(self.workspace.state.memberships)))

    def test_no_form_without_a_project_or_a_chosen_group(self):
        self.assertIsNone(self.vm.edit_form())
        self.workspace.close()
        self.assertIsNone(self.vm.new_form())


class TestThePicker(Page):
    count = 520

    def test_it_lists_what_is_not_in_the_group_newest_first_up_to_the_limit(self):
        self.make_group("Condo", self.txns[0])
        picker = self.vm.add_transactions()
        state = picker.state
        self.assertEqual(SHOWN_LIMIT, len(state.rows))
        self.assertEqual("SHOP 519", state.rows[0].description)
        self.assertIn(f"the newest {SHOWN_LIMIT} of 519 are shown; search to narrow", state.summary)

    def test_search_narrows_and_what_was_checked_stays_checked(self):
        self.make_group("Condo")
        picker = self.vm.add_transactions()
        picker.search("shop 51")
        rows = picker.state.rows
        self.assertEqual(11, len(rows))
        picker.check(rows[0].key, True)
        picker.search("")
        state = picker.state
        self.assertEqual(frozenset({rows[0].key}), state.checked)
        self.assertEqual("1 transaction checked (the newest 500 of 520 are shown; search to narrow)", state.summary)

    def test_check_and_uncheck_shown_work_on_the_shown_rows_only(self):
        self.make_group("Condo")
        picker = self.vm.add_transactions()
        picker.search("shop 51")
        picker.check_shown(True)
        self.assertEqual(11, len(picker.state.checked))
        picker.search("shop 510")
        picker.check_shown(False)
        self.assertEqual(10, len(picker.state.checked))

    def test_submit_adds_the_checked_in_one_step_with_the_label(self):
        group = self.make_group("Condo")
        picker = self.vm.add_transactions()
        picker.search("shop 51")
        picker.check_shown(True)
        self.assertTrue(picker.submit())
        self.assertEqual(11, len(members_of(self.workspace.state, group)))
        self.assertEqual("Add 11 transaction(s) to Condo", self.workspace.history().entries[-1].label)

    def test_nothing_checked_submits_nothing(self):
        self.make_group("Condo")
        self.assertFalse(self.vm.add_transactions().submit())

    def test_a_key_that_is_not_a_candidate_is_ignored(self):
        group = self.make_group("Condo", self.txns[0])
        picker = self.vm.add_transactions()
        picker.check(key_of(self.txns[0].id), True)             # already a member: not offered
        self.assertEqual(frozenset(), picker.state.checked)
        picker.check(key_of(group), True)
        self.assertEqual(frozenset(), picker.state.checked)
