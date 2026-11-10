"""
budgie/gui/style.py
Single source of truth for all visual design tokens, the global QSS stylesheet,
and the icon registry.

No Qt imports at module level — safe to use color/sizing constants in tests or
tooling that runs without a display. Qt types are imported lazily inside the
classes that need them (Icons, build_stylesheet callers).
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PyQt5.QtGui import QIcon


# ── Color palette ──────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class ColorPalette:
    """
    All color tokens. Mirrors src/budgeter/ui/theme.py so both frontends
    share the same design language.
    """

    # Sidebar (near-black frame; text tones derived to stay subdued at rest)
    sidebar_bg:          str = "#1C1C1A"
    sidebar_text:        str = "#B8B6B0"
    sidebar_section:     str = "#78766E"
    sidebar_hover:       str = "#2A2A27"
    sidebar_active_bg:   str = "#33332F"
    sidebar_active_text: str = "#FFFFFF"
    sidebar_divider:     str = "#2A2A27"

    # Main content
    main_bg:      str = "#F7F6F3"
    surface:      str = "#FFFFFF"
    border:       str = "#E8E6E0"
    text_primary: str = "#1A1A18"
    text_muted:   str = "#78766E"
    text_hint:    str = "#B0AEA6"

    # Semantic
    income:   str = "#1D9E75"
    expense:  str = "#D85A30"
    savings:  str = "#7F77DD"
    transfer: str = "#8B6914"
    amber:    str = "#BA7517"   # reserved for "needs attention"
    accent:   str = "#378ADD"   # selection, focus, manual categorization

    # Tints and inks that go with the colours above
    on_accent:      str = "#FFFFFF"   # text and icons on a coloured or dark fill
    accent_wash:    str = "#EEF4FB"   # the faint blue of a current row
    attention_wash: str = "#FAF3E6"   # the faint amber behind something that needs attention
    attention_text: str = "#633806"   # the dark amber of its text
    neutral:        str = "#888780"   # a type that carries no meaning of its own (Transfer)

    # The budgie itself (taken from the logo): used for the spinner, never for data
    brand_green: str = "#14A064"
    brand_gold:  str = "#F0C63C"

    def account_color(self, account_type: str) -> str:
        """Color for a given account type string."""
        return {
            "credit_card": self.expense,
            "checking":    self.text_primary,
            "savings":     self.savings,
            "investment":  self.income,
            "loan":        self.amber,
            "cash":        self.text_muted,
        }.get(account_type, self.text_muted)

    def signed_amount_color(self, amount: float) -> str:
        """Green for positive amounts, red for negative."""
        return self.income if amount >= 0 else self.expense


# ── Typography ─────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Typography:
    """Font family and size scale (in points)."""

    family: str = "Figtree"

    # Size scale
    size_xs:   int = 7    # section headings (uppercase, tracked)
    size_sm:   int = 8    # secondary / helper text
    size_body: int = 10   # default body
    size_md:   int = 11   # slightly elevated
    size_lg:   int = 12   # subtitles, toolbar labels
    size_h2:   int = 14   # card headings
    size_h1:   int = 16   # page titles

    # Weight scale (CSS-style numeric values — used in QSS font-weight)
    weight_normal:   int = 400
    weight_medium:   int = 500
    weight_semibold: int = 600
    weight_bold:     int = 700


# ── Sizing / spacing ───────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Sizing:
    """Fixed dimensions and spacing steps (all in pixels unless noted)."""

    # Layout
    sidebar_width:  int = 190
    toolbar_height: int = 44
    nav_item_height: int = 24

    # Icons
    icon_sm: int = 16
    icon_md: int = 20
    icon_lg: int = 32

    # Border radius
    radius_sm: int = 6
    radius_md: int = 8
    radius_lg: int = 12

    # Spacing
    spacing_xs:   int = 4
    spacing_sm:   int = 8
    spacing_md:   int = 16
    spacing_lg:   int = 20
    spacing_xl:   int = 28
    spacing_page: int = 32   # outer page padding


# ── Compiled resources ─────────────────────────────────────────────────────────

def _load_compiled_resources() -> bool:
    """
    Import the compiled resource module, registering the ``:/icons`` and
    ``:/ui`` prefixes with Qt.

    Returns
    -------
    bool
        ``True`` when the module is available (importing it auto-registers
        the resources); ``False`` when it has not been built.
    """
    try:
        import budgie.gui.resources_rc  # noqa: F401  (import registers)
        return True
    except ImportError:
        return False


# ── Icon registry ──────────────────────────────────────────────────────────────

class Icons:
    """
    Icon registry exposing every icon as a named attribute (e.g.
    ``icons.plus``, ``icons.filter``).

    Loads from the compiled resource module (``resources_rc.py``, prefix
    ``:/icons/`` — built by ``tools/build_resources.py``) so the same
    assets serve both this registry and stylesheet ``url(:/…)`` references.
    Falls back to scanning ``icons_dir`` on disk when the module has not
    been built.

    Icons with hyphens in filenames (e.g. ``bank-cards.png``) are stored in
    the internal map under their stem; access them via ``icons.get("bank-cards")``.

    Safe to construct even if neither source exists — returns null QIcons.
    """

    def __init__(self, icons_dir: Path) -> None:
        from PyQt5.QtCore import QDir
        from PyQt5.QtGui import QIcon

        self._map: dict[str, QIcon] = {}
        self._tinted: dict[tuple[str, str], "QIcon"] = {}
        self._state_tinted: dict[tuple[str, str, str], "QIcon"] = {}

        self.from_resources = _load_compiled_resources()
        if self.from_resources:
            names = sorted(QDir(":/icons").entryList(["*.png"], QDir.Files))
            sources = [(name[:-4], f":/icons/{name}") for name in names]
        elif icons_dir.is_dir():
            sources = [(png.stem, str(png)) for png in sorted(icons_dir.glob("*.png"))]
        else:
            sources = []

        for stem, path in sources:
            icon = QIcon(path)
            self._map[stem] = icon
            # Only set as attribute when the stem is a valid identifier
            if stem.isidentifier():
                setattr(self, stem, icon)

    def get(self, name: str) -> "QIcon":
        """Safe lookup — returns a null QIcon if ``name`` is not found."""
        from PyQt5.QtGui import QIcon
        return self._map.get(name, QIcon())

    def load(self, name: str) -> "QIcon":
        """Alias of :meth:`get`. Note: without it, ``icons.load`` would hit
        ``__getattr__`` and return a (non-callable) null QIcon."""
        return self.get(name)

    def tinted(self, name: str, color) -> "QIcon":
        """
        Return a copy of icon ``name`` recolored to ``color`` (hex string or
        QColor). Uses the source PNG's alpha channel as a mask, so the result
        is a uniform-color silhouette regardless of the source colors.

        Returns a null QIcon if ``name`` is not in the registry. Cached by
        (name, color hex) — repeated calls with the same args return the same
        QIcon instance.
        """
        from PyQt5.QtGui import QIcon, QColor

        source = self._map.get(name)
        if source is None or source.isNull():
            return QIcon()

        qcolor = color if isinstance(color, QColor) else QColor(color)
        key = (name, qcolor.name())
        cached = self._tinted.get(key)
        if cached is not None:
            return cached

        sizes = source.availableSizes()
        size = sizes[-1] if sizes else None
        pixmap = source.pixmap(size) if size is not None else source.pixmap()
        result = QIcon(self._recolor_pixmap(pixmap, qcolor))
        self._tinted[key] = result
        return result

    def state_tinted(self, name: str, off_color, on_color) -> "QIcon":
        """
        Two-state tinted icon for checkable buttons.

        Renders ``off_color`` at rest and ``on_color`` for the checked
        (``QIcon.On``) and hovered (``QIcon.Active``) states, so the icon
        lightens together with the QSS text color.

        Parameters
        ----------
        name : str
            Registry name of the source icon.
        off_color, on_color : str or QColor
            Tints for the resting and checked/hovered states.

        Returns
        -------
        QIcon
            The combined icon; null if ``name`` is not in the registry.
        """
        from PyQt5.QtGui import QIcon, QColor

        off_q = off_color if isinstance(off_color, QColor) else QColor(off_color)
        on_q = on_color if isinstance(on_color, QColor) else QColor(on_color)
        key = (name, off_q.name(), on_q.name())
        cached = self._state_tinted.get(key)
        if cached is not None:
            return cached

        off = self.tinted(name, off_q)
        on = self.tinted(name, on_q)
        if off.isNull():
            return QIcon()

        sizes = off.availableSizes()
        size = sizes[-1] if sizes else None
        off_pm = off.pixmap(size) if size is not None else off.pixmap()
        on_pm = on.pixmap(size) if size is not None else on.pixmap()

        icon = QIcon()
        icon.addPixmap(off_pm, QIcon.Normal, QIcon.Off)
        icon.addPixmap(on_pm, QIcon.Active, QIcon.Off)
        icon.addPixmap(on_pm, QIcon.Normal, QIcon.On)
        icon.addPixmap(on_pm, QIcon.Active, QIcon.On)
        self._state_tinted[key] = icon
        return icon

    @staticmethod
    def _recolor_pixmap(pixmap, color):
        from PyQt5.QtCore import Qt
        from PyQt5.QtGui import QPainter, QPixmap

        result = QPixmap(pixmap.size())
        result.setDevicePixelRatio(pixmap.devicePixelRatio())
        result.fill(Qt.transparent)
        painter = QPainter(result)
        painter.drawPixmap(0, 0, pixmap)
        painter.setCompositionMode(QPainter.CompositionMode_SourceIn)
        painter.fillRect(result.rect(), color)
        painter.end()
        return result

    def __getattr__(self, name: str) -> "QIcon":
        # Called only when normal attribute lookup fails (i.e. icon not loaded).
        from PyQt5.QtGui import QIcon
        return QIcon()

    # ── IDE type stubs (values are set dynamically in __init__) ──────────────
    add_bill:         "QIcon"
    bank_card:        "QIcon"
    bill:             "QIcon"
    calendar:         "QIcon"
    card:             "QIcon"
    card_front:       "QIcon"
    category:         "QIcon"
    chevron_down:     "QIcon"
    chevron_right:    "QIcon"
    chevron_up:       "QIcon"
    close_window:     "QIcon"
    coin:             "QIcon"
    collapse:         "QIcon"
    done:             "QIcon"
    download:         "QIcon"
    edit:             "QIcon"
    file_plain:       "QIcon"
    filter:           "QIcon"
    gear:             "QIcon"
    maximize_window:  "QIcon"
    minimize_window:  "QIcon"
    new_card:         "QIcon"
    pie_chart:        "QIcon"
    play:             "QIcon"
    plus:             "QIcon"
    refresh:          "QIcon"
    registry:         "QIcon"
    remove:           "QIcon"
    remove_bill:      "QIcon"
    revert:           "QIcon"
    search:           "QIcon"
    settings:         "QIcon"
    split:            "QIcon"
    substract:        "QIcon"
    upload:           "QIcon"
    wrench:           "QIcon"


# ── Painted vector icons ───────────────────────────────────────────────────────

def painted_icon(kind: str, color, px: int = 16) -> "QIcon":
    """
    Draw a simple line icon not covered by the PNG set and return a ``QIcon``.

    Rendered at 2x with a device pixel ratio tag so it stays crisp on
    high-DPI displays.

    Parameters
    ----------
    kind : str
        One of ``"folder"``, ``"plus"``, ``"close"``, ``"check"``,
        ``"chevrons_left"``, ``"chevrons_right"``, ``"funnel"``, ``"sort"``,
        ``"rows"``, ``"pencil"``, ``"arrow_right"``, ``"grid"`` (four tiles), ``"grip"`` (six dots: a handle
        to drag by).
    color : str or QColor
        Stroke color.
    px : int
        Logical icon size in pixels.

    Returns
    -------
    QIcon
        The rendered icon (empty for an unknown ``kind``).
    """
    from PyQt5.QtCore import Qt
    from PyQt5.QtGui import QIcon, QPixmap, QPainter, QPainterPath, QPen, QColor

    scale = 2
    pixmap = QPixmap(px * scale, px * scale)
    pixmap.setDevicePixelRatio(scale)
    pixmap.fill(Qt.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    pen = QPen(QColor(color) if not isinstance(color, QColor) else color, 1.6)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    painter.setPen(pen)

    # All shapes drawn in a 16x16 coordinate space, then scaled to px.
    painter.scale(px / 16.0, px / 16.0)
    path = QPainterPath()
    if kind == "folder":
        path.moveTo(2, 13)
        path.lineTo(2, 4)
        path.lineTo(6.5, 4)
        path.lineTo(8, 5.8)
        path.lineTo(14, 5.8)
        path.lineTo(14, 13)
        path.closeSubpath()
    elif kind == "plus":
        path.moveTo(8, 3.5);  path.lineTo(8, 12.5)
        path.moveTo(3.5, 8);  path.lineTo(12.5, 8)
    elif kind == "close":
        path.moveTo(4.5, 4.5);  path.lineTo(11.5, 11.5)
        path.moveTo(11.5, 4.5); path.lineTo(4.5, 11.5)
    elif kind == "check":
        path.moveTo(3.5, 8.5)
        path.lineTo(6.5, 11.5)
        path.lineTo(12.5, 4.5)
    elif kind == "chevrons_left":
        path.moveTo(8, 4);  path.lineTo(4, 8);  path.lineTo(8, 12)
        path.moveTo(12, 4); path.lineTo(8, 8);  path.lineTo(12, 12)
    elif kind == "chevrons_right":
        path.moveTo(8, 4);  path.lineTo(12, 8); path.lineTo(8, 12)
        path.moveTo(4, 4);  path.lineTo(8, 8);  path.lineTo(4, 12)
    elif kind == "funnel":
        path.moveTo(2.5, 3.5)
        path.lineTo(13.5, 3.5)
        path.lineTo(9.5, 8.5)
        path.lineTo(9.5, 12.5)
        path.lineTo(6.5, 11)
        path.lineTo(6.5, 8.5)
        path.closeSubpath()
    elif kind == "sort":
        # Up arrow (left) and down arrow (right)
        path.moveTo(5, 12.5);  path.lineTo(5, 3.5)
        path.moveTo(2.5, 6);   path.lineTo(5, 3.5);  path.lineTo(7.5, 6)
        path.moveTo(11, 3.5);  path.lineTo(11, 12.5)
        path.moveTo(8.5, 10);  path.lineTo(11, 12.5); path.lineTo(13.5, 10)
    elif kind == "rows":
        path.moveTo(3, 4.5);  path.lineTo(13, 4.5)
        path.moveTo(3, 8);    path.lineTo(13, 8)
        path.moveTo(3, 11.5); path.lineTo(13, 11.5)
    elif kind == "pencil":
        path.moveTo(3, 13); path.lineTo(3.6, 10.4)
        path.lineTo(10.8, 3.2)
        path.lineTo(12.8, 5.2)
        path.lineTo(5.6, 12.4)
        path.closeSubpath()
    elif kind == "arrow_right":
        path.moveTo(3, 8);    path.lineTo(13, 8)
        path.moveTo(9.5, 4.5); path.lineTo(13, 8); path.lineTo(9.5, 11.5)
    elif kind == "grid":
        for left, top in ((2.5, 2.5), (9, 2.5), (2.5, 9), (9, 9)):
            path.addRoundedRect(left, top, 4.5, 4.5, 1, 1)
    elif kind == "grip":
        # A line of no length is a dot under a round pen
        for left in (6, 10):
            for top in (4, 8, 12):
                path.moveTo(left, top);  path.lineTo(left + 0.01, top)
    painter.drawPath(path)
    painter.end()
    return QIcon(pixmap)


# ── Global stylesheet ──────────────────────────────────────────────────────────

def build_stylesheet(p: ColorPalette, t: Typography, s: Sizing) -> str:
    """
    Returns the complete application QSS string from the given tokens.

    When the compiled resource module is available, control skins that need
    image assets (spin-box chevrons, combo/date-edit arrows, the calendar
    glyph and the calendar popup's month-nav buttons) are appended, backed
    by ``url(:/ui/…)`` resources.

    Widget roles (set via ``widget.setProperty("role", "...")``) drive the
    selectors, keeping styling out of individual widget classes:

        role="nav"              sidebar navigation buttons
        role="section"          all-caps section label in the sidebar
        role="card"             solid white surface card
        role="card-placeholder" dashed outline placeholder card
        role="card-tile"        a folded card that can be dragged (customize mode of the Overview)
        role="card-slot"        dashed outline where a dragged card would land
        role="card-store"       the panel of the cards that can be added
        role="page-title"       large page heading
        role="view-tab"         a page heading that switches the view (QToolButton); the checked one is dark
        role="page-subtitle"    muted subtitle below page heading
        role="muted"            any label styled in text_muted color
        role="wordmark"         sidebar wordmark label
        role="popup-card"       light surface card for popups/flyouts
        role="popup-section"    small tracked header inside a popup
        role="popup-item"       clickable row inside a popup; variants via
                                dynamic properties active="true" / muted="true"
    """
    qss = f"""

/* ── Global font ─────────────────────────────────────────────────────── */
* {{
    font-family: '{t.family}';
    font-size: {t.size_body}pt;
    outline: none;
}}

/* ── Nav buttons ─────────────────────────────────────────────────────── */
QPushButton[role="nav"] {{
    background: {p.sidebar_bg};
    color: {p.sidebar_text};
    border: none;
    border-radius: {s.radius_md}px;
    text-align: left;
    padding: 9px 14px;
    font-size: {t.size_body}pt;
    font-weight: {t.weight_medium};
    min-height: {s.nav_item_height}px;
}}
QPushButton[role="nav"]:hover {{
    background: {p.sidebar_hover};
    color: #FFFFFF;
}}
QPushButton[role="nav"]:checked {{
    background: {p.sidebar_active_bg};
    color: {p.sidebar_active_text};
    font-weight: {t.weight_semibold};
}}
/* Icon-only variant used while the sidebar is collapsed (and for the
   permanently text-less collapse toggle): centered, no side padding. */
QPushButton[role="nav"][compact="true"] {{
    padding: 9px 0px;
    text-align: center;
}}

/* ── Sidebar section label ───────────────────────────────────────────── */
QLabel[role="section"] {{
    color: {p.sidebar_section};
    font-size: {t.size_body}pt;
    font-weight: {t.weight_bold};
    letter-spacing: 1.4px;
    padding: 8px 14px 3px 14px;
    background: {p.sidebar_bg};
}}

/* ── Sidebar wordmark ────────────────────────────────────────────────── */
QLabel[role="wordmark"] {{
    color: {p.sidebar_text};
    font-size: {t.size_body}pt;
    font-weight: {t.weight_bold};
    padding-left: 7px;
    background: transparent;
}}

/* ── Surface card ────────────────────────────────────────────────────── */
QFrame[role="card"] {{
    background: {p.surface};
    border: 1px solid {p.border};
    border-radius: {s.radius_lg}px;
}}

/* ── Placeholder card (dashed) ───────────────────────────────────────── */
QFrame[role="card-placeholder"] {{
    background: {p.surface};
    border: 1.5px dashed {p.border};
    border-radius: {s.radius_lg}px;
}}

/* ── Page title ──────────────────────────────────────────────────────── */
QLabel[role="page-title"] {{
    font-size: {t.size_h1}pt;
    font-weight: {t.weight_bold};
    color: {p.text_primary};
    background: transparent;
}}

/* ── The small x that removes a row from a list (shown while the mouse is over the row) ── */
QToolButton[role="row-remove"] {{
    color: {p.text_hint};
    background: transparent;
    border: none;
    border-radius: {s.radius_sm}px;
    padding: 0 5px;
    font-size: {t.size_lg}pt;
}}
QToolButton[role="row-remove"]:hover {{ color: {p.text_primary}; background: {p.border}; }}

/* ── View tabs: page headings that switch between the views of one page ── */
QToolButton[role="view-tab"] {{
    font-size: {t.size_h2}pt;
    font-weight: {t.weight_bold};
    color: {p.text_hint};
    background: transparent;
    border: none;
    padding: 0 12px 0 0;
}}
QToolButton[role="view-tab"]:hover {{ color: {p.text_muted}; }}
QToolButton[role="view-tab"]:checked {{ color: {p.text_primary}; }}
QToolButton[role="view-tab"][back="true"] {{ color: {p.text_muted}; }}
QToolButton[role="view-tab"][back="true"]:hover {{ color: {p.text_primary}; }}

/* ── Page subtitle ───────────────────────────────────────────────────── */
QLabel[role="page-subtitle"] {{
    font-size: {t.size_lg}pt;
    color: {p.text_muted};
    background: transparent;
}}

/* ── Generic muted label ─────────────────────────────────────────────── */
QLabel[role="muted"] {{
    color: {p.text_muted};
    background: transparent;
}}

/* ── Toolbar ─────────────────────────────────────────────────────────── */
QToolBar {{
    background: {p.surface};
    border: none;
    border-bottom: 1px solid {p.border};
    spacing: 6px;
    padding: 4px 8px;
}}
QToolBar::separator {{
    background: {p.border};
    width: 1px;
    margin: 4px 2px;
}}

/* ── Text inputs ─────────────────────────────────────────────────────── */
QLineEdit, QPlainTextEdit {{
    border: 1px solid {p.border};
    border-radius: {s.radius_sm}px;
    padding: 4px 8px;
    background: {p.surface};
    color: {p.text_primary};
    selection-background-color: {p.sidebar_active_bg};
    selection-color: #FFFFFF;
}}
QLineEdit:focus, QPlainTextEdit:focus {{
    border-color: {p.sidebar_active_bg};
}}

/* ── Combo box ───────────────────────────────────────────────────────── */
QComboBox {{
    border: 1px solid {p.border};
    border-radius: {s.radius_sm}px;
    padding: 4px 8px;
    background: {p.surface};
    color: {p.text_primary};
}}
QComboBox:focus {{
    border-color: {p.sidebar_active_bg};
}}
QComboBox::drop-down {{
    border: none;
    width: 20px;
}}
QComboBox QAbstractItemView {{
    background: {p.surface};
    border: 1px solid {p.border};
    selection-background-color: {p.sidebar_active_bg};
    selection-color: #FFFFFF;
    outline: none;
}}

/* ── Scroll bars (global thin style) ────────────────────────────────── */
QScrollBar:vertical {{
    width: 5px;
    background: transparent;
    margin: 0;
}}
QScrollBar::handle:vertical {{
    background: rgba(100, 116, 139, 0.35);
    border-radius: 99px;
    min-height: 20px;
}}
QScrollBar::add-line:vertical,
QScrollBar::sub-line:vertical {{
    height: 0;
}}
QScrollBar:horizontal {{
    height: 5px;
    background: transparent;
    margin: 0;
}}
QScrollBar::handle:horizontal {{
    background: rgba(100, 116, 139, 0.35);
    border-radius: 99px;
    min-width: 20px;
}}
QScrollBar::add-line:horizontal,
QScrollBar::sub-line:horizontal {{
    width: 0;
}}

/* ── Push button (generic, non-nav) ─────────────────────────────────── */
QPushButton {{
    border: 1px solid {p.border};
    border-radius: {s.radius_sm}px;
    padding: 5px 14px;
    background: {p.surface};
    color: {p.text_primary};
    font-weight: {t.weight_medium};
}}
QPushButton:hover {{
    background: {p.main_bg};
    border-color: #A0AEC0;
}}
QPushButton:pressed {{
    background: {p.border};
}}
QPushButton[role="primary"] {{
    background: {p.text_primary};
    color: #FFFFFF;
    border: none;
    font-weight: {t.weight_semibold};
}}
QPushButton[role="primary"]:hover {{
    background: #2D3748;
}}

/* ── Popup / flyout card (project switcher, future menus) ────────────── */
QFrame[role="popup-card"] {{
    background: {p.surface};
    border: 1px solid {p.border};
    border-radius: {s.radius_sm}px;
}}
QLabel[role="popup-section"] {{
    color: {p.text_hint};
    font-size: {t.size_xs}pt;
    font-weight: {t.weight_bold};
    letter-spacing: 1.4px;
    padding: 8px 12px 4px 12px;
    background: transparent;
    border: none;
}}
QPushButton[role="popup-item"] {{
    background: transparent;
    color: {p.text_primary};
    border: none;
    border-radius: {s.radius_sm}px;
    text-align: left;
    padding: 7px 12px;
    font-weight: {t.weight_medium};
}}
QPushButton[role="popup-item"]:hover {{
    background: {p.main_bg};
}}
QPushButton[role="popup-item"][active="true"] {{
    background: rgba(55, 138, 221, 0.10);
    color: {p.accent};
    font-weight: {t.weight_semibold};
}}
QPushButton[role="popup-item"][muted="true"] {{
    color: {p.text_muted};
    font-weight: {t.weight_normal};
}}
QPushButton[role="popup-item"]:disabled {{
    color: {p.text_hint};
}}

/* ── Transaction cards ───────────────────────────────────────────────── */
QFrame[role="txn-card"] {{
    background: {p.surface};
    border: 1px solid {p.border};
    border-radius: {s.radius_lg}px;
}}
QFrame[role="txn-card"]:hover {{
    border-color: #D8D6D0;
}}
/* Faint amber wash for cards needing review. */
QFrame[role="txn-card"][review="true"] {{
    background: #FAF3E6;
}}
/* Selection: left accent bar + light blue tint (wins over the review wash). */
QFrame[role="txn-card"][selected="true"] {{
    background: #EBF3FB;
    border: 1px solid #B9D8F3;
    border-left: 3px solid {p.accent};
}}

/* ── Category pill / source badges (transaction cards) ──────────────── */
QLabel[role="pill"] {{
    background: {p.main_bg};
    border: 1px solid {p.border};
    border-radius: 9px;
    padding: 1px 8px;
    color: {p.text_muted};
    font-size: {t.size_sm}pt;
}}
QLabel[role="pill-empty"] {{
    background: transparent;
    border: 1px dashed #D5D3CC;
    border-radius: 9px;
    padding: 1px 8px;
    color: {p.text_hint};
    font-size: {t.size_sm}pt;
    font-style: italic;
}}
QLabel[role="badge-auto"] {{
    color: {p.income};
    background: rgba(29, 158, 117, 0.10);
    border: none; border-radius: 4px;
    padding: 1px 6px;
    font-size: {t.size_xs}pt;
    font-weight: {t.weight_semibold};
}}
QLabel[role="badge-manual"] {{
    color: {p.accent};
    background: rgba(55, 138, 221, 0.10);
    border: none; border-radius: 4px;
    padding: 1px 6px;
    font-size: {t.size_xs}pt;
    font-weight: {t.weight_semibold};
}}
QLabel[role="badge-review"] {{
    color: {p.amber};
    background: rgba(186, 117, 23, 0.10);
    border: none; border-radius: 4px;
    padding: 1px 6px;
    font-size: {t.size_xs}pt;
    font-weight: {t.weight_semibold};
}}

/* ── Toolbar icon toggles (sort, density, filter) ────────────────────── */
QToolButton[role="tool"] {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: {s.radius_sm}px;
    padding: 4px;
    
}}
QToolButton::menu-indicator {{ image: none; }}
QToolButton[role="tool"]:hover {{
    background: {p.surface};
    border-color: {p.border};
}}
QToolButton[role="tool"]:checked {{
    background: rgba(55, 138, 221, 0.10);
    border-color: {p.accent};
}}

