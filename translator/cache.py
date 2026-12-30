"""Persistent SQLite translation cache.

Game text repeats constantly (menu labels, HUD prompts, item tooltips), so a
cache turns most lookups into zero API requests. Entries are keyed by target
language + speaking style + normalized source text, independent of model.
Styled entries use the style's cache namespace (e.g. ``aae-d762cfe6b112``, a digest of
the prompt block), so revising a style preset's prompt or lexicon automatically retires
its old cached output without a manual version bump.
"""

from __future__ import annotations

import hashlib
import sqlite3
import threading
import time
from pathlib import Path

from .style import style_cache_key

SCHEMA = """
CREATE TABLE IF NOT EXISTS translations (
    key         TEXT PRIMARY KEY,
    lang        TEXT NOT NULL,
    source      TEXT NOT NULL,
    translation TEXT NOT NULL,
    model       TEXT NOT NULL,
    created     REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_translations_lang ON translations(lang);
"""


def normalize(text: str) -> str:
    return " ".join(text.split())


class TranslationCache:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(self.path), check_same_thread=False)
        self._db.executescript(SCHEMA)
        self._db.commit()
        self.hits = 0
        self.misses = 0

    @staticmethod
    def make_key(source: str, target: str, style: str = "") -> str:
        style_key = style_cache_key(style).lower()
        # Plain entries keep the original payload so existing caches stay valid.
        if style_key:
            payload = f"{target.strip().lower()}\x00style:{style_key}\x00{normalize(source)}"
        else:
            payload = f"{target.strip().lower()}\x00{normalize(source)}"
        return hashlib.sha1(payload.encode("utf-8")).hexdigest()

    def get(self, source: str, target: str, style: str = "") -> str | None:
        key = self.make_key(source, target, style)
        with self._lock:
            row = self._db.execute(
                "SELECT translation FROM translations WHERE key = ?", (key,)
            ).fetchone()
        if row:
            self.hits += 1
            return row[0]
        self.misses += 1
        return None

    def put(
        self, source: str, target: str, translation: str, model: str = "", style: str = ""
    ) -> None:
        clean = " ".join(translation.split())
        if not clean:
            return
        with self._lock:
            self._db.execute(
                "INSERT OR REPLACE INTO translations(key, lang, source, translation, model, created)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (self.make_key(source, target, style), target.strip(), normalize(source), clean, model, time.time()),
            )
            self._db.commit()

    def count(self, target: str | None = None) -> int:
        with self._lock:
            if target:
                row = self._db.execute(
                    "SELECT COUNT(*) FROM translations WHERE lang = ?", (target,)
                ).fetchone()
            else:
                row = self._db.execute("SELECT COUNT(*) FROM translations").fetchone()
        return int(row[0]) if row else 0

    def close(self) -> None:
        with self._lock:
            self._db.close()
