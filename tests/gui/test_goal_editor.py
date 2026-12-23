"""The Goal section of the category editor (``widgets/goal_editor.py``): what it shows and how it edits."""
from decimal import Decimal
from unittest import mock
from uuid import uuid4

import pytest

from budgie.ledger.goals import goal_of
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord
from budgie.ledger.records.goals import CategoryGoalRecord, GoalUnit
from tests.gui.test_gui_smoke import HAVE_QT, GuiCase, flush

pytestmark = pytest.mark.integration

if HAVE_QT:
    from PyQt5.QtCore import Qt
    from PyQt5.QtTest import QTest
    from PyQt5.QtWidgets import QComboBox, QLabel, QLineEdit, QToolButton

    from budgie.gui.widgets.goal_editor import GoalEditor

M, Y, Q, W = GoalUnit.MONTH, GoalUnit.YEAR, GoalUnit.QUARTER, GoalUnit.WEEK


def dec(text):
    return Decimal(text)


class GoalEditorCase(GuiCase):
    def setUp(self):
        super().setUp()
        self.seed()
        self.page_ = self.page("Categories")
        self.detail = self.page_._detail

    def show(self, kind, category):
        self.page_._select((kind, category.id))

    def editor(self):
        """The editor now on screen (the page draws a new one after every change)."""
        found = self.detail.findChildren(GoalEditor)
        self.assertEqual(1, len(found))
        return found[0]

    def boxes(self):
        return self.editor().findChildren(QLineEdit)

    def texts(self):
        return [label.text() for label in self.editor().findChildren(QLabel)]

    def button(self, tooltip):
        return next(b for b in self.editor().findChildren(QToolButton) if b.toolTip() == tooltip)

    def give(self, category, amount, per=M):
        goal = CategoryGoalRecord(category.id, dec(amount), per)
        self.projects.apply(lambda s: s.with_(goal), "Give a goal")
        return goal

    def goals(self, category):
        found = goal_of(self.projects.state, category.id)       # none or one: a category has one goal
        return (found,) if found is not None else ()

    def last_label(self):
        return self.projects.history().current.label

    def set_new(self, text):
        """Type an amount in the row that sets a new goal and press Enter."""
        box = next(b for b in self.boxes() if b.placeholderText() == "Amount")
        box.setText(text)
        box.returnPressed.emit()


class TestWhatIsShown(GoalEditorCase):
    def test_an_expense_category_has_limits(self):
        self.show("cat", self.food)
        self.assertIn("A LIMIT".lower(), [t.lower() for t in self.texts()])
        self.assertIn("Up to", self.texts())

    def test_an_income_category_has_targets(self):
        self.show("cat", self.pay)
        self.assertIn("a target", self.texts())
        self.assertIn("At least", self.texts())

    def test_a_subcategory_has_goals_too(self):
        self.show("sub", self.coffee)
        self.assertIn("a limit", self.texts())

    def test_a_transfer_has_no_goal(self):
        transfer = CategoryRecord(uuid4(), "Transfer")
        moves = CategoryRecord(uuid4(), "Card payment", transfer.id)
        self.projects.apply(lambda s: s.with_(transfer, moves), "Add transfer")
        self.show("cat", moves)
        self.assertIsNone(self.editor().kind)
        self.assertEqual([], self.boxes())
        self.assertTrue(any("no goal" in t for t in self.texts()))

    def test_the_uncategorized_node_has_no_goal_section(self):
        self.page_._select(("uncat", None))
        self.assertEqual([], self.detail.findChildren(GoalEditor))

    def test_a_goal_that_is_held_down_by_the_category_above_says_so(self):
        self.give(self.food, "300")
        self.give(self.coffee, "500")
        self.show("sub", self.coffee)
        self.assertIn("· Held to $300 a month by Food", self.texts())
        self.assertIn("500", [b.text() for b in self.boxes()])           # what was typed stays
        self.show("cat", self.food)
        self.assertFalse(any(t.startswith("· Held") for t in self.texts()))

    def test_a_category_without_a_goal_offers_the_four_units_and_starts_on_the_month(self):
        self.show("cat", self.food)
        units = self.editor().findChild(QComboBox)
        self.assertEqual(["a week", "a month", "a quarter", "a year"], [units.itemText(i) for i in range(units.count())])
        self.assertEqual("a month", units.currentText())
        self.assertEqual(["Amount"], [b.placeholderText() for b in self.boxes()])

    def test_a_category_with_a_goal_shows_it_and_has_no_row_for_a_second(self):
        self.give(self.food, "300", Q)
        self.show("cat", self.food)
        units = self.editor().findChild(QComboBox)
        self.assertEqual("a quarter", units.currentText())
        self.assertEqual(4, units.count())
        self.assertEqual(["300"], [b.text() for b in self.boxes()])
        self.assertEqual([], [b for b in self.boxes() if b.placeholderText() == "Amount"])

    def test_a_goal_in_another_unit_than_the_one_above_says_about_how_far_it_is_held(self):
        self.give(self.food, "304.375", M)
        self.give(self.coffee, "100", W)
        self.show("sub", self.coffee)
        self.assertIn("· Held to about $70 a week by Food ($304.38 a month)", self.texts())


