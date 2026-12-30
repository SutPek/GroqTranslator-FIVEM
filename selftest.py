"""End-to-end self-test. No API key needed: uses the bundled mock Groq server.

    python selftest.py

Covers: config merge, hotkey parsing, OCR on a synthetic game screenshot,
Groq request/response contract (auth header, model, JSON mode, 429 retry),
persistent cache, the live pipeline threads, and the layered overlay window
(verified by comparing screen pixels before/after a render).
"""

from __future__ import annotations

import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np
from PIL import Image, ImageDraw, ImageFont

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    RESULTS.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f"  |  {detail}" if detail else ""), flush=True)
    return ok


def make_game_frame() -> Image.Image:
    img = Image.new("RGB", (960, 320), (14, 16, 22))
    draw = ImageDraw.Draw(img)
    font = ImageFont.truetype(r"C:\Windows\Fonts\segoeui.ttf", 28)
    draw.text((24, 22), "Defeat the enemy commander", font=font, fill=(238, 238, 238))
    draw.text((24, 78), "Press [E] to open the chest", font=font, fill=(238, 238, 238))
    draw.text((24, 134), "Reward: 250 gold coins", font=font, fill=(238, 238, 238))
    return img


def make_fivem_chat_frame() -> Image.Image:
    """FiveM chat box: 14 px Segoe UI on a translucent panel over a dark scene."""
    img = Image.new("RGB", (680, 150), (30, 33, 40))
    draw = ImageDraw.Draw(img, "RGBA")
    draw.rectangle([8, 4, 672, 146], fill=(0, 0, 0, 120))
    font = ImageFont.truetype(r"C:\Windows\Fonts\segoeui.ttf", 14)
    rows = [
        ("[12:31] [ID 45] Andi Saputra says:", (120, 230, 255), " Where is the mechanic?"),
        ("[12:31] * Rizky Pratama takes out a weapon.", (250, 200, 120), ""),
        ("[12:32] SERVER: Server restart in 10 minutes", (255, 230, 140), ""),
        ("[12:33] [ID 7] Sinta says:", (120, 230, 255), " Police is chasing me on the highway!"),
    ]
    y = 12
    for head, color, tail in rows:
        draw.text((20, y), head, font=font, fill=color)
        if tail:
            draw.text((20 + draw.textlength(head, font=font), y), tail, font=font, fill=(240, 240, 240))
        y += int(14 * 1.55)
    return img


def test_config() -> None:
    from translator.config import Config

    cfg = Config({"api": {"model": "test/model"}, "language": {"target": "Japanese"}})
    ok = (
        cfg.get("api.model") == "test/model"
        and cfg.get("api.base_url") == "https://api.groq.com/openai/v1"
        and cfg.get("language.target") == "Japanese"
        and cfg.get("language.source") == "auto"
        and cfg.get("translate.batch_size") == 8
    )
    check("config deep-merge keeps defaults", ok)


def test_hotkeys() -> None:
    from translator.hotkeys import parse_combo

    try:
        mods, vk = parse_combo("ctrl+alt+t")
        ok = mods == (0x11, 0x12) and vk == 0x54
        bad_rejected = False
        try:
            parse_combo("ctrl+alt+nonsense")
        except ValueError:
            bad_rejected = True
        check("hotkey combo parsing", ok and bad_rejected, f"mods={mods} vk=0x{vk:02X}")
    except Exception as exc:
        check("hotkey combo parsing", False, str(exc))


def test_ocr(frame: np.ndarray) -> None:
    from translator.ocr_engine import OcrEngine

    ocr = OcrEngine(min_score=0.45, min_length=2, merge_gap=14, skip_patterns=["^[\\s\\d:.,%/+-]+$"])
    ocr.warmup()
    result = ocr.read(frame)
    texts = [line.text for line in result.lines]
    expected = ["Defeat the enemy commander", "Press [E] to open the chest", "Reward: 250 gold coins"]
    ok = len(texts) == 3 and all(any(exp.lower() in t.lower() or t.lower() in exp.lower() for t in texts) for exp in expected)
    check("OCR reads synthetic game frame", ok, f"{result.elapsed_ms} ms, {texts}")
    if result.lines:
        ordered = sorted(result.lines, key=lambda l: l.y1)
        check("OCR boxes are ordered top-to-bottom", ordered[0].y1 < ordered[-1].y1, f"y1 {ordered[0].y1}..{ordered[-1].y1}")


def test_groq_contract() -> None:
    from translator.groq_client import GroqClient, RateLimited, parse_translations
    from translator.mock_groq import MockGroqServer

    # parser unit checks
    parsed = parse_translations('{"translations":[{"i":0,"t":"A"},{"i":1,"t":"B"}]}', 2)
    fenced = parse_translations('```json\n{"translations":[{"i":0,"t":"X"}]}\n```', 1)
    dup = parse_translations(
        '{"translations":[{"i":0,"t":"A","i":1,"t":"B","i":2,"t":"C \\"q\\""}]}', 3
    )
    check(
        "response parser (plain + fenced + repeated-key recovery)",
        parsed == ["A", "B"] and fenced == ["X"] and dup == ["A", "B", 'C "q"'],
        f"{parsed} {fenced} {dup}",
    )

    server = MockGroqServer()
    try:
        client = GroqClient(
            api_key="test-key",
            base_url=server.base_url,
            model="openai/gpt-oss-20b",
            rpm=6000,
            reasoning_effort="low",
        )
        out = client.translate_batch(["Hello", "World"], "Indonesian", "English", {"Hello": "Halo"})
        first = server.state.snapshot()[0]
        ok = (
            out == ["[ID] Hello", "[ID] World"]
            and first["authorization"] == "Bearer test-key"
            and first["model"] == "openai/gpt-oss-20b"
            and first["response_format"] == {"type": "json_object"}
            and "Glossary" in first["messages"][0]["content"]
            and "into Indonesian" in first["messages"][0]["content"]
            and "Halo" in first["messages"][0]["content"]
        )
        check("Groq request contract (auth/model/JSON mode/glossary)", ok, f"out={out}")

        styled = client.translate_batch(["Hello"], "English", "auto", style="aae")
        styled_prompt = server.state.snapshot()[-1]["messages"][0]["content"]
        plain_prompt = first["messages"][0]["content"]
        from translator.groq_client import build_system_prompt

        custom_prompt = build_system_prompt("Indonesian", "auto", None, "Pirate speak")
        style_ok = (
            styled == ["[ID] Hello"]
            and "African American English" in styled_prompt
            and "restyle it" in styled_prompt
            and "Habitual be" in styled_prompt
            and "Existential it" in styled_prompt
            and "AAE vocabulary reference" in styled_prompt
            and "ain't got no" in styled_prompt
            and "no cap" in styled_prompt
            and "Don't try me." in styled_prompt
            and "What's good, bro?" in styled_prompt
            and "Pull up to the crib." in styled_prompt
            and "opps (casual)" in styled_prompt
            and "Speaking style" not in plain_prompt
            and "AAE vocabulary reference" not in plain_prompt
            and "already in Indonesian" in plain_prompt
            and "Pirate speak" in custom_prompt
            and "AAE vocabulary reference" not in custom_prompt
        )
        check("speaking style prompt (AAE grammar + lexicon) + plain/custom untouched", style_ok)

        server.state.fail_next = 1
        rate_limited = False
        try:
            client.translate_batch(["Retry me"], "Indonesian")
        except RateLimited as exc:
            rate_limited = abs(exc.retry_after - 0.2) < 1e-6
        check("HTTP 429 honours retry-after", rate_limited)
    finally:
        server.stop()


