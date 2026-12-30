"""Log and Help pages."""

from __future__ import annotations

import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, ttk
from typing import TYPE_CHECKING

from . import theme
from ..config import runtime_root
from .theme import px
from .widgets import Card, RoundButton, ScrollFrame, Toggle, keycap

if TYPE_CHECKING:  # pragma: no cover
    from .app import TranslatorApp

ICON_COPY = "\ue8c8"
ICON_SAVE = "\ue74e"
ICON_CLEAR = "\ue894"

LOG_BG = "#090C12"
MAX_LINES = 2500


def classify_line(line: str) -> str:
    """Pick a colour tag for one console line."""
    if line.startswith("──") or line.startswith("[gui]"):
        return "sys"
    if "] ERR " in line or "Traceback" in line or "auth error" in line or "translate failed" in line:
        return "err"
    if "stt failed" in line or "cannot load" in line or "failed:" in line or "audio source failed" in line:
        return "err"
    if line.startswith("[error]") or "Error:" in line and "no API key" not in line:
        return "err"
    if "no API key" in line or "hotkey config rejected" in line or "cancelled" in line or "too narrow" in line:
        return "warn"
    if line.startswith("[groq]") and " ok in " in line:
        return "ok"
    if line.startswith("[stt]"):
        return "stt"
    if line.startswith("[stat]"):
        return "stat"
    if line.startswith(("[run]", "[voice]", "[region]", "[hotkey]", "[pick]", "[probe]", "[models]", "[audio]", "[mock]", "[file]")):
        return "info"
    return "text"


class LogPage(tk.Frame):
    def __init__(self, parent: tk.Misc, app: "TranslatorApp") -> None:
        super().__init__(parent, bg=theme.BG)
        self.app = app
        self._plain: list[str] = []

        toolbar = tk.Frame(self, bg=theme.BG)
        toolbar.pack(fill="x", pady=(0, px(6)))
        self.autoscroll_var = tk.BooleanVar(value=True)
        Toggle(toolbar, self.autoscroll_var).pack(side="left")
        tk.Label(toolbar, text="Auto-scroll", bg=theme.BG, fg=theme.TEXT_SOFT, font=theme.font(8)).pack(side="left", padx=(px(5), px(8)))
        self.count_var = tk.StringVar(value="0 baris")
        tk.Label(toolbar, textvariable=self.count_var, bg=theme.BG, fg=theme.FAINT, font=theme.font(8)).pack(side="left")

        RoundButton(toolbar, "Bersihkan", self.clear, kind="ghost", height=25, font_size=8, padx=7, radius=7).pack(side="right")
        RoundButton(toolbar, "Simpan", self.save, kind="ghost", height=25, font_size=8, padx=7, radius=7).pack(side="right", padx=(0, px(4)))
        RoundButton(toolbar, "Salin", self.copy, kind="ghost", height=25, font_size=8, padx=7, radius=7).pack(side="right", padx=(0, px(4)))

        card = Card(self, padx=0, pady=0, bg=theme.SURFACE)
        card.pack(fill="both", expand=True)
        body = card.body
        self.text = tk.Text(
            body, bg=LOG_BG, fg=theme.TEXT_SOFT, insertbackground=theme.TEXT,
            selectbackground="#1E3A4D", selectforeground=theme.TEXT,
            relief="flat", bd=0, highlightthickness=0, wrap="word",
            font=(theme.FONT_MONO, 8), padx=px(9), pady=px(8),
            spacing1=px(1), spacing3=px(2), state="disabled", cursor="arrow",
        )
        self.vsb = ttk.Scrollbar(body, orient="vertical", command=self.text.yview, style="Dark.Vertical.TScrollbar")
        self.text.configure(yscrollcommand=self.vsb.set)
        self.vsb.pack(side="right", fill="y", padx=(0, px(3)), pady=px(4))
        self.text.pack(side="left", fill="both", expand=True)

        self.text.tag_configure("text", foreground=theme.TEXT_SOFT)
        self.text.tag_configure("stat", foreground=theme.FAINT)
        self.text.tag_configure("err", foreground=theme.DANGER)
        self.text.tag_configure("warn", foreground=theme.WARN)
        self.text.tag_configure("ok", foreground=theme.ACCENT)
        self.text.tag_configure("stt", foreground=theme.INFO)
        self.text.tag_configure("info", foreground=theme.TEXT)
        self.text.tag_configure("sys", foreground=theme.ACCENT, font=(theme.FONT_MONO, 8, "bold"))

    # ------------------------------------------------------------------ content
    def append(self, line: str, tag: str | None = None) -> None:
        tag = tag or classify_line(line)
        self._plain.append(line)
        self.text.configure(state="normal")
        self.text.insert("end", line + "\n", tag)
        if len(self._plain) > MAX_LINES:
            drop = len(self._plain) - MAX_LINES
            self._plain = self._plain[drop:]
            self.text.delete("1.0", f"{drop + 1}.0")
        self.text.configure(state="disabled")
        if self.autoscroll_var.get():
            self.text.see("end")
        self.count_var.set(f"{len(self._plain)} baris")

    def clear(self) -> None:
        self._plain.clear()
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.configure(state="disabled")
        self.count_var.set("0 baris")

    def copy(self) -> None:
        self.clipboard_clear()
        self.clipboard_append("\n".join(self._plain))
        self.update_idletasks()
        self.app.toast(f"{len(self._plain)} baris log disalin ke clipboard.", "success")

    def save(self) -> None:
        logs_dir = runtime_root() / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)
        default_name = time.strftime("translator-%Y%m%d-%H%M%S.log")
        path = filedialog.asksaveasfilename(
            parent=self, title="Simpan log", initialdir=str(logs_dir), initialfile=default_name,
            defaultextension=".log", filetypes=[("Log file", "*.log"), ("Semua file", "*.*")],
        )
        if not path:
            return
        try:
            Path(path).write_text("\n".join(self._plain) + "\n", encoding="utf-8")
        except OSError as exc:
            self.app.toast(f"Gagal menyimpan log: {exc}", "danger")
            return
        self.app.toast(f"Log disimpan ke {path}", "success")


