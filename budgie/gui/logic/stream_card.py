"""
budgie/gui/logic/stream_card.py

What the streams card of the Overview shows, without any Qt: the choices of its options button (each one a filter on the
entries it is given), the length of a period when the person leaves it to the card, the words for a stream and a
period, and the figure itself, with the smallest streams folded into one.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Optional

from budgie.analysis.aggregate import Period, by_category
from budgie.analysis.entries import CategoryView, Entry
from budgie.analysis.measures import SliceKind, drill_key
from budgie.analysis.streams import category_streams
from budgie.gui.logic.dashboard_data import MAX_PERIODS, line_name, period_end
from budgie.gui.logic.stream_geometry import smooth_series
from budgie.ledger.records.categories import CategoryType
from budgie.ledger.ids import CategoryId

#: The kinds of money the card can follow: the first option is the one it starts with. Each one keeps only the entries
#: of that type.
FLOWS: tuple[tuple[CategoryType, str], ...] = (
    (CategoryType.Expense, "Expenses"),
    (CategoryType.Income, "Income"),
    (CategoryType.Savings, "Savings"),
)

#: The length of a period: ``None`` leaves the choice to ``choose_period``.
PERIODS: tuple[tuple[Optional[Period], str], ...] = (
    (None, "Automatic periods"),
    (Period.DAY, "Daily"),
    (Period.WEEK, "Weekly"),
    (Period.MONTH, "Monthly"),
)

#: The most streams drawn; the smallest ones beyond that fold into one called "Other".
MAX_STREAMS = 8

#: How much a figure is smoothed before it is drawn, as the width of the Gaussian window in periods (see
#: ``stream_geometry.smooth_series``). A day is too noisy to draw as it is: most days have no spending in most
#: categories, so the bands would be spikes. Weeks and months are drawn as they are.
SMOOTHING: dict[Period, float] = {Period.DAY: 2.5}

#: A stream needs at least this many periods to have a shape.
MIN_PERIODS = 2

_AUTO_DAYS = 21          # up to this many days of data a period is a day
_AUTO_WEEKS_DAYS = 150   # up to this many a week; after that a month


@dataclass(frozen=True)
class Band:
    """One stream of the figure.

    Attributes
    ----------
    key : object
        The category bucket (``Entry.category_key``), or ``"other"`` for the folded streams.
    label : str
        The name of the category.
    amounts : tuple[float, ...]
        What it counted for in each period, as magnitudes: the figures of the tooltip and the legend.
    shape : tuple[float, ...]
        What the chart draws: ``amounts`` smoothed (see ``SMOOTHING``); empty when the band is drawn as it is.
    size : float
        The sum of ``amounts``.
    count : int
        The transactions behind it.
    filter_keys : frozenset[object]
        The category filter keys a click sends to the Transactions tab.
    drillable : bool
        Whether a click opens the category's subcategories (a category that has some), as on the pie.
    tone_index, tone_count : int
        For a subcategory, its place among its siblings and their number: the card spreads the lightness of the
        category's colour across them.
    """

    key: object
    label: str
    amounts: tuple[float, ...]
    size: float
    count: int
    filter_keys: frozenset[object]
    shape: tuple[float, ...] = ()
    drillable: bool = False
    tone_index: int = 0
    tone_count: int = 1

    @property
    def drawn(self) -> tuple[float, ...]:
        """What the chart draws for the band: its ``shape`` when it is smoothed, else its ``amounts``."""
        return self.shape or self.amounts


@dataclass(frozen=True)
class Figure:
    """Everything the chart draws.

    Attributes
    ----------
    flow : CategoryType
        The kind of money.
    period : Period
        The length of a period.
    starts : tuple[date, ...]
        The first day of each period, oldest first.
    bands : tuple[Band, ...]
        The streams, largest first (the folded one last). Empty when there is nothing to draw.
    """

    flow: CategoryType
    period: Period
    starts: tuple[date, ...]
    bands: tuple[Band, ...]

    @property
    def drawable(self) -> bool:
        """Whether there are enough periods and at least one stream for a shape."""
        return len(self.starts) >= MIN_PERIODS and bool(self.bands)

    @property
    def smoothed(self) -> bool:
        """Whether the bands are drawn smoothed, and so differ from the figures of the tooltip."""
        return SMOOTHING.get(self.period, 0.0) > 0


def choose_period(first: date, last: date) -> Period:
    """The length of a period for data that runs over some days, so the figure has a shape to show.

    Parameters
    ----------
    first, last : date
        The first and the last day of the data (``first`` is not after ``last``).

    Returns
    -------
    Period
        A day for three weeks or less, a week up to about five months, a month for more.
    """
    days = (last - first).days + 1
    if days <= _AUTO_DAYS:
        return Period.DAY
    return Period.WEEK if days <= _AUTO_WEEKS_DAYS else Period.MONTH


def title(flow: CategoryType, drilled: Optional[str] = None) -> str:
    """The heading of the card.

    Parameters
    ----------
    flow : CategoryType
        The kind of money.
    drilled : Optional[str]
        The name of the category that is open, or ``None`` at the top level.

    Returns
    -------
    str
        ``"Expenses over time"``, or ``"Expenses › Food over time"`` inside a category.
    """
    name = dict(FLOWS).get(flow, flow.value)
    return f"{name} over time" if drilled is None else f"{name} › {drilled} over time"


def empty_message(figure: Figure, drilled: Optional[str] = None) -> str:
    """What the chart says when it has nothing to draw.

    Parameters
    ----------
    figure : Figure
        A figure that is not ``drawable``.
    drilled : Optional[str]
        The name of the category that is open, or ``None``.

    Returns
    -------
    str
        That there is none of this kind of money in the filters, or that the data is too short for a stream (one period).
    """
    if not figure.bands and drilled is not None:
        return f"No transactions for {drilled} in the current filters"
    if not figure.bands:
        return f"No {dict(FLOWS).get(figure.flow, figure.flow.value).lower()} in the current filters"
    return "Too short to draw a stream. Widen the date range or choose a shorter period."


def stream_name(key: object, view: CategoryView) -> str:
    """The name of a stream, as the breakdown names its slice.

    Parameters
    ----------
    key : object
        ``"uncat"``, ``("cat", id)`` or ``("type", name)``; inside a category ``("sub", id, name)`` or
        ``("direct", category_id)``.
    view : CategoryView
        Names the categories.

    Returns
    -------
    str
        The name of the category or subcategory, ``"Uncategorized"``, ``"Directly assigned"``, or the type with
        ``"(type-level)"``.
    """
    if key == "uncat":
        return line_name(SliceKind.UNCATEGORIZED, "")
    assert isinstance(key, tuple)
    if key[0] == "type":
        return line_name(SliceKind.TYPE, str(key[1]))
    if key[0] == "sub":
        return line_name(SliceKind.SUBCATEGORY, str(key[2]))
    if key[0] == "direct":
        return line_name(SliceKind.DIRECT, "")
    category_id: CategoryId = key[1]
    path = view.path(category_id)
    return line_name(SliceKind.CATEGORY, path[-1] if path else "")


def period_text(start: date, period: Period) -> str:
    """A period in words, for a tooltip: a day, two days for a week, a month with its year.

    Parameters
    ----------
    start : date
        The first day of the period.
    period : Period
        Its length.

    Returns
    -------
    str
        ``"Mar 02, 2026"``, ``"Mar 02 – Mar 08, 2026"`` or ``"March 2026"``.
    """
    if period is Period.MONTH:
        return start.strftime("%B %Y")
    if period is Period.WEEK:
        end = period_end(start, period.value)
        first = start.strftime("%b %d")
        return f"{first} – {end.strftime('%b %d, %Y')}"
    return start.strftime("%b %d, %Y")


def axis_labels(starts: tuple[date, ...], period: Period, room: int) -> list[tuple[int, str]]:
    """The periods that get a label under the figure, evenly spaced so that no two labels touch.

    Parameters
    ----------
    starts : tuple[date, ...]
        The first day of each period.
    period : Period
        Its length.
    room : int
        The most labels that fit side by side, as wide as the figure is.

    Returns
    -------
    list[tuple[int, str]]
        ``(index of the period, text)`` for the first period and every ``n``-th one after it, where ``n`` is the smallest
        step that gives no more than ``room`` labels. The last period has a label only when the step reaches it.
    """
    count = len(starts)
    if count == 0 or room < 1:
        return []
    step = -(-count // room)                       # ceiling: the labels are at least ``count / room`` periods apart
    fmt = "%b %Y" if period is Period.MONTH else "%b %d"
    return [(i, starts[i].strftime(fmt)) for i in range(0, count, step)]


def build_figure(entries: list[Entry], flow: CategoryType, choice: Optional[Period], view: CategoryView,
                 drilled: Optional[CategoryId] = None) -> Figure:
    """The figure for the entries in scope.

    Parameters
    ----------
    entries : list[Entry]
        The entries that every filter lets through; only the ones of ``flow`` are used.
    flow : CategoryType
        The kind of money to follow (the card's option).
    choice : Optional[Period]
        The length of a period, or ``None`` to have ``choose_period`` take it from the days the entries cover.
    view : CategoryView
        Names the categories.
    drilled : Optional[CategoryId]
        A category that is open: its subcategories are the streams, and what is filed at the category itself is one
        more (the slices of the donut when it is opened). ``None`` for one stream for each category.

    Returns
    -------
    Figure
        The streams, largest first, at most ``MAX_STREAMS`` of them (the smallest folded into ``"Other (n)"``), over the
        most recent ``MAX_PERIODS`` periods. A figure with nothing to draw has no bands.
    """
    if drilled is not None and not any(group.id == drilled for group in view.groups()):
        return Figure(flow, choice or Period.MONTH, (), ())               # the category is gone
    key_of = by_category if drilled is None else drill_key(drilled)
    chosen = [entry for entry in entries if entry.flow == flow and key_of(entry) is not None]
    if not chosen:
        return Figure(flow, choice or Period.MONTH, (), ())
    days = [entry.txn.date.date() for entry in chosen]
    period = choice if choice is not None else choose_period(min(days), max(days))
    streams = category_streams(chosen, flow, period, drilled)
    keep = slice(-MAX_PERIODS, None)
    starts = streams.starts[keep]

    openable = {group.id for group in view.groups() if group.subs}
    siblings = {}
    if drilled is not None:
        group = next(group for group in view.groups() if group.id == drilled)
        siblings = {sub_id: (i, len(group.subs)) for i, (sub_id, _) in enumerate(group.subs)}
    sigma = SMOOTHING.get(period, 0.0)
    bands: list[Band] = []
    for s in streams.streams:
        key = s.key
        assert isinstance(key, (str, tuple))
        keys: frozenset[object] = frozenset({key})
        index, count = 0, 1
        if isinstance(key, tuple) and key[0] == "sub":
            keys = frozenset({("sub", key[1])})
            index, count = siblings.get(key[1], (0, 1))
        elif isinstance(key, tuple) and key[0] == "direct":
            keys = frozenset({("direct", drilled)})
        amounts = tuple(float(a) for a in s.amounts[keep])
        bands.append(Band(key, stream_name(key, view), amounts,
                          float(sum(s.amounts[keep], start=0)), s.total.count, keys,
                          shape=tuple(smooth_series(amounts, sigma)) if sigma > 0 else (),
                          drillable=drilled is None and isinstance(key, tuple) and key[0] == "cat" and key[1] in openable,
                          tone_index=index, tone_count=count))
    if len(bands) > MAX_STREAMS:
        rest = bands[MAX_STREAMS - 1:]
        bands = bands[:MAX_STREAMS - 1] + [Band(
            "other", f"Other ({len(rest)})",
            tuple(sum(column) for column in zip(*(band.amounts for band in rest))),
            sum(band.size for band in rest), sum(band.count for band in rest),
            frozenset().union(*(band.filter_keys for band in rest)),
            shape=tuple(sum(column) for column in zip(*(band.drawn for band in rest))) if sigma > 0 else ())]
    return Figure(flow, period, starts, tuple(bands))


__all__ = ["Band", "FLOWS", "Figure", "MAX_STREAMS", "MIN_PERIODS", "PERIODS", "SMOOTHING", "axis_labels", "build_figure",
           "choose_period", "empty_message", "period_text", "stream_name", "title"]
