"""Click-through per-pixel-alpha overlay drawn with UpdateLayeredWindow.

The window never takes focus or mouse input (WS_EX_TRANSPARENT | WS_EX_NOACTIVATE),
always stays on top (WS_EX_TOPMOST) and covers the whole virtual desktop. Text
tiles are rendered with Pillow (antialiased, outlined) and composited into a
premultiplied BGRA DIB that Windows blends over whatever is underneath — so it
works on top of borderless-windowed games without touching the game process.
"""

from __future__ import annotations

import ctypes
import time
from collections import OrderedDict
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

# ------------------------------------------------------------------ Win32 glue


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class SIZE(ctypes.Structure):
    _fields_ = [("cx", ctypes.c_long), ("cy", ctypes.c_long)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", ctypes.c_uint32),
        ("biWidth", ctypes.c_int32),
        ("biHeight", ctypes.c_int32),
        ("biPlanes", ctypes.c_uint16),
        ("biBitCount", ctypes.c_uint16),
        ("biCompression", ctypes.c_uint32),
        ("biSizeImage", ctypes.c_uint32),
        ("biXPelsPerMeter", ctypes.c_int32),
        ("biYPelsPerMeter", ctypes.c_int32),
        ("biClrUsed", ctypes.c_uint32),
        ("biClrImportant", ctypes.c_uint32),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", ctypes.c_uint32 * 3)]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [
        ("BlendOp", ctypes.c_ubyte),
        ("BlendFlags", ctypes.c_ubyte),
        ("SourceConstantAlpha", ctypes.c_ubyte),
        ("AlphaFormat", ctypes.c_ubyte),
    ]


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_uint32),
        ("style", ctypes.c_uint32),
        ("lpfnWndProc", ctypes.c_void_p),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", ctypes.c_void_p),
        ("hIcon", ctypes.c_void_p),
        ("hCursor", ctypes.c_void_p),
        ("hbrBackground", ctypes.c_void_p),
        ("lpszMenuName", ctypes.c_wchar_p),
        ("lpszClassName", ctypes.c_wchar_p),
        ("hIconSm", ctypes.c_void_p),
    ]


WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint64, ctypes.c_int64)

user32.CreateWindowExW.argtypes = [
    ctypes.c_uint32, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
]
user32.CreateWindowExW.restype = ctypes.c_void_p
user32.DefWindowProcW.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint64, ctypes.c_int64]
user32.DefWindowProcW.restype = ctypes.c_ssize_t
user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
user32.RegisterClassExW.restype = ctypes.c_uint16
user32.UpdateLayeredWindow.argtypes = [
    ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(POINT), ctypes.POINTER(SIZE),
    ctypes.c_void_p, ctypes.POINTER(POINT), ctypes.c_uint32,
    ctypes.POINTER(BLENDFUNCTION), ctypes.c_uint32,
]
user32.UpdateLayeredWindow.restype = ctypes.c_int
user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
user32.DestroyWindow.argtypes = [ctypes.c_void_p]
user32.GetDC.argtypes = [ctypes.c_void_p]
user32.GetDC.restype = ctypes.c_void_p
user32.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.GetSystemMetrics.restype = ctypes.c_int
user32.PeekMessageW.argtypes = [
    ctypes.POINTER(ctypes.c_byte), ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32,
]
user32.PeekMessageW.restype = ctypes.c_int
user32.TranslateMessage.argtypes = [ctypes.POINTER(ctypes.c_byte)]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(ctypes.c_byte)]
user32.IsWindow.argtypes = [ctypes.c_void_p]
user32.IsWindowVisible.argtypes = [ctypes.c_void_p]
user32.SetWindowPos.argtypes = [
    ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint32,
]
gdi32.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
gdi32.CreateCompatibleDC.restype = ctypes.c_void_p
gdi32.CreateDIBSection.argtypes = [
    ctypes.c_void_p, ctypes.POINTER(BITMAPINFO), ctypes.c_uint32,
    ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p, ctypes.c_uint32,
]
gdi32.CreateDIBSection.restype = ctypes.c_void_p
gdi32.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
gdi32.SelectObject.restype = ctypes.c_void_p
gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
gdi32.DeleteDC.argtypes = [ctypes.c_void_p]

