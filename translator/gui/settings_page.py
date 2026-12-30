"""Pengaturan page: every-day settings bound to the active profile config."""

from __future__ import annotations

import os
import tkinter as tk
from tkinter import messagebox, ttk
from typing import TYPE_CHECKING

from . import theme
from ..hotkeys import parse_combo
from .theme import px
from .widgets import Card, RoundButton, ScrollFrame, Toggle

if TYPE_CHECKING:  # pragma: no cover
    from .app import TranslatorApp

ICON_SAVE = "\ue74e"
ICON_CANCEL = "\ue711"
ICON_REFRESH = "\ue72c"
ICON_CROP = "\ue123"
ICON_TARGET = "\ue7b8"

# Chat models observed on the free tier (updated live after "Daftar model" / tes koneksi).
DEFAULT_MODELS = (
    "openai/gpt-oss-20b",
    "openai/gpt-oss-120b",
    "openai/gpt-oss-safeguard-20b",
    "qwen/qwen3.8-27b",
    "allam-2-7b",
)
TARGET_SUGGESTIONS = (
    "Indonesian", "English", "Javanese", "Sundanese", "Malay", "Chinese", "Japanese",
    "Korean", "Arabic", "Hindi", "Spanish", "Portuguese", "French", "German", "Russian", "Thai", "Vietnamese",
)
SOURCE_SUGGESTIONS = ("auto", "en", "id", "zh", "ja", "ko", "es", "fr", "de", "ru", "ar", "th", "vi")
STYLE_SUGGESTIONS = ("", "aae")
STT_MODELS = ("tiny", "base", "small", "medium", "large-v3")
STT_LANGUAGES = ("en", "id", "ms", "ja", "zh", "ko", "es", "fr", "de", "ar")
OVERLAY_FONTS = ("Segoe UI", "Segoe UI Semibold", "Arial", "Consolas", "Verdana", "Tahoma", "Bahnschrift")

# dotted key -> kind
FIELDS: dict[str, str] = {
    "api.api_key": "str", "api.model": "str",
    "language.target": "str", "language.source": "str", "language.style": "str",
    "overlay.enabled": "bool", "overlay.hud": "bool", "overlay.font": "str", "overlay.font_size": "int",
    "overlay.max_width": "int", "overlay.mode": "str", "overlay.offset_y": "int", "overlay.padding": "int",
    "capture.fps": "float",
    "translate.stability_hits": "int", "translate.ttl": "float", "translate.rpm": "float",
    "translate.hide_after": "float", "translate.settle_s": "float",
    "voice.stt_model": "str", "voice.language": "str", "voice.device": "str",
    "voice.max_captions": "int", "voice.caption_ttl": "float", "voice.vad_filter": "bool",
    "hotkeys.enabled": "bool", "hotkeys.toggle": "str", "hotkeys.region": "str", "hotkeys.overlay": "str", "hotkeys.quit": "str",
    "gui.always_on_top": "bool", "gui.auto_translate_clipboard": "bool",
}

# dotted key -> (label, type, min, max)
NUMERIC: dict[str, tuple[str, type, float, float]] = {
    "overlay.font_size": ("Ukuran font", int, 6, 96),
    "overlay.max_width": ("Lebar maksimum overlay", int, 160, 3840),
    "overlay.offset_y": ("Offset Y", int, -100, 400),
    "overlay.padding": ("Padding", int, 0, 60),
    "capture.fps": ("FPS tangkapan", float, 0.2, 20.0),
    "translate.stability_hits": ("Interval stabil", int, 1, 20),
    "translate.ttl": ("TTL baris", float, 0.5, 600.0),
    "translate.hide_after": ("Batas tampil", float, 0.2, 10.0),
    "translate.settle_s": ("Jeda kumpul", float, 0.0, 3.0),
    "translate.rpm": ("Batas RPM", float, 0.5, 600.0),
    "voice.max_captions": ("Max caption", int, 1, 12),
    "voice.caption_ttl": ("TTL caption", float, 1.0, 300.0),
}

REQUIRED: dict[str, str] = {
    "api.model": "Model", "language.target": "Bahasa target", "language.source": "Bahasa sumber",
    "overlay.font": "Font overlay", "voice.stt_model": "Model STT", "voice.language": "Bahasa STT",
}