class TestSettingAGoal(GoalEditorCase):
    def test_enter_in_the_new_row_sets_a_goal_for_the_unit_shown(self):
        self.show("cat", self.food)
        self.set_new("$1,500")
        [goal] = self.goals(self.food)
        self.assertEqual((dec("1500"), M), (goal.amount, goal.per))
        self.assertEqual("Set a limit of $1,500 a month on Food", self.last_label())

    def test_the_check_button_sets_it_too_and_the_chosen_unit_counts(self):
        self.show("cat", self.food)
        next(b for b in self.boxes() if b.placeholderText() == "Amount").setText("80")
        units = self.editor().findChild(QComboBox)
        units.setCurrentIndex(units.findText("a week"))
        self.button("Set limit").click()
        [goal] = self.goals(self.food)
        self.assertEqual((dec("80"), W), (goal.amount, goal.per))

    def test_an_income_goal_is_a_target_in_the_label(self):
        self.show("cat", self.pay)
        self.set_new("4000")
        self.assertEqual("Set a target of $4,000 a month on Employment", self.last_label())

    def test_what_is_not_an_amount_changes_nothing_and_says_why(self):
        self.show("cat", self.food)
        before = self.projects.state
        self.set_new("abc")
        self.assertIs(before, self.projects.state)
        error = next(label for label in self.editor().findChildren(QLabel) if "above zero" in label.text())
        self.assertFalse(error.isHidden())

    def test_the_goal_can_be_undone(self):
        self.show("cat", self.food)
        self.set_new("500")
        self.projects.undo()
        self.assertEqual((), self.goals(self.food))


