"""Entry point: live overlay translator, region picker, OCR probe, batch file mode.

    python main.py                 # live in-game overlay (OCR -> Groq -> overlay)
    python main.py --pick          # choose the capture rectangle and save it
    python main.py --probe         # screenshot + OCR debug dump
    python main.py --models        # list models available to the configured key
    python main.py --file in.txt --out out.txt [--target Indonesian]
    python main.py --mock          # full pipeline against a local fake Groq endpoint
    python main.py --voice         # voice captions: loopback audio -> Whisper -> Groq -> overlay
    python main.py --audio-devices # list WASAPI loopback devices
    python main.py --stt in.wav    # transcribe one WAV with the local Whisper model
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from translator.cache import TranslationCache
from translator.capture import ScreenCapture
from translator.config import CONFIG_PATH, Config, runtime_root
from translator.groq_client import AuthError, GroqClient, GroqError
from translator.ocr_engine import OcrEngine
from translator.pipeline import AppState, Engine


def log(message: str) -> None:
    print(message, flush=True)


def init_console() -> None:
    """Game text is rarely cp1252; keep the console from crashing on CJK/emoji."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


CAPTION_PROMPT = "Tandai area caption suara: drag kotak di posisi yang diinginkan   |   Esc = batal"

_STOP_EVENT = threading.Event()
_STOP_CALLBACKS: list = []


def register_stop(callback) -> None:
    """Register a callback fired when stdin closes or receives 'stop' (--stop-on-eof)."""
    _STOP_CALLBACKS.append(callback)
    if _STOP_EVENT.is_set():
        callback()


def _fire_stop() -> None:
    _STOP_EVENT.set()
    for callback in list(_STOP_CALLBACKS):
        try:
            callback()
        except Exception:
            pass


def watch_stdin_for_stop() -> None:
    """Stop a live mode when the parent process closes the pipe or writes 'stop'."""

    def reader() -> None:
        stream = sys.stdin
        if stream is None:
            return
        try:
            try:
                is_console = stream.isatty()
            except Exception:
                is_console = False
            if is_console and os.name == "nt":
                import msvcrt

                while not _STOP_EVENT.is_set():
                    try:
                        if msvcrt.kbhit():
                            line = stream.readline()
                            if line.strip().lower() in ("stop", "quit", "q"):
                                break
                    except Exception:
                        pass
                    time.sleep(0.1)
            else:
                # Pipe (GUI child process) or redirected stdin: blocking readline
                # returns "" on EOF and "stop\n" when the parent asks to stop.
                while not _STOP_EVENT.is_set():
                    try:
                        line = stream.readline()
                    except Exception:
                        break
                    if line == "":
                        break
                    if line.strip().lower() in ("stop", "quit", "q"):
                        break
        finally:
            _fire_stop()

    threading.Thread(target=reader, name="stdin-stop", daemon=True).start()


def hide_owned_console() -> None:
    """Hide the console window when this process is its only client (shortcut / double-click launch)."""
    if os.name != "nt":
        return
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        hwnd = kernel32.GetConsoleWindow()
        if not hwnd:
            return
        process_ids = (ctypes.c_uint32 * 4)()
        count = kernel32.GetConsoleProcessList(process_ids, 4)
        if count <= 1:
            ctypes.windll.user32.ShowWindow(hwnd, 0)
    except Exception:
        pass


def build_ocr(cfg: Config) -> OcrEngine:
    return OcrEngine(
        min_score=float(cfg.get("ocr.min_score", 0.45)),
        min_length=int(cfg.get("ocr.min_length", 2)),
        merge_gap=int(cfg.get("ocr.merge_gap", 14)),
        skip_patterns=list(cfg.get("ocr.skip_patterns") or []),
        det_limit_side_len=int(cfg.get("ocr.det_limit_side_len", 1280)),
        det_limit_type=str(cfg.get("ocr.det_limit_type", "max")),
        threads=int(cfg.get("ocr.threads", 0) or 0),
    )


