"""``LedgerState.with_``, ``without`` and ``edit``: the one write path, and what its older spellings still do.

Each method is one kernel commit; an untouched store stays the same object; a plain id or a record handed to a delete
is a ``TypeError``; and the one trap, that a categorization has an id of its own, is held here.
"""
import dataclasses
from datetime import datetime, timezone
from decimal import Decimal
from unittest import TestCase
from uuid import UUID, uuid4

from budgie.ledger.goals import goals_on_category, set_category_goal
from budgie.ledger.grouping import create_group_with
from budgie.ledger.ids import Id
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord
from budgie.ledger.records.categorization import Categorization, CategorizationSource
from budgie.ledger.records.goals import GoalRecord, GoalUnit
from budgie.ledger.records.groups import GroupRecord, MembershipRecord
from budgie.ledger.records.person import PersonRecord
from budgie.ledger.records.rules import RegexSpec, RuleRecord
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.refusals import LedgerMisused
from budgie.ledger.state import LedgerState

STORES = ("persons", "accounts", "transactions", "categories", "categorizations", "rules", "groups", "memberships",
          "goals")


def made_in_one_commit(before: LedgerState, after: LedgerState) -> bool:
    """Whether ``after`` is exactly one kernel commit away from ``before``."""
    made = after.graph._made
    return made is not None and made[0]() is before.graph


def contents(state: LedgerState) -> dict[str, dict]:
    """Every store of a state as plain dicts, to compare two states by what they hold."""
    return {name: dict(getattr(state, name)) for name in STORES}


class Ledger(TestCase):
    """Pat with a Main account, two transactions (the first categorized under Food by a rule), a group and a goal."""

    def setUp(self) -> None:
        self.pat = PersonRecord(Id.new(PersonRecord), "Pat", "#123456")
        self.account = AccountRecord(Id.new(AccountRecord), "Main", AccountType.CHECKING, owner_id=self.pat.id)
        self.other = AccountRecord(Id.new(AccountRecord), "Other", AccountType.CHECKING, owner_id=self.pat.id)
        when = datetime(2026, 1, 5, tzinfo=timezone.utc)
        self.t1 = TransactionRecord(Id.new(TransactionRecord), self.account.id, when, Decimal("-5"), "one")
        self.t2 = TransactionRecord(Id.new(TransactionRecord), self.account.id, when, Decimal("-6"), "two")
        self.expense = CategoryRecord(Id.new(CategoryRecord), "Expense", CategoryLevel.One)
        self.food = CategoryRecord(Id.new(CategoryRecord), "Food", CategoryLevel.Two, self.expense.id)
        self.rule = RuleRecord(Id.new(RuleRecord), self.food.id, RegexSpec("one"))
        self.filed = Categorization(self.food.id, CategorizationSource.AUTO_REGEX, 90.0, "one", self.rule.id)
        self.group = GroupRecord(Id.new(GroupRecord), "Trip")
        self.member = MembershipRecord(self.group.id, self.t1.id)
        self.goal = GoalRecord(Id.new(GoalRecord), Decimal(100), category_id=self.food.id, per=GoalUnit.MONTH)
        self.state = LedgerState().with_(
            self.pat, self.account, self.other, self.t1, self.t2, self.expense, self.food, self.rule,
            self.filed.for_transaction(self.t1.id), self.group, self.member, self.goal)


