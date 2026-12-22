"""Characterization of ``LINKS``: what deleting a parent does to its children, and what writing a child needs.

These tests pin the behaviour of ``budgie/ledger/links.py`` *as it is today*, one class for each entry of ``LINKS``
(named parent-to-child), before the ledger core is rewritten. Each class checks

* the fate of the children when the parent is deleted (cascade, clear or keep), through the real ``without_*`` method;
* that a write naming a missing parent is refused with the link's message, where the link is enforced (and accepted
  where it is not);
* that the carried-forward reverse index still equals a rebuilt one (``verify_index``).

They are **not** a statement of the final design. Later phases of the rewrite change some of them on purpose (a rule
will be unlinked from its category instead of kept pointing at it, for example); when that happens the matching test
is changed with the same commit, and the test that fails is the review point. ``TestTheTable`` pins the table itself,
so a new or altered entry cannot slip in without a test here being written for it.
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from unittest import TestCase
from uuid import uuid4

from budgie.graph import OnDelete
from budgie.ledger.schema import BUDGIE
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord
from budgie.ledger.records.categorization import Categorization, CategorizationSource
from budgie.ledger.records.goals import GoalRecord, GoalUnit
from budgie.ledger.records.groups import GroupRecord, MembershipRecord
from budgie.ledger.records.person import PersonRecord
from budgie.ledger.records.rules import RegexSpec, RuleRecord
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.state import LedgerState
from budgie.utils.timeutil import as_utc


def txn(account_id, description="SHOP"):
    """A transaction of the account, with a fresh id."""
    return TransactionRecord(uuid4(), account_id, as_utc(datetime(2026, 1, 5)), Decimal("-10"), description)


class LinkCase(TestCase):
    """A small, fully linked ledger, with its index already built so every deletion maintains it.

    Persons: ``ann`` owns ``checking``; ``shared`` has no owner. Categories: Expense > Food > Groceries, and
    Expense > Fun. ``t1`` (in ``checking``) is categorized as Groceries by ``rule``, is in ``trip``; ``t2`` (in
    ``shared``) is categorized as Fun by hand. ``trip`` has a goal; Food has a goal; ``rule`` targets Groceries.
    """

    def setUp(self):
        self.ann = PersonRecord(uuid4(), "Ann", "#1D9E75")
        self.checking = AccountRecord(uuid4(), "Chequing", AccountType.CHECKING, owner_id=self.ann.id)
        self.shared = AccountRecord(uuid4(), "Joint", AccountType.CHECKING)
        self.expense = CategoryRecord(uuid4(), "Expense", CategoryLevel.One)
        self.food = CategoryRecord(uuid4(), "Food", CategoryLevel.Two, self.expense.id)
        self.groceries = CategoryRecord(uuid4(), "Groceries", CategoryLevel.Three, self.food.id)
        self.fun = CategoryRecord(uuid4(), "Fun", CategoryLevel.Two, self.expense.id)
        self.rule = RuleRecord(uuid4(), self.groceries.id, RegexSpec("SHOP"))
        self.t1 = txn(self.checking.id, "SHOP ONE")
        self.t2 = txn(self.shared.id, "SHOP TWO")
        self.by_rule = Categorization(self.groceries.id, CategorizationSource.AUTO_REGEX, 90.0,
                                      matched_pattern="SHOP", matched_rule_id=self.rule.id)
        self.by_hand = Categorization(self.fun.id, CategorizationSource.MANUAL)
        self.trip = GroupRecord(uuid4(), "Trip")
        self.member = MembershipRecord(self.trip.id, self.t1.id)
        self.food_goal = GoalRecord(uuid4(), Decimal(300), category_id=self.food.id, per=GoalUnit.MONTH)
        self.trip_goal = GoalRecord(uuid4(), Decimal(900), group_id=self.trip.id)
        state = (LedgerState().with_persons([self.ann]).with_accounts([self.checking, self.shared])
                 .with_categories([self.expense, self.food, self.groceries, self.fun]).with_rules([self.rule])
                 .with_transactions([self.t1, self.t2])
                 .with_categorizations({self.t1.id: self.by_rule, self.t2.id: self.by_hand})
                 .with_groups([self.trip]).with_memberships([self.member])
                 .with_goals([self.food_goal, self.trip_goal]))
        _ = state.index            # built now, so the deletions below carry it forward instead of rebuilding it
        self.state = state

    def settled(self, state):
        """Check the carried-forward index against a rebuilt one, and return the state."""
        state.verify_index()
        return state

    def assertRefused(self, message, action):
        """The write raises ``ValueError`` whose text starts with the link's message."""
        with self.assertRaisesRegex(ValueError, "^" + message + ": "):
            action()


