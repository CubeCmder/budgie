"""
budgie/gui/widgets/stream_chart.py

The streamgraph of the Overview's streams card: one smooth band for each category, stacked around a middle line, wider
where the category counted for more money. The numbers (order, baseline, curve) come from ``logic.stream_geometry``;
this widget only turns them into pixels, finds the band under the pointer and says what it is.
"""
from __future__ import annotations

from collections.abc import Sequence
from typing import Optional

from PyQt5.QtCore import QEvent, QPoint, QPointF, QRectF, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QFontMetricsF, QMouseEvent, QPainter, QPainterPath, QPaintEvent, QPen
from PyQt5.QtWidgets import QSizePolicy, QWidget

from budgie.gui.app import BudgieApp
from budgie.gui.logic.money import fmt_money
from budgie.gui.logic.stream_card import Figure, axis_labels, period_text
from budgie.gui.logic.stream_geometry import Layers, curve_value, smooth_segments, stack_streams


class StreamChart(QWidget):
    """A streamgraph of the bands of a ``Figure``.

    The band under the pointer stays in full colour while the others fade, a thin line marks the period it is over, and a
    box beside the pointer says the category, the period, the amount and its share of the period. A click on a band emits
    ``bandClicked`` with its index in ``Figure.bands``.

    The box is drawn by the chart and not by ``QToolTip``: a tooltip is rebuilt by the style sheet of the app at every call
    (about 190 ms), and the box changes whenever the pointer crosses into another period, which made the app stall.

    Signals
    -------
    bandClicked : pyqtSignal(int)
        The index of the band that was clicked.
    """

    bandClicked = pyqtSignal(int)

    _MARGIN_LEFT, _MARGIN_TOP, _MARGIN_RIGHT, _MARGIN_BOTTOM = 6, 8, 6, 24    # the room around the figure, in pixels
    _LABEL_WIDTH = 78                                                        # the room one axis label needs
    _FADE = 0.38                                                             # opacity of the bands the pointer is not over
    _TIP_PAD, _TIP_GAP = 8, 14                                               # inside the box, and from the pointer to it

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(230)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMouseTracking(True)
        self._figure: Optional[Figure] = None
        self._colors: list[str] = []
        self._layers: Optional[Layers] = None
        self._empty_text = ""
        self._hover: Optional[tuple[int, int]] = None      # (band, period) under the pointer
        self._pointer = QPoint()                           # where the pointer is, for the box beside it

    def set_figure(self, figure: Figure, colors: Sequence[str], empty_text: str) -> None:
        """Show another figure.

        Parameters
        ----------
        figure : Figure
            The streams to draw; nothing is drawn (and ``empty_text`` shows) when it is not ``drawable``.
        colors : Sequence[str]
            The colour of each band of the figure, as hex text, in the order of ``figure.bands``.
        empty_text : str
            What to say when there is nothing to draw.
        """
        self._figure = figure
        self._colors = list(colors)
        self._layers = stack_streams([band.drawn for band in figure.bands]) if figure.drawable else None
        self._empty_text = empty_text
        self._hover = None
        self.update()

    def bands_drawn(self) -> int:
        """How many bands are on the figure (0 when it shows the empty text)."""
        return len(self._figure.bands) if self._layers is not None and self._figure is not None else 0

    def band_at(self, pos: QPoint) -> Optional[tuple[int, int]]:
        """The band and the period under a point.

        Parameters
        ----------
        pos : QPoint
            A point of the widget.

        Returns
        -------
        Optional[tuple[int, int]]
            ``(index of the band, index of the nearest period)``, or ``None`` when the point is off the figure.
        """
        curves = self._curves()
        if curves is None:
            return None
        xs, tops, bottoms = curves
        if not xs[0] <= pos.x() <= xs[-1]:
            return None
        step = xs[1] - xs[0]
        period = min(len(xs) - 1, max(0, round((pos.x() - xs[0]) / step)))
        for band in range(len(tops)):
            if curve_value(xs, tops[band], pos.x()) <= pos.y() <= curve_value(xs, bottoms[band], pos.x()):
                return band, period
        return None

    # ── Geometry ─────────────────────────────────────────────────────────────

    def _plot(self) -> QRectF:
        """The rectangle the figure fills."""
        return QRectF(self._MARGIN_LEFT, self._MARGIN_TOP,
                      max(1, self.width() - self._MARGIN_LEFT - self._MARGIN_RIGHT),
                      max(1, self.height() - self._MARGIN_TOP - self._MARGIN_BOTTOM))

    def _curves(self) -> Optional[tuple[list[float], list[list[float]], list[list[float]]]]:
        """The points of every band edge in pixels: the positions of the periods, the top and the bottom of each band.

        Returns
        -------
        Optional[tuple[list[float], list[list[float]], list[list[float]]]]
            ``(xs, tops, bottoms)`` with one row of ``y`` for each band (a top has a smaller ``y`` than its bottom), or
            ``None`` when nothing is drawn.
        """
        figure, layers = self._figure, self._layers
        if figure is None or layers is None:
            return None
        plot = self._plot()
        count = len(figure.starts)
        xs = [plot.left() + i * plot.width() / (count - 1) for i in range(count)]
        reach = layers.high - layers.low
        scale = plot.height() / reach if reach > 0 else 1.0
        middle = (layers.high + layers.low) / 2                    # the value that sits at the centre of the plot
        centre = plot.center().y()
        tops = [[centre - scale * (value - middle) for value in row] for row in layers.upper]
        bottoms = [[centre - scale * (value - middle) for value in row] for row in layers.lower]
        return xs, tops, bottoms

    def _band_path(self, xs: Sequence[float], top: Sequence[float], bottom: Sequence[float]) -> QPainterPath:
        """The outline of a band: its top edge left to right, then its bottom edge right to left, both smooth.

        Parameters
        ----------
        xs : Sequence[float]
            The positions of the periods.
        top, bottom : Sequence[float]
            The pixel row of the top and of the bottom of the band at each period.

        Returns
        -------
        QPainterPath
            A closed path. Two bands that share an edge share its points and its curve, so they meet without a gap.
        """
        path = QPainterPath(QPointF(xs[0], top[0]))
        for first, second, end in smooth_segments(xs, top):
            path.cubicTo(QPointF(*first), QPointF(*second), QPointF(*end))
        path.lineTo(QPointF(xs[-1], bottom[-1]))
        # The bottom edge back: the same pieces, each one walked from its end to its start
        pieces = list(zip(smooth_segments(xs, bottom), zip(xs, bottom)))
        for (first, second, _end), origin in reversed(pieces):
            path.cubicTo(QPointF(*second), QPointF(*first), QPointF(*origin))
        path.closeSubpath()
        return path

    # ── Painting ─────────────────────────────────────────────────────────────

    def paintEvent(self, event: Optional[QPaintEvent]) -> None:
        app = BudgieApp.instance()
        p, t = app.palette, app.typo
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        curves = self._curves()
        figure, layers = self._figure, self._layers
        if curves is None or figure is None or layers is None:
            painter.setFont(QFont(t.family, t.size_body))
            painter.setPen(QColor(p.text_hint))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self._empty_text)
            painter.end()
            return

        xs, tops, bottoms = curves
        focus = self._hover[0] if self._hover is not None else None
        separator = QPen(QColor(p.surface), 1.2)
        for band in layers.order:                                # bottom to top; the edges are shared, so order is cosmetic
            color = QColor(self._colors[band])
            if focus is not None and band != focus:
                color.setAlphaF(self._FADE)
            painter.setPen(separator)
            painter.setBrush(color)
            painter.drawPath(self._band_path(xs, tops[band], bottoms[band]))

        plot = self._plot()
        if self._hover is not None:                              # the period under the pointer
            x = xs[self._hover[1]]
            painter.setPen(QPen(QColor(p.text_muted), 1, Qt.PenStyle.DashLine))
            painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))

        painter.setFont(QFont(t.family, t.size_xs))
        painter.setPen(QColor(p.text_hint))
        for index, text in axis_labels(figure.starts, figure.period, max(1, int(plot.width() // self._LABEL_WIDTH))):
            x = xs[index]
            box = QRectF(x - self._LABEL_WIDTH / 2, plot.bottom() + 4, self._LABEL_WIDTH, 16)
            align = int(Qt.AlignmentFlag.AlignCenter)
            if box.left() < 0:                                   # at an end the text starts or stops at the edge of the
                box.moveLeft(0)                                  # widget, so it stays near its period instead of sliding
                align = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            elif box.right() > self.width():
                box.moveRight(self.width())
                align = int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            painter.drawText(box, align, text)
        self._draw_tip(painter)
        painter.end()

    # ── Interaction ──────────────────────────────────────────────────────────

    def mouseMoveEvent(self, event: Optional[QMouseEvent]) -> None:
        if event is None:
            return
        self._pointer = event.pos()
        found = self.band_at(self._pointer)
        self.setCursor(Qt.CursorShape.PointingHandCursor if found is not None else Qt.CursorShape.ArrowCursor)
        moved = found is not None or self._hover is not None          # the box follows the pointer while it is over a band
        self._hover = found
        if moved:
            self.update()
        super().mouseMoveEvent(event)

    def _tip_font(self, bold: bool = False) -> QFont:
        """The font of the box beside the pointer."""
        app = BudgieApp.instance()
        font = QFont(app.typo.family, app.typo.size_sm)
        font.setBold(bold)
        return font

    def tip_box(self) -> Optional[QRectF]:
        """Where the box beside the pointer is.

        Returns
        -------
        Optional[QRectF]
            The rectangle, in the coordinates of the widget: to the right of the pointer, or to its left when that would
            run out of the widget, and kept inside it from top to bottom. ``None`` when the pointer is over no band.
        """
        if self._hover is None:
            return None
        lines = self.tip(*self._hover).split("\n")
        heading, body = QFontMetricsF(self._tip_font(True)), QFontMetricsF(self._tip_font())
        width = max([heading.horizontalAdvance(lines[0])] + [body.horizontalAdvance(line) for line in lines[1:]])
        width += 2 * self._TIP_PAD
        height = heading.height() + body.height() * (len(lines) - 1) + 2 * self._TIP_PAD
        x = float(self._pointer.x() + self._TIP_GAP)
        if x + width > self.width():
            x = self._pointer.x() - self._TIP_GAP - width
        y = self._pointer.y() - height / 2
        return QRectF(max(0.0, x), min(max(0.0, y), max(0.0, self.height() - height)), width, height)

    def _draw_tip(self, painter: QPainter) -> None:
        """Draw the box beside the pointer: the heading, then the amount, then (when smoothed) the note in muted ink."""
        box = self.tip_box()
        if box is None or self._hover is None:
            return
        app = BudgieApp.instance()
        p = app.palette
        painter.setPen(QPen(QColor(p.border), 1))
        painter.setBrush(QColor(p.surface))
        painter.drawRoundedRect(box, app.sizing.radius_sm, app.sizing.radius_sm)
        y = box.top() + self._TIP_PAD
        for index, line in enumerate(self.tip(*self._hover).split("\n")):
            font = self._tip_font(index == 0)
            metrics = QFontMetricsF(font)
            painter.setFont(font)
            painter.setPen(QColor(p.text_muted if index >= 2 else p.text_primary))
            painter.drawText(QPointF(box.left() + self._TIP_PAD, y + metrics.ascent()), line)
            y += metrics.height()

    def tip(self, band: int, period: int) -> str:
        """What the tooltip says for a band at a period.

        Parameters
        ----------
        band : int
            The index of the band in ``Figure.bands``.
        period : int
            The index of the period.

        Returns
        -------
        str
            The category and the period on the first line, then the amount and its share of the period, then (for days,
            which are drawn smoothed) a note that says so; the lines are separated by a newline.
        """
        assert self._figure is not None
        bands = self._figure.bands
        amount = bands[band].amounts[period]
        total = sum(other.amounts[period] for other in bands)
        share = f" · {100 * amount / total:.0f}% of the period" if total > 0 else ""
        text = f"{bands[band].label} — {period_text(self._figure.starts[period], self._figure.period)}\n{fmt_money(amount)}{share}"
        # The shape is smoothed and the figures are not: say so, or the width of a band would look like the amount
        return text + "\nStream drawn smoothed; the amount is the day's." if self._figure.smoothed else text

    def leaveEvent(self, event: Optional[QEvent]) -> None:
        self._hover = None
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event: Optional[QMouseEvent]) -> None:
        if event is not None and event.button() == Qt.MouseButton.LeftButton:
            found = self.band_at(event.pos())
            if found is not None:
                self.bandClicked.emit(found[0])
                return
        super().mousePressEvent(event)


__all__ = ["StreamChart"]
