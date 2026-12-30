"""Screen-region capture (mss / GDI BitBlt)."""

from __future__ import annotations

import threading

import numpy as np


class ScreenCapture:
    """Thread-safe wrapper around mss; one mss instance per thread."""

    def __init__(self, region: dict | None = None, monitor: int = 1) -> None:
        self.region = dict(region) if region else None
        self.monitor = int(monitor or 1)
        self._local = threading.local()

    def _sct(self):
        sct = getattr(self._local, "sct", None)
        if sct is None:
            import mss

            sct = mss.mss()
            self._local.sct = sct
        return sct

    def set_region(self, region: dict | None) -> None:
        self.region = dict(region) if region else None

    def bounds(self) -> dict:
        """Current capture rectangle in physical screen pixels."""
        if self.region and int(self.region.get("width", 0)) > 0 and int(self.region.get("height", 0)) > 0:
            r = self.region
            return {
                "left": int(r["left"]),
                "top": int(r["top"]),
                "width": int(r["width"]),
                "height": int(r["height"]),
            }
        sct = self._sct()
        mon = sct.monitors[self.monitor]
        return dict(mon)

    def grab(self) -> np.ndarray:
        """Return BGR uint8 frame of the capture rectangle."""
        b = self.bounds()
        shot = self._sct().grab(b)
        buf = np.frombuffer(shot.bgra, dtype=np.uint8).reshape(shot.height, shot.width, 4)
        return buf[:, :, :3].copy()
