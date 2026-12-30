"""Custom-drawn Tkinter widgets used by the control panel."""

from __future__ import annotations

import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk
from typing import Callable

from . import theme
from .theme import px


def _round_points(x1: float, y1: float, x2: float, y2: float, r: float) -> list[float]:
    r = max(0.0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
    return [
        x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
        x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
        x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
    ]


def draw_round_rect(canvas: tk.Canvas, x1: float, y1: float, x2: float, y2: float, r: float, **kwargs):
    return canvas.create_polygon(_round_points(x1, y1, x2, y2, r), smooth=True, splinesteps=24, **kwargs)


# ------------------------------------------------------------------ buttons

_BTN_KINDS: dict[str, dict] = {
    "accent": {
        "bg": theme.ACCENT, "hover": theme.ACCENT_HOVER, "press": theme.ACCENT_PRESS,
        "fg": theme.ACCENT_TEXT, "border": "", "dis_bg": "#1A3A31", "dis_fg": "#5F8F80", "dis_border": "#20463B",
    },
    "ghost": {
        "bg": theme.SURFACE_HI, "hover": "#1E2534", "press": "#252E40",
        "fg": theme.TEXT, "border": theme.BORDER_HI, "dis_bg": theme.SURFACE, "dis_fg": theme.FAINT, "dis_border": theme.BORDER,
    },
    "soft": {
        "bg": theme.ACCENT_DARK, "hover": "#143A2F", "press": "#194638",
        "fg": theme.ACCENT, "border": theme.ACCENT_BORDER, "dis_bg": theme.SURFACE, "dis_fg": theme.FAINT, "dis_border": theme.BORDER,
    },
    "danger": {
        "bg": theme.DANGER, "hover": theme.DANGER_HOVER, "press": theme.DANGER_PRESS,
        "fg": "#2B0A0C", "border": "", "dis_bg": "#3A2024", "dis_fg": "#9C7478", "dis_border": "#4A2A2F",
    },
    "danger_soft": {
        "bg": theme.DANGER_BG, "hover": "#361B1F", "press": "#402125",
        "fg": theme.DANGER, "border": theme.DANGER_BORDER, "dis_bg": theme.SURFACE, "dis_fg": theme.FAINT, "dis_border": theme.BORDER,
    },
    "plain": {
        "bg": theme.SURFACE, "hover": theme.SURFACE_HI, "press": "#1D2431",
        "fg": theme.TEXT_SOFT, "border": theme.BORDER, "dis_bg": theme.SURFACE, "dis_fg": theme.FAINT, "dis_border": theme.BORDER,
    },
}


class RoundButton(tk.Canvas):
    """Rounded button drawn on a Canvas (flat look, hover/press/disabled states)."""

    def __init__(
        self,
        parent: tk.Misc,
        text: str,
        command: Callable[[], None] | None = None,
        *,
        kind: str = "ghost",
        glyph: str = "",
        height: int = 36,
        width: int | None = None,
        font_size: int = 10,
        padx: int = 16,
        radius: int = 9,
        stretch: bool = False,
    ) -> None:
        self._parent_bg = parent.cget("bg")
        self._h = px(height)
        super().__init__(
            parent, bg=self._parent_bg, highlightthickness=0, bd=0,
            height=self._h, width=px(80), takefocus=1, cursor="hand2",
        )
        self._command = command
        self._kind = kind
        self._text = text
        self._glyph = glyph
        self._fixed_width = px(width) if width else None
        self._font = theme.font(font_size, "bold")
        self._glyph_font = (theme.FONT_ICON, font_size)
        self._padx = px(padx)
        self._radius = px(radius)
        self._enabled = True
        self._hover = False
        self._pressed = False
        self._focused = False
        self._stretch = stretch
        self._alloc_w = 0
        self.bind("<Configure>", self._on_configure)
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<FocusIn>", self._on_focus_in)
        self.bind("<FocusOut>", self._on_focus_out)
        self.bind("<Return>", lambda _e: self.invoke())
        self.bind("<space>", lambda _e: self.invoke())
        self._draw()

    # -- public API
    def invoke(self) -> None:
        if self._enabled and self._command is not None:
            self._command()

    def set_enabled(self, enabled: bool) -> None:
        if self._enabled != enabled:
            self._enabled = enabled
            self.configure(cursor="hand2" if enabled else "arrow", takefocus=1 if enabled else 0)
            self._draw()

    def set_text(self, text: str, glyph: str | None = None) -> None:
        changed = text != self._text or (glyph is not None and glyph != self._glyph)
        self._text = text
        if glyph is not None:
            self._glyph = glyph
        if changed:
            self._draw()

    def set_kind(self, kind: str) -> None:
        if kind != self._kind:
            self._kind = kind
            self._draw()

    def set_command(self, command: Callable[[], None] | None) -> None:
        self._command = command

    def set_active(self, active: bool) -> None:
        """Toggle buttons (e.g. profile switch) highlight themselves with the accent kind."""
        self.set_kind("accent" if active else "plain")

    # -- events
    def _on_configure(self, event) -> None:
        if self._stretch and event.width != self._alloc_w:
            self._alloc_w = event.width
            self._draw()

    def _on_enter(self, _e=None):
        self._hover = True
        self._draw()

    def _on_leave(self, _e=None):
        self._hover = False
        self._pressed = False
        self._draw()

    def _on_press(self, _e=None):
        if self._enabled:
            self._pressed = True
            self.focus_set()
            self._draw()

    def _on_release(self, _e=None):
        was = self._pressed
        self._pressed = False
        self._draw()
        if was and self._hover and self._enabled:
            self.invoke()

    def _on_focus_in(self, _e=None):
        self._focused = True
        self._draw()

    def _on_focus_out(self, _e=None):
        self._focused = False
        self._draw()

    # -- drawing
    def _measure(self) -> int:
        text_font = tkfont.Font(font=self._font)
        content = text_font.measure(self._text) + self._padx * 2
        if self._glyph:
            content += px(20)
        base = self._fixed_width if self._fixed_width else max(px(40), content)
        if self._stretch:
            return max(base, self._alloc_w)
        return base

    def _draw(self) -> None:
        self.delete("all")
        width = self._measure()
        if not self._stretch:
            self.configure(width=width)
        spec = _BTN_KINDS.get(self._kind, _BTN_KINDS["ghost"])
        if not self._enabled:
            fill, fg, border = spec["dis_bg"], spec["dis_fg"], spec["dis_border"]
        else:
            fill = spec["press"] if self._pressed else (spec["hover"] if self._hover else spec["bg"])
            fg, border = spec["fg"], spec["border"]
        if self._focused and self._enabled:
            border = border or theme.ACCENT_HOVER
        w, h = width, self._h
        outline = border or fill
        draw_round_rect(self, 0, 0, w - 1, h - 1, self._radius, fill=outline, outline=outline)
        draw_round_rect(self, 1, 1, w - 2, h - 2, self._radius - 1, fill=fill, outline=fill)
        cx = w / 2
        cy = h / 2
        if self._glyph:
            text_w = tkfont.Font(font=self._font).measure(self._text)
            glyph_w = px(20)
            total = glyph_w + text_w
            start = cx - total / 2
            self.create_text(start + glyph_w / 2 - px(1), cy - px(1), text=self._glyph, fill=fg, font=self._glyph_font)
            self.create_text(start + glyph_w + text_w / 2, cy, text=self._text, fill=fg, font=self._font)
        else:
            self.create_text(cx, cy, text=self._text, fill=fg, font=self._font)


# ------------------------------------------------------------------ toggle

class Toggle(tk.Canvas):
    """Small on/off switch bound to a tk.BooleanVar."""

    def __init__(self, parent: tk.Misc, variable: tk.BooleanVar, command: Callable[[], None] | None = None) -> None:
        self._bg = parent.cget("bg")
        self._cw, self._ch = px(42), px(24)
        super().__init__(parent, bg=self._bg, highlightthickness=0, bd=0, width=self._cw, height=self._ch, cursor="hand2")
        self.variable = variable
        self._command = command
        self._trace = variable.trace_add("write", lambda *_: self._draw())
        self.bind("<Button-1>", self._toggle)
        self._draw()

    def _toggle(self, _e=None):
        self.variable.set(not self.variable.get())
        if self._command:
            self._command()

    def _draw(self):
        self.delete("all")
        w, h = self._cw, self._ch
        on = bool(self.variable.get())
        track = theme.ACCENT if on else "#232B3B"
        draw_round_rect(self, 0, 0, w - 1, h - 1, h / 2, fill=track, outline=track)
        knob_d = h - px(6)
        knob_x = (w - px(3) - knob_d) if on else px(3)
        self.create_oval(knob_x, px(3), knob_x + knob_d, px(3) + knob_d,
                         fill="#07231B" if on else theme.MUTED, outline="")


# ------------------------------------------------------------------ cards / text

class Card(tk.Frame):
    """Bordered surface with an inner padded body."""

    def __init__(self, parent: tk.Misc, *, bg: str = theme.SURFACE, border: str = theme.BORDER,
                 padx: int = 20, pady: int = 18, **kwargs) -> None:
        super().__init__(parent, bg=bg, highlightbackground=border, highlightcolor=border,
                         highlightthickness=1, bd=0, **kwargs)
        self.bg = bg
        self.body = tk.Frame(self, bg=bg)
        self.body.pack(fill="both", expand=True, padx=px(padx), pady=px(pady))


class Pill(tk.Canvas):
    """Rounded status badge with a coloured dot; width follows the text."""

    def __init__(self, parent: tk.Misc, text: str = "", *, fg: str = theme.MUTED, bg: str = theme.SURFACE_HI,
                 border: str = theme.BORDER_HI, dot: str | None = None, font_size: int = 9, height: int = 28) -> None:
        super().__init__(parent, bg=parent.cget("bg"), highlightthickness=0, bd=0, height=px(height), width=px(10))
        self._font = theme.font(font_size, "bold")
        self._h = px(height)
        self._text, self._fg, self._bg, self._border, self._dot = text, fg, bg, border, dot
        self.bind("<Configure>", lambda _e: self._draw())
        self._draw()

    def set(self, text: str, *, fg: str | None = None, bg: str | None = None, border: str | None = None, dot: str | None | bool = False):
        self._text = text
        if fg is not None:
            self._fg = fg
        if bg is not None:
            self._bg = bg
        if border is not None:
            self._border = border
        if dot is not False:
            self._dot = dot  # None hides the dot
        self._draw()

    def _draw(self):
        self.delete("all")
        font = tkfont.Font(font=self._font)
        text_w = font.measure(self._text)
        dot_w = px(13) if self._dot else 0
        pad = px(12)
        w = text_w + dot_w + pad * 2 + 2
        h = self._h
        self.configure(width=w)
        draw_round_rect(self, 0, 0, w - 1, h - 1, h / 2, fill=self._bg, outline=self._border)
        x = pad
        if self._dot:
            r = px(3)
            cy = h / 2
            self.create_oval(x, cy - r, x + 2 * r, cy + r, fill=self._dot, outline="")
            x += px(13)
        self.create_text(x, h / 2, text=self._text, fill=self._fg, font=self._font, anchor="w")


# ------------------------------------------------------------------ scrolling

class ScrollFrame(tk.Frame):
    """Vertically scrollable container; put children into ``.inner``."""

    def __init__(self, parent: tk.Misc, *, bg: str = theme.BG) -> None:
        super().__init__(parent, bg=bg)
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0)
        self.vsb = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview, style="Dark.Vertical.TScrollbar")
        self.canvas.configure(yscrollcommand=self._on_scroll)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.vsb.grid(row=0, column=1, sticky="ns", padx=(px(3), 0))
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)
        self.inner = tk.Frame(self.canvas, bg=bg)
        self._win = self.canvas.create_window(0, 0, window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", self._sync)
        self.canvas.bind("<Configure>", self._resize)
        self.bind("<Enter>", self._bind_wheel)
        self.bind("<Leave>", self._unbind_wheel)
        self._wheel_on = False
        self._scrollable: bool | None = None

    def _on_scroll(self, first: str, last: str) -> None:
        first_f, last_f = float(first), float(last)
        scrollable = not (first_f <= 0.0 and last_f >= 1.0)
        if scrollable != self._scrollable:
            self._scrollable = scrollable
            # Only show the bar when there is something to scroll to.
            if scrollable:
                self.vsb.grid(row=0, column=1, sticky="ns", padx=(px(3), 0))
            else:
                self.vsb.grid_remove()
        self.canvas.yview_moveto(first_f)
        self.vsb.set(first, last)

    def _sync(self, _e=None) -> None:
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _resize(self, event) -> None:
        self.canvas.itemconfigure(self._win, width=event.width)
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _bind_wheel(self, _e=None) -> None:
        if not self._wheel_on:
            self.bind_all("<MouseWheel>", self._wheel)
            self._wheel_on = True

    def _unbind_wheel(self, event=None) -> None:
        if event is not None and getattr(event, "detail", "") == "NotifyInferior":
            return
        if self._wheel_on:
            self.unbind_all("<MouseWheel>")
            self._wheel_on = False

    def _wheel(self, event):
        if self._scrollable:
            self.canvas.yview_scroll(int(-event.delta / 120), "units")
        return "break"

    def scroll_to_top(self) -> None:
        self.canvas.yview_moveto(0.0)


def keycap(parent: tk.Misc, text: str, *, bg: str = theme.FIELD) -> tk.Label:
    return tk.Label(
        parent, text=text, bg=bg, fg=theme.TEXT_SOFT, font=(theme.FONT_MONO, 9, "bold"),
        padx=px(8), pady=px(3), highlightbackground=theme.BORDER_HI, highlightthickness=1,
    )
