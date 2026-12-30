"""Manual (typed or pasted) text translation for the control panel.

The OCR card's translation box doubles as a paste-to-translate surface: text
typed or pasted there is sent to Groq with the active profile's target
language, source language and glossary.  Keeping request shaping separate
from the Tk callbacks lets the whole flow be tested without a window.
"""

from __future__ import annotations

from ..config import Config
from ..groq_client import AuthError, GroqClient, RateLimited


def split_text_lines(text: str) -> list[str]:
    """Split pasted/typed text into non-empty stripped lines (CRLF/CR safe)."""
    normalised = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    return [line.strip() for line in normalised.split("\n") if line.strip()]


def build_client(cfg: Config) -> GroqClient | None:
    """Build a Groq client from the active profile, or None when no API key."""
    key = cfg.api_key
    if not key:
        return None
    return GroqClient(
        api_key=key,
        base_url=str(cfg.get("api.base_url")),
        model=str(cfg.get("api.model")),
        timeout=float(cfg.get("api.timeout", 30)),
        max_retries=int(cfg.get("api.max_retries", 4)),
        temperature=float(cfg.get("api.temperature", 0.1)),
        max_tokens=int(cfg.get("api.max_tokens", 1216)),
        # One-off requests: no pacing, so a paste never waits an rpm interval.
        rpm=0.0,
        reasoning_effort=cfg.get("api.reasoning_effort"),
    )


def translate_lines(
    client: GroqClient,
    lines: list[str],
    *,
    target: str,
    source: str = "auto",
    glossary: dict | None = None,
    batch_size: int = 8,
    style: str = "",
) -> list[str | None]:
    """Translate lines in batches; returns values aligned with ``lines``."""
    size = max(1, int(batch_size or 1))
    out: list[str | None] = []
    for start in range(0, len(lines), size):
        out.extend(
            client.translate_batch(lines[start : start + size], target, source, glossary, style=style)
        )
    return out


def describe_error(exc: Exception) -> str:
    """Short Indonesian error text for the toast/log."""
    if isinstance(exc, AuthError):
        return f"API key Groq ditolak ({exc.status or 401}). Periksa Pengaturan → API key."
    if isinstance(exc, RateLimited):
        wait = getattr(exc, "retry_after", 0) or 0
        return f"Groq membatasi permintaan (429). Coba lagi dalam {max(1, round(wait))} dtk."
    return str(exc).strip() or type(exc).__name__
