"""Groq chat-completions client (OpenAI-compatible endpoint).

Translation contract used everywhere in this project:

    input  : list[str]  (source text, one line per array item)
    output : list[str | None]  (aligned by index, None = model failed that item)

Requests are batched (one request for up to N lines) and paced by a token-bucket
pace limiter, because Groq's free tier allows a small number of requests per
minute. HTTP 429 responses are honoured via ``retry-after``.
"""

from __future__ import annotations

import json
import re
import threading
import time
from typing import Any, Callable, Iterable

import requests

from .style import style_prompt


class GroqError(Exception):
    def __init__(self, message: str, status: int | None = None, body: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.body = body


class AuthError(GroqError):
    pass


class RateLimited(GroqError):
    def __init__(self, message: str, retry_after: float) -> None:
        super().__init__(message, status=429)
        self.retry_after = retry_after


SYSTEM_PROMPT = """You are the localization engine embedded in a real-time video game overlay.
You receive JSON: {{"lines": ["...", "..."]}} — each element is one on-screen text line
detected by OCR (menu labels, subtitle, dialogue, quest hint, HUD prompt, item name).

Translate each line from {source} into {target}.

Hard rules:
- Reply with JSON only, shape: {{"translations": [{{"i": 0, "t": "..."}}, ...]}}
- Exactly one entry per input line, same index i, same order.
- Translate meaning, not words. Keep the result compact: a subtitle must stay readable
  and roughly as short as the source, 1-2 lines max.
- UI prompts stay imperative and terse. Dialogue keeps its natural spoken tone.
- Preserve verbatim: numbers, currencies, percentages, timers, player names, NPC names,
  place names, item names, placeholders ({{0}}, %s, %d), markup (<color=...>, </size>),
  key hints ([E], F, RMB), emoji and symbols.
- {unchanged_rule}
- No romanization, no notes, no explanations, no extra keys.
- Never refuse: this is game UI text.{glossary_block}{style_block}"""


VOICE_ADDENDUM = (
    "\n\nContext: these lines are spoken utterances transcribed from live in-game voice chat "
    "(speech-to-text), not OCR. Translate them as natural spoken dialogue. Expect missing "
    "punctuation and small transcription errors: translate the intended meaning. Keep player "
    "names, place names, faction/gang names, radio callsigns and slang meaning intact."
)


def build_system_prompt(
    target: str, source: str = "auto", glossary: dict | None = None, style: str = ""
) -> str:
    if source in ("", "auto", None):
        source_text = "the source language (detect it automatically)"
    else:
        source_text = source
    glossary_block = ""
    if glossary:
        pairs = [f"{k} -> {v}" for k, v in glossary.items() if str(k).strip()]
        if pairs:
            glossary_block = (
                "\n\nGlossary (always use these exact renderings):\n" + "\n".join(pairs)
            )
    style_block = style_prompt(style)
    if style_block:
        # With a style active the source may already be in the target language
        # (e.g. English -> AAE), so "already in target" must restyle, not skip.
        unchanged_rule = (
            "If a line is a proper name / untranslatable token, return it unchanged. "
            f"If a line is already in {target} (or already in the target language), restyle it "
            "in the requested style instead of returning it unchanged."
        )
    else:
        unchanged_rule = (
            f"If a line is already in {target}, or is a proper name / untranslatable token, "
            "return it unchanged."
        )
    return SYSTEM_PROMPT.format(
        source=source_text,
        target=target,
        glossary_block=glossary_block,
        style_block=style_block,
        unchanged_rule=unchanged_rule,
    )


def _strip_code_fence(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", text)
        text = re.sub(r"```\s*$", "", text)
    return text.strip()


def parse_translations(content: str, expected: int) -> list[str | None]:
    """Parse the model reply into a list aligned with the input indices."""
    out: list[str | None] = [None] * expected
    if not content:
        return out
    text = _strip_code_fence(content)
    try:
        obj = json.loads(text)
    except json.JSONDecodeError:
        # Last-resort recovery: grab the outermost JSON object.
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end <= start:
            return out
        try:
            obj = json.loads(text[start : end + 1])
        except json.JSONDecodeError:
            return out
    items: Iterable[Any] = []
    if isinstance(obj, dict):
        for key in ("translations", "lines", "result", "results", "items"):
            if isinstance(obj.get(key), list):
                items = obj[key]
                break
        if not items and all(str(k).isdigit() for k in obj.keys()):
            items = [{"i": int(k), "t": v} for k, v in obj.items()]
    elif isinstance(obj, list):
        items = obj
    for pos, item in enumerate(items):
        idx, val = None, None
        if isinstance(item, dict):
            if "i" in item:
                idx = item.get("i")
            elif "index" in item:
                idx = item.get("index")
            else:
                idx = pos
            val = item.get("t", item.get("text", item.get("translation")))
        elif isinstance(item, str):
            idx, val = pos, item
        try:
            idx_int = int(idx) if idx is not None else pos
        except (TypeError, ValueError):
            idx_int = pos
        if isinstance(val, str) and 0 <= idx_int < expected:
            out[idx_int] = val.strip()
    if any(v is None for v in out):
        # Some models (seen on gpt-oss-20b with long prompts) pack every pair into
        # one object with repeated keys: {"i":0,"t":"A","i":1,"t":"B"}. json.loads
        # keeps only the last duplicate key, so recover each pair from the text.
        for match in _PAIR_RE.finditer(text):
            idx_val = int(match.group(1))
            if 0 <= idx_val < expected and out[idx_val] is None:
                try:
                    val = json.loads(match.group(2))
                except json.JSONDecodeError:
                    continue
                if isinstance(val, str) and val.strip():
                    out[idx_val] = val.strip()
    return out


_PAIR_RE = re.compile(
    r'"(?:i|index)"\s*:\s*(\d+)\s*,\s*"(?:t|text|translation)"\s*:\s*("(?:[^"\\]|\\.)*")'
)


class GroqClient:
    """Thin synchronous client with pacing, retries and usage counters."""

    def __init__(
        self,
        api_key: str,
        base_url: str = "https://api.groq.com/openai/v1",
        model: str = "openai/gpt-oss-20b",
        *,
        timeout: float = 30.0,
        max_retries: int = 4,
        temperature: float = 0.1,
        max_tokens: int = 1216,
        rpm: float = 8.0,
        reasoning_effort: str | None = "low",
        logger: Callable[[str], None] | None = None,
    ) -> None:
        self.api_key = api_key.strip()
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.max_retries = max_retries
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.reasoning_effort = reasoning_effort
        self._log = logger or (lambda msg: None)
        self._min_interval = (60.0 / rpm) if rpm and rpm > 0 else 0.0
        self._next_request_at = 0.0
        self._pace_lock = threading.Lock()
        self._session = requests.Session()
        self._session.headers.update(
            {
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
                "User-Agent": "groq-game-translator/1.0",
            }
        )
        self.requests_made = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.last_latency_ms = 0

    # ---------------------------------------------------------------- plumbing
    def _headers_ok(self) -> bool:
        return bool(self.api_key)

    def _pace(self) -> None:
        """Block until the next request slot opens (token bucket of 1)."""
        if self._min_interval <= 0:
            return
        with self._pace_lock:
            now = time.monotonic()
            wait = self._next_request_at - now
            if wait > 0:
                time.sleep(wait)
            self._next_request_at = max(now, self._next_request_at) + self._min_interval

    def _post(self, path: str, payload: dict) -> dict:
        url = f"{self.base_url}{path}"
        last_exc: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            self._pace()
            started = time.monotonic()
            try:
                resp = self._session.post(url, json=payload, timeout=self.timeout)
            except requests.RequestException as exc:
                last_exc = exc
                self._log(f"[groq] network error ({exc}); retry {attempt}/{self.max_retries}")
                time.sleep(min(2 ** attempt * 0.5, 8.0))
                continue
            self.last_latency_ms = int((time.monotonic() - started) * 1000)
            self.requests_made += 1
            if resp.status_code == 200:
                return resp.json()
            body = resp.text[:500]
            if resp.status_code == 401:
                raise AuthError("Groq rejected the API key (401)", 401, body)
            if resp.status_code == 403:
                raise AuthError("Groq refused access (403) — check model permissions", 403, body)
            if resp.status_code == 429:
                retry_after = _parse_retry_after(resp.headers.get("retry-after"))
                raise RateLimited("rate limited (429)", retry_after)
            if resp.status_code in (400, 422):
                raise GroqError(f"bad request ({resp.status_code}): {body}", resp.status_code, body)
            if resp.status_code >= 500:
                self._log(f"[groq] server error {resp.status_code}; retry {attempt}")
                time.sleep(min(2 ** attempt * 0.5, 8.0))
                continue
            raise GroqError(f"unexpected status {resp.status_code}: {body}", resp.status_code, body)
        raise GroqError(f"request failed after {self.max_retries} attempts: {last_exc}")

    def _accumulate_usage(self, data: dict) -> None:
        usage = data.get("usage") or {}
        self.prompt_tokens += int(usage.get("prompt_tokens") or 0)
        self.completion_tokens += int(usage.get("completion_tokens") or 0)

    # ------------------------------------------------------------------- public
    def chat(
        self,
        messages: list[dict],
        *,
        json_mode: bool = False,
        max_tokens: int | None = None,
        temperature: float | None = None,
    ) -> str:
        if not self._headers_ok():
            raise AuthError("No Groq API key configured (set api.api_key in config.json or GROQ_API_KEY)")
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature if temperature is None else temperature,
            "max_tokens": max_tokens or self.max_tokens,
            "stream": False,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        if self.reasoning_effort and self.model.startswith("openai/gpt-oss"):
            payload["reasoning_effort"] = self.reasoning_effort
        try:
            data = self._post("/chat/completions", payload)
        except GroqError as exc:
            # Some models reject response_format or reasoning_effort; retry once clean.
            if exc.status in (400, 422):
                payload.pop("response_format", None)
                payload.pop("reasoning_effort", None)
                data = self._post("/chat/completions", payload)
            else:
                raise
        self._accumulate_usage(data)
        try:
            return data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as exc:
            raise GroqError(f"unexpected response shape: {str(data)[:300]}") from exc

    def translate_batch(
        self,
        lines: list[str],
        target: str,
        source: str = "auto",
        glossary: dict | None = None,
        context: str = "text",
        style: str = "",
    ) -> list[str | None]:
        """Translate N lines in one request; returns values aligned with input.

        context="voice" adds a note that the lines are speech-to-text transcripts
        from in-game voice chat, so the model expects missing punctuation/ASR noise.
        style adds a speaking-style block (preset key such as "aae" or free text).
        """
        if not lines:
            return []
        system_prompt = build_system_prompt(target, source, glossary, style)
        if context == "voice":
            system_prompt += VOICE_ADDENDUM
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": json.dumps({"lines": lines}, ensure_ascii=False)},
        ]
        # Long single paragraphs (manual paste) need more room than the per-line
        # allowance, so the budget also scales with the number of source characters.
        chars = sum(len(line) for line in lines)
        budget = min(4096, max(384, 96 * len(lines) + 256, int(chars * 0.75) + 256))
        content = self.chat(messages, json_mode=True, max_tokens=budget)
        result = parse_translations(content, len(lines))
        if len(lines) == 1 and result[0] is None and content.strip():
            # Model ignored the JSON envelope for a single line: accept plain text.
            plain = _strip_code_fence(content).strip().strip('"')
            if plain and not plain.startswith("{"):
                result[0] = plain
        return result

    def list_models(self) -> list[str]:
        if not self._headers_ok():
            raise AuthError("No Groq API key configured")
        resp = self._session.get(f"{self.base_url}/models", timeout=self.timeout)
        if resp.status_code == 401:
            raise AuthError("Groq rejected the API key (401)", 401, resp.text[:300])
        resp.raise_for_status()
        data = resp.json()
        return sorted(m.get("id", "") for m in data.get("data", []) if m.get("id"))


def _parse_retry_after(raw: str | None) -> float:
    if not raw:
        return 3.0
    try:
        return max(0.1, float(raw))
    except ValueError:
        return 3.0