/* ── Filter panel ────────────────────────────────────────────────────── */
QFrame[role="filter-panel"] {{
    background: {p.surface};
    border: none;
    border-right: 1px solid {p.border};
}}
/* ── Card store: the panel at the right of the Overview while its cards are arranged ── */
QFrame[role="card-store"] {{
    background: {p.surface};
    border: none;
    border-left: 1px solid {p.border};
}}
QFrame[role="card-store"][dropTarget="true"] {{
    background: rgba(55, 138, 221, 0.07);
    border-left: 1px solid {p.accent};
}}
/* A folded card of the board, and a card that the store offers */
QFrame[role="card-tile"] {{
    background: {p.surface};
    border: 1px solid {p.border};
    border-radius: {s.radius_md}px;
}}
QFrame[role="card-tile"]:hover {{ border-color: {p.text_hint}; }}
QFrame[role="card-slot"] {{
    background: rgba(55, 138, 221, 0.07);
    border: 1.5px dashed {p.accent};
    border-radius: {s.radius_md}px;
}}
QLabel[role="filter-section"] {{
    color: {p.text_hint};
    font-size: {t.size_xs}pt;
    font-weight: {t.weight_bold};
    letter-spacing: 1.4px;
    padding: 12px 0px 4px 0px;
    background: transparent;
}}
QPushButton[role="ghost"] {{
    background: transparent;
    border: none;
    color: {p.text_muted};
    padding: 2px 4px;
    font-size: {t.size_sm}pt;
}}
QPushButton[role="ghost"]:hover {{
    color: {p.accent};
}}