def build_client(
    cfg: Config,
    base_url: str | None = None,
    api_key: str | None = None,
    rpm: float | None = None,
) -> GroqClient | None:
    key = api_key if api_key is not None else cfg.api_key
    if not key:
        return None
    return GroqClient(
        api_key=key,
        base_url=base_url or str(cfg.get("api.base_url")),
        model=str(cfg.get("api.model")),
        timeout=float(cfg.get("api.timeout", 30)),
        max_retries=int(cfg.get("api.max_retries", 4)),
        temperature=float(cfg.get("api.temperature", 0.1)),
        max_tokens=int(cfg.get("api.max_tokens", 1216)),
        rpm=float(cfg.get("translate.rpm", 8)) if rpm is None else float(rpm),
        reasoning_effort=cfg.get("api.reasoning_effort"),
    )


def translation_event(items: list[dict]) -> str:
    """One stdout line carrying the current translated lines for the GUI OCR box."""
    payload = [
        {"text": str(item.get("text") or ""), "source": str(item.get("source") or "")}
        for item in items
    ]
    return "[tr] " + json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def voice_translation_event(items: list[dict]) -> str:
    """One stdout line carrying the current voice translated items for the GUI voice box."""
    payload = [
        {"text": str(item.get("text") or ""), "source": str(item.get("source") or "")}
        for item in items
    ]
    return "[tv] " + json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


# ----------------------------------------------------------------------- modes


def cmd_pick(cfg: Config) -> int:
    from translator.region_picker import pick_region

    region = pick_region()
    if not region:
        log("[pick] cancelled")
        return 1
    cfg.set("capture.region", region)
    cfg.save()
    log(f"[pick] saved region {region} -> {cfg.path}")
    return 0


def cmd_pick_caption(cfg: Config) -> int:
    from translator.region_picker import pick_region
    from translator.voice import caption_box_from_region

    picked = pick_region(CAPTION_PROMPT)
    if picked is None:
        log("[pick-caption] cancelled")
        return 1
    new_box = caption_box_from_region(cfg, picked)
    if new_box is None:
        log("[pick-caption] area too narrow (< 160 px): position unchanged")
        return 3
    cfg.save()
    log(
        f"[pick-caption] saved x={new_box[0]} y={new_box[1]} width={new_box[2] - new_box[0]} -> {cfg.path}"
    )
    return 0


def cmd_probe(cfg: Config, save: Path | None) -> int:
    from PIL import Image

    capture = ScreenCapture(cfg.region(), int(cfg.get("capture.monitor", 1)))
    bounds = capture.bounds()
    frame = capture.grab()
    mean = float(frame.mean())
    log(f"[probe] bounds={bounds} frame={frame.shape[1]}x{frame.shape[0]} mean_luma={mean:.1f}")
    if save:
        save.parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray(frame[:, :, ::-1]).save(save)
        log(f"[probe] screenshot -> {save}")
    if mean < 1.5:
        log("[probe] frame is almost black: exclusive-fullscreen capture is blocked; use borderless windowed.")
    ocr = build_ocr(cfg)
    started = time.perf_counter()
    result = ocr.read(frame)
    elapsed = (time.perf_counter() - started) * 1000
    log(f"[probe] {len(result.lines)} line(s) in {elapsed:.0f} ms (ocr {result.elapsed_ms} ms)")
    for line in result.lines:
        log(f"  ({line.x1:4d},{line.y1:4d})-({line.x2:4d},{line.y2:4d})  {line.score:.3f}  {line.text}")
    return 0


def cmd_models(cfg: Config) -> int:
    client = build_client(cfg)
    if client is None:
        log("[models] no API key. Set GROQ_API_KEY or api.api_key in config.json")
        return 2
    try:
        models = client.list_models()
    except AuthError as exc:
        log(f"[models] {exc}")
        return 2
    except Exception as exc:
        log(f"[models] failed: {exc}")
        return 2
    for model in models:
        log(model)
    return 0


