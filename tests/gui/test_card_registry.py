"""The registry of the Overview's cards: stable ids, one sentence each, and the default layout."""
import re
from unittest import TestCase

from budgie.gui.logic.card_registry import CARDS, DEFAULT_ORDER, CardGroup, card_info

#: Every id that a version has released. A saved layout holds these, so none may change or go: when a card is added
#: its id joins this set (the test below fails until it does, so adding a card is a choice and renaming one is a catch).
RELEASED = {
    "cash_flow", "category_breakdown", "biggest_movers", "budget", "top_expenses", "recent_transactions",
    "categorization_health", "category_streams",
}


class TestTheIds(TestCase):
    def test_no_released_id_is_renamed_or_dropped_and_every_new_one_is_listed_here(self):
        self.assertEqual(RELEASED, {card.id for card in CARDS})

    def test_an_id_is_lower_case_words_joined_by_underscores(self):
        for card in CARDS:
            self.assertRegex(card.id, r"^[a-z]+(_[a-z]+)*$", card.id)

    def test_ids_and_titles_are_unique(self):
        self.assertEqual(len(CARDS), len({card.id for card in CARDS}))
        self.assertEqual(len(CARDS), len({card.title for card in CARDS}))

    def test_the_default_layout_is_the_registry_in_order(self):
        self.assertEqual(tuple(card.id for card in CARDS), DEFAULT_ORDER)


class TestWhatEachCardSays(TestCase):
    def test_a_description_is_one_sentence_of_25_words_or_fewer(self):
        for card in CARDS:
            self.assertTrue(card.description.endswith("."), card.id)
            self.assertLessEqual(len(card.description.split()), 25, card.id)
            self.assertNotRegex(card.description, r"[.!?]\s+\S", f"{card.id}: one sentence")

    def test_a_card_takes_half_the_width_or_all_of_it(self):
        for card in CARDS:
            self.assertIn(card.columns, (1, 2), card.id)

    def test_a_card_has_a_title_and_a_group(self):
        for card in CARDS:
            self.assertTrue(card.title.strip(), card.id)
            self.assertIsInstance(card.group, CardGroup)

    def test_no_contractions_in_the_words_a_person_reads(self):
        for card in CARDS:
            self.assertIsNone(re.search(r"\w'\w", card.description), card.id)


class TestLookup(TestCase):
    def test_a_card_is_found_by_its_id(self):
        self.assertEqual("Biggest movers", card_info("biggest_movers").title)

    def test_an_unknown_id_is_an_error(self):
        with self.assertRaises(KeyError):
            card_info("no_such_card")