WS_POPUP = 0x80000000
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOPMOST = 0x00000008
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOOLWINDOW = 0x00000080
SW_HIDE = 0
SW_SHOWNOACTIVATE = 4
ULW_ALPHA = 0x02
AC_SRC_OVER = 0x00
AC_SRC_ALPHA = 0x01
HWND_TOPMOST = -1
SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001
SWP_NOACTIVATE = 0x0010
WM_DESTROY = 0x0002
WM_DISPLAYCHANGE = 0x007E
WM_DPICHANGED = 0x02E0
SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

CLASS_NAME = "GroqTranslatorOverlayWnd"


def enable_dpi_awareness() -> None:
    """Make process coordinates equal physical pixels (mss + window + fonts agree)."""
    try:
        if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return
    except Exception:
        pass
    try:
        shcore = ctypes.WinDLL("shcore")
        shcore.SetProcessDpiAwareness(2)
        return
    except Exception:
        pass
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass


def virtual_screen() -> tuple[int, int, int, int]:
    return (
        user32.GetSystemMetrics(SM_XVIRTUALSCREEN),
        user32.GetSystemMetrics(SM_YVIRTUALSCREEN),
        user32.GetSystemMetrics(SM_CXVIRTUALSCREEN),
        user32.GetSystemMetrics(SM_CYVIRTUALSCREEN),
    )


def parse_color(value: str, default: tuple[int, int, int, int] = (255, 255, 255, 255)) -> tuple[int, int, int, int]:
    if not isinstance(value, str):
        return default
    s = value.strip().lstrip("#")
    try:
        if len(s) == 6:
            return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16), 255)
        if len(s) == 8:
            return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16), int(s[6:8], 16))
    except ValueError:
        pass
    return default


def resolve_font(name: str) -> str:
    fonts_dir = Path(r"C:\Windows\Fonts")
    candidates = [
        fonts_dir / f"{name.replace(' ', '').lower()}.ttf",
        fonts_dir / f"{name.lower()}.ttf",
        fonts_dir / "segoeui.ttf",
        fonts_dir / "arial.ttf",
    ]
    for cand in candidates:
        if cand.is_file():
            return str(cand)
    return "arial.ttf"


