#!/usr/bin/env python3
"""Build a clean GroqTranslator zip archive from dist/GroqTranslator v1.0.2.

Excludes runtime/user data (cache/, logs/) and refuses to package shipped configs
that still contain an API key or a hard-coded key environment name.
"""

import json
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist"
BUILD_DIR = DIST / "GroqTranslator v1.0.2"
ZIP_FILE = DIST / "GroqTranslator v1.0.2.zip"
EXCLUDE_DIRS = {"cache", "logs", "__pycache__"}
EXCLUDE_SUFFIXES = {".pyc", ".pyo"}


def check_config(path: Path) -> None:
    """Abort when a shipped config still leaks a key or carries user data."""
    data = json.loads(path.read_text(encoding="utf-8"))
    api = data.get("api") or {}
    if api.get("api_key"):
        raise SystemExit(f"refusing to zip {path}: api.api_key is not empty")
    if api.get("api_key_env") != "GROQ_API_KEY":
        raise SystemExit(f"refusing to zip {path}: api.api_key_env is not GROQ_API_KEY")
    if (data.get("capture") or {}).get("region") is not None:
        raise SystemExit(f"refusing to zip {path}: capture.region is set")
    if (data.get("voice") or {}).get("caption_box") is not None:
        raise SystemExit(f"refusing to zip {path}: voice.caption_box is set")
    if "gsk_" in json.dumps(data):
        raise SystemExit(f"refusing to zip {path}: config contains a Groq key")


def make_zip():
    """Create zip archive of the built application without personal data."""
    if not BUILD_DIR.is_dir():
        raise SystemExit(f"build directory not found: {BUILD_DIR}")
    for rel in ("config.json", "config.fivem.json", "_internal/config.json"):
        check_config(BUILD_DIR / rel)

    if ZIP_FILE.exists():
        ZIP_FILE.unlink()

    count = 0
    with zipfile.ZipFile(ZIP_FILE, "w", zipfile.ZIP_DEFLATED) as zf:
        for file in sorted(BUILD_DIR.rglob("*")):
            if not file.is_file():
                continue
            rel = file.relative_to(BUILD_DIR)
            if any(part in EXCLUDE_DIRS for part in rel.parts[:-1]):
                continue
            if file.suffix.lower() in EXCLUDE_SUFFIXES:
                continue
            zf.write(file, file.relative_to(DIST))
            count += 1

    size = ZIP_FILE.stat().st_size / (1024 * 1024)
    print(f"Created: {ZIP_FILE.name} ({size:.2f} MB, {count} files)")


if __name__ == "__main__":
    make_zip()
