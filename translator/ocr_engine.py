"""Local OCR (RapidOCR / PP-OCR ONNX models) + line reconstruction.

RapidOCR ships detection + recognition + angle models and runs on CPU, so OCR
costs zero API tokens and needs no network. It returns one box per text
fragment; this module merges fragments that sit on the same visual line and
filters out noise (pure numbers, punctuation, low-confidence garbage).
"""

from __future__ import annotations

import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np


@dataclass
class TextLine:
    text: str
    x1: int
    y1: int
    x2: int
    y2: int
    score: float

    @property
    def box(self) -> tuple[int, int, int, int]:
        return (self.x1, self.y1, self.x2, self.y2)


@dataclass
class OcrResult:
    lines: list[TextLine] = field(default_factory=list)
    elapsed_ms: int = 0


def normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


class OcrEngine:
    def __init__(
        self,
        min_score: float = 0.45,
        min_length: int = 2,
        merge_gap: int = 14,
        skip_patterns: list[str] | None = None,
        det_limit_side_len: int = 1280,
        det_limit_type: str = "max",
        threads: int = 0,
    ) -> None:
        self.min_score = float(min_score)
        self.min_length = int(min_length)
        self.merge_gap = int(merge_gap)
        self.skip_patterns = [re.compile(p) for p in (skip_patterns or [])]
        self.det_limit_side_len = int(det_limit_side_len)
        self.det_limit_type = str(det_limit_type)
        self.threads = int(threads or 0)
        self._engine = None

    def warmup(self) -> None:
        """Load ONNX models now instead of on the first game frame."""
        self._ensure()
        dummy = np.full((64, 256, 3), 16, dtype=np.uint8)
        self._engine(dummy)

    def _resolve_engine_args(self) -> tuple[str | None, dict]:
        # PP-OCR's default detector upsizes until the short side is 736 px
        # (limit_type=min), which upscales wide subtitle strips ~2.3x and
        # triples the CPU cost. Bounding the long side instead keeps a
        # 960x320 strip at ~200 ms while staying accurate on 28 px glyphs.
        params: dict[str, object] = {
            "Global.log_level": "warning",
            "Det.limit_type": self.det_limit_type,
            "Det.limit_side_len": self.det_limit_side_len,
        }
        if self.threads > 0:
            params["EngineConfig.onnxruntime.intra_op_num_threads"] = self.threads
        config_path: str | None = None
        if getattr(sys, "frozen", False):
            # Frozen build: rapidocr resolves config.yaml/models from its own
            # __file__, which lives inside the PyInstaller archive. Point it at
            # the copies collected under _MEIPASS/rapidocr instead.
            base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "rapidocr"
            if (base / "config.yaml").is_file():
                config_path = str(base / "config.yaml")
            if (base / "models").is_dir():
                params["Global.model_root_dir"] = str(base / "models")
        return config_path, params

    def _ensure(self) -> None:
        if self._engine is None:
            from rapidocr import RapidOCR

            config_path, params = self._resolve_engine_args()
            self._engine = RapidOCR(config_path=config_path, params=params)

    def _is_noise(self, text: str) -> bool:
        if len(text) < self.min_length:
            return True
        if not any(ch.isalnum() for ch in text):
            return True
        return any(p.search(text) for p in self.skip_patterns)

    def read(self, image_bgr: np.ndarray) -> OcrResult:
        self._ensure()
        started = time.perf_counter()
        output = self._engine(image_bgr)
        elapsed_ms = int((time.perf_counter() - started) * 1000)

        boxes = output.boxes if output is not None else None
        texts = output.txts if output is not None else None
        scores = output.scores if output is not None else None
        if boxes is None or texts is None:
            return OcrResult([], elapsed_ms)

        raw: list[dict] = []
        for box, text, score in zip(boxes, texts, scores if scores is not None else []):
            text = normalize_text(str(text))
            score = float(score)
            if score < self.min_score or self._is_noise(text):
                continue
            xs = [float(p[0]) for p in box]
            ys = [float(p[1]) for p in box]
            raw.append(
                {
                    "text": text,
                    "score": score,
                    "x1": int(min(xs)),
                    "y1": int(min(ys)),
                    "x2": int(max(xs)),
                    "y2": int(max(ys)),
                }
            )
        lines = self._merge_same_line(raw)
        return OcrResult(lines, elapsed_ms)

    def _merge_same_line(self, items: list[dict]) -> list[TextLine]:
        """Merge fragments sharing a baseline band and sitting within merge_gap px."""
        items.sort(key=lambda it: (it["y1"], it["x1"]))
        merged: list[dict] = []
        for it in items:
            target = None
            for m in merged:
                v_overlap = min(m["y2"], it["y2"]) - max(m["y1"], it["y1"])
                v_small = min(m["y2"] - m["y1"], it["y2"] - it["y1"])
                h_gap = max(m["x1"], it["x1"]) - min(m["x2"], it["x2"])
                if v_small > 0 and v_overlap > 0.5 * v_small and h_gap <= self.merge_gap:
                    target = m
                    break
            if target is None:
                merged.append(dict(it))
                continue
            left, right = (it, target) if it["x1"] < target["x1"] else (target, it)
            target["text"] = normalize_text(left["text"] + " " + right["text"])
            target["score"] = round((target["score"] + it["score"]) / 2.0, 4)
            target["x1"] = min(target["x1"], it["x1"])
            target["y1"] = min(target["y1"], it["y1"])
            target["x2"] = max(target["x2"], it["x2"])
            target["y2"] = max(target["y2"], it["y2"])
        merged.sort(key=lambda m: (m["y1"], m["x1"]))
        return [
            TextLine(m["text"], m["x1"], m["y1"], m["x2"], m["y2"], m["score"])
            for m in merged
            if not self._is_noise(m["text"])
        ]
