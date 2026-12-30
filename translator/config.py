"""Configuration loading, deep-merge and dotted-path access."""

from __future__ import annotations

import copy
import json
import os
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def runtime_root() -> Path:
    """Folder for user-writable files (config, cache, logs).

    Source checkout -> project root. Frozen (PyInstaller) -> folder holding the exe,
    so the user can edit config.json next to the executable.
    """
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return PROJECT_ROOT


def bundled_resource(name: str) -> Path | None:
    """Locate a data file shipped with the build (PyInstaller _MEIPASS or source dir)."""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        candidate = Path(base) / name
        if candidate.is_file():
            return candidate
    candidate = PROJECT_ROOT / name
    return candidate if candidate.is_file() else None


CONFIG_PATH = runtime_root() / "config.json"

DEFAULTS: dict[str, Any] = {
    "api": {
        "base_url": "https://api.groq.com/openai/v1",
        "model": "openai/gpt-oss-20b",
        "api_key": "",
        "api_key_env": "GROQ_API_KEY",
        "api_key_env_disabled": False,
        "timeout": 30,
        "max_retries": 4,
        "temperature": 0.1,
        "max_tokens": 1216,
        "reasoning_effort": "low",
    },
    "gui": {
        # Keep the control panel above other windows (games, browser, etc.).
        "always_on_top": True,
        # Ctrl+C text anywhere -> translated in the OCR box -> result replaces the clipboard.
        "auto_translate_clipboard": True,
    },
    "language": {
        "source": "auto",
        "target": "Indonesian",
        "style": "",
        "glossary": {},
    },
    "capture": {
        "region": None,
        "monitor": 1,
        "fps": 2.5,
    },
    "ocr": {
        "min_score": 0.45,
        "min_length": 2,
        "merge_gap": 14,
        "det_limit_side_len": 1280,
        "det_limit_type": "max",
        "threads": 0,
        "skip_patterns": ["^[\\s\\d:.,%/+-]+$", "^[\\W_]+$"],
    },
    "translate": {
        "batch_size": 8,
        "stability_hits": 2,
        "ttl": 45.0,
        "hide_after": 1.0,
        "settle_s": 0.45,
        "rpm": 8,
        "max_queue": 64,
        "retry_after_fail": 20.0,
    },
    "overlay": {
        "enabled": True,
        "font": "Segoe UI",
        "font_size": 19,
        "text_color": "#FFFFFF",
        "box_color": "#0B0C10CC",
        "accent_color": "#3CE6A544",
        "shadow_color": "#000000",
        "padding": 6,
        "offset_y": 3,
        "max_width": 760,
        "mode": "below",
        "hud": False,
    },
    "hotkeys": {
        "enabled": True,
        "toggle": "ctrl+alt+t",
        "region": "ctrl+alt+r",
        "overlay": "ctrl+alt+o",
        "quit": "ctrl+alt+q",
    },
    "voice": {
        "device": "",
        "samplerate": 16000,
        "frame_ms": 30,
        "start_ms": 90,
        "silence_ms": 650,
        "min_speech_ms": 350,
        "max_segment_s": 12.0,
        "margin_db": 10.0,
        "floor_db": -55.0,
        "stt_model": "base",
        "stt_compute": "int8",
        "stt_threads": 0,
        "language": "en",
        "beam_size": 1,
        "vad_filter": True,
        "min_chars": 2,
        "caption_ttl": 12.0,
        "max_captions": 4,
        "caption_box": None,
        "caption_gap": 6,
        "batch_size": 3,
        "rpm": 15,
        "max_stt_queue": 2,
        "retry_after_fail": 15.0,
    },
}


def _deep_merge(base: dict, extra: dict) -> dict:
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _deep_merge(base[key], value)
        else:
            base[key] = copy.deepcopy(value)
    return base


class Config:
    """Mutable config with dotted access, e.g. ``cfg.get("api.model")``."""

    def __init__(self, data: dict | None = None, path: Path | str = CONFIG_PATH) -> None:
        self.path = Path(path)
        self.data = copy.deepcopy(DEFAULTS)
        if data:
            _deep_merge(self.data, data)

    @classmethod
    def load(cls, path: Path | str = CONFIG_PATH) -> "Config":
        p = Path(path)
        raw: dict = {}
        source = p if p.is_file() else bundled_resource("config.json")
        if source is not None and source.is_file():
            with source.open("r", encoding="utf-8") as fh:
                raw = json.load(fh) or {}
        return cls(raw, p)

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        with tmp.open("w", encoding="utf-8") as fh:
            json.dump(self.data, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        tmp.replace(self.path)

    def get(self, dotted: str, default: Any = None) -> Any:
        node: Any = self.data
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    def set(self, dotted: str, value: Any) -> None:
        parts = dotted.split(".")
        node = self.data
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = value

    @property
    def api_key(self) -> str:
        env_name = str(self.get("api.api_key_env", "") or "")
        from_env = os.environ.get(env_name, "") if env_name else ""
        return (from_env or str(self.get("api.api_key", "") or "")).strip()

    def region(self) -> dict | None:
        r = self.get("capture.region")
        if not isinstance(r, dict):
            return None
        try:
            box = {
                "left": int(r["left"]),
                "top": int(r["top"]),
                "width": int(r["width"]),
                "height": int(r["height"]),
            }
        except (KeyError, TypeError, ValueError):
            return None
        if box["width"] <= 0 or box["height"] <= 0:
            return None
        return box
