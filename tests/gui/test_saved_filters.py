"""Filters the user keeps: the text that keeps a filter (a filter says what was taken away, so what arrives later is in
it), the menu of the panel, the project file that holds them, and the return to the last filter."""
import json
import unittest
from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from budgie.gui.logic.filter_state import FilterState
from budgie.gui.logic.saved_filter import Universe, decode, encode
from budgie.ledger.records.transaction import TransactionRecord
from budgie.utils.timeutil import as_utc
from tests.gui.test_gui_smoke import HAVE_QT, GuiCase, flush

A, B, C = uuid4(), uuid4(), uuid4()
G1, G2 = uuid4(), uuid4()
CAT, SUB = uuid4(), uuid4()
LEAVES = frozenset({"uncat", ("type", "Income"), ("cat", CAT), ("sub", SUB)})


def universe(**changes):
    values = dict(accounts=frozenset({A, B}), statuses=frozenset({"auto", "manual", "review"}), categories=LEAVES,
                  groups=frozenset({G1, G2}), dates=(date(2026, 1, 1), date(2026, 1, 31)), amounts=(-500.0, 1000.0))
    values.update(changes)
    return Universe(**values)


def everything(**changes):
    """The state of a panel that filters nothing (it always reports the dates and the amounts)."""
    values = dict(date_from=date(2026, 1, 1), date_to=date(2026, 1, 31), amount=(-500.0, 1000.0))
    values.update(changes)
    return FilterState(**values)


class TestEncoding(unittest.TestCase):
    def round_trip(self, state, kept=None, now=None):
        return decode(encode(state, kept or universe()), now or kept or universe())

    def test_a_filter_that_lets_everything_through_comes_back_as_such(self):
        self.assertEqual(everything(), self.round_trip(everything()))

    def test_every_dimension_survives(self):
        state = FilterState(
            search="iga", date_from=date(2026, 1, 10), date_to=date(2026, 1, 20), accounts={A},
            statuses={"auto", "manual"}, amount=(-100.5, 250.0), categories={"uncat", ("cat", CAT)},
            groups=frozenset({G1}), ungrouped=False)
        self.assertEqual(state, self.round_trip(state))

    def test_the_text_is_the_same_for_the_same_filter(self):
        state = everything(accounts={A, B} - {B}, categories=set(LEAVES) - {("sub", SUB), ("cat", CAT)})
        self.assertEqual(encode(state, universe()), encode(state, universe()))

    def test_it_keeps_what_was_taken_away_not_what_was_left(self):
        text = json.loads(encode(everything(accounts={A}), universe()))
        self.assertEqual([str(B)], text["accounts_off"])

    def test_an_account_that_arrives_later_is_in_the_filter(self):
        kept = encode(everything(accounts={A}), universe(accounts=frozenset({A, B})))
        later = universe(accounts=frozenset({A, B, C}))
        self.assertEqual({A, C}, decode(kept, later).accounts)

    def test_a_group_and_a_category_that_arrive_later_are_in_the_filter(self):
        kept = encode(everything(groups=frozenset({G1}), categories={"uncat"}), universe())
        newer_group, newer_leaf = uuid4(), ("sub", uuid4())
        later = universe(groups=frozenset({G1, G2, newer_group}), categories=LEAVES | {newer_leaf})
        state = decode(kept, later)
        self.assertEqual(frozenset({G1, newer_group}), state.groups)
        self.assertEqual({"uncat", newer_leaf}, state.categories)

    def test_something_that_was_deleted_is_dropped_without_a_trace(self):
        kept = encode(everything(accounts={A}, groups=frozenset({G1})), universe())
        later = universe(accounts=frozenset({A, C}), groups=frozenset({G1}), categories=frozenset({"uncat"}))
        state = decode(kept, later)
        self.assertIsNone(state.accounts)             # B was the only one taken away, and B is gone: nothing is left out
        self.assertIsNone(state.groups)               # the same for G2
        kept = encode(everything(accounts={A}), universe(accounts=frozenset({A, B, C})))
        self.assertEqual({A}, decode(kept, universe(accounts=frozenset({A, C}))).accounts)    # B gone, C still out

    def test_a_date_at_the_end_of_the_data_follows_the_data(self):
        kept = encode(everything(), universe())
        later = universe(dates=(date(2025, 12, 1), date(2026, 2, 28)))
        state = decode(kept, later)
        self.assertEqual((date(2025, 12, 1), date(2026, 2, 28)), (state.date_from, state.date_to))

    def test_a_date_the_user_chose_stays(self):
        kept = encode(everything(date_from=date(2026, 1, 10)), universe())
        later = universe(dates=(date(2025, 12, 1), date(2026, 2, 28)))
        state = decode(kept, later)
        self.assertEqual((date(2026, 1, 10), date(2026, 2, 28)), (state.date_from, state.date_to))

    def test_an_amount_at_the_end_of_the_data_follows_the_data(self):
        kept = encode(everything(amount=(-100.0, 1000.0)), universe())
        self.assertEqual((-100.0, 5000.0), decode(kept, universe(amounts=(-900.0, 5000.0))).amount)

    def test_a_filter_with_no_account_checked_stays_empty(self):
        self.assertEqual(set(), self.round_trip(everything(accounts=set())).accounts)

    def test_a_category_key_gets_its_uuid_back(self):
        state = decode(encode(everything(categories={("sub", SUB)}), universe()), universe())
        self.assertEqual({("sub", SUB)}, state.categories)
        self.assertIsInstance(next(iter(state.categories))[1], type(SUB))

    def test_text_that_is_no_filter_is_refused(self):
        for text in ("", "not json", "[]", "{}", json.dumps({"format": 99}),
                     json.dumps({**json.loads(encode(everything(), universe())), "accounts_off": ["not a uuid"]})):
            self.assertIsNone(decode(text, universe()), text)

    def test_an_empty_ledger_still_gives_a_filter(self):
        empty = universe(accounts=frozenset(), categories=frozenset(), groups=frozenset(), dates=None, amounts=None)
        state = decode(encode(FilterState(search="x"), empty), empty)
        self.assertEqual(("x", None, None, None), (state.search, state.date_from, state.date_to, state.amount))


