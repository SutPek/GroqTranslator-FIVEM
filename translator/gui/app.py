"""Tkinter control panel for the Groq Translator."""

from __future__ import annotations

import json
import queue
import re
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox

from .. import __version__ as APP_VERSION
from ..config import Config, bundled_resource, runtime_root
from ..overlay import enable_dpi_awareness
from . import theme
from .clipboard_watch import (
    clipboard_excluded,
    clipboard_has_text,
    clipboard_sequence,
    foreground_is_self,
    read_clipboard_text,
    set_clipboard_text,
)
from .dashboard_page import DashboardPage
from .pages import HelpPage, LogPage, classify_line
from .runner import Event, Runner
from .settings_page import SettingsPage
from .text_translate import build_client, describe_error, split_text_lines, translate_lines
from .theme import px
from .widgets import Pill, RoundButton, draw_round_rect

APP_NAME = "Groq Translator"
PROFILES = ("Default", "FiveM")
# Each start button owns its profile: OCR -> Default, voice captions -> FiveM.
MODE_PROFILE = {"ocr": "Default", "voice": "FiveM"}

NAV_ITEMS = (
    ("dashboard", "Dasbor", "\ue80f"),
    ("settings", "Pengaturan", "\ue713"),
    ("log", "Log", "\ue8fd"),
    ("help", "Bantuan", "\ue897"),
)
TASK_INFO = {
    "pick": ("Memilih area teks…", "Drag kotak pada area teks game di layar. Esc atau klik kanan untuk membatalkan."),
    "pick_caption": ("Menandai posisi caption…", "Drag kotak di posisi caption yang diinginkan (lebar minimal 160 px). Esc atau klik kanan untuk membatalkan."),
    "probe": ("Memindai layar…", "Mengambil tangkapan layar dan menjalankan OCR pada area tangkap."),
    "models": ("Mengambil daftar model…", "Menghubungi Groq API dengan API key pada profil aktif."),
    "models_test": ("Menguji koneksi…", "Menghubungi Groq API untuk memvalidasi API key dan mengambil daftar model."),
    "devices": ("Membaca perangkat audio…", "Mendaftar perangkat WASAPI loopback yang tersedia."),
}
RE_STAT_OCR = re.compile(
    r"\[stat\] ocr\s+([\d.]+)/s\s+(\d+)ms \| lines\s+(\d+) pending\s+(\d+) \| "
    r"cache (\d+)/(\d+) \((\d+)%\) \| groq (\d+) req (\d+) tok(?:\s+\| ERR (.+))?"
)
RE_STAT_VOICE = re.compile(
    r"\[stat\] audio\s+([\d.]+)s \| segments\s+(\d+) \| stt\s+(\d+)ms \| captions (\d+)/(\d+) \| "
    r"queue (\d+) \| cache (\d+)/(\d+) \((\d+)%\) \| groq (\d+) req (\d+) tok \| dropped (\d+)(?:\s+\| ERR (.+))?"
)
RE_GROQ_TOK = re.compile(r"tok (\d+)/(\d+)")
RE_MODEL_LINE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/\-]+$")
RE_DEVICE_LINE = re.compile(r"^\s*\[\d+\]\s+(.+)$")

TOAST_COLORS = {"info": theme.INFO, "success": theme.ACCENT, "warn": theme.WARN, "danger": theme.DANGER, "muted": theme.FAINT}


