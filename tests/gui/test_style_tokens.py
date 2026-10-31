"""Colours come from the palette (``style.py``): a page or widget that writes ``#RRGGBB`` itself cannot follow a change."""
import re
from pathlib import Path
from unittest import TestCase

from budgie.gui.style import ColorPalette

GUI = Path(__file__).resolve().parents[2] / "budgie" / "gui"


class TestStyleTokens(TestCase):
    def test_no_page_dialog_or_widget_writes_a_hex_colour(self):
        offenders = {}
        for path in GUI.rglob("*.py"):
            if path.name in ("style.py", "resources_rc.py"):
                continue
            found = re.findall(r"#[0-9A-Fa-f]{6}\b", path.read_text(encoding="utf-8"))
            if found:
                offenders[str(path.relative_to(GUI))] = found
        self.assertEqual({}, offenders)

    def test_the_palette_has_the_tints_the_pages_use(self):
        palette = ColorPalette()
        for token in ("on_accent", "accent_wash", "attention_wash", "attention_text", "neutral"):
            self.assertRegex(getattr(palette, token), r"^#[0-9A-Fa-f]{6}$", token)