def cmd_file(
    cfg: Config, src: Path, out: Path, target: str | None, mock: bool = False, style: str | None = None
) -> int:
    if not src.is_file():
        log(f"[file] input not found: {src}")
        return 2
    mock_server = None
    if mock:
        from translator.mock_groq import MockGroqServer

        mock_server = MockGroqServer()
        client = build_client(cfg, base_url=mock_server.base_url, api_key="mock-key")
        log(f"[file] mock Groq endpoint {mock_server.base_url}")
    else:
        client = build_client(cfg)
    if client is None:
        log("[file] no API key. Set GROQ_API_KEY or api.api_key in config.json")
        return 2
    if style is not None:
        cfg.set("language.style", style)
    target_lang = target or str(cfg.get("language.target"))
    source_lang = str(cfg.get("language.source", "auto"))
    style_name = str(cfg.get("language.style", "") or "")
    glossary = cfg.get("language.glossary") or {}
    batch_size = max(1, int(cfg.get("translate.batch_size", 8)))

    raw = src.read_text(encoding="utf-8")
    newline = "\r\n" if "\r\n" in raw else "\n"
    lines = raw.splitlines()

    unique: list[str] = []
    seen: set[str] = set()
    for line in lines:
        stripped = line.strip()
        if stripped and stripped not in seen:
            seen.add(stripped)
            unique.append(stripped)

    cache = TranslationCache(runtime_root() / "cache" / ("mock-file.db" if mock else "translations.db"))
    translated: dict[str, str] = {}
    todo: list[str] = []
    for text in unique:
        cached = cache.get(text, target_lang, style_name)
        if cached:
            translated[text] = cached
        else:
            todo.append(text)

    log(f"[file] {len(lines)} lines, {len(unique)} unique, {len(unique) - len(todo)} cached, {len(todo)} to translate")
    started = time.time()
    failures = 0
    for start in range(0, len(todo), batch_size):
        chunk = todo[start : start + batch_size]
        try:
            results = client.translate_batch(chunk, target_lang, source_lang, glossary, style=style_name)
        except GroqError as exc:
            log(f"[file] batch {start // batch_size + 1} failed: {exc}")
            failures += len(chunk)
            continue
        for text, translation in zip(chunk, results):
            if translation:
                translated[text] = translation
                cache.put(text, target_lang, translation, client.model, style=style_name)
            else:
                failures += 1
        log(f"[file] {min(start + batch_size, len(todo))}/{len(todo)}")

    out_lines = []
    for line in lines:
        stripped = line.strip()
        if stripped and stripped in translated:
            out_lines.append(translated[stripped])
        else:
            out_lines.append(line)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(newline.join(out_lines) + (newline if raw.endswith(("\n", "\r\n")) else ""), encoding="utf-8")
    elapsed = time.time() - started
    log(
        f"[file] wrote {out} | translated {len(translated)}/{len(unique)} unique | "
        f"requests {client.requests_made} | tokens {client.prompt_tokens}+{client.completion_tokens} | "
        f"failed {failures} | {elapsed:.1f}s"
    )
    cache.close()
    if mock_server is not None:
        mock_server.stop()
    return 0 if failures == 0 else 1