class TestWith(Ledger):
    def test_records_of_every_type_go_in_as_one_commit(self):
        again = LedgerState()
        state = again.with_(self.pat, self.account, self.t1, self.expense, self.food, self.rule,
                            self.filed.for_transaction(self.t1.id), self.group, self.member, self.goal)
        self.assertTrue(made_in_one_commit(again, state))
        self.assertEqual({self.t1.id}, set(state.transactions))
        self.assertEqual(1, len(state.categorizations))

    def test_the_order_does_not_matter(self):
        state = LedgerState().with_(self.t1, self.account, self.pat)
        self.assertEqual({self.pat.id, }, set(state.persons))

    def test_nothing_to_change_is_the_same_state(self):
        self.assertIs(self.state, self.state.with_())
        self.assertIs(self.state, self.state.with_(self.pat, self.t1))

    def test_an_untouched_store_is_the_same_object(self):
        after = self.state.with_(dataclasses.replace(self.pat, name="Sam"))
        for name in STORES:
            with self.subTest(name):
                same = getattr(self.state, name) is getattr(after, name)
                self.assertEqual(name != "persons", same)

    def test_a_refusal_changes_nothing_and_says_why(self):
        ghost = AccountRecord(Id.new(AccountRecord), "Orphan", AccountType.CASH, owner_id=Id.new(PersonRecord))
        with self.assertRaises(ValueError):
            self.state.with_(self.pat, ghost)
        self.assertEqual({self.pat.id}, set(self.state.persons))

    def test_a_categorization_without_its_transaction_is_refused(self):
        with self.assertRaises(ValueError):
            self.state.with_(Categorization(self.food.id))

    def test_a_record_of_no_ledger_type_is_a_type_error(self):
        with self.assertRaises(TypeError):
            self.state.with_(object())  # type: ignore[arg-type]


class TestWithout(Ledger):
    def test_a_plain_id_is_a_type_error(self):
        for each in (uuid4(), self.t1.id.int, str(self.t1.id)):
            with self.subTest(each=each), self.assertRaises(TypeError):
                self.state.without(each)  # type: ignore[arg-type]

    def test_a_record_is_a_type_error(self):
        with self.assertRaises(TypeError):
            self.state.without(self.t1)  # type: ignore[arg-type]

    def test_an_id_of_something_that_is_not_a_ledger_record_is_a_type_error(self):
        with self.assertRaises(TypeError):
            self.state.without(Id.new(int))

    def test_one_bad_argument_deletes_nothing(self):
        with self.assertRaises(TypeError):
            self.state.without(self.t1.id, uuid4())  # type: ignore[arg-type]
        self.assertIn(self.t1.id, self.state.transactions)

    def test_an_id_of_no_record_is_ignored(self):
        self.assertIs(self.state, self.state.without(Id.new(TransactionRecord), Id.new(GroupRecord)))
        self.assertIs(self.state, self.state.without())
        self.assertIs(self.state, self.state.without(Id(self.t1.id, GroupRecord)))  # the value, under another kind

    def test_ids_of_several_kinds_go_in_one_commit(self):
        after = self.state.without(self.t2.id, self.group.id, self.rule.id)
        self.assertTrue(made_in_one_commit(self.state, after))
        self.assertNotIn(self.t2.id, after.transactions)
        self.assertNotIn(self.group.id, after.groups)
        self.assertNotIn(self.rule.id, after.rules)

    def test_what_a_delete_takes_with_it(self):
        gone = self.state.without(self.t1.id)             # cascade: the categorization and the membership
        self.assertEqual((0, 0), (len(gone.categorizations), len(gone.memberships)))
        unlinked = self.state.without(self.rule.id)       # unlink: the categorization stays, its link to the rule cleared
        self.assertIsNone(unlinked.categorizations[self.t1.id].matched_rule_id)
        detached = self.state.without(self.food.id)       # a category takes its categorizations and goals, keeps its rule
        self.assertEqual((0, 0), (len(detached.categorizations), len(detached.goals)))
        self.assertIsNone(detached.rules[self.rule.id].category_id)