def test_cache() -> None:
    from translator.cache import TranslationCache

    path = ROOT / "cache" / "selftest.db"
    if path.exists():
        path.unlink()
    cache = TranslationCache(path)
    cache.put("Hello there", "Indonesian", "Halo di sana", "test")
    got = cache.get("  Hello   there ", "Indonesian")
    miss = cache.get("Hello there", "Japanese")
    cache.put("Hello there", "English", "What's good", "test", style="aae")
    styled = cache.get("Hello there", "English", style="aae")
    styled_alias = cache.get("Hello there", "English", style="African American English")
    plain_miss = cache.get("Hello there", "English") is None
    cache.close()
    reopened = TranslationCache(path)
    persisted = reopened.get("Hello there", "Indonesian")
    persisted_styled = reopened.get("Hello there", "English", style="aae")
    reopened.close()

    from translator.style import STYLE_PRESETS, style_cache_key

    before = style_cache_key("aae")
    preset = STYLE_PRESETS["aae"]
    lexicon = preset["lexicon"]
    try:
        preset["lexicon"] = tuple(lexicon) + (("uji", "test", "test"),)
        edited = style_cache_key("aae")
    finally:
        preset["lexicon"] = lexicon
    auto_key_ok = (
        before.startswith("aae-")
        and before == style_cache_key("African American English")
        and edited != before
        and style_cache_key("aae") == before
        and style_cache_key("") == ""
    )
    check(
        "translation cache (normalize + persist + style key + auto invalidation)",
        got == "Halo di sana" and miss is None and persisted == "Halo di sana"
        and styled == "What's good" and styled_alias == "What's good" and plain_miss
        and persisted_styled == "What's good" and auto_key_ok,
        f"styled={styled!r} alias={styled_alias!r} plain_miss={plain_miss} "
        f"persisted={persisted_styled!r} key={before} edited={edited} auto_ok={auto_key_ok}",
    )


def test_engine(frame: np.ndarray) -> None:
    from translator.cache import TranslationCache
    from translator.config import Config
    from translator.groq_client import GroqClient
    from translator.mock_groq import MockGroqServer
    from translator.ocr_engine import OcrEngine
    from translator.pipeline import AppState, Engine

    class FakeCapture:
        def __init__(self, image: np.ndarray, bounds: dict) -> None:
            self.image = image
            self._bounds = bounds

        def bounds(self) -> dict:
            return dict(self._bounds)

        def grab(self) -> np.ndarray:
            return self.image

    bounds = {"left": 100, "top": 200, "width": frame.shape[1], "height": frame.shape[0]}
    server = MockGroqServer()
    cache_path = ROOT / "cache" / "selftest_engine.db"
    if cache_path.exists():
        cache_path.unlink()
    try:
        cfg = Config(
            {
                "translate": {"rpm": 6000, "stability_hits": 1, "batch_size": 8, "ttl": 30},
                "capture": {"fps": 20},
                "api": {"model": "openai/gpt-oss-20b"},
            }
        )
        client = GroqClient("test-key", server.base_url, "openai/gpt-oss-20b", rpm=6000)
        state = AppState(ttl=30.0)
        ocr = OcrEngine()
        engine = Engine(cfg, state, FakeCapture(frame, bounds), ocr, TranslationCache(cache_path), client, log=lambda m: None)
        engine.start()
        deadline = time.time() + 20
        while time.time() < deadline:
            with state.lock:
                lines = list(state.lines.values())
            if len(lines) >= 3 and all(line.translation for line in lines):
                break
            time.sleep(0.1)
        state.stop.set()
        engine.stop()

        with state.lock:
            lines = list(state.lines.values())
        items = state.render_items()
        ok = (
            len(lines) == 3
            and all(line.translation == f"[ID] {line.text}" for line in lines)
            and len(items) == 3
            and all(item["box"][0] >= bounds["left"] and item["box"][1] >= bounds["top"] for item in items)
            and server.state.snapshot()[0]["messages"] is not None
            and len(server.state.snapshot()) == 1  # one batched request, not three
        )
        check(
            "live pipeline (capture->OCR->batch Groq->state)",
            ok,
            f"lines={[l.translation for l in lines]} requests={len(server.state.snapshot())}",
        )
    finally:
        server.stop()


def test_ocr_slot_replacement() -> None:
    """OCR text changing in the same visual slot replaces the old tile instead of piling up."""
    from translator.ocr_engine import TextLine
    from translator.pipeline import AppState

    state = AppState(ttl=45.0, hide_after=0.25)
    first = [
        TextLine("What are you up to", 20, 90, 230, 115, 0.9),
        TextLine("right now, bro? Are you", 20, 120, 330, 145, 0.9),
    ]
    state.apply_ocr(first, 100, 200)
    state.apply_ocr(first, 100, 200)
    with state.lock:
        for line in state.lines.values():
            line.translation = "ID:" + line.text
    rendered_before = len(state.render_items())

    changed = [
        TextLine("What are you up to right now, bro? Are you free?", 20, 90, 450, 115, 0.9),
        TextLine("I just want to ask something", 20, 120, 300, 145, 0.9),
    ]
    state.apply_ocr(changed, 100, 200)
    with state.lock:
        after = {line.text: line for line in state.lines.values()}
    replaced_ok = (
        len(after) == 2
        and set(after) == {changed[0].text, changed[1].text}
        and all(line.translation is None and line.hits == 1 for line in after.values())
    )
    state.apply_ocr(changed, 100, 200)
    with state.lock:
        stabilised = sorted(line.hits for line in state.lines.values())
    pile_ok = rendered_before == 2 and state.render_items() == [] and replaced_ok and stabilised == [2, 2]
    check(
        "OCR slot replacement clears stale translations",
        pile_ok,
        f"before={rendered_before} after={sorted(after)} hits={stabilised}",
    )

    with state.lock:
        for line in state.lines.values():
            line.translation = "BARU:" + line.text
    state.apply_ocr(changed[:1], 100, 200)
    time.sleep(0.2)
    state.apply_ocr(changed[:1], 100, 200)  # line 1 is still on screen; line 2 is gone
    time.sleep(0.15)
    visible = state.render_items()
    vanish_ok = len(visible) == 1 and visible[0]["source"] == changed[0].text
    check("vanished OCR line hidden after hide_after", vanish_ok, f"visible={[v['source'] for v in visible]}")

    with state.lock:
        state.lines[changed[0].text].translation = "ID"
    state.apply_ocr([TextLine(changed[0].text + "!", 20, 90, 450, 115, 0.9)], 100, 200)
    with state.lock:
        jitter = state.lines.get(changed[0].text + "!")
    check(
        "OCR jitter keeps translated slot",
        jitter is not None and jitter.translation == "ID" and jitter.hits >= 2,
        f"state={None if jitter is None else (jitter.text, jitter.translation, jitter.hits)}",
    )


