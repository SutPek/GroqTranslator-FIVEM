"""Full-screen drag rectangle picker (Tkinter) used to choose the OCR region.

Returns screen coordinates in physical pixels (process is DPI-aware by the time
the overlay starts; the picker calls enable_dpi_awareness itself as well).

Mouse positions are read with Win32 ``GetCursorPos`` instead of Tk's
``event.x_root``: Tk 8.6 on Windows can report root coordinates relative to a
stale window origin while the window is still settling, which produced
off-by-a-few-pixels rectangles (and occasionally a press recorded at the
previous cursor position). ``GetCursorPos`` is the same physical coordinate
space that ``mss``, the overlay and the saved config use.
"""

from __future__ import annotations

import ctypes
import os
import time

from .overlay import enable_dpi_awareness, user32, virtual_screen

_root = None

_DEBUG = os.environ.get("GROQ_TRANSLATOR_PICKER_DEBUG", "")


def _dbg(message: str) -> None:
    if not _DEBUG:
        return
    try:
        with open(_DEBUG, "a", encoding="utf-8") as handle:
            handle.write(f"{time.time():.3f} {message}\n")
    except OSError:
        pass


class _Point(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


def _cursor_pos() -> tuple[int, int]:
    pt = _Point()
    if not user32.GetCursorPos(ctypes.byref(pt)):
        return 0, 0
    return int(pt.x), int(pt.y)


def _get_root():
    global _root
    import tkinter as tk

    if _root is None:
        try:
            _root.winfo_exists()
        except Exception:
            _root = tk.Tk()
            _root.withdraw()
        if not _root.winfo_exists():
            _root = tk.Tk()
            _root.withdraw()
    return _root


def pick_region(prompt: str = "Drag to select the game text area   |   Esc = cancel") -> dict | None:
    """Show a translucent full-desktop canvas and return {left, top, width, height}."""
    import tkinter as tk

    enable_dpi_awareness()
    vx, vy, vw, vh = virtual_screen()
    root = _get_root()
    top = tk.Toplevel(root)
    top.overrideredirect(True)
    top.attributes("-topmost", True)
    top.attributes("-alpha", 0.45)
    top.geometry(f"{vw}x{vh}+{vx}+{vy}")
    top.configure(bg="black")

    canvas = tk.Canvas(top, bg="black", highlightthickness=0, cursor="crosshair")
    canvas.pack(fill="both", expand=True)
    canvas.create_text(
        vw // 2, 48, text=prompt, fill="#3CE6A5", font=("Segoe UI", 18, "bold"),
    )

    state = {"x0": None, "y0": None, "rect": None, "result": None, "drawing": False}
    _dbg(f"open geometry={vw}x{vh}+{vx}+{vy}")

    def on_press(_event=None):
        state["x0"], state["y0"] = _cursor_pos()
        _dbg(f"press {state['x0']},{state['y0']}")
        state["drawing"] = True
        if state["rect"] is not None:
            canvas.delete(state["rect"])
        cx, cy = state["x0"] - vx, state["y0"] - vy
        state["rect"] = canvas.create_rectangle(
            cx, cy, cx, cy, outline="#3CE6A5", width=2, fill="#0B0C10"
        )

    def track():
        if not state["drawing"] or state["rect"] is None:
            return
        cx, cy = _cursor_pos()
        canvas.coords(state["rect"], state["x0"] - vx, state["y0"] - vy, cx - vx, cy - vy)

    def poll():
        try:
            if not top.winfo_exists():
                return
        except Exception:
            return
        track()
        top.after(15, poll)

    def on_release(_event=None):
        if state["x0"] is None:
            return
        x1, y1 = _cursor_pos()
        _dbg(f"release {x1},{y1} from {state['x0']},{state['y0']}")
        left, top_y = min(state["x0"], x1), min(state["y0"], y1)
        width, height = abs(x1 - state["x0"]), abs(y1 - state["y0"])
        if width >= 16 and height >= 16:
            state["result"] = {"left": int(left), "top": int(top_y), "width": int(width), "height": int(height)}
        done()

    def done(_event=None):
        _dbg(f"done event={_event!r} result={state['result']}")
        state["drawing"] = False
        try:
            top.grab_release()
        except Exception:
            pass
        top.destroy()

    canvas.bind("<ButtonPress-1>", on_press)
    canvas.bind("<B1-Motion>", lambda _e: track())
    canvas.bind("<ButtonRelease-1>", on_release)
    canvas.bind("<ButtonPress-3>", lambda e: done(e))
    top.bind("<Escape>", done)
    top.after(100, lambda: top.focus_force())
    top.after(15, poll)
    try:
        top.grab_set()
    except Exception:
        pass
    root.wait_window(top)
    return state["result"]