def cmd_run(
    cfg: Config,
    mock: bool,
    target: str | None,
    seconds: float = 0,
    no_overlay: bool = False,
    style: str | None = None,
) -> int:
    from translator.hotkeys import HotkeyWatcher
    from translator.overlay import OverlayWindow, enable_dpi_awareness
    from translator.region_picker import pick_region

    enable_dpi_awareness()
    mock_server = None
    if mock:
        from translator.mock_groq import MockGroqServer

        mock_server = MockGroqServer()
        log(f"[mock] fake Groq endpoint at {mock_server.base_url}")
        client = build_client(cfg, base_url=mock_server.base_url, api_key="mock-key")
    else:
        client = build_client(cfg)
        if client is None:
            log("[run] no API key: set GROQ_API_KEY or api.api_key in config.json. Running OCR/overlay only.")
    if target:
        cfg.set("language.target", target)
    if style is not None:
        cfg.set("language.style", style)

    cache = TranslationCache(runtime_root() / "cache" / ("mock.db" if mock else "translations.db"))
    ocr = build_ocr(cfg)
    log("[run] loading OCR models...")
    ocr.warmup()

    if cfg.region() is None and not mock:
        log("[run] no capture region configured: drag the rectangle around the game text.")
        picked = pick_region()
        if picked:
            cfg.set("capture.region", picked)
            cfg.save()
    capture = ScreenCapture(cfg.region(), int(cfg.get("capture.monitor", 1)))
    log(
        f"[run] capture bounds {capture.bounds()} | target {cfg.get('language.target')} | "
        f"style {cfg.get('language.style') or '-'} | model {cfg.get('api.model')}"
    )

    state = AppState(
        ttl=float(cfg.get("translate.ttl", 45.0)),
        hide_after=float(cfg.get("translate.hide_after", 1.0)),
    )
    register_stop(state.stop.set)
    engine = Engine(cfg, state, capture, ocr, cache, client, log=log)
    overlay: OverlayWindow | None = None
    if no_overlay:
        state.overlay_visible = False
        log("[run] overlay desktop nonaktif — terjemahan dikirim ke kotak GUI")
    else:
        overlay = OverlayWindow(cfg)
        overlay.create()
        overlay.set_visible(bool(cfg.get("overlay.enabled", True)))
        state.overlay_visible = overlay.visible

    def on_toggle() -> None:
        state.paused = not state.paused
        state.dirty.set()
        log(f"[hotkey] translator {'PAUSED' if state.paused else 'RUNNING'}")

    def on_overlay() -> None:
        if overlay is None:
            log("[hotkey] overlay desktop nonaktif di mode ini")
            return
        state.overlay_visible = not state.overlay_visible
        overlay.set_visible(state.overlay_visible)
        state.dirty.set()

    def on_quit() -> None:
        state.stop.set()

    watcher = None
    if cfg.get("hotkeys.enabled", True):
        try:
            watcher = HotkeyWatcher(
                {
                    "toggle": (str(cfg.get("hotkeys.toggle")), on_toggle),
                    "region": (str(cfg.get("hotkeys.region")), state.region_request.set),
                    "overlay": (str(cfg.get("hotkeys.overlay")), on_overlay),
                    "quit": (str(cfg.get("hotkeys.quit")), on_quit),
                }
            )
            watcher.start()
            log(
                f"[run] hotkeys: {cfg.get('hotkeys.toggle')} pause/resume | "
                f"{cfg.get('hotkeys.region')} select region | {cfg.get('hotkeys.overlay')} show/hide | "
                f"{cfg.get('hotkeys.quit')} quit"
            )
        except ValueError as exc:
            log(f"[run] hotkey config rejected: {exc}")

    engine.start()
    if seconds and seconds > 0:
        timer = threading.Timer(seconds, state.stop.set)
        timer.daemon = True
        timer.start()
    last_status = time.time()
    last_draw = 0.0
    last_payload = "[]"
    try:
        while not state.stop.is_set():
            if overlay is not None:
                overlay.pump()
            if state.region_request.is_set():
                state.region_request.clear()
                picked = pick_region()
                if picked:
                    cfg.set("capture.region", picked)
                    cfg.save()
                    capture.set_region(picked)
                    with state.lock:
                        state.lines.clear()
                        state.frame_keys.clear()
                    log(f"[region] {picked}")
                if overlay is not None:
                    overlay.pump()
            now = time.time()
            if state.dirty.is_set() or now - last_draw > 0.4:
                state.dirty.clear()
                items = state.translation_items()
                if not state.paused:
                    event = translation_event(items)
                    if event != last_payload:
                        last_payload = event
                        log(event)
                if overlay is not None:
                    overlay.render(items if state.overlay_visible and not state.paused else [])
                last_draw = now
            if now - last_status > 5.0:
                last_status = now
                log(engine.status_line())
            # Check for fatal errors and exit if needed (e.g., auth error)
            if state.last_error:
                # Exit on auth errors to avoid hanging process
                if "auth error" in state.last_error.lower() or "401" in state.last_error:
                    log(f"[run] fatal error: {state.last_error}")
                    time.sleep(0.2)  # Allow final status to flush
                    return 1
            time.sleep(0.02)
    except KeyboardInterrupt:
        pass
    finally:
        state.stop.set()
        engine.stop()
        if watcher is not None:
            watcher.stop()
        if overlay is not None:
            overlay.destroy()
        cache.close()
        if mock_server is not None:
            mock_server.stop()
    log("[run] stopped")
    return 0