class HelpPage(tk.Frame):
    def __init__(self, parent: tk.Misc, app: "TranslatorApp") -> None:
        super().__init__(parent, bg=theme.BG)
        self.app = app
        self._build()

    def _card(self, title: str) -> tk.Frame:
        card = Card(self.content, padx=11, pady=9)
        card.pack(fill="x", pady=(0, px(7)))
        tk.Label(card.body, text=title, bg=theme.SURFACE, fg=theme.TEXT, font=(theme.FONT_SEMI, 10, "bold"), anchor="w").pack(fill="x", pady=(0, px(6)))
        return card.body

    def _build(self) -> None:
        self.scroll = ScrollFrame(self, bg=theme.BG)
        self.scroll.pack(fill="both", expand=True)
        self.content = tk.Frame(self.scroll.inner, bg=theme.BG)
        self.content.pack(fill="both", expand=True, padx=(0, px(4)), pady=(0, px(4)))

        # ---------------------------------------------------------- quick start
        body = self._card("Mulai Cepat")
        steps = (
            ("Pilih profil", "Tombol profil ada di Dasbor (Default / FiveM). Mulai OCR otomatis memakai profil Default; Mulai Suara otomatis memakai profil FiveM. Tiap profil punya file config sendiri."),
            ("Isi API key", "Buka Pengaturan → Koneksi & Terjemahan → tempel API key Groq → Simpan."),
            ("Mode OCR", "Dasbor → Area → drag kotak di sekitar teks game → Mulai OCR. Terjemahan tampil di kotak Terjemahan layar."),
            ("Terjemahkan teks bebas", "Tempel teks (Ctrl+V) ke kotak Terjemahan layar atau ketik di situ lalu klik Terjemahkan (atau Ctrl+Enter). Hasilnya mengikuti bahasa target profil aktif dan bisa disalin lewat tombol Salin."),
            ("Auto Ctrl+C (Notepad, browser, dll.)", "Dengan tombol Auto Ctrl+C aktif di kotak Terjemahan layar, salin teks apa pun dengan Ctrl+C di aplikasi lain (misal Notepad). Teks otomatis diterjemahkan ke bahasa target dan tampil di kotak OCR; setelah muncul pesan \"Clipboard diterjemahkan\", tekan Ctrl+V di aplikasi tadi untuk menempel hasil terjemahannya. Bisa dimatikan lewat tombol Auto Ctrl+C atau Pengaturan → Jendela GUI."),
            ("Mode caption suara", "Dasbor → Posisi → drag kotak di posisi caption → Mulai Suara."),
            ("Selesai", "Hentikan lewat tombol Hentikan atau hotkey keluar (default Ctrl+Alt+Q)."),
        )
        for index, (title, text) in enumerate(steps, start=1):
            row = tk.Frame(body, bg=theme.SURFACE)
            row.pack(fill="x", pady=(0, px(6)))
            badge = tk.Canvas(row, width=px(20), height=px(20), bg=theme.SURFACE, highlightthickness=0, bd=0)
            badge.pack(side="left", anchor="n", padx=(0, px(8)))
            badge.create_oval(0, 0, px(19), px(19), fill=theme.ACCENT_DARK, outline=theme.ACCENT_BORDER)
            badge.create_text(px(10), px(9), text=str(index), fill=theme.ACCENT, font=theme.font(7, "bold"))
            texts = tk.Frame(row, bg=theme.SURFACE)
            texts.pack(side="left", fill="x", expand=True)
            tk.Label(texts, text=title, bg=theme.SURFACE, fg=theme.TEXT, font=theme.font(8, "bold"), anchor="w").pack(fill="x")
            lbl = tk.Label(texts, text=text, bg=theme.SURFACE, fg=theme.MUTED, font=theme.font(8), justify="left", anchor="w")
            lbl.pack(fill="x", pady=(px(1), 0))
            texts.bind("<Configure>", lambda e, w=lbl: w.configure(wraplength=max(px(160), e.width - px(4))))

        # ---------------------------------------------------------- hotkeys
        body = self._card("Hotkey Global (saat mode berjalan)")
        grid = tk.Frame(body, bg=theme.SURFACE)
        grid.pack(fill="x")
        grid.grid_columnconfigure(1, weight=1)
        self.hotkey_vars: list[tk.StringVar] = []
        rows = (
            ("toggle", "Jeda / lanjutkan terjemahan"),
            ("region", "Pilih ulang area teks (OCR) atau tandai ulang posisi caption (suara)"),
            ("overlay", "Tampilkan / sembunyikan overlay"),
            ("quit", "Keluar dari mode yang sedang berjalan"),
        )
        for index, (key, desc) in enumerate(rows):
            var = tk.StringVar(value="—")
            self.hotkey_vars.append((key, var))
            cap = keycap(grid, "")
            cap.configure(textvariable=var, width=12, anchor="center")
            cap.grid(row=index, column=0, sticky="w", pady=px(3))
            lbl = tk.Label(grid, text=desc, bg=theme.SURFACE, fg=theme.TEXT_SOFT, font=theme.font(8), anchor="w", justify="left")
            lbl.grid(row=index, column=1, sticky="w", padx=(px(8), 0), pady=px(3))
            grid.bind("<Configure>", lambda e, w=lbl: w.configure(wraplength=max(px(140), e.width - px(110))), add="+")
        self.refresh_config()

        # ---------------------------------------------------------- limitations
        body = self._card("Batasan yang Perlu Diketahui")
        notes = (
            "OCR membaca teks Latin, Mandarin Sederhana, dan Jepang. Bahasa Korea, Rusia, Arab, dan Thai belum dikenali dengan baik.",
            "Game fullscreen eksklusif bisa membuat tangkapan layar hitam — gunakan mode borderless windowed.",
            "Caption suara menangkap audio loopback speaker, jadi semua yang terdengar di speaker (termasuk voice chat) ikut ditranskripsi.",
            "Transkripsi Whisper berjalan lokal di CPU; model base diunduh sekali saat pertama kali dipakai.",
            "Jika Groq gagal (misalnya API key tidak valid), kotak Terjemahan layar tetap kosong dan caption suara hanya menampilkan transkrip asli.",
            "Translator tidak menyuntikkan input atau membaca memori game; hasil OCR hanya tampil di jendela GUI dan caption suara berupa overlay di layar.",
        )
        for note in notes:
            row = tk.Frame(body, bg=theme.SURFACE)
            row.pack(fill="x", pady=px(2))
            tk.Label(row, text="•", bg=theme.SURFACE, fg=theme.ACCENT, font=theme.font(8, "bold")).pack(side="left", anchor="n", padx=(px(2), px(6)))
            lbl = tk.Label(row, text=note, bg=theme.SURFACE, fg=theme.TEXT_SOFT, font=theme.font(8), justify="left", anchor="w")
            lbl.pack(side="left", fill="x", expand=True)
            row.bind("<Configure>", lambda e, w=lbl: w.configure(wraplength=max(px(160), e.width - px(16))))

        # ---------------------------------------------------------- CLI
        body = self._card("Baris Perintah (CLI)")
        commands = (
            ("python main.py --gui", "membuka panel kontrol ini"),
            ("python main.py --pick", "pilih area teks OCR"),
            ("python main.py", "jalankan overlay OCR"),
            ("python main.py --no-overlay", "OCR tanpa overlay; terjemahan dikirim ke stdout (format [tr])"),
            ("python main.py --config config.fivem.json --voice", "caption suara FiveM"),
            ("python main.py --pick-caption", "tandai posisi caption suara"),
            ("python main.py --probe", "tes tangkapan layar + OCR"),
            ("python main.py --models", "tes API key + daftar model"),
            ("python main.py --audio-devices", "daftar perangkat loopback"),
            ("python main.py --mock --voice --voice-wav samples\\voice_sample.wav --seconds 20", "uji caption tanpa API"),
        )
        box = tk.Frame(body, bg=theme.FIELD, highlightbackground=theme.BORDER, highlightthickness=1)
        box.pack(fill="x")
        inner = tk.Frame(box, bg=theme.FIELD)
        inner.pack(fill="x", padx=px(8), pady=px(6))
        for cmd, desc in commands:
            tk.Label(inner, text=cmd, bg=theme.FIELD, fg=theme.ACCENT, font=(theme.FONT_MONO, 8),
                     anchor="w", justify="left").pack(fill="x", pady=(px(3), 0))
            lbl = tk.Label(inner, text="# " + desc, bg=theme.FIELD, fg=theme.FAINT, font=theme.font(7),
                           anchor="w", justify="left")
            lbl.pack(fill="x")
            inner.bind("<Configure>", lambda e, w=lbl: w.configure(wraplength=max(px(140), e.width - px(2))), add="+")
        note_lbl = tk.Label(body, text="Pada build .exe, ganti \"python main.py\" dengan \"GroqTranslator.exe\". GUI memanggil perintah yang sama sebagai proses terpisah, jadi perilakunya selalu konsisten dengan CLI.",
                            bg=theme.SURFACE, fg=theme.MUTED, font=theme.font(8), justify="left", anchor="w")
        note_lbl.pack(fill="x", pady=(px(6), 0))
        body.bind("<Configure>", lambda e, w=note_lbl: w.configure(wraplength=max(px(160), e.width - px(2))))

    def refresh_config(self) -> None:
        cfg = self.app.cfg
        for key, var in self.hotkey_vars:
            var.set(str(cfg.get(f"hotkeys.{key}", "") or "—").upper())