/* ── Tooltips (light skin — Qt's default is near-black on gray).
     background-color (not the shorthand) + border is the combination the
     tooltip's paint path honors; the app also sets QPalette.ToolTipBase /
     ToolTipText as a fallback for the native panel drawing on Windows. ── */
QToolTip {{
    background-color: {p.surface};
    color: {p.text_primary};
    border: 1px solid {p.border};
    padding: 4px 8px;
    font-size: {t.size_sm}pt;
}}

/* ── Context menus (light skin) ──────────────────────────────────────── */
QMenu {{
    background: {p.surface};
    border: 1px solid {p.border};
    border-radius: {s.radius_sm}px;
    padding: 4px;
}}
QMenu::item {{
    background: transparent;
    color: {p.text_primary};
    padding: 6px 24px 6px 12px;
    border-radius: {s.radius_sm}px;
}}
QMenu::item:selected {{
    background: {p.main_bg};
}}
QMenu::item:disabled {{
    color: {p.text_hint};
}}
QMenu::separator {{
    height: 1px;
    background: {p.border};
    margin: 4px 6px;
}}

/* ── Date edits / spin boxes (match QLineEdit chrome) ────────────────── */
QDateEdit, QDoubleSpinBox {{
    border: 1px solid {p.border};
    border-radius: {s.radius_sm}px;
    padding: 3px 6px;
    background: {p.surface};
    color: {p.text_primary};
}}
QDateEdit:focus, QDoubleSpinBox:focus {{
    border-color: {p.accent};
}}
QDateEdit::drop-down {{
    border: none;
    width: 18px;
}}

