"""Local stand-in for the Groq endpoint, so the whole pipeline can be exercised
without an API key: same routes, same response envelope, same message format.
Translations are a visible transformation of the source (``[ID] ...``) so the
plumbing is verifiable end to end.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


class MockState:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.requests: list[dict[str, Any]] = []
        self.fail_next: int = 0

    def record(self, entry: dict) -> None:
        with self.lock:
            self.requests.append(entry)

    def snapshot(self) -> list[dict]:
        with self.lock:
            return list(self.requests)


def _make_handler(state: MockState):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):  # silence stderr spam
            pass

        def _send(self, code: int, payload: dict, headers: dict | None = None) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            for key, value in (headers or {}).items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path.endswith("/models"):
                self._send(200, {"object": "list", "data": [{"id": "openai/gpt-oss-20b", "object": "model"}]})
            else:
                self._send(404, {"error": {"message": "not found"}})

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0") or 0)
            raw = self.rfile.read(length) if length else b"{}"
            try:
                body = json.loads(raw)
            except json.JSONDecodeError:
                self._send(400, {"error": {"message": "bad json"}})
                return
            state.record(
                {
                    "path": self.path,
                    "authorization": self.headers.get("Authorization", ""),
                    "model": body.get("model"),
                    "response_format": body.get("response_format"),
                    "messages": body.get("messages"),
                }
            )
            if state.fail_next > 0:
                state.fail_next -= 1
                self._send(429, {"error": {"message": "rate limited"}}, {"retry-after": "0.2"})
                return
            lines: list[str] = []
            try:
                user = body["messages"][-1]["content"]
                lines = json.loads(user).get("lines", []) or []
            except Exception:
                lines = []
            translations = [{"i": i, "t": f"[ID] {line}"} for i, line in enumerate(lines)]
            content = json.dumps({"translations": translations}, ensure_ascii=False)
            self._send(
                200,
                {
                    "id": "mock-completion",
                    "object": "chat.completion",
                    "model": body.get("model"),
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": content},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 120,
                        "completion_tokens": 40,
                        "total_tokens": 160,
                    },
                },
            )

    return Handler


class MockGroqServer:
    def __init__(self) -> None:
        self.state = MockState()
        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(self.state))
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()

    @property
    def base_url(self) -> str:
        host, port = self._httpd.server_address[:2]
        return f"http://{host}:{port}/openai/v1"

    def stop(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