def test_single_batch_settle() -> None:
    """Lines of one OCR frame go out together as one request; stale replies are discarded."""
    import tempfile
    import threading

    from translator.cache import TranslationCache
    from translator.config import Config
    from translator.ocr_engine import TextLine
    from translator.pipeline import AppState, Engine

    class DummyCapture:
        def grab(self):
            raise RuntimeError("not used")

        def bounds(self):
            return {"left": 0, "top": 0, "width": 10, "height": 10}

    class DummyOCR:
        def read(self, frame):
            raise RuntimeError("not used")

    class FakeClient:
        model = "fake-model"
        prompt_tokens = 0
        completion_tokens = 0

        def __init__(self, gate=None):
            self.batches: list[list[str]] = []
            self.styles: list[str] = []
            self.gate = gate

        def translate_batch(self, lines, target, source="auto", glossary=None, style=""):
            self.batches.append(list(lines))
            self.styles.append(style)
            if self.gate is not None:
                self.gate.wait(5)
            return ["[ID] " + line for line in lines]

    class FailFirstClient(FakeClient):
        def translate_batch(self, lines, target, source="auto", glossary=None, style=""):
            if not self.batches:
                self.batches.append(list(lines))
                self.styles.append(style)
                if self.gate is not None:
                    self.gate.wait(5)
                raise RuntimeError("boom")
            return super().translate_batch(lines, target, source, glossary, style=style)

    tmp = Path(tempfile.gettempdir()) / "opencode"
    tmp.mkdir(parents=True, exist_ok=True)
    db1 = tmp / "selftest_settle1.db"
    db2 = tmp / "selftest_settle2.db"
    db3 = tmp / "selftest_settle3.db"
    for path in (db1, db2, db3):
        try:
            path.unlink()
        except OSError:
            pass

    cfg = Config(
        {"translate": {"stability_hits": 2, "settle_s": 0.5, "batch_size": 8, "rpm": 6000, "max_queue": 64}}
    )
    state = AppState(ttl=10.0, hide_after=2.0)
    frame = [TextLine("Line A", 0, 0, 60, 14, 0.9), TextLine("Line B", 0, 20, 60, 34, 0.9)]
    state.apply_ocr(frame, 0, 0)
    with state.lock:
        state.lines["Line A"].hits = 2  # A stabilised one frame before B
    cache = TranslationCache(db1)
    client = FakeClient()
    engine = Engine(cfg, state, DummyCapture(), DummyOCR(), cache, client, log=lambda _m: None)
    thread = threading.Thread(target=engine._translate_loop, daemon=True)
    thread.start()
    try:
        time.sleep(0.15)
        state.apply_ocr(frame, 0, 0)  # B reaches stability inside the settle window
        deadline = time.time() + 3
        while time.time() < deadline and not client.batches:
            time.sleep(0.02)
        time.sleep(0.15)
    finally:
        state.stop.set()
        thread.join(timeout=2)
        cache.close()
    with state.lock:
        translations = {k: v.translation for k, v in state.lines.items()}
    settle_ok = (
        client.batches == [["Line A", "Line B"]]
        and translations == {"Line A": "[ID] Line A", "Line B": "[ID] Line B"}
    )
    check("settle window sends one frame as one request", settle_ok, f"batches={client.batches}")

    gate = threading.Event()
    cfg2 = Config({"translate": {"stability_hits": 1, "settle_s": 0.0, "batch_size": 8, "rpm": 6000}})
    state2 = AppState(ttl=10.0, hide_after=2.0)
    cache2 = TranslationCache(db2)
    client2 = FakeClient(gate)
    engine2 = Engine(cfg2, state2, DummyCapture(), DummyOCR(), cache2, client2, log=lambda _m: None)
    thread2 = threading.Thread(target=engine2._translate_loop, daemon=True)
    thread2.start()
    try:
        state2.apply_ocr([TextLine("What are you", 0, 0, 150, 14, 0.9)], 0, 0)
        deadline = time.time() + 3
        while time.time() < deadline and not client2.batches:
            time.sleep(0.01)
        state2.apply_ocr([TextLine("What are you up to right now?", 0, 0, 260, 14, 0.9)], 0, 0)
        gate.set()
        deadline = time.time() + 3
        while time.time() < deadline and len(client2.batches) < 2:
            time.sleep(0.02)
        time.sleep(0.1)
    finally:
        state2.stop.set()
        thread2.join(timeout=2)
        cache2.close()
    with state2.lock:
        final = state2.lines.get("What are you up to right now?")
        final_translation = None if final is None else final.translation
        keys = list(state2.lines)
    stale_ok = (
        final_translation == "[ID] What are you up to right now?"
        and keys == ["What are you up to right now?"]
        and client2.batches == [["What are you"], ["What are you up to right now?"]]
    )
    check(
        "stale in-flight reply discarded after text change",
        stale_ok,
        f"batches={client2.batches} final={final_translation}",
    )

    # A failed in-flight request must release the slot even if its text changed,
    # otherwise the edited line would stay inflight and never be retried.
    gate3 = threading.Event()
    cfg3 = Config({"translate": {"stability_hits": 1, "settle_s": 0.0, "batch_size": 8, "rpm": 6000}})
    state3 = AppState(ttl=10.0, hide_after=2.0)
    cache3 = TranslationCache(db3)
    client3 = FailFirstClient(gate3)
    engine3 = Engine(cfg3, state3, DummyCapture(), DummyOCR(), cache3, client3, log=lambda _m: None)
    thread3 = threading.Thread(target=engine3._translate_loop, daemon=True)
    thread3.start()
    try:
        state3.apply_ocr([TextLine("Boom line one", 0, 0, 150, 14, 0.9)], 0, 0)
        deadline = time.time() + 3
        while time.time() < deadline and not client3.batches:
            time.sleep(0.01)
        state3.apply_ocr([TextLine("Boom line one extended", 0, 0, 300, 14, 0.9)], 0, 0)
        state3.apply_ocr([TextLine("Boom line one extended", 0, 0, 300, 14, 0.9)], 0, 0)
        gate3.set()
        deadline = time.time() + 3
        while time.time() < deadline and len(client3.batches) < 2:
            time.sleep(0.02)
        time.sleep(0.1)
    finally:
        state3.stop.set()
        thread3.join(timeout=2)
        cache3.close()
    with state3.lock:
        final3 = state3.lines.get("Boom line one extended")
        final3_state = None if final3 is None else (final3.translation, final3.inflight)
    err_ok = (
        final3_state == ("[ID] Boom line one extended", False)
        and client3.batches == [["Boom line one"], ["Boom line one extended"]]
    )
    check(
        "failed in-flight request releases edited slot",
        err_ok,
        f"batches={client3.batches} final={final3_state}",
    )

    # Speaking style from config reaches the client and is part of the cache key.
    db4 = tmp / "selftest_settle4.db"
    try:
        db4.unlink()
    except OSError:
        pass
    cfg4 = Config(
        {
            "language": {"target": "English", "style": "aae"},
            "translate": {"stability_hits": 1, "settle_s": 0.0, "batch_size": 8, "rpm": 6000},
        }
    )
    state4 = AppState(ttl=10.0, hide_after=2.0)
    cache4 = TranslationCache(db4)
    client4 = FakeClient()
    engine4 = Engine(cfg4, state4, DummyCapture(), DummyOCR(), cache4, client4, log=lambda _m: None)
    thread4 = threading.Thread(target=engine4._translate_loop, daemon=True)
    thread4.start()
    try:
        state4.apply_ocr([TextLine("She is working late", 0, 0, 200, 14, 0.9)], 0, 0)
        deadline = time.time() + 3
        while time.time() < deadline and not client4.batches:
            time.sleep(0.01)
        time.sleep(0.05)
    finally:
        state4.stop.set()
        thread4.join(timeout=2)
        cache4.close()
    reopened4 = TranslationCache(db4)
    styled_cached = reopened4.get("She is working late", "English", "aae")
    plain_absent = reopened4.get("She is working late", "English") is None
    reopened4.close()
    style_ok = (
        client4.styles == ["aae"]
        and styled_cached == "[ID] She is working late"
        and plain_absent
    )
    check(
        "speaking style reaches client and cache key",
        style_ok,
        f"styles={client4.styles} cached={styled_cached!r} plain_absent={plain_absent}",
    )