/* ── Dialogs ─────────────────────────────────────────────────────────── */
QDialog {{
    background: {p.surface};
}}

/* ── Type chips (Categories tree pane) ───────────────────────────────── */
QPushButton[role="chip"] {{
    border: 1px solid {p.border};
    border-radius: 99px;
    padding: 2px 10px;
    background: {p.surface};
    color: {p.text_muted};
    font-size: {t.size_sm}pt;
}}
QPushButton[role="chip"]:checked {{
    background: {p.main_bg};
    color: {p.text_primary};
    border-color: #D3D1C7;
}}

/* ── Hierarchy tree rows ─────────────────────────────────────────────── */
QPushButton[role="tree-row"] {{
    background: transparent;
    border: none;
    border-radius: 0;
    text-align: left;
    padding: 10;
}}
QPushButton[role="tree-row"]:hover {{
    background: {p.main_bg};
}}
QPushButton[role="tree-row"][selected="true"] {{
    background: #E6F1FB;
    border-left: 3px solid {p.accent};
}}

/* ── Thin row cards (patterns, samples, stat strip) ──────────────────── */
QFrame[role="row-card"] {{
    background: {p.surface};
    border: 1px solid {p.border};
    border-radius: 7px;
}}

/* ── Pattern-kind tags (colors chosen off the semantic palette) ──────── */
QLabel[role="tag-regex"] {{
    background: #EEEDFE; color: #3C3489;
    border: none; border-radius: 99px;
    padding: 1px 7px;
    font-size: {t.size_xs}pt;
    font-weight: {t.weight_semibold};
}}
QLabel[role="tag-keyword"] {{
    background: #E6F1FB; color: #185FA5;
    border: none; border-radius: 99px;
    padding: 1px 7px;
    font-size: {t.size_xs}pt;
    font-weight: {t.weight_semibold};
}}
/* Neutral tag for the non-text rule kinds (amount, date, account,
   composites) — the label text carries the kind, color stays reserved. */