class TestEditingAGoal(GoalEditorCase):
    def setUp(self):
        super().setUp()
        self.goal = self.give(self.food, "300")
        self.show("cat", self.food)

    def amount_box(self):
        return next(b for b in self.boxes() if b.placeholderText() == "")

    def test_a_new_amount_replaces_the_one_goal_and_keeps_its_id(self):
        box = self.amount_box()
        box.setText("450")
        box.editingFinished.emit()
        flush()                                                    # the change waits for the event loop
        [goal] = self.goals(self.food)
        self.assertEqual((self.goal.id, dec("450")), (goal.id, goal.amount))
        self.assertEqual("Change the limit of Food to $450 a month", self.last_label())

    def test_the_same_amount_changes_nothing_and_sends_nothing(self):
        before = len(self.projects.history())
        with mock.patch("budgie.gui.widgets.goal_editor.apply_or_warn", return_value=True) as apply:
            box = self.amount_box()
            box.editingFinished.emit()
            box.setText("300.00")
            box.editingFinished.emit()
            self.assertEqual(0, apply.call_count)
        self.assertEqual(before, len(self.projects.history()))

    def pick_unit(self, text):
        """Pick a unit in the list of the goal, as a person does."""
        units = self.editor().findChild(QComboBox)
        index = units.findText(text)
        units.setCurrentIndex(index)
        units.activated.emit(index)

    def test_another_unit_changes_the_goal_and_keeps_its_amount_and_id(self):
        self.pick_unit("a week")
        [goal] = self.goals(self.food)
        self.assertEqual((self.goal.id, dec("300"), W), (goal.id, goal.amount, goal.per))
        self.assertEqual("Change the limit of Food to $300 a week", self.last_label())

    def test_the_unit_it_already_has_sends_nothing(self):
        with mock.patch("budgie.gui.widgets.goal_editor.apply_or_warn", return_value=True) as apply:
            self.pick_unit("a month")
            self.assertEqual(0, apply.call_count)

    def test_a_unit_picked_after_an_amount_was_sent_does_not_send_the_old_amount_again(self):
        # The box loses focus as the list is clicked, so the amount goes first and the editor is drawn again at once.
        with mock.patch("budgie.gui.widgets.goal_editor.apply_or_warn", return_value=True) as apply:
            box = self.amount_box()
            box.setText("450")
            box.editingFinished.emit()
            flush()
            self.pick_unit("a week")
            flush()
            self.assertEqual(1, apply.call_count)

    def test_a_unit_that_was_picked_can_be_undone(self):
        self.pick_unit("a year")
        self.projects.undo()
        self.assertEqual(M, self.goals(self.food)[0].per)

    def test_text_that_is_not_an_amount_is_put_back_and_the_goal_stays(self):
        box = self.amount_box()
        box.setText("lots")
        box.editingFinished.emit()
        self.assertEqual("300", box.text())
        self.assertEqual(dec("300"), self.goals(self.food)[0].amount)
        error = next(label for label in self.editor().findChildren(QLabel) if "above zero" in label.text())
        self.assertFalse(error.isHidden())

    def test_the_remove_button_deletes_the_goal(self):
        self.button("Remove this goal").click()
        self.assertEqual((), self.goals(self.food))
        self.assertEqual("Remove the limit of $300 a month on Food", self.last_label())

    def test_an_edit_that_was_sent_is_not_sent_again_when_the_box_then_loses_focus(self):
        # The page draws a new editor at once, so the old one is kept alive here to see what it would do
        with mock.patch("budgie.gui.widgets.goal_editor.apply_or_warn", return_value=True) as apply:
            box = self.amount_box()
            box.setText("999")
            box.editingFinished.emit()
            box.editingFinished.emit()                             # the box loses focus after the Enter
            flush()
            self.assertEqual(1, apply.call_count)

    def test_an_edit_that_the_ledger_refused_can_be_sent_again(self):
        with mock.patch("budgie.gui.widgets.goal_editor.apply_or_warn", return_value=False) as apply:
            box = self.amount_box()
            box.setText("999")
            box.editingFinished.emit()
            flush()                                                # refused: the editor is live again
            box.editingFinished.emit()
            flush()
            self.assertEqual(2, apply.call_count)

    def test_a_goal_on_a_category_that_is_gone_is_refused_with_the_box_and_the_editor_stays_live(self):
        """The ledger refuses as the change runs (the editor still holds the state it was drawn from)."""
        from PyQt5.QtWidgets import QMessageBox
        from budgie.gui.widgets.edits import REFUSED_TITLE
        from budgie.analysis.entries import CategoryView
        state = self.projects.state
        editor = GoalEditor(state, CategoryView(state), self.pay.id)      # drawn from a state that is about to be old
        self.addCleanup(editor.deleteLater)
        box = next(b for b in editor.findChildren(QLineEdit) if b.placeholderText() == "Amount")
        box.setText("500")
        self.projects.apply(lambda s: s.without(self.pay.id), "Delete Employment")
        before, steps = self.projects.state, len(self.projects.history().entries)
        with mock.patch.object(QMessageBox, "warning") as warning:
            box.returnPressed.emit()
        warning.assert_called_once()
        self.assertEqual(REFUSED_TITLE, warning.call_args.args[1])
        self.assertIs(before, self.projects.state)
        self.assertEqual(steps, len(self.projects.history().entries))
        self.assertFalse(editor._settled)

    def click_out_of_the_box(self, apply=None):
        """Type 450 in the box of the goal and leave it with Tab (a click elsewhere takes the same road)."""
        self.window.resize(1300, 900)
        self.window.show()
        self.window._switch_page(self.window._page_index["Categories"])
        flush()
        self.show("cat", self.food)
        flush()
        box = self.amount_box()
        box.setFocus()
        QTest.qWait(50)
        self.assertTrue(box.hasFocus())
        box.selectAll()
        QTest.keyClicks(box, "450")
        QTest.keyClick(box, Qt.Key_Tab)
        if apply is not None:
            # The offscreen platform survives a redraw under the box, so look at when the change runs: not yet, the
            # box is still inside its focus-out event (on Windows the redraw there ends the process)
            self.assertEqual(0, apply.call_count)
        QTest.qWait(50)
        flush()

    def test_a_click_out_of_the_box_changes_the_amount_after_its_focus_out_event(self):
        with mock.patch("budgie.gui.widgets.goal_editor.apply_or_warn", return_value=True) as apply:
            self.click_out_of_the_box(apply)
            self.assertEqual(1, apply.call_count)

    def test_a_click_out_of_the_box_changes_the_amount(self):
        self.click_out_of_the_box()
        [goal] = self.goals(self.food)
        self.assertEqual((self.goal.id, dec("450")), (goal.id, goal.amount))
        self.assertEqual("Change the limit of Food to $450 a month", self.last_label())