def test_fivem_preset() -> None:
    """The FiveM preset must actually read 14 px chat and translate it in one batch."""
    from translator.cache import TranslationCache
    from translator.config import Config
    from translator.groq_client import GroqClient
    from translator.mock_groq import MockGroqServer
    from translator.ocr_engine import OcrEngine
    from translator.pipeline import AppState, Engine

    path = ROOT / "config.fivem.json"
    cfg = Config.load(path)
    tuned = (
        path.is_file()
        and abs(float(cfg.get("translate.ttl")) - 4.0) < 1e-6
        and cfg.get("overlay.mode") == "replace"
        and float(cfg.get("capture.fps")) >= 3.0
        and float(cfg.get("ocr.min_score")) >= 0.5
    )
    check("FiveM preset (ttl 4s, replace overlay, 3 fps)", tuned,
          f"ttl={cfg.get('translate.ttl')} mode={cfg.get('overlay.mode')} fps={cfg.get('capture.fps')}")

    frame = np.asarray(make_fivem_chat_frame())[:, :, ::-1].copy()
    ocr = OcrEngine(
        min_score=float(cfg.get("ocr.min_score", 0.6)),
        min_length=int(cfg.get("ocr.min_length", 3)),
        merge_gap=int(cfg.get("ocr.merge_gap", 10)),
        skip_patterns=list(cfg.get("ocr.skip_patterns") or []),
        det_limit_side_len=int(cfg.get("ocr.det_limit_side_len", 1280)),
        det_limit_type=str(cfg.get("ocr.det_limit_type", "max")),
    )
    ocr.warmup()
    read = ocr.read(frame)
    texts = [line.text for line in read.lines]
    chat_ok = (
        len(texts) == 4
        and any("mechanic" in t for t in texts)
        and any("weapon" in t for t in texts)
        and any("restart" in t for t in texts)
        and any("highway" in t for t in texts)
    )
    check("FiveM chat frame read at 14 px", chat_ok, f"{read.elapsed_ms} ms, {texts}")

    class FakeCapture:
        def __init__(self, image: np.ndarray, bounds: dict) -> None:
            self.image = image
            self._bounds = bounds

        def bounds(self) -> dict:
            return dict(self._bounds)

        def grab(self) -> np.ndarray:
            return self.image

    bounds = {"left": 40, "top": 700, "width": frame.shape[1], "height": frame.shape[0]}
    server = MockGroqServer()
    cache_path = ROOT / "cache" / "selftest_fivem.db"
    if cache_path.exists():
        cache_path.unlink()
    try:
        cfg.set("translate.rpm", 6000)
        cfg.set("translate.stability_hits", 1)
        cfg.set("capture.fps", 20)
        client = GroqClient("test-key", server.base_url, str(cfg.get("api.model")), rpm=6000)
        state = AppState(ttl=float(cfg.get("translate.ttl", 4.0)))
        engine = Engine(cfg, state, FakeCapture(frame, bounds), ocr, TranslationCache(cache_path), client,
                        log=lambda m: None)
        engine.start()
        deadline = time.time() + 20
        while time.time() < deadline:
            with state.lock:
                lines = list(state.lines.values())
            if len(lines) >= 4 and all(line.translation for line in lines):
                break
            time.sleep(0.1)
        state.stop.set()
        engine.stop()
        with state.lock:
            lines = list(state.lines.values())
        items = state.render_items()
        ok = (
            len(lines) == 4
            and all(line.translation == f"[ID] {line.text}" for line in lines)
            and len(items) == 4
            and all(item["box"][1] >= bounds["top"] for item in items)
            and len(server.state.snapshot()) == 1
        )
        check("FiveM chat translated in one batch", ok,
              f"lines={len(lines)} requests={len(server.state.snapshot())}")
    finally:
        server.stop()


def test_voice_segmenter() -> None:
    """The energy VAD must split utterances and ignore silence / cap long audio."""
    from translator.voice import Segmenter

    sr = 16000

    def tone(seconds: float, amp: float = 0.2, freq: float = 220.0) -> np.ndarray:
        t = np.arange(int(seconds * sr), dtype=np.float32) / sr
        return (amp * np.sin(2 * np.pi * freq * t)).astype(np.float32)

    def feed(segmenter: Segmenter, audio: np.ndarray, chunk: int = 1600) -> list[np.ndarray]:
        out: list[np.ndarray] = []
        for start in range(0, len(audio), chunk):
            out.extend(segmenter.push(audio[start : start + chunk]))
        out.extend(segmenter.flush())
        return out

    speech = np.concatenate(
        [
            np.zeros(int(1.0 * sr), dtype=np.float32),
            tone(1.2),
            np.zeros(int(1.2 * sr), dtype=np.float32),
            tone(0.6),
            np.zeros(int(1.2 * sr), dtype=np.float32),
        ]
    )
    segments = feed(Segmenter(samplerate=sr), speech)
    durations = [len(s) / sr for s in segments]
    split_ok = len(segments) == 2 and 0.5 <= durations[0] <= 2.0 and 0.4 <= durations[1] <= 1.2
    check("voice VAD splits two utterances", split_ok, f"{len(segments)} segments, {[round(d, 2) for d in durations]}")

    quiet = feed(Segmenter(samplerate=sr), np.zeros(int(2.5 * sr), dtype=np.float32))
    check("voice VAD ignores silence", len(quiet) == 0, f"{len(quiet)} segments")

    capped = feed(Segmenter(samplerate=sr, max_segment_s=2.0), tone(5.0))
    check("voice VAD caps long audio", len(capped) >= 2, f"{len(capped)} segments, {round(sum(len(s) for s in capped) / sr, 2)}s")


def test_voice_caption_region() -> None:
    """A picked rectangle must become the saved caption area, clamped to the screen."""
    from translator.config import Config
    from translator.voice import caption_box_from_region, resolve_caption_box

    cfg = Config({"voice": {"caption_box": None}})
    box = caption_box_from_region(
        cfg, {"left": 100, "top": 200, "width": 700, "height": 300}, screen_w=1920, screen_h=1080
    )
    tiny = caption_box_from_region(
        cfg, {"left": 10, "top": 10, "width": 50, "height": 50}, screen_w=1920, screen_h=1080
    )
    clamped = caption_box_from_region(
        cfg, {"left": 1800, "top": 2000, "width": 700, "height": 120}, screen_w=1920, screen_h=1080
    )
    ok = (
        box == (100, 200, 800, 200)
        and resolve_caption_box(cfg) == clamped
        and tiny is None
        and clamped == (1220, 1020, 1920, 1020)
        and cfg.get("voice.caption_box") == {"left": 1220, "top": 1020, "width": 700}
    )
    check(
        "voice caption area from picked region",
        ok,
        f"box={box} clamped={clamped} tiny={tiny}",
    )