QLabel[role="tag-rule"] {{
    background: #EFECE5; color: #57534A;
    border: none; border-radius: 99px;
    padding: 1px 7px;
    font-size: {t.size_xs}pt;
    font-weight: {t.weight_semibold};
}}

/* ── Dashed add-row affordance ───────────────────────────────────────── */
QPushButton[role="add-dashed"] {{
    border: 1px dashed {p.border};
    border-radius: 7px;
    background: transparent;
    color: {p.text_hint};
    padding: 8px 10px;
    text-align: left;
}}
QPushButton[role="add-dashed"]:hover {{
    border-color: #D3D1C7;
    color: {p.text_muted};
}}

/* ── Danger variant for icon tool buttons ────────────────────────────── */
QToolButton[role="tool"][danger="true"]:hover {{
    background: rgba(216, 90, 48, 0.10);
    border-color: rgba(216, 90, 48, 0.35);
}}

/* ── Preview tables (import wizard) ──────────────────────────────────── */
QTableWidget {{
    background: {p.surface};
    border: 1px solid {p.border};
    border-radius: {s.radius_sm}px;
    gridline-color: {p.border};
    color: {p.text_primary};
    selection-background-color: rgba(55, 138, 221, 0.15);
    selection-color: {p.text_primary};
}}
QHeaderView::section {{
    background: {p.main_bg};
    color: {p.text_muted};
    border: none;
    border-bottom: 1px solid {p.border};
    border-right: 1px solid {p.border};
    padding: 4px 14px;
    font-size: {t.size_sm}pt;
    font-weight: {t.weight_semibold};
}}
QTableCornerButton::section {{
    background: {p.main_bg};
    border: none;
    border-bottom: 1px solid {p.border};
}}

