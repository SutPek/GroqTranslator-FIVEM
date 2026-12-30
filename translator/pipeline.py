"""Capture -> OCR -> dedupe -> Groq translate -> overlay orchestration."""

from __future__ import annotations

import difflib
import hashlib
import threading
import time
from dataclasses import dataclass, field

from .cache import TranslationCache
from .capture import ScreenCapture
from .groq_client import AuthError, GroqClient, RateLimited
from .ocr_engine import OcrEngine, TextLine, normalize_text


JITTER_RATIO = 0.9
"""OCR noise on the same visual slot (punctuation, one glyph) keeps its translation."""
SUPERSEDE_COVER = 0.35
"""A new box covering at least this share of an old box replaces that stale line."""
DEFAULT_HIDE_AFTER = 1.0
"""Seconds a translated box may outlive its source line (bridges one dropped OCR frame)."""


def _overlap(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> tuple[int, int]:
    return max(0, min(a[2], b[2]) - max(a[0], b[0])), max(0, min(a[3], b[3]) - max(a[1], b[1]))


def _cover(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> float:
    """Intersection area divided by the smaller box's area."""
    w, h = _overlap(a, b)
    if w <= 0 or h <= 0:
        return 0.0
    area_a = max(1, (a[2] - a[0]) * (a[3] - a[1]))
    area_b = max(1, (b[2] - b[0]) * (b[3] - b[1]))
    return (w * h) / float(min(area_a, area_b))


@dataclass
class LineState:
    key: str
    text: str
    box: tuple[int, int, int, int]
    score: float
    first_seen: float
    last_seen: float
    hits: int = 1
    translation: str | None = None
    inflight: bool = False
    attempts: int = 0
    next_try: float = 0.0
    version: int = 0


class AppState:
    """Shared state between the capture/translate workers and the overlay loop."""

    def __init__(self, ttl: float = 45.0, hide_after: float = DEFAULT_HIDE_AFTER) -> None:
        self.lock = threading.RLock()
        self.lines: dict[str, LineState] = {}
        self.ttl = float(ttl)
        self.hide_after = float(hide_after)
        self.frame_keys: set[str] = set()
        self.paused = False
        self.overlay_visible = True
        self.stop = threading.Event()
        self.dirty = threading.Event()
        self.region_request = threading.Event()
        self.ocr_fps = 0.0
        self.ocr_ms = 0
        self.request_count = 0
        self.last_error = ""
        self.started_at = time.time()

    def visible_window(self) -> float:
        """How long a line that vanished from the frame stays on the overlay."""
        return max(0.0, min(self.ttl, self.hide_after))

    # ------------------------------------------------------------------ capture
    def apply_ocr(self, lines: list[TextLine], offset_x: int, offset_y: int) -> None:
        now = time.time()
        matched: set[str] = set()
        frame_keys: set[str] = set()
        with self.lock:
            for line in lines:
                text = normalize_text(line.text)
                if not text:
                    continue
                box = (line.x1 + offset_x, line.y1 + offset_y, line.x2 + offset_x, line.y2 + offset_y)
                existing = self.lines.get(text)
                if existing is not None:
                    if existing.key in matched:
                        # Same text found twice in one frame; keys are the text, so
                        # keep the first occurrence instead of creating a second state.
                        continue
                    existing.box = box
                    existing.score = line.score
                    existing.last_seen = now
                    existing.hits += 1
                    matched.add(existing.key)
                    frame_keys.add(existing.key)
                    continue

                # Not an exact match: look for a state occupying the same visual slot
                # (same baseline band and horizontal span). This keeps one box per slot
                # while OCR text changes (typing, wrapping) instead of piling old boxes.
                existing = self._slot_match(text, box, matched)
                if existing is not None:
                    old_key = existing.key
                    if old_key != text:
                        self.lines.pop(old_key, None)
                        existing.key = text
                        existing.text = text
                        self.lines[text] = existing
                    matched.add(text)
                    existing.box = box
                    existing.score = line.score
                    existing.last_seen = now
                    frame_keys.add(text)
                    ratio = difflib.SequenceMatcher(None, text, old_key).ratio()
                    if ratio >= JITTER_RATIO:
                        existing.hits += 1
                        continue
                    # Different text in the same slot: drop the old translation and
                    # require the new text to stabilise before it is requested.
                    existing.first_seen = now
                    existing.hits = 1
                    existing.translation = None
                    existing.attempts = 0
                    existing.next_try = 0.0
                    existing.version += 1
                    continue

                state = LineState(
                    key=text,
                    text=text,
                    box=box,
                    score=line.score,
                    first_seen=now,
                    last_seen=now,
                )
                self.lines[text] = state
                matched.add(text)
                frame_keys.add(text)

            # A merged/split line can leave neighbouring fragments behind in the same
            # area; remove any unmatched state still covered by a refreshed line.
            if frame_keys:
                frame_boxes = [self.lines[k].box for k in frame_keys if k in self.lines]
                doomed = [
                    key
                    for key, state in self.lines.items()
                    if key not in matched and any(_cover(box, state.box) >= SUPERSEDE_COVER for box in frame_boxes)
                ]
                for key in doomed:
                    self.lines.pop(key, None)

            self._prune(now)
            self.frame_keys = frame_keys
        self.dirty.set()

    def _slot_match(self, text: str, box: tuple[int, int, int, int], matched: set[str]) -> LineState | None:
        """Find the previous line occupying the same visual slot as ``box``."""
        bw = max(1, box[2] - box[0])
        bh = max(1, box[3] - box[1])
        best: LineState | None = None
        best_score = 0.0
        for state in self.lines.values():
            if state.key in matched:
                continue
            ow, oh = _overlap(box, state.box)
            if ow <= 0 or oh <= 0:
                continue
            sw = max(1, state.box[2] - state.box[0])
            sh = max(1, state.box[3] - state.box[1])
            if oh < 0.45 * min(bh, sh):
                continue
            if ow < 0.35 * min(bw, sw):
                continue
            cover = (ow * oh) / float(min(bw * bh, sw * sh))
            ratio = difflib.SequenceMatcher(None, text, state.text).ratio()
            score = cover + 0.25 * ratio
            if score > best_score:
                best_score, best = score, state
        return best

    def _prune(self, now: float) -> None:
        keep = max(self.ttl, self.hide_after)
        stale = [
            key for key, state in self.lines.items()
            if not state.inflight and now - state.last_seen > keep
        ]
        for key in stale:
            self.lines.pop(key, None)

    def touch_all(self) -> None:
        """Static frame: the last OCR snapshot is still on screen.

        Counts as another confirming observation so text that stops changing still
        reaches stability_hits and gets translated without re-running OCR.
        """
        now = time.time()
        with self.lock:
            for key in self.frame_keys:
                state = self.lines.get(key)
                if state is not None:
                    state.last_seen = now
                    state.hits += 1

    # ------------------------------------------------------------------ overlay
    def translation_items(self) -> list[dict]:
        """Current translated lines, top-to-bottom, regardless of pause state."""
        now = time.time()
        window = self.visible_window()
        with self.lock:
            items = []
            for state in self.lines.values():
                if state.translation and now - state.last_seen <= window:
                    items.append({"text": state.translation, "box": state.box, "source": state.text})
            items.sort(key=lambda it: (it["box"][1], it["box"][0]))
            return items

    def render_items(self) -> list[dict]:
        with self.lock:
            if self.paused:
                return []
        return self.translation_items()

    def pending_count(self) -> int:
        now = time.time()
        window = self.visible_window()
        with self.lock:
            return sum(
                1 for s in self.lines.values()
                if s.translation is None and not s.inflight and now - s.last_seen <= window
            )


class Engine:
    """Two daemon threads: capture+OCR, and translation."""

    def __init__(
        self,
        cfg,
        state: AppState,
        capture: ScreenCapture,
        ocr: OcrEngine,
        cache: TranslationCache,
        client: GroqClient | None,
        log=print,
    ) -> None:
        self.cfg = cfg
        self.state = state
        self.capture = capture
        self.ocr = ocr
        self.cache = cache
        self.client = client
        self.log = log
        self._threads: list[threading.Thread] = []
        self.frames = 0

    # ------------------------------------------------------------------- public
    def start(self) -> None:
        for target in (self._capture_loop, self._translate_loop):
            thread = threading.Thread(target=target, name=target.__name__.strip("_"), daemon=True)
            thread.start()
            self._threads.append(thread)

    def stop(self) -> None:
        self.state.stop.set()
        for thread in self._threads:
            thread.join(timeout=2.0)

    def status_line(self) -> str:
        state = self.state
        cache_total = self.cache.hits + self.cache.misses
        hit_rate = (self.cache.hits / cache_total * 100) if cache_total else 0.0
        tokens = 0
        if self.client is not None:
            tokens = self.client.prompt_tokens + self.client.completion_tokens
        return (
            f"[stat] ocr {state.ocr_fps:4.1f}/s {state.ocr_ms:4d}ms | "
            f"lines {len(state.lines):2d} pending {state.pending_count():2d} | "
            f"cache {self.cache.hits}/{cache_total} ({hit_rate:.0f}%) | "
            f"groq {state.request_count} req {tokens} tok"
            + (f" | ERR {state.last_error}" if state.last_error else "")
        )

    # ------------------------------------------------------------------ workers
    def _capture_loop(self) -> None:
        interval = 1.0 / max(0.2, float(self.cfg.get("capture.fps", 2.5)))
        last_sig: str | None = None
        frame_times: list[float] = []
        last_stat = time.time()
        while not self.state.stop.is_set():
            if self.state.paused:
                time.sleep(0.2)
                continue
            cycle_start = time.time()
            try:
                frame = self.capture.grab()
            except Exception as exc:
                self.state.last_error = f"capture: {exc}"
                time.sleep(0.6)
                continue
            sig = hashlib.blake2b(frame.tobytes(), digest_size=8).hexdigest()
            if sig == last_sig:
                self.state.touch_all()
            else:
                last_sig = sig
                try:
                    result = self.ocr.read(frame)
                except Exception as exc:
                    self.state.last_error = f"ocr: {exc}"
                    result = None
                if result is not None:
                    bounds = self.capture.bounds()
                    self.state.apply_ocr(result.lines, bounds["left"], bounds["top"])
                    self.state.ocr_ms = result.elapsed_ms
                    self.frames += 1
                    frame_times.append(time.time())
            frame_times = [t for t in frame_times if time.time() - t < 3.0]
            self.state.ocr_fps = len(frame_times) / 3.0
            if time.time() - last_stat > 5.0:
                last_stat = time.time()
                self.log(self.status_line())
            elapsed = time.time() - cycle_start
            sleep_left = interval - elapsed
            if sleep_left > 0:
                time.sleep(sleep_left)

    def _translate_loop(self) -> None:
        state = self.state
        target = str(self.cfg.get("language.target", "Indonesian"))
        source = str(self.cfg.get("language.source", "auto"))
        glossary = self.cfg.get("language.glossary") or {}
        style = str(self.cfg.get("language.style", "") or "")
        stability = max(1, int(self.cfg.get("translate.stability_hits", 2)))
        batch_size = max(1, int(self.cfg.get("translate.batch_size", 8)))
        settle_s = max(0.0, float(self.cfg.get("translate.settle_s", 0.45)))
        retry_after_fail = float(self.cfg.get("translate.retry_after_fail", 20.0))
        max_queue = int(self.cfg.get("translate.max_queue", 64))
        batch_ready_at: float | None = None

        while not state.stop.is_set():
            if state.paused or self.client is None:
                batch_ready_at = None
                time.sleep(0.25)
                continue
            now = time.time()
            window = state.visible_window()
            with state.lock:
                visible = [line for line in state.lines.values() if now - line.last_seen <= window]
                candidates = [
                    line for line in visible
                    if line.translation is None
                    and not line.inflight
                    and line.hits >= stability
                    and now >= line.next_try
                ]
                warming = [
                    line for line in visible
                    if line.translation is None
                    and not line.inflight
                    and line.hits < stability
                    and now >= line.next_try
                ]
            if not candidates:
                batch_ready_at = None
                time.sleep(0.12)
                continue
            # Lines of one OCR frame finish stabilising one frame apart at most; give
            # them a short settle window so the whole snapshot goes out as ONE request.
            if warming and settle_s > 0:
                if batch_ready_at is None:
                    batch_ready_at = now
                if now - batch_ready_at < settle_s:
                    time.sleep(0.08)
                    continue
            batch_ready_at = None

            candidates.sort(key=lambda line: (line.first_seen, line.box[1], line.box[0]))
            pending: list[tuple[LineState, str, int]] = []
            with state.lock:
                for line in candidates:
                    if len(pending) >= batch_size or len(pending) >= max_queue:
                        break
                    if line.translation is not None or line.inflight or line.hits < stability:
                        continue
                    cached = self.cache.get(line.text, target, style)
                    if cached:
                        line.translation = cached
                        continue
                    pending.append((line, line.text, line.version))
                for line, _text, _version in pending:
                    line.inflight = True
            if not pending:
                state.dirty.set()
                continue

            started = time.time()
            sent_texts = [text for _line, text, _version in pending]
            try:
                results = self.client.translate_batch(sent_texts, target, source, glossary, style=style)
            except RateLimited as exc:
                with state.lock:
                    for line, _text, version in pending:
                        if state.lines.get(line.key) is line:
                            line.inflight = False
                            if line.version == version:
                                line.next_try = time.time() + exc.retry_after
                state.last_error = f"429 retry in {exc.retry_after:.1f}s"
                continue
            except AuthError as exc:
                with state.lock:
                    for line, _text, version in pending:
                        if state.lines.get(line.key) is line:
                            line.inflight = False
                            if line.version == version:
                                line.next_try = time.time() + 120.0
                state.last_error = str(exc)
                self.log(f"[groq] auth error: {exc}")
                continue
            except Exception as exc:
                with state.lock:
                    for line, _text, version in pending:
                        if state.lines.get(line.key) is line:
                            line.inflight = False
                            if line.version == version:
                                line.attempts += 1
                                line.next_try = time.time() + retry_after_fail * min(line.attempts, 4)
                state.last_error = f"translate: {exc}"
                self.log(f"[groq] translate failed: {exc}")
                continue

            state.request_count += 1
            latency = int((time.time() - started) * 1000)
            applied = 0
            with state.lock:
                for (line, sent_text, version), translation in zip(pending, results):
                    if line.version != version:
                        # The slot was edited (typed over) while the request was in
                        # flight: never paint this reply onto the new text.
                        if state.lines.get(line.key) is line:
                            line.inflight = False
                        if translation:
                            self.cache.put(sent_text, target, translation, self.client.model, style=style)
                        continue
                    if state.lines.get(line.key) is not line:
                        if translation:
                            self.cache.put(sent_text, target, translation, self.client.model, style=style)
                        continue
                    line.inflight = False
                    if translation:
                        line.translation = translation
                        self.cache.put(sent_text, target, translation, self.client.model, style=style)
                        applied += 1
                    else:
                        line.attempts += 1
                        line.next_try = time.time() + retry_after_fail
            state.dirty.set()
            self.log(
                f"[groq] {len(pending)} line(s) -> {applied} ok in {latency}ms "
                f"(tok {self.client.prompt_tokens}/{self.client.completion_tokens})"
            )
