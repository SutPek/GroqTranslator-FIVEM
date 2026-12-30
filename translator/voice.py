"""Voice caption mode: system audio -> VAD -> Whisper -> Groq -> overlay.

The game's voice chat is mixed into the same output FiveM sends to Windows, so
capturing the default speaker in loopback mode picks up other players without a
virtual cable. Audio is cut into utterances by an energy VAD, transcribed by
faster-whisper, translated with the same Groq client the OCR mode uses, and drawn
as subtitle-style captions in a separate click-through window. Nothing is
injected into the game and no input is sent, so the anti-cheat surface stays the
same as any external overlay.
"""

from __future__ import annotations

import math
import queue
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterator

import numpy as np

from .cache import TranslationCache
from .groq_client import AuthError, GroqClient, RateLimited
from .stt import SAMPLE_RATE, WhisperTranscriber, load_wav_16k

__all__ = [
    "LoopbackAudio",
    "WavFileAudio",
    "Segmenter",
    "VoiceState",
    "VoiceEngine",
    "resolve_caption_box",
    "caption_box_from_region",
]


# ------------------------------------------------------------------- audio in


class LoopbackAudio:
    """WASAPI loopback of a speaker: hears exactly what the game outputs."""

    def __init__(
        self,
        device: str = "",
        samplerate: int = SAMPLE_RATE,
        chunk_ms: int = 100,
        log: Callable[[str], None] | None = None,
    ) -> None:
        self.device = str(device or "").strip()
        self.samplerate = int(samplerate or SAMPLE_RATE)
        self.chunk_frames = max(1, int(self.samplerate * max(20, int(chunk_ms)) / 1000))
        self._log = log or (lambda _m: None)
        self._resolved = None
        self._last_error = ""

    @property
    def name(self) -> str:
        return getattr(self._resolved, "name", self.device or "default speaker")

    def resolve(self):
        import soundcard as sc

        if self.device:
            needle = self.device.lower()
            for mic in sc.all_microphones(include_loopback=True):
                if mic.isloopback and needle in str(mic.name).lower():
                    self._resolved = mic
                    return mic
            names = ", ".join(
                str(m.name) for m in sc.all_microphones(include_loopback=True) if m.isloopback
            ) or "(none)"
            raise RuntimeError(f"no loopback device matches {self.device!r}; available: {names}")
        speaker = sc.default_speaker()
        mic = sc.get_microphone(str(speaker.name), include_loopback=True)
        self._resolved = mic
        return mic

    def frames(self, stop: threading.Event) -> Iterator[np.ndarray]:
        warned = ""
        while not stop.is_set():
            try:
                mic = self.resolve()
                with mic.recorder(samplerate=self.samplerate, channels=1) as recorder:
                    if mic.name != warned:
                        self._log(f"[voice] loopback device: {mic.name} @ {self.samplerate} Hz")
                        warned = str(mic.name)
                    while not stop.is_set():
                        block = recorder.record(numframes=self.chunk_frames)
                        data = np.asarray(block, dtype=np.float32)
                        if data.ndim == 2:
                            data = data.mean(axis=1)
                        yield data.reshape(-1)
                return
            except Exception as exc:
                message = f"{type(exc).__name__}: {exc}"
                if message != self._last_error:
                    self._last_error = message
                    self._log(f"[voice] audio capture failed: {message}; retrying")
                stop.wait(1.0)


class WavFileAudio:
    """WAV file as an audio source, for `--voice-wav` and offline tests."""

    def __init__(
        self,
        path: Path | str,
        samplerate: int = SAMPLE_RATE,
        chunk_ms: int = 100,
        realtime: bool = True,
        log: Callable[[str], None] | None = None,
    ) -> None:
        self.path = Path(path)
        self.samplerate = int(samplerate or SAMPLE_RATE)
        self.chunk_frames = max(1, int(self.samplerate * max(20, int(chunk_ms)) / 1000))
        self.realtime = bool(realtime)
        self._log = log or (lambda _m: None)
        self.samples = load_wav_16k(self.path)
        self.duration = len(self.samples) / float(self.samplerate)

    @property
    def name(self) -> str:
        return f"wav:{self.path.name}"

    def frames(self, stop: threading.Event) -> Iterator[np.ndarray]:
        for start in range(0, len(self.samples), self.chunk_frames):
            if stop.is_set():
                return
            chunk_started = time.perf_counter()
            yield self.samples[start : start + self.chunk_frames]
            if self.realtime:
                remaining = self.chunk_frames / float(self.samplerate) - (time.perf_counter() - chunk_started)
                if remaining > 0:
                    stop.wait(remaining)