def cmd_audio_devices() -> int:
    try:
        import soundcard as sc
    except Exception as exc:
        log(f"[audio] soundcard unavailable: {type(exc).__name__}: {exc}")
        return 2
    try:
        speaker = sc.default_speaker()
    except Exception as exc:
        log(f"[audio] no default speaker: {exc}")
        speaker = None
    loopbacks = [m for m in sc.all_microphones(include_loopback=True) if m.isloopback]
    log(f"[audio] default speaker: {speaker.name if speaker else '(none)'}")
    if not loopbacks:
        log("[audio] no loopback device found")
        return 2
    for index, mic in enumerate(loopbacks):
        mark = "  (default)" if speaker is not None and str(mic.name) == str(speaker.name) else ""
        log(f"  [{index}] {mic.name}{mark}")
    log("[audio] copy part of a name into voice.device, or pass --voice-device")
    return 0


def cmd_stt(cfg: Config, path: Path, model: str | None = None) -> int:
    if not path.is_file():
        log(f"[stt] audio file not found: {path}")
        return 2
    from translator.stt import WhisperTranscriber

    transcriber = WhisperTranscriber(
        model=model or str(cfg.get("voice.stt_model", "base")),
        compute_type=str(cfg.get("voice.stt_compute", "int8")),
        threads=int(cfg.get("voice.stt_threads", 0) or 0),
        language=str(cfg.get("voice.language", "en")),
        beam_size=int(cfg.get("voice.beam_size", 1)),
        vad_filter=bool(cfg.get("voice.vad_filter", True)),
        log=log,
    )
    log(f"[stt] model {transcriber.model_name} ({transcriber.compute_type}, cpu), loading...")
    try:
        transcriber.warmup()
    except Exception as exc:
        log(f"[stt] cannot load STT model '{transcriber.model_name}': {type(exc).__name__}: {exc}")
        log("[stt] the first run downloads the model from Hugging Face (base ~145 MB); check the internet connection")
        return 2
    log(f"[stt] model ready in {transcriber.load_ms} ms")
    try:
        result = transcriber.transcribe_file(path)
    except Exception as exc:
        log(f"[stt] failed: {type(exc).__name__}: {exc}")
        return 2
    log(
        f"[stt] {result.duration:.2f}s audio -> {result.elapsed_ms} ms | "
        f"lang {result.language or '?'} ({result.language_probability:.2f}) | "
        f"{result.segments} segment(s)"
    )
    log(f"[stt] {result.text or '(no speech)'}")
    return 0


