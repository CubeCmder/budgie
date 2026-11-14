"""The shape of a streamgraph (``gui/logic/stream_geometry.py``): stacking, the baseline and the smooth curve."""
import random
from unittest import TestCase

from budgie.gui.logic.stream_geometry import (
    curve_value, inside_out_order, monotone_slopes, smooth_segments, smooth_series, stack_streams,
)


class TestTheOrder(TestCase):
    def test_every_stream_is_placed_once(self):
        rng = random.Random(7)
        series = [[rng.random() for _ in range(9)] for _ in range(11)]
        self.assertEqual(list(range(11)), sorted(inside_out_order(series)))

    def test_streams_that_peak_one_after_the_other_go_to_alternate_sides(self):
        series = [[5, 1, 1], [1, 5, 1], [1, 1, 5]]            # the same size, peaks at the start, middle and end
        self.assertEqual([2, 0, 1], inside_out_order(series))

    def test_the_sides_are_kept_about_equal_in_size(self):
        series = [[1, 1, 1, 1], [1, 9, 9, 1], [2, 2, 1, 1], [1, 1, 2, 2]]
        order = inside_out_order(series)
        # Taken by their peak (the first stream, the third, the second, the fourth), each to the lighter side
        self.assertEqual([1, 0, 2, 3], order)

    def test_nothing_gives_nothing(self):
        self.assertEqual([], inside_out_order([]))


class TestTheStack(TestCase):
    def test_a_band_is_as_thick_as_its_amount(self):
        series = [[3.0, 1.0, 4.0], [1.0, 5.0, 9.0], [2.0, 6.0, 5.0]]
        layers = stack_streams(series)
        for i, row in enumerate(series):
            for j, amount in enumerate(row):
                self.assertAlmostEqual(amount, layers.upper[i][j] - layers.lower[i][j])

    def test_the_bands_touch_and_never_overlap(self):
        rng = random.Random(3)
        series = [[rng.random() * 10 for _ in range(8)] for _ in range(6)]
        layers = stack_streams(series)
        for below, above in zip(layers.order, layers.order[1:]):
            self.assertEqual(layers.upper[below], layers.lower[above])      # the very same numbers

    def test_the_figure_is_centred_on_zero(self):
        layers = stack_streams([[3.0, 1.0, 4.0], [1.0, 5.0, 9.0], [2.0, 6.0, 5.0]])
        self.assertAlmostEqual(0.0, layers.low + layers.high)
        self.assertEqual(layers.low, min(min(row) for row in layers.lower))
        self.assertEqual(layers.high, max(max(row) for row in layers.upper))

    def test_streams_that_do_not_change_stand_still_around_the_middle(self):
        layers = stack_streams([[2.0, 2.0, 2.0], [3.0, 3.0, 3.0]])
        self.assertEqual((-2.5, 2.5), (layers.low, layers.high))
        self.assertEqual(1, len({layers.lower[i][j] for i in range(2) for j in (0, 1, 2)} & {-2.5}))

    def test_the_stack_grows_on_both_sides_when_the_total_grows(self):
        layers = stack_streams([[1.0, 4.0], [1.0, 4.0]])
        first_gap = layers.upper[layers.order[-1]][0] - layers.lower[layers.order[0]][0]
        last_gap = layers.upper[layers.order[-1]][1] - layers.lower[layers.order[0]][1]
        self.assertEqual((2.0, 8.0), (first_gap, last_gap))
        self.assertAlmostEqual(-layers.lower[layers.order[0]][1], layers.upper[layers.order[-1]][1])   # no drift

    def test_a_lone_stream_that_grows_grows_on_both_sides_of_the_middle(self):
        layers = stack_streams([[1.0, 3.0, 2.0]])
        middles = [(layers.lower[0][j] + layers.upper[0][j]) / 2 for j in range(3)]
        self.assertEqual([0.0, 0.0, 0.0], middles)

    def test_the_baseline_is_the_one_that_keeps_the_weighted_slope_of_the_layers_at_zero(self):
        # The wiggle baseline (Byron and Wattenberg): at each period the thickness-weighted sum of how much the middle of
        # every layer moved is zero, so the layers do not all drift the same way. Without the baseline it is not.
        rng = random.Random(5)
        series = [[rng.random() * 10 for _ in range(9)] for _ in range(5)]
        layers = stack_streams(series)
        for j in range(1, 9):
            moved = sum(series[i][j] * ((layers.lower[i][j] + layers.upper[i][j]) / 2
                                        - (layers.lower[i][j - 1] + layers.upper[i][j - 1]) / 2)
                        for i in range(5))
            self.assertAlmostEqual(0.0, moved, places=9)

    def test_a_stream_of_zeros_has_no_thickness(self):
        layers = stack_streams([[0.0, 0.0], [2.0, 3.0]])
        self.assertEqual(layers.lower[0], layers.upper[0])

    def test_nothing_gives_empty_layers(self):
        self.assertEqual((0.0, 0.0), (stack_streams([]).low, stack_streams([]).high))
        layers = stack_streams([[], []])
        self.assertEqual(((), ()), layers.lower)


