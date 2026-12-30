"""Local HTTP bridge for an in-process text hook (BepInEx / IL2CPP plugin).

    POST /translate   {"lines": ["..."], "target": "Indonesian"}
                   -> {"translations": ["..."], "target": "Indonesian"}
    GET  /health   -> {"ok": true, "model": "...", "target": "...", "cached": N}

The bridge owns the Groq API key, batching, pacing and the persistent cache, so
the in-game plugin only speaks plain HTTP on localhost and never blocks the
game's render thread on a translation request.

    python translate_bridge.py --port 8765 --target Indonesian
    python translate_bridge.py --port 8765 --mock      # no key needed
"""

from __future__ import annotations

import argparse
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from translator.cache import TranslationCache
from translator.config import CONFIG_PATH, Config, runtime_root
from translator.groq_client import AuthError, GroqClient, GroqError

MAX_LINES = 64
MAX_LINE_CHARS = 600


class Bridge:
    def __init__(self, cfg: Config, client: GroqClient | None, cache: TranslationCache, log=print) -> None:
        self.cfg = cfg
        self.client = client
        self.cache = cache
        self.log = log
        self._lock = threading.Lock()
        self.requests = 0

    def translate(self, lines: list[str], target: str, style: str | None = None) -> list[str | None]:
        result: list[str | None] = [None] * len(lines)
        unique: dict[str, list[int]] = {}
        for idx, line in enumerate(lines):
            text = " ".join(str(line).split())[:MAX_LINE_CHARS]
            if text:
                unique.setdefault(text, []).append(idx)
        if not unique or self.client is None:
            return result
        if style is None:
            style = str(self.cfg.get("language.style", "") or "")

        pending: list[str] = []
        for text, positions in unique.items():
            cached = self.cache.get(text, target, style)
            if cached is not None:
                for pos in positions:
                    result[pos] = cached
            else:
                pending.append(text)

        with self._lock:
            batch_size = max(1, int(self.cfg.get("translate.batch_size", 8)))
            source = str(self.cfg.get("language.source", "auto"))
            glossary = self.cfg.get("language.glossary") or {}
            for start in range(0, len(pending), batch_size):
                chunk = pending[start : start + batch_size]
                translations = self.client.translate_batch(
                    chunk, target, source, glossary, style=style
                )
                self.requests += 1
                for text, translation in zip(chunk, translations):
                    if translation:
                        self.cache.put(text, target, translation, self.client.model, style=style)
                        for pos in unique[text]:
                            result[pos] = translation
        return result


def make_handler(bridge: Bridge, default_target: str):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            pass

        def _send(self, code: int, payload: dict) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path.startswith("/health"):
                self._send(
                    200,
                    {
                        "ok": bridge.client is not None,
                        "model": bridge.client.model if bridge.client else None,
                        "target": default_target,
                        "style": bridge.cfg.get("language.style", ""),
                        "cached": bridge.cache.count(default_target),
                        "requests": bridge.requests,
                    },
                )
            else:
                self._send(404, {"error": "not found"})

        def do_POST(self):
            if not self.path.startswith("/translate"):
                self._send(404, {"error": "not found"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0") or 0)
                body: dict[str, Any] = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._send(400, {"error": "invalid json"})
                return
            lines = body.get("lines")
            if not isinstance(lines, list) or not lines:
                self._send(400, {"error": "body must be {\"lines\": [...]}"})
                return
            lines = lines[:MAX_LINES]
            target = str(body.get("target") or default_target)
            style = body.get("style")
            style = str(style) if style is not None else None
            try:
                translations = bridge.translate(lines, target, style)
            except AuthError as exc:
                self._send(503, {"error": f"groq auth: {exc}"})
                return
            except GroqError as exc:
                self._send(502, {"error": f"groq: {exc}"})
                return
            except Exception as exc:  # keep the bridge alive regardless
                self._send(500, {"error": f"{type(exc).__name__}: {exc}"})
                return
            self._send(200, {"translations": translations, "target": target})

    return Handler


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Localhost HTTP bridge for in-game text hooks")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--target", default=None)
    parser.add_argument("--style", default=None, help="override language.style (e.g. aae)")
    parser.add_argument("--config", type=Path, default=CONFIG_PATH)
    parser.add_argument("--mock", action="store_true")
    args = parser.parse_args(argv)

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    cfg = Config.load(args.config)
    target = args.target or str(cfg.get("language.target", "Indonesian"))
    if args.style is not None:
        cfg.set("language.style", args.style)
    style = str(cfg.get("language.style", "") or "")
    mock_server = None
    if args.mock:
        from translator.mock_groq import MockGroqServer

        mock_server = MockGroqServer()
        client = GroqClient(
            "mock-key", mock_server.base_url, str(cfg.get("api.model")),
            rpm=6000, reasoning_effort=cfg.get("api.reasoning_effort"),
        )
        print(f"[bridge] mock Groq at {mock_server.base_url}")
    else:
        key = cfg.api_key
        if not key:
            print("[bridge] no API key: set GROQ_API_KEY or api.api_key in config.json")
            return 2
        client = GroqClient(
            key,
            str(cfg.get("api.base_url")),
            str(cfg.get("api.model")),
            timeout=float(cfg.get("api.timeout", 30)),
            max_retries=int(cfg.get("api.max_retries", 4)),
            temperature=float(cfg.get("api.temperature", 0.1)),
            max_tokens=int(cfg.get("api.max_tokens", 1216)),
            rpm=float(cfg.get("translate.rpm", 8)),
            reasoning_effort=cfg.get("api.reasoning_effort"),
        )

    cache = TranslationCache(runtime_root() / "cache" / ("mock-bridge.db" if args.mock else "translations.db"))
    bridge = Bridge(cfg, client, cache)
    httpd = ThreadingHTTPServer((args.host, args.port), make_handler(bridge, target))
    print(
        f"[bridge] listening on http://{args.host}:{args.port} | model {client.model} | "
        f"target {target} | style {style or '-'}",
        flush=True,
    )
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
        cache.close()
        if mock_server is not None:
            mock_server.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
