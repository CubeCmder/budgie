"""Every kind of edit of every page, driven through the real page: its label in the history, the ledger afterwards, and
what a person sees when the edit is refused (the box, and nothing changed).

A page edits only through ``apply_or_warn`` and the commands of ``budgie.app.commands``; the dialogs that ask for the
values are stood in for (``exec_`` returns ``Accepted`` and ``values`` gives what the person would have typed), the
pages' own methods do the rest. The words of the labels are pinned in ``tests/app/test_commands.py``; here they are
read back from the history to prove that the page sent the right command with the right facts.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pytest

from budgie.app import commands
from budgie.gui.widgets.edits import REFUSED_TITLE
from budgie.ledger.grouping import members_of
from budgie.ledger.ids import Id
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord, CategoryType
from budgie.ledger.records.person import PersonRecord
from budgie.ledger.records.rules import KeywordSpec, RuleBody
from tests.gui.test_gui_smoke import HAVE_QT, GuiCase, flush

pytestmark = pytest.mark.integration

if HAVE_QT:
    from PyQt5.QtWidgets import QDialog, QLineEdit, QMessageBox

    from budgie.gui.dialogs.category_dialogs import NewCategoryDialog
    from budgie.gui.dialogs.rule_editor import RuleEditorDialog
    from budgie.gui.dialogs.transaction_editor import TransactionEditor
    from budgie.gui.pages.accounts_page import AccountDialog, PersonDialog
    from budgie.gui.widgets.menus import ShadowLessQMenu


def find_action(menu, text):
    """The action called ``text`` in a menu or in any of its submenus."""
    for action in menu.actions():
        if action.text() == text:
            return action
        if action.menu() is not None:
            found = find_action(action.menu(), text)
            if found is not None:
                return found
    return None


@contextmanager
def picked(text):
    """Stand in for the context menu: it returns the action called ``text`` (``None`` if there is none)."""
    with patch.object(ShadowLessQMenu, "exec_", lambda menu, *_a: find_action(menu, text)):
        yield


@contextmanager
def picked_data(index):
    """Stand in for a menu of choices: it returns its ``index``-th action."""
    with patch.object(ShadowLessQMenu, "exec_", lambda menu, *_a: menu.actions()[index]):
        yield


@contextmanager
def refusal_box():
    """Catch the box of a refusal: yields the mock of ``QMessageBox.warning``."""
    with patch.object(QMessageBox, "warning") as warning:
        yield warning


@contextmanager
def answering(button):
    """Answer every question of ``QMessageBox.question`` with ``button``."""
    with patch.object(QMessageBox, "question", return_value=button) as question:
        yield question


class PageCase(GuiCase):
    """A seeded project (Alex with Main; Food > Coffee, Employment; the statement of four lines) and shorthands."""

    def setUp(self):
        super().setUp()
        self.seed()

    @property
    def state(self):
        return self.projects.state

    @property
    def label(self):
        return self.projects.history().current.label

    @property
    def steps(self):
        return len(self.projects.history().entries)

    def assert_refused(self, warning, before, steps, mentions=""):
        """A box with the title of refusals was shown, the ledger is as it was and no step was added."""
        warning.assert_called_once()
        self.assertEqual(REFUSED_TITLE, warning.call_args.args[1])
        self.assertIn(mentions, warning.call_args.args[2])
        self.assertIs(before, self.state)
        self.assertEqual(steps, self.steps)

    def entry(self, description):
        return next(r for r in self.page("Transactions")._all_rows if r.txn.description == description)


class TestAccountsPageEdits(PageCase):
    def setUp(self):
        super().setUp()
        self.page_ = self.page("Accounts & Persons")

    def add_person(self, name):
        with patch.object(PersonDialog, "exec_", return_value=QDialog.Accepted), \
                patch.object(PersonDialog, "name", return_value=name):
            self.page_._add_person()

    def test_add_a_person_takes_the_next_colour_of_the_palette(self):
        self.add_person("Sam")
        sam = next(p for p in self.state.persons.values() if p.name == "Sam")
        self.assertEqual("Add person Sam", self.label)
        self.assertNotEqual(self.person.color, sam.color)

    def test_rename_a_person(self):
        with patch.object(PersonDialog, "exec_", return_value=QDialog.Accepted), \
                patch.object(PersonDialog, "name", return_value="Alexis"):
            self.page_._rename_person(self.person)
        self.assertEqual("Alexis", self.state.persons[self.person.id].name)
        self.assertEqual("Rename Alex to Alexis", self.label)

    def test_renaming_to_the_name_of_another_person_is_refused_with_the_box(self):
        self.add_person("Sam")
        before, steps = self.state, self.steps
        with patch.object(PersonDialog, "exec_", return_value=QDialog.Accepted), \
                patch.object(PersonDialog, "name", return_value="sam"), refusal_box() as warning:
            self.page_._rename_person(self.person)
        self.assert_refused(warning, before, steps, "Sam")

    def test_delete_a_person_who_owns_nothing_after_the_question(self):
        self.add_person("Sam")
        sam = next(p for p in self.state.persons.values() if p.name == "Sam")
        with answering(QMessageBox.Yes) as question:
            self.page_._delete_person(sam)
        question.assert_called_once()
        self.assertNotIn(sam.id, self.state.persons)
        self.assertEqual("Delete person Sam", self.label)

    def test_declining_the_question_deletes_nobody(self):
        self.add_person("Sam")
        sam = next(p for p in self.state.persons.values() if p.name == "Sam")
        before, steps = self.state, self.steps
        with answering(QMessageBox.No):
            self.page_._delete_person(sam)
        self.assertIs(before, self.state)
        self.assertEqual(steps, self.steps)

    def test_a_person_who_owns_accounts_is_refused_before_any_question_is_asked(self):
        before, steps = self.state, self.steps
        with answering(QMessageBox.Yes) as question, refusal_box() as warning:
            self.page_._delete_person(self.person)
        question.assert_not_called()
        self.assert_refused(warning, before, steps, "still owns 1 account")
        self.assertIn(self.person.id, self.state.persons)

    def account_values(self, **change):
        values = {"name": "Savings", "type": AccountType.SAVINGS, "institution": "Bank", "owner_id": self.person.id,
                  "sign": None}
        return {**values, **change}

    def test_add_an_account(self):
        with patch.object(AccountDialog, "exec_", return_value=QDialog.Accepted), \
                patch.object(AccountDialog, "values", return_value=self.account_values()):
            self.page_._add_account(None)
        made = next(a for a in self.state.accounts.values() if a.name == "Savings")
        self.assertEqual((self.person.id, "Bank", AccountType.SAVINGS), (made.owner_id, made.institution, made.type))
        self.assertEqual("Add account Savings", self.label)

    def test_edit_an_account(self):
        values = self.account_values(name="Everyday", type=AccountType.CHECKING, institution="Credit union")
        with patch.object(AccountDialog, "exec_", return_value=QDialog.Accepted), \
                patch.object(AccountDialog, "values", return_value=values):
            self.page_._edit_account(self.account)
        edited = self.state.accounts[self.account.id]
        self.assertEqual(("Everyday", "Credit union"), (edited.name, edited.institution))
        self.assertEqual("Edit account Everyday", self.label)

    def test_editing_an_account_to_a_taken_name_is_refused_with_the_box(self):
        other = AccountRecord(uuid4(), "Other", AccountType.CASH, owner_id=self.person.id)
        self.projects.apply(lambda s: s.with_(other), "Seed another")
        before, steps = self.state, self.steps
        with patch.object(AccountDialog, "exec_", return_value=QDialog.Accepted), \
                patch.object(AccountDialog, "values", return_value=self.account_values(name=" other")), \
                refusal_box() as warning:
            self.page_._edit_account(self.account)
        self.assert_refused(warning, before, steps, "Alex already has an account")

    def test_assign_an_account_to_a_person(self):
        sam = PersonRecord(uuid4(), "Sam", "#7F77DD")
        self.projects.apply(lambda s: s.with_(sam), "Seed Sam")
        with picked_data(0):                    # the persons are listed by name: Alex, Sam
            self.page_._assign_account(self.account)
        self.assertEqual(self.person.id, self.state.accounts[self.account.id].owner_id)     # Alex: no change
        with picked_data(1):
            self.page_._assign_account(self.account)
        self.assertEqual(sam.id, self.state.accounts[self.account.id].owner_id)
        self.assertEqual("Assign Main to Sam", self.label)

    def test_assigning_to_a_person_who_has_that_name_is_refused_with_the_box(self):
        sam = PersonRecord(uuid4(), "Sam", "#7F77DD")
        theirs = AccountRecord(uuid4(), "main", AccountType.CASH, owner_id=sam.id)
        self.projects.apply(lambda s: s.with_(sam, theirs), "Seed Sam")
        before, steps = self.state, self.steps
        with picked_data(1), refusal_box() as warning:
            self.page_._assign_account(self.account)
        self.assert_refused(warning, before, steps, "Sam already has an")

    def test_delete_an_account_takes_its_transactions(self):
        with answering(QMessageBox.Yes):
            self.page_._delete_account(self.account)
        self.assertEqual(({}, {}), (dict(self.state.accounts), dict(self.state.transactions)))
        self.assertEqual("Delete account Main", self.label)


class TestTransactionsPageEdits(PageCase):
    def setUp(self):
        super().setUp()
        self.page_ = self.page("Transactions")

    def edited(self, **change):
        """What the transaction editor gives: the account, a date, an amount (a float), three texts."""
        values = {"account": self.account, "date": datetime(2026, 2, 3, tzinfo=timezone.utc), "amount": -12.5,
                  "description": "NEW SHOP", "merchant": "Shop", "notes": "n"}
        return tuple({**values, **change}.values())

    def test_a_new_transaction(self):
        with patch.object(TransactionEditor, "exec_", return_value=QDialog.Accepted), \
                patch.object(TransactionEditor, "values", return_value=self.edited()):
            self.page_._new_transaction()
        made = next(t for t in self.state.transactions.values() if t.description == "NEW SHOP")
        self.assertEqual((Decimal("-12.5"), "Shop", "n", self.account.id),
                         (made.amount, made.merchant, made.notes, made.account_id))
        self.assertEqual("Add transaction NEW SHOP", self.label)
        self.assertNotIn(made.id, self.state.categorizations)

    def test_edit_a_transaction_keeps_its_bank_id_and_category(self):
        entry = self.entry("IGA EXTRA")
        self.projects.apply(commands.categorize(self.state, [entry.id], self.coffee.id))
        with patch.object(TransactionEditor, "exec_", return_value=QDialog.Accepted), \
                patch.object(TransactionEditor, "values", return_value=self.edited(description="IGA", amount=-31.0)):
            self.page_._edit_transaction(entry)
        edited = self.state.transactions[entry.id]
        self.assertEqual(("IGA", Decimal("-31.0"), entry.txn.external_id), (edited.description, edited.amount,
                                                                              entry.txn.external_id))
        self.assertIn(entry.id, self.state.categorizations)
        self.assertEqual("Edit transaction IGA", self.label)

    def test_a_transaction_of_an_account_that_is_gone_is_refused_with_the_box(self):
        ghost = AccountRecord(uuid4(), "Ghost", AccountType.CASH)
        before, steps = self.state, self.steps
        with patch.object(TransactionEditor, "exec_", return_value=QDialog.Accepted), \
                patch.object(TransactionEditor, "values", return_value=self.edited(account=ghost)), refusal_box() as warning:
            self.page_._new_transaction()
        warning.assert_called_once()
        self.assertEqual(REFUSED_TITLE, warning.call_args.args[1])
        self.assertIs(before, self.state)
        self.assertEqual(steps, self.steps)

    def test_categorize_with_the_picker_and_clear_it(self):
        entry = self.entry("IGA EXTRA")
        self.page_._picker_pending = [entry.id]
        self.page_._on_picker_chosen(self.coffee.id)
        self.assertEqual("Categorize 1 transaction(s) as Coffee", self.label)
        self.assertTrue(self.state.categorizations[entry.id].source.is_manual)
        self.page_._picker_pending = [entry.id]
        self.page_._on_picker_chosen(None)
        self.assertEqual("Clear category of 1 transaction(s)", self.label)
        self.assertNotIn(entry.id, self.state.categorizations)
        self.assertIn(entry.id, self.state.transactions)

    def test_a_category_that_is_gone_is_refused_with_the_box_and_nothing_is_filed(self):
        entry = self.entry("IGA EXTRA")
        before, steps = self.state, self.steps
        self.page_._picker_pending = [entry.id]
        with refusal_box() as warning:
            self.page_._on_picker_chosen(Id.new(CategoryRecord))
        self.assert_refused(warning, before, steps, "no longer exists")

    def test_the_context_menu_clears_the_category_of_the_selection(self):
        rows = [self.entry("IGA EXTRA"), self.entry("MYSTERY SHOP")]
        self.projects.apply(commands.categorize(self.state, [r.id for r in rows], self.coffee.id))
        self.page_._selected_ids = {r.id for r in rows}
        with picked("Clear Category"):
            self.page_._show_context_menu(None)
        self.assertEqual("Clear category of 2 transaction(s)", self.label)
        self.assertEqual(0, len(self.state.categorizations))

    def test_the_context_menu_deletes_the_selection_after_the_question(self):
        rows = [self.entry("IGA EXTRA"), self.entry("MYSTERY SHOP")]
        self.page_._selected_ids = {r.id for r in rows}
        with picked("Delete 2 Item(s)"), answering(QMessageBox.Yes):
            self.page_._show_context_menu(None)
        self.assertEqual(2, len(self.state.transactions))
        self.assertEqual("Delete 2 transaction(s)", self.label)
        self.assertEqual(set(), self.page_._selected_ids)

    def test_the_context_menu_adds_to_and_removes_from_a_group(self):
        self.projects.apply(commands.add_group("Trip", None))
        group = next(g for g in self.state.groups.values() if g.name == "Trip")
        rows = [self.entry("IGA EXTRA"), self.entry("MYSTERY SHOP")]
        self.page_._selected_ids = {r.id for r in rows}
        with picked("Trip"):
            self.page_._show_context_menu(None)
        self.assertEqual("Add 2 transaction(s) to Trip", self.label)
        self.assertEqual({r.id for r in rows}, set(members_of(self.state, group.id)))
        flush()
        self.page_._selected_ids = {rows[0].id}
        with picked("Trip"):          # the item of "Remove from group" is the only one called Trip once the rows are in it
            self.page_._apply_group_action(("remove", group), [rows[0]])
        self.assertEqual("Remove 1 transaction(s) from Trip", self.label)
        self.assertEqual({rows[1].id}, set(members_of(self.state, group.id)))

    def test_adding_to_a_group_that_is_gone_is_refused_with_the_box(self):
        self.projects.apply(commands.add_group("Trip", None))
        group = next(g for g in self.state.groups.values() if g.name == "Trip")
        self.projects.apply(commands.delete_group(self.state, group.id))
        before, steps = self.state, self.steps
        with refusal_box() as warning:
            self.page_._apply_group_action(("add", group), [self.entry("IGA EXTRA")])
        self.assert_refused(warning, before, steps, "no longer exists")


class TestCategoriesPageEdits(PageCase):
    def setUp(self):
        super().setUp()
        self.page_ = self.page("Categories")
        self.detail = self.page_._detail

    def new_category(self, cat_type, name):
        with patch.object(NewCategoryDialog, "exec_", return_value=QDialog.Accepted), \
                patch.object(NewCategoryDialog, "values", return_value=(cat_type, name)):
            self.page_._new_category()

    def test_a_new_category_becomes_the_selection(self):
        self.new_category(CategoryType.Expense, "Transport")
        made = next(c for c in self.state.categories.values() if c.name == "Transport")
        self.assertEqual(("cat", made.id), self.page_._selection)
        self.assertEqual((CategoryLevel.Two, self.expense.id), (self.state.level_of(made.id), made.parent_id))
        self.assertEqual("Add category Transport", self.label)

    def test_the_first_category_of_a_type_makes_the_root_too(self):
        self.steps_before = self.steps
        self.new_category(CategoryType.Savings, "TFSA")
        roots = [c.name for c in self.state.categories.values() if self.state.level_of(c.id) == CategoryLevel.One]
        self.assertIn("Savings", roots)
        self.assertEqual(1, self.steps - self.steps_before)                    # the root and the category: one step
        self.assertEqual("Add category TFSA", self.label)

    def test_a_category_name_that_is_taken_is_refused_with_the_box_and_the_selection_is_kept(self):
        self.page_._select(("cat", self.pay.id))
        before, steps = self.state, self.steps
        with refusal_box() as warning:
            self.new_category(CategoryType.Expense, " FOOD ")
        self.assert_refused(warning, before, steps, "Food")
        self.assertEqual(("cat", self.pay.id), self.page_._selection)

    def test_a_composite_rule_is_added_with_its_limits(self):
        body = RuleBody(KeywordSpec("starbucks"), confidence=90.0, priority=3)
        with patch.object(RuleEditorDialog, "exec_", return_value=QDialog.Accepted), \
                patch.object(RuleEditorDialog, "built_rule", return_value=body):
            self.detail._add_composite_rule(self.coffee)
        rule = next(r for r in self.state.rules.values() if r.spec == KeywordSpec("starbucks"))
        self.assertEqual((self.coffee.id, 90.0, 3), (rule.category_id, rule.confidence, rule.priority))
        self.assertTrue(self.label.startswith("Add rule ") and self.label.endswith(" to Coffee"))

    def test_remove_a_rule(self):
        self.detail._remove_rule(self.rule)
        self.assertNotIn(self.rule.id, self.state.rules)
        self.assertTrue(self.label.startswith("Remove rule "))

    def test_removing_a_rule_that_is_gone_is_refused_with_the_box(self):
        self.projects.apply(commands.remove_rule(self.state, self.rule.id))
        before, steps = self.state, self.steps
        with refusal_box() as warning:
            self.detail._remove_rule(self.rule)
        warning.assert_called_once()
        self.assertEqual(REFUSED_TITLE, warning.call_args.args[1])
        self.assertIs(before, self.state)
        self.assertEqual(steps, self.steps)

    def test_a_rename_to_a_sibling_name_is_refused_with_the_box_and_the_editor_is_drawn_again(self):
        self.projects.apply(commands.add_subcategory(self.food.id, "Bakery"))
        self.page_._select(("cat", self.food.id))
        before, steps = self.state, self.steps
        with refusal_box() as warning, patch.object(self.detail, "rebuild", wraps=self.detail.rebuild) as rebuild:
            self.detail._rename(self.state.categories[self.coffee.id], " bakery")
        self.assert_refused(warning, before, steps, "Bakery")
        rebuild.assert_called_once()

    def test_move_a_subcategory_below_another_category(self):
        groups = {g.name: i for i, g in enumerate(g for g in self.detail._view.groups() if g.id != self.food.id)}
        index = groups["Employment"]
        with picked_data(index):
            self.detail._move_subcategory(self.coffee)
        # Employment is a level-Two category under Income: the moved subcategory keeps its level and its id
        self.assertEqual(self.pay.id, self.state.categories[self.coffee.id].parent_id)
        self.assertEqual("Move Coffee to Employment", self.label)
        self.assertIn(self.rule.id, self.state.rules)

    def test_moving_where_the_name_is_taken_is_refused_with_the_box(self):
        self.projects.apply(commands.add_subcategory(self.pay.id, "coffee"))
        before, steps = self.state, self.steps
        groups = [g for g in self.detail._view.groups() if g.id != self.food.id]
        index = next(i for i, g in enumerate(groups) if g.id == self.pay.id)
        with picked_data(index), refusal_box() as warning:
            self.detail._move_subcategory(self.coffee)
        self.assert_refused(warning, before, steps, "coffee")

    def test_a_subcategory_name_that_is_taken_is_refused_with_the_box_and_the_selection_is_kept(self):
        self.page_._select(("cat", self.food.id))
        self.detail._start_add_sub()
        name = next(e for e in self.detail.findChildren(QLineEdit) if e.placeholderText() == "Subcategory name…")
        name.setText("COFFEE")
        before, steps = self.state, self.steps
        with refusal_box() as warning:
            name.returnPressed.emit()
        self.assert_refused(warning, before, steps, "Coffee")
        self.assertEqual(("cat", self.food.id), self.page_._selection)

    def test_delete_a_category_labels_it_with_its_noun(self):
        self.page_._select(("sub", self.coffee.id))
        with answering(QMessageBox.Yes):
            self.detail._delete_category_record(self.coffee)
        self.assertEqual("Delete subcategory Coffee", self.label)
        self.page_._select(("cat", self.food.id))
        with answering(QMessageBox.Yes):
            self.detail._delete_category_record(self.state.categories[self.food.id])
        self.assertEqual("Delete category Food", self.label)


class TestTheLabelsOfThePreviewedEdits(PageCase):
    """The edits that a person sees before they are made: the label is the command's, not the dialog's."""

    def test_the_auto_categorize_is_labelled_by_its_command(self):
        from budgie.gui.dialogs.categorize_preview import CategorizePreviewDialog, auto_categorize
        with patch.object(CategorizePreviewDialog, "exec_", return_value=QDialog.Accepted):
            task = auto_categorize(self.window)
            self.assertIsNotNone(task)
            import time
            from PyQt5.QtWidgets import QApplication
            end = time.monotonic() + 5
            while task.status.active and time.monotonic() < end:
                QApplication.processEvents()
        self.assertEqual("Auto-categorize", self.label)

    def test_an_update_of_the_categories_is_labelled_update_and_an_import_import(self):
        import json
        from budgie.gui.dialogs.category_dialogs import ImportCategoriesDialog
        path = f"{self.folder.name}/tree.json"
        tree = {"Expense": {"subs": {"Food": {"subs": {"Coffee": {"description": "Coffee shops"}}}}}}
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(tree, handle)

        def run(updating, tree_path):
            def accept(dialog):
                dialog._update_existing.setChecked(updating)
                dialog._path.setText(tree_path)
                dialog._update_preview()
                return QDialog.Accepted
            with patch.object(ImportCategoriesDialog, "exec_", accept):
                self.page("Categories")._import_json()

        run(True, path)
        self.assertEqual("Update categories", self.label)
        self.assertEqual("Coffee shops", self.state.categories[self.coffee.id].description)
        added = f"{self.folder.name}/more.json"
        with open(added, "w", encoding="utf-8") as handle:
            json.dump({"Expense": {"subs": {"Pets": {}}}}, handle)
        run(False, added)
        self.assertEqual("Import categories", self.label)
        self.assertIn("Pets", {c.name for c in self.state.categories.values()})

    def test_an_import_is_labelled_with_the_name_of_its_file(self):
        self.assertEqual("Import", self.label)            # the seed applied its plan under its own label (a test's)
        from budgie.gui.dialogs.import_wizard import ImportWizard
        from budgie.gui.logic.import_flow import build_preview
        from budgie.readers.parsed import ColumnMapping
        second = f"{self.folder.name}/march.csv"
        with open(second, "w", encoding="utf-8") as handle:
            handle.write("Date,Description,Amount,Merchant\n2026-03-02,NEW LINE,-1.00,\n")
        wizard = ImportWizard(path=second)
        self.addCleanup(wizard.deleteLater)
        layout = ColumnMapping(date="Date", amount="Amount", description="Description", merchant="Merchant")
        wizard._preview = build_preview(self.state, self.account.id, second, layout)
        wizard._run_checks = []
        wizard._path = Path(second)
        with patch.object(wizard, "_save_mapping"), patch.object(wizard, "accept"):
            wizard._run_import()
        self.assertEqual("Import march.csv", self.label)
        self.assertEqual(1, wizard.imported_count)

    def test_an_import_that_fails_is_told_in_its_own_box_and_changes_nothing(self):
        from budgie.gui.dialogs.import_wizard import ImportWizard
        from budgie.gui.logic.import_flow import build_preview
        from budgie.readers.parsed import ColumnMapping
        second = f"{self.folder.name}/march.csv"
        with open(second, "w", encoding="utf-8") as handle:
            handle.write("Date,Description,Amount,Merchant\n2026-03-02,NEW LINE,-1.00,\n")
        wizard = ImportWizard(path=second)
        self.addCleanup(wizard.deleteLater)
        layout = ColumnMapping(date="Date", amount="Amount", description="Description", merchant="Merchant")
        wizard._preview = build_preview(self.state, self.account.id, second, layout)
        wizard._run_checks = []
        wizard._path = Path(second)
        before, steps = self.state, self.steps
        with patch.object(commands, "apply_import", side_effect=ValueError("boom")), refusal_box() as warning:
            wizard._run_import()
        self.assertEqual("Import failed", warning.call_args.args[1])
        self.assertIs(before, self.state)
        self.assertEqual(steps, self.steps)


class TestAuditPageEdits(PageCase):
    def test_the_fixes_are_labelled_with_the_accounts_they_remove_from(self):
        from budgie.gui.pages.audit_page import AuditPage
        copy = AccountRecord(uuid4(), "Copy", AccountType.CASH, owner_id=self.person.id)
        lines = [r.txn for r in self.page("Transactions")._all_rows]
        from dataclasses import replace
        twins = [replace(t, id=Id.new(type(t)), account_id=copy.id) for t in lines]
        self.projects.apply(lambda s: s.with_(copy, *twins), "Seed copies")
        audit = self.page("Audit")
        flush()
        self.assertIsInstance(audit, AuditPage)
        (pair,) = audit._pairs
        self.assertTrue(audit.remove_copies(pair, self.account.id))
        self.assertEqual("Remove 4 duplicate line(s) from Copy (Alex)", self.label)
        self.assertEqual(4, len(self.state.transactions))
