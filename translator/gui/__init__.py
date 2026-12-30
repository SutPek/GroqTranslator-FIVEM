"""Tkinter control panel for Groq Translator (OCR translation box + voice captions)."""

from __future__ import annotations

from pathlib import Path


def launch_gui(config_path: Path | str | None = None) -> int:
    from .app import run_app

    return run_app(config_path)
