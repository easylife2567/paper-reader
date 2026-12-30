#!/usr/bin/env python3
"""Generate PaperReader warm-paper macOS app icon (icon.png + icon.icns).

Uses PyMuPDF (already a backend dependency) plus macOS built-in sips/iconutil,
requiring zero external image assets or network access.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pymupdf

CANVAS_SIZE = 1024

SERIF_FONT_CANDIDATES = (
    "/System/Library/Fonts/Supplemental/Georgia Bold.ttf",
    "/System/Library/Fonts/Supplemental/Georgia.ttf",
    "/System/Library/Fonts/Supplemental/Times New Roman Bold.ttf",
    "/System/Library/Fonts/Supplemental/Baskerville.ttc",
    "/System/Library/Fonts/NewYork.ttf",
)


def _pick_serif_font() -> str | None:
    for candidate in SERIF_FONT_CANDIDATES:
        if Path(candidate).is_file():
            return candidate
    return None


def render_icon_png(output_png: Path) -> None:
    output_png.parent.mkdir(parents=True, exist_ok=True)

    doc = pymupdf.open()
    page = doc.new_page(width=CANVAS_SIZE, height=CANVAS_SIZE)

    # macOS Big Sur+ squircle-like outer inset (~96px margin on 1024px canvas)
    inset = 96.0
    card = pymupdf.Rect(inset, inset, CANVAS_SIZE - inset, CANVAS_SIZE - inset)
    corner_ratio = 0.22  # ~183px radius on 832px card

    # Soft subtle ambient shadow underneath the warm paper card
    shadow_rect = pymupdf.Rect(card.x0, card.y0 + 18, card.x1, card.y1 + 18)
    page.draw_rect(
        shadow_rect,
        color=None,
        fill=(0.11, 0.10, 0.09),
        fill_opacity=0.12,
        radius=corner_ratio,
    )

    # Warm ivory paper surface (#FAF9F6) with quiet linen border (#DDD6C7)
    page.draw_rect(
        card,
        color=(0.84, 0.80, 0.73),
        fill=(0.980, 0.976, 0.965),
        width=6,
        radius=corner_ratio,
    )

    # Subtle inner hairline frame for tactile editorial stationery feel
    inner = pymupdf.Rect(card.x0 + 38, card.y0 + 38, card.x1 - 38, card.y1 - 38)
    page.draw_rect(
        inner,
        color=(0.89, 0.86, 0.80),
        fill=None,
        width=2.5,
        radius=0.18,
    )

    # Top-right understated bookmark ribbon accent (#8C7B60)
    ribbon_x0 = card.x1 - 248
    ribbon_x1 = card.x1 - 186
    ribbon_y0 = card.y0 + 38
    ribbon_y1 = card.y0 + 162
    ribbon_notch_y = ribbon_y1 - 24
    ribbon_points = [
        pymupdf.Point(ribbon_x0, ribbon_y0),
        pymupdf.Point(ribbon_x1, ribbon_y0),
        pymupdf.Point(ribbon_x1, ribbon_y1),
        pymupdf.Point((ribbon_x0 + ribbon_x1) / 2.0, ribbon_notch_y),
        pymupdf.Point(ribbon_x0, ribbon_y1),
    ]
    page.draw_polyline(
        ribbon_points,
        color=None,
        fill=(0.55, 0.48, 0.38),
        closePath=True,
    )

    # Editorial serif monogram "P" centered in deep ink (#1B1A18)
    font_path = _pick_serif_font()
    font = pymupdf.Font(fontfile=font_path) if font_path else pymupdf.Font("tiro")
    glyph_text = "P"
    font_size = 520.0
    text_width = font.text_length(glyph_text, fontsize=font_size)

    # Optical vertical centering inside the paper card
    origin_x = (CANVAS_SIZE - text_width) / 2.0 - 6.0
    origin_y = CANVAS_SIZE * 0.655

    tw = pymupdf.TextWriter(page.rect)
    tw.append(pymupdf.Point(origin_x, origin_y), glyph_text, font=font, fontsize=font_size)
    tw.write_text(page, color=(0.106, 0.102, 0.094))

    # Quiet horizontal ink accent rule below the monogram
    rule_y = card.y1 - 148
    page.draw_line(
        pymupdf.Point(CANVAS_SIZE / 2.0 - 110, rule_y),
        pymupdf.Point(CANVAS_SIZE / 2.0 + 110, rule_y),
        color=(0.64, 0.56, 0.43),
        width=8,
        lineCap=1,
    )

    pix = page.get_pixmap(alpha=True, dpi=72)
    pix.save(str(output_png))
    doc.close()


def build_icns_from_png(png_path: Path, icns_path: Path) -> None:
    if sys.platform != "darwin":
        print("Skipping .icns generation on non-macOS host.", file=sys.stderr)
        return

    iconset_dir = icns_path.parent / "icon.iconset"
    if iconset_dir.exists():
        shutil.rmtree(iconset_dir)
    iconset_dir.mkdir(parents=True, exist_ok=True)

    sizes = [
        (16, "icon_16x16.png"),
        (32, "icon_16x16@2x.png"),
        (32, "icon_32x32.png"),
        (64, "icon_32x32@2x.png"),
        (128, "icon_128x128.png"),
        (256, "icon_128x128@2x.png"),
        (256, "icon_256x256.png"),
        (512, "icon_256x256@2x.png"),
        (512, "icon_512x512.png"),
        (1024, "icon_512x512@2x.png"),
    ]
    try:
        for px, filename in sizes:
            target = iconset_dir / filename
            subprocess.run(
                ["sips", "-z", str(px), str(px), str(png_path), "--out", str(target)],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
            )
        subprocess.run(
            ["iconutil", "-c", "icns", str(iconset_dir), "-o", str(icns_path)],
            check=True,
        )
    finally:
        if iconset_dir.exists():
            shutil.rmtree(iconset_dir)


def main() -> None:
    desktop_dir = Path(__file__).resolve().parent.parent
    build_dir = desktop_dir / "build"
    png_path = build_dir / "icon.png"
    icns_path = build_dir / "icon.icns"

    render_icon_png(png_path)
    build_icns_from_png(png_path, icns_path)
    print(f"Generated {png_path} and {icns_path}")


if __name__ == "__main__":
    main()