class OverlayWindow:
    def __init__(self, cfg) -> None:
        self.cfg = cfg
        self.font_path = resolve_font(str(cfg.get("overlay.font", "Segoe UI")))
        self.font_size = int(cfg.get("overlay.font_size", 19))
        self.text_color = parse_color(str(cfg.get("overlay.text_color", "#FFFFFF")))
        self.box_color = parse_color(str(cfg.get("overlay.box_color", "#0B0C10CC")), (11, 12, 16, 204))
        self.accent_color = parse_color(str(cfg.get("overlay.accent_color", "#3CE6A544")), (60, 230, 165, 68))
        self.shadow_color = parse_color(str(cfg.get("overlay.shadow_color", "#000000")), (0, 0, 0, 255))
        self.padding = int(cfg.get("overlay.padding", 6))
        self.offset_y = int(cfg.get("overlay.offset_y", 3))
        self.max_width = int(cfg.get("overlay.max_width", 760))
        self.mode = str(cfg.get("overlay.mode", "below"))
        self._font = ImageFont.truetype(self.font_path, self.font_size)
        self._line_height = int(self.font_size * 1.3)
        self._stroke = 2

        self.hwnd: int | None = None
        self._wndproc = WNDPROC(self._wnd_proc)
        self._vx = self._vy = 0
        self._w = self._h = 0
        self._base: Image.Image | None = None
        self._screen_dc = None
        self._mem_dc = None
        self._dib = None
        self._bits = None
        self._dib_size = (0, 0)
        self._tiles: "OrderedDict[tuple[str, int], Image.Image]" = OrderedDict()
        self._tile_limit = 400
        self._visible = False
        self._last_render = 0.0
        self.render_count = 0
        self.last_layout: list[tuple[int, int, int, int]] = []

    # ---------------------------------------------------------------- lifecycle
    def create(self) -> None:
        enable_dpi_awareness()
        self._vx, self._vy, self._w, self._h = virtual_screen()
        hinst = ctypes.windll.kernel32.GetModuleHandleW(None)
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.style = 0
        wc.lpfnWndProc = ctypes.cast(self._wndproc, ctypes.c_void_p).value
        wc.cbClsExtra = 0
        wc.cbWndExtra = 0
        wc.hInstance = hinst
        wc.hIcon = None
        wc.hCursor = None
        wc.hbrBackground = None
        wc.lpszMenuName = None
        wc.lpszClassName = CLASS_NAME
        wc.hIconSm = None
        if not user32.RegisterClassExW(ctypes.byref(wc)):
            err = ctypes.get_last_error()
            if err not in (0, 1410):  # 1410 = class already registered
                raise OSError(f"RegisterClassExW failed (winerror {err})")
        ex_style = WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
        self.hwnd = user32.CreateWindowExW(
            ex_style, CLASS_NAME, "groq-translator-overlay", WS_POPUP,
            self._vx, self._vy, self._w, self._h, None, None, hinst, None,
        )
        if not self.hwnd:
            raise OSError(f"CreateWindowExW failed (winerror {ctypes.get_last_error()})")
        user32.ShowWindow(self.hwnd, SW_SHOWNOACTIVATE)
        self._visible = True
        self._base = Image.new("RGBA", (self._w, self._h), (0, 0, 0, 0))
        self._ensure_dib()
        # Paint one empty frame so the layered surface exists immediately.
        self._blit(np.zeros((self._h, self._w, 4), dtype=np.uint8))

    def destroy(self) -> None:
        if self.hwnd:
            user32.DestroyWindow(self.hwnd)
            self.hwnd = None
        if self._dib:
            gdi32.DeleteObject(self._dib)
            self._dib = None
        if self._mem_dc:
            gdi32.DeleteDC(self._mem_dc)
            self._mem_dc = None
        if self._screen_dc:
            user32.ReleaseDC(None, self._screen_dc)
            self._screen_dc = None

    def set_visible(self, visible: bool) -> None:
        if not self.hwnd or visible == self._visible:
            return
        user32.ShowWindow(self.hwnd, SW_SHOWNOACTIVATE if visible else SW_HIDE)
        self._visible = visible
        if visible:
            user32.SetWindowPos(self.hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)

    @property
    def visible(self) -> bool:
        return self._visible

    # ------------------------------------------------------------------ message
    def _wnd_proc(self, hwnd, msg, wparam, lparam):
        if msg == WM_DESTROY:
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def pump(self) -> None:
        """Drain pending window messages (keeps the window responsive)."""
        msg = (ctypes.c_byte * 128)()
        while user32.PeekMessageW(msg, None, 0, 0, 1):
            user32.TranslateMessage(msg)
            user32.DispatchMessageW(msg)

    # ------------------------------------------------------------------- drawing
    def _wrap(self, text: str, max_width: int) -> list[str]:
        words = text.split()
        lines: list[str] = []
        current = ""
        for word in words:
            trial = (current + " " + word).strip()
            if not current or self._font.getlength(trial) <= max_width:
                current = trial
            else:
                lines.append(current)
                current = word
        if current:
            lines.append(current)
        if len(lines) > 6:
            lines = lines[:6]
            lines[-1] = lines[-1].rstrip() + "…"
        return lines or [""]

    def _tile(self, text: str, wrap_width: int) -> Image.Image:
        key = (text, wrap_width)
        cached = self._tiles.get(key)
        if cached is not None:
            self._tiles.move_to_end(key)
            return cached
        lines = self._wrap(text, wrap_width)
        pad = self.padding
        stroke = self._stroke
        text_w = int(max(self._font.getlength(line) for line in lines)) + stroke * 2
        width = max(8, text_w + pad * 2)
        height = self._line_height * len(lines) + pad * 2
        tile = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        draw = ImageDraw.Draw(tile)
        draw.rounded_rectangle([0, 0, width - 1, height - 1], radius=6, fill=self.box_color, outline=self.accent_color, width=1)
        y = pad
        for line in lines:
            draw.text((pad + stroke + 1, y + stroke + 1), line, font=self._font, fill=(0, 0, 0, 200))
            draw.text((pad + stroke, y + stroke), line, font=self._font, fill=self.text_color,
                      stroke_width=stroke, stroke_fill=self.shadow_color)
            y += self._line_height
        self._tiles[key] = tile
        if len(self._tiles) > self._tile_limit:
            self._tiles.popitem(last=False)
        return tile

    @staticmethod
    def _sort_key(pair: tuple[int, dict]) -> tuple[int, int, int]:
        idx, item = pair
        box = item.get("box") or (0, 0, 0, 0)
        try:
            return int(box[1]), int(box[0]), idx
        except (TypeError, ValueError, IndexError):
            return 0, 0, idx

    @staticmethod
    def _resolve_overlap(
        x: int, y: int, w: int, h: int, placed: list[tuple[int, int, int, int]], gap: int = 2
    ) -> int:
        """Push a tile down until it overlaps no already-placed tile."""
        moved = True
        guard = 0
        while moved and guard < 128:
            moved = False
            guard += 1
            for px, py, pw, ph in placed:
                if x < px + pw and px < x + w and y < py + ph and py < y + h:
                    y = py + ph + gap
                    moved = True
        return y

    def render(self, items: list[dict]) -> None:
        """items: [{'text': str, 'box': (x1, y1, x2, y2) in screen pixels}, ...]"""
        if not self.hwnd or self._base is None:
            return
        base = self._base
        base.paste((0, 0, 0, 0), (0, 0, self._w, self._h))
        stack_y: int | None = None
        placed: list[tuple[int, int, int, int]] = []
        for _idx, item in sorted(enumerate(items), key=self._sort_key):
            text = str(item.get("text") or "").strip()
            if not text:
                continue
            box = item.get("box") or (0, 0, 200, 24)
            x1, y1, x2, y2 = (int(v) for v in box[:4])
            line_w = max(120, x2 - x1)
            wrap_w = min(self.max_width, max(line_w, 200)) - self.padding * 2 - self._stroke * 2
            tile = self._tile(text, wrap_w)
            x = x1 - self._vx
            if item.get("anchor") == "topleft" or self.mode == "replace":
                y = y1 - self._vy
            else:
                y = y2 + self.offset_y - self._vy
            if item.get("stack"):
                y = stack_y if stack_y is not None else y
            x = max(0, min(x, self._w - tile.width))
            y = max(0, y)
            if x + tile.width <= 0:
                continue
            y = self._resolve_overlap(x, y, tile.width, tile.height, placed)
            # A tile only fits when its whole box stays on screen; otherwise drop it
            # rather than clamping it on top of the tiles already drawn.
            if y + tile.height > self._h:
                continue
            placed.append((x, y, tile.width, tile.height))
            if item.get("stack"):
                stack_y = y + tile.height + int(item.get("gap", 6))
            base.alpha_composite(tile, (x, y))
        self.last_layout = placed

        rgba = np.asarray(base, dtype=np.uint8).astype(np.uint16)
        bgra = np.empty((self._h, self._w, 4), dtype=np.uint8)
        alpha = rgba[:, :, 3]
        bgra[:, :, 0] = (rgba[:, :, 2] * alpha // 255).astype(np.uint8)
        bgra[:, :, 1] = (rgba[:, :, 1] * alpha // 255).astype(np.uint8)
        bgra[:, :, 2] = (rgba[:, :, 0] * alpha // 255).astype(np.uint8)
        bgra[:, :, 3] = alpha.astype(np.uint8)
        self._blit(bgra)
        self._last_render = time.time()
        self.render_count += 1

    def _ensure_dib(self) -> None:
        size = (self._w, self._h)
        if self._dib and self._dib_size == size:
            return
        if self._dib:
            gdi32.DeleteObject(self._dib)
            self._dib = None
        if not self._screen_dc:
            self._screen_dc = user32.GetDC(None)
        if not self._mem_dc:
            self._mem_dc = gdi32.CreateCompatibleDC(self._screen_dc)
        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = self._w
        bmi.bmiHeader.biHeight = -self._h  # top-down
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0  # BI_RGB
        bits = ctypes.c_void_p()
        self._dib = gdi32.CreateDIBSection(self._mem_dc, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
        if not self._dib:
            raise OSError(f"CreateDIBSection failed (winerror {ctypes.get_last_error()})")
        gdi32.SelectObject(self._mem_dc, self._dib)
        self._bits = bits.value
        self._dib_size = size

    def _blit(self, bgra: np.ndarray) -> None:
        if not self.hwnd or self._bits is None:
            return
        if not bgra.flags["C_CONTIGUOUS"]:
            bgra = np.ascontiguousarray(bgra)
        ctypes.memmove(self._bits, bgra.ctypes.data, bgra.nbytes)
        blend = BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
        dst = POINT(self._vx, self._vy)
        size = SIZE(self._w, self._h)
        src = POINT(0, 0)
        ok = user32.UpdateLayeredWindow(
            self.hwnd, self._screen_dc, ctypes.byref(dst), ctypes.byref(size),
            self._mem_dc, ctypes.byref(src), 0, ctypes.byref(blend), ULW_ALPHA,
        )
        if not ok:
            raise OSError(f"UpdateLayeredWindow failed (winerror {ctypes.get_last_error()})")
