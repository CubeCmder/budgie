"""
budgie/gui/logic/stream_geometry.py

The shape of a streamgraph, without any Qt: in what order the streams are stacked, where the stack stands at each period
(so the whole figure meanders around a middle line instead of sitting on an axis), and the cubic curve that passes
through the points of an edge without overshooting them. The widget turns the numbers into a painter path.

Stacking follows Byron and Wattenberg, "Stacked Graphs - Geometry & Aesthetics" (2008): *inside-out* order puts the
streams that peak early or late on the outside and the ones that peak in the middle at the centre, and the *wiggle*
baseline moves the stack from one period to the next so that the slopes of the layers change as little as they can.
"""
from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class Layers:
    """Where each stream stands, period by period.

    Attributes
    ----------
    lower, upper : tuple[tuple[float, ...], ...]
        For each stream (in the order it was given) the bottom and the top of its band at each period. Edges are
        shared: the top of one band is the bottom of the next one up, to the last digit. ``upper - lower`` is the
        stream's amount. A larger number is higher on the figure.
    order : tuple[int, ...]
        The indices of the streams from the bottom of the figure to the top.
    low, high : float
        The lowest bottom and the highest top of the whole figure.
    """

    lower: tuple[tuple[float, ...], ...]
    upper: tuple[tuple[float, ...], ...]
    order: tuple[int, ...]
    low: float
    high: float


def inside_out_order(series: Sequence[Sequence[float]]) -> list[int]:
    """Order the streams from the bottom of the figure to the top, the biggest peaks at the centre.

    Parameters
    ----------
    series : Sequence[Sequence[float]]
        The amounts of each stream, one per period; every stream has the same number of periods.

    Returns
    -------
    list[int]
        Every index of ``series`` once. The streams are taken by the period of their peak, earliest first, and each goes
        to the lighter side (bottom or top) of what has been placed, so the two sides stay about equal and the latest
        peaks end up at the outer edge of the side they went to.
    """
    peaks = [max(range(len(row)), key=lambda j: row[j]) if row else 0 for row in series]
    sums = [sum(row) for row in series]
    bottoms: list[int] = []
    tops: list[int] = []
    below = above = 0.0
    for i in sorted(range(len(series)), key=lambda k: (peaks[k], k)):
        if above < below:
            above += sums[i]
            tops.append(i)
        else:
            below += sums[i]
            bottoms.append(i)
    return bottoms[::-1] + tops


def stack_streams(series: Sequence[Sequence[float]]) -> Layers:
    """Stack the streams and place the stack at each period.

    Parameters
    ----------
    series : Sequence[Sequence[float]]
        The amount of each stream at each period, zero or more; every stream has the same number of periods.

    Returns
    -------
    Layers
        The bands of the streams. The bottom of the stack at the first period is zero; at each later one it moves by
        the weighted change of the layers' slopes (the wiggle baseline), then the whole figure is moved to be centred
        on zero. With no stream, or no period, the layers are empty and ``low`` and ``high`` are zero.
    """
    count = len(series)
    periods = len(series[0]) if count else 0
    if count == 0 or periods == 0:
        return Layers(tuple(() for _ in range(count)), tuple(() for _ in range(count)), tuple(range(count)), 0.0, 0.0)

    order = inside_out_order(series)
    base = [0.0] * periods
    for j in range(1, periods):
        weight = moved = 0.0
        for rank, i in enumerate(order):
            now, before = series[i][j], series[i][j - 1]
            # The slope of this layer's middle, counting the change of every layer below it
            slope = (now - before) / 2 + sum(series[k][j] - series[k][j - 1] for k in order[:rank])
            weight += now
            moved += slope * now
        base[j] = base[j - 1] - (moved / weight if weight else 0.0)

    lower: list[list[float]] = [[0.0] * periods for _ in range(count)]
    upper: list[list[float]] = [[0.0] * periods for _ in range(count)]
    for j in range(periods):
        edge = base[j]
        for i in order:
            lower[i][j] = edge
            edge += series[i][j]
            upper[i][j] = edge
    low = min(min(row) for row in lower)
    high = max(max(row) for row in upper)
    middle = (low + high) / 2
    if middle:
        lower = [[value - middle for value in row] for row in lower]
        # Shared edges stay shared: the same number is shifted, not recomputed
        upper = [[value - middle for value in row] for row in upper]
        low, high = low - middle, high - middle
    return Layers(tuple(tuple(row) for row in lower), tuple(tuple(row) for row in upper), tuple(order), low, high)