def cmd_voice(
    cfg: Config,
    mock: bool,
    target: str | None,
    seconds: float = 0,
    device: str | None = None,
    wav: Path | None = None,
    stt_model: str | None = None,
    pick: bool = False,
    no_overlay: bool = False,
    style: str | None = None,
) -> int:
    from translator.hotkeys import HotkeyWatcher
    from translator.overlay import OverlayWindow, enable_dpi_awareness
    from translator.region_picker import pick_region
    from translator.stt import WhisperTranscriber
    from translator.voice import (
        LoopbackAudio,
        VoiceEngine,
        VoiceState,
        WavFileAudio,
        caption_box_from_region,
        resolve_caption_box,
    )

    caption_prompt = CAPTION_PROMPT
    enable_dpi_awareness()
    mock_server = None
    voice_rpm = float(cfg.get("voice.rpm", 15))
    if mock:
        from translator.mock_groq import MockGroqServer

        mock_server = MockGroqServer()
        log(f"[mock] fake Groq endpoint at {mock_server.base_url}")
        client = build_client(cfg, base_url=mock_server.base_url, api_key="mock-key", rpm=6000)
    else:
        client = build_client(cfg, rpm=voice_rpm)
        if client is None:
            log(
                "[voice] no API key: set GROQ_API_KEY or api.api_key in config.json. "
                "Captions will show the transcript only."
            )
    if target:
        cfg.set("language.target", target)
    if style is not None:
        cfg.set("language.style", style)

    transcriber = WhisperTranscriber(
        model=stt_model or str(cfg.get("voice.stt_model", "base")),
        compute_type=str(cfg.get("voice.stt_compute", "int8")),
        threads=int(cfg.get("voice.stt_threads", 0) or 0),
        language=str(cfg.get("voice.language", "en")),
        beam_size=int(cfg.get("voice.beam_size", 1)),
        vad_filter=bool(cfg.get("voice.vad_filter", True)),
        log=log,
    )
    log(f"[voice] loading STT model {transcriber.model_name} ({transcriber.compute_type}, cpu)...")
    try:
        transcriber.warmup()
    except Exception as exc:
        log(f"[voice] cannot load STT model '{transcriber.model_name}': {type(exc).__name__}: {exc}")
        log("[voice] the first run downloads the model from Hugging Face (base ~145 MB); check the internet connection")
        if mock_server is not None:
            mock_server.stop()
        return 2
    log(f"[voice] STT model ready in {transcriber.load_ms} ms")

    try:
        if wav is not None:
            audio = WavFileAudio(
                wav,
                samplerate=int(cfg.get("voice.samplerate", 16000)),
                log=log,
            )
            log(f"[voice] audio source: {audio.name} ({audio.duration:.1f}s, realtime)")
        else:
            audio = LoopbackAudio(
                device=str(device or cfg.get("voice.device") or ""),
                samplerate=int(cfg.get("voice.samplerate", 16000)),
                log=log,
            )
            mic = audio.resolve()
            log(f"[voice] audio source: loopback {mic.name}")
    except Exception as exc:
        log(f"[voice] audio source failed: {type(exc).__name__}: {exc}")
        return 2

    if pick:
        picked = pick_region(caption_prompt)
        new_box = caption_box_from_region(cfg, picked)
        if new_box is not None:
            cfg.save()
            log(
                f"[voice] caption area saved x={new_box[0]} y={new_box[1]} "
                f"width={new_box[2] - new_box[0]} -> {cfg.path}"
            )
        else:
            log("[voice] caption area cancelled: using the saved/default position")

    box = resolve_caption_box(cfg)
    state = VoiceState(
        ttl=float(cfg.get("voice.caption_ttl", 12.0)),
        max_captions=int(cfg.get("voice.max_captions", 4)),
        box=box,
        gap=int(cfg.get("voice.caption_gap", 6)),
    )
    register_stop(state.stop.set)
    cache = TranslationCache(
        runtime_root() / "cache" / ("mock-voice.db" if mock else "translations.db")
    )
    engine = VoiceEngine(cfg, state, audio, transcriber, cache, client, log=log)
    overlay = None
    overlay_visible = True
    if not no_overlay:
        overlay = OverlayWindow(cfg)
        overlay.create()
        overlay.set_visible(bool(cfg.get("overlay.enabled", True)))
        overlay_visible = overlay.visible
    state.overlay_visible = overlay_visible
    log(
        f"[voice] captions x={box[0]} y={box[1]} width={box[2] - box[0]} | "
        f"target {cfg.get('language.target')} | style {cfg.get('language.style') or '-'} | "
        f"stt lang {cfg.get('voice.language')} | "
        f"model {cfg.get('api.model')} | rpm {voice_rpm if not mock else 'mock'}"
    )
    if no_overlay:
        log("[voice] overlay desktop nonaktif — terjemahan dikirim ke kotak GUI")

    def on_toggle() -> None:
        state.paused = not state.paused
        state.dirty.set()
        log(f"[hotkey] voice captions {'PAUSED' if state.paused else 'RUNNING'}")

    def on_overlay() -> None:
        state.overlay_visible = not state.overlay_visible
        if overlay is not None:
            overlay.set_visible(state.overlay_visible)
        state.dirty.set()

    def on_quit() -> None:
        state.stop.set()

    pick_request = threading.Event()

    def on_region() -> None:
        pick_request.set()

    watcher = None
    if cfg.get("hotkeys.enabled", True):
        try:
            watcher = HotkeyWatcher(
                {
                    "toggle": (str(cfg.get("hotkeys.toggle")), on_toggle),
                    "region": (str(cfg.get("hotkeys.region")), on_region),
                    "overlay": (str(cfg.get("hotkeys.overlay")), on_overlay),
                    "quit": (str(cfg.get("hotkeys.quit")), on_quit),
                }
            )
            watcher.start()
            log(
                f"[voice] hotkeys: {cfg.get('hotkeys.toggle')} pause/resume | "
                f"{cfg.get('hotkeys.region')} tandai area caption | "
                f"{cfg.get('hotkeys.overlay')} show/hide | {cfg.get('hotkeys.quit')} quit"
            )
        except ValueError as exc:
            log(f"[voice] hotkey config rejected: {exc}")

    engine.start()
    if seconds and seconds > 0:
        timer = threading.Timer(seconds, state.stop.set)
        timer.daemon = True
        timer.start()
    last_status = time.time()
    last_sig: tuple | None = None
    last_tr_sig: tuple | None = None
    try:
        while not state.stop.is_set():
            if overlay is not None:
                overlay.pump()
            if pick_request.is_set():
                pick_request.clear()
                was_paused = state.paused
                state.paused = True
                picked = pick_region(caption_prompt)
                state.paused = was_paused
                new_box = caption_box_from_region(cfg, picked)
                if new_box is not None:
                    cfg.save()
                    state.box = new_box
                    state.dirty.set()
                    last_sig = None
                    log(
                        f"[voice] caption area x={new_box[0]} y={new_box[1]} "
                        f"width={new_box[2] - new_box[0]} -> {cfg.path}"
                    )
                elif picked is not None:
                    log("[voice] caption area too narrow (< 160 px): position unchanged")
                if overlay is not None:
                    overlay.pump()
            items = state.render_items() if state.overlay_visible else []
            sig = tuple((item["text"], item["box"][0], item["box"][1]) for item in items)
            if sig != last_sig:
                if overlay is not None:
                    overlay.render(items)
                last_sig = sig
            if no_overlay:
                tr_sig = tuple((item.get("text", ""), item.get("source", "")) for item in items)
                if tr_sig != last_tr_sig:
                    print(voice_translation_event(items), flush=True)
                    last_tr_sig = tr_sig
            now = time.time()
            if now - last_status > 5.0:
                last_status = now
                log(engine.status_line())
            time.sleep(0.02)
    except KeyboardInterrupt:
        pass
    finally:
        state.stop.set()
        engine.stop()
        if watcher is not None:
            watcher.stop()
        if overlay is not None:
            overlay.destroy()
        cache.close()
        if mock_server is not None:
            mock_server.stop()
    log("[voice] stopped")
    return 0