def test_manual_text() -> None:
    """Manual (typed/pasted) text translation helpers: line splitting, batching, errors."""
    from translator.groq_client import GroqClient, RateLimited
    from translator.gui.text_translate import describe_error, split_text_lines, translate_lines
    from translator.mock_groq import MockGroqServer

    lines = split_text_lines("  Halo dunia  \r\n\r\n  Apa kabar?  \n")
    split_ok = lines == ["Halo dunia", "Apa kabar?"] and split_text_lines("   ") == []
    server = MockGroqServer()
    try:
        client = GroqClient("test-key", server.base_url, "openai/gpt-oss-20b", rpm=0)
        source = [f"Baris {i}" for i in range(9)]
        out = translate_lines(client, source, target="English", source="auto", glossary={"Baris": "Line"}, batch_size=4)
        requests = server.state.snapshot()
        req_ok = (
            len(out) == 9
            and out[0] == "[ID] Baris 0"
            and out[-1] == "[ID] Baris 8"
            and len(requests) == 3
            and all("into English" in req["messages"][0]["content"] for req in requests)
            and all("Line" in req["messages"][0]["content"] for req in requests)
        )
        styled_out = translate_lines(client, ["Halo"], target="English", style="aae")
        styled_prompt = server.state.snapshot()[-1]["messages"][0]["content"]
        style_ok = styled_out == ["[ID] Halo"] and "African American English" in styled_prompt
        rate_text = describe_error(RateLimited("rate limited", 0.3))
        check(
            "manual text translation helpers (split + batching + style)",
            split_ok and req_ok and style_ok and "429" in rate_text and "1 dtk" in rate_text,
            f"lines={lines} out={len(out)} requests={len(requests)} style={style_ok} rate={rate_text!r}",
        )
    finally:
        server.stop()


