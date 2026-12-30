"""Generate the application icon (used by GroqTranslator.spec at build time).

    python tools/make_icon.py

Draws a simple glyph: a bright speech bubble with a translation arrow on a dark
rounded square. Vector-ish math on a 1024 px canvas, downsampled to every size
Windows asks for.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "assets" / "app.ico"
SIZES = [256, 128, 64, 48, 32, 24, 16]
S = 1024

BG = (13, 16, 22, 255)
EDGE = (32, 38, 48, 255)
BUBBLE = (26, 214, 160, 255)
BUBBLE_DARK = (18, 158, 118, 255)
INK = (10, 12, 16, 255)


def build() -> Image.Image:
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    d.rounded_rectangle([0, 0, S - 1, S - 1], radius=int(S * 0.22), fill=BG, outline=EDGE, width=int(S * 0.012))

    # speech bubble body
    left, top, right, bottom = int(S * 0.17), int(S * 0.24), int(S * 0.83), int(S * 0.66)
    d.rounded_rectangle([left, top, right, bottom], radius=int(S * 0.10), fill=BUBBLE)
    # tail
    d.polygon(
        [
            (int(S * 0.33), bottom - 2),
            (int(S * 0.30), int(S * 0.79)),
            (int(S * 0.49), bottom - 2),
        ],
        fill=BUBBLE,
    )

    # two text lines inside the bubble
    bar_h = int(S * 0.055)
    d.rounded_rectangle(
        [int(S * 0.26), int(S * 0.35), int(S * 0.63), int(S * 0.35) + bar_h],
        radius=bar_h // 2,
        fill=INK,
    )
    d.rounded_rectangle(
        [int(S * 0.26), int(S * 0.47), int(S * 0.50), int(S * 0.47) + bar_h],
        radius=bar_h // 2,
        fill=INK,
    )

    # translation arrow on the right, sitting under the bubble
    cx, cy = int(S * 0.66), int(S * 0.80)
    length = int(S * 0.20)
    d.line([(cx - length, cy), (cx + length, cy)], fill=BUBBLE_DARK, width=int(S * 0.035))
    d.polygon(
        [
            (cx + length, cy),
            (cx + length - int(S * 0.07), cy - int(S * 0.055)),
            (cx + length - int(S * 0.07), cy + int(S * 0.055)),
        ],
        fill=BUBBLE_DARK,
    )

    return img


def main() -> None:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    master = build()
    frames = [master.resize((s, s), Image.LANCZOS) for s in SIZES]
    frames[0].save(OUT, format="ICO", sizes=[(s, s) for s in SIZES], append_images=frames[1:])
    print(f"wrote {OUT} ({OUT.stat().st_size} bytes, sizes {SIZES})")


if __name__ == "__main__":
    main()