def smooth_series(values: Sequence[float], sigma: float) -> list[float]:
    """Smooth a series with a Gaussian window, for the periods that are too noisy to draw as they are (days).

    Parameters
    ----------
    values : Sequence[float]
        The amount at each period, zero or more.
    sigma : float
        The width of the window in periods: each value becomes the average of the values around it, the nearer ones
        counting more (the weight at ``d`` periods away is ``exp(-d^2 / (2 sigma^2))``, out to three sigma). Zero or less
        leaves the series as it is.

    Returns
    -------
    list[float]
        As many values as ``values``, none below zero and none above the largest. The series is mirrored at its ends, as if
        the day before the first were the first and the day after the last were the last, so a constant series stays
        constant, the ends are not pulled to zero, and the total is kept to the last digit: what is moved out of a peak goes
        to the days beside it, even at the edge of the figure.
    """
    n = len(values)
    if sigma <= 0 or n < 2:
        return [float(v) for v in values]
    reach = max(1, math.ceil(3 * sigma))
    weights = [math.exp(-(d * d) / (2 * sigma * sigma)) for d in range(reach + 1)]
    total = weights[0] + 2 * sum(weights[1:])
    period = 2 * n                                     # the series, then its mirror image, again and again

    def mirrored(j: int) -> float:
        m = j % period
        return float(values[m if m < n else period - 1 - m])

    return [sum(weights[abs(d)] * mirrored(i + d) for d in range(-reach, reach + 1)) / total for i in range(n)]


def monotone_slopes(xs: Sequence[float], ys: Sequence[float]) -> list[float]:
    """The slope of a smooth curve at each point, chosen so that the curve never overshoots its points.

    Parameters
    ----------
    xs : Sequence[float]
        The positions along the figure, increasing.
    ys : Sequence[float]
        The value at each position; as many as ``xs``.

    Returns
    -------
    list[float]
        One slope per point (Fritsch-Carlson). A point that is a peak or a valley of the data gets a flat tangent, so
        the curve between two points rises or falls and never rings.
    """
    n = len(xs)
    if n < 2:
        return [0.0] * n
    secants = [(ys[i + 1] - ys[i]) / (xs[i + 1] - xs[i]) for i in range(n - 1)]
    slopes = [secants[0]] + [0.0] * (n - 2) + [secants[-1]]
    for i in range(1, n - 1):
        if secants[i - 1] * secants[i] > 0:
            slopes[i] = (secants[i - 1] + secants[i]) / 2
    for i in range(n - 1):
        if secants[i] == 0:
            slopes[i] = slopes[i + 1] = 0.0
            continue
        a, b = slopes[i] / secants[i], slopes[i + 1] / secants[i]
        reach = a * a + b * b
        if reach > 9:                                   # outside the circle of radius 3: bring the tangents back in
            scale = 3 / reach ** 0.5
            slopes[i], slopes[i + 1] = scale * a * secants[i], scale * b * secants[i]
    return slopes


Point = tuple[float, float]


def smooth_segments(xs: Sequence[float], ys: Sequence[float]) -> list[tuple[Point, Point, Point]]:
    """The cubic Bezier pieces of a smooth curve through the points.

    Parameters
    ----------
    xs, ys : Sequence[float]
        The points, with ``xs`` increasing; see ``monotone_slopes``.

    Returns
    -------
    list[tuple[Point, Point, Point]]
        One ``(first control point, second control point, end point)`` for each gap between two points; the curve
        starts at ``(xs[0], ys[0])``. Empty for fewer than two points.
    """
    slopes = monotone_slopes(xs, ys)
    pieces = []
    for i in range(len(xs) - 1):
        reach = (xs[i + 1] - xs[i]) / 3
        pieces.append(((xs[i] + reach, ys[i] + slopes[i] * reach),
                       (xs[i + 1] - reach, ys[i + 1] - slopes[i + 1] * reach),
                       (xs[i + 1], ys[i + 1])))
    return pieces


def curve_value(xs: Sequence[float], ys: Sequence[float], x: float) -> float:
    """The height of the smooth curve at a position, for a pointer that asks which band it is over.

    Parameters
    ----------
    xs, ys : Sequence[float]
        The points of the curve, ``xs`` increasing.
    x : float
        The position; outside the first and last point the end value is returned.

    Returns
    -------
    float
        The value of the cubic piece (Hermite form) that holds ``x``; ``0.0`` for no points.
    """
    if not xs:
        return 0.0
    if x <= xs[0]:
        return float(ys[0])
    if x >= xs[-1]:
        return float(ys[-1])
    slopes = monotone_slopes(xs, ys)
    i = max(j for j in range(len(xs) - 1) if xs[j] <= x)
    width = xs[i + 1] - xs[i]
    t = (x - xs[i]) / width
    h00, h10 = 2 * t ** 3 - 3 * t ** 2 + 1, t ** 3 - 2 * t ** 2 + t
    h01, h11 = -2 * t ** 3 + 3 * t ** 2, t ** 3 - t ** 2
    return h00 * ys[i] + h10 * width * slopes[i] + h01 * ys[i + 1] + h11 * width * slopes[i + 1]


__all__ = ["Layers", "Point", "curve_value", "inside_out_order", "monotone_slopes", "smooth_segments", "smooth_series",
           "stack_streams"]