HOTKEY_FIELDS: dict[str, str] = {
    "hotkeys.toggle": "Hotkey jeda / lanjut",
    "hotkeys.region": "Hotkey pilih area / caption",
    "hotkeys.overlay": "Hotkey overlay",
    "hotkeys.quit": "Hotkey keluar",
}


class SettingsPage(tk.Frame):
    def __init__(self, parent: tk.Misc, app: "TranslatorApp") -> None:
        super().__init__(parent, bg=theme.BG)
        self.app = app
        self.vars: dict[str, tk.Variable] = {}
        self._loading = False
        self._dirty = False
        self.available_models: list[str] = []
        self._key_visible = False

        # ---- bottom save bar (packed before the scroll area so it stays visible)
        bar = tk.Frame(self, bg=theme.BG)
        bar.pack(side="bottom", fill="x", pady=(px(6), 0))
        self.dirty_var = tk.StringVar(value="●  Tersimpan")
        self.dirty_lbl = tk.Label(bar, textvariable=self.dirty_var, bg=theme.BG, fg=theme.FAINT, font=theme.font(8))
        self.dirty_lbl.pack(side="left")
        self.btn_save = RoundButton(bar, "Simpan", self.save_clicked, kind="accent", glyph=ICON_SAVE, height=28, font_size=8, padx=10, radius=7)
        self.btn_save.pack(side="right")
        self.btn_discard = RoundButton(bar, "Batalkan", self.discard, kind="ghost", height=28, font_size=8, padx=8, radius=7)
        self.btn_discard.pack(side="right", padx=(0, px(6)))

        self.scroll = ScrollFrame(self, bg=theme.BG)
        self.scroll.pack(fill="both", expand=True)
        self.content = tk.Frame(self.scroll.inner, bg=theme.BG)
        self.content.pack(fill="both", expand=True, padx=(0, px(4)), pady=(0, px(2)))

        self._init_vars()
        self._build_api_card()
        self._build_overlay_card()
        self._build_gui_card()
        self._build_ocr_card()
        self._build_voice_card()
        self._build_hotkey_card()
        for var in self.vars.values():
            var.trace_add("write", self._on_var_change)
        self.reload()

    # ------------------------------------------------------------------ vars
    def _init_vars(self) -> None:
        for dotted, kind in FIELDS.items():
            self.vars[dotted] = tk.BooleanVar(value=False) if kind == "bool" else tk.StringVar(value="")

    # ------------------------------------------------------------------ builders
    def _section(self, title: str, subtitle: str = "") -> tk.Frame:
        card = Card(self.content, padx=11, pady=9)
        card.pack(fill="x", pady=(0, px(7)))
        body = card.body
        tk.Label(body, text=title, bg=theme.SURFACE, fg=theme.TEXT, font=(theme.FONT_SEMI, 10, "bold"), anchor="w").pack(fill="x")
        if subtitle:
            sub = tk.Label(body, text=subtitle, bg=theme.SURFACE, fg=theme.MUTED, font=theme.font(8),
                           anchor="w", justify="left")
            sub.pack(fill="x", pady=(px(1), 0))
            body.bind("<Configure>", lambda e, w=sub: w.configure(wraplength=max(px(160), e.width - px(2))))
        tk.Frame(body, bg=theme.SURFACE, height=px(6)).pack(fill="x")
        grid = tk.Frame(body, bg=theme.SURFACE)
        grid.pack(fill="x")
        grid.grid_columnconfigure(0, weight=1)
        return grid

    def _cell(self, grid: tk.Frame, row: int, col: int, label: str, *, hint: str = "", span: int = 1) -> tk.Frame:
        # Single column: the old 2-column cells are stacked in reading order.
        cell = tk.Frame(grid, bg=theme.SURFACE)
        cell.grid(row=row * 2 + col, column=0, columnspan=1, sticky="ew", pady=(0, px(7)))
        tk.Label(cell, text=label, bg=theme.SURFACE, fg=theme.TEXT_SOFT, font=theme.font(8, "bold"), anchor="w").pack(fill="x")
        body = tk.Frame(cell, bg=theme.SURFACE)
        body.pack(fill="x", pady=(px(3), 0))
        if hint:
            hint_lbl = tk.Label(cell, text=hint, bg=theme.SURFACE, fg=theme.FAINT, font=theme.font(7),
                                anchor="w", justify="left")
            hint_lbl.pack(fill="x", pady=(px(3), 0))
            cell.bind("<Configure>", lambda e, w=hint_lbl: w.configure(wraplength=max(px(140), e.width - px(2))))
        return body

    def _entry(self, parent: tk.Misc, dotted: str, *, show: str | None = None, mono: bool = False) -> tk.Frame:
        var = self.vars[dotted]
        box = tk.Frame(parent, bg=theme.FIELD, highlightbackground=theme.BORDER, highlightcolor=theme.BORDER, highlightthickness=1)
        entry = tk.Entry(
            box, textvariable=var, bg=theme.FIELD, fg=theme.TEXT, insertbackground=theme.TEXT,
            relief="flat", bd=0, highlightthickness=0, show=show or "",
            font=(theme.FONT_MONO, 9) if mono else theme.font(9), width=8,
            selectbackground="#1E3A4D", selectforeground=theme.TEXT,
        )
        entry.pack(fill="x", padx=px(8), pady=px(5))
        entry.bind("<FocusIn>", lambda _e, b=box: b.configure(highlightbackground=theme.ACCENT_BORDER))
        entry.bind("<FocusOut>", lambda _e, b=box: b.configure(highlightbackground=theme.BORDER))
        box.entry = entry  # type: ignore[attr-defined]
        return box

    def _combo(self, parent: tk.Misc, dotted: str, values, *, editable: bool = False) -> ttk.Combobox:
        return ttk.Combobox(
            parent, textvariable=self.vars[dotted], values=list(values), style="Dark.TCombobox",
            state="normal" if editable else "readonly", font=theme.font(9), height=12,
        )

    def _toggle(self, parent: tk.Misc, dotted: str) -> Toggle:
        return Toggle(parent, self.vars[dotted])

    # ------------------------------------------------------------------ cards
    def _build_api_card(self) -> None:
        grid = self._section(
            "Koneksi & Terjemahan",
            "API key dan model Groq untuk profil ini. Klik Tes Koneksi untuk memvalidasi API key sekaligus memperbarui daftar model.",
        )
        body = self._cell(grid, 0, 0, "API Key Groq", span=2)
        box = self._entry(body, "api.api_key", show="•")
        self.api_entry = box.entry  # type: ignore[attr-defined]
        box.pack(side="left", fill="x", expand=True)
        self.btn_key_eye = RoundButton(body, "Lihat", self._toggle_key_visible, kind="ghost", height=26, font_size=8, padx=8, radius=7)
        self.btn_key_eye.pack(side="left", padx=(px(6), 0))
        self.env_hint_var = tk.StringVar(value="")
        self.env_hint_lbl = tk.Label(
            body.master, textvariable=self.env_hint_var, bg=theme.SURFACE, fg=theme.FAINT, font=theme.font(7),
            anchor="w", justify="left",
        )
        self.env_hint_lbl.pack(fill="x", pady=(px(4), 0))
        body.master.bind("<Configure>", lambda e: self.env_hint_lbl.configure(wraplength=max(px(140), e.width - px(2))), add="+")

        body = self._cell(grid, 1, 0, "Model Groq", hint="Daftar diperbarui setelah tes koneksi atau tombol Daftar model di Dasbor.")
        self.model_combo = self._combo(body, "api.model", DEFAULT_MODELS, editable=True)
        self.model_combo.pack(fill="x")
        body = self._cell(grid, 1, 1, "Bahasa target", hint="Bahasa hasil terjemahan, mis. Indonesian, Javanese, English.")
        self._combo(body, "language.target", TARGET_SUGGESTIONS, editable=True).pack(fill="x")

        body = self._cell(grid, 2, 0, "Bahasa sumber", hint="auto = deteksi otomatis dari teks / audio STT.")
        self._combo(body, "language.source", SOURCE_SUGGESTIONS, editable=True).pack(fill="x")

        body = self._cell(grid, 3, 0, "Gaya bahasa (style)",
                          hint="Kosong = terjemahan biasa. 'aae' = African American English; teks lain = deskripsi gaya bebas.")
        self._combo(body, "language.style", STYLE_SUGGESTIONS, editable=True).pack(fill="x")

        body = self._cell(grid, 2, 1, "Tes koneksi", hint="Menyimpan formulir ini lebih dulu, lalu memanggil Groq dengan API key tersimpan.")
        test_row = tk.Frame(body, bg=theme.SURFACE)
        test_row.pack(fill="x")
        self.btn_test = RoundButton(test_row, "Tes Koneksi & Ambil Model", self.test_connection, kind="soft", glyph=ICON_REFRESH, height=26, font_size=8, padx=8, radius=7)
        self.btn_test.pack(side="left")
        self.test_var = tk.StringVar(value="Belum diuji")
        self.test_lbl = tk.Label(body.master, textvariable=self.test_var, bg=theme.SURFACE, fg=theme.FAINT, font=theme.font(7, "bold"),
                                 anchor="w", justify="left")
        self.test_lbl.pack(fill="x", pady=(px(4), 0))
        body.master.bind("<Configure>", lambda e: self.test_lbl.configure(wraplength=max(px(140), e.width - px(2))), add="+")

    def _build_overlay_card(self) -> None:
        grid = self._section("Overlay", "Tampilan caption suara yang digambar di atas layar game. OCR yang dijalankan dari GUI menampilkan hasil di kotak Terjemahan layar, bukan overlay.")
        body = self._cell(grid, 0, 0, "Tampilkan overlay", hint="Untuk caption suara dan OCR via CLI. OCR dari GUI selalu memakai kotak Terjemahan layar.")
        self._toggle(body, "overlay.enabled").pack(side="left")
        body = self._cell(grid, 0, 1, "Tampilkan HUD status", hint="Baris status kecil di overlay (OCR, antrean, request Groq).")
        self._toggle(body, "overlay.hud").pack(side="left")

        body = self._cell(grid, 1, 0, "Font overlay")
        self._combo(body, "overlay.font", OVERLAY_FONTS, editable=True).pack(fill="x")
        body = self._cell(grid, 1, 1, "Ukuran font (pt)", hint="6 – 96")
        self._entry(body, "overlay.font_size").pack(fill="x")

        body = self._cell(grid, 2, 0, "Lebar maksimum (px)", hint="Batas lebar kotak terjemahan, 160 – 3840.")
        self._entry(body, "overlay.max_width").pack(fill="x")
        body = self._cell(grid, 2, 1, "Mode overlay", hint="below = kotak di bawah teks asli · replace = menimpa teks asli.")
        self._combo(body, "overlay.mode", ("below", "replace")).pack(fill="x")

        body = self._cell(grid, 3, 0, "Offset Y (px)", hint="-100 – 400; negatif menggeser kotak ke atas.")
        self._entry(body, "overlay.offset_y").pack(fill="x")
        body = self._cell(grid, 3, 1, "Padding (px)", hint="Jarak teks ke tepi kotak, 0 – 60.")
        self._entry(body, "overlay.padding").pack(fill="x")

    def _build_gui_card(self) -> None:
        grid = self._section("Jendela GUI", "Perilaku jendela panel kontrol dan terjemahan otomatis dari clipboard.")
        body = self._cell(grid, 0, 0, "Selalu di atas (always on top)", span=2,
                          hint="Jendela tetap terlihat di atas aplikasi lain. Bisa juga diubah lewat tombol Selalu di atas di header.")
        self._toggle(body, "gui.always_on_top").pack(side="left")
        body = self._cell(grid, 1, 0, "Terjemahkan otomatis dari clipboard (Ctrl+C)", span=2,
                          hint="Salin teks (Ctrl+C) di aplikasi mana pun: teks diterjemahkan ke bahasa target, tampil di kotak OCR, dan hasilnya menggantikan isi clipboard sehingga Ctrl+V menempel hasil terjemahan. Bisa juga diubah lewat tombol Auto Ctrl+C di kotak OCR.")
        self._toggle(body, "gui.auto_translate_clipboard").pack(side="left")

    def _build_ocr_card(self) -> None:
        grid = self._section("OCR Layar", "Membaca teks di area tangkap. Hanya teks Latin, Mandarin Sederhana, dan Jepang yang dikenali dengan baik.")
        body = self._cell(grid, 0, 0, "Area tangkap", span=2)
        self.region_value_var = tk.StringVar(value="Belum dipilih")
        tk.Label(body, textvariable=self.region_value_var, bg=theme.SURFACE, fg=theme.TEXT, font=theme.font(9, "bold"), anchor="w").pack(side="left")
        self.btn_pick_ocr = RoundButton(body, "Pilih Area…", lambda: self.app.pick_region("ocr"), kind="ghost", glyph=ICON_CROP, height=26, font_size=8, padx=8, radius=7)
        self.btn_pick_ocr.pack(side="right")

        body = self._cell(grid, 1, 0, "FPS tangkapan", hint="Seberapa sering layar dibaca, 0.2 – 20.")
        self._entry(body, "capture.fps").pack(fill="x")
        body = self._cell(grid, 1, 1, "Interval stabil", hint="Berapa kali teks harus muncul sama sebelum diterjemahkan (1 – 20).")
        self._entry(body, "translate.stability_hits").pack(fill="x")

        body = self._cell(grid, 2, 0, "TTL baris (detik)", hint="Berapa lama state baris disimpan setelah teks hilang dari layar.")
        self._entry(body, "translate.ttl").pack(fill="x")
        body = self._cell(grid, 2, 1, "Batas RPM", hint="Batas request Groq per menit untuk mode OCR.")
        self._entry(body, "translate.rpm").pack(fill="x")

        body = self._cell(grid, 3, 0, "Batas tampil (detik)", hint="Kotak terjemahan disembunyikan setelah teks sumber hilang selama ini (0.2 – 10).")
        self._entry(body, "translate.hide_after").pack(fill="x")
        body = self._cell(grid, 3, 1, "Jeda kumpul (detik)", hint="Waktu tunggu agar semua baris satu frame dikirim dalam satu request (0 – 3).")
        self._entry(body, "translate.settle_s").pack(fill="x")

    def _build_voice_card(self) -> None:
        grid = self._section("Caption Suara", "Audio loopback speaker → Whisper lokal (STT) → Groq → caption di overlay.")
        body = self._cell(grid, 0, 0, "Posisi caption", span=2)
        self.caption_value_var = tk.StringVar(value="Otomatis")
        tk.Label(body, textvariable=self.caption_value_var, bg=theme.SURFACE, fg=theme.TEXT, font=theme.font(9, "bold"), anchor="w").pack(side="left")
        self.btn_pick_caption = RoundButton(body, "Tandai Posisi…", lambda: self.app.pick_region("caption"), kind="ghost", glyph=ICON_TARGET, height=26, font_size=8, padx=8, radius=7)
        self.btn_pick_caption.pack(side="right")

        body = self._cell(grid, 1, 0, "Model STT", hint="tiny / base / small / medium / large-v3 — makin besar makin akurat tetapi lebih berat di CPU.")
        self._combo(body, "voice.stt_model", STT_MODELS).pack(fill="x")
        body = self._cell(grid, 1, 1, "Bahasa STT", hint="Kode bahasa audio yang diucapkan, mis. en atau id. Harus sesuai bahasa asli agar akurat.")
        self._combo(body, "voice.language", STT_LANGUAGES, editable=True).pack(fill="x")

        body = self._cell(grid, 2, 0, "Perangkat audio loopback", span=2,
                          hint="Kosongkan untuk speaker default. Isi sebagian nama perangkat (lihat tombol Perangkat audio di Dasbor).")
        self._entry(body, "voice.device").pack(fill="x")

        body = self._cell(grid, 3, 0, "Max caption", hint="Jumlah caption yang menumpuk di layar, 1 – 12.")
        self._entry(body, "voice.max_captions").pack(fill="x")
        body = self._cell(grid, 3, 1, "TTL caption (detik)", hint="Berapa lama caption bertahan sebelum memudar.")
        self._entry(body, "voice.caption_ttl").pack(fill="x")

        body = self._cell(grid, 4, 0, "Filter VAD", hint="Lewati bagian hening / bukan suara sebelum transkripsi.")
        self._toggle(body, "voice.vad_filter").pack(side="left")

    def _build_hotkey_card(self) -> None:
        grid = self._section("Hotkey Global", "Hotkey bekerja saat mode OCR atau caption suara sedang berjalan. Format: ctrl+alt+t, ctrl+shift+f5, dst.")
        body = self._cell(grid, 0, 0, "Aktifkan hotkey global")
        self._toggle(body, "hotkeys.enabled").pack(side="left")
        positions = (("hotkeys.toggle", 1, 0, "Jeda / lanjutkan terjemahan"),
                     ("hotkeys.region", 1, 1, "Pilih area teks (OCR) / tandai posisi caption (suara)"),
                     ("hotkeys.overlay", 2, 0, "Tampilkan / sembunyikan overlay"),
                     ("hotkeys.quit", 2, 1, "Keluar dari mode yang berjalan"))
        for dotted, row, col, hint in positions:
            body = self._cell(grid, row, col, HOTKEY_FIELDS[dotted], hint=hint)
            self._entry(body, dotted, mono=True).pack(fill="x")

    # ------------------------------------------------------------------ load / save
    def _toggle_key_visible(self) -> None:
        self._key_visible = not self._key_visible
        self.api_entry.configure(show="" if self._key_visible else "•")
        self.btn_key_eye.set_text("Sembunyikan" if self._key_visible else "Lihat")

    def reload(self) -> None:
        """Fill the form from the active profile config."""
        self._loading = True
        try:
            cfg = self.app.cfg
            for dotted, kind in FIELDS.items():
                value = cfg.get(dotted, "")
                var = self.vars[dotted]
                if kind == "bool":
                    var.set(bool(value))
                elif value is None:
                    var.set("")
                else:
                    var.set(str(value))
            self._update_dynamic()
            self.available_models = []
            self.model_combo.configure(values=list(DEFAULT_MODELS))
            self.test_var.set("Belum diuji")
            self.test_lbl.configure(fg=theme.FAINT)
            self._key_visible = False
            self.api_entry.configure(show="•")
            self.btn_key_eye.set_text("Lihat")
        finally:
            self._loading = False
        self._set_dirty(False)

    def _update_dynamic(self) -> None:
        cfg = self.app.cfg
        region = cfg.region()
        if region:
            self.region_value_var.set(f"x={region['left']}  y={region['top']}  ·  {region['width']} × {region['height']} px")
        else:
            self.region_value_var.set("Belum dipilih")
        box = cfg.get("voice.caption_box")
        if isinstance(box, dict) and all(k in box for k in ("left", "top", "width")):
            self.caption_value_var.set(f"x={box['left']}  y={box['top']}  ·  lebar {box['width']} px")
        else:
            self.caption_value_var.set("Otomatis — bawah tengah layar")
        env_name = str(cfg.get("api.api_key_env", "GROQ_API_KEY") or "GROQ_API_KEY")
        if os.environ.get(env_name, "").strip():
            self.env_hint_var.set(
                f"● Environment variable {env_name} terdeteksi dan dipakai lebih dulu oleh translator. "
                f"Isian di atas hanya dipakai jika {env_name} kosong."
            )
            self.env_hint_lbl.configure(fg=theme.WARN)
        else:
            self.env_hint_var.set(
                "Tersimpan di file config profil ini (teks biasa). API key tidak pernah dicetak ke log. "
                "Kosongkan jika ingin memakai environment variable GROQ_API_KEY."
            )
            self.env_hint_lbl.configure(fg=theme.FAINT)

    def refresh_dynamic(self) -> None:
        """Called after a picker task or a config reload changed region/box values."""
        self._update_dynamic()

    def set_always_on_top(self, enabled: bool) -> None:
        """Mirror a header pin toggle without marking the settings form dirty."""
        self._loading = True
        try:
            self.vars["gui.always_on_top"].set(bool(enabled))
        finally:
            self._loading = False

    def set_auto_clipboard(self, enabled: bool) -> None:
        """Mirror the OCR box's Auto Ctrl+C toggle without marking the form dirty."""
        self._loading = True
        try:
            self.vars["gui.auto_translate_clipboard"].set(bool(enabled))
        finally:
            self._loading = False

    def set_available_models(self, models: list[str]) -> None:
        self.available_models = list(models)
        if models:
            self.model_combo.configure(values=list(models))

    # ------------------------------------------------------------------ dirty state
    def _on_var_change(self, *_args) -> None:
        if self._loading:
            return
        self._set_dirty(True)

    def _set_dirty(self, flag: bool) -> None:
        self._dirty = flag
        if flag:
            self.dirty_var.set("●  Belum disimpan")
            self.dirty_lbl.configure(fg=theme.WARN)
        else:
            self.dirty_var.set("●  Tersimpan")
            self.dirty_lbl.configure(fg=theme.FAINT)
        self.btn_discard.set_enabled(flag)

    @property
    def dirty(self) -> bool:
        return self._dirty

    def discard(self) -> None:
        if not self._dirty:
            return
        self.reload()
        self.app.toast("Perubahan yang belum disimpan dibatalkan.", "info")

    def save_clicked(self) -> None:
        self.save()

    def save(self, *, show_toast: bool = True) -> bool:
        values, error = self._collect()
        if error:
            messagebox.showerror("Pengaturan tidak valid", error, parent=self)
            return False
        cfg = self.app.cfg
        for dotted, value in values.items():
            cfg.set(dotted, value)
        try:
            cfg.save()
        except OSError as exc:
            messagebox.showerror("Gagal menyimpan pengaturan", f"Tidak dapat menulis {cfg.path}:\n{exc}", parent=self)
            return False
        # reflect normalised values (e.g. stripped text) without losing the test result
        self._loading = True
        try:
            for dotted, kind in FIELDS.items():
                if kind == "bool":
                    self.vars[dotted].set(bool(cfg.get(dotted)))
                else:
                    value = cfg.get(dotted, "")
                    self.vars[dotted].set("" if value is None else str(value))
            self._update_dynamic()
        finally:
            self._loading = False
        self._set_dirty(False)
        self.app.on_config_saved()
        if show_toast:
            self.app.toast(f"Pengaturan tersimpan ke {cfg.path.name}.", "success")
        return True

    def save_if_dirty(self) -> bool:
        if not self._dirty:
            return True
        return self.save(show_toast=False)

    def _collect(self) -> tuple[dict, str]:
        values: dict = {}
        for dotted, kind in FIELDS.items():
            raw = self.vars[dotted].get()
            if kind == "bool":
                values[dotted] = bool(raw)
                continue
            text = str(raw).strip()
            if dotted in NUMERIC:
                label, caster, lo, hi = NUMERIC[dotted]
                try:
                    number = caster(text)
                except (TypeError, ValueError):
                    kind_word = "bilangan bulat" if caster is int else "angka"
                    return {}, f"{label} harus berupa {kind_word} antara {lo} dan {hi}."
                if number < lo or number > hi:
                    return {}, f"{label} harus di antara {lo} dan {hi} (sekarang {number})."
                values[dotted] = number
            elif dotted in HOTKEY_FIELDS:
                combo = text.lower().replace(" ", "")
                try:
                    parse_combo(combo)
                except ValueError as exc:
                    return {}, f"{HOTKEY_FIELDS[dotted]} tidak valid: {exc}.\nContoh format yang benar: ctrl+alt+t atau ctrl+shift+f5."
                values[dotted] = combo
            else:
                if dotted in REQUIRED and not text:
                    return {}, f"{REQUIRED[dotted]} tidak boleh kosong."
                values[dotted] = text
        return values, ""

    # ------------------------------------------------------------------ connection test
    def test_connection(self) -> None:
        if self.app.busy:
            self.app.toast("Selesaikan proses yang berjalan dulu sebelum menguji koneksi.", "warn")
            return
        if not self.save(show_toast=False):
            self.test_var.set("Belum diuji — perbaiki isian yang tidak valid")
            self.test_lbl.configure(fg=theme.WARN)
            return
        self.test_var.set("Menguji koneksi ke Groq…")
        self.test_lbl.configure(fg=theme.INFO)
        if not self.app.run_task("models_test", ["--models"]):
            self.test_var.set("Gagal memulai pengujian")
            self.test_lbl.configure(fg=theme.DANGER)

    def on_test_result(self, ok: bool, error: str, models: list[str]) -> None:
        if ok:
            self.test_var.set(f"● Terhubung — {len(models)} model tersedia")
            self.test_lbl.configure(fg=theme.ACCENT)
            self.app.toast(f"Koneksi berhasil: {len(models)} model Groq tersedia.", "success")
        else:
            message = (error or "Gagal menghubungi Groq.").replace("[models]", "").strip()
            self.test_var.set(f"● Gagal: {message}")
            self.test_lbl.configure(fg=theme.DANGER)
            self.app.toast(f"Tes koneksi gagal: {message}", "danger")

    def refresh_controls(self, busy: bool) -> None:
        for btn in (self.btn_pick_ocr, self.btn_pick_caption, self.btn_test):
            btn.set_enabled(not busy)