# ----------------------------------------------------------------------- VAD


class Segmenter:
    """Energy VAD with an adaptive noise floor.

    Frames are 30 ms. Speech starts after ``start_ms`` of loud frames, ends after
    ``silence_ms`` of quiet frames, and is hard-cut at ``max_segment_s`` so a loud
    engine or radio cannot hold one buffer open forever. Pre-roll keeps the first
    syllable that arrives before the energy threshold is reached.
    """

    def __init__(
        self,
        samplerate: int = SAMPLE_RATE,
        frame_ms: int = 30,
        start_ms: int = 90,
        silence_ms: int = 650,
        min_speech_ms: int = 350,
        max_segment_s: float = 12.0,
        margin_db: float = 10.0,
        floor_db: float = -55.0,
        pre_roll_ms: int = 240,
        trail_ms: int = 180,
    ) -> None:
        self.samplerate = int(samplerate)
        self.frame_ms = max(10, int(frame_ms))
        self.frame_len = max(1, int(self.samplerate * self.frame_ms / 1000))
        self.start_frames = max(1, int(start_ms / self.frame_ms))
        self.end_frames = max(1, int(silence_ms / self.frame_ms))
        self.min_frames = max(1, int(min_speech_ms / self.frame_ms))
        self.max_frames = max(self.min_frames, int(max_segment_s * 1000 / self.frame_ms))
        self.trail_frames = max(0, int(trail_ms / self.frame_ms))
        self.margin_db = float(margin_db)
        self.floor_db = float(floor_db)
        self._pre: deque[np.ndarray] = deque(maxlen=max(1, int(pre_roll_ms / self.frame_ms)))
        self._buf = np.zeros(0, dtype=np.float32)
        self._seg: list[np.ndarray] = []
        self._in_speech = False
        self._silence = 0
        self._hits = 0
        self._voiced = 0
        self._noise_db = -62.0
        self._voiced_frames = 0
        self.segments = 0

    def reset(self) -> None:
        self._buf = np.zeros(0, dtype=np.float32)
        self._pre.clear()
        self._seg = []
        self._in_speech = False
        self._silence = self._hits = self._voiced = 0

    def push(self, samples: np.ndarray) -> list[np.ndarray]:
        out: list[np.ndarray] = []
        data = np.asarray(samples, dtype=np.float32).reshape(-1)
        if data.size == 0:
            return out
        self._buf = np.concatenate([self._buf, data])
        while self._buf.size >= self.frame_len:
            frame = self._buf[: self.frame_len]
            self._buf = self._buf[self.frame_len :]
            finished = self._process(frame)
            if finished is not None:
                out.append(finished)
        return out

    def flush(self) -> list[np.ndarray]:
        out: list[np.ndarray] = []
        if self._in_speech and self._voiced >= self.min_frames:
            finished = self._finish(trim=0)
            if finished is not None:
                out.append(finished)
        self.reset()
        return out

    def _process(self, frame: np.ndarray) -> np.ndarray | None:
        rms = float(np.sqrt(np.mean(frame.astype(np.float64) ** 2)) + 1e-9)
        db = 20.0 * math.log10(rms)
        if not self._in_speech:
            if db < self._noise_db:
                self._noise_db = 0.72 * self._noise_db + 0.28 * db
            else:
                self._noise_db = 0.995 * self._noise_db + 0.005 * db
            self._noise_db = min(-25.0, max(-70.0, self._noise_db))
        threshold = max(self._noise_db + self.margin_db, self.floor_db)
        loud = db > threshold

        if not self._in_speech:
            self._pre.append(frame)
            self._hits = self._hits + 1 if loud else 0
            if self._hits >= self.start_frames:
                self._in_speech = True
                self._seg = list(self._pre)
                self._pre.clear()
                self._silence = 0
                self._voiced = self._hits
                self._voiced_frames = self._hits
            return None

        self._seg.append(frame)
        if loud:
            self._silence = 0
            self._voiced += 1
        else:
            self._silence += 1
        if len(self._seg) >= self.max_frames:
            return self._finish(trim=0)
        if self._silence >= self.end_frames:
            trim = max(0, self._silence - self.trail_frames)
            return self._finish(trim=trim)
        return None

    def _finish(self, trim: int) -> np.ndarray | None:
        frames = self._seg[:-trim] if trim > 0 else self._seg
        voiced = self._voiced
        self._seg = []
        self._in_speech = False
        self._silence = self._hits = self._voiced = 0
        if voiced < self.min_frames or not frames:
            return None
        audio = np.concatenate(frames).astype(np.float32)
        self.segments += 1
        self._voiced_frames += len(audio) // self.frame_len
        return audio


