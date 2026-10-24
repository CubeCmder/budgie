"""
tools/build_resources.py

Compile the GUI icon set into a Qt resource module.

Two resource prefixes are produced:

- ``:/icons/`` — every raw PNG in ``src/budgeter/gui/icons/``, exactly as
  on disk. The ``Icons`` registry loads from here at runtime.
- ``:/ui/``    — derived assets for stylesheet use (``url(:/ui/…)``):
  chevrons and the calendar glyph, tinted to the palette's muted text
  color and pre-scaled to the sizes the QSS rules expect, with ``@2x``
  variants for high-DPI displays. Stylesheets cannot tint or cleanly
  rescale images at runtime, so both are baked in here.

Run from the repo root after adding or changing icons:

    python tools/build_resources.py

Outputs (both committed):
    src/budgeter/gui/resources.qrc
    src/budgeter/gui/resources_rc.py
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
GUI_DIR = ROOT / "src" / "budgeter" / "gui"
ICONS_DIR = GUI_DIR / "icons"
UI_DIR = ICONS_DIR / "ui"
QRC_PATH = GUI_DIR / "resources.qrc"
OUT_PATH = GUI_DIR / "resources_rc.py"

sys.path.insert(0, str(ROOT / "src"))


def _render_ui_assets() -> list[Path]:
    """
    Render the tinted, pre-scaled stylesheet assets into ``icons/ui/``.

    Each spec row is ``(output name, source icon, rotation°, logical px)``;
    missing directions (up, left) are derived by rotating their siblings.
    Every asset is written at 1x and 2x (``name@2x.png``) — Qt's stylesheet
    engine picks the @2x file automatically on high-DPI screens.

    Returns
    -------
    list[Path]
        The written files.
    """
    from PyQt5.QtCore import Qt
    from PyQt5.QtGui import QColor, QGuiApplication, QImage, QPainter, QTransform

    from budgeter.gui.style import ColorPalette

    _ = QGuiApplication.instance() or QGuiApplication([])
    tint = QColor(ColorPalette().text_muted)

    spec: list[tuple[str, str, int, int]] = [
        ("chevron_down.png",  "chevron_down.png",  0,   10),
        ("chevron_up.png",    "chevron_down.png",  180, 10),
        ("chevron_right.png", "chevron_right.png", 0,   12),
        ("chevron_left.png",  "chevron_right.png", 180, 12),
        ("calendar.png",      "calendar.png",      0,   14),
    ]

    UI_DIR.mkdir(exist_ok=True)
    written: list[Path] = []
    for out_name, src_name, rotation, px in spec:
        source = QImage(str(ICONS_DIR / src_name)).convertToFormat(
            QImage.Format_ARGB32_Premultiplied
        )
        if source.isNull():
            raise FileNotFoundError(ICONS_DIR / src_name)
        if rotation:
            source = source.transformed(
                QTransform().rotate(rotation), Qt.SmoothTransformation
            )

        # Recolor through the alpha channel, same technique as Icons.tinted().
        tinted = QImage(source.size(), QImage.Format_ARGB32_Premultiplied)
        tinted.fill(Qt.transparent)
        painter = QPainter(tinted)
        painter.drawImage(0, 0, source)
        painter.setCompositionMode(QPainter.CompositionMode_SourceIn)
        painter.fillRect(tinted.rect(), tint)
        painter.end()

        stem = out_name[:-4]
        for scale, name in ((1, out_name), (2, f"{stem}@2x.png")):
            scaled = tinted.scaled(
                px * scale, px * scale,
                Qt.KeepAspectRatio, Qt.SmoothTransformation,
            )
            out = UI_DIR / name
            scaled.save(str(out))
            written.append(out)
    return written


def _write_qrc(ui_files: list[Path]) -> None:
    """Write ``resources.qrc`` listing raw icons and derived UI assets."""
    lines = [
        "<!DOCTYPE RCC>",
        '<RCC version="1.0">',
        '  <qresource prefix="/icons">',
    ]
    for png in sorted(ICONS_DIR.glob("*.png")):
        lines.append(f'    <file alias="{png.name}">icons/{png.name}</file>')
    lines.append("  </qresource>")
    lines.append('  <qresource prefix="/ui">')
    for png in sorted(ui_files):
        lines.append(f'    <file alias="{png.name}">icons/ui/{png.name}</file>')
    lines.append("  </qresource>")
    lines.append("</RCC>")
    lines.append("")
    QRC_PATH.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    ui_files = _render_ui_assets()
    _write_qrc(ui_files)

    # pyrcc5, invoked as a module so it works without the .bat shim on PATH.
    # cwd is the gui dir so the qrc's relative paths resolve.
    result = subprocess.run(
        [sys.executable, "-m", "PyQt5.pyrcc_main",
         QRC_PATH.name, "-o", OUT_PATH.name],
        cwd=GUI_DIR,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        print(result.stderr or result.stdout, file=sys.stderr)
        return result.returncode

    n_icons = len(list(ICONS_DIR.glob("*.png")))
    print(f"resources_rc.py: {n_icons} icons under :/icons, "
          f"{len(ui_files)} assets under :/ui")
    return 0


if __name__ == "__main__":
    sys.exit(main())