class TestTheTable(TestCase):
    """The schema's edges: a new, removed or altered edge fails here and asks for its own tests.

    The table of ``LINKS`` is gone: each reference field of a record declares its own delete policy (derived from the
    field, or given by ``ref(on_delete=...)``), and the schema lists them.
    """

    def test_the_edges_in_order_with_their_policies(self):
        seen = sorted(
            (edge.source.__name__, edge.field, edge.policy.value, edge.overridden)
            for node in BUDGIE.types for edge in BUDGIE.edges_of(node)
        )
        self.assertEqual(sorted([
            ("AccountRecord", "owner_id", "cascade", True),
            ("TransactionRecord", "account_id", "cascade", False),
            ("CategoryRecord", "parent_id", "cascade", True),
            ("Categorization", "transaction_id", "cascade", False),
            ("Categorization", "target_id", "cascade", False),
            ("Categorization", "matched_rule_id", "unlink", False),
            ("MembershipRecord", "group_id", "cascade", False),
            ("MembershipRecord", "transaction_id", "cascade", False),
            ("GoalRecord", "category_id", "cascade", True),
            ("GoalRecord", "group_id", "cascade", True),
            ("RuleRecord", "category_id", "unlink", False),
        ]), seen)

    def test_the_messages(self):
        """What a refused write says, in the order the old table had them (a new one is added at the end)."""
        from budgie.ledger.refusals import DANGLING
        self.assertEqual([
            "Accounts reference unknown owners", "Transactions reference unknown accounts",
            "Categories reference unknown parents", "Categorizations reference unknown transactions",
            "Categorizations reference unknown categories", "Categorizations reference unknown rules",
            "Memberships reference unknown groups", "Memberships reference unknown transactions",
            "Goals reference unknown categories", "Goals reference unknown groups",
            "Rules reference unknown categories",
        ], [message for _, _, message in DANGLING])


class TestPersonsToAccounts(LinkCase):
    """persons -> accounts (``accounts_by_owner``): CASCADE, enforced."""

    def test_deleting_a_person_deletes_their_accounts_and_everything_under_them(self):
        after = self.settled(self.state.without_persons([self.ann.id]))
        self.assertNotIn(self.ann.id, after.persons)
        self.assertNotIn(self.checking.id, after.accounts)
        self.assertNotIn(self.t1.id, after.transactions)
        self.assertNotIn(self.t1.id, after.categorizations)
        self.assertEqual(0, len(after.memberships))
        self.assertIn(self.trip.id, after.groups)            # the group is a view of its own: it stays
        self.assertIn(self.rule.id, after.rules)             # a rule is not under an account

    def test_a_shared_account_has_no_owner_and_stays(self):
        after = self.settled(self.state.without_persons([self.ann.id]))
        self.assertIn(self.shared.id, after.accounts)
        self.assertIn(self.t2.id, after.transactions)
        self.assertEqual(self.by_hand, after.categorizations[self.t2.id])

    def test_an_account_naming_a_missing_owner_is_refused(self):
        ghost = AccountRecord(uuid4(), "Orphan", AccountType.CASH, owner_id=uuid4())
        self.assertRefused("Accounts reference unknown owners", lambda: self.state.with_accounts([ghost]))

    def test_an_account_may_name_a_person_written_just_before_it(self):
        bob = PersonRecord(uuid4(), "Bob", "#000000")
        account = AccountRecord(uuid4(), "Bob's", AccountType.CASH, owner_id=bob.id)
        after = self.settled(self.state.with_persons([bob]).with_accounts([account]))
        self.assertIn(account.id, after.accounts)