class TestTheCategorizationTrap(Ledger):
    """A categorization's id is not its transaction's id: deleting by the wrong one deletes the transaction."""

    def test_the_transaction_id_deletes_the_transaction(self):
        after = self.state.without(self.t1.id)
        self.assertNotIn(self.t1.id, after.transactions)

    def test_the_categorization_ids_clear_only_the_categorization(self):
        after = self.state.without(*self.state.categorizations.ids_of([self.t1.id]))
        self.assertIn(self.t1.id, after.transactions)
        self.assertNotIn(self.t1.id, after.categorizations)
        self.assertEqual(1, len(after.memberships))      # the transaction's other links are untouched

    def test_the_two_ids_differ(self):
        (found,) = self.state.categorizations.ids_of([self.t1.id])
        self.assertNotEqual(self.t1.id, found)
        self.assertIs(Categorization, found.kind)

    def test_ids_of_skips_what_has_no_categorization_and_repeats_nothing(self):
        found = self.state.categorizations.ids_of([self.t2.id, self.t1.id, self.t1.id, Id.new(TransactionRecord)])
        self.assertEqual(1, len(found))
        self.assertEqual((), self.state.categorizations.ids_of([]))

    def test_for_transaction_writes_a_categorization_for_that_transaction(self):
        after = self.state.with_(Categorization(self.food.id).for_transaction(self.t2.id))
        self.assertEqual(self.food.id, after.categorizations[self.t2.id].target_id)
        self.assertEqual(2, len(after.categorizations))


class TestEdit(Ledger):
    def test_put_and_delete_are_one_commit(self):
        renamed = dataclasses.replace(self.pat, name="Sam")
        after = self.state.edit(put=[renamed], delete=[self.t2.id])
        self.assertTrue(made_in_one_commit(self.state, after))
        self.assertEqual("Sam", after.persons[self.pat.id].name)
        self.assertNotIn(self.t2.id, after.transactions)

    def test_nothing_is_the_same_state(self):
        self.assertIs(self.state, self.state.edit())
        self.assertIs(self.state, self.state.edit(put=[self.pat], delete=[Id.new(GoalRecord)]))

    def test_a_put_and_a_delete_of_the_same_id_is_a_misuse(self):
        with self.assertRaises(LedgerMisused):
            self.state.edit(put=[self.t2], delete=[self.t2.id])

    def test_the_names_are_checked_at_the_end_so_two_accounts_can_swap(self):
        swapped = [dataclasses.replace(self.account, name="Other"), dataclasses.replace(self.other, name="Main")]
        after = self.state.edit(put=swapped)
        self.assertEqual(("Other", "Main"), (after.accounts[self.account.id].name, after.accounts[self.other.id].name))
        with self.assertRaises(ValueError):                    # one of the two alone clashes
            self.state.with_(swapped[0])

    def test_a_delete_does_not_take_a_record_that_is_re_pointed_away_in_the_same_edit(self):
        moved = dataclasses.replace(self.t1, account_id=self.other.id)
        after = self.state.edit(put=[moved], delete=[self.account.id])
        self.assertEqual(self.other.id, after.transactions[self.t1.id].account_id)   # not cascaded: it left first
        self.assertNotIn(self.t2.id, after.transactions)                              # the one that stayed went

    def test_a_delete_that_is_a_plain_id_is_a_type_error(self):
        with self.assertRaises(TypeError):
            self.state.edit(delete=[uuid4()])  # type: ignore[list-item]


