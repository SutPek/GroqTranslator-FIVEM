"""Compact dashboard: status, profile switch, OCR + voice cards, stats and tools."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import TYPE_CHECKING

from . import theme
from .clipboard_watch import read_clipboard_text
from .theme import px
from .widgets import Card, RoundButton, ScrollFrame

if TYPE_CHECKING:  # pragma: no cover
    from .app import TranslatorApp

ICON_PLAY = "\ue768"
ICON_STOP = "\ue71a"
ICON_CROP = "\ue123"
ICON_TARGET = "\ue7b8"
ICON_VOICE = "\ue767"
ICON_SEARCH = "\ue721"
ICON_LIST = "\ue8fd"
ICON_REFRESH = "\ue72c"

OCR_TR_EMPTY = "Belum ada terjemahan. Mulai OCR saat area tangkap berisi teks."
OCR_MANUAL_EMPTY = (
    "Belum ada terjemahan. Tempel teks (Ctrl+V) atau ketik lalu klik Terjemahkan. "
    "Salin teks (Ctrl+C) di aplikasi lain juga otomatis diterjemahkan ke {target}."
)
OCR_TRANSLATING = "Menerjemahkan…"
VOICE_TR_EMPTY = "Belum ada terjemahan suara. Mulai caption suara saat audio terdeteksi."


def fmt_tokens(count: int) -> str:
    if count >= 1_000_000:
        return f"{count / 1_000_000:.2f}M"
    if count >= 10_000:
        return f"{count / 1000:.0f}k"
    if count >= 1000:
        return f"{count / 1000:.1f}k"
    return str(count)


def caps_label(parent: tk.Misc, text: str, *, bg: str) -> tk.Label:
    return tk.Label(parent, text=text.upper(), bg=bg, fg=theme.MUTED, font=theme.font(7, "bold"), anchor="w")


class _MiniStat(tk.Frame):
    """One compact stat cell: value on top, tiny caption below."""

    def __init__(self, parent: tk.Misc, label: str = "") -> None:
        super().__init__(parent, bg=theme.FIELD, highlightbackground=theme.BORDER,
                         highlightcolor=theme.BORDER, highlightthickness=1)
        self._value_var = tk.StringVar(value="—")
        self._sub_var = tk.StringVar(value=label.upper())
        tk.Label(self, textvariable=self._value_var, bg=theme.FIELD, fg=theme.TEXT,
                 font=(theme.FONT_SEMI, 9, "bold"), anchor="w").pack(fill="x", padx=px(6), pady=(px(3), 0))
        tk.Label(self, textvariable=self._sub_var, bg=theme.FIELD, fg=theme.FAINT,
                 font=theme.font(7), anchor="w").pack(fill="x", padx=px(6), pady=(0, px(3)))

    def set_label(self, label: str) -> None:
        self._sub_var.set(label.upper())

    def set(self, value: str, sub: str = "") -> None:
        self._value_var.set(value)
        self._sub_var.set(sub)


class DashboardPage(tk.Frame):
    def __init__(self, parent: tk.Misc, app: "TranslatorApp") -> None:
        super().__init__(parent, bg=theme.BG)
        self.app = app
        self._mode: str | None = None
        self._ocr_box_revealed = False
        # OCR box state: placeholder showing, manual request in flight, editable now.
        self._ocr_placeholder = True
        self._ocr_translating = False
        self._ocr_editable = True
        self._manual_source = ""
        self.tiles: list[_MiniStat] = []
        self._stats_card: Card | None = None
        self._build()

    # ------------------------------------------------------------------ layout
    def _build(self) -> None:
        self.scroll = ScrollFrame(self, bg=theme.BG)
        self.scroll.pack(fill="both", expand=True)
        inner = tk.Frame(self.scroll.inner, bg=theme.BG)
        inner.pack(fill="both", expand=True, padx=(0, px(2)), pady=(0, px(2)))

        self._build_status(inner)
        self._build_profile(inner)
        self._build_mode_cards(inner)
        self._build_stats(inner)
        self._build_tools(inner)

    def _build_status(self, parent: tk.Misc) -> None:
        card = Card(parent, padx=10, pady=6)
        card.pack(fill="x")
        body = card.body
        self._status_body = body

        top = tk.Frame(body, bg=theme.SURFACE)
        top.pack(fill="x")
        self.hero_dot = tk.Canvas(top, width=px(14), height=px(18), bg=theme.SURFACE, highlightthickness=0, bd=0)
        self.hero_dot.pack(side="left", padx=(0, px(3)))
        self._dot_item = self.hero_dot.create_oval(px(2), px(5), px(10), px(13), fill=theme.FAINT, outline="")
        self.hero_title_var = tk.StringVar(value="Siap dijalankan")
        tk.Label(top, textvariable=self.hero_title_var, bg=theme.SURFACE, fg=theme.TEXT,
                 font=(theme.FONT_SEMI, 10, "bold"), anchor="w").pack(side="left")
        self.hero_timer_var = tk.StringVar(value="—")
        tk.Label(top, textvariable=self.hero_timer_var, bg=theme.SURFACE, fg=theme.MUTED,
                 font=(theme.FONT_MONO, 10, "bold"), anchor="e").pack(side="right")

        self.hero_sub_var = tk.StringVar(value="")
        self.hero_sub_lbl = tk.Label(body, textvariable=self.hero_sub_var, bg=theme.SURFACE, fg=theme.MUTED,
                                     font=theme.font(8), justify="left", anchor="w")
        self.hero_sub_lbl.pack(fill="x", padx=(px(17), 0), pady=(px(1), 0))

        self.hero_error_var = tk.StringVar(value="")
        self.hero_error_lbl = tk.Label(body, textvariable=self.hero_error_var, bg=theme.SURFACE, fg=theme.DANGER,
                                       font=theme.font(8, "bold"), justify="left", anchor="w")
        self._error_shown = False

        def _wrap(event) -> None:
            width = max(px(160), event.width - px(20))
            self.hero_sub_lbl.configure(wraplength=width)
            self.hero_error_lbl.configure(wraplength=width)

        body.bind("<Configure>", _wrap)

    def _build_profile(self, parent: tk.Misc) -> None:
        card = Card(parent, padx=10, pady=5)
        card.pack(fill="x", pady=(px(5), 0))
        body = card.body

        top = tk.Frame(body, bg=theme.SURFACE)
        top.pack(fill="x")
        tk.Label(top, text="PROFIL", bg=theme.SURFACE, fg=theme.MUTED, font=theme.font(7, "bold"), anchor="w").pack(side="left")
        tk.Label(top, textvariable=self.app.config_label_var, bg=theme.SURFACE, fg=theme.FAINT,
                 font=theme.font(7), anchor="e").pack(side="right")

        buttons = tk.Frame(body, bg=theme.SURFACE)
        buttons.pack(fill="x", pady=(px(4), 0))
        self.app.profile_buttons = {}
        for index, name in enumerate(self.app.profile_paths):
            button = RoundButton(
                buttons, name, lambda n=name: self.app.switch_profile(n), kind="plain",
                height=24, width=68, font_size=8, padx=8, radius=7,
            )
            button.pack(side="left", padx=(0, px(6)) if index == 0 else 0)
            self.app.profile_buttons[name] = button

    def _build_mode_cards(self, parent: tk.Misc) -> None:
        # OCR card on top, voice caption card stacked below it (full width each).
        col = tk.Frame(parent, bg=theme.BG)
        col.pack(fill="x", pady=(px(5), 0))
        col.grid_columnconfigure(0, weight=1)

        # ---------------------------------------------------------- OCR card
        ocr = Card(col, padx=10, pady=7)
        ocr.grid(row=0, column=0, sticky="ew")
        self.ocr_card = ocr
        ocr_body = ocr.body

        head = tk.Frame(ocr_body, bg=theme.SURFACE)
        head.pack(fill="x")
        oleft = tk.Frame(head, bg=theme.SURFACE)
        oleft.pack(side="left", fill="x", expand=True)
        tk.Label(oleft, text="Terjemahan Layar (OCR)", bg=theme.SURFACE, fg=theme.TEXT,
                 font=(theme.FONT_SEMI, 10, "bold"), anchor="w").pack(fill="x")
        self.region_value_var = tk.StringVar(value="Area belum dipilih")
        self.region_lbl = tk.Label(oleft, textvariable=self.region_value_var, bg=theme.SURFACE, fg=theme.MUTED,
                                   font=theme.font(8), anchor="w", justify="left")
        self.region_lbl.pack(fill="x", pady=(px(1), 0))
        obuttons = tk.Frame(head, bg=theme.SURFACE)
        obuttons.pack(side="right", padx=(px(6), 0))
        self.btn_pick_ocr = RoundButton(
            obuttons, "Area", lambda: self.app.pick_region("ocr", follow_mode=True),
            kind="ghost", glyph=ICON_CROP, height=24, font_size=8, padx=8, radius=7,
        )
        self.btn_pick_ocr.pack(side="left")
        self.btn_start_ocr = RoundButton(
            obuttons, "Mulai OCR", lambda: self.app.toggle_mode("ocr"),
            kind="accent", glyph=ICON_PLAY, height=24, font_size=8, padx=10, radius=7,
        )
        self.btn_start_ocr.pack(side="left", padx=(px(5), 0))

        tr_box = tk.Frame(ocr_body, bg=theme.FIELD, highlightbackground=theme.BORDER,
                          highlightcolor=theme.BORDER, highlightthickness=1)
        tr_box.pack(fill="x", pady=(px(6), 0))
        self.ocr_tr_box = tr_box
        tr_inner = tk.Frame(tr_box, bg=theme.FIELD)
        tr_inner.pack(fill="x", padx=px(8), pady=px(5))
        tr_head = tk.Frame(tr_inner, bg=theme.FIELD)
        tr_head.pack(fill="x")
        caps_label(tr_head, "Terjemahan layar", bg=theme.FIELD).pack(side="left")
        self.btn_copy_tr = RoundButton(tr_head, "Salin", self.app.copy_ocr_translations,
                                       kind="ghost", height=20, font_size=7, padx=6, radius=5)
        self.btn_copy_tr.pack(side="right")
        self.btn_translate_ocr = RoundButton(tr_head, "Terjemahkan", self.translate_ocr_editor,
                                             kind="soft", height=20, font_size=7, padx=6, radius=5)
        self.btn_translate_ocr.pack(side="right", padx=(0, px(5)))
        self.ocr_tr_count_var = tk.StringVar(value="0 baris")
        tk.Label(tr_head, textvariable=self.ocr_tr_count_var, bg=theme.FIELD, fg=theme.MUTED,
                 font=theme.font(7, "bold"), anchor="e").pack(side="right", padx=(0, px(6)))
        self.btn_auto_clip = RoundButton(
            tr_head, "Auto Ctrl+C", self.app.toggle_auto_clipboard,
            kind="soft", height=20, font_size=7, padx=6, radius=5,
        )
        self.btn_auto_clip.pack(side="right", padx=(0, px(5)))
        self.ocr_translation_texts: list[str] = []
        # Kept in sync with the Text widget below so tests and copy logic read one source.
        self.ocr_tr_var = tk.StringVar(value=OCR_TR_EMPTY)

        text_row = tk.Frame(tr_inner, bg=theme.FIELD)
        text_row.pack(fill="x", pady=(px(4), 0))
        text_row.grid_columnconfigure(0, weight=1)
        text_row.grid_columnconfigure(1, minsize=px(8))
        text_row.grid_rowconfigure(0, weight=1)
        self.ocr_tr_text = tk.Text(
            text_row, height=4, wrap="word", bg=theme.FIELD, fg=theme.TEXT,
            font=theme.font(9), relief="flat", bd=0, highlightthickness=0,
            padx=0, pady=0, insertwidth=1, cursor="xterm", takefocus=1,
            selectbackground=theme.ACCENT_DARK, selectforeground=theme.TEXT,
            spacing1=px(1), spacing3=px(2),
        )
        self.ocr_tr_text.grid(row=0, column=0, sticky="nsew")
        self.ocr_tr_vsb = ttk.Scrollbar(
            text_row, orient="vertical", command=self.ocr_tr_text.yview, style="Dark.Vertical.TScrollbar"
        )
        self.ocr_tr_vsb.grid(row=0, column=1, sticky="ns", padx=(px(4), 0))
        self.ocr_tr_text.configure(yscrollcommand=self.ocr_tr_vsb.set)
        self.ocr_tr_text.tag_configure("empty", foreground=theme.MUTED)
        self.ocr_tr_text.tag_configure("line", foreground=theme.TEXT)
        self.ocr_tr_text.bind("<MouseWheel>", self._ocr_text_wheel)
        # Pasting over the box runs a manual translation; typing + Ctrl+Enter or the
        # "Terjemahkan" button does the same for whatever is currently in the box.
        for sequence in ("<<Paste>>", "<Control-v>", "<Control-V>", "<Shift-Insert>"):
            self.ocr_tr_text.bind(sequence, self._on_ocr_paste)
        self.ocr_tr_text.bind("<Control-Return>", self._on_ocr_translate_key)
        self.ocr_tr_text.bind("<Control-a>", self._on_ocr_select_all)
        self.ocr_tr_text.bind("<FocusIn>", self._on_ocr_focus_in)
        self.ocr_tr_text.bind("<FocusOut>", self._on_ocr_focus_out)
        self.ocr_tr_text.bind("<Button-3>", self._on_ocr_context_menu)
        self._build_ocr_menu()
        self._set_ocr_text(self._ocr_placeholder_text(), empty=True)
        self.ocr_tr_vsb.grid_remove()

        self.ocr_hint_var = tk.StringVar(value="")
        ocr_hint_lbl = tk.Label(ocr_body, textvariable=self.ocr_hint_var, bg=theme.SURFACE, fg=theme.FAINT,
                                font=theme.font(7), justify="left", anchor="w")
        ocr_hint_lbl.pack(fill="x", pady=(px(3), 0))
        ocr_body.bind("<Configure>", lambda e: ocr_hint_lbl.configure(wraplength=max(px(200), e.width - px(2))))

        # ---------------------------------------------------------- voice card
        voice = Card(col, padx=10, pady=7)
        voice.grid(row=1, column=0, sticky="ew", pady=(px(5), 0))
        self.voice_card = voice
        vbody = voice.body

        vhead = tk.Frame(vbody, bg=theme.SURFACE)
        vhead.pack(fill="x")
        vleft = tk.Frame(vhead, bg=theme.SURFACE)
        vleft.pack(side="left", fill="x", expand=True)
        tk.Label(vleft, text="Caption Suara (Voice)", bg=theme.SURFACE, fg=theme.TEXT,
                 font=(theme.FONT_SEMI, 10, "bold"), anchor="w").pack(fill="x")
        self.caption_value_var = tk.StringVar(value="Otomatis")
        self.caption_lbl = tk.Label(vleft, textvariable=self.caption_value_var, bg=theme.SURFACE, fg=theme.MUTED,
                                    font=theme.font(8), anchor="w", justify="left")
        self.caption_lbl.pack(fill="x", pady=(px(1), 0))
        vbuttons = tk.Frame(vhead, bg=theme.SURFACE)
        vbuttons.pack(side="right", padx=(px(6), 0))
        self.btn_pick_caption = RoundButton(
            vbuttons, "Posisi", lambda: self.app.pick_region("caption", follow_mode=True),
            kind="ghost", glyph=ICON_TARGET, height=24, font_size=8, padx=8, radius=7,
        )
        self.btn_pick_caption.pack(side="left")
        self.btn_start_voice = RoundButton(
            vbuttons, "Mulai Suara", lambda: self.app.toggle_mode("voice"),
            kind="accent", glyph=ICON_PLAY, height=24, font_size=8, padx=10, radius=7,
        )
        self.btn_start_voice.pack(side="left", padx=(px(5), 0))

        vtr_box = tk.Frame(vbody, bg=theme.FIELD, highlightbackground=theme.BORDER,
                           highlightcolor=theme.BORDER, highlightthickness=1)
        vtr_box.pack(fill="x", pady=(px(6), 0))
        self.vtr_box = vtr_box
        vtr_inner = tk.Frame(vtr_box, bg=theme.FIELD)
        vtr_inner.pack(fill="x", padx=px(8), pady=px(5))
        vtr_head = tk.Frame(vtr_inner, bg=theme.FIELD)
        vtr_head.pack(fill="x")
        caps_label(vtr_head, "Terjemahan suara", bg=theme.FIELD).pack(side="left")
        self.btn_copy_vtr = RoundButton(vtr_head, "Salin", self.app.copy_voice_translations,
                                        kind="ghost", height=20, font_size=7, padx=6, radius=5)
        self.btn_copy_vtr.pack(side="right")
        self.vtr_count_var = tk.StringVar(value="0 baris")
        tk.Label(vtr_head, textvariable=self.vtr_count_var, bg=theme.FIELD, fg=theme.MUTED,
                 font=theme.font(7, "bold"), anchor="e").pack(side="right", padx=(0, px(6)))
        self.vtr_translation_texts: list[str] = []

        vtr_text_row = tk.Frame(vtr_inner, bg=theme.FIELD)
        vtr_text_row.pack(fill="x", pady=(px(4), 0))
        vtr_text_row.grid_columnconfigure(0, weight=1)
        vtr_text_row.grid_columnconfigure(1, minsize=px(8))
        vtr_text_row.grid_rowconfigure(0, weight=1)
        self.vtr_text = tk.Text(
            vtr_text_row, height=3, wrap="word", bg=theme.FIELD, fg=theme.MUTED,
            font=theme.font(9), relief="flat", bd=0, highlightthickness=0,
            padx=0, pady=0, insertwidth=0, cursor="arrow", takefocus=0,
            selectbackground=theme.ACCENT_DARK, selectforeground=theme.TEXT,
            spacing1=px(1), spacing3=px(2), state="disabled",
        )
        self.vtr_text.grid(row=0, column=0, sticky="nsew")
        self.vtr_vsb = ttk.Scrollbar(
            vtr_text_row, orient="vertical", command=self.vtr_text.yview, style="Dark.Vertical.TScrollbar"
        )
        self.vtr_vsb.grid(row=0, column=1, sticky="ns", padx=(px(4), 0))
        self.vtr_text.configure(yscrollcommand=self.vtr_vsb.set)
        self.vtr_text.tag_configure("empty", foreground=theme.MUTED)
        self.vtr_text.tag_configure("line", foreground=theme.TEXT)
        self._set_vtr_text(VOICE_TR_EMPTY, empty=True)
        self.vtr_vsb.grid_remove()

        self.voice_hint_var = tk.StringVar(value="")
        voice_hint_lbl = tk.Label(vbody, textvariable=self.voice_hint_var, bg=theme.SURFACE, fg=theme.FAINT,
                                  font=theme.font(7), justify="left", anchor="w")
        voice_hint_lbl.pack(fill="x", pady=(px(3), 0))
        vbody.bind("<Configure>", lambda e: voice_hint_lbl.configure(wraplength=max(px(200), e.width - px(2))))

    def _build_stats(self, parent: tk.Misc) -> None:
        card = Card(parent, padx=10, pady=6)
        self._stats_card = card
        grid = tk.Frame(card.body, bg=theme.SURFACE)
        grid.pack(fill="x")
        for col in range(3):
            grid.grid_columnconfigure(col, weight=1, uniform="stat")
        self.tiles = []
        for index in range(6):
            tile = _MiniStat(grid)
            tile.grid(
                row=index // 3, column=index % 3, sticky="ew",
                padx=(0 if index % 3 == 0 else px(4), 0),
                pady=(0 if index < 3 else px(4), 0),
            )
            self.tiles.append(tile)

    def show_stats(self, visible: bool) -> None:
        card = self._stats_card
        if card is None:
            return
        if visible:
            if not card.winfo_manager():
                card.pack(fill="x", pady=(px(5), 0), after=self.voice_card.master)
        elif card.winfo_manager():
            card.pack_forget()

    def _build_tools(self, parent: tk.Misc) -> None:
        card = Card(parent, padx=10, pady=5)
        card.pack(fill="x", pady=(px(5), 0))
        body = card.body
        tk.Label(body, text="ALAT", bg=theme.SURFACE, fg=theme.MUTED, font=theme.font(7, "bold"), anchor="w").pack(fill="x")
        grid = tk.Frame(body, bg=theme.SURFACE)
        grid.pack(fill="x", pady=(px(4), 0))
        for col in (0, 1):
            grid.grid_columnconfigure(col, weight=1, uniform="quick")
        specs = (
            ("Pindai layar", ICON_SEARCH, self.app.task_probe),
            ("Daftar model", ICON_LIST, self.app.task_models),
            ("Perangkat audio", ICON_VOICE, self.app.task_devices),
            ("Muat ulang", ICON_REFRESH, self.app.reload_config),
        )
        self.quick_buttons: list[RoundButton] = []
        for index, (text, glyph, command) in enumerate(specs):
            btn = RoundButton(grid, text, command, kind="ghost", glyph=glyph, height=24,
                              font_size=8, padx=8, radius=7, stretch=True)
            btn.grid(row=index // 2, column=index % 2, sticky="ew",
                     padx=(0 if index % 2 == 0 else px(4), px(4) if index % 2 == 0 else 0), pady=px(1))
            self.quick_buttons.append(btn)

    # ------------------------------------------------------------------ updates
    def refresh_config_labels(self) -> None:
        cfg = self.app.cfg
        region = cfg.region()
        if region:
            self.region_value_var.set(
                f"Area x={region['left']} y={region['top']} · {region['width']}×{region['height']} px"
            )
        else:
            self.region_value_var.set("Area belum dipilih — klik Area")
        box = cfg.get("voice.caption_box")
        if isinstance(box, dict) and all(k in box for k in ("left", "top", "width")):
            self.caption_value_var.set(f"Caption x={box['left']} y={box['top']} · lebar {box['width']} px")
        else:
            self.caption_value_var.set("Caption otomatis — bawah tengah layar")
        auto_clip = "aktif" if cfg.get("gui.auto_translate_clipboard", True) else "nonaktif"
        style = str(cfg.get("language.style", "") or "").strip()
        style_note = f" · gaya: {style}" if style else ""
        self.ocr_hint_var.set(
            f"Target: {cfg.get('language.target')}{style_note} · model: {cfg.get('api.model')} · Auto Ctrl+C: {auto_clip}"
        )
        self.voice_hint_var.set(
            f"Bahasa STT: {cfg.get('voice.language')} · model STT: {cfg.get('voice.stt_model')}"
        )
        # Keep the idle placeholder's target language in sync with the active profile.
        if (
            self._ocr_placeholder
            and self._ocr_can_edit()
            and self.ocr_tr_text.focus_get() is not self.ocr_tr_text
        ):
            wanted = self._ocr_placeholder_text()
            if self.ocr_tr_text.get("1.0", "end-1c") != wanted:
                self._set_ocr_text(wanted, empty=True)

    def set_hero(self, title: str, sub: str, color: str) -> None:
        self.hero_title_var.set(title)
        self.hero_sub_var.set(sub)
        self.hero_dot.itemconfigure(self._dot_item, fill=color)

    def set_timer(self, text: str) -> None:
        self.hero_timer_var.set(text)

    def set_error(self, text: str) -> None:
        self.hero_error_var.set(f"Galat: {text}" if text else "")
        if text and not self._error_shown:
            self.hero_error_lbl.pack(fill="x", padx=(px(17), 0), pady=(px(2), 0))
            self._error_shown = True
        elif not text and self._error_shown:
            self.hero_error_lbl.pack_forget()
            self._error_shown = False

    def prepare_mode(self, mode: str) -> None:
        self._mode = mode
        for tile in self.tiles:
            tile.set("—", "")
        self.refresh_config_labels()
        if mode == "ocr":
            self._ocr_translating = False
            self.apply_ocr_translations([])
            self._ocr_box_revealed = False
        elif mode == "voice":
            self.apply_voice_translations([])
        self._refresh_ocr_controls()

    # ------------------------------------------------------------------ OCR box editing / manual translation
    def _ocr_can_edit(self) -> bool:
        """Manual paste/typing is available whenever the OCR child does not own the box."""
        return self.app.mode != "ocr" and not self._ocr_translating

    def _ocr_placeholder_text(self) -> str:
        if self.app.mode == "ocr":
            return OCR_TR_EMPTY
        target = str(self.app.cfg.get("language.target", "Indonesian"))
        return OCR_MANUAL_EMPTY.format(target=target)

    def _configure_ocr_text_state(self, editable: bool) -> None:
        widget = self.ocr_tr_text
        if editable:
            widget.configure(state="normal", cursor="xterm", takefocus=1, insertwidth=1)
        else:
            widget.configure(state="disabled", cursor="arrow", takefocus=0, insertwidth=0)
        self._ocr_editable = editable

    def _refresh_ocr_controls(self) -> None:
        editable = self._ocr_can_edit()
        if editable and self._ocr_placeholder:
            wanted = self._ocr_placeholder_text()
            if self.ocr_tr_text.get("1.0", "end-1c") != wanted:
                self._set_ocr_text(wanted, empty=True)
        self._configure_ocr_text_state(editable)
        self.btn_translate_ocr.set_enabled(editable)
        auto_clip = bool(self.app.cfg.get("gui.auto_translate_clipboard", True))
        self.btn_auto_clip.set_kind("soft" if auto_clip else "ghost")

    def _set_ocr_text(self, content: str, *, empty: bool, pad_tail: bool = False) -> None:
        widget = self.ocr_tr_text
        self._configure_ocr_text_state(True)
        widget.delete("1.0", "end")
        if content:
            widget.insert("end", content, "empty" if empty else "line")
        if pad_tail:
            widget.insert("end", "\n", "line")
        widget.yview_moveto(0.0)
        self._ocr_placeholder = empty
        self.ocr_tr_var.set(content)
        self._configure_ocr_text_state(self._ocr_can_edit())

    def _show_ocr_placeholder(self) -> None:
        if self._ocr_translating:
            return
        self._set_ocr_text(self._ocr_placeholder_text(), empty=True)
        if self.ocr_tr_text.focus_get() is self.ocr_tr_text:
            # An empty box that keeps focus shows the caret for typing, not the hint.
            self.ocr_tr_text.delete("1.0", "end")
            self._ocr_placeholder = False
            self.ocr_tr_var.set("")

    def _build_ocr_menu(self) -> None:
        menu = tk.Menu(
            self, tearoff=0, bg=theme.SURFACE_HI, fg=theme.TEXT,
            activebackground=theme.ACCENT_DARK, activeforeground=theme.TEXT,
            bd=0, relief="flat", font=theme.font(8),
        )
        menu.add_command(label="Tempel & terjemahkan", command=self._paste_and_translate)
        menu.add_command(label="Terjemahkan teks di kotak", command=self.translate_ocr_editor)
        menu.add_separator()
        menu.add_command(label="Salin semua", command=self._copy_ocr_all)
        menu.add_command(label="Hapus teks", command=self._clear_ocr_editor)
        self._ocr_menu = menu

    def _on_ocr_context_menu(self, event):
        editable = self._ocr_can_edit()
        editable_state = "normal" if editable else "disabled"
        self._ocr_menu.entryconfigure(0, state=editable_state)
        self._ocr_menu.entryconfigure(1, state=editable_state)
        self._ocr_menu.entryconfigure(3, state="normal")
        self._ocr_menu.entryconfigure(4, state=editable_state)
        try:
            self._ocr_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self._ocr_menu.grab_release()
        return "break"

    def _on_ocr_focus_in(self, _event=None) -> None:
        if self._ocr_placeholder and self._ocr_can_edit():
            self.ocr_tr_text.delete("1.0", "end")
            self._ocr_placeholder = False
            self.ocr_tr_var.set("")

    def _on_ocr_focus_out(self, _event=None) -> None:
        if not self._ocr_can_edit() or self._ocr_placeholder:
            return
        if not self.ocr_tr_text.get("1.0", "end-1c").strip():
            self._show_ocr_placeholder()

    def _on_ocr_paste(self, _event=None):
        # Ctrl+V / Shift+Insert: translate the clipboard instead of inserting it raw.
        if self._ocr_can_edit():
            self._paste_and_translate()
        return "break"

    def _on_ocr_translate_key(self, _event=None):
        self.translate_ocr_editor()
        return "break"

    def _on_ocr_select_all(self, _event=None):
        if self._ocr_can_edit() and not self._ocr_placeholder:
            self.ocr_tr_text.tag_add("sel", "1.0", "end-1c")
            self.ocr_tr_text.mark_set("insert", "end-1c")
        return "break"

    def _paste_and_translate(self) -> None:
        if not self._ocr_can_edit():
            self.app.toast("Hentikan mode OCR dulu sebelum menerjemahkan teks manual.", "warn")
            return
        text = read_clipboard_text()
        if not (text or "").strip():
            try:
                text = self.clipboard_get()
            except tk.TclError:
                text = ""
        if not (text or "").strip():
            self.app.toast("Clipboard kosong — salin teks yang mau diterjemahkan dulu.", "warn")
            return
        self.app.manual_translate(text)

    def translate_ocr_editor(self) -> None:
        """Translate the text currently typed or pasted into the OCR box."""
        if not self._ocr_can_edit():
            self.app.toast("Hentikan mode OCR dulu sebelum menerjemahkan teks manual.", "warn")
            return
        if self._ocr_placeholder:
            self.app.toast("Tempel atau ketik teks yang mau diterjemahkan dulu.", "warn")
            return
        text = self.ocr_tr_text.get("1.0", "end-1c").strip()
        if not text:
            self.app.toast("Tempel atau ketik teks yang mau diterjemahkan dulu.", "warn")
            return
        self.app.manual_translate(text)

    def _clear_ocr_editor(self) -> None:
        if not self._ocr_can_edit():
            return
        self._ocr_translating = False
        self.ocr_translation_texts = []
        self._set_ocr_text(self._ocr_placeholder_text(), empty=True)
        self.ocr_tr_count_var.set("0 baris")
        self._refresh_ocr_controls()

    def _copy_ocr_all(self) -> None:
        if self._ocr_placeholder:
            self.app.toast("Belum ada terjemahan layar untuk disalin.", "warn")
            return
        text = self.ocr_tr_text.get("1.0", "end-1c").strip("\n")
        if not text.strip():
            self.app.toast("Belum ada terjemahan layar untuk disalin.", "warn")
            return
        if not self.app._write_clipboard(text.replace("\n", "\r\n")):
            self.app.toast("Clipboard tidak tersedia.", "danger")
            return
        self.app.toast("Teks di kotak terjemahan disalin ke clipboard.", "success")

    def begin_manual_translation(self, source: str) -> None:
        """Show a pending state while pasted/typed text is being translated."""
        self._ocr_translating = True
        self._manual_source = source
        self.ocr_translation_texts = []
        self.ocr_tr_count_var.set("…")
        self._set_ocr_text(OCR_TRANSLATING, empty=True)
        self._refresh_ocr_controls()

    def apply_manual_translation(self, texts: list[str]) -> None:
        """Show the manual translation result; the box stays editable for the next paste."""
        self._ocr_translating = False
        clean = [str(text).strip() for text in texts if str(text).strip()]
        self.ocr_translation_texts = clean
        content = "\n".join(clean) if clean else self._ocr_placeholder_text()
        self._set_ocr_text(content, empty=not clean)
        self.ocr_tr_count_var.set(f"{len(clean)} baris" if clean else "0 baris")
        if clean:
            if not self._ocr_box_revealed:
                self._ocr_box_revealed = True
                self.after_idle(self.reveal_ocr_translations)
            self._follow_ocr_tail()
        self._refresh_ocr_controls()

    def manual_translation_failed(self, source: str, _message: str = "") -> None:
        """Put the source text back so it can be edited or retried after an error."""
        self._ocr_translating = False
        self.ocr_translation_texts = []
        self.ocr_tr_count_var.set("0 baris")
        self._set_ocr_text(source, empty=False)
        self._refresh_ocr_controls()

    def apply_ocr_translations(self, items: list[dict]) -> None:
        """Replace the OCR translation box with the latest translated lines from the child process."""
        texts: list[str] = []
        for item in items or []:
            text = str(item.get("text") or "").strip() if isinstance(item, dict) else str(item or "").strip()
            if text:
                texts.append(text)
        self.ocr_translation_texts = texts
        self._ocr_translating = False
        # One translated line per row; blank lines made the OCR box look sparse.
        content = "\n".join(texts) if texts else self._ocr_placeholder_text()
        self._set_ocr_text(content, empty=not texts)
        if texts:
            # Only when the text overflows: one trailing blank line gives the
            # bottom-anchored view room to align to whole lines instead of
            # clipping the final wrapped line of the previous item.
            try:
                self.update_idletasks()
                first, last = self.ocr_tr_text.yview()
                if first > 0.0001 or last < 0.999:
                    self._set_ocr_text(content, empty=False, pad_tail=True)
            except tk.TclError:
                pass
        self.ocr_tr_count_var.set(f"{len(texts)} baris" if texts else "0 baris")
        if texts:
            self._follow_ocr_tail()
            if not self._ocr_box_revealed:
                self._ocr_box_revealed = True
                self.after_idle(self.reveal_ocr_translations)
        self._refresh_ocr_controls()

    def _set_vtr_text(self, content: str, *, empty: bool) -> None:
        widget = self.vtr_text
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.insert("end", content, "empty" if empty else "line")
        widget.configure(state="disabled")
        widget.yview_moveto(0.0)

    def apply_voice_translations(self, items: list[dict]) -> None:
        """Replace the voice translation box with the latest translated items from the child process."""
        texts: list[str] = []
        caption_text: str | None = None
        for item in items or []:
            text = str(item.get("text") or "").strip() if isinstance(item, dict) else str(item or "").strip()
            source = str(item.get("source") or "").strip()
            if text:
                # Simpan item terakhir sebagai caption_box display (caption box menampilkan caption terakhir)
                caption_text = text
                # Format untuk box terjemahan
                if source:
                    texts.append(f"[{source}] → {text}")
                else:
                    texts.append(text)
        self.vtr_translation_texts = texts
        content = "\n\n".join(texts) if texts else VOICE_TR_EMPTY
        self._set_vtr_text(content, empty=not texts)
        self.vtr_count_var.set(f"{len(texts)} baris" if texts else "0 baris")
        if texts:
            self._follow_vtr_tail()
        # Update caption box dengan terjemahan jika ada
        if caption_text:
            self.caption_value_var.set(caption_text)

    def _follow_vtr_tail(self) -> None:
        """Keep the newest (bottom) lines in view when the voice translation text overflows."""
        try:
            self.update_idletasks()
            _first, last = self.vtr_text.yview()
            if last < 1.0:
                self.vtr_text.yview_moveto(1.0)
            self._update_vtr_scrollbar()
        except tk.TclError:
            pass

    def _update_vtr_scrollbar(self) -> None:
        first, last = self.vtr_text.yview()
        overflow = first > 0.0001 or last < 0.999
        if overflow:
            self.vtr_vsb.grid()
        else:
            self.vtr_vsb.grid_remove()

    def _follow_ocr_tail(self) -> None:
        """Keep the newest (bottom) lines in view when the text overflows the box."""
        try:
            self.update_idletasks()
            _first, last = self.ocr_tr_text.yview()
            if last < 1.0:
                self.ocr_tr_text.yview_moveto(1.0)
            self._update_ocr_scrollbar()
        except tk.TclError:
            pass

    def _update_ocr_scrollbar(self) -> None:
        first, last = self.ocr_tr_text.yview()
        overflow = first > 0.0001 or last < 0.999
        if overflow:
            self.ocr_tr_vsb.grid()
        else:
            self.ocr_tr_vsb.grid_remove()

    def _ocr_text_wheel(self, event):
        first, last = self.ocr_tr_text.yview()
        delta = int(-event.delta / 120)
        if first <= 0.0 and last >= 1.0:
            if self.scroll._scrollable:
                self.scroll.canvas.yview_scroll(delta, "units")
        else:
            self.ocr_tr_text.yview_scroll(delta, "units")
        return "break"

    def reveal_ocr_translations(self) -> None:
        """Scroll the dashboard once so the translation box is fully visible."""
        try:
            self.update_idletasks()
            canvas = self.scroll.canvas
            view_h = canvas.winfo_height()
            bbox = canvas.bbox("all")
            if view_h <= 10 or not bbox:
                return
            region_h = max(1, bbox[3] - bbox[1])
            if region_h <= view_h:
                return
            box_top = self.ocr_tr_box.winfo_rooty() - self.scroll.inner.winfo_rooty()
            box_h = self.ocr_tr_box.winfo_height()
            box_bottom = box_top + box_h + px(12)
            top = canvas.canvasy(0)
            if box_top >= top and box_bottom <= top + view_h:
                return
            if box_h + px(12) <= view_h:
                target = box_bottom - view_h
            else:
                target = box_top - px(8)
            target = max(0, min(region_h - view_h, target))
            canvas.yview_moveto(target / region_h)
        except tk.TclError:
            pass

    def apply_ocr_stat(self, match) -> None:
        if len(self.tiles) < 6:
            return
        fps, ms, lines, pending, hits, total, pct, reqs, tokens = match.groups()[:9]
        self.tiles[0].set(f"{fps}/s", "frame / detik")
        self.tiles[1].set(f"{int(ms)} ms", "per tangkapan")
        self.tiles[2].set(str(int(lines)), f"{int(pending)} menunggu")
        self.tiles[3].set(f"{pct}%", f"{hits}/{total} hit")
        self.tiles[4].set(f"{reqs} req", "Groq API")
        self.tiles[5].set(fmt_tokens(int(tokens)), "token")

    def apply_voice_stat(self, match) -> None:
        if len(self.tiles) < 6:
            return
        audio, segments, stt_ms, caps, translated, queue_n, hits, total, pct, reqs, tokens, _dropped = match.groups()[:12]
        self.tiles[0].set(f"{audio} s", "audio diproses")
        self.tiles[1].set(str(int(segments)), f"antre {queue_n}")
        self.tiles[2].set(f"{int(stt_ms)} ms", "Whisper lokal")
        self.tiles[3].set(f"{caps}/{translated}", "caption / terjemahan")
        self.tiles[4].set(f"{pct}%", f"{hits}/{total} hit")
        self.tiles[5].set(f"{reqs} req", f"{fmt_tokens(int(tokens))} tok")

    def update_groq(self, requests: int, tokens: int) -> None:
        if len(self.tiles) < 6:
            return
        if self._mode == "ocr":
            self.tiles[4].set(f"{requests} req", "Groq API")
            self.tiles[5].set(fmt_tokens(tokens), "token")
        elif self._mode == "voice":
            self.tiles[5].set(f"{requests} req", f"{fmt_tokens(tokens)} tok")

    def refresh_controls(self) -> None:
        app = self.app
        mode, task, stopping = app.mode, app.task, app.stopping
        busy = mode is not None or task is not None

        if mode == "ocr":
            self.btn_start_ocr.set_text("Hentikan", ICON_STOP)
            self.btn_start_ocr.set_kind("danger")
            self.btn_start_ocr.set_enabled(not stopping)
        else:
            self.btn_start_ocr.set_text("Mulai OCR", ICON_PLAY)
            self.btn_start_ocr.set_kind("accent")
            self.btn_start_ocr.set_enabled(not busy)

        if mode == "voice":
            self.btn_start_voice.set_text("Hentikan", ICON_STOP)
            self.btn_start_voice.set_kind("danger")
            self.btn_start_voice.set_enabled(not stopping)
        else:
            self.btn_start_voice.set_text("Mulai Suara", ICON_PLAY)
            self.btn_start_voice.set_kind("accent")
            self.btn_start_voice.set_enabled(not busy)

        self.btn_pick_ocr.set_enabled(not busy)
        self.btn_pick_caption.set_enabled(not busy)
        for button in self.quick_buttons:
            button.set_enabled(not busy)
        self._refresh_ocr_controls()