class TestAccountsToTransactions(LinkCase):
    """accounts -> transactions (``txns_by_account``): CASCADE, enforced."""

    def test_deleting_an_account_deletes_its_transactions_categorizations_and_memberships(self):
        after = self.settled(self.state.without_accounts([self.checking.id]))
        self.assertNotIn(self.t1.id, after.transactions)
        self.assertNotIn(self.t1.id, after.categorizations)
        self.assertEqual(0, len(after.memberships))
        self.assertIn(self.ann.id, after.persons)           # the owner stays
        self.assertIn(self.t2.id, after.transactions)       # another account's transactions stay

    def test_a_transaction_naming_a_missing_account_is_refused(self):
        self.assertRefused("Transactions reference unknown accounts", lambda: self.state.with_transactions([txn(uuid4())]))


class TestCategoriesToCategories(LinkCase):
    """categories -> categories (``children_of``): CASCADE, enforced."""

    def test_deleting_a_category_deletes_its_whole_subtree(self):
        after = self.settled(self.state.without_categories([self.food.id]))
        self.assertNotIn(self.food.id, after.categories)
        self.assertNotIn(self.groceries.id, after.categories)
        self.assertIn(self.fun.id, after.categories)
        self.assertIn(self.expense.id, after.categories)

    def test_deleting_a_root_deletes_the_whole_tree_below_it(self):
        after = self.settled(self.state.without_categories([self.expense.id]))
        self.assertEqual(0, len(after.categories))

    def test_a_category_naming_a_missing_parent_is_refused(self):
        lost = CategoryRecord(uuid4(), "Lost", CategoryLevel.Two, uuid4())
        self.assertRefused("Categories reference unknown parents", lambda: self.state.with_categories([lost]))

    def test_a_parent_may_come_in_the_same_batch_as_its_child(self):
        root = CategoryRecord(uuid4(), "Income", CategoryLevel.One)
        child = CategoryRecord(uuid4(), "Pay", CategoryLevel.Two, root.id)
        after = self.settled(self.state.with_categories([child, root]))
        self.assertIn(child.id, after.categories)

    def test_a_level_that_does_not_follow_its_parent_is_refused(self):
        skipped = CategoryRecord(uuid4(), "Skipped", CategoryLevel.Three, self.expense.id)
        with self.assertRaisesRegex(ValueError, "^Categories have a level inconsistent with their parent: "):
            self.state.with_categories([skipped])


class TestTransactionsToCategorizations(LinkCase):
    """transactions -> categorizations (same key: a categorization is keyed by its transaction): CASCADE, enforced."""

    def test_deleting_a_transaction_deletes_its_categorization_only(self):
        after = self.settled(self.state.without_transactions([self.t1.id]))
        self.assertNotIn(self.t1.id, after.categorizations)
        self.assertEqual(self.by_hand, after.categorizations[self.t2.id])
        self.assertIn(self.rule.id, after.rules)              # the rule that made it stays
        self.assertIn(self.groceries.id, after.categories)    # and so does the category

    def test_a_categorization_of_a_missing_transaction_is_refused(self):
        self.assertRefused("Categorizations reference unknown transactions",
                           lambda: self.state.with_categorizations({uuid4(): self.by_hand}))

    def test_removing_a_categorization_leaves_the_transaction(self):
        after = self.settled(self.state.without_categorizations([self.t1.id]))
        self.assertIn(self.t1.id, after.transactions)
        self.assertNotIn(self.t1.id, after.categorizations)


class TestCategoriesToCategorizations(LinkCase):
    """categories -> categorizations (``txns_by_category``): CASCADE, enforced."""

    def test_deleting_a_category_deletes_the_categorizations_that_target_it_manual_ones_too(self):
        after = self.settled(self.state.without_categories([self.fun.id]))
        self.assertNotIn(self.t2.id, after.categorizations)   # a hand-made one is lost, not kept
        self.assertIn(self.t2.id, after.transactions)         # the transaction itself stays, uncategorized

    def test_deleting_an_ancestor_deletes_the_categorizations_of_every_descendant(self):
        after = self.settled(self.state.without_categories([self.food.id]))
        self.assertNotIn(self.t1.id, after.categorizations)   # filed at Groceries, two levels down
        self.assertIn(self.t2.id, after.categorizations)      # filed at Fun, a sibling of Food

    def test_a_categorization_targeting_a_missing_category_is_refused(self):
        self.assertRefused("Categorizations reference unknown categories",
                           lambda: self.state.with_categorizations({self.t1.id: Categorization(uuid4())}))

    def test_a_categorization_may_target_a_category_at_any_level(self):
        after = self.settled(self.state.with_categorizations({self.t1.id: Categorization(self.expense.id)}))
        self.assertEqual(self.expense.id, after.categorizations[self.t1.id].target_id)