class TranslatorApp(tk.Tk):
    def __init__(self, config_path: Path | str | None = None) -> None:
        enable_dpi_awareness()
        super().__init__()
        theme.init(self)
        theme.apply_ttk_style(self)

        self.runner = Runner()
        self.mode: str | None = None
        self.task: str | None = None
        self.stopping = False
        self._closing = False
        self._close_deadline = 0.0
        self._pending_mode: str | None = None
        self._started_at = 0.0
        self._last_error = ""
        self._groq_reqs = 0
        self._groq_tokens = 0
        self.task_output: list[str] = []
        self.available_models: list[str] = []
        self._current_page = "dashboard"
        # Manual text translation (paste/type into the OCR box) runs off the Tk thread.
        self._manual_events: queue.Queue = queue.Queue()
        self._manual_seq = 0
        self._manual_busy = False
        self._manual_origin = "manual"
        # Auto Ctrl+C: clipboard changes made in other apps trigger a translation whose
        # result replaces the clipboard content.
        self._auto_clipboard = True
        self._clip_seq = clipboard_sequence()
        self._clip_key_warned = False

        self._setup_profiles(config_path)

        self.title(f"{APP_NAME} — Panel Kontrol")
        # Slim single-column window: compact enough to sit beside the game.
        width, height = px(500), px(720)
        screen_w, screen_h = self.winfo_screenwidth(), self.winfo_screenheight()
        x = max(0, (screen_w - width) // 2)
        y = max(0, (screen_h - height) // 2 - px(10))
        self.geometry(f"{width}x{height}+{x}+{y}")
        self.minsize(px(430), px(560))
        self.configure(bg=theme.BG)
        try:
            icon = bundled_resource("assets/app.ico")
            if icon is not None:
                self.iconbitmap(str(icon))
        except Exception:
            pass

        self._build_shell()
        self._apply_always_on_top()
        self._build_pages()
        self._apply_auto_clipboard()
        self.show_page("dashboard")
        self._refresh_all()
        self.toast("Siap. Pilih mode di Dasbor atau atur API key di Pengaturan.", "muted")
        self.log_page.append(f"── {APP_NAME} v{APP_VERSION} · profil {self.profile} · {self.cfg_path} ──", "sys")
        if getattr(self, "_auto_profile_note", ""):
            self.log_page.append(self._auto_profile_note, "sys")
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(60, self._pump)
        self.after(250, self._tick)

    # ------------------------------------------------------------------ profiles / config
    def _setup_profiles(self, config_path: Path | str | None) -> None:
        root = runtime_root()
        self.profile_paths: dict[str, Path] = {
            "Default": root / "config.json",
            "FiveM": root / "config.fivem.json",
        }
        start = "Default"
        self._auto_profile_note = ""
        if config_path is not None:
            candidate = Path(config_path)
            if candidate.name == "config.fivem.json":
                start = "FiveM"
            elif candidate.resolve() != self.profile_paths["Default"].resolve():
                self.profile_paths["Default"] = candidate
        elif self.profile_paths["FiveM"].exists():
            # Launching with no --config: use the FiveM profile when it is present.
            start = "FiveM"
            self._auto_profile_note = "[gui] Profil FiveM dipilih otomatis (config.fivem.json ada)."

        self.profile = start
        self._load_profile_files()

    def _load_profile_files(self) -> None:
        self.cfg_path = self.profile_paths[self.profile]
        self.cfg = Config.load(self.cfg_path)
        if not self.cfg_path.exists():
            try:
                self.cfg.save()
            except OSError:
                pass
        self._last_error = ""
        self._pending_mode = None

    def _reload_cfg_quiet(self) -> None:
        """Re-read the active config from disk and refresh labels (no dialogs)."""
        self.cfg = Config.load(self.cfg_path)
        self._apply_always_on_top()
        self._apply_auto_clipboard()
        self.dash.refresh_config_labels()
        self.settings.refresh_dynamic()
        self.help_page.refresh_config()
        self._refresh_footer_meta()
        if self.mode is None and self.task is None:
            self._refresh_status()

    def on_config_saved(self) -> None:
        self.cfg = Config.load(self.cfg_path)
        self._apply_always_on_top()
        self._apply_auto_clipboard()
        self.dash.refresh_config_labels()
        self.settings.refresh_dynamic()
        self.help_page.refresh_config()
        self._refresh_footer_meta()
        self.log_page.append(f"── Pengaturan disimpan · {self.cfg_path.name} ──", "sys")
        self._refresh_status()

    def reload_config(self) -> None:
        if self.mode is not None or self.task is not None:
            self.toast("Hentikan mode atau tunggu aksi selesai sebelum memuat ulang config.", "warn")
            return
        if self.settings.dirty:
            if not messagebox.askyesno("Muat ulang config", "Perubahan yang belum disimpan akan dibuang. Lanjutkan?", parent=self):
                return
        self._reload_cfg_quiet()
        self.settings.reload()
        self._refresh_all()
        self.log_page.append(f"── Konfigurasi dimuat ulang · {self.cfg_path.name} ──", "sys")
        self.toast(f"Konfigurasi dimuat ulang dari {self.cfg_path.name}.", "info")

    def switch_profile(self, name: str) -> None:
        if name not in self.profile_paths or name == self.profile:
            self._refresh_profile_buttons()
            return
        if self.mode is not None or self.stopping:
            self.toast("Hentikan mode yang berjalan sebelum berpindah profil.", "warn")
            self._refresh_profile_buttons()
            return
        if self.task is not None:
            self.toast("Tunggu aksi yang berjalan selesai sebelum berpindah profil.", "warn")
            self._refresh_profile_buttons()
            return
        if self.settings.dirty:
            answer = messagebox.askyesnocancel(
                "Perubahan belum disimpan",
                f"Simpan perubahan ke profil {self.profile} sebelum berpindah ke profil {name}?",
                parent=self,
            )
            if answer is None or (answer and not self.settings.save(show_toast=False)):
                self._refresh_profile_buttons()
                return
        self._activate_profile(name)
        self.log_page.append(f"── Profil {name} · {self.cfg_path} ──", "sys")
        self.toast(f"Profil aktif: {name} ({self.cfg_path.name}).", "info")

    def _activate_profile(self, name: str) -> None:
        """Make ``name`` the active profile and refresh every page bound to the config."""
        self.profile = name
        self._load_profile_files()
        self._apply_always_on_top()
        self._apply_auto_clipboard()
        self.settings.reload()
        self.dash.refresh_config_labels()
        self.help_page.refresh_config()
        self._refresh_footer_meta()
        self._refresh_all()

    def _auto_select_mode_profile(self, mode: str) -> None:
        """Switch to the profile mapped to ``mode`` before the mode starts."""
        target = MODE_PROFILE.get(mode)
        if not target or target == self.profile or target not in self.profile_paths:
            return
        self._activate_profile(target)
        label = "OCR" if mode == "ocr" else "Caption suara"
        self.log_page.append(
            f"[gui] Profil {target} dipilih otomatis untuk mode {label} · {self.cfg_path.name}",
            "sys",
        )
        self.toast(f"Profil {target} dipilih otomatis untuk mode {label}.", "info")

    # ------------------------------------------------------------------ shell
    def _build_shell(self) -> None:
        self.grid_rowconfigure(2, weight=1)
        self.grid_columnconfigure(0, weight=1)

        # ---------------------------------------------------------- slim header
        header = tk.Frame(self, bg=theme.BG)
        header.grid(row=0, column=0, sticky="ew", padx=px(12), pady=(px(9), px(4)))
        header.grid_columnconfigure(1, weight=1)

        logo = tk.Canvas(header, width=px(28), height=px(28), bg=theme.BG, highlightthickness=0, bd=0)
        logo.grid(row=0, column=0, sticky="w")
        draw_round_rect(logo, 0, 0, px(27), px(27), px(8), fill=theme.ACCENT, outline=theme.ACCENT)
        logo.create_text(px(14), px(13), text="\ue945", fill=theme.ACCENT_TEXT, font=(theme.FONT_ICON, 13))

        titles = tk.Frame(header, bg=theme.BG)
        titles.grid(row=0, column=1, sticky="w", padx=(px(8), 0))
        tk.Label(titles, text=APP_NAME, bg=theme.BG, fg=theme.TEXT, font=(theme.FONT_SEMI, 11, "bold"), anchor="w").pack(fill="x")
        tk.Label(titles, text=f"Panel Kontrol · v{APP_VERSION}", bg=theme.BG, fg=theme.FAINT, font=theme.font(7), anchor="w").pack(fill="x")

        self.btn_pin = RoundButton(
            header, "Selalu di atas", self.toggle_always_on_top, kind="plain", glyph="\ue718",
            height=24, font_size=8, padx=8, radius=7,
        )
        self.btn_pin.grid(row=0, column=2, sticky="e", padx=(px(6), px(6)))

        self.header_pill = Pill(header, "Siap", fg=theme.MUTED, bg=theme.SURFACE_HI, border=theme.BORDER_HI,
                                dot=theme.FAINT, font_size=8, height=22)
        self.header_pill.grid(row=0, column=3, sticky="e")

        # ---------------------------------------------------------- tab strip
        tabs = tk.Frame(self, bg=theme.BG)
        tabs.grid(row=1, column=0, sticky="ew", padx=px(12), pady=(px(4), px(6)))
        self.nav_buttons: dict[str, RoundButton] = {}
        for index, (key, label, glyph) in enumerate(NAV_ITEMS):
            tabs.grid_columnconfigure(index, weight=1, uniform="nav")
            button = RoundButton(tabs, label, lambda k=key: self.show_page(k), kind="plain", glyph=glyph,
                                 height=25, font_size=8, padx=8, radius=7, stretch=True)
            button.grid(row=0, column=index, sticky="ew", padx=(0 if index == 0 else px(4), 0))
            self.nav_buttons[key] = button

        # ---------------------------------------------------------- content
        self.content = tk.Frame(self, bg=theme.BG)
        self.content.grid(row=2, column=0, sticky="nsew", padx=px(12))
        self.content.grid_rowconfigure(0, weight=1)
        self.content.grid_columnconfigure(0, weight=1)

        # ---------------------------------------------------------- thin footer
        footer = tk.Frame(self, bg=theme.BG)
        footer.grid(row=3, column=0, sticky="ew", padx=px(12), pady=(px(4), px(7)))
        self.footer_dot = tk.Canvas(footer, width=px(10), height=px(14), bg=theme.BG, highlightthickness=0, bd=0)
        self.footer_dot.pack(side="left", padx=(0, px(3)))
        self._footer_dot_item = self.footer_dot.create_oval(px(2), px(4), px(8), px(10), fill=theme.FAINT, outline="")
        self.footer_var = tk.StringVar(value="")
        self.footer_lbl = tk.Label(footer, textvariable=self.footer_var, bg=theme.BG, fg=theme.TEXT_SOFT,
                                   font=theme.font(8), anchor="w", justify="left")
        self.footer_lbl.pack(side="left", fill="x", expand=True)
        footer.bind("<Configure>", lambda e: self.footer_lbl.configure(wraplength=max(px(160), e.width - px(18))))
        self.config_label_var = tk.StringVar(value="")

    def _build_pages(self) -> None:
        self.dash = DashboardPage(self.content, self)
        self.settings = SettingsPage(self.content, self)
        self.log_page = LogPage(self.content, self)
        self.help_page = HelpPage(self.content, self)
        self.pages: dict[str, tk.Frame] = {
            "dashboard": self.dash, "settings": self.settings, "log": self.log_page, "help": self.help_page,
        }
        for page in self.pages.values():
            page.grid(row=0, column=0, sticky="nsew")

    # ------------------------------------------------------------------ navigation
    def show_page(self, name: str) -> None:
        if name not in self.pages:
            return
        self._current_page = name
        self.pages[name].tkraise()
        for key, button in self.nav_buttons.items():
            button.set_active(key == name)
        if name == "dashboard":
            self.dash.refresh_config_labels()
        elif name == "log" and self.log_page.autoscroll_var.get():
            self.log_page.text.see("end")

    def _refresh_profile_buttons(self) -> None:
        for name, button in getattr(self, "profile_buttons", {}).items():
            button.set_active(name == self.profile)

    def _refresh_footer_meta(self) -> None:
        self.config_label_var.set(f"{self.cfg_path.name} · profil {self.profile}")

    # ------------------------------------------------------------------ always on top
    def _apply_always_on_top(self, enabled: bool | None = None) -> None:
        """Apply the active profile's always-on-top preference to the window and pin button."""
        if enabled is None:
            enabled = bool(self.cfg.get("gui.always_on_top", True))
        self._always_on_top = bool(enabled)
        try:
            self.attributes("-topmost", self._always_on_top)
        except tk.TclError:
            pass
        button = getattr(self, "btn_pin", None)
        if button is not None:
            button.set_kind("accent" if self._always_on_top else "plain")

    def toggle_always_on_top(self) -> None:
        """Pin/unpin the control panel above other applications and persist the choice."""
        enabled = not getattr(self, "_always_on_top", False)
        self._apply_always_on_top(enabled)
        self.cfg.set("gui.always_on_top", enabled)
        try:
            self.cfg.save()
        except OSError as exc:
            self.toast(f"Gagal menyimpan preferensi jendela: {exc}", "danger")
        self.settings.set_always_on_top(enabled)
        self.log_page.append(f"[gui] Selalu di atas: {'aktif' if enabled else 'nonaktif'}.", "sys")
        self.toast(
            "Jendela selalu di atas aktif — tetap terlihat di atas aplikasi lain." if enabled
            else "Jendela selalu di atas dimatikan.",
            "success" if enabled else "info",
        )

    # ------------------------------------------------------------------ auto clipboard (Ctrl+C)
    def _apply_auto_clipboard(self, enabled: bool | None = None) -> None:
        """Sync the Auto Ctrl+C state with config, the OCR box button and the clipboard baseline."""
        if enabled is None:
            enabled = bool(self.cfg.get("gui.auto_translate_clipboard", True))
        self._auto_clipboard = bool(enabled)
        button = getattr(getattr(self, "dash", None), "btn_auto_clip", None)
        if button is not None:
            button.set_kind("soft" if self._auto_clipboard else "ghost")
        # Whatever is already on the clipboard when the setting changes is not a new copy.
        self._clip_seq = clipboard_sequence()
        self._clip_key_warned = False

    def toggle_auto_clipboard(self) -> None:
        """Enable/disable the Ctrl+C -> translate -> clipboard-result flow and persist it."""
        enabled = not bool(self.cfg.get("gui.auto_translate_clipboard", True))
        self.cfg.set("gui.auto_translate_clipboard", enabled)
        try:
            self.cfg.save()
        except OSError as exc:
            self.toast(f"Gagal menyimpan preferensi clipboard: {exc}", "danger")
        self.settings.set_auto_clipboard(enabled)
        self._apply_auto_clipboard(enabled)
        self.dash.refresh_config_labels()
        self.log_page.append(
            f"[gui] Terjemahan otomatis clipboard (Ctrl+C): {'aktif' if enabled else 'nonaktif'}.",
            "sys",
        )
        self.toast(
            "Auto Ctrl+C aktif — salin teks (Ctrl+C) di aplikasi mana pun; hasil terjemahan tampil di kotak OCR "
            "dan menggantikan isi clipboard untuk di-Ctrl+V."
            if enabled
            else "Auto Ctrl+C dimatikan — clipboard tidak diproses otomatis.",
            "success" if enabled else "info",
        )

    def _poll_clipboard(self) -> None:
        """Detect a fresh Ctrl+C copy made in another app and translate it automatically."""
        seq = clipboard_sequence()
        if not seq or seq == self._clip_seq:
            return
        self._clip_seq = seq
        if self._closing or self.mode == "ocr" or not self._auto_clipboard:
            return
        if clipboard_excluded() or not clipboard_has_text() or foreground_is_self():
            return
        text = read_clipboard_text()
        if not (text or "").strip():
            return
        self.manual_translate(text, origin="clipboard")

    # ------------------------------------------------------------------ feedback
    def toast(self, message: str, level: str = "info") -> None:
        self.footer_var.set(message)
        self.footer_dot.itemconfigure(self._footer_dot_item, fill=TOAST_COLORS.get(level, theme.INFO))

    @property
    def busy(self) -> bool:
        return self.mode is not None or self.task is not None

    # ------------------------------------------------------------------ modes
    def toggle_mode(self, mode: str) -> None:
        if self.mode == mode:
            self.stop_mode()
        elif self.busy:
            self.toast("Hentikan mode yang sedang berjalan terlebih dahulu.", "warn")
        else:
            self.start_mode(mode)

    def start_mode(self, mode: str) -> None:
        if self.busy:
            return
        if not self.settings.save_if_dirty():
            return
        self._auto_select_mode_profile(mode)
        self.cfg = Config.load(self.cfg_path)
        if mode == "ocr" and self.cfg.region() is None:
            pick_now = messagebox.askyesno(
                "Area teks belum dipilih",
                "Area teks game belum dipilih.\n\nPilih area sekarang? Setelah area ditandai, mode OCR langsung dimulai.",
                parent=self,
            )
            if pick_now:
                self._pending_mode = "ocr"
                self._start_pick("ocr")
            return
        if not self.cfg.api_key:
            proceed = messagebox.askyesno(
                "API key Groq belum diisi",
                "API key Groq belum diisi, jadi translator akan berjalan tanpa terjemahan (hanya OCR / transkrip).\n\nTetap mulai?",
                parent=self,
            )
            if not proceed:
                return
        self._start_child_mode(mode)

    def _mode_args(self, mode: str) -> list[str]:
        args = ["--config", str(self.cfg_path), "--stop-on-eof"]
        if mode == "voice":
            args.append("--voice")
        # OCR and voice modes send translations to the dashboard box
        # instead of drawing a desktop overlay over the captured area.
        args.append("--no-overlay")
        return args

    def _start_child_mode(self, mode: str) -> None:
        self.mode = mode
        if mode == "ocr":
            # OCR owns the translation box from now on; drop any in-flight manual result.
            self._manual_seq += 1
            self._manual_busy = False
            self._manual_origin = "manual"
        self.stopping = False
        self._last_error = ""
        self.dash.set_error("")
        self._groq_reqs = 0
        self._groq_tokens = 0
        self._started_at = time.time()
        self._child_stdout_timeout = 10  # seconds to wait for child output before warning
        self._child_last_output = time.time()
        self._child_timeout_warned = False
        self.dash.prepare_mode(mode)
        self.dash.set_timer("00:00")
        
        # Debug logging
        args = self._mode_args(mode)
        self.log_page.append(f"[sys] Starting child process with args: {' '.join(args)}", "sys")
        
        try:
            self.runner.start(args, mode, stdin_stop=True)
        except Exception as exc:
            self.mode = None
            messagebox.showerror("Gagal menjalankan mode", f"Tidak dapat memulai proses translator:\n{exc}", parent=self)
            self._refresh_all()
            return
        label = "OCR" if mode == "ocr" else "Caption suara"
        self.log_page.append(f"── Mulai mode {label} · {self.cfg_path.name} ──", "sys")
        self.log_page.append(f"[sys] Child process started (PID: {self.runner._proc.pid if self.runner._proc else 'unknown'})", "sys")
        if mode == "ocr":
            self.toast("Mode OCR dijalankan. Terjemahan tampil di dalam kartu OCR.", "info")
        else:
            self.toast("Mode Caption suara dijalankan. Caption akan muncul di overlay.", "info")
        self._refresh_all()

    def _write_clipboard(self, text: str) -> bool:
        """Put ``text`` on the clipboard and record the sequence so the watcher ignores it."""
        try:
            if set_clipboard_text(text):
                self._clip_seq = clipboard_sequence()
                return True
        except Exception:
            pass
        try:
            self.clipboard_clear()
            self.clipboard_append(text)
            self._clip_seq = clipboard_sequence()
            return True
        except tk.TclError:
            return False

    def copy_ocr_translations(self) -> None:
        texts = list(getattr(self.dash, "ocr_translation_texts", []))
        if not texts:
            self.toast("Belum ada terjemahan layar untuk disalin.", "warn")
            return
        if not self._write_clipboard("\r\n".join(texts)):
            self.toast("Clipboard tidak tersedia.", "danger")
            return
        self.toast(f"{len(texts)} baris terjemahan layar disalin ke clipboard.", "success")

    def copy_voice_translations(self) -> None:
        texts = list(getattr(self.dash, "vtr_translation_texts", []))
        if not texts:
            self.toast("Belum ada terjemahan suara untuk disalin.", "warn")
            return
        if not self._write_clipboard("\r\n\r\n".join(texts)):
            self.toast("Clipboard tidak tersedia.", "danger")
            return
        self.toast(f"{len(texts)} baris terjemahan suara disalin ke clipboard.", "success")

    # ------------------------------------------------------------------ manual text translation
    def manual_translate(self, text: str, *, origin: str = "manual") -> bool:
        """Translate pasted/typed/copied text into the active profile's target language.

        ``origin="clipboard"`` is the Auto Ctrl+C flow: the result is written back
        to the clipboard so Ctrl+V in another app pastes the translation. The HTTP
        request runs in a daemon thread (never blocks the Tk main loop); results
        are delivered through ``_manual_events`` and drained by ``_pump``.
        """
        if not self.settings.save_if_dirty():
            return False
        is_clipboard = origin == "clipboard"
        source_text = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
        lines = split_text_lines(source_text)
        if not lines:
            if not is_clipboard:
                self.toast("Tempel atau ketik teks yang mau diterjemahkan dulu.", "warn")
            return False
        if self.mode == "ocr":
            if not is_clipboard:
                self.toast("Hentikan mode OCR dulu sebelum menerjemahkan teks manual.", "warn")
            return False
        if self._manual_busy and not is_clipboard:
            self.toast("Terjemahan teks masih diproses…", "info")
            return False
        target = str(self.cfg.get("language.target", "Indonesian"))
        client = build_client(self.cfg)
        if client is None:
            message = "API key Groq belum diisi — isi di Pengaturan lalu coba lagi."
            if is_clipboard:
                if not self._clip_key_warned:
                    self._clip_key_warned = True
                    self.log_page.append(
                        "[gui] Terjemahan otomatis clipboard dibatalkan: API key Groq belum diisi.", "err"
                    )
                    self.dash.manual_translation_failed(source_text, message)
                    self._refresh_all()
                    self.toast(message, "danger")
                return False
            self.log_page.append("[gui] Terjemahan teks dibatalkan: API key Groq belum diisi.", "err")
            self.dash.manual_translation_failed(source_text, message)
            self._refresh_all()
            self.toast(message, "danger")
            return False
        self._clip_key_warned = False
        params = {
            "target": target,
            "source": str(self.cfg.get("language.source", "auto")),
            "glossary": dict(self.cfg.get("language.glossary") or {}),
            "batch_size": int(self.cfg.get("translate.batch_size", 8) or 8),
            "style": str(self.cfg.get("language.style", "") or ""),
        }
        self._manual_seq += 1
        seq = self._manual_seq
        self._manual_busy = True
        self._manual_origin = origin
        self.dash.begin_manual_translation(source_text)
        self._refresh_all()
        if is_clipboard:
            self.log_page.append(
                f"[gui] Clipboard berubah — menerjemahkan {len(lines)} baris teks → {target} · {self.cfg_path.name}",
                "sys",
            )
        else:
            self.log_page.append(
                f"[gui] Menerjemahkan {len(lines)} baris teks → {target} · {self.cfg_path.name}",
                "sys",
            )
        threading.Thread(
            target=self._manual_worker,
            args=(seq, client, lines, params, origin),
            name="manual-translate",
            daemon=True,
        ).start()
        return True

    def _manual_worker(self, seq: int, client, lines: list[str], params: dict, origin: str) -> None:
        started = time.monotonic()
        try:
            results = translate_lines(client, lines, **params)
            elapsed_ms = int((time.monotonic() - started) * 1000)
            self._manual_events.put(("done", seq, lines, results, "", elapsed_ms, params["target"], origin))
        except Exception as exc:  # noqa: BLE001 - every failure must reach the UI as a toast
            self._manual_events.put(("error", seq, lines, None, describe_error(exc), 0, params["target"], origin))

    def _finish_manual(
        self, kind: str, seq: int, lines: list[str], results, error: str, elapsed_ms: int, target: str,
        origin: str = "manual",
    ) -> None:
        if self._closing or seq != self._manual_seq:
            return
        self._manual_busy = False
        if self.mode == "ocr":
            # OCR mode took over the box while the request was in flight.
            self._refresh_all()
            return
        is_clipboard = origin == "clipboard"
        if kind == "done" and results is not None:
            translated: list[str] = []
            missing = 0
            for source_line, out in zip(lines, results):
                text = (out or "").strip()
                if text:
                    translated.append(text)
                else:
                    missing += 1
                    translated.append(source_line)
            self.dash.apply_manual_translation(translated)
            wrote_clipboard = False
            if is_clipboard:
                # Windows apps (Notepad included) expect CRLF between clipboard lines.
                wrote_clipboard = self._write_clipboard("\r\n".join(translated))
                if wrote_clipboard:
                    self.log_page.append(
                        f"[gui] Terjemahan otomatis clipboard {len(translated)} baris ke {target} selesai dalam "
                        f"{elapsed_ms} ms; hasil ditulis ke clipboard (siap Ctrl+V).",
                        "sys",
                    )
                else:
                    self.log_page.append(
                        "[gui] Terjemahan clipboard selesai, tetapi gagal menulis hasil ke clipboard.", "warn"
                    )
            if missing:
                self.log_page.append(
                    f"[gui] Terjemahan teks: {missing} baris gagal diterjemahkan (teks asli dipertahankan).",
                    "warn",
                )
                self.toast(
                    f"{len(translated)} baris diproses, {missing} baris gagal (teks asli dipertahankan).",
                    "warn",
                )
            elif is_clipboard:
                if wrote_clipboard:
                    self.toast(
                        f"Clipboard diterjemahkan ke {target} · {len(translated)} baris — "
                        "tekan Ctrl+V untuk menempel hasilnya.",
                        "success",
                    )
                else:
                    self.toast(
                        f"Teks diterjemahkan ke {target} · {len(translated)} baris, tetapi gagal menyalin ke clipboard.",
                        "warn",
                    )
            else:
                self.log_page.append(
                    f"[gui] Terjemahan teks {len(translated)} baris ke {target} selesai dalam {elapsed_ms} ms.",
                    "sys",
                )
                self.toast(f"Teks diterjemahkan ke {target} · {len(translated)} baris.", "success")
        else:
            self.dash.manual_translation_failed("\n".join(lines), error)
            if is_clipboard:
                self.log_page.append(f"[gui] Terjemahan otomatis clipboard gagal: {error}", "err")
                self.toast(f"Gagal menerjemahkan teks clipboard (isi clipboard tidak diubah): {error}", "danger")
            else:
                self.log_page.append(f"[gui] Terjemahan teks gagal: {error}", "err")
                self.toast(f"Gagal menerjemahkan teks: {error}", "danger")
        self._refresh_all()

    def stop_mode(self) -> None:
        if self.mode is None or self.stopping:
            return
        self.stopping = True
        self.runner.request_stop(grace=5.0)
        self.log_page.append("── Menghentikan mode… ──", "sys")
        self._refresh_all()

    # ------------------------------------------------------------------ one-shot tasks
    def run_task(self, task: str, args: list[str]) -> bool:
        if self.busy:
            self.toast("Selesaikan proses yang berjalan terlebih dahulu.", "warn")
            return False
        self.task = task
        self.task_output = []
        self._started_at = time.time()
        self.dash.set_timer("00:00")
        try:
            self.runner.start(["--config", str(self.cfg_path), *args], "task", task=task)
        except Exception as exc:
            self.task = None
            messagebox.showerror("Gagal menjalankan aksi", f"Tidak dapat memulai proses:\n{exc}", parent=self)
            self._refresh_all()
            return False
        self._refresh_all()
        return True

    def pick_region(self, kind: str, *, follow_mode: bool = False) -> None:
        if self.busy:
            self.toast("Selesaikan proses yang berjalan terlebih dahulu.", "warn")
            return
        if not self.settings.save_if_dirty():
            return
        if follow_mode:
            # Dashboard pick buttons belong to a mode, so they use the same profile as its start button.
            self._auto_select_mode_profile("ocr" if kind == "ocr" else "voice")
        self._start_pick(kind)

    def _start_pick(self, kind: str) -> None:
        task, flag = ("pick", "--pick") if kind == "ocr" else ("pick_caption", "--pick-caption")
        if self.run_task(task, [flag]):
            what = "area teks OCR" if kind == "ocr" else "posisi caption suara"
            self.log_page.append(f"── Memilih {what} di layar ──", "sys")
            self.toast("Silakan drag kotak di layar. Esc atau klik kanan untuk membatalkan.", "info")

    def task_probe(self) -> None:
        if self.busy or not self.settings.save_if_dirty():
            return
        if self.run_task("probe", ["--probe"]):
            self.log_page.append("── Probe layar dijalankan ──", "sys")

    def task_models(self) -> None:
        if self.busy or not self.settings.save_if_dirty():
            return
        self.run_task("models", ["--models"])

    def task_devices(self) -> None:
        if self.busy:
            self.toast("Selesaikan proses yang berjalan terlebih dahulu.", "warn")
            return
        self.run_task("devices", ["--audio-devices"])

    # ------------------------------------------------------------------ event pump
    def _pump(self) -> None:
        if self._closing and not self.winfo_exists():
            return
        try:
            while True:
                event = self.runner.events.get_nowait()
                self._child_last_output = time.time()
                self._child_timeout_warned = False
                try:
                    self._handle_event(event)
                except Exception as exc:
                    # One unexpected event must never kill the GUI's event pump.
                    self.log_page.append(f"[gui] event error: {type(exc).__name__}: {exc}", "err")
        except queue.Empty:
            pass
        try:
            while True:
                self._finish_manual(*self._manual_events.get_nowait())
        except queue.Empty:
            pass
        except Exception as exc:
            self.log_page.append(f"[gui] manual translate error: {type(exc).__name__}: {exc}", "err")
        try:
            self._poll_clipboard()
        except Exception as exc:
            self.log_page.append(f"[gui] clipboard watcher error: {type(exc).__name__}: {exc}", "err")
        # Check if child process is running but hasn't produced output recently
        try:
            if self.mode and self.runner._proc and self.runner.alive:
                elapsed = time.time() - self._child_last_output
                if elapsed > self._child_stdout_timeout and not self._child_timeout_warned:
                    self._child_timeout_warned = True
                    pid = self.runner._proc.pid
                    self.log_page.append(f"[sys] PERINGATAN: proses anak PID {pid} sudah {elapsed:.1f} dtk tanpa output.", "warn")
                    self.log_page.append("[sys] Kemungkinan penyebab:", "warn")
                    self.log_page.append("[sys] 1. Jendela game tidak berada di area tangkap (Pilih Area).", "warn")
                    self.log_page.append("[sys] 2. Tidak ada teks yang terbaca di area tersebut.", "warn")
                    self.log_page.append("[sys] 3. API Groq tidak merespons / API key tidak valid.", "warn")
                    self._set_error(f"Proses anak tidak menghasilkan output selama {elapsed:.0f} dtk (PID: {pid})")
                    self._refresh_status()
        except Exception:
            pass
        try:
            self.after(60, self._pump)
        except tk.TclError:
            pass

    def _handle_event(self, event: Event) -> None:
        if event.kind == "line":
            self._on_line(event.tag, event.task, event.text)
        elif event.kind == "exit":
            self._on_exit(event.tag, event.task, event.code if event.code is not None else -1)

    def _on_line(self, tag: str, task: str | None, line: str) -> None:
        if tag == "task":
            self.task_output.append(line)
        if tag == "ocr" and line.startswith("[tr]"):
            self._apply_translation_event(line)
            return
        if tag == "voice" and line.startswith("[tv]"):
            self._apply_voice_translation_event(line)
            return
        self.log_page.append(line, classify_line(line))
        if tag not in ("ocr", "voice"):
            return
        if line.startswith("[stat]"):
            match = RE_STAT_OCR.match(line) if tag == "ocr" else RE_STAT_VOICE.match(line)
            if match:
                if tag == "ocr":
                    self.dash.apply_ocr_stat(match)
                    err = match.group(10) or ""
                else:
                    self.dash.apply_voice_stat(match)
                    err = match.group(13) or ""
                self._set_error(err)
                self._refresh_status()
        elif line.startswith("[groq]") and " ok in " in line:
            tokens = RE_GROQ_TOK.search(line)
            self._groq_reqs += 1
            if tokens:
                self._groq_tokens = int(tokens.group(1)) + int(tokens.group(2))
            self.dash.update_groq(self._groq_reqs, self._groq_tokens)
        elif "auth error" in line or "no API key" in line:
            if "auth error" in line:
                detail = line.split("auth error:", 1)[-1].strip()
            else:
                detail = "API key Groq belum diisi — berjalan tanpa terjemahan"
            self._set_error(detail)
            self._refresh_status()
        elif tag == "voice" and line.startswith(("[voice] caption area", "[voice] captions ")):
            self._reload_cfg_quiet()
        elif tag == "ocr" and line.startswith("[region]"):
            self._reload_cfg_quiet()

    def _apply_translation_event(self, line: str) -> None:
        """Handle OCR translation event - display in the OCR card."""
        payload = line[4:].strip()
        if not payload:
            self.dash.apply_ocr_translations([])
            return
        try:
            items = json.loads(payload)
        except (TypeError, ValueError):
            return
        if isinstance(items, list):
            self.dash.apply_ocr_translations(items)

    def _apply_voice_translation_event(self, line: str) -> None:
        """Handle voice translation event - display in the voice card."""
        payload = line[4:].strip()
        if not payload:
            self.dash.apply_voice_translations([])
            return
        try:
            items = json.loads(payload)
        except (TypeError, ValueError):
            return
        if isinstance(items, list):
            self.dash.apply_voice_translations(items)

    def _set_error(self, text: str) -> None:
        text = (text or "").strip()
        if text == self._last_error:
            return
        self._last_error = text
        self.dash.set_error(text)

    def _on_exit(self, tag: str, task: str | None, code: int) -> None:
        if tag in ("ocr", "voice"):
            self.mode = None
            self.stopping = False
            label = "OCR" if tag == "ocr" else "Caption suara"
            self.log_page.append(f"── Mode {label} selesai (kode {code}) ──", "sys")
            if self._closing:
                return
            if code == 0:
                self.toast(f"Mode {label} berhenti.", "info")
            else:
                self.toast(f"Mode {label} berhenti dengan kode {code}. Periksa halaman Log.", "danger")
            self._refresh_all()
        elif tag == "task":
            self._on_task_exit(task or "", code)

    def _on_task_exit(self, task: str, code: int) -> None:
        out = list(self.task_output)
        last = out[-1] if out else ""
        self.task = None

        def has(fragment: str) -> bool:
            return any(fragment in line for line in out)

        if task == "pick":
            pending = self._pending_mode
            self._pending_mode = None
            self._reload_cfg_quiet()
            if code == 0:
                self.toast("Area teks tersimpan. Mode OCR siap dijalankan.", "success")
            elif code == 1 or has("cancelled"):
                self.toast("Pemilihan area dibatalkan.", "warn")
            else:
                self.toast(f"Gagal memilih area (kode {code}). Periksa halaman Log.", "danger")
            self._refresh_all()
            if pending == "ocr" and code == 0 and not self._closing:
                self.start_mode("ocr")
            return

        if task == "pick_caption":
            self._reload_cfg_quiet()
            if code == 0:
                self.toast("Posisi caption tersimpan.", "success")
            elif code == 3 or has("too narrow"):
                self.toast("Area terlalu sempit (minimal 160 px). Posisi caption tidak diubah.", "warn")
            elif code == 1 or has("cancelled"):
                self.toast("Pemilihan posisi caption dibatalkan.", "warn")
            else:
                self.toast(f"Gagal menandai posisi caption (kode {code}). Periksa halaman Log.", "danger")
            self._refresh_all()
            return

        if task == "probe":
            if code == 0:
                self.toast("Probe selesai — hasil tangkapan layar dan OCR ada di halaman Log.", "success")
            else:
                self.toast(f"Probe gagal (kode {code}). Periksa halaman Log.", "danger")
            self._refresh_all()
            self.show_page("log")
            return

        if task == "devices":
            devices = [m.group(1).strip() for m in (RE_DEVICE_LINE.match(line) for line in out) if m]
            self._refresh_all()
            if code == 0:
                self.toast("Daftar perangkat audio loopback ada di halaman Log.", "success")
                body = "\n".join(f"[{i}] {name}" for i, name in enumerate(devices)) if devices else "Tidak ada perangkat loopback."
                messagebox.showinfo("Perangkat audio loopback", body + "\n\nSalin sebagian nama perangkat ke Pengaturan → Caption Suara → Perangkat audio loopback.", parent=self)
            else:
                self.toast("Gagal membaca perangkat audio loopback.", "danger")
                messagebox.showwarning("Perangkat audio", last or "Tidak ada perangkat loopback yang ditemukan.", parent=self)
            return

        if task in ("models", "models_test"):
            models = [line.strip() for line in out if RE_MODEL_LINE.match(line.strip())]
            error = next((line for line in reversed(out) if line.startswith("[models]")), last)
            ok = code == 0 and bool(models)
            if models:
                self.available_models = models
                self.settings.set_available_models(models)
            self._refresh_all()
            if self._closing:
                return
            if task == "models_test":
                self.settings.on_test_result(ok, error, models)
            elif ok:
                self.toast(f"Daftar model diperbarui: {len(models)} model tersedia.", "success")
                listing = "\n".join(models[:18]) + ("\n…" if len(models) > 18 else "")
                messagebox.showinfo("Model Groq", f"{len(models)} model tersedia untuk API key ini:\n\n{listing}", parent=self)
            else:
                message = (error or "Gagal mengambil daftar model.").replace("[models]", "").strip()
                self.toast(f"Gagal mengambil daftar model: {message}", "danger")
                messagebox.showwarning("Model Groq", message, parent=self)

    # ------------------------------------------------------------------ status
    def _refresh_status(self) -> None:
        self.dash.show_stats(self.mode is not None)
        if self.mode is not None:
            name = "OCR" if self.mode == "ocr" else "Caption suara"
            if self.stopping:
                self.header_pill.set("Menghentikan…", fg=theme.WARN, bg=theme.WARN_DARK, border=theme.WARN_BORDER, dot=theme.WARN)
                self.dash.set_hero(f"Menghentikan {name.lower()}…", "Menunggu proses berhenti dengan rapi.", theme.WARN)
            elif self._last_error:
                self.header_pill.set(f"{name} · galat", fg=theme.WARN, bg=theme.WARN_DARK, border=theme.WARN_BORDER, dot=theme.WARN)
                self.dash.set_hero(f"{name} berjalan", "Ada galat — lihat pesan di bawah atau halaman Log.", theme.WARN)
            else:
                self.header_pill.set(f"{name} berjalan", fg=theme.ACCENT, bg=theme.ACCENT_DARK, border=theme.ACCENT_BORDER, dot=theme.ACCENT)
                if self.mode == "ocr":
                    sub = "Terjemahan tampil di kotak OCR. Tekan Hentikan untuk berhenti."
                else:
                    sub = "Caption tampil di kotak suara. Tekan Hentikan untuk berhenti."
                self.dash.set_hero(f"{name} berjalan", sub, theme.ACCENT)
        elif self.task is not None:
            label, hint = TASK_INFO.get(self.task, ("Memproses…", "Menunggu proses selesai."))
            self.header_pill.set(label, fg=theme.INFO, bg=theme.INFO_BG, border=theme.INFO_BORDER, dot=theme.INFO)
            self.dash.set_hero(label, hint, theme.INFO)
        else:
            self.header_pill.set("Siap", fg=theme.MUTED, bg=theme.SURFACE_HI, border=theme.BORDER_HI, dot=theme.FAINT)
            self.dash.set_hero(
                "Siap dijalankan",
                f"Profil {self.profile} · target {self.cfg.get('language.target')} · {self.cfg.get('api.model')}",
                theme.FAINT,
            )

    def _refresh_all(self) -> None:
        self._refresh_status()
        self.dash.refresh_controls()
        self.settings.refresh_controls(self.busy)
        self._refresh_profile_buttons()
        self._refresh_footer_meta()

    def _tick(self) -> None:
        if self._closing:
            return
        if self.mode is not None or self.task is not None:
            elapsed = max(0.0, time.time() - self._started_at)
            if elapsed >= 3600:
                text = f"{int(elapsed // 3600)}:{int(elapsed % 3600 // 60):02d}:{int(elapsed % 60):02d}"
            else:
                text = f"{int(elapsed // 60):02d}:{int(elapsed % 60):02d}"
            self.dash.set_timer(text)
        else:
            self.dash.set_timer("—")
        self.after(250, self._tick)

    # ------------------------------------------------------------------ closing
    def _on_close(self) -> None:
        if self._closing:
            return
        if self.mode is not None:
            if not messagebox.askyesno("Keluar", "Mode sedang berjalan. Hentikan proses dan tutup aplikasi?", parent=self):
                return
            self._closing = True
            self.stopping = True
            self._close_deadline = time.time() + 6.0
            self.runner.request_stop(grace=4.0)
            self._refresh_all()
            self.after(100, self._wait_close)
        elif self.task is not None:
            self._closing = True
            self.runner.kill_now()
            self.after(200, self._finish_close)
        else:
            self._closing = True
            self._finish_close()

    def _wait_close(self) -> None:
        if not self.runner.alive:
            self.after(80, self._finish_close)
            return
        if time.time() > self._close_deadline:
            self.runner.kill_now()
            self.after(200, self._finish_close)
            return
        self.after(100, self._wait_close)

    def _finish_close(self) -> None:
        try:
            if self.runner.alive:
                self.runner.kill_now()
        except Exception:
            pass
        try:
            self.destroy()
        except Exception:
            pass


def run_app(config_path: Path | str | None = None) -> int:
    app = TranslatorApp(config_path)
    app.mainloop()
    return 0
