"""Where the cards of the Overview go: they flow left to right and a card that does not fit starts a new row."""
from unittest import TestCase

from budgie.gui.logic.card_grid import place


class TestPlace(TestCase):
    def test_the_cards_of_the_overview_keep_their_places(self):
        # chart, pie (whole width), top and recent (half), health (whole width)
        self.assertEqual([(0, 0, 2), (1, 0, 2), (2, 0, 1), (2, 1, 1), (3, 0, 2)], place([2, 2, 1, 1, 2]))

    def test_a_half_card_that_is_alone_in_its_row_stays_on_the_left(self):
        self.assertEqual([(0, 0, 1), (1, 0, 2)], place([1, 2]))

    def test_a_card_that_does_not_fit_in_the_rest_of_a_row_starts_the_next_row(self):
        self.assertEqual([(0, 0, 1), (1, 0, 2), (2, 0, 1)], place([1, 2, 1]))

    def test_three_half_cards_fill_two_rows(self):
        self.assertEqual([(0, 0, 1), (0, 1, 1), (1, 0, 1)], place([1, 1, 1]))

    def test_a_card_wider_than_the_grid_is_cut_to_it(self):
        self.assertEqual([(0, 0, 2), (1, 0, 2)], place([5, 2]))

    def test_a_card_has_at_least_one_column(self):
        self.assertEqual([(0, 0, 1)], place([0]))

    def test_the_grid_may_have_more_columns(self):
        self.assertEqual([(0, 0, 2), (0, 2, 1), (1, 0, 3)], place([2, 1, 3], columns=3))

    def test_no_cards_have_no_cells(self):
        self.assertEqual([], place([]))