@pytest.mark.integration
@unittest.skipUnless(HAVE_QT, "PyQt5 is not installed")
class TestInThePanel(GuiCase):
    def setUp(self):
        super().setUp()
        self.seed()
        self.ledger = self.page("Ledger")
        self.panel = self.ledger.dashboard._panel
        self.other = self.ledger.transactions._panel
        self.filters = self.app.filters
        flush()

    def names(self):
        return [a.text() for a in self.panel._saved_menu.actions() if a.text()]

    def reopen(self):
        path = self.projects.path
        self.projects.close_project()
        self.assertTrue(self.projects.open_project(path))
        flush()

    def test_a_kept_filter_comes_back_on_both_pages(self):
        self.panel._search.setText("iga")
        self.panel._keep("Groceries")
        self.panel.reset()
        self.assertEqual("", self.other.state().search)
        self.panel._use_saved("Groceries")
        self.assertEqual("iga", self.panel.state().search)
        self.assertEqual("iga", self.other.state().search)
        self.assertEqual("Groceries", self.filters.current_name)

    def test_changing_the_filter_afterwards_ends_the_use_of_the_name(self):
        self.panel._search.setText("iga")
        self.panel._keep("Groceries")
        self.assertEqual("Groceries", self.filters.current_name)
        self.panel._search.setText("tim")
        self.assertIsNone(self.filters.current_name)

    def test_the_project_file_keeps_it_and_the_ledger_is_not_touched(self):
        state = self.projects.state
        undo_label = self.projects.undo_label
        self.panel._search.setText("iga")
        self.panel._keep("Groceries")
        self.assertIs(state, self.projects.state)                          # no change of the ledger...
        self.assertEqual(undo_label, self.projects.undo_label)             # ...and no step in the history
        self.reopen()
        self.assertIn("Groceries", self.projects.saved_filters())

    def test_a_kept_filter_does_not_hide_what_arrives_later(self):
        self.panel._keep("Everything")
        late = TransactionRecord(uuid4(), self.account.id, as_utc(datetime(2026, 3, 9)), Decimal("-12"), "LATE ONE")
        self.projects.apply(lambda s: s.with_transactions([late]), "Add")
        flush()
        self.panel._use_saved("Everything")
        self.assertEqual(date(2026, 3, 9), self.panel.state().date_to)
        self.assertIn("LATE ONE", [e.txn.description for e in self.ledger.dashboard._visible])

    def test_a_kept_filter_that_cannot_be_read_changes_nothing(self):
        self.projects.save_filter("Broken", "not a filter")
        self.panel._search.setText("iga")
        self.assertFalse(self.panel.apply_saved_text("not a filter"))
        self.assertEqual("iga", self.panel.state().search)

    def test_the_menu_lists_updates_and_deletes(self):
        self.panel._search.setText("iga")
        self.panel._keep("Groceries")
        self.panel._fill_saved_menu()
        self.assertIn("Groceries", self.names())
        self.assertIn("Update “Groceries”", self.names())
        self.panel._search.setText("tim")
        self.panel._fill_saved_menu()
        self.assertNotIn("Update “Groceries”", self.names())               # nothing in use any more
        self.panel._delete_saved("Groceries")
        self.panel._fill_saved_menu()
        self.assertNotIn("Groceries", self.names())
        self.assertIn("No saved filters yet", self.names())

    def test_updating_replaces_the_kept_filter(self):
        self.panel._search.setText("iga")
        self.panel._keep("Groceries")
        self.panel._use_saved("Groceries")
        self.panel._search.setText("tim")
        self.panel._keep("Groceries")
        self.panel.reset()
        self.panel._use_saved("Groceries")
        self.assertEqual("tim", self.panel.state().search)

    def test_the_menu_has_nothing_to_offer_without_a_project(self):
        self.projects.close_project()
        self.panel._fill_saved_menu()
        self.assertEqual(["Open a project to keep filters"], self.names())