"""

    # Resource-backed control skins — only when :/ui assets are registered,
    # so a missing resources_rc.py degrades to Qt's stock arrows instead of
    # blank subcontrols.
    if _load_compiled_resources():
        qss += f"""

/* ── Resource-backed control icons (:/ui, see tools/build_resources.py) */
QComboBox::down-arrow {{
    image: url(:/ui/chevron_down.png);
    width: 10px; height: 10px;
}}
QSpinBox::up-button, QDoubleSpinBox::up-button,
QSpinBox::down-button, QDoubleSpinBox::down-button {{
    border: none;
    background: transparent;
    width: 16px;
}}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{
    image: url(:/ui/chevron_up.png);
    width: 10px; height: 10px;
}}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{
    image: url(:/ui/chevron_down.png);
    width: 10px; height: 10px;
}}
QDateEdit::down-arrow {{
    image: url(:/ui/calendar.png);
    width: 14px; height: 14px;
}}
QDateEdit::drop-down {{
    border: none;
    width: 22px;
}}
/* Calendar popup month-nav buttons (object names are Qt internals).
   The nav bar goes light so the muted chevrons stay readable — Qt's
   default header is a saturated blue. */
#qt_calendar_navigationbar {{
    background: {p.main_bg};
}}
#qt_calendar_navigationbar QToolButton {{
    background: transparent;
    color: {p.text_primary};
    font-weight: {t.weight_semibold};
    border: none;
    border-radius: {s.radius_sm}px;
    padding: 4px 8px;
}}
#qt_calendar_navigationbar QToolButton:hover {{
    background: {p.border};
}}
#qt_calendar_prevmonth {{
    qproperty-icon: url(:/ui/chevron_left.png);
}}
#qt_calendar_nextmonth {{
    qproperty-icon: url(:/ui/chevron_right.png);
}}
"""
    return qss