# ------------------------------------------------------------------ captions


@dataclass
class Caption:
    ident: int
    source: str
    translation: str | None
    created: float
    updated: float
    lang: str = ""
    duration: float = 0.0
    stt_ms: int = 0
    inflight: bool = False
    attempts: int = 0
    next_try: float = 0.0

    @property
    def display(self) -> str:
        return self.translation or self.source


class VoiceState:
    """Thread-safe caption list shared by the audio, STT, translate and render loops."""

    def __init__(
        self,
        ttl: float = 12.0,
        max_captions: int = 4,
        box: tuple[int, int, int, int] = (0, 0, 640, 0),
        gap: int = 6,
    ) -> None:
        self.lock = threading.RLock()
        self.captions: list[Caption] = []
        self.ttl = float(ttl)
        self.max_captions = max(1, int(max_captions))
        self.box = tuple(int(v) for v in box[:4])
        self.gap = int(gap)
        self.stop = threading.Event()
        self.dirty = threading.Event()
        self.paused = False
        self.overlay_visible = True
        self.audio_seconds = 0.0
        self.segments = 0
        self.no_speech = 0
        self.last_stt_ms = 0
        self.request_count = 0
        self.last_error = ""
        self._next_id = 1

    def add_caption(self, source: str, *, lang: str = "", duration: float = 0.0, stt_ms: int = 0) -> Caption:
        now = time.time()
        with self.lock:
            caption = Caption(
                ident=self._next_id,
                source=source,
                translation=None,
                created=now,
                updated=now,
                lang=lang,
                duration=duration,
                stt_ms=stt_ms,
            )
            self._next_id += 1
            self.captions.append(caption)
            self._prune(now)
            self.dirty.set()
            return caption

    def set_translation(self, ident: int, translation: str) -> bool:
        with self.lock:
            for caption in self.captions:
                if caption.ident == ident:
                    caption.translation = translation
                    caption.updated = time.time()
                    self.dirty.set()
                    return True
        return False

    def _prune(self, now: float) -> None:
        self.captions = [c for c in self.captions if now - c.updated <= max(2.0, self.ttl)]
        if len(self.captions) > self.max_captions:
            self.captions = self.captions[-self.max_captions :]

    def pending(self, limit: int, now: float | None = None) -> list[Caption]:
        now = time.time() if now is None else now
        with self.lock:
            items = [
                c
                for c in self.captions
                if c.translation is None
                and not c.inflight
                and now >= c.next_try
                and now - c.created <= max(30.0, self.ttl * 2)
            ]
        return items[: max(1, int(limit))]

    def render_items(self) -> list[dict]:
        now = time.time()
        with self.lock:
            self._prune(now)
            if self.paused or not self.overlay_visible:
                return []
            visible = [c for c in self.captions if now - c.updated <= self.ttl]
        x1, y1, x2, _y2 = self.box
        return [
            {
                "text": c.display,
                "source": c.source,
                "box": (x1, y1, x2, y1),
                "anchor": "topleft",
                "stack": True,
                "gap": self.gap,
            }
            for c in visible
        ]

    def translated_count(self) -> int:
        with self.lock:
            return sum(1 for c in self.captions if c.translation)

    def translation_items(self) -> list[dict]:
        """Current translated captions, top-to-bottom, regardless of pause state."""
        now = time.time()
        with self.lock:
            self._prune(now)
            visible = [
                c
                for c in self.captions
                if c.translation and now - c.updated <= self.ttl
            ]
        x1, y1, x2, _y2 = self.box
        return [
            {"text": c.display, "source": c.source, "box": (x1, y1, x2, y1)}
            for c in visible
        ]


# --------------------------------------------------------------------- engine


