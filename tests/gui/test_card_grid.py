"""Where the cards of the Overview go: rows are always full, and a dragged card goes where the pointer is nearest."""
from unittest import TestCase

from budgie.gui.logic.card_grid import Cell, cell_rects, drop_index, grid_height, place


def cells(*rows):
    """Cells from ``(index, row, column, span)`` tuples."""
    return [Cell(*row) for row in rows]


class TestPlace(TestCase):
    def test_the_cards_of_the_overview_keep_their_places(self):
        # chart, pie (whole width), top and recent (half), health (whole width)
        self.assertEqual(cells((0, 0, 0, 2), (1, 1, 0, 2), (2, 2, 0, 1), (3, 2, 1, 1), (4, 3, 0, 2)),
                         place([2, 2, 1, 1, 2]))

    def test_a_half_card_brings_the_next_half_card_up_beside_it(self):
        # half, whole, half: the two halves share the first row and the whole card follows
        self.assertEqual(cells((0, 0, 0, 1), (2, 0, 1, 1), (1, 1, 0, 2)), place([1, 2, 1]))

    def test_the_half_card_that_comes_up_is_the_next_one_in_order(self):
        self.assertEqual([0, 2, 1, 3], [cell.index for cell in place([1, 2, 1, 1])])

    def test_a_half_card_with_no_other_takes_the_whole_width(self):
        self.assertEqual(cells((0, 0, 0, 2), (1, 1, 0, 2)), place([1, 2]))
        self.assertEqual(cells((0, 0, 0, 2)), place([1]))

    def test_of_three_half_cards_the_last_takes_a_whole_row(self):
        self.assertEqual(cells((0, 0, 0, 1), (1, 0, 1, 1), (2, 1, 0, 2)), place([1, 1, 1]))

    def test_no_row_is_ever_left_part_empty(self):
        for widths in ([1], [1, 2], [2, 1], [1, 2, 1], [1, 1, 1], [2, 1, 2, 1, 2, 1], [1, 2, 2, 2], [1, 1, 2, 1]):
            for columns in (2, 3, 4):
                used: dict[int, int] = {}
                for cell in place(widths, columns):
                    used[cell.row] = used.get(cell.row, 0) + cell.span
                self.assertEqual({columns}, set(used.values()), (widths, columns))

    def test_every_card_is_placed_once(self):
        widths = [2, 1, 2, 1, 1, 2, 1]
        self.assertEqual(list(range(len(widths))), sorted(cell.index for cell in place(widths)))

    def test_the_cells_come_row_by_row_and_left_to_right(self):
        found = [(cell.row, cell.column) for cell in place([1, 2, 1, 2, 1, 1])]
        self.assertEqual(sorted(found), found)

    def test_a_card_wider_than_the_grid_is_cut_to_it(self):
        self.assertEqual(cells((0, 0, 0, 2), (1, 1, 0, 2)), place([5, 2]))

    def test_a_card_has_at_least_one_column(self):
        self.assertEqual(cells((0, 0, 0, 1), (1, 0, 1, 1)), place([0, 0]))

    def test_the_grid_may_have_more_columns(self):
        # 2 and 1 fill the first row of three; the card of three follows
        self.assertEqual(cells((0, 0, 0, 2), (1, 0, 2, 1), (2, 1, 0, 3)), place([2, 1, 3], columns=3))
        # 2, then 2 does not fit and 1 does; the second 2 gets the row to itself and takes the third column too
        self.assertEqual(cells((0, 0, 0, 2), (2, 0, 2, 1), (1, 1, 0, 3)), place([2, 2, 1], columns=3))

    def test_no_cards_have_no_cells(self):
        self.assertEqual([], place([]))


class TestTheRectangles(TestCase):
    def test_two_halves_share_the_width_with_a_gap_between_them(self):
        self.assertEqual([(0, 0, 195, 40), (205, 0, 195, 40)], cell_rects(place([1, 1]), 400, 40, 10))

    def test_a_whole_card_takes_the_whole_width(self):
        self.assertEqual([(0, 0, 400, 40)], cell_rects(place([2]), 400, 40, 10))

    def test_a_row_starts_below_the_row_before_and_the_gap(self):
        self.assertEqual([(0, 0, 400, 40), (0, 50, 400, 40)], cell_rects(place([2, 2]), 400, 40, 10))

    def test_the_last_column_ends_at_the_width_when_it_does_not_divide(self):
        for width in (399, 401, 403):
            left, right = cell_rects(place([1, 1]), width, 40, 10)
            self.assertEqual(width, right[0] + right[2], width)
            self.assertEqual(10, right[0] - (left[0] + left[2]), width)

    def test_the_height_counts_the_rows_and_the_gaps_between_them(self):
        self.assertEqual(0, grid_height([], 40, 10))
        self.assertEqual(40, grid_height(place([2]), 40, 10))
        self.assertEqual(140, grid_height(place([2, 1, 1, 2]), 40, 10))


class TestWhereADraggedCardGoes(TestCase):
    """Three whole cards in rows of 40 with a gap of 10, 400 wide: rows start at 0, 50 and 100."""

    WHOLE = [2, 2, 2]

    def at(self, others, dragged, x, y):
        return drop_index(others, dragged, (x, y), 400, 40, 10)

    def test_a_whole_card_goes_to_the_row_under_the_pointer(self):
        self.assertEqual([0, 1, 2, 3], [self.at(self.WHOLE, 2, 200, y) for y in (20, 70, 120, 170)])

    def test_a_pointer_above_or_below_the_grid_means_the_first_or_the_last_place(self):
        self.assertEqual(0, self.at(self.WHOLE, 2, 200, -500))
        self.assertEqual(3, self.at(self.WHOLE, 2, 200, 5000))

    def test_a_half_card_goes_to_the_left_or_the_right_of_another_half_card(self):
        # the other half card is in the second row; the dragged one lands beside it, on the side of the pointer
        others = [2, 1, 2]
        self.assertEqual(1, self.at(others, 1, 50, 70))
        self.assertEqual(2, self.at(others, 1, 350, 70))

    def test_a_half_card_cannot_be_dropped_away_from_the_other_half_card(self):
        # placed last it would come up beside the other half card anyway: the answer is the place that says so
        others = [1, 2, 2]
        self.assertEqual(1, self.at(others, 1, 350, 120))
        self.assertEqual(0, self.at(others, 1, 50, 120))

    def test_with_no_other_card_the_place_is_the_first(self):
        self.assertEqual(0, self.at([], 2, 10, 10))

    def test_of_two_places_as_near_the_first_wins(self):
        # the pointer is in the gap, as far from the first row as from the second
        self.assertEqual(0, self.at([2], 2, 200, 45))

    def test_the_answer_does_not_depend_on_what_was_answered_before(self):
        first = self.at(self.WHOLE, 2, 200, 70)
        self.at(self.WHOLE, 2, 200, 170)
        self.assertEqual(first, self.at(self.WHOLE, 2, 200, 70))
