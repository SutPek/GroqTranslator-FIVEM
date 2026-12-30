"""Colour palette, fonts and ttk styles for the Tkinter control panel."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

# ------------------------------------------------------------------ palette
BG = "#0B0D12"
SIDEBAR = "#0D1017"
SURFACE = "#12151D"
SURFACE_HI = "#171C27"
FIELD = "#0E121A"
BORDER = "#222938"
BORDER_HI = "#323C51"
TEXT = "#E9EDF4"
TEXT_SOFT = "#C3CAD8"
MUTED = "#8B94A7"
FAINT = "#5E6779"
ACCENT = "#3CE6A5"
ACCENT_HOVER = "#63F2C0"
ACCENT_PRESS = "#2CCB90"
ACCENT_DARK = "#0F2A22"
ACCENT_DEEP = "#0B1F19"
ACCENT_BORDER = "#1F5A46"
ACCENT_TEXT = "#04231A"
WARN = "#F3B95F"
WARN_DARK = "#2A2114"
WARN_BORDER = "#5C4826"
DANGER = "#FF6B6B"
DANGER_HOVER = "#FF8585"
DANGER_PRESS = "#E25555"
DANGER_BG = "#2A1518"
DANGER_BORDER = "#5A2A30"
INFO = "#6FB7FF"
INFO_BG = "#12202E"
INFO_BORDER = "#24405C"

FONT = "Segoe UI"
FONT_SEMI = "Segoe UI Semibold"
FONT_MONO = "Consolas"
FONT_ICON = "Segoe MDL2 Assets"

_SCALE = 1.0


def init(root: tk.Misc) -> None:
    """Pick up the display scale (125 %, 150 %, ...) once the root exists."""
    global _SCALE
    try:
        _SCALE = max(1.0, root.winfo_fpixels("1i") / 96.0)
    except Exception:
        _SCALE = 1.0


def px(value: float) -> int:
    return int(round(value * _SCALE))


def font(size: int = 10, weight: str = "normal", family: str = FONT) -> tuple:
    return (family, size, weight) if weight != "normal" else (family, size)


def mix(color_a: str, color_b: str, amount: float) -> str:
    """Blend two #rrggbb colours; amount 0 -> color_a, 1 -> color_b."""
    a = color_a.lstrip("#")
    b = color_b.lstrip("#")
    out = []
    for i in (0, 2, 4):
        ca = int(a[i : i + 2], 16)
        cb = int(b[i : i + 2], 16)
        out.append(int(round(ca + (cb - ca) * amount)))
    return "#%02X%02X%02X" % tuple(out)


def apply_ttk_style(root: tk.Misc) -> None:
    """Dark styles for the few ttk widgets that are used (combobox, scrollbar)."""
    style = ttk.Style(root)
    style.theme_use("clam")

    style.configure(
        "Dark.TCombobox",
        fieldbackground=FIELD,
        background=SURFACE_HI,
        foreground=TEXT,
        arrowcolor=MUTED,
        bordercolor=BORDER,
        lightcolor=FIELD,
        darkcolor=FIELD,
        insertcolor=TEXT,
        selectbackground=ACCENT_DARK,
        selectforeground=TEXT,
        padding=(px(8), px(6)),
        relief="flat",
        arrowsize=px(13),
        font=font(10),
    )
    style.map(
        "Dark.TCombobox",
        fieldbackground=[("readonly", FIELD), ("disabled", SURFACE)],
        foreground=[("disabled", FAINT)],
        bordercolor=[("focus", ACCENT_BORDER), ("hover", BORDER_HI), ("active", BORDER_HI)],
        lightcolor=[("focus", ACCENT_BORDER), ("hover", BORDER_HI), ("active", BORDER_HI)],
        darkcolor=[("focus", ACCENT_BORDER), ("hover", BORDER_HI), ("active", BORDER_HI)],
        arrowcolor=[("hover", TEXT), ("focus", ACCENT)],
        selectbackground=[("readonly", FIELD)],
        selectforeground=[("readonly", TEXT)],
    )
    # The dropdown list itself is a plain Tk listbox created by ttk; style it through options.
    root.option_add("*TCombobox*Listbox.background", SURFACE_HI)
    root.option_add("*TCombobox*Listbox.foreground", TEXT)
    root.option_add("*TCombobox*Listbox.selectBackground", ACCENT_DARK)
    root.option_add("*TCombobox*Listbox.selectForeground", ACCENT)
    root.option_add("*TCombobox*Listbox.font", font(10))
    root.option_add("*TCombobox*Listbox.borderWidth", 0)
    root.option_add("*TCombobox*Listbox.highlightThickness", 0)

    style.configure(
        "Dark.Vertical.TScrollbar",
        troughcolor=SURFACE,
        background="#2A3244",
        bordercolor=SURFACE,
        lightcolor="#2A3244",
        darkcolor="#2A3244",
        arrowcolor=SURFACE,
        # clam derives the requested scrollbar width from arrowsize; 1 made the
        # whole bar 1 px wide (invisible). 8 gives a slim but usable thumb.
        arrowsize=px(8),
        relief="flat",
        gripcount=0,
        width=px(10),
    )
    style.map(
        "Dark.Vertical.TScrollbar",
        background=[("active", "#3B465E"), ("pressed", ACCENT_BORDER)],
        lightcolor=[("active", "#3B465E"), ("pressed", ACCENT_BORDER)],
        darkcolor=[("active", "#3B465E"), ("pressed", ACCENT_BORDER)],
    )
    # Arrowless slim scrollbar (the clam up/down arrows render as stray squares).
    style.layout(
        "Dark.Vertical.TScrollbar",
        [("Vertical.Scrollbar.trough", {"sticky": "ns", "children": [("Vertical.Scrollbar.thumb", {"sticky": "nswe"})]})],
    )
