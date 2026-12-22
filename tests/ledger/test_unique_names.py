"""Names the ledger itself keeps unique: an account's name for one owner, a category's name below one parent.

The kernel holds the keys (``AccountRecord``: ``(owner_id, name)``, ``CategoryRecord``: ``(parent_id, name)``, both
through ``casefold_strip``), so every way to write a record is covered at once: ``with_*``, ``LedgerState.load``, the node
API and a change run by a ``Session``. The sentences a person reads are pinned here too.
"""
import dataclasses
import itertools
import random
from unittest import TestCase, mock
from uuid import uuid4

from budgie.graph import Graph
from budgie.ledger.accounts import account_name_taken
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord, name_key
from budgie.ledger.records.person import PersonRecord
from budgie.ledger.state import LedgerState
from budgie.session.session import Session

ANA = PersonRecord(uuid4(), "Ana", "#1D9E75")
BEN = PersonRecord(uuid4(), "Ben", "#7F77DD")


def account(name: str, owner: PersonRecord | None = None) -> AccountRecord:
    return AccountRecord(uuid4(), name, AccountType.CHECKING, owner_id=owner.id if owner else None)


def category(name: str, parent: CategoryRecord | None = None) -> CategoryRecord:
    level = CategoryLevel.One if parent is None else CategoryLevel(parent.level + 1)
    return CategoryRecord(uuid4(), name, level, parent.id if parent else None)


def renamed(record, name: str):
    return dataclasses.replace(record, name=name)


def moved(record: CategoryRecord, parent: CategoryRecord) -> CategoryRecord:
    return CategoryRecord(record.id, record.name, CategoryLevel(parent.level + 1), parent.id, record.description)


