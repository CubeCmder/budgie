"""The layout of the Overview: which cards show, in which order, and the text the project file keeps."""
import json
from unittest import TestCase

from budgie.gui.logic.card_registry import DEFAULT_ORDER, CardGroup
from budgie.gui.logic.dashboard_layout import (
    Layout, decode, default_layout, encode, gallery, hide, put, resolve, show, widths,
)

# The cards of the registry by their width: these are whole, the two below are half.
CHART, PIE, STREAMS, MOVERS, BUDGET, HEALTH = ("cash_flow", "category_breakdown", "category_streams", "biggest_movers", "budget",
                                               "categorization_health")
TOP, RECENT = "top_expenses", "recent_transactions"


class TestTheDefault(TestCase):
    def test_it_shows_every_card_in_the_order_of_the_registry(self):
        self.assertEqual(Layout(DEFAULT_ORDER), default_layout())

    def test_the_widths_are_the_registrys(self):
        self.assertEqual([2, 1, 1], widths([CHART, TOP, RECENT]))


class TestResolve(TestCase):
    def test_an_id_that_no_card_has_is_dropped(self):
        self.assertEqual(default_layout(), resolve([*DEFAULT_ORDER, "a_card_of_long_ago"], ["another_one"]))

    def test_an_id_given_twice_counts_once(self):
        self.assertEqual((CHART, PIE), resolve([CHART, PIE, CHART], set(DEFAULT_ORDER) - {CHART, PIE}).shown)

    def test_a_card_that_is_shown_and_hidden_is_shown(self):
        found = resolve(DEFAULT_ORDER, [BUDGET])
        self.assertIn(BUDGET, found.shown)
        self.assertEqual(frozenset(), found.hidden)

    def test_a_card_that_the_layout_does_not_know_is_shown_after_the_others(self):
        # a layout kept before "budget" and "biggest_movers" were released
        old = [card for card in DEFAULT_ORDER if card not in (BUDGET, MOVERS, TOP)]
        found = resolve(reversed(old), [TOP])
        self.assertEqual((MOVERS, BUDGET), found.shown[-2:])
        self.assertEqual(frozenset({TOP}), found.hidden)

    def test_a_card_that_was_taken_off_stays_off(self):
        found = resolve([CHART], [card for card in DEFAULT_ORDER if card != CHART])
        self.assertEqual((CHART,), found.shown)

    def test_the_order_kept_is_the_order_the_grid_shows(self):
        # half, whole, half: the second half card comes up beside the first
        rest = set(DEFAULT_ORDER) - {TOP, CHART, RECENT}
        self.assertEqual((TOP, RECENT, CHART), resolve([TOP, CHART, RECENT], rest).shown)


class TestMoving(TestCase):
    def test_a_card_goes_to_a_place_among_the_others(self):
        self.assertEqual((BUDGET, CHART, PIE, STREAMS), put(default_layout(), BUDGET, 0).shown[:4])
        self.assertEqual((CHART, BUDGET, PIE, STREAMS), put(default_layout(), BUDGET, 1).shown[:4])
        self.assertEqual(BUDGET, put(default_layout(), BUDGET, len(DEFAULT_ORDER) - 1).shown[-1])

    def test_the_place_is_counted_without_the_card_itself(self):
        # "after the first two of the others" is the same place wherever the card was
        moved = put(default_layout(), CHART, 2)
        self.assertEqual((PIE, STREAMS, CHART, MOVERS), moved.shown[:4])
        self.assertEqual(moved, put(moved, CHART, 2))

    def test_a_place_out_of_range_is_the_nearest_end(self):
        self.assertEqual(put(default_layout(), BUDGET, 0), put(default_layout(), BUDGET, -5))
        self.assertEqual(show(default_layout(), BUDGET), put(default_layout(), BUDGET, 99))

    def test_a_half_card_moved_away_from_its_pair_comes_back_beside_it(self):
        self.assertEqual(default_layout(), put(default_layout(), RECENT, len(DEFAULT_ORDER) - 1))

    def test_a_half_card_moved_to_the_top_brings_its_pair(self):
        self.assertEqual((TOP, RECENT, CHART), put(default_layout(), TOP, 0).shown[:3])

    def test_an_unknown_card_changes_nothing(self):
        layout = default_layout()
        self.assertIs(layout, put(layout, "no_such_card", 0))

    def test_a_move_never_loses_or_repeats_a_card(self):
        layout = default_layout()
        for card in DEFAULT_ORDER:
            for index in range(len(DEFAULT_ORDER)):
                self.assertEqual(sorted(DEFAULT_ORDER), sorted(put(layout, card, index).shown), (card, index))