class VoiceEngine:
    """Audio capture + VAD + STT + translation workers."""

    def __init__(
        self,
        cfg,
        state: VoiceState,
        audio,
        transcriber: WhisperTranscriber,
        cache: TranslationCache,
        client: GroqClient | None,
        log: Callable[[str], None] = print,
    ) -> None:
        self.cfg = cfg
        self.state = state
        self.audio = audio
        self.transcriber = transcriber
        self.cache = cache
        self.client = client
        self.log = log
        self.samplerate = int(cfg.get("voice.samplerate", SAMPLE_RATE) or SAMPLE_RATE)
        self._audio_q: queue.Queue[np.ndarray] = queue.Queue(
            maxsize=max(1, int(cfg.get("voice.max_stt_queue", 2)))
        )
        self._threads: list[threading.Thread] = []
        self.dropped = 0

    def start(self) -> None:
        for target in (self._audio_loop, self._stt_loop, self._translate_loop):
            thread = threading.Thread(target=target, name=target.__name__.strip("_"), daemon=True)
            thread.start()
            self._threads.append(thread)

    def stop(self) -> None:
        self.state.stop.set()
        for thread in self._threads:
            thread.join(timeout=4.0)

    def status_line(self) -> str:
        state = self.state
        cache_total = self.cache.hits + self.cache.misses
        hit_rate = (self.cache.hits / cache_total * 100) if cache_total else 0.0
        with state.lock:
            captions = len(state.captions)
            translated = state.translated_count()
        tokens = 0
        if self.client is not None:
            tokens = self.client.prompt_tokens + self.client.completion_tokens
        error = f" | ERR {state.last_error}" if state.last_error else ""
        return (
            f"[stat] audio {state.audio_seconds:6.1f}s | segments {state.segments:2d} | "
            f"stt {state.last_stt_ms:4d}ms | captions {captions}/{translated} | "
            f"queue {self._audio_q.qsize()} | cache {self.cache.hits}/{cache_total} ({hit_rate:.0f}%) | "
            f"groq {state.request_count} req {tokens} tok | dropped {self.dropped}{error}"
        )

    # ------------------------------------------------------------------ workers
    def _audio_loop(self) -> None:
        segmenter = Segmenter(
            samplerate=self.samplerate,
            frame_ms=int(self.cfg.get("voice.frame_ms", 30)),
            start_ms=int(self.cfg.get("voice.start_ms", 90)),
            silence_ms=int(self.cfg.get("voice.silence_ms", 650)),
            min_speech_ms=int(self.cfg.get("voice.min_speech_ms", 350)),
            max_segment_s=float(self.cfg.get("voice.max_segment_s", 12.0)),
            margin_db=float(self.cfg.get("voice.margin_db", 10.0)),
            floor_db=float(self.cfg.get("voice.floor_db", -55.0)),
        )
        try:
            for chunk in self.audio.frames(self.state.stop):
                if self.state.stop.is_set():
                    break
                if self.state.paused:
                    continue
                self.state.audio_seconds += len(chunk) / float(self.samplerate)
                for segment in segmenter.push(chunk):
                    self.state.segments += 1
                    self._enqueue(segment)
            for segment in segmenter.flush():
                self.state.segments += 1
                self._enqueue(segment)
        except Exception as exc:
            self.state.last_error = f"audio: {exc}"
            self.log(f"[voice] audio loop stopped: {type(exc).__name__}: {exc}")

    def _enqueue(self, audio: np.ndarray) -> None:
        try:
            self._audio_q.put_nowait(audio)
            return
        except queue.Full:
            pass
        try:
            self._audio_q.get_nowait()
            self.dropped += 1
        except queue.Empty:
            pass
        try:
            self._audio_q.put_nowait(audio)
        except queue.Full:
            self.dropped += 1

    def _stt_loop(self) -> None:
        min_chars = max(1, int(self.cfg.get("voice.min_chars", 2)))
        while not self.state.stop.is_set():
            if self.state.paused:
                while True:
                    try:
                        self._audio_q.get_nowait()
                    except queue.Empty:
                        break
                time.sleep(0.1)
                continue
            try:
                audio = self._audio_q.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                result = self.transcriber.transcribe(audio)
            except Exception as exc:
                self.state.last_error = f"stt: {exc}"
                self.log(f"[voice] stt failed: {type(exc).__name__}: {exc}")
                self.state.stop.wait(0.5)
                continue
            self.state.last_stt_ms = result.elapsed_ms
            text = (result.text or "").strip()
            if len(text) < min_chars or not any(ch.isalnum() for ch in text):
                self.state.no_speech += 1
                continue
            self.state.add_caption(
                text,
                lang=result.language,
                duration=result.duration,
                stt_ms=result.elapsed_ms,
            )
            self.log(
                f"[stt] {result.duration:4.1f}s -> {result.elapsed_ms:4d}ms | {text}"
            )

    def _translate_loop(self) -> None:
        if self.client is None:
            return
        state = self.state
        target = str(self.cfg.get("language.target", "Indonesian"))
        source = str(self.cfg.get("language.source", "auto"))
        glossary = self.cfg.get("language.glossary") or {}
        style = str(self.cfg.get("language.style", "") or "")
        batch_size = max(1, int(self.cfg.get("voice.batch_size", 3)))
        retry_after_fail = float(self.cfg.get("voice.retry_after_fail", 15.0))
        while not state.stop.is_set():
            if state.paused:
                time.sleep(0.15)
                continue
            pending = state.pending(batch_size)
            if not pending:
                time.sleep(0.12)
                continue
            todo: list[Caption] = []
            for caption in pending:
                cached = self.cache.get(caption.source, target, style)
                if cached:
                    state.set_translation(caption.ident, cached)
                else:
                    with state.lock:
                        caption.inflight = True
                    todo.append(caption)
            if not todo:
                continue
            started = time.time()
            try:
                results = self.client.translate_batch(
                    [c.source for c in todo], target, source, glossary, context="voice", style=style
                )
            except RateLimited as exc:
                for caption in todo:
                    with state.lock:
                        caption.inflight = False
                        caption.next_try = time.time() + exc.retry_after
                state.last_error = f"429 retry in {exc.retry_after:.1f}s"
                continue
            except AuthError as exc:
                for caption in todo:
                    with state.lock:
                        caption.inflight = False
                        caption.next_try = time.time() + 300.0
                state.last_error = str(exc)
                self.log(f"[groq] auth error: {exc}")
                continue
            except Exception as exc:
                for caption in todo:
                    with state.lock:
                        caption.inflight = False
                        caption.attempts += 1
                        caption.next_try = time.time() + retry_after_fail * min(caption.attempts, 3)
                state.last_error = f"translate: {exc}"
                self.log(f"[groq] translate failed: {type(exc).__name__}: {exc}")
                continue
            state.request_count += 1
            state.dirty.set()
            latency = int((time.time() - started) * 1000)
            ok = 0
            for caption, translation in zip(todo, results):
                with state.lock:
                    caption.inflight = False
                if translation:
                    state.set_translation(caption.ident, translation)
                    self.cache.put(caption.source, target, translation, self.client.model, style=style)
                    ok += 1
                else:
                    with state.lock:
                        caption.attempts += 1
                        caption.next_try = time.time() + retry_after_fail
            self.log(
                f"[groq] {len(todo)} voice line(s) -> {ok} ok in {latency}ms "
                f"(tok {self.client.prompt_tokens}/{self.client.completion_tokens})"
            )