class TestAccountNames(TestCase):
    def setUp(self) -> None:
        self.chequing = account("Chequing", ANA)
        self.state = LedgerState().with_persons([ANA, BEN]).with_accounts([self.chequing])

    def refused(self, state: LedgerState, *accounts: AccountRecord) -> str:
        with self.assertRaises(ValueError) as caught:
            state.with_accounts(accounts)
        return str(caught.exception)

    def test_one_owner_cannot_have_two_accounts_of_a_name_in_any_spelling(self):
        for name in ("Chequing", "chequing", "CHEQUING", "  Chequing", "Chequing   ", "\tcHeQuInG \n"):
            with self.subTest(name=name):
                self.assertIn("Ana already has an account called 'Chequing'", self.refused(self.state, account(name, ANA)))

    def test_the_sentence_names_the_owner_and_says_how_the_spelling_differs(self):
        self.assertEqual("Ana already has an account called 'Chequing'", self.refused(self.state, account("Chequing", ANA)))
        self.assertEqual("Ana already has an account called 'Chequing' ('CHEQUING ' is the same name: case and the spaces "
                         "around a name do not count)", self.refused(self.state, account("CHEQUING ", ANA)))

    def test_case_is_folded_not_just_lowered(self):
        state = self.state.with_accounts([account("Straße", BEN)])
        for name in ("STRASSE", "strasse", "Strasse", " straße "):
            with self.subTest(name=name):
                self.assertIn("Ben already has an account called 'Straße'", self.refused(state, account(name, BEN)))

    def test_the_same_name_under_another_owner_is_fine(self):
        state = self.state.with_accounts([account("Chequing", BEN), account("chequing")])
        self.assertEqual(3, len(state.accounts))

    def test_accounts_without_an_owner_are_one_group(self):
        state = self.state.with_accounts([account("Cash")])
        self.assertEqual("There is already a shared account called 'Cash' ('cash ' is the same name: case and the spaces "
                         "around a name do not count)", self.refused(state, account("cash ")))
        self.assertEqual(3, len(state.with_accounts([account("Cash", ANA)]).accounts))   # an owned one is another group

    def test_two_new_accounts_of_one_name_in_one_call_are_refused_with_one_sentence(self):
        message = self.refused(self.state, account("New", BEN), account(" NEW", BEN))
        self.assertEqual("Ben already has an account called 'New' (' NEW' is the same name: case and the spaces "
                         "around a name do not count)", message)         # the one written first holds the name

    def test_a_refusal_leaves_the_state_as_it_was(self):
        before = self.state.accounts
        self.refused(self.state, account("chequing", ANA))
        self.assertIs(before, self.state.accounts)
        again = self.state.with_accounts([account("Savings", ANA)])
        self.assertEqual(2, len(again.accounts))

    def test_an_account_may_be_renamed_to_its_own_name_in_another_case(self):
        state = self.state.with_accounts([renamed(self.chequing, "CHEQUING")])
        self.assertEqual("CHEQUING", state.accounts[self.chequing.id].name)
        self.assertEqual(1, len(state.accounts))

    def test_writing_an_account_again_unchanged_is_not_a_clash(self):
        self.assertIs(self.state, self.state.with_accounts([self.chequing]))

    def test_two_names_can_be_swapped_in_one_call(self):
        one, two = account("One", BEN), account("Two", BEN)
        state = self.state.with_accounts([one, two])
        swapped = state.with_accounts([renamed(one, "Two"), renamed(two, "One")])
        self.assertEqual(("Two", "One"), (swapped.accounts[one.id].name, swapped.accounts[two.id].name))

    def test_a_name_is_freed_by_deleting_its_account(self):
        state = self.state.without_accounts([self.chequing.id])
        self.assertEqual(1, len(state.with_accounts([account("chequing", ANA)]).accounts))

    def test_a_name_is_freed_by_deleting_the_owner_and_by_a_rename(self):
        state = self.state.without_persons([ANA.id]).with_persons([ANA])
        self.assertEqual(1, len(state.with_accounts([account("Chequing", ANA)]).accounts))
        free = self.state.with_accounts([renamed(self.chequing, "Other")])
        self.assertEqual(2, len(free.with_accounts([account("Chequing", ANA)]).accounts))

    def test_giving_an_account_to_an_owner_who_has_the_name_is_refused(self):
        theirs = account("Chequing", BEN)
        state = self.state.with_accounts([theirs])
        change = AccountRecord(theirs.id, theirs.name, theirs.type, owner_id=ANA.id)
        self.assertIn("Ana already has an account called 'Chequing'", self.refused(state, change))
        shared = account("chequing")                    # a shared account taking an owner who has it
        self.assertIn("Ana already has", self.refused(state.with_accounts([shared]),
                                                      AccountRecord(shared.id, shared.name, shared.type, owner_id=ANA.id)))

    def test_a_loaded_file_with_the_clash_is_refused_in_the_same_words(self):
        records = [ANA, self.chequing, account("CHEQUING", ANA)]
        with self.assertRaisesRegex(ValueError, "Ana already has an account called"):
            LedgerState.load(records)

    def test_the_owner_of_a_clash_is_named_when_it_comes_in_the_same_batch(self):
        cleo = PersonRecord(uuid4(), "Cleo", "#000000")
        with self.assertRaisesRegex(ValueError, "Cleo already has an account called 'A'"):
            LedgerState().with_persons([cleo]).with_accounts([account("A", cleo), account("a", cleo)])


class TestAccountNameTaken(TestCase):
    """``account_name_taken`` asks the kernel; it must answer as the scan it replaced did."""

    @staticmethod
    def scan(state: LedgerState, name: str, owner_id, keep=None) -> bool:
        return any(a.owner_id == owner_id and a.id != keep and a.name.strip().casefold() == name.strip().casefold()
                   for a in state.accounts.values())

    def test_it_agrees_with_a_scan_over_many_names_owners_and_keeps(self):
        rng = random.Random(7)
        names = ["Chequing", "chequing", " CHEQUING ", "Straße", "STRASSE", "Cash", "cash", "Visa", ""]
        owners = [ANA, BEN, None]
        state, seen = LedgerState().with_persons([ANA, BEN]), set()
        for owner, name in rng.sample(list(itertools.product(owners, names)), 12):
            key = (owner.id if owner else None, name_key(name))
            if key not in seen:
                seen.add(key)
                state = state.with_accounts([account(name, owner)])
        accounts = list(state.accounts.values())
        for owner, name in itertools.product(owners, names):
            owner_id = owner.id if owner else None
            for keep in (None, *accounts):
                keep_id = keep.id if keep else None
                with self.subTest(owner=owner_id, name=name, keep=keep_id):
                    self.assertEqual(self.scan(state, name, owner_id, keep_id),
                                     account_name_taken(state, name, owner_id, keep=keep_id))

    def test_it_asks_the_kernel_for_the_key_and_does_not_scan(self):
        state = LedgerState().with_accounts([account(f"A{n}") for n in range(50)])
        with mock.patch.object(Graph, "find", autospec=True, side_effect=Graph.find) as find:
            self.assertTrue(account_name_taken(state, "a7", None))
            self.assertFalse(account_name_taken(state, "a77", None))
        self.assertEqual(2, find.call_count)