class TestRulesToCategorizations(LinkCase):
    """rules -> categorizations (``categorizations_by_rule``): CLEAR, enforced."""

    def test_deleting_a_rule_keeps_its_categorizations_and_empties_only_the_rule_reference(self):
        after = self.settled(self.state.without_rules([self.rule.id]))
        kept = after.categorizations[self.t1.id]
        self.assertIsNone(kept.matched_rule_id)
        self.assertEqual(self.by_rule.target_id, kept.target_id)
        self.assertEqual(self.by_rule.source, kept.source)
        self.assertEqual(self.by_rule.confidence, kept.confidence)
        self.assertEqual("SHOP", kept.matched_pattern)         # the text that says why is kept
        self.assertEqual(self.by_hand, after.categorizations[self.t2.id])

    def test_a_categorization_naming_a_missing_rule_is_refused(self):
        stray = Categorization(self.groceries.id, CategorizationSource.AUTO_REGEX, 90.0, matched_rule_id=uuid4())
        self.assertRefused("Categorizations reference unknown rules", lambda: self.state.with_categorizations({self.t2.id: stray}))

    def test_a_categorization_with_no_rule_needs_none(self):
        after = self.settled(self.state.with_categorizations({self.t1.id: self.by_hand}))
        self.assertIsNone(after.categorizations[self.t1.id].matched_rule_id)


class TestGroupsToMemberships(LinkCase):
    """groups -> memberships (``members_by_group``): CASCADE, enforced."""

    def test_deleting_a_group_deletes_its_memberships_and_leaves_the_transactions(self):
        after = self.settled(self.state.without_groups([self.trip.id]))
        self.assertEqual(0, len(after.memberships))
        self.assertIn(self.t1.id, after.transactions)
        self.assertEqual(self.by_rule, after.categorizations[self.t1.id])   # a group changes nothing about its members

    def test_a_membership_of_a_missing_group_is_refused(self):
        self.assertRefused("Memberships reference unknown groups",
                           lambda: self.state.with_memberships([MembershipRecord(uuid4(), self.t2.id)]))


class TestTransactionsToMemberships(LinkCase):
    """transactions -> memberships (``memberships_by_txn``): CASCADE, enforced."""

    def test_deleting_a_transaction_deletes_its_memberships_and_leaves_the_group(self):
        after = self.settled(self.state.without_transactions([self.t1.id]))
        self.assertEqual(0, len(after.memberships))
        self.assertIn(self.trip.id, after.groups)
        self.assertIn(self.trip_goal.id, after.goals)

    def test_a_membership_of_a_missing_transaction_is_refused(self):
        self.assertRefused("Memberships reference unknown transactions",
                           lambda: self.state.with_memberships([MembershipRecord(self.trip.id, uuid4())]))

    def test_removing_a_membership_leaves_the_group_and_the_transaction(self):
        after = self.settled(self.state.without_memberships([self.member.id]))
        self.assertEqual(0, len(after.memberships))
        self.assertIn(self.trip.id, after.groups)
        self.assertIn(self.t1.id, after.transactions)


class TestCategoriesToGoals(LinkCase):
    """categories -> goals (``goals_by_category``): CASCADE, enforced."""

    def test_deleting_a_category_deletes_the_goals_on_it(self):
        after = self.settled(self.state.without_categories([self.food.id]))
        self.assertNotIn(self.food_goal.id, after.goals)
        self.assertIn(self.trip_goal.id, after.goals)

    def test_deleting_a_subcategory_leaves_the_goal_of_its_parent(self):
        after = self.settled(self.state.without_categories([self.groceries.id]))
        self.assertIn(self.food_goal.id, after.goals)

    def test_a_goal_on_a_missing_category_is_refused(self):
        goal = GoalRecord(uuid4(), Decimal(10), category_id=uuid4(), per=GoalUnit.WEEK)
        self.assertRefused("Goals reference unknown categories", lambda: self.state.with_goals([goal]))