def test_gui_smoke() -> None:
    """The Tkinter control panel builds its pages from a temp config and saves form edits."""
    import json
    import tempfile

    tmp = Path(tempfile.gettempdir()) / "opencode"
    tmp.mkdir(parents=True, exist_ok=True)
    cfg_path = tmp / "selftest_gui_config.json"
    fivem_path = tmp / "selftest_gui_fivem.json"
    cfg_path.write_text(
        json.dumps({"language": {"target": "Indonesian"}, "api": {"api_key": ""}}, indent=2),
        encoding="utf-8",
    )
    app = None
    try:
        from translator.gui.app import TranslatorApp

        app = TranslatorApp(cfg_path)
        app.withdraw()
        app.update()
        pages_ok = set(app.pages) == {"dashboard", "settings", "log", "help"} and app.profile == "Default"
        app.show_page("settings")
        app.settings.vars["overlay.font_size"].set("22")
        app.settings.vars["language.target"].set("Javanese")
        app.settings.vars["language.style"].set("aae")
        dirty_ok = app.settings.dirty is True
        saved = app.settings.save(show_toast=False)
        disk = json.loads(cfg_path.read_text(encoding="utf-8"))
        app.settings.vars["hotkeys.region"].set("ctrl+alt+nonsense")
        _, err = app.settings._collect()
        app.settings.vars["hotkeys.region"].set("ctrl+alt+r")
        app.settings.reload()
        ok = (
            pages_ok
            and dirty_ok
            and saved
            and disk["overlay"]["font_size"] == 22
            and disk["language"]["target"] == "Javanese"
            and disk["language"]["style"] == "aae"
            and bool(err)
            and not app.settings.dirty
        )
        check(
            "GUI control panel builds + saves settings",
            ok,
            f"pages={sorted(app.pages)} saved={saved} dirty={dirty_ok} bad_rejected={bool(err)} clean={not app.settings.dirty}",
        )

        # Always-on-top: enabled by default, pin button toggles + persists it,
        # and the Settings form toggle mirrors it without becoming dirty.
        top_default = (
            bool(app.attributes("-topmost"))
            and app.cfg.get("gui.always_on_top") is True
            and app.btn_pin._kind == "accent"
        )
        app.toggle_always_on_top()
        disk_off = json.loads(cfg_path.read_text(encoding="utf-8")).get("gui", {}).get("always_on_top")
        top_off = (
            not bool(app.attributes("-topmost"))
            and app.cfg.get("gui.always_on_top") is False
            and app.btn_pin._kind == "plain"
            and disk_off is False
            and app.settings.vars["gui.always_on_top"].get() is False
            and not app.settings.dirty
        )
        app.toggle_always_on_top()
        top_on = bool(app.attributes("-topmost")) and app.cfg.get("gui.always_on_top") is True and app.btn_pin._kind == "accent"
        check(
            "GUI window always-on-top toggle",
            top_default and top_off and top_on,
            f"default={top_default} off={top_off} on={top_on} disk_off={disk_off}",
        )

        ocr_gi = app.dash.ocr_card.grid_info()
        voice_gi = app.dash.voice_card.grid_info()
        stacked_ok = (
            int(ocr_gi["row"]) == 0
            and int(voice_gi["row"]) == 1
            and int(ocr_gi["column"]) == 0
            and int(voice_gi["column"]) == 0
            and app.dash.ocr_card.master is app.dash.voice_card.master
        )
        check(
            "GUI voice card stacked below OCR card",
            stacked_ok,
            f"ocr_row={ocr_gi['row']} voice_row={voice_gi['row']} same_column={app.dash.ocr_card.master is app.dash.voice_card.master}",
        )

        tr_items = [
            {"text": "Halo dunia", "source": "Hello world"},
            {"text": "Apa kabar?", "source": "How are you?"},
        ]
        app._on_line("ocr", None, "[tr] " + json.dumps(tr_items, ensure_ascii=False))
        app.update()
        hover = app.dash.ocr_tr_text.get("1.0", "end-1c")
        box_ok = (
            app.dash.ocr_tr_var.get() == "Halo dunia\nApa kabar?"
            and hover.rstrip("\n") == "Halo dunia\nApa kabar?"
            and "\n\n" not in hover
            and app.dash.ocr_tr_count_var.get() == "2 baris"
            and app.dash.ocr_tr_text.cget("height") == 4
        )
        app.copy_ocr_translations()
        clip_ok = app.clipboard_get() == "Halo dunia\nApa kabar?"
        h_small = app.dash.ocr_tr_box.winfo_reqheight()
        many = [{"text": f"Baris terjemahan {i}", "source": f"Line {i}"} for i in range(12)]
        app.dash.apply_ocr_translations(many)
        app.update()
        h_many = app.dash.ocr_tr_box.winfo_reqheight()
        many_ok = (
            h_small == h_many
            and app.dash.ocr_tr_count_var.get() == "12 baris"
            and app.dash.ocr_tr_text.get("1.0", "end-1c").count("Baris terjemahan ") == 12
        )
        app._on_line("ocr", None, "[tr] []")
        empty_ok = (
            "Belum ada terjemahan" in app.dash.ocr_tr_var.get()
            and "Belum ada terjemahan" in app.dash.ocr_tr_text.get("1.0", "end-1c")
            and app.dash.ocr_tr_count_var.get() == "0 baris"
        )
        args_ok = (
            "--no-overlay" in app._mode_args("ocr")
            and "--no-overlay" in app._mode_args("voice")
            and "--voice" in app._mode_args("voice")
        )
        no_raw_log = not any('"source"' in line and "Halo dunia" in line for line in app.log_page._plain)
        check(
            "GUI OCR translation box receives streamed results",
            box_ok and clip_ok and many_ok and empty_ok and args_ok and no_raw_log,
            f"box={box_ok} clip={clip_ok} fixed_height={many_ok} empty={empty_ok} args={args_ok} clean_log={no_raw_log}",
        )

        # Voice caption box test
        tv_items = [
            {"text": "Halo", "source": "Hello"},
            {"text": "Apa kabar?", "source": "How are you?"},
        ]
        app._on_line("voice", None, "[tv] " + json.dumps(tv_items, ensure_ascii=False))
        app.update()
        caption_ok = app.dash.caption_value_var.get() == "Apa kabar?"
        vtr_ok = (
            "\n\n".join(app.dash.vtr_translation_texts) == "[Hello] → Halo\n\n[How are you?] → Apa kabar?"
            and app.dash.vtr_count_var.get() == "2 baris"
            and app.dash.vtr_text.cget("height") == 3
        )
        app.copy_voice_translations()
        vclip_ok = app.clipboard_get() == "[Hello] → Halo\n\n[How are you?] → Apa kabar?"
        app._on_line("voice", None, "[tv] []")
        app.update()
        vempty_ok = (
            "Belum ada terjemahan" in app.dash.vtr_text.get("1.0", "end-1c")
            and app.dash.vtr_count_var.get() == "0 baris"
            and len(app.dash.vtr_translation_texts) == 0
        )
        check(
            "GUI voice caption box receives streamed results",
            caption_ok and vtr_ok and vclip_ok and vempty_ok,
            f"caption={caption_ok} vtr={vtr_ok} vclip={vclip_ok} vempty={vempty_ok}",
        )

        # Mode buttons auto-select their profile: OCR -> Default, voice -> FiveM.
        base_cfg = {
            "api": {"api_key": "gsk_test_key", "model": "openai/gpt-oss-20b"},
            "language": {"target": "Indonesian"},
            "capture": {"region": {"left": 10, "top": 20, "width": 300, "height": 120}},
            "voice": {"caption_box": {"left": 0, "top": 300, "width": 260}},
        }
        cfg_path.write_text(json.dumps(base_cfg), encoding="utf-8")
        fivem_path.write_text(
            json.dumps({**base_cfg, "language": {"target": "Javanese"}}), encoding="utf-8"
        )
        app.profile_paths["FiveM"] = fivem_path
        started: list[tuple[str, str, str]] = []
        original_start_child = app._start_child_mode

        def fake_start_child(mode: str) -> None:
            started.append((mode, app.profile, app.cfg_path.name))
            app.mode = mode
            app.stopping = False
            app.dash.prepare_mode(mode)
            app._refresh_all()

        app._start_child_mode = fake_start_child
        try:
            app.switch_profile("FiveM")
            fivem_switch_ok = app.profile == "FiveM" and app.cfg_path == fivem_path

            app.start_mode("ocr")
            ocr_auto_ok = (
                app.profile == "Default"
                and app.cfg_path == cfg_path
                and started[-1] == ("ocr", "Default", "selftest_gui_config.json")
            )
            app.mode = None
            app.stopping = False

            app.start_mode("voice")
            voice_auto_ok = (
                app.profile == "FiveM"
                and app.cfg_path == fivem_path
                and started[-1] == ("voice", "FiveM", "selftest_gui_fivem.json")
            )
            app.mode = None
            app.stopping = False

            # Unsaved form edits must stay with the profile they were typed into.
            app.settings.vars["language.target"].set("German")
            dirty_before_switch = app.settings.dirty is True
            app.start_mode("ocr")
            app.mode = None
            app.stopping = False
            dirty_saved_ok = (
                dirty_before_switch
                and json.loads(fivem_path.read_text(encoding="utf-8"))["language"]["target"] == "German"
                and json.loads(cfg_path.read_text(encoding="utf-8"))["language"]["target"] == "Indonesian"
                and app.profile == "Default"
            )
            auto_log_ok = any("dipilih otomatis untuk mode OCR" in line for line in app.log_page._plain)
            ui_sync_ok = (
                app.profile_buttons["Default"]._kind == "accent"
                and app.profile_buttons["FiveM"]._kind == "plain"
                and "selftest_gui_config.json" in app.config_label_var.get()
            )
            check(
                "GUI mode buttons auto-select their profile (OCR=Default, voice=FiveM)",
                fivem_switch_ok and ocr_auto_ok and voice_auto_ok and dirty_saved_ok and auto_log_ok and ui_sync_ok,
                f"switch={fivem_switch_ok} ocr={ocr_auto_ok} voice={voice_auto_ok} "
                f"dirty_saved={dirty_saved_ok} log={auto_log_ok} ui={ui_sync_ok}",
            )
        finally:
            app._start_child_mode = original_start_child

        # Manual text translation in the OCR box: pasted/typed text is sent to Groq
        # in the background and the box shows the target-language result.
        import os as _os
        from translator.gui import app as app_module
        from translator.gui.clipboard_watch import read_clipboard_text, set_clipboard_text
        from translator.mock_groq import MockGroqServer

        mock = MockGroqServer()
        saved_env_key = _os.environ.pop("GROQ_API_KEY", None)
        real_foreground_is_self = app_module.foreground_is_self
        app_module.foreground_is_self = lambda: False  # the withdrawn test window is never "self"
        try:
            manual_cfg = {
                "api": {"api_key": "test-key", "model": "openai/gpt-oss-20b", "base_url": mock.base_url},
                "language": {"target": "English", "source": "auto", "glossary": {"Halo": "Hello"}},
                "translate": {"batch_size": 8},
            }
            cfg_path.write_text(json.dumps(manual_cfg), encoding="utf-8")
            app._activate_profile("Default")
            # Pause the clipboard watcher while the manual paste cases drive the Tk clipboard.
            app._apply_auto_clipboard(False)
            placeholder = app.dash.ocr_tr_text.get("1.0", "end-1c")
            idle_ok = (
                app.dash.ocr_tr_text.cget("state") == "normal"
                and "Tempel teks" in placeholder
                and "English" in placeholder
            )

            def wait_manual(timeout: float = 8.0) -> bool:
                deadline = time.time() + timeout
                while time.time() < deadline:
                    app.update()
                    if not app._manual_busy:
                        return True
                    time.sleep(0.02)
                return not app._manual_busy

            # Paste (Ctrl+V handler) replaces the box with the translated text.
            set_clipboard_text("Halo dunia\r\nApa kabar?")
            app.update()
            trigger = app.dash._on_ocr_paste()
            wait_manual()
            pasted_text = app.dash.ocr_tr_text.get("1.0", "end-1c").rstrip("\n")
            pasted_ok = (
                trigger == "break"
                and pasted_text == "[ID] Halo dunia\n[ID] Apa kabar?"
                and app.dash.ocr_tr_var.get() == pasted_text
                and app.dash.ocr_tr_count_var.get() == "2 baris"
                and app.dash.ocr_tr_text.cget("state") == "normal"
            )
            reqs = mock.state.snapshot()
            req_ok = (
                len(reqs) >= 1
                and reqs[-1]["authorization"] == "Bearer test-key"
                and "into English" in reqs[-1]["messages"][0]["content"]
                and "Hello" in reqs[-1]["messages"][0]["content"]
                and json.loads(reqs[-1]["messages"][-1]["content"])["lines"] == ["Halo dunia", "Apa kabar?"]
            )
            app.copy_ocr_translations()
            app.update()
            copy_ok = read_clipboard_text().replace("\r\n", "\n") == "[ID] Halo dunia\n[ID] Apa kabar?"

            # Typing a fresh text after the placeholder cleared + "Terjemahkan" button path.
            app.dash.apply_ocr_translations([])
            app.dash._on_ocr_focus_in()
            focus_cleared = app.dash.ocr_tr_text.get("1.0", "end-1c") == "" and app.dash._ocr_placeholder is False
            app.dash.ocr_tr_text.insert("1.0", "Selamat pagi")
            app.dash._on_ocr_focus_out()
            app.dash.translate_ocr_editor()
            wait_manual()
            typed_ok = (
                focus_cleared
                and app.dash.ocr_translation_texts == ["[ID] Selamat pagi"]
                and app.dash.ocr_tr_text.get("1.0", "end-1c").rstrip("\n") == "[ID] Selamat pagi"
                and app.dash.ocr_tr_text.cget("state") == "normal"
            )

            # While OCR mode runs the box is read-only and manual requests are rejected.
            app.mode = "ocr"
            app.dash.prepare_mode("ocr")
            app._refresh_all()
            locked_ok = (
                app.dash.ocr_tr_text.cget("state") == "disabled"
                and not app.dash.btn_translate_ocr._enabled
                and app.manual_translate("Halo") is False
            )
            app.mode = None
            app._refresh_all()
            unlocked_ok = (
                app.dash.ocr_tr_text.cget("state") == "normal"
                and app.dash.btn_translate_ocr._enabled
                and "Tempel teks" in app.dash.ocr_tr_text.get("1.0", "end-1c")
            )
            check(
                "GUI OCR box paste/type manual translation",
                idle_ok and pasted_ok and req_ok and copy_ok and typed_ok and locked_ok and unlocked_ok,
                f"idle={idle_ok} pasted={pasted_ok} req={req_ok} copy={copy_ok} typed={typed_ok} "
                f"locked={locked_ok} unlocked={unlocked_ok}",
            )

            # Auto Ctrl+C: a copy made in another app is translated automatically and the
            # result replaces the clipboard so a Ctrl+V there pastes the translation.
            app._apply_auto_clipboard(True)
            set_clipboard_text("Halo dari Notepad\r\nApa kabar?")
            app._poll_clipboard()
            auto_started = app._manual_busy and app._manual_origin == "clipboard"
            wait_manual()
            app.update()
            copied_back = read_clipboard_text().replace("\r\n", "\n").strip()
            auto_ok = (
                auto_started
                and copied_back == "[ID] Halo dari Notepad\n[ID] Apa kabar?"
                and app.dash.ocr_tr_text.get("1.0", "end-1c").rstrip("\n") == copied_back
                and app.dash.ocr_tr_count_var.get() == "2 baris"
                and "Clipboard diterjemahkan" in app.footer_var.get()
                and "Ctrl+V" in app.footer_var.get()
            )
            # The watcher must never re-translate the result it wrote to the clipboard.
            before_reqs = len(mock.state.snapshot())
            for _ in range(3):
                app.update()
                app._poll_clipboard()
            self_loop_ok = not app._manual_busy and len(mock.state.snapshot()) == before_reqs

            # Toggle off: a new copy is left untouched and nothing is requested.
            app.toggle_auto_clipboard()
            toggle_off_ok = (
                app.cfg.get("gui.auto_translate_clipboard") is False
                and json.loads(cfg_path.read_text(encoding="utf-8"))["gui"]["auto_translate_clipboard"] is False
                and app.settings.vars["gui.auto_translate_clipboard"].get() is False
                and app.dash.btn_auto_clip._kind == "ghost"
                and "nonaktif" in app.dash.ocr_hint_var.get()
            )
            set_clipboard_text("Teks saat auto mati")
            app._poll_clipboard()
            app.update()
            toggle_off_ok = toggle_off_ok and not app._manual_busy and read_clipboard_text() == "Teks saat auto mati"

            # Toggle on again; while OCR mode owns the box, copies are ignored.
            app.toggle_auto_clipboard()
            toggle_on_ok = (
                app.cfg.get("gui.auto_translate_clipboard") is True
                and app.settings.vars["gui.auto_translate_clipboard"].get() is True
                and app.dash.btn_auto_clip._kind == "soft"
                and "aktif" in app.dash.ocr_hint_var.get()
            )
            app.mode = "ocr"
            app.dash.prepare_mode("ocr")
            app._refresh_all()
            set_clipboard_text("Disalin saat OCR jalan")
            app._poll_clipboard()
            app.update()
            ocr_skip_ok = not app._manual_busy and read_clipboard_text() == "Disalin saat OCR jalan"
            app.mode = None
            app.dash.prepare_mode(None)
            app._refresh_all()
            check(
                "GUI auto Ctrl+C clipboard translation",
                auto_ok and self_loop_ok and toggle_off_ok and toggle_on_ok and ocr_skip_ok,
                f"auto={auto_ok} noloop={self_loop_ok} off={toggle_off_ok} on={toggle_on_ok} ocr={ocr_skip_ok} "
                f"copied_back={copied_back!r} toast={app.footer_var.get()!r}",
            )

            # Missing API key: source text stays in the box for retry, the clipboard is
            # not overwritten, and a toast explains why.
            cfg_path.write_text(
                json.dumps({"api": {"api_key": "", "base_url": mock.base_url}, "language": {"target": "English"}}),
                encoding="utf-8",
            )
            app._activate_profile("Default")
            started_missing = app.manual_translate("Halo semuanya")
            nokey_ok = (
                not started_missing
                and not app._manual_busy
                and app.dash.ocr_tr_text.get("1.0", "end-1c") == "Halo semuanya"
                and "API key" in app.footer_var.get()
            )
            set_clipboard_text("Halo dari clipboard")
            app._poll_clipboard()
            app.update()
            nokey_clipboard_ok = (
                not app._manual_busy
                and read_clipboard_text() == "Halo dari clipboard"
                and app.dash.ocr_tr_text.get("1.0", "end-1c") == "Halo dari clipboard"
                and "API key" in app.footer_var.get()
            )
            check(
                "GUI missing API key keeps source + clipboard",
                nokey_ok and nokey_clipboard_ok,
                f"manual={nokey_ok} clipboard={nokey_clipboard_ok} toast={app.footer_var.get()!r}",
            )
        finally:
            app_module.foreground_is_self = real_foreground_is_self
            mock.stop()
            if saved_env_key is not None:
                _os.environ["GROQ_API_KEY"] = saved_env_key

        # Removed UI: the direct/alt OCR columns must not exist anymore.
        removed_ok = (
            not hasattr(app.dash, "direct_tr_text")
            and not hasattr(app.dash, "alt_tr_text")
            and not hasattr(app, "copy_direct_translations")
            and not hasattr(app, "copy_alt_translations")
        )
        check("GUI OCR direct/alt columns removed", removed_ok, f"removed={removed_ok}")
    except Exception as exc:
        import traceback as _traceback
        _traceback.print_exc()
        check("GUI control panel builds + saves settings", False, f"{type(exc).__name__}: {exc}")
    finally:
        if app is not None:
            try:
                app._closing = True
                app.destroy()
            except Exception:
                pass
        try:
            cfg_path.unlink()
        except OSError:
            pass
        try:
            fivem_path.unlink()
        except OSError:
            pass