class TestCategoryNames(TestCase):
    def setUp(self) -> None:
        self.expense, self.income = category("Expense"), category("Income")
        self.food = category("Food", self.expense)
        self.groceries = category("Groceries", self.food)
        self.state = LedgerState().with_categories([self.expense, self.income, self.food, self.groceries])

    def refused(self, state: LedgerState, *records: CategoryRecord) -> str:
        with self.assertRaises(ValueError) as caught:
            state.with_categories(records)
        return str(caught.exception)

    def test_siblings_cannot_share_a_name_in_any_spelling(self):
        for name in ("Food", "food", "FOOD", " Food ", "fOOd\t"):
            with self.subTest(name=name):
                self.assertIn("'Expense' already has a category called 'Food'", self.refused(self.state, category(name, self.expense)))

    def test_the_sentence_names_the_parent_by_its_path(self):
        self.assertEqual("'Expense > Food' already has a subcategory called 'Groceries'",
                         self.refused(self.state, category("Groceries", self.food)))
        self.assertEqual("'Expense > Food' already has a subcategory called 'Groceries' ('GROCERIES ' is the same name: "
                         "case and the spaces around a name do not count)",
                         self.refused(self.state, category("GROCERIES ", self.food)))

    def test_case_is_folded_not_just_lowered(self):
        state = self.state.with_categories([category("Straße", self.food)])
        for name in ("STRASSE", "strasse", " Strasse"):
            with self.subTest(name=name):
                self.assertIn("'Expense > Food' already has a subcategory called 'Straße'", self.refused(state, category(name, self.food)))

    def test_the_same_name_below_another_parent_is_fine(self):
        other = category("Fun", self.expense)
        state = self.state.with_categories([other, category("Groceries", other), category("food", self.income)])
        self.assertEqual(7, len(state.categories))

    def test_two_roots_cannot_be_of_one_kind_and_say_so(self):
        self.assertEqual("There is already a level-One category called 'Expense'", self.refused(self.state, category("Expense")))
        with self.assertRaisesRegex(ValueError, "There is already a level-One category called 'Income'"):
            LedgerState().with_categories([category("Income"), category("Income")])

    def test_a_root_in_another_case_is_still_not_a_kind(self):
        with self.assertRaisesRegex(ValueError, "level-One category is one of"):
            LedgerState().with_categories([category("expense")])
        # With the kind already there the clash is what is said, and it names the spelling that is held.
        self.assertIn("There is already a level-One category called 'Expense' ('expense' is the same name",
                      self.refused(self.state, category("expense")))

    def test_two_new_siblings_of_one_name_in_one_call_are_refused_with_one_sentence(self):
        message = self.refused(self.state, category("Rent", self.expense), category("rent ", self.expense))
        self.assertEqual("'Expense' already has a category called 'Rent' ('rent ' is the same name: case and the spaces "
                         "around a name do not count)", message)         # the one written first holds the name

    def test_a_category_may_be_renamed_to_its_own_name_in_another_case(self):
        state = self.state.with_categories([renamed(self.food, "FOOD")])
        self.assertEqual("FOOD", state.categories[self.food.id].name)
        self.assertEqual(4, len(state.categories))

    def test_two_sibling_names_can_be_swapped_in_one_call(self):
        one, two = category("One", self.expense), category("Two", self.expense)
        state = self.state.with_categories([one, two])
        swapped = state.with_categories([renamed(one, "Two"), renamed(two, "One")])
        self.assertEqual(("Two", "One"), (swapped.categories[one.id].name, swapped.categories[two.id].name))

    def test_a_rename_into_a_sibling_is_refused(self):
        rent = category("Rent", self.expense)
        state = self.state.with_categories([rent])
        self.assertIn("'Expense' already has a category called 'Food'", self.refused(state, renamed(rent, "food")))

    def test_a_name_is_freed_by_deleting_the_category_or_a_branch_above_it(self):
        gone = self.state.without_categories([self.groceries.id])
        self.assertEqual(4, len(gone.with_categories([category("groceries", self.food)]).categories))
        branch = self.state.without_categories([self.food.id])       # the whole subtree goes
        self.assertEqual(3, len(branch.with_categories([category("FOOD", self.expense), ]).categories))

    def test_moving_a_category_below_a_parent_that_has_its_name_is_refused(self):
        other = category("Fun", self.expense)
        twin = category("groceries", other)
        state = self.state.with_categories([other, twin])
        message = self.refused(state, moved(twin, self.food))
        self.assertIn("'Expense > Food' already has a subcategory called 'Groceries'", message)

    def test_a_loaded_file_with_the_clash_is_refused_in_the_same_words(self):
        with self.assertRaisesRegex(ValueError, "'Expense' already has a category called"):
            LedgerState.load([self.expense, self.food, category("FOOD", self.expense)])


