"""Speech-to-text for the voice caption mode.

faster-whisper (CTranslate2, int8) runs fully on the CPU, so voice captions need
no second API key and no network. Whisper is fed 16 kHz mono float32 audio and
returns one string per utterance; music tags and known silence-hallucinations are
dropped here, before translation.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np

SAMPLE_RATE = 16000

_SOUND_TAG = re.compile(
    r"[\[\(\*]\s*(music|applause|laughter|laughs|laughing|sighs|noise|silence|inaudible|"
    r"foreign speech|speaking foreign language|crosstalk|cheering|clapping)\s*[\]\)\*]",
    re.IGNORECASE,
)
_ARTIFACTS = re.compile(
    r"^(thank you( very much)?|thanks( you)?( for watching)?|"
    r"(please )?(like and )?subscribe( to my channel)?|"
    r"subtitles?( by| provided by)[^.]*|amara\.org|www\.\S+|"
    r"transcribed by[^.]*|captioned by[^.]*)[.!]?$",
    re.IGNORECASE,
)
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")


def clean_transcript(text: str) -> str:
    """Strip sound tags and repeated/hallucinated sentences; '' if nothing useful."""
    t = _SOUND_TAG.sub(" ", text).replace("♪", " ").replace("♫", " ")
    t = re.sub(r"\s+", " ", t).strip()
    if not t:
        return ""
    parts = _SENTENCE_SPLIT.split(t)
    deduped: list[str] = []
    for part in parts:
        part = part.strip()
        if deduped and part.lower() == deduped[-1].lower():
            continue
        if part:
            deduped.append(part)
    t = " ".join(deduped).strip()
    if not t or not any(ch.isalpha() for ch in t):
        return ""
    if _ARTIFACTS.match(t):
        return ""
    return t


def load_wav_16k(path: Path | str) -> np.ndarray:
    """Read a PCM WAV and return mono float32 at 16 kHz (no PyAV dependency)."""
    import wave

    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"audio file not found: {p}")
    with wave.open(str(p), "rb") as handle:
        channels = handle.getnchannels()
        width = handle.getsampwidth()
        rate = handle.getframerate()
        raw = handle.readframes(handle.getnframes())
    if width == 1:
        data = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    elif width == 2:
        data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    elif width == 3:
        triplets = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3).astype(np.int32)
        values = triplets[:, 0] | (triplets[:, 1] << 8) | (triplets[:, 2] << 16)
        values = np.where(values & 0x800000, values - 0x1000000, values)
        data = values.astype(np.float32) / 8388608.0
    elif width == 4:
        data = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
    else:
        raise ValueError(f"unsupported WAV sample width: {width * 8} bits")
    if channels > 1:
        data = data.reshape(-1, channels).mean(axis=1)
    if rate != SAMPLE_RATE:
        duration = len(data) / float(rate)
        target = max(1, int(round(duration * SAMPLE_RATE)))
        src = np.linspace(0.0, 1.0, num=len(data), endpoint=False)
        dst = np.linspace(0.0, 1.0, num=target, endpoint=False)
        data = np.interp(dst, src, data).astype(np.float32)
    return np.ascontiguousarray(data.reshape(-1), dtype=np.float32)


@dataclass
class Transcript:
    text: str
    language: str = ""
    language_probability: float = 0.0
    duration: float = 0.0
    elapsed_ms: int = 0
    segments: int = 0


class WhisperTranscriber:
    """Lazy wrapper around faster-whisper; model loads on first use."""

    def __init__(
        self,
        model: str = "base",
        *,
        device: str = "cpu",
        compute_type: str = "int8",
        threads: int = 0,
        language: str = "en",
        beam_size: int = 1,
        vad_filter: bool = True,
        log: Callable[[str], None] | None = None,
    ) -> None:
        self.model_name = str(model or "base")
        self.device = str(device or "cpu")
        self.compute_type = str(compute_type or "int8")
        self.threads = int(threads or 0)
        self.language = str(language or "en")
        self.beam_size = max(1, int(beam_size or 1))
        self.vad_filter = bool(vad_filter)
        self.load_ms = 0
        self._model = None
        self._log = log or (lambda _msg: None)

    def _ensure(self) -> None:
        if self._model is not None:
            return
        from faster_whisper import WhisperModel

        started = time.perf_counter()
        kwargs: dict = {
            "device": self.device,
            "compute_type": self.compute_type,
            "num_workers": 1,
        }
        if self.threads > 0:
            kwargs["cpu_threads"] = self.threads
        self._model = WhisperModel(self.model_name, **kwargs)
        self.load_ms = int((time.perf_counter() - started) * 1000)

    def warmup(self) -> None:
        self._ensure()
        try:
            self.transcribe(np.zeros(SAMPLE_RATE // 2, dtype=np.float32))
        except Exception as exc:  # warmup must never block startup
            self._log(f"[stt] warmup failed: {exc}")

    def transcribe(self, audio: np.ndarray, language: str | None = None) -> Transcript:
        self._ensure()
        samples = np.asarray(audio, dtype=np.float32).reshape(-1)
        duration = len(samples) / float(SAMPLE_RATE)
        if len(samples) < SAMPLE_RATE * 0.15:
            return Transcript("", duration=duration)
        return self._run(samples, duration, language)

    def transcribe_file(self, path: Path | str) -> Transcript:
        self._ensure()
        samples = load_wav_16k(path)
        return self._run(samples, len(samples) / float(SAMPLE_RATE), None)

    def _run(self, source, duration: float, language: str | None) -> Transcript:
        lang = self.language if language is None else language
        lang = None if str(lang).strip().lower() in ("", "auto", "none") else str(lang).strip()
        started = time.perf_counter()
        segments, info = self._model.transcribe(
            source,
            language=lang,
            beam_size=self.beam_size,
            vad_filter=self.vad_filter,
            vad_parameters={"min_silence_duration_ms": 300, "speech_pad_ms": 100},
            condition_on_previous_text=False,
            temperature=0.0,
            without_timestamps=True,
            no_speech_threshold=0.6,
            compression_ratio_threshold=2.4,
            log_prob_threshold=-1.0,
        )
        parts: list[str] = []
        kept = 0
        for seg in segments:
            if seg.no_speech_prob > 0.65 and seg.avg_logprob < -0.9:
                continue
            if seg.compression_ratio and seg.compression_ratio > 2.6:
                continue
            cleaned = clean_transcript(seg.text or "")
            if cleaned:
                parts.append(cleaned)
                kept += 1
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        total_duration = duration or float(getattr(info, "duration", 0.0) or 0.0)
        return Transcript(
            text=clean_transcript(" ".join(parts)),
            language=str(getattr(info, "language", "") or (lang or "")),
            language_probability=float(getattr(info, "language_probability", 0.0) or 0.0),
            duration=total_duration,
            elapsed_ms=elapsed_ms,
            segments=kept,
        )