class TestTheOldSpellingsForThePages(Ledger):
    """Each remaining ``with_<store>`` / ``without_<store>`` is the new call and nothing more."""

    def check(self, old: LedgerState, new: LedgerState) -> None:
        self.assertEqual(contents(new), contents(old))

    def test_the_with_delegates(self):
        s = self.state
        sam = dataclasses.replace(self.pat, name="Sam")
        extra = TransactionRecord(Id.new(TransactionRecord), self.account.id, self.t1.date, Decimal(1), "x")
        cat = CategoryRecord(Id.new(CategoryRecord), "Fun", CategoryLevel.Two, self.expense.id)
        rule = RuleRecord(Id.new(RuleRecord), self.food.id, RegexSpec("two"))
        group = GroupRecord(Id.new(GroupRecord), "Other")
        acct = AccountRecord(Id.new(AccountRecord), "Third", AccountType.CASH)
        for old, new in (
            (s.with_persons([sam]), s.with_(sam)),
            (s.with_accounts([acct]), s.with_(acct)),
            (s.with_transactions([extra]), s.with_(extra)),
            (s.with_categories([cat]), s.with_(cat)),
            (s.with_rules([rule]), s.with_(rule)),
            (s.with_groups([group]), s.with_(group)),
            (s.with_categorizations({self.t2.id: Categorization(self.food.id)}),
             s.with_(Categorization(self.food.id).for_transaction(self.t2.id))),
        ):
            self.check(old, new)

    def test_the_without_delegates(self):
        s = self.state
        for old, new in (
            (s.without_persons([self.pat.id]), s.without(self.pat.id)),
            (s.without_accounts([self.account.id]), s.without(self.account.id)),
            (s.without_transactions([self.t1.id]), s.without(self.t1.id)),
            (s.without_categories([self.food.id]), s.without(self.food.id)),
            (s.without_rules([self.rule.id]), s.without(self.rule.id)),
            (s.without_groups([self.group.id]), s.without(self.group.id)),
            (s.without_categorizations([self.t1.id]), s.without(*s.categorizations.ids_of([self.t1.id]))),
        ):
            self.check(old, new)

    def test_without_categorizations_keeps_the_transaction_and_without_transactions_does_not(self):
        self.assertIn(self.t1.id, self.state.without_categorizations([self.t1.id]).transactions)
        self.assertNotIn(self.t1.id, self.state.without_transactions([self.t1.id]).transactions)

    def test_a_delegate_still_takes_the_plain_ids_a_page_may_hold(self):
        self.assertIs(self.state, self.state.without_groups([uuid4()]))
        self.assertNotIn(self.group.id, self.state.without_groups([UUID(int=self.group.id.int)]).groups)
        self.assertNotIn(self.group.id, self.state.without_groups([self.group.id]).groups)


class TestChangesThatWereSeveralCommits(Ledger):
    """A change of the ledger is one commit, so it is checked, undone and saved as one."""

    def test_setting_a_goal_that_has_extras_is_one_commit(self):
        extra = GoalRecord(Id.new(GoalRecord), Decimal(7), category_id=self.food.id, per=GoalUnit.WEEK)
        crowded = self.state.with_(extra)
        after = set_category_goal(self.food.id, Decimal(250), GoalUnit.MONTH)(crowded)
        self.assertTrue(made_in_one_commit(crowded, after))
        (only,) = goals_on_category(after, self.food.id)
        self.assertEqual(Decimal(250), only.amount)

    def test_a_new_group_with_its_members_is_one_commit(self):
        fresh = GroupRecord(Id.new(GroupRecord), "Fresh")
        after = create_group_with(fresh, [self.t1.id, self.t2.id, self.t1.id])(self.state)
        self.assertTrue(made_in_one_commit(self.state, after))
        self.assertEqual(2, len([m for m in after.memberships.values() if m.group_id == fresh.id]))

    def test_a_group_that_exists_keeps_the_members_it_has(self):
        after = create_group_with(self.group, [self.t1.id, self.t2.id])(self.state)
        self.assertEqual(2, len([m for m in after.memberships.values() if m.group_id == self.group.id]))
        self.assertEqual(self.member, after.memberships[self.member.id])

    def test_the_node_api_clears_a_category_but_keeps_the_transaction(self):
        node = self.state.ledger.transactions[self.t1.id]
        cleared = node.uncategorize()(self.state)
        self.assertIn(self.t1.id, cleared.transactions)
        self.assertNotIn(self.t1.id, cleared.categorizations)
        self.assertTrue(made_in_one_commit(self.state, cleared))

    def test_the_node_api_deletes_and_edits_by_the_records_own_id(self):
        node = self.state.ledger.transactions[self.t2.id]
        self.assertNotIn(self.t2.id, node.delete()(self.state).transactions)
        self.assertEqual("again", node.edit(description="again")(self.state).transactions[self.t2.id].description)