class TestNodeApi(TestCase):
    """The node API builds changes; a clash is refused when the change runs, and the session carries on."""

    def setUp(self) -> None:
        self.session = Session(LedgerState())
        self.session.apply(self.session.ledger.persons.add("Ana"), "Add Ana")
        self.ana = self.session.ledger.persons.by_name("Ana")
        self.session.apply(self.session.ledger.accounts.add("Chequing", AccountType.CHECKING, self.ana), "Add chequing")
        self.session.apply(self.session.ledger.categories.add("Expense"), "Add Expense")
        self.expense = self.session.ledger.categories.roots[0]
        self.session.apply(self.expense.add_child("Food"), "Add Food")

    def test_adding_an_account_with_a_taken_name_is_refused_and_the_session_stays_usable(self):
        before = self.session.state
        with self.assertRaisesRegex(ValueError, "Ana already has an account called 'Chequing'"):
            self.session.apply(self.session.ledger.accounts.add(" CHEQUING", AccountType.CASH, self.ana), "Add")
        self.assertIs(before, self.session.state)
        self.session.apply(self.session.ledger.accounts.add("Cash", AccountType.CASH, self.ana), "Add cash")
        self.assertEqual(2, len(self.session.state.accounts))

    def test_the_same_account_name_for_another_owner_or_for_none_is_fine(self):
        self.session.apply(self.session.ledger.accounts.add("Chequing", AccountType.CHECKING), "Add shared")
        self.assertEqual(2, len(self.session.state.accounts))

    def test_renaming_an_account_to_a_taken_name_is_refused_but_to_its_own_name_in_another_case_is_not(self):
        self.session.apply(self.session.ledger.accounts.add("Cash", AccountType.CASH, self.ana), "Add cash")
        cash = self.session.ledger.accounts.by_name("Cash")
        chequing = self.session.ledger.accounts.by_name("Chequing")
        with self.assertRaisesRegex(ValueError, "Ana already has an account called 'Chequing'"):
            self.session.apply(cash.rename("chequing"), "Rename")
        self.session.apply(chequing.rename("CHEQUING"), "Rename")
        self.assertEqual("CHEQUING", self.session.state.accounts[chequing.id].name)

    def test_adding_a_subcategory_with_a_taken_name_is_refused_and_the_session_stays_usable(self):
        before = self.session.state
        food = self.session.ledger.categories.by_path("Expense > Food")
        with self.assertRaisesRegex(ValueError, "'Expense' already has a category called 'Food'"):
            self.session.apply(self.expense.add_child("food"), "Add")
        self.assertIs(before, self.session.state)
        self.session.apply(food.add_child("Coffee"), "Add coffee")
        self.assertEqual(3, len(self.session.state.categories))

    def test_adding_a_root_of_a_kind_the_ledger_has_is_refused_at_once_in_the_same_words(self):
        with self.assertRaisesRegex(ValueError, "There is already a level-One category called 'Expense'"):
            self.session.ledger.categories.add("  expense")

    def test_renaming_a_category_to_a_sibling_is_refused_but_to_its_own_name_in_another_case_is_not(self):
        self.session.apply(self.expense.add_child("Rent"), "Add rent")
        rent = self.session.ledger.categories.by_path("Expense > Rent")
        food = self.session.ledger.categories.by_path("Expense > Food")
        with self.assertRaisesRegex(ValueError, "already has a category called 'Food'"):
            self.session.apply(rent.rename("FOOD"), "Rename")
        self.session.apply(food.rename("FOOD"), "Rename")
        self.assertEqual("FOOD", self.session.state.categories[food.id].name)

    def test_a_refused_rename_is_not_in_the_history(self):
        steps = len(self.session.history().entries)
        with self.assertRaises(ValueError):
            self.session.apply(self.expense.add_child("food"), "Add")
        self.assertEqual(steps, len(self.session.history().entries))
