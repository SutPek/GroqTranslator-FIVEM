"""Child-process management for the GUI.

Modes (OCR, voice) and one-shot actions (pick area, probe, models, ...) run as
child processes of ``main.py`` (or the frozen exe).  Each child's stdout is
merged with stderr, streamed line by line as :class:`Event` objects and
parsed by the GUI.  Long-running modes are stopped gracefully by writing
``stop`` to their stdin (``--stop-on-eof``); after a grace period they are
terminated.
"""

from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

IS_WINDOWS = os.name == "nt"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if IS_WINDOWS else 0


@dataclass
class Event:
    kind: str  # "line" | "exit"
    tag: str  # "ocr" | "voice" | "task"
    text: str = ""
    code: int | None = None
    task: str | None = None


def project_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def commands() -> list[str]:
    """Prefix that runs main.py with the same interpreter / frozen exe."""
    if getattr(sys, "frozen", False):
        return [sys.executable]
    return [sys.executable, str(project_root() / "main.py")]


class Runner:
    def __init__(self) -> None:
        self.events: queue.Queue[Event] = queue.Queue()
        self._proc: subprocess.Popen | None = None
        self._tag: str | None = None
        self._task: str | None = None
        self._lock = threading.Lock()
        self._stop_requested = False

    # ------------------------------------------------------------------ state
    @property
    def alive(self) -> bool:
        proc = self._proc
        return proc is not None and proc.poll() is None

    @property
    def tag(self) -> str | None:
        return self._tag

    @property
    def task(self) -> str | None:
        return self._task

    @property
    def stop_requested(self) -> bool:
        return self._stop_requested

    # ------------------------------------------------------------------ start
    def start(self, args: list[str], tag: str, *, task: str | None = None, stdin_stop: bool = False) -> None:
        if self.alive:
            raise RuntimeError("masih ada proses yang berjalan")
        cmd = commands() + args
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUNBUFFERED"] = "1"
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE if stdin_stop else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            cwd=str(project_root()),
            env=env,
            creationflags=CREATE_NO_WINDOW,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        with self._lock:
            self._proc = proc
            self._tag = tag
            self._task = task
            self._stop_requested = False
        threading.Thread(target=self._read_loop, args=(proc, tag, task), name=f"reader-{tag}", daemon=True).start()

    def _read_loop(self, proc: subprocess.Popen, tag: str, task: str | None) -> None:
        try:
            stream = proc.stdout
            if stream is not None:
                for raw in stream:
                    self.events.put(Event("line", tag, raw.rstrip("\r\n"), task=task))
        except Exception as exc:  # pragma: no cover - defensive
            self.events.put(Event("line", tag, f"[gui] read error: {exc}", task=task))
        finally:
            try:
                if proc.stdout is not None:
                    proc.stdout.close()
            except Exception:
                pass
            code = proc.wait()
            self.events.put(Event("exit", tag, code=code, task=task))

    # ------------------------------------------------------------------ stop
    def request_stop(self, grace: float = 5.0) -> bool:
        """Ask the running long-lived mode to stop; terminate it after ``grace`` seconds."""
        with self._lock:
            proc = self._proc
            if proc is None or proc.poll() is not None:
                return False
            self._stop_requested = True
        try:
            if proc.stdin is not None:
                proc.stdin.write("stop\n")
                proc.stdin.flush()
                proc.stdin.close()
        except Exception:
            pass
        timer = threading.Timer(grace, self._force_kill, args=(proc,))
        timer.daemon = True
        timer.start()
        return True

    def kill_now(self) -> None:
        with self._lock:
            proc = self._proc
        if proc is not None and proc.poll() is None:
            self._force_kill(proc, quick=True)

    @staticmethod
    def _force_kill(proc: subprocess.Popen, quick: bool = False) -> None:
        if proc.poll() is not None:
            return
        try:
            proc.terminate()
        except Exception:
            pass
        try:
            proc.wait(timeout=0.6 if quick else 1.5)
            return
        except Exception:
            pass
        try:
            proc.kill()
        except Exception:
            pass
        if IS_WINDOWS:
            try:
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=CREATE_NO_WINDOW,
                    timeout=5,
                )
            except Exception:
                pass