def test_voice_pipeline() -> None:
    """WAV -> VAD -> fake STT -> mock Groq -> stacked caption state."""
    from translator.cache import TranslationCache
    from translator.config import Config
    from translator.groq_client import GroqClient
    from translator.mock_groq import MockGroqServer
    from translator.stt import Transcript
    from translator.voice import VoiceEngine, VoiceState, WavFileAudio

    sample = ROOT / "samples" / "voice_sample.wav"
    if not sample.is_file():
        check("voice pipeline (WAV -> STT -> Groq -> captions)", False, f"missing {sample}")
        return

    class FakeTranscriber:
        def __init__(self) -> None:
            self.calls = 0
            self.seconds = 0.0

        def transcribe(self, audio: np.ndarray) -> Transcript:
            self.calls += 1
            self.seconds += len(audio) / 16000.0
            return Transcript(
                text="Hey man, the police are chasing me on the highway.",
                language="en",
                language_probability=1.0,
                duration=len(audio) / 16000.0,
                elapsed_ms=1,
                segments=1,
            )

    cfg = Config.load(ROOT / "config.json")
    server = MockGroqServer()
    cache_path = ROOT / "cache" / "selftest_voice.db"
    if cache_path.exists():
        cache_path.unlink()
    try:
        client = GroqClient("test-key", server.base_url, str(cfg.get("api.model")), rpm=6000)
        audio = WavFileAudio(sample, realtime=False)
        state = VoiceState(ttl=30.0, max_captions=4, box=(100, 100, 700, 100), gap=6)
        fake = FakeTranscriber()
        engine = VoiceEngine(cfg, state, audio, fake, TranslationCache(cache_path), client, log=lambda _m: None)
        engine.start()
        deadline = time.time() + 15
        while time.time() < deadline and state.translated_count() < 2:
            time.sleep(0.05)
        engine.stop()
        items = state.render_items()
        with state.lock:
            captions = list(state.captions)
        requests = server.state.snapshot()
        voice_prompt = bool(requests) and "voice chat" in str(requests[0]["messages"][0]["content"])
        expected = "[ID] Hey man, the police are chasing me on the highway."
        ok = (
            len(captions) == 2
            and all(c.translation == expected for c in captions)
            and len(items) == 2
            and all(item["anchor"] == "topleft" and item["stack"] is True for item in items)
            and all(item["box"][:2] == (100, 100) for item in items)
            and len(requests) >= 1
            and voice_prompt
            and fake.calls == 2
        )
        check(
            "voice pipeline (WAV -> VAD -> STT -> Groq -> captions)",
            ok,
            f"captions={len(captions)} calls={fake.calls} requests={len(requests)} voice_prompt={voice_prompt}",
        )
    finally:
        server.stop()