class TestHidingAndShowing(TestCase):
    def test_a_hidden_card_is_off_the_dashboard_and_in_the_hidden_set(self):
        found = hide(default_layout(), BUDGET)
        self.assertNotIn(BUDGET, found.shown)
        self.assertEqual(frozenset({BUDGET}), found.hidden)

    def test_hiding_a_card_that_is_not_shown_changes_nothing(self):
        layout = hide(default_layout(), BUDGET)
        self.assertIs(layout, hide(layout, BUDGET))

    def test_a_card_that_is_shown_again_comes_after_the_others(self):
        found = show(hide(default_layout(), CHART), CHART)
        self.assertEqual(CHART, found.shown[-1])
        self.assertEqual(frozenset(), found.hidden)

    def test_a_hidden_card_can_be_put_at_a_place(self):
        found = put(hide(default_layout(), BUDGET), BUDGET, 0)
        self.assertEqual(BUDGET, found.shown[0])
        self.assertEqual(frozenset(), found.hidden)

    def test_every_card_can_be_hidden(self):
        layout = default_layout()
        for card in DEFAULT_ORDER:
            layout = hide(layout, card)
        self.assertEqual(Layout((), frozenset(DEFAULT_ORDER)), layout)


class TestTheGallery(TestCase):
    def test_nothing_is_offered_while_every_card_is_shown(self):
        self.assertEqual([], gallery(default_layout()))

    def test_the_hidden_cards_are_listed_under_their_groups_in_the_order_of_the_registry(self):
        layout = hide(hide(hide(default_layout(), HEALTH), MOVERS), CHART)
        found = [(group, [card.id for card in cards]) for group, cards in gallery(layout)]
        self.assertEqual([(CardGroup.TRENDS, [CHART, MOVERS]), (CardGroup.UPKEEP, [HEALTH])], found)


class TestTheTextThatIsKept(TestCase):
    def test_the_default_layout_is_not_kept(self):
        self.assertIsNone(encode(default_layout()))
        self.assertIsNone(encode(show(hide(default_layout(), HEALTH), HEALTH)))     # back where it started

    def test_a_layout_survives_the_round_trip(self):
        layout = put(hide(default_layout(), PIE), BUDGET, 0)
        self.assertEqual(layout, decode(encode(layout)))

    def test_the_text_holds_ids_and_nothing_else(self):
        body = json.loads(encode(hide(default_layout(), PIE)))
        self.assertEqual({"shown", "hidden"}, set(body))
        self.assertEqual([PIE], body["hidden"])
        self.assertEqual([card for card in DEFAULT_ORDER if card != PIE], body["shown"])

    def test_no_text_is_the_default_layout(self):
        self.assertEqual(default_layout(), decode(None))
        self.assertEqual(default_layout(), decode(""))

    def test_text_that_is_no_layout_is_the_default_layout(self):
        for text in ("not json", "[]", "3", '{"shown": "budget"}', '{"shown": [1, 2]}', '{"shown": [], "hidden": 4}',
                     '{"hidden": ["budget"]}'):
            self.assertEqual(default_layout(), decode(text), text)

    def test_a_kept_layout_is_brought_up_to_date(self):
        text = json.dumps({"shown": [BUDGET, "gone_card"], "hidden": [CHART]})
        found = decode(text)
        self.assertEqual(BUDGET, found.shown[0])
        self.assertEqual(frozenset({CHART}), found.hidden)
        self.assertEqual(sorted(set(DEFAULT_ORDER) - {CHART}), sorted(found.shown))