# ---------------------------------------------------------------------- layout


def resolve_caption_box(cfg, width: int | None = None) -> tuple[int, int, int, int]:
    """Caption area in physical pixels; defaults to bottom-centre on the primary screen."""
    from .overlay import user32

    screen_w = int(user32.GetSystemMetrics(0)) or 1920
    screen_h = int(user32.GetSystemMetrics(1)) or 1080
    raw = cfg.get("voice.caption_box")
    if isinstance(raw, dict):
        try:
            left = int(raw["left"])
            top = int(raw["top"])
            box_width = int(raw["width"])
            if box_width >= 160:
                box_width = min(box_width, screen_w)
                left = max(0, min(left, screen_w - box_width))
                top = max(0, min(top, screen_h - 60))
                return (left, top, left + box_width, top)
        except (KeyError, TypeError, ValueError):
            pass
    box_width = int(width) if width else max(420, min(760, int(screen_w * 0.34)))
    box_width = min(box_width, screen_w)
    left = (screen_w - box_width) // 2
    top = int(screen_h * 0.70)
    return (left, top, left + box_width, top)


def caption_box_from_region(
    cfg,
    region: dict | None,
    screen_w: int | None = None,
    screen_h: int | None = None,
) -> tuple[int, int, int, int] | None:
    """Store a dragged screen rectangle as ``voice.caption_box`` and return the box.

    Only the rectangle's left/top/width matter: captions are one line each and
    stack downwards from the top edge of the marked area. ``None`` means the
    drag was too narrow to be a usable caption area.
    """
    if not isinstance(region, dict):
        return None
    try:
        left = int(region["left"])
        top = int(region["top"])
        width = int(region["width"])
    except (KeyError, TypeError, ValueError):
        return None
    if width < 160:
        return None
    if screen_w is None or screen_h is None:
        from .overlay import user32

        screen_w = int(user32.GetSystemMetrics(0)) or 1920
        screen_h = int(user32.GetSystemMetrics(1)) or 1080
    screen_w = int(screen_w)
    screen_h = int(screen_h)
    width = min(width, screen_w)
    left = max(0, min(left, screen_w - width))
    top = max(0, min(top, screen_h - 60))
    cfg.set("voice.caption_box", {"left": left, "top": top, "width": width})
    return (left, top, left + width, top)