def test_voice_stt() -> None:
    """Real faster-whisper transcription of the shipped speech sample."""
    from translator.stt import WhisperTranscriber

    sample = ROOT / "samples" / "voice_sample.wav"
    if not sample.is_file():
        check("voice STT (faster-whisper base)", False, f"missing {sample}")
        return
    try:
        transcriber = WhisperTranscriber(model="base", language="en")
        transcriber.warmup()
        result = transcriber.transcribe_file(sample)
    except Exception as exc:
        check("voice STT (faster-whisper base)", False, f"{type(exc).__name__}: {exc}")
        return
    reference = "Hey man, the police are chasing me on the highway. I need a ride to Legion Square right now."
    ref = re.findall(r"[a-z0-9']+", reference.lower())
    hyp = re.findall(r"[a-z0-9']+", result.text.lower())
    dp = [[0] * (len(hyp) + 1) for _ in range(len(ref) + 1)]
    for i in range(len(ref) + 1):
        dp[i][0] = i
    for j in range(len(hyp) + 1):
        dp[0][j] = j
    for i in range(1, len(ref) + 1):
        for j in range(1, len(hyp) + 1):
            cost = 0 if ref[i - 1] == hyp[j - 1] else 1
            dp[i][j] = min(dp[i - 1][j] + 1, dp[i][j - 1] + 1, dp[i - 1][j - 1] + cost)
    word_error = dp[-1][-1] / max(1, len(ref))
    check(
        "voice STT (faster-whisper base, 6.8s sample)",
        word_error <= 0.15 and result.language == "en",
        f"WER={word_error:.3f} {result.elapsed_ms} ms lang={result.language} | {result.text[:70]}",
    )


def test_overlay() -> None:
    try:
        import mss
        from translator.config import Config
        from translator.overlay import OverlayWindow, enable_dpi_awareness, virtual_screen
    except Exception as exc:
        check("overlay window render", False, f"import failed: {exc}")
        return

    enable_dpi_awareness()
    vx, vy, vw, vh = virtual_screen()
    cfg = Config()
    overlay = OverlayWindow(cfg)
    try:
        overlay.create()
        rect = {"left": vx + 200, "top": vy + 200, "width": 900, "height": 260}
        items = [
            {"text": "Kalahkan komandan musuh — ini teks terjemahan uji coba", "box": (vx + 220, vy + 220, vx + 840, vy + 260)},
            {"text": "Tekan [E] untuk membuka peti", "box": (vx + 220, vy + 330, vx + 700, vy + 370)},
        ]
        with mss.mss() as sct:
            before = np.frombuffer(sct.grab(rect).bgra, np.uint8).astype(np.int16).copy()
            overlay.render(items)
            time.sleep(0.25)
            after = np.frombuffer(sct.grab(rect).bgra, np.uint8).astype(np.int16)
        diff = float(np.abs(after - before).mean())
        visible_ok = bool(overlay.hwnd) and overlay.render_count >= 1 and diff > 0.5
        check("overlay window render (screen pixels changed)", visible_ok, f"diff={diff:.2f} renders={overlay.render_count}")

        stacked = [
            {"text": "[SUARA] Hey man, the police are chasing me on the highway.", "box": (vx + 420, vy + 470, vx + 1080, vy + 470),
             "anchor": "topleft", "stack": True, "gap": 6},
            {"text": "[SUARA] Aku butuh tumpangan ke Legion Square sekarang.", "box": (vx + 420, vy + 470, vx + 1080, vy + 470),
             "anchor": "topleft", "stack": True, "gap": 6},
        ]
        overlay.render(stacked)
        time.sleep(0.25)
        alpha_rows = np.where(np.asarray(overlay._base)[:, :, 3].any(axis=1))[0]
        runs = 0
        previous = None
        for row in alpha_rows:
            if previous is None or int(row) - int(previous) > 1:
                runs += 1
            previous = row
        check("overlay stacks voice captions", runs == 2, f"{runs} tile(s) in {len(alpha_rows)} rows")

        colliding = [
            {"text": "Apa yang kamu lakukan sekarang, bro? Apakah kamu sedang merampok atau hanya bersantai malam ini?",
             "box": (vx + 60, vy + 60, vx + 290, vy + 85)},
            {"text": "Sekarang, bro? Apakah kamu sedang merampok atau hanya bersantai malam ini?",
             "box": (vx + 60, vy + 90, vx + 390, vy + 115)},
            {"text": "Apakah kamu sedang merampok atau hanya bersantai?",
             "box": (vx + 60, vy + 120, vx + 320, vy + 145)},
        ]
        overlay.render(colliding)
        time.sleep(0.1)
        rects = list(overlay.last_layout)
        overlaps = [
            (i, j)
            for i in range(len(rects))
            for j in range(i + 1, len(rects))
            if rects[i][0] < rects[j][0] + rects[j][2]
            and rects[j][0] < rects[i][0] + rects[i][2]
            and rects[i][1] < rects[j][1] + rects[j][3]
            and rects[j][1] < rects[i][1] + rects[i][3]
        ]
        check(
            "overlay pushes colliding translations apart",
            len(rects) == 3 and not overlaps,
            f"rects={rects} overlaps={overlaps}",
        )
        overlay.render([])
    except Exception as exc:
        check("overlay window render", False, f"{type(exc).__name__}: {exc}")
    finally:
        try:
            overlay.destroy()
        except Exception:
            pass


def main() -> int:
    print("== groq game translator self-test ==")
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    test_config()
    test_hotkeys()
    pil_frame = make_game_frame()
    frame_bgr = np.asarray(pil_frame)[:, :, ::-1].copy()
    test_ocr(frame_bgr)
    test_groq_contract()
    test_cache()
    test_engine(frame_bgr)
    test_ocr_slot_replacement()
    test_single_batch_settle()
    test_fivem_preset()
    test_voice_segmenter()
    test_voice_caption_region()
    test_manual_text()
    test_gui_smoke()
    test_voice_pipeline()
    test_voice_stt()
    test_overlay()

    passed = sum(1 for _, ok, _ in RESULTS if ok)
    total = len(RESULTS)
    print(f"\n== {passed}/{total} checks passed ==")
    for name, ok, detail in RESULTS:
        if not ok:
            print(f"  FAILED: {name} {detail}")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