class TestTheCurve(TestCase):
    def test_it_passes_through_every_point(self):
        xs, ys = [0.0, 1.0, 2.5, 4.0], [3.0, 7.0, 2.0, 2.0]
        for x, y in zip(xs, ys):
            self.assertAlmostEqual(y, curve_value(xs, ys, x))

    def test_it_never_goes_beyond_the_points_it_joins(self):
        rng = random.Random(11)
        xs = [float(i) for i in range(12)]
        ys = [rng.random() * 100 for _ in xs]
        for i in range(len(xs) - 1):
            low, high = sorted((ys[i], ys[i + 1]))
            for step in range(21):
                value = curve_value(xs, ys, xs[i] + step / 20)
                self.assertGreaterEqual(value, low - 1e-9)
                self.assertLessEqual(value, high + 1e-9)

    def test_a_peak_is_flat_and_a_slope_goes_on(self):
        slopes = monotone_slopes([0, 1, 2, 3], [0, 5, 0, -4])
        self.assertEqual(0.0, slopes[1])                      # the peak
        self.assertLess(slopes[2], 0)
        self.assertEqual(0.0, monotone_slopes([0, 1, 2], [4, 4, 4])[1])

    def test_a_curve_through_a_straight_line_is_the_line(self):
        xs, ys = [0.0, 1.0, 2.0, 3.0], [1.0, 3.0, 5.0, 7.0]
        for x in (0.3, 1.5, 2.9):
            self.assertAlmostEqual(1 + 2 * x, curve_value(xs, ys, x))

    def test_the_pieces_are_the_curve(self):
        xs, ys = [0.0, 2.0, 5.0], [1.0, 6.0, 2.0]
        pieces = smooth_segments(xs, ys)
        self.assertEqual(2, len(pieces))
        self.assertEqual([(2.0, 6.0), (5.0, 2.0)], [piece[2] for piece in pieces])
        # The middle of the first piece (t = 1/2) is where the curve is at the middle of its two points
        c1, c2, end = pieces[0]
        middle_x = (xs[0] + 3 * c1[0] + 3 * c2[0] + end[0]) / 8
        middle_y = (ys[0] + 3 * c1[1] + 3 * c2[1] + end[1]) / 8
        self.assertAlmostEqual(1.0, middle_x)
        self.assertAlmostEqual(curve_value(xs, ys, middle_x), middle_y)

    def test_fewer_than_two_points_have_no_pieces(self):
        self.assertEqual([], smooth_segments([1.0], [5.0]))
        self.assertEqual([], smooth_segments([], []))
        self.assertEqual(0.0, curve_value([], [], 3.0))
        self.assertEqual(5.0, curve_value([1.0], [5.0], 9.0))


class TestSmoothing(TestCase):
    def test_no_smoothing_leaves_the_series_alone(self):
        self.assertEqual([1.0, 5.0, 0.0, 2.0], smooth_series([1, 5, 0, 2], 0))
        self.assertEqual([4.0], smooth_series([4], 3))
        self.assertEqual([], smooth_series([], 3))

    def test_a_constant_series_stays_constant_even_at_the_ends(self):
        for value in smooth_series([3.0] * 12, 2.5):
            self.assertAlmostEqual(3.0, value)

    def test_a_spike_is_spread_to_the_days_beside_it(self):
        spike = [0.0] * 41
        spike[20] = 100.0
        smoothed = smooth_series(spike, 2.5)
        self.assertLess(smoothed[20], 100.0)
        self.assertGreater(smoothed[19], 0.0)
        self.assertGreater(smoothed[22], 0.0)
        self.assertAlmostEqual(smoothed[18], smoothed[22])                      # symmetric
        self.assertAlmostEqual(100.0, sum(smoothed))                            # nothing is lost far from an end
        self.assertEqual(max(smoothed), smoothed[20])

    def test_nothing_goes_below_zero_or_above_the_largest_value(self):
        rng = random.Random(9)
        values = [rng.random() * 50 if rng.random() < 0.3 else 0.0 for _ in range(60)]
        smoothed = smooth_series(values, 2.5)
        self.assertEqual(60, len(smoothed))
        self.assertGreaterEqual(min(smoothed), 0.0)
        self.assertLessEqual(max(smoothed), max(values) + 1e-9)

    def test_a_wider_window_is_calmer(self):
        rng = random.Random(4)
        values = [rng.random() * 50 if rng.random() < 0.3 else 0.0 for _ in range(60)]

        def roughness(series):
            return sum(abs(b - a) for a, b in zip(series, series[1:]))
        self.assertLess(roughness(smooth_series(values, 1.0)), roughness(values))
        self.assertLess(roughness(smooth_series(values, 3.0)), roughness(smooth_series(values, 1.0)))

    def test_the_ends_are_mirrored_so_no_money_is_lost_there(self):
        # A spike at the very first or last day: with the window cut short at the edge, a fifth of it used to go missing
        for index in (0, 1, 29):
            spike = [0.0] * 30
            spike[index] = 100.0
            self.assertAlmostEqual(100.0, sum(smooth_series(spike, 2.5)), msg=index)

    def test_the_total_is_kept_for_any_series(self):
        rng = random.Random(21)
        for sigma in (0.7, 2.5, 6.0):
            for length in (2, 3, 7, 40):
                values = [rng.random() * 50 if rng.random() < 0.4 else 0.0 for _ in range(length)]
                self.assertAlmostEqual(sum(values), sum(smooth_series(values, sigma)), msg=(sigma, length))

    def test_the_first_value_is_not_pulled_towards_zero(self):
        smoothed = smooth_series([10.0, 10.0, 10.0, 0.0, 0.0, 0.0, 0.0, 0.0], 1.0)
        self.assertGreater(smoothed[0], 9.0)
