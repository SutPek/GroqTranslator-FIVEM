"""Global hotkeys without hooks or extra dependencies.

GetAsyncKeyState reports physical key state for the whole desktop, so polling
it from a thread works while the game has focus and needs no keyboard hook.
"""

from __future__ import annotations

import ctypes
import threading
from typing import Callable

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short

_MODS = {
    "ctrl": 0x11, "control": 0x11,
    "alt": 0x12, "menu": 0x12,
    "shift": 0x10,
    "win": 0x5B, "super": 0x5B,
}


def parse_combo(combo: str) -> tuple[tuple[int, ...], int]:
    """'ctrl+alt+t' -> ((0x11, 0x12), 0x54). Raises ValueError on junk."""
    parts = [p.strip().lower() for p in combo.replace(" ", "").split("+") if p.strip()]
    if not parts:
        raise ValueError("empty hotkey")
    mods: list[int] = []
    vk: int | None = None
    for part in parts:
        if part in _MODS:
            mods.append(_MODS[part])
        elif len(part) >= 2 and part[0] == "f" and part[1:].isdigit() and 1 <= int(part[1:]) <= 24:
            vk = 0x6F + int(part[1:])
        elif len(part) == 1 and (part.isalpha() or part.isdigit()):
            vk = ord(part.upper())
        elif part in ("esc", "escape"):
            vk = 0x1B
        elif part == "space":
            vk = 0x20
        elif part == "tab":
            vk = 0x09
        else:
            raise ValueError(f"unknown key '{part}' in combo '{combo}'")
    if vk is None:
        raise ValueError(f"combo '{combo}' has no non-modifier key")
    return tuple(mods), vk


def _down(vk: int) -> bool:
    return bool(user32.GetAsyncKeyState(vk) & 0x8000)


class HotkeyWatcher(threading.Thread):
    daemon = True

    def __init__(self, bindings: dict[str, tuple[str, Callable[[], None]]], poll: float = 0.04) -> None:
        super().__init__(name="hotkeys")
        self.poll = poll
        self._bindings: list[tuple[str, tuple[int, ...], int, Callable[[], None]]] = []
        self._held: dict[str, bool] = {}
        self._stop_event = threading.Event()
        for name, (combo, callback) in bindings.items():
            mods, vk = parse_combo(combo)
            self._bindings.append((name, mods, vk, callback))
            self._held[name] = False

    def stop(self) -> None:
        self._stop_event.set()

    def run(self) -> None:
        while not self._stop_event.wait(self.poll):
            for name, mods, vk, callback in self._bindings:
                pressed = _down(vk) and all(_down(m) for m in mods)
                if pressed and not self._held[name]:
                    self._held[name] = True
                    try:
                        callback()
                    except Exception as exc:  # never kill the watcher
                        print(f"[hotkey] {name} failed: {exc}")
                elif not pressed and self._held[name]:
                    self._held[name] = False