class TestGroupsToGoals(LinkCase):
    """groups -> goals (``goals_by_group``): CASCADE, enforced."""

    def test_deleting_a_group_deletes_the_goals_on_it(self):
        after = self.settled(self.state.without_groups([self.trip.id]))
        self.assertNotIn(self.trip_goal.id, after.goals)
        self.assertIn(self.food_goal.id, after.goals)

    def test_a_goal_on_a_missing_group_is_refused(self):
        goal = GoalRecord(uuid4(), Decimal(10), group_id=uuid4())
        self.assertRefused("Goals reference unknown groups", lambda: self.state.with_goals([goal]))

    def test_removing_a_goal_changes_nothing_else(self):
        after = self.settled(self.state.without_goals([self.food_goal.id]))
        self.assertEqual({self.trip_goal.id}, set(after.goals.keys()))
        self.assertIn(self.food.id, after.categories)


class TestCategoriesToRules(LinkCase):
    """categories -> rules (``rules_by_category``): UNLINK, enforced.

    Deliberate change of the kernel move: the rule is detached from a deleted category (``category_id`` becomes
    ``None``) instead of being left pointing at it, and a rule naming a category that does not exist is refused.
    """

    def test_deleting_a_category_detaches_the_rule(self):
        after = self.settled(self.state.without_categories([self.groceries.id]))
        self.assertIsNone(after.rules[self.rule.id].category_id)
        self.assertEqual(self.rule.spec, after.rules[self.rule.id].spec)      # everything else is kept
        self.assertNotIn(self.groceries.id, after.categories)
        self.assertEqual(set(), set(after.index.rules_for_category(self.groceries.id)))

    def test_a_rule_naming_a_missing_category_is_refused(self):
        ghost = RuleRecord(uuid4(), uuid4(), RegexSpec("X"))
        self.assertRefused("Rules reference unknown categories", lambda: self.state.with_rules([ghost]))

    def test_a_rule_with_no_category_is_accepted(self):
        loose = RuleRecord(uuid4(), None, RegexSpec("X"))
        self.assertIn(loose.id, self.settled(self.state.with_rules([loose])).rules)

    def test_a_detached_rule_can_be_pointed_at_another_category(self):
        detached = self.settled(self.state.without_categories([self.groceries.id]))
        moved = RuleRecord(self.rule.id, self.fun.id, self.rule.spec)
        after = self.settled(detached.with_rules([moved]))
        self.assertEqual(self.fun.id, after.rules[self.rule.id].category_id)
        self.assertEqual({self.rule.id}, set(after.index.rules_for_category(self.fun.id)))


class TestCombinedDeletes(LinkCase):
    """A delete that reaches the same child by two links (the order of the work must not matter)."""

    def test_a_category_and_a_rule_deleted_together_leave_no_categorization_to_clear(self):
        # Groceries goes (CASCADE removes t1's categorization) and so does the rule (CLEAR would rewrite it):
        # the removed categorization must not come back as a cleared one. One state method cannot do both, so
        # the second delete runs on the result of the first.
        after = self.settled(self.state.without_categories([self.groceries.id]).without_rules([self.rule.id]))
        self.assertNotIn(self.t1.id, after.categorizations)
        self.assertNotIn(self.rule.id, after.rules)

    def test_the_whole_ledger_can_be_taken_apart_person_by_person_with_a_consistent_index(self):
        after = self.settled(self.state.without_persons([self.ann.id]).without_accounts([self.shared.id]))
        self.assertEqual(0, len(after.transactions))
        self.assertEqual(0, len(after.categorizations))
        self.assertEqual(0, len(after.memberships))

    def test_deleting_something_unknown_returns_the_same_state(self):
        self.assertIs(self.state, self.state.without_persons([uuid4()]))
        self.assertIs(self.state, self.state.without_categories([uuid4()]))