# ------------------------------------------------------------------------ main


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Groq-backed in-game translator overlay")
    parser.add_argument("--config", type=Path, default=None)
    parser.add_argument("--target", help="override language.target (e.g. Indonesian, Chinese, Japanese)")
    parser.add_argument(
        "--style", help="override language.style (e.g. aae = African American English; '' = plain translation)"
    )
    parser.add_argument(
        "--pick",
        action="store_true",
        help="pick the capture region and save it (with --voice: mark the caption area instead)",
    )
    parser.add_argument("--probe", action="store_true", help="capture + OCR debug dump")
    parser.add_argument("--models", action="store_true", help="list Groq models")
    parser.add_argument("--file", type=Path, help="batch-translate a text file")
    parser.add_argument("--out", type=Path, help="output path for --file")
    parser.add_argument("--save", type=Path, help="screenshot path for --probe")
    parser.add_argument("--mock", action="store_true", help="run against a local fake Groq endpoint")
    parser.add_argument("--seconds", type=float, default=0, help="stop the live overlay after N seconds")
    parser.add_argument(
        "--no-overlay",
        action="store_true",
        help="OCR/voice mode without desktop overlay; stream translations to stdout for the GUI box",
    )
    parser.add_argument("--voice", action="store_true", help="voice caption mode (loopback audio -> STT -> translate -> overlay)")
    parser.add_argument("--voice-wav", type=Path, help="with --voice: use a WAV file instead of loopback audio")
    parser.add_argument("--voice-device", help="loopback device name substring for --voice")
    parser.add_argument("--stt", type=Path, help="transcribe a WAV file with local Whisper and exit")
    parser.add_argument("--stt-model", help="override voice.stt_model (tiny/base/small)")
    parser.add_argument("--audio-devices", action="store_true", help="list WASAPI loopback devices")
    parser.add_argument("--gui", action="store_true", help="open the desktop control panel (Tkinter)")
    parser.add_argument("--pick-caption", action="store_true", help="pick the voice caption anchor box and save it")
    parser.add_argument(
        "--stop-on-eof",
        action="store_true",
        help="stop a live mode when stdin closes or receives 'stop' (used by the GUI)",
    )
    args = parser.parse_args(argv)

    cfg_path = args.config if args.config is not None else CONFIG_PATH
    cfg = Config.load(cfg_path)
    if not cfg_path.exists():
        cfg.save()
    init_console()

    frozen_shortcut = getattr(sys, "frozen", False) and len(sys.argv) == 1
    if args.gui or frozen_shortcut:
        hide_owned_console()
        from translator.gui import launch_gui

        # None means no explicit --config: the GUI may pick its default profile.
        return launch_gui(args.config)
    if args.stop_on_eof:
        watch_stdin_for_stop()

    try:
        if args.pick_caption and not (args.voice or args.voice_wav):
            return cmd_pick_caption(cfg)
        if args.pick and not (args.voice or args.voice_wav):
            return cmd_pick(cfg)
        if args.probe:
            return cmd_probe(cfg, args.save)
        if args.models:
            return cmd_models(cfg)
        if args.audio_devices:
            return cmd_audio_devices()
        if args.stt:
            return cmd_stt(cfg, args.stt, args.stt_model)
        if args.file:
            if not args.out:
                parser.error("--file requires --out")
            return cmd_file(cfg, args.file, args.out, args.target, mock=args.mock, style=args.style)
        if args.voice or args.voice_wav:
            return cmd_voice(
                cfg,
                mock=args.mock,
                target=args.target,
                seconds=args.seconds,
                device=args.voice_device,
                wav=args.voice_wav,
                stt_model=args.stt_model,
                pick=args.pick,
                no_overlay=args.no_overlay,
                style=args.style,
            )
        return cmd_run(
            cfg, mock=args.mock, target=args.target, seconds=args.seconds, no_overlay=args.no_overlay,
            style=args.style,
        )
    except AuthError as exc:
        log(f"[error] {exc}")
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