@pytest.mark.integration
@unittest.skipUnless(HAVE_QT, "PyQt5 is not installed")
class TestTheLastFilter(GuiCase):
    def setUp(self):
        super().setUp()
        self.seed()
        self.ledger = self.page("Ledger")
        self.panel = self.ledger.dashboard._panel
        self.other = self.ledger.transactions._panel
        self.filters = self.app.filters
        flush()

    def reopen(self):
        path = self.projects.path
        self.app.filter_memory.flush()
        self.projects.close_project()
        self.assertTrue(self.projects.open_project(path))
        flush()

    def test_it_is_off_until_the_user_asks(self):
        self.assertFalse(self.projects.remember_filter)

    def test_with_the_setting_on_the_project_opens_with_the_filter_it_was_closed_with(self):
        self.projects.set_remember_filter(True)
        self.panel._search.setText("iga")
        self.reopen()
        self.assertEqual("iga", self.panel.state().search)
        self.assertEqual("iga", self.other.state().search)

    def test_with_the_setting_off_the_project_opens_clean(self):
        self.panel._search.setText("iga")
        self.reopen()
        self.assertEqual("", self.panel.state().search)
        self.assertEqual("", self.other.state().search)

    def test_a_change_is_written_after_a_pause_not_at_each_key(self):
        self.projects.set_remember_filter(True)
        self.panel._search.setText("i")
        self.assertIsNone(self.projects.last_filter())                     # the timer has not run yet
        self.app.filter_memory.flush()
        self.assertIn('"search": "i"', self.projects.last_filter())

    def test_nothing_is_written_with_the_setting_off(self):
        self.panel._search.setText("iga")
        self.app.filter_memory.flush()
        self.assertIsNone(self.projects.last_filter())

    def test_the_hidden_tab_does_not_undo_what_the_user_did_meanwhile(self):
        self.projects.set_remember_filter(True)
        self.panel._search.setText("iga")
        self.reopen()
        self.panel._search.setText("tim")                                  # the user changes it on the Overview
        self.ledger.show_view("transactions")
        self.assertEqual("tim", self.other.state().search)

    def test_a_waiting_filter_is_given_once_to_each_panel(self):
        self.filters.set_pending("text")
        self.assertEqual("text", self.filters.take_pending(self.panel))
        self.assertIsNone(self.filters.take_pending(self.panel))
        self.assertEqual("text", self.filters.take_pending(self.other))
        self.assertIsNone(self.filters.take_pending(self.other))

    def test_a_change_by_the_user_ends_the_wait(self):
        """The page that is not on screen takes its data later; by then the user's own filter is the newer one."""
        from budgie.gui.widgets.lazy import ReloadingPage
        ReloadingPage.lazy = True                       # as in the app: a page that is hidden does not redraw at once
        self.filters.set_pending("text")
        self.panel._search.setText("tim")
        self.assertIsNone(self.filters.take_pending(self.other))
