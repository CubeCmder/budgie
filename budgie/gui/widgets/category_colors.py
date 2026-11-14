"""
budgie/gui/widgets/category_colors.py

The colour of a category, the same on every card that draws categories (the breakdown pie, the streams).
"""
from __future__ import annotations

from PyQt5.QtGui import QColor

from budgie.ledger.ids import CategoryId


def category_color(cat_id: CategoryId) -> str:
    """
    Deterministic base color for a category.

    Hue advances by the golden angle on the category id so colors stay
    stable across sessions and well-spread across the wheel; lightness
    steps through three levels so adjacent hues also differ in tone
    (secondary separation for color-vision deficiencies — the legend's
    text labels carry identity regardless).

    Parameters
    ----------
    cat_id : CategoryId
        The category's id (a UUID, so the hue is stable across sessions).

    Returns
    -------
    str
        Hex color string.
    """
    n = cat_id.int % 1_000_003
    hue = (n * 137.508) % 360 / 360
    lightness = (0.42, 0.54, 0.62)[n % 3]
    return QColor.fromHslF(hue, 0.52, lightness).name()


def subcategory_tone(base: str, index: int, count: int) -> str:
    """
    Tone of the parent category's color for one subcategory.

    Keeps the parent hue and saturation, spreading lightness across the
    siblings so the family reads as shades of one color.

    Parameters
    ----------
    base : str
        The parent category's hex color.
    index : int
        The subcategory's stable position among its siblings.
    count : int
        Total sibling count.

    Returns
    -------
    str
        Hex color string.
    """
    color = QColor(base)
    lightness = 0.5 if count <= 1 else 0.36 + 0.32 * index / (count - 1)
    return QColor.fromHslF(max(0.0, color.hslHueF()), color.hslSaturationF(), lightness).name()


def direct_tone(base: str) -> str:
    """Washed-out variant of ``base`` for a "directly assigned" slice."""
    color = QColor(base)
    return QColor.fromHslF(max(0.0, color.hslHueF()), color.hslSaturationF() * 0.3, 0.72).name()


__all__ = ["category_color", "direct_tone", "subcategory_tone"]
