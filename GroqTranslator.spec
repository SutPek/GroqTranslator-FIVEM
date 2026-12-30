# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller build definition for GroqTranslator (onedir, console, no installer).

    python -m PyInstaller --noconfirm --clean GroqTranslator.spec

Output:
    dist/GroqTranslator v1.0.2/GroqTranslator.exe   <- double-click / run.bat target
    dist/GroqTranslator v1.0.2/_internal/...        <- runtime, models, DLLs
    dist/GroqTranslator v1.0.2/config.json          <- clean default config
    dist/GroqTranslator v1.0.2/config.fivem.json    <- clean FiveM preset

Why onedir: the bundle carries Python 3.12, onnxruntime, OpenCV, Pillow, Tk and the
PP-OCRv6 ONNX models (~30 MB). Onefile would unpack all of that into %TEMP% on every
launch (seconds of delay + disk churn); onedir starts in ~1 s and keeps the models on disk.

Shipped configs are always built clean, regardless of what the operator's local
config.json / config.fivem.json contain: the default comes from translator.config.DEFAULTS
and the FiveM preset is sanitized (API key fields cleared, personal capture region and
caption box removed) before it is written into the bundle.
"""

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules
import certifi

import copy
import json
import os
import shutil
import sys

sys.path.insert(0, SPECPATH)
from translator.config import DEFAULTS


def _sanitize(cfg: dict) -> dict:
    """Clear every secret field and refuse to ship a config that still holds a key."""
    api = cfg.setdefault("api", {})
    api["api_key"] = ""
    api["api_key_env"] = "GROQ_API_KEY"
    api["api_key_env_disabled"] = False
    if "gsk_" in json.dumps(cfg):
        raise SystemExit("refusing to bundle a config that still contains a Groq key")
    return cfg


# Clean configs live in build/bundled; the operator's working configs are never packaged.
_bundle_dir = os.path.join("build", "bundled")
os.makedirs(_bundle_dir, exist_ok=True)

_default_cfg = _sanitize(copy.deepcopy(DEFAULTS))
_bundled_config = os.path.join(_bundle_dir, "config.json")
with open(_bundled_config, "w", encoding="utf-8") as _fh:
    json.dump(_default_cfg, _fh, indent=2, ensure_ascii=False)
    _fh.write("\n")

with open("config.fivem.json", "r", encoding="utf-8") as _fh:
    _fivem_cfg = json.load(_fh)
_fivem_cfg.setdefault("capture", {})["region"] = None
_fivem_cfg.setdefault("voice", {})["caption_box"] = None
_fivem_cfg = _sanitize(_fivem_cfg)
_bundled_fivem = os.path.join(_bundle_dir, "config.fivem.json")
with open(_bundled_fivem, "w", encoding="utf-8") as _fh:
    json.dump(_fivem_cfg, _fh, indent=2, ensure_ascii=False)
    _fh.write("\n")

del _default_cfg, _fivem_cfg, _fh

datas = collect_data_files("rapidocr")          # config.yaml, default_models.yaml, models/*.onnx
datas += collect_data_files("faster_whisper")   # silero_vad_v6.onnx (VAD filter)
datas += [(_bundled_config, ".")]               # keyless default config, shipped in _internal
datas += [("assets/app.ico", "assets")]         # window icon for the GUI and the overlay

binaries = collect_dynamic_libs("onnxruntime")  # onnxruntime_providers_shared.dll etc.
binaries += collect_dynamic_libs("ctranslate2")  # ctranslate2.dll, libiomp5md.dll
binaries += collect_dynamic_libs("av")           # PyAV FFmpeg DLLs

hiddenimports = (
    collect_submodules("translator")
    + collect_submodules("faster_whisper")
    + collect_submodules("ctranslate2")
    + ["tkinter", "tkinter.ttk", "tkinter.font", "tkinter.constants",
       "tkinter.messagebox", "tkinter.filedialog",
       "soundcard", "av", "tokenizers", "huggingface_hub"]
)

a = Analysis(
    ["main.py"],
    pathex=["."],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    # rapidocr ships optional PyTorch / numba backends behind dynamic imports that
    # PyInstaller resolves statically; the app uses the onnxruntime backend only,
    # so excluding them drops ~500 MB from the bundle.
    excludes=[
        "selftest", "pytest", "PyInstaller", "IPython",
        "torch", "torchvision", "torchaudio",
        "numba", "llvmlite",
        "scipy", "sklearn", "matplotlib", "pandas", "sympy",
    ],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="GroqTranslator",
    debug=False,
    strip=False,
    upx=False,
    icon="assets/app.ico",
    version="version_info.txt",
    console=True,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="GroqTranslator v1.0.2",
)

# Files the user is expected to see and edit, placed next to the exe.
_dist = os.path.join(DISTPATH, "GroqTranslator v1.0.2")
os.makedirs(os.path.join(_dist, "samples"), exist_ok=True)
shutil.copy2("samples/strings.txt", os.path.join(_dist, "samples", "strings.txt"))
shutil.copy2("samples/voice_sample.wav", os.path.join(_dist, "samples", "voice_sample.wav"))
shutil.copy2(_bundled_config, os.path.join(_dist, "config.json"))
shutil.copy2(_bundled_fivem, os.path.join(_dist, "config.fivem.json"))
shutil.copy2("run_fivem.bat", os.path.join(_dist, "run_fivem.bat"))
shutil.copy2("run_fivem_voice.bat", os.path.join(_dist, "run_fivem_voice.bat"))
shutil.copy2("run_gui.bat", os.path.join(_dist, "run_gui.bat"))
shutil.copy2("README.txt", os.path.join(_dist, "README.txt"))
