"""Anu — Minimal, futuristic, glassmorphism floating Windows desktop AI assistant UI.

All agent/memory/voice/media execution lives in skydive.controller.AgentController.
This module renders the floating pill, detached caption pill, and hidden Settings window.
"""
from __future__ import annotations

import ctypes
import queue
import sys
import tkinter as tk
from tkinter import ttk

from .controller import (
    LANGUAGE_CHOICES,
    MODEL_CHOICES,
    SPEED_PRESETS,
    VOICE_PRESETS,
    WHISPER_CHOICES,
    AgentController,
)
from .providers import FREE_PROVIDERS
from .tools.desktop import open_url_in_browser
from .ui_widgets import (
    EqBarsCanvas,
    OrbCanvas,
    RoundedButton,
    SpinnerCanvas,
    ToggleSwitch,
    WaveformCanvas,
    apply_frosted_backdrop,
    apply_smooth_window,
    draw_anu_logo,
    draw_round_rect,
    force_hwnd_topmost,
)

# Transparent chroma key for true rounded glass corners on Windows
CHROMA = "#010203"

# Theme palettes (Borderless Pure Transparent Liquid Glass + White Text)
THEMES = {
    "blue": {"accent": "#38bdf8", "glow": "", "dot_alt": "#60a5fa"},
    "purple": {"accent": "#a78bfa", "glow": "", "dot_alt": "#818cf8"},
    "pink": {"accent": "#f472b6", "glow": "", "dot_alt": "#ec4899"},
}

PILL_BG = CHROMA
PILL_INNER = "#1a2336"
PILL_LINE = "#28354e"
CAPTION_BG = "#101726"
SET_BG = "#0f172a"
SET_SIDE = "#151f33"
SET_CARD = "#1b273e"
SET_ACTIVE = "#273654"
TEXT = "#ffffff"
SUB = "#e2e8f0"
MUTED = "#cbd5e1"
GREEN = "#22c55e"
RED = "#ef4444"
PLACEHOLDER = "Ask Anu anything..."

UI_STYLES = {
    "liquid_glass": {
        "label": "Liquid Glass",
        "pill_fill": CHROMA,
        "backdrop_tint": "#0b1220",
        "backdrop_alpha": 0x2E,
        "rim_outer": "#64748b",
        "rim_inner": "#334155",
        "cap_bg": "#101726",
        "cap_alpha": 0.78,
        "fg": "#ffffff",
        "sub": "#e2e8f0",
        "wave": "#ffffff",
    },
    "mac_island": {
        "label": "Mac Island Dark",
        "pill_fill": "#0a0c10",
        "backdrop_tint": "#0a0c10",
        "backdrop_alpha": 0xD0,
        "rim_outer": "",
        "rim_inner": "",
        "cap_bg": "#0c0f15",
        "cap_alpha": 0.94,
        "fg": "#f8fafc",
        "sub": "#94a3b8",
        "wave": "#cbd5e1",
    },
    "white_minimal": {
        "label": "White Minimal",
        "pill_fill": "#ffffff",
        "backdrop_tint": "#ffffff",
        "backdrop_alpha": 0xD8,
        "rim_outer": "",
        "rim_inner": "",
        "cap_bg": "#ffffff",
        "cap_alpha": 0.96,
        "fg": "#0f172a",
        "sub": "#475569",
        "wave": "#1e293b",
    },
}

ISLAND_SIZES = {
    "idle": (456, 62),
    "listening": (476, 66),
    "understanding": (442, 62),
    "working": (468, 64),
    "completed": (468, 64),
    "error": (476, 66),
    "music": (492, 68),
}


def _dpi_aware() -> None:
    if sys.platform.startswith("win"):
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass


class AnuFloatingUI:
    def __init__(self, settings=None):
        _dpi_aware()
        self.ctrl = AgentController(settings=settings)
        self.state = "idle"
        self._caption_text = ""
        self._caption_dot = ""
        self._done_timer: str | None = None
        self._anim_timer: str | None = None
        self._drag_offset = (0, 0)
        self._has_placeholder = True
        self._settings_win: tk.Toplevel | None = None
        self._email_win: tk.Toplevel | None = None
        self._settings_tab = "general"
        self._mic_choices: list[tuple[int | None, str]] = [(None, "Default Microphone")]
        self._gate_active = False
        self._user_minimized = False
        self._last_cap_draw = 0.0
        self._hl_timer: str | None = None
        self._hl_words: list[tuple[int, int]] = []
        self._hl_idx = 0
        self._hl_step_ms = 280
        self._full_reply_text = ""
        self._last_user_speech = ""
        self._last_partial_norm = ""
        self._esc_listener = None
        self._last_esc_ts = 0.0

        # Palette tokens
        self.accent = THEMES["blue"]["accent"]
        self.glow = THEMES["blue"]["glow"]

        # Main floating pill window
        self.root = tk.Tk()
        self.root.title("Anu")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.configure(bg=CHROMA)
        try:
            self.root.wm_attributes("-transparentcolor", CHROMA)
        except Exception:
            pass
        try:
            self.root.attributes("-alpha", 1.0)
        except Exception:
            pass

        self.pill_w, self.pill_h = ISLAND_SIZES["idle"]
        self._morph_timer: str | None = None
        self._pill_fill = PILL_BG
        sw = self.root.winfo_screenwidth()
        x = max(8, (sw - self.pill_w) // 2)
        self.root.geometry(f"{self.pill_w}x{self.pill_h}+{x}+10")

        self._build_pill()
        self._build_caption_window()
        self._bind_hotkeys()

        # Paint immediately before background controller warmup
        self.root.update()
        apply_smooth_window(self.root, "")
        apply_frosted_backdrop(self.root, "#0b1220", alpha=0x2E)
        self._render_state("idle")
        self.ctrl.start()

        self.root.after(30, self._drain_events)
        self.root.after(1200, self._keep_on_top)
        self.root.after(120000, self._periodic_trim)

    # ------------------------------------------------------------------ Pill construction
    def _build_pill(self) -> None:
        self.pill_canvas = tk.Canvas(
            self.root, width=self.pill_w, height=self.pill_h,
            bg=CHROMA, highlightthickness=0, bd=0
        )
        self.pill_canvas.pack(fill="both", expand=True)
        self._draw_pill_bg()

        # Left header: Anu logo + online status dot + subtle divider (persistent across states)
        self.logo_cv = tk.Canvas(
            self.pill_canvas, width=30, height=30, bg=PILL_BG, highlightthickness=0, cursor="hand2"
        )
        draw_anu_logo(self.logo_cv, 15, 15, s=10.5, fg=TEXT)
        self._logo_win_id = self.pill_canvas.create_window(30, self.pill_h // 2, window=self.logo_cv)

        self.status_dot_cv = tk.Canvas(self.pill_canvas, width=10, height=10, bg=PILL_BG, highlightthickness=0)
        self.status_dot_id = self.status_dot_cv.create_oval(1, 1, 9, 9, fill=GREEN, outline="")
        self._dot_win_id = self.pill_canvas.create_window(54, self.pill_h // 2, window=self.status_dot_cv)

        self._div_line_id = self.pill_canvas.create_line(68, 13, 68, self.pill_h - 13, fill=PILL_LINE, width=1)

        # Logo double-click or right-click on Anu -> open Settings; single-drag -> move pill
        for w in (self.logo_cv, self.status_dot_cv, self.pill_canvas):
            w.bind("<ButtonPress-1>", self._start_drag)
            w.bind("<B1-Motion>", self._on_drag)
        self.logo_cv.bind("<Double-Button-1>", lambda _e: self.toggle_settings())
        self.logo_cv.bind("<Enter>", lambda _e: draw_anu_logo(self.logo_cv, 15, 15, s=10.5, fg=self.accent))
        self.logo_cv.bind("<Leave>", lambda _e: draw_anu_logo(self.logo_cv, 15, 15, s=10.5, fg=TEXT))

        def _on_right_click(e) -> None:
            if e.widget is getattr(self, "entry", None):
                return
            if self._settings_win and self._settings_win.winfo_exists():
                if str(e.widget).startswith(str(self._settings_win)):
                    return
            self.toggle_settings()

        self.root.bind("<Button-3>", _on_right_click)

        # Dynamic state container inside the pill (right of divider)
        body_w = self.pill_w - 88
        body_h = self.pill_h - 12
        self.body = tk.Frame(self.pill_canvas, bg=PILL_BG, width=body_w, height=body_h)
        self.body.pack_propagate(False)
        self._body_win_id = self.pill_canvas.create_window(
            78 + body_w // 2, self.pill_h // 2, window=self.body, width=body_w, height=body_h
        )

        self._build_state_frames()

    def _draw_pill_bg(self) -> None:
        self.pill_canvas.delete("pill_bg")
        r = max(18, (self.pill_h - 2) // 2)
        st = UI_STYLES.get(self.ctrl.ui_style, UI_STYLES["liquid_glass"])
        rim_out = st.get("rim_outer", "")
        rim_in = st.get("rim_inner", "")
        draw_round_rect(self.pill_canvas, 1, 1, self.pill_w - 1, self.pill_h - 1, r=r,
                        fill=self._pill_fill, outline=rim_out, width=1 if rim_out else 0, tags="pill_bg")
        if rim_in:
            draw_round_rect(self.pill_canvas, 2, 2, self.pill_w - 2, self.pill_h - 2, r=max(16, r - 1),
                            fill="", outline=rim_in, width=1, tags="pill_bg")
        self.pill_canvas.tag_lower("pill_bg")

    def _morph_pill(self, target_w: int, target_h: int) -> None:
        if self._morph_timer:
            try:
                self.root.after_cancel(self._morph_timer)
            except Exception:
                pass
            self._morph_timer = None
        if self.pill_w == target_w and self.pill_h == target_h:
            return
        self._morph_step(target_w, target_h, step=0, total=6)

    def _morph_step(self, target_w: int, target_h: int, step: int, total: int) -> None:
        self._morph_timer = None
        if self.ctrl._closing:
            return
        if step >= total:
            nw, nh = target_w, target_h
        else:
            nw = int(round(self.pill_w + (target_w - self.pill_w) * 0.42))
            nh = int(round(self.pill_h + (target_h - self.pill_h) * 0.42))
        old_w = self.pill_w
        self.pill_w, self.pill_h = nw, nh
        self.pill_canvas.configure(width=nw, height=nh)
        cy = nh // 2
        self.pill_canvas.coords(self._logo_win_id, 30, cy)
        self.pill_canvas.coords(self._dot_win_id, 54, cy)
        self.pill_canvas.coords(self._div_line_id, 68, 12, 68, nh - 12)
        body_w = nw - 88
        body_h = nh - 12
        self.body.configure(width=body_w, height=body_h)
        self.pill_canvas.itemconfigure(self._body_win_id, width=body_w, height=body_h)
        self.pill_canvas.coords(self._body_win_id, 78 + body_w // 2, cy)
        self._draw_pill_bg()

        try:
            sw = self.root.winfo_screenwidth()
            cur_x = self.root.winfo_x()
            cur_y = self.root.winfo_y()
            nx = max(8, min(sw - nw - 8, cur_x - (nw - old_w) // 2))
            self.root.geometry(f"{nw}x{nh}+{nx}+{cur_y}")
            if self.cap_win.winfo_viewable():
                self._position_caption(self.cap_win.winfo_width(), self.cap_win.winfo_height())
        except Exception:
            pass

        if nw != target_w or nh != target_h:
            self._morph_timer = self.root.after(16, lambda: self._morph_step(target_w, target_h, step + 1, total))

    def _build_state_frames(self) -> None:
        self.state_frames: dict[str, tk.Frame] = {}

        # ---- 1. IDLE: ONLY mic button, compact text input, send button
        f_idle = tk.Frame(self.body, bg=PILL_BG)
        self.state_frames["idle"] = f_idle

        mic_btn = self._circle_btn(f_idle, kind="mic", cmd=self._on_mic_click, bg=PILL_INNER)
        mic_btn.pack(side="left", padx=(2, 8))

        inp_cv = tk.Canvas(f_idle, width=264, height=38, bg=PILL_BG, highlightthickness=0)
        draw_round_rect(inp_cv, 1, 1, 263, 37, r=18, fill=PILL_INNER, outline="", width=0)
        self.entry_var = tk.StringVar(value=PLACEHOLDER)
        self.entry = tk.Entry(
            inp_cv, textvariable=self.entry_var, bg=PILL_INNER, fg=MUTED,
            insertbackground=self.accent, relief="flat", font=("Segoe UI", 10), bd=0
        )
        inp_cv.create_window(132, 19, window=self.entry, width=236, height=24)
        inp_cv.pack(side="left", padx=(0, 8))

        self.entry.bind("<FocusIn>", self._clear_placeholder)
        self.entry.bind("<FocusOut>", self._restore_placeholder)
        self.entry.bind("<Return>", lambda _e: self._on_send())

        send_btn = self._circle_btn(f_idle, kind="send", cmd=self._on_send, bg=PILL_INNER)
        send_btn.pack(side="left")

        # ---- 2. LISTENING: glowing mic + live audio waveform + Esc
        f_listen = tk.Frame(self.body, bg=PILL_BG)
        self.state_frames["listening"] = f_listen

        self.listen_mic = self._circle_btn(f_listen, kind="mic", cmd=self.ctrl.cancel, bg="#172d4d", ring=self.accent)
        self.listen_mic.pack(side="left", padx=(2, 10))

        self.mic_wave = WaveformCanvas(f_listen, width=254, height=36, bars=28, bg=PILL_BG, color="#ffffff", accent=self.accent)
        self.mic_wave.pack(side="left", padx=(0, 10))

        self._esc_pill(f_listen, self._on_escape).pack(side="right", padx=(0, 4))
        self._stop_btn(f_listen, self._on_escape).pack(side="right", padx=(0, 4))

        # ---- 3. UNDERSTANDING: subtle orb animation + label + Esc
        f_think = tk.Frame(self.body, bg=PILL_BG)
        self.state_frames["understanding"] = f_think

        self.think_orb = OrbCanvas(f_think, size=34, bg=PILL_BG, c1=self.accent, c2="#8b5cf6")
        self.think_orb.pack(side="left", padx=(6, 12))

        tk.Label(f_think, text="Understanding...", fg=TEXT, bg=PILL_BG, font=("Segoe UI Semibold", 10)).pack(side="left")
        self._esc_pill(f_think, self._on_escape).pack(side="right", padx=(0, 4))
        self._stop_btn(f_think, self._on_escape).pack(side="right", padx=(0, 4))

        # ---- 4. WORKING: spinning circular indicator + action title/detail + Esc
        f_work = tk.Frame(self.body, bg=PILL_BG)
        self.state_frames["working"] = f_work

        self.spinner = SpinnerCanvas(f_work, size=34, bg=PILL_BG, track="#334155", arc=self.accent)
        self.spinner.pack(side="left", padx=(6, 12))

        wcol = tk.Frame(f_work, bg=PILL_BG)
        wcol.pack(side="left", fill="x", expand=True)
        tk.Label(wcol, text="Working...", fg=TEXT, bg=PILL_BG, font=("Segoe UI Semibold", 10), anchor="w").pack(fill="x")
        self.work_sub = tk.Label(wcol, text="Processing...", fg=SUB, bg=PILL_BG, font=("Segoe UI", 8), anchor="w")
        self.work_sub.pack(fill="x")

        self._esc_pill(f_work, self._on_escape).pack(side="right", padx=(0, 4))
        self._stop_btn(f_work, self._on_escape).pack(side="right", padx=(0, 4))

        # ---- 5. COMPLETED: green check + Done! + concise summary + close
        f_done = tk.Frame(self.body, bg=PILL_BG)
        self.state_frames["completed"] = f_done

        chk = tk.Canvas(f_done, width=32, height=32, bg=PILL_BG, highlightthickness=0)
        chk.create_oval(2, 2, 30, 30, fill=GREEN, outline="")
        chk.create_line(9, 16, 14, 21, 23, 11, fill="#ffffff", width=3, capstyle="round", joinstyle="round")
        chk.pack(side="left", padx=(6, 12))

        dcol = tk.Frame(f_done, bg=PILL_BG)
        dcol.pack(side="left", fill="x", expand=True)
        tk.Label(dcol, text="Done!", fg=TEXT, bg=PILL_BG, font=("Segoe UI Semibold", 10), anchor="w").pack(fill="x")
        self.done_sub = tk.Label(dcol, text="Your request is completed.", fg=SUB, bg=PILL_BG, font=("Segoe UI", 8), anchor="w")
        self.done_sub.pack(fill="x")

        self._icon_close(f_done, lambda: self._render_state("idle")).pack(side="right", padx=(0, 6))

        # ---- 6. ERROR: red ! + message + Retry + close
        f_err = tk.Frame(self.body, bg=PILL_BG)
        self.state_frames["error"] = f_err

        ecv = tk.Canvas(f_err, width=32, height=32, bg=PILL_BG, highlightthickness=0)
        ecv.create_oval(2, 2, 30, 30, fill=RED, outline="")
        ecv.create_line(16, 9, 16, 18, fill="#ffffff", width=3, capstyle="round")
        ecv.create_oval(14.5, 21, 17.5, 24, fill="#ffffff", outline="")
        ecv.pack(side="left", padx=(4, 10))

        ecol = tk.Frame(f_err, bg=PILL_BG)
        ecol.pack(side="left", fill="x", expand=True)
        tk.Label(ecol, text="Something went wrong", fg=TEXT, bg=PILL_BG, font=("Segoe UI Semibold", 9), anchor="w").pack(fill="x")
        self.err_sub = tk.Label(ecol, text="", fg="#fca5a5", bg=PILL_BG, font=("Segoe UI", 8), anchor="w")
        self.err_sub.pack(fill="x")

        self._icon_close(f_err, lambda: self._render_state("idle")).pack(side="right", padx=(2, 4))
        retry_btn = RoundedButton(
            f_err, text="Retry", command=self.ctrl.retry_last,
            bg=PILL_INNER, hover_bg=SET_ACTIVE, active_bg="#334155", fg=TEXT,
            border=PILL_INNER, parent_bg=PILL_BG, radius=12, padx=10, pady=2, width=54, height=26
        )
        retry_btn.pack(side="right", padx=2)

        # ---- 7. MUSIC: circular badge + track/artist + animated EqBars + controls
        f_music = tk.Frame(self.body, bg=PILL_BG)
        self.state_frames["music"] = f_music

        mbadge = tk.Canvas(f_music, width=30, height=30, bg=PILL_BG, highlightthickness=0)
        mbadge.create_oval(1, 1, 29, 29, fill=PILL_INNER, outline="")
        mbadge.create_text(15, 15, text="♪", fill=TEXT, font=("Segoe UI Semibold", 12))
        mbadge.pack(side="left", padx=(4, 8))

        mcol = tk.Frame(f_music, bg=PILL_BG, width=120)
        mcol.pack(side="left", fill="y", pady=8)
        mcol.pack_propagate(False)
        self.music_title = tk.Label(mcol, text="Midnight City", fg=TEXT, bg=PILL_BG, font=("Segoe UI Semibold", 9), anchor="w")
        self.music_title.pack(fill="x")
        self.music_sub = tk.Label(mcol, text="M83", fg=SUB, bg=PILL_BG, font=("Segoe UI", 7), anchor="w")
        self.music_sub.pack(fill="x")

        self.music_eq = EqBarsCanvas(f_music, width=20, height=16, bg=PILL_BG, color=GREEN)
        self.music_eq.pack(side="left", padx=(2, 6))

        self._music_btn(f_music, "⏮", lambda: self.ctrl.media_action("previous")).pack(side="left", padx=2)
        self.play_btn = tk.Button(
            f_music, text="⏸", command=lambda: self.ctrl.media_action("play_pause"),
            bg=PILL_INNER, fg=TEXT, activebackground=SET_ACTIVE, activeforeground=TEXT,
            relief="flat", font=("Segoe UI", 11), width=3, cursor="hand2", bd=0,
            highlightthickness=0
        )
        self.play_btn.pack(side="left", padx=3, ipady=1)
        self._music_btn(f_music, "⏭", lambda: self.ctrl.media_action("next")).pack(side="left", padx=2)
        self._music_btn(f_music, "🔊", lambda: self.ctrl.media_action("mute")).pack(side="left", padx=(6, 2))
        self._music_btn(f_music, "▾", lambda: self._render_state("idle")).pack(side="right", padx=(0, 4))

    def _circle_btn(self, parent, kind: str, cmd, bg: str = PILL_INNER, ring: str = "") -> tk.Canvas:
        cv = tk.Canvas(parent, width=36, height=36, bg=PILL_BG, highlightthickness=0, cursor="hand2")
        oval_id = cv.create_oval(2, 2, 34, 34, fill=bg, outline=ring, width=1.5 if ring else 0)
        if kind == "mic":
            cv.create_oval(14.5, 9.5, 21.5, 20.5, outline=TEXT, width=1.8)
            cv.create_arc(12, 13, 24, 24, start=180, extent=180, style="arc", outline=TEXT, width=1.8)
            cv.create_line(18, 24, 18, 27, fill=TEXT, width=1.8)
            cv.create_line(14.5, 27, 21.5, 27, fill=TEXT, width=1.8)
        else:
            cv.create_polygon(11, 18, 25, 11, 20, 26, 17, 19.5, fill=TEXT, outline="")
        cv.bind("<Enter>", lambda _e: cv.itemconfigure(oval_id, fill=SET_ACTIVE, outline=""))
        cv.bind("<Leave>", lambda _e: cv.itemconfigure(oval_id, fill=bg, outline=ring))
        cv.bind("<Button-1>", lambda _e: cmd())
        return cv

    def _esc_pill(self, parent, cmd) -> tk.Canvas:
        cv = tk.Canvas(parent, width=42, height=28, bg=PILL_BG, highlightthickness=0, cursor="hand2")
        bg_id = draw_round_rect(cv, 1, 1, 41, 27, r=12, fill=PILL_INNER, outline="", width=0)
        cv.create_text(21, 14, text="Esc", fill=TEXT, font=("Segoe UI Semibold", 8))
        cv.bind("<Enter>", lambda _e: cv.itemconfigure(bg_id, fill=SET_ACTIVE, outline=""))
        cv.bind("<Leave>", lambda _e: cv.itemconfigure(bg_id, fill=PILL_INNER, outline=""))
        cv.bind("<Button-1>", lambda _e: cmd())
        return cv

    def _stop_btn(self, parent, cmd) -> tk.Canvas:
        cv = tk.Canvas(parent, width=28, height=28, bg=PILL_BG, highlightthickness=0, cursor="hand2")
        bg_id = cv.create_oval(2, 2, 26, 26, fill="#fee2e2", outline="")
        cv.create_rectangle(10, 10, 18, 18, fill=RED, outline="")
        cv.bind("<Enter>", lambda _e: cv.itemconfigure(bg_id, fill="#fecaca"))
        cv.bind("<Leave>", lambda _e: cv.itemconfigure(bg_id, fill="#fee2e2"))
        cv.bind("<Button-1>", lambda _e: cmd())
        return cv

    def _icon_close(self, parent, cmd) -> tk.Button:
        return tk.Button(
            parent, text="✕", command=cmd, bg=PILL_BG, fg=SUB,
            activebackground=PILL_INNER, activeforeground=TEXT,
            relief="flat", font=("Segoe UI", 10), width=3, cursor="hand2", bd=0
        )

    def _music_btn(self, parent, text: str, cmd) -> tk.Button:
        return tk.Button(
            parent, text=text, command=cmd, bg=PILL_BG, fg=TEXT,
            activebackground=PILL_INNER, activeforeground=TEXT,
            relief="flat", font=("Segoe UI", 10), width=2, cursor="hand2", bd=0
        )

    # ------------------------------------------------------------------ Detached Caption Pill
    def _build_caption_window(self) -> None:
        self.cap_win = tk.Toplevel(self.root)
        self.cap_win.overrideredirect(True)
        self.cap_win.attributes("-topmost", True)
        self.cap_win.configure(bg=CAPTION_BG)
        try:
            self.cap_win.attributes("-alpha", 0.86)
        except Exception:
            pass
        apply_smooth_window(self.cap_win, "")
        apply_frosted_backdrop(self.cap_win, CAPTION_BG, alpha=0x88)

        self.cap_card = tk.Frame(self.cap_win, bg=CAPTION_BG, padx=18, pady=12)
        self.cap_card.pack(fill="both", expand=True)
        self.cap_dot_cv = tk.Canvas(self.cap_card, width=10, height=10, bg=CAPTION_BG, highlightthickness=0)
        self.cap_dot_id = self.cap_dot_cv.create_oval(1, 1, 9, 9, fill=self.accent, outline="")
        self.cap_dot_cv.pack(side="left", padx=(0, 10), anchor="n", pady=7)

        self.cap_text = tk.Text(
            self.cap_card, bg=CAPTION_BG, fg=TEXT, relief="flat", wrap="word",
            font=("Segoe UI", 10), highlightthickness=0, bd=0, padx=4, pady=2,
            cursor="hand2", state="disabled", width=36, height=1, spacing1=2, spacing2=5, spacing3=3,
        )
        self.cap_text.pack(side="left", fill="both", expand=True)
        self.cap_mute_btn = RoundedButton(
            self.cap_card, text="Mute", command=self.ctrl.toggle_mute,
            bg=SET_CARD, hover_bg=SET_ACTIVE, active_bg="#cbd5e1", fg=SUB,
            border=SET_CARD, parent_bg=CAPTION_BG, radius=11, padx=8, pady=2, width=56, height=24
        )
        self.cap_mute_btn.pack(side="right", padx=(12, 0), anchor="n", pady=2)
        self.cap_text.tag_config("unread", foreground="#cbd5e1", font=("Segoe UI", 10))
        self.cap_text.tag_config("read", foreground="#ffffff", font=("Segoe UI", 10))
        self.cap_text.tag_config("partial", foreground="#7dd3fc", font=("Segoe UI", 10, "italic"))
        self.cap_text.tag_config("active", background="#1d4ed8", foreground="#ffffff", font=("Segoe UI Semibold", 10))
        self.cap_text.tag_config("speaker_you", foreground="#38bdf8", font=("Segoe UI Semibold", 9))
        self.cap_text.tag_config("speaker_anu", foreground="#4ade80", font=("Segoe UI Semibold", 9))

        for w in (self.cap_win, self.cap_card, self.cap_text, self.cap_dot_cv):
            w.bind("<Button-1>", lambda _e: self._dismiss_caption())

        # Compact music waveform floating below pill in MUSIC state
        self.music_wave = WaveformCanvas(self.cap_win, width=160, height=22, bars=24, bg=CAPTION_BG, color="#ffffff", accent=self.accent)

        # Inline gate confirmation frame (shown only when Approvals = Ask)
        self.gate_frame = tk.Frame(self.cap_win, bg=CAPTION_BG)
        self.gate_lbl = tk.Label(self.gate_frame, text="", fg=TEXT, bg=CAPTION_BG, font=("Segoe UI", 8), wraplength=240, justify="left")
        self.gate_lbl.pack(side="left", padx=(10, 8), pady=6)
        RoundedButton(
            self.gate_frame, text="Deny", command=lambda: self._answer_gate("n"),
            bg=SET_CARD, hover_bg="#fee2e2", active_bg="#fecaca", fg="#dc2626",
            border=SET_CARD, parent_bg=CAPTION_BG, radius=11, padx=8, pady=2, width=54, height=24
        ).pack(side="right", padx=(2, 8), pady=5)
        self.gate_always = RoundedButton(
            self.gate_frame, text="Always", command=lambda: self._answer_gate("a"),
            bg=SET_CARD, hover_bg=SET_ACTIVE, active_bg="#cbd5e1", fg=TEXT,
            border=SET_CARD, parent_bg=CAPTION_BG, radius=11, padx=8, pady=2, width=62, height=24
        )
        RoundedButton(
            self.gate_frame, text="Allow", command=lambda: self._answer_gate("y"),
            bg=self.accent, hover_bg="#1d4ed8", active_bg="#1e40af", fg="#ffffff",
            border=self.accent, parent_bg=CAPTION_BG, radius=11, padx=10, pady=2, width=58, height=24
        ).pack(side="right", padx=2, pady=5)

        # Microphone permission recovery banner (shown only when mic access is denied)
        self.mic_perm_frame = tk.Frame(self.cap_win, bg=CAPTION_BG)
        self.mic_perm_lbl = tk.Label(
            self.mic_perm_frame, text="", fg="#dc2626", bg=CAPTION_BG,
            font=("Segoe UI", 8), wraplength=290, justify="left"
        )
        self.mic_perm_lbl.pack(side="left", padx=(10, 8), pady=6)
        RoundedButton(
            self.mic_perm_frame, text="Mic Settings",
            command=lambda: open_url_in_browser("ms-settings:privacy-microphone", "edge") if False else self._open_win_mic_settings(),
            bg=self.accent, hover_bg="#1d4ed8", active_bg="#1e40af", fg="#ffffff",
            border=self.accent, parent_bg=CAPTION_BG, radius=11, padx=10, pady=2, width=92, height=24
        ).pack(side="right", padx=(2, 8), pady=5)

        self.cap_win.withdraw()

    def _dismiss_caption(self) -> None:
        self._stop_highlight()
        self.cap_win.withdraw()

    def _stop_highlight(self) -> None:
        if self._hl_timer:
            try:
                self.root.after_cancel(self._hl_timer)
            except Exception:
                pass
            self._hl_timer = None

    def _start_word_highlight(self, chunk_text: str, duration: float) -> None:
        """Highlight each spoken word inside the caption card in sync with audio duration."""
        import re
        if self._gate_active:
            return
        cur = self._full_reply_text or self._caption_text or chunk_text
        if chunk_text and chunk_text not in cur:
            cur = (cur + " " + chunk_text).strip() if self._full_reply_text else chunk_text
        self._show_caption(cur, dot_color=self.accent, highlight_mode=True, speaker="Anu")

        # Find exact word ranges inside displayed caption matching this chunk
        words = list(re.finditer(r"\S+", chunk_text))
        if not words:
            return
        prefix_len = len(f"You: {self._last_user_speech}\nAnu: ") if self._last_user_speech else len("Anu: ")
        base_pos = cur.lower().find(chunk_text.strip()[:24].lower())
        if base_pos < 0:
            base_pos = 0
        base_pos += prefix_len
        self._hl_words = [(base_pos + m.start(), base_pos + m.end()) for m in words]
        self._hl_idx = 0
        self._hl_step_ms = max(140, int((duration * 1000) / max(1, len(self._hl_words))))
        self._stop_highlight()
        self._step_word_highlight()

    def _step_word_highlight(self) -> None:
        if not self._hl_words or self._hl_idx >= len(self._hl_words):
            self._hl_timer = None
            return
        s, e = self._hl_words[self._hl_idx]
        self.cap_text.configure(state="normal")
        self.cap_text.tag_remove("active", "1.0", "end")
        if s > 0:
            self.cap_text.tag_add("read", "1.0", f"1.0+{s}c")
        self.cap_text.tag_add("active", f"1.0+{s}c", f"1.0+{e}c")
        self.cap_text.tag_remove("unread", f"1.0+{s}c", f"1.0+{e}c")
        self.cap_text.tag_remove("read", f"1.0+{s}c", f"1.0+{e}c")
        self.cap_text.configure(state="disabled")
        self._hl_idx += 1
        self._hl_timer = self.root.after(self._hl_step_ms, self._step_word_highlight)

    def _open_win_mic_settings(self) -> None:
        import os
        try:
            if sys.platform.startswith("win"):
                os.startfile("ms-settings:privacy-microphone")  # type: ignore[attr-defined]
        except Exception:
            pass

    def _show_mic_permission_banner(self, detail: str) -> None:
        self._stop_highlight()
        self.cap_card.pack_forget()
        self.music_wave.pack_forget()
        self.gate_frame.pack_forget()
        self.mic_perm_lbl.configure(text=detail)
        self.mic_perm_frame.pack(fill="both", expand=True)
        self.cap_win.update_idletasks()
        w = max(360, min(520, self.mic_perm_frame.winfo_reqwidth() + 12))
        h = max(44, self.mic_perm_frame.winfo_reqheight() + 4)
        self._position_caption(w, h)
        self.cap_win.deiconify()

    def _show_caption(self, text: str, dot_color: str = "", highlight_mode: bool = False,
                      tag: str = "", speaker: str = "") -> None:
        if self._gate_active:
            return
        text = (text or "").strip()
        if not text:
            return
        if not highlight_mode and not tag and not speaker and text == self._caption_text and dot_color == self._caption_dot and self.cap_win.winfo_viewable():
            return
        self._caption_text = text
        self._caption_dot = dot_color
        self.music_wave.pack_forget()
        self.gate_frame.pack_forget()
        self.mic_perm_frame.pack_forget()
        self.cap_card.pack(fill="both", expand=True)

        if dot_color:
            self.cap_dot_cv.itemconfigure(self.cap_dot_id, fill=dot_color)
            self.cap_dot_cv.pack(side="left", padx=(0, 8), anchor="n", pady=5)
        else:
            self.cap_dot_cv.pack_forget()

        # Conversational context: show "You: <speech>" above "Anu: <reply>" when both exist
        display_lines: list[tuple[str, str]] = []
        if speaker == "You":
            display_lines.append(("You: ", "speaker_you"))
            display_lines.append((text, tag or "read"))
        elif speaker == "Anu":
            if self._last_user_speech:
                display_lines.append(("You: ", "speaker_you"))
                display_lines.append((self._last_user_speech + "\n", "read"))
            display_lines.append(("Anu: ", "speaker_anu"))
            display_lines.append((text, tag or ("unread" if highlight_mode else "read")))
        else:
            display_lines.append((text, tag or ("unread" if highlight_mode else "read")))

        full_display = "".join(seg for seg, _ in display_lines)

        # Auto-grow width (chars) and height (wrapped lines) dynamically as chat context grows
        max_line_len = max((len(ln) for ln in full_display.splitlines()), default=len(full_display))
        chars_w = max(24, min(72, max_line_len + 4))
        import math as _m
        est_lines = max(1, min(16, sum(max(1, _m.ceil(len(line) / max(1, chars_w - 4))) for line in full_display.splitlines())))

        self.cap_text.configure(state="normal", width=chars_w, height=est_lines)
        self.cap_text.delete("1.0", "end")
        for seg, seg_tag in display_lines:
            self.cap_text.insert("end", seg, seg_tag)
        self.cap_text.see("end")
        self.cap_text.configure(state="disabled")

        w = max(240, min(660, chars_w * 8 + (120 if dot_color else 102)))
        h = max(48, min(420, est_lines * 25 + 32))
        self._position_caption(w, h)
        if not self.cap_win.winfo_viewable():
            self.cap_win.deiconify()
        force_hwnd_topmost(self.cap_win)

    def _show_music_wave(self) -> None:
        if self._gate_active:
            return
        self.cap_card.pack_forget()
        self.gate_frame.pack_forget()
        self.music_wave.pack(fill="both", expand=True)
        self._position_caption(168, 24)
        self.cap_win.deiconify()

    def _show_gate(self, desc: str, allow_always: bool) -> None:
        self._gate_active = True
        self._stop_highlight()
        self.cap_card.pack_forget()
        self.music_wave.pack_forget()
        self.gate_lbl.configure(text=f"Allow: {desc}?")
        self.gate_always.pack_forget()
        if allow_always:
            self.gate_always.pack(side="right", padx=2, pady=5)
        self.gate_frame.pack(fill="both", expand=True)
        self.cap_win.update_idletasks()
        w = max(360, self.gate_frame.winfo_reqwidth())
        h = max(42, self.gate_frame.winfo_reqheight())
        self._position_caption(w, h)
        self.cap_win.deiconify()

    def _answer_gate(self, ans: str) -> None:
        self._gate_active = False
        self.gate_frame.pack_forget()
        self.cap_win.withdraw()
        self.ctrl.answer_gate(ans)

    def _position_caption(self, w: int, h: int) -> None:
        px, py = self.root.winfo_x(), self.root.winfo_y()
        cx = px + (self.pill_w - w) // 2
        if self.ctrl.position == "bottom":
            cy = py - h - 8
        else:
            cy = py + self.pill_h + 6
        self.cap_win.geometry(f"{w}x{h}+{max(4, cx)}+{max(4, cy)}")

    # ------------------------------------------------------------------ State Machine Rendering
    def _render_state(self, state: str, caption: str = "", sub: str = "", dot_color: str = "") -> None:
        if self._done_timer:
            self.root.after_cancel(self._done_timer)
            self._done_timer = None

        self.state = state
        tw, th = ISLAND_SIZES.get(state, ISLAND_SIZES["idle"])
        self._morph_pill(tw, th)
        for f in self.state_frames.values():
            f.pack_forget()
        self.state_frames[state].pack(fill="both", expand=True)

        # Status dot color
        dot_map = {
            "idle": GREEN,
            "listening": GREEN,
            "understanding": "#a78bfa",
            "working": self.accent,
            "completed": GREEN,
            "error": RED,
            "music": GREEN,
        }
        self.status_dot_cv.itemconfigure(self.status_dot_id, fill=dot_map.get(state, GREEN))

        if state == "idle":
            if not self._gate_active:
                self.cap_win.withdraw()
        elif state == "listening":
            # Clear stale captions when a new listening session begins; show nothing until real speech arrives.
            self._stop_highlight()
            self._caption_text = ""
            self._last_user_speech = ""
            self._last_partial_norm = ""
            self._full_reply_text = ""
            if caption and caption.strip():
                self._show_caption(caption.strip(), dot_color=GREEN)
            elif not self._gate_active:
                self.cap_win.withdraw()
        elif state == "understanding":
            if caption and caption != "__keep__":
                self._show_caption(caption)
        elif state == "working":
            self.work_sub.configure(text=(sub or "Working...") if caption != "__keep__" else "Working...")
            if caption and caption != "__keep__":
                self._show_caption(caption, dot_color=self.accent)
        elif state == "completed":
            full = (sub or "").strip()
            self._full_reply_text = full
            self.done_sub.configure(text=(full[:46] + ("..." if len(full) > 46 else "")) or "Done")
            if full:
                self._show_caption(full, dot_color=GREEN, highlight_mode=bool(self._hl_timer), speaker="Anu")
            hold_ms = min(22000, max(8000, 5000 + len(full) * 50))
            self._done_timer = self.root.after(hold_ms, self._maybe_return_idle)
        elif state == "error":
            self.err_sub.configure(text=(sub or "Please try again.")[:52])
            if caption:
                self._show_caption(caption[:64], dot_color=RED)
            else:
                self.cap_win.withdraw()
        elif state == "music":
            if hasattr(self, "music_eq"):
                self.music_eq.step(playing=self.ctrl.music_playing)
            self._show_music_wave()

        if self._anim_timer is None and (
            state in ("listening", "understanding", "working")
            or (state == "music" and self.ctrl.music_playing)
        ):
            self._animate()

    def _maybe_return_idle(self) -> None:
        if self.state != "completed":
            return
        if self.ctrl.speaker and self.ctrl.speaker.is_speaking():
            self._done_timer = self.root.after(1500, self._maybe_return_idle)
            return
        self._stop_highlight()
        self._render_state("idle")

    def _on_mic_click(self) -> None:
        # Paint LISTENING immediately on click (0ms lag) when mic is granted; never show fake captions.
        if (
            not self.ctrl.busy
            and not self.ctrl.hands_free
            and not self.ctrl.listening_once
            and self.ctrl.mic_status in ("unknown", "granted")
        ):
            self._render_state("listening", "")
        self.ctrl.listen_once()

    def _animate(self) -> None:
        self._anim_timer = None
        if self.ctrl._closing:
            return
        if self.state == "listening":
            self.mic_wave.step(mode="mic")
            delay = 33  # ~30 FPS synchronized with 32ms mic frames
        elif self.state == "understanding":
            self.think_orb.step()
            delay = 55
        elif self.state == "working":
            self.spinner.step()
            delay = 45
        elif self.state == "music" and self.ctrl.music_playing:
            if hasattr(self, "music_eq"):
                self.music_eq.step(playing=True)
            self.music_wave.step(mode="music")
            delay = 45
        else:
            return
        self._anim_timer = self.root.after(delay, self._animate)

    # ------------------------------------------------------------------ Hotkeys & Drag
    def _on_escape(self) -> None:
        import time as _t
        now = _t.monotonic()
        if now - self._last_esc_ts < 0.18:
            return
        self._last_esc_ts = now

        if self._settings_win and self._settings_win.winfo_exists():
            self._settings_win.destroy()
            self._settings_win = None
        self._dismiss_caption()
        self.ctrl.end_voice_conversation()

    def _on_enter_end_convo(self, event=None) -> None:
        if event is not None and getattr(event, "widget", None) is self.entry and self.state == "idle":
            return
        try:
            if self.root.focus_get() is self.entry and self.state == "idle":
                return
        except Exception:
            pass
        speaking = bool(self.ctrl.speaker and self.ctrl.speaker.is_speaking())
        if not (
            self.ctrl.listening_once
            or self.ctrl.hands_free
            or speaking
            or self.state in ("listening", "understanding", "working")
        ):
            return
        import time as _t
        now = _t.monotonic()
        if now - self._last_esc_ts < 0.18:
            return
        self._last_esc_ts = now
        self._dismiss_caption()
        self.ctrl.end_voice_conversation()

    def _bind_hotkeys(self) -> None:
        self.root.bind_all("<Escape>", lambda _e: self._on_escape())
        self.root.bind_all("<Return>", self._on_enter_end_convo)
        self.root.bind_all("<KP_Enter>", self._on_enter_end_convo)
        self.root.bind_all("<Control-comma>", lambda _e: self.toggle_settings())
        self.root.bind("<Control-m>", lambda _e: self.ctrl.listen_once())
        self.root.bind("<Control-M>", lambda _e: self.ctrl.open_music_mode())
        self.root.after(150, self._start_global_esc_hook)

    def _start_global_esc_hook(self) -> None:
        try:
            import time as _t
            from pynput import keyboard

            pressed: set[str] = set()
            last_mute_ts = 0.0
            last_hf_ts = 0.0

            def _norm_key(key) -> str:
                if key in (keyboard.Key.ctrl, keyboard.Key.ctrl_l, keyboard.Key.ctrl_r):
                    return "ctrl"
                if key == keyboard.Key.space:
                    return "space"
                ch = getattr(key, "char", None)
                if ch:
                    # Ctrl+M sends '\r' or '\x0d' on some layouts; also handle 'm'
                    if ch in ("\r", "\x0d"):
                        return "m"
                    return ch.lower()
                vk = getattr(key, "vk", None)
                if vk == 0x4D:  # 'M' virtual key
                    return "m"
                return ""

            def _on_press(key):
                nonlocal last_mute_ts, last_hf_ts
                if self.ctrl._closing:
                    return
                nk = _norm_key(key)
                if nk:
                    pressed.add(nk)
                if nk == "m" and "ctrl" in pressed and "space" in pressed:
                    now = _t.monotonic()
                    if now - last_mute_ts >= 0.30:
                        last_mute_ts = now
                        self.ctrl.events.put(("toggle_mute",))
                    return
                if nk == "space" and "ctrl" in pressed and "m" not in pressed:
                    now = _t.monotonic()
                    if now - last_hf_ts >= 0.35:
                        last_hf_ts = now
                        self.ctrl.events.put(("toggle_hands_free",))
                    return
                if key == keyboard.Key.enter:
                    speaking = bool(self.ctrl.speaker and self.ctrl.speaker.is_speaking())
                    if (
                        self.ctrl.listening_once
                        or self.ctrl.hands_free
                        or speaking
                        or self.state in ("listening", "understanding", "working")
                    ):
                        self.ctrl.events.put(("global_enter",))
                    return
                if key != keyboard.Key.esc:
                    return
                speaking = bool(self.ctrl.speaker and self.ctrl.speaker.is_speaking())
                settings_open = bool(self._settings_win and self._settings_win.winfo_exists())
                cap_open = bool(self.cap_win.winfo_viewable())
                if (
                    self.ctrl.listening_once
                    or self.ctrl.hands_free
                    or self.ctrl.busy
                    or speaking
                    or settings_open
                    or self._gate_active
                    or cap_open
                    or self.state != "idle"
                ):
                    self.ctrl.events.put(("global_escape",))

            def _on_release(key):
                nk = _norm_key(key)
                if nk:
                    pressed.discard(nk)

            self._esc_listener = keyboard.Listener(on_press=_on_press, on_release=_on_release)
            self._esc_listener.daemon = True
            self._esc_listener.start()
        except Exception:
            self._start_win32_hotkey_hook()

    def _start_win32_hotkey_hook(self) -> None:
        """Zero-dependency native Windows global hotkey listener (works without pynput or window focus)."""
        if not sys.platform.startswith("win"):
            self._esc_listener = None
            return
        import ctypes
        import threading as _th
        import time as _t

        user32 = ctypes.windll.user32
        VK_CONTROL, VK_SPACE, VK_M, VK_ESCAPE, VK_RETURN = 0x11, 0x20, 0x4D, 0x1B, 0x0D

        def _down(vk: int) -> bool:
            return bool(user32.GetAsyncKeyState(vk) & 0x8000)

        def _poll() -> None:
            prev_hf = False
            prev_mute = False
            prev_esc = False
            prev_enter = False
            last_hf_ts = 0.0
            last_mute_ts = 0.0
            while not self.ctrl._closing:
                ctrl = _down(VK_CONTROL)
                space = _down(VK_SPACE)
                m = _down(VK_M)
                esc = _down(VK_ESCAPE)
                enter = _down(VK_RETURN)
                now = _t.monotonic()

                mute_combo = ctrl and space and m
                if mute_combo and not prev_mute and (now - last_mute_ts >= 0.30):
                    last_mute_ts = now
                    self.ctrl.events.put(("toggle_mute",))
                prev_mute = mute_combo

                hf_combo = ctrl and space and not m
                if hf_combo and not prev_hf and (now - last_hf_ts >= 0.35):
                    last_hf_ts = now
                    self.ctrl.events.put(("toggle_hands_free",))
                prev_hf = hf_combo

                if enter and not prev_enter:
                    speaking = bool(self.ctrl.speaker and self.ctrl.speaker.is_speaking())
                    if (
                        self.ctrl.listening_once
                        or self.ctrl.hands_free
                        or speaking
                        or self.state in ("listening", "understanding", "working")
                    ):
                        self.ctrl.events.put(("global_enter",))
                prev_enter = enter

                if esc and not prev_esc:
                    speaking = bool(self.ctrl.speaker and self.ctrl.speaker.is_speaking())
                    settings_open = bool(self._settings_win and self._settings_win.winfo_exists())
                    cap_open = bool(self.cap_win.winfo_viewable())
                    if (
                        self.ctrl.listening_once
                        or self.ctrl.hands_free
                        or self.ctrl.busy
                        or speaking
                        or settings_open
                        or self._gate_active
                        or cap_open
                        or self.state != "idle"
                    ):
                        self.ctrl.events.put(("global_escape",))
                prev_esc = esc

                _t.sleep(0.025)

        _th.Thread(target=_poll, daemon=True, name="anu-win32-hotkeys").start()

    def _start_drag(self, event) -> None:
        self._drag_offset = (event.x_root - self.root.winfo_x(), event.y_root - self.root.winfo_y())

    def _on_drag(self, event) -> None:
        if not self._drag_offset:
            return
        nx = event.x_root - self._drag_offset[0]
        ny = event.y_root - self._drag_offset[1]
        if abs(nx - self.root.winfo_x()) < 3 and abs(ny - self.root.winfo_y()) < 3:
            return
        self.root.geometry(f"+{nx}+{ny}")
        if self.cap_win.winfo_viewable():
            cw = self.cap_win.winfo_width()
            ch = self.cap_win.winfo_height()
            self._position_caption(cw, ch)

    def _apply_appearance(self) -> None:
        t = THEMES.get(self.ctrl.accent_theme, THEMES["blue"])
        st = UI_STYLES.get(self.ctrl.ui_style, UI_STYLES["liquid_glass"])
        self.accent = t["accent"]
        self.glow = t["glow"]
        self._pill_fill = st["pill_fill"]
        self.root.attributes("-topmost", self.ctrl.always_on_top)
        self.cap_win.attributes("-topmost", self.ctrl.always_on_top)
        frosted_alpha = max(0x24, min(0xE0, int(round(self.ctrl.opacity * st["backdrop_alpha"]))))
        apply_frosted_backdrop(self.root, st["backdrop_tint"], alpha=frosted_alpha)
        apply_frosted_backdrop(self.cap_win, st["cap_bg"], alpha=min(0xE8, frosted_alpha + 0x18))
        try:
            self.cap_win.attributes("-alpha", st["cap_alpha"])
            for w in (self.cap_win, self.cap_card, self.cap_dot_cv, self.cap_text):
                w.configure(bg=st["cap_bg"])
            self.cap_text.tag_config("read", foreground=st["fg"], font=("Segoe UI", 10))
            self.cap_text.tag_config("unread", foreground=st["sub"], font=("Segoe UI", 10))
        except Exception:
            pass
        if self._settings_win and self._settings_win.winfo_exists():
            apply_frosted_backdrop(self._settings_win, SET_BG, alpha=min(0xE0, frosted_alpha + 0x28))
        self._draw_pill_bg()
        self.spinner._arc = self.accent
        self.think_orb._c1 = self.accent
        self.mic_wave._accent = self.accent
        self.mic_wave._color = st["wave"]
        self.music_wave._accent = self.accent
        self.music_wave._color = st["wave"]
        self.entry.configure(insertbackground=self.accent)
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        x = max(8, (sw - self.pill_w) // 2)
        y = (sh - self.pill_h - 60) if self.ctrl.position == "bottom" else 10
        self.root.geometry(f"{self.pill_w}x{self.pill_h}+{x}+{y}")

    # ------------------------------------------------------------------ Input
    def _clear_placeholder(self, _e=None) -> None:
        if self._has_placeholder:
            self._has_placeholder = False
            self.entry_var.set("")
            self.entry.configure(fg=TEXT)

    def _restore_placeholder(self, _e=None) -> None:
        if not self.entry_var.get().strip():
            self._has_placeholder = True
            self.entry_var.set(PLACEHOLDER)
            self.entry.configure(fg=MUTED)

    def _on_send(self) -> None:
        if self._has_placeholder:
            return
        text = self.entry_var.get().strip()
        if not text:
            return
        self.entry_var.set("")
        self._restore_placeholder()
        self._render_state("working", text[:48], sub="Running...")
        self.ctrl.submit_prompt(text, preserve_caption=True)
        self.root.after(4, self._drain_events)

    # ------------------------------------------------------------------ Hidden Settings Window
    def _open_email_composer(self, draft) -> None:
        if self._email_win and self._email_win.winfo_exists():
            try:
                self._email_win.destroy()
            except Exception:
                pass
        win = tk.Toplevel(self.root)
        self._email_win = win
        win.title("Anu — Email Composer")
        win.configure(bg=SET_BG)
        win.attributes("-topmost", True)
        win.resizable(False, False)
        w, h = 540, 500
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        win.geometry(f"{w}x{h}+{(sw - w) // 2}+{max(86, (sh - h) // 2)}")
        apply_smooth_window(win, PILL_LINE)

        hdr = tk.Frame(win, bg=SET_BG, padx=16, pady=10)
        hdr.pack(fill="x")
        tk.Label(hdr, text="Email Composer & Preview", fg=TEXT, bg=SET_BG, font=("Segoe UI Semibold", 11)).pack(side="left")
        prov_var = tk.StringVar(value=getattr(draft, "provider", "gmail") or "gmail")
        ttk.Combobox(hdr, textvariable=prov_var, values=["gmail", "outlook"], state="readonly", width=10).pack(side="right")

        form = tk.Frame(win, bg=SET_CARD, padx=14, pady=10, highlightbackground=PILL_LINE, highlightthickness=1)
        form.pack(fill="both", expand=True, padx=14, pady=(0, 8))

        def _row(label: str, initial: str) -> tk.StringVar:
            r = tk.Frame(form, bg=SET_CARD)
            r.pack(fill="x", pady=3)
            tk.Label(r, text=label, fg=SUB, bg=SET_CARD, font=("Segoe UI Semibold", 8), width=8, anchor="w").pack(side="left")
            v = tk.StringVar(value=initial)
            tk.Entry(r, textvariable=v, bg=PILL_BG, fg=TEXT, relief="flat", font=("Segoe UI", 9),
                     highlightbackground=PILL_LINE, highlightthickness=1).pack(side="left", fill="x", expand=True, ipady=3)
            return v

        to_v = _row("To", getattr(draft, "to", ""))
        cc_v = _row("CC", getattr(draft, "cc", ""))
        bcc_v = _row("BCC", getattr(draft, "bcc", ""))
        subj_v = _row("Subject", getattr(draft, "subject", ""))

        att_list = list(getattr(draft, "attachments", []) or [])
        att_lbl = tk.Label(form, text=f"Attachments: {', '.join(att_list) if att_list else 'None'}",
                           fg=MUTED, bg=SET_CARD, font=("Segoe UI", 8), anchor="w")
        att_lbl.pack(fill="x", pady=(4, 4))

        body_txt = tk.Text(form, bg=PILL_BG, fg=TEXT, relief="flat", font=("Segoe UI", 9),
                           wrap="word", height=11, padx=8, pady=6, highlightbackground=PILL_LINE, highlightthickness=1)
        body_txt.pack(fill="both", expand=True, pady=(2, 4))
        body_txt.insert("1.0", getattr(draft, "body", ""))

        status_lbl = tk.Label(win, text="Review before sending.", fg=SUB, bg=SET_BG, font=("Segoe UI", 8), anchor="w")
        status_lbl.pack(fill="x", padx=16, pady=(0, 4))

        def _sync_draft():
            draft.provider = prov_var.get()
            draft.to = to_v.get().strip()
            draft.cc = cc_v.get().strip()
            draft.bcc = bcc_v.get().strip()
            draft.subject = subj_v.get().strip()
            draft.body = body_txt.get("1.0", "end-1c").strip()
            draft.attachments = list(att_list)
            return draft

        def _attach():
            from tkinter import filedialog
            from .email_agent import validate_attachments
            chosen = filedialog.askopenfilename(parent=win, title="Select Attachment")
            if not chosen:
                return
            allowed = self.ctrl.settings.allowed_dirs if self.ctrl.settings else []
            ok_paths, err = validate_attachments([chosen], allowed)
            if err:
                status_lbl.configure(text=err, fg=RED)
                return
            att_list.extend(str(p) for p in ok_paths)
            att_lbl.configure(text=f"Attachments: {', '.join(Path(a).name for a in att_list)}")

        def _save_draft():
            d = _sync_draft()
            res = self.ctrl.save_email_draft(d)
            status_lbl.configure(text=res.get("message") or res.get("error", ""), fg=GREEN if res.get("ok") else RED)

        def _approve_send():
            d = _sync_draft()
            res = self.ctrl.approve_send_email(d)
            if res.get("ok"):
                status_lbl.configure(text=res.get("message", "Sent!"), fg=GREEN)
                win.after(900, win.destroy)
            else:
                status_lbl.configure(text=res.get("error", "Send failed."), fg=RED)

        foot = tk.Frame(win, bg=SET_BG, padx=14, pady=8)
        foot.pack(fill="x")
        RoundedButton(foot, text="Attach", command=_attach, bg=SET_CARD, hover_bg=SET_ACTIVE,
                      active_bg="#cbd5e1", fg=TEXT, border=PILL_LINE, parent_bg=SET_BG, radius=10,
                      padx=10, pady=2, width=72, height=28).pack(side="left")
        RoundedButton(foot, text="Cancel", command=win.destroy, bg=SET_CARD, hover_bg="#fee2e2",
                      active_bg="#fecaca", fg=RED, border=PILL_LINE, parent_bg=SET_BG, radius=10,
                      padx=10, pady=2, width=72, height=28).pack(side="right", padx=(6, 0))
        RoundedButton(foot, text="Approve & Send", command=_approve_send, bg=GREEN, hover_bg="#15803d",
                      active_bg="#166534", fg="#ffffff", border=GREEN, parent_bg=SET_BG, radius=10,
                      padx=12, pady=2, width=118, height=28).pack(side="right", padx=(6, 0))
        RoundedButton(foot, text="Save Draft", command=_save_draft, bg=self.accent, hover_bg="#1d4ed8",
                      active_bg="#1e40af", fg="#ffffff", border=self.accent, parent_bg=SET_BG, radius=10,
                      padx=12, pady=2, width=96, height=28).pack(side="right")

    def toggle_settings(self) -> None:
        if self._settings_win and self._settings_win.winfo_exists():
            self._settings_win.destroy()
            self._settings_win = None
            return
        self._open_settings()

    def _open_settings(self) -> None:
        from .voice import list_input_devices
        self._mic_choices = list_input_devices()

        win = tk.Toplevel(self.root)
        self._settings_win = win
        win.title("Anu Settings")
        win.overrideredirect(True)
        win.attributes("-topmost", self.ctrl.always_on_top)
        win.configure(bg=CHROMA)
        try:
            win.wm_attributes("-transparentcolor", CHROMA)
        except Exception:
            pass
        try:
            win.attributes("-alpha", 1.0)
        except Exception:
            pass

        sw, sh = 740, 520
        px, py = self.root.winfo_x(), self.root.winfo_y()
        sx = max(12, min(px + (self.pill_w - sw) // 2, self.root.winfo_screenwidth() - sw - 12))
        sy = max(12, py + self.pill_h + 14)
        if sy + sh > self.root.winfo_screenheight() - 40:
            sy = max(12, py - sh - 14)
        win.geometry(f"{sw}x{sh}+{sx}+{sy}")
        apply_smooth_window(win, self.glow)
        apply_frosted_backdrop(win, SET_BG, alpha=0xBE)

        container = tk.Frame(win, bg=CHROMA)
        container.pack(fill="both", expand=True, padx=6, pady=6)

        # Header
        hdr = tk.Frame(container, bg=SET_BG, height=46)
        hdr.pack(fill="x", padx=16, pady=(8, 6))
        lcv = tk.Canvas(hdr, width=26, height=26, bg=SET_BG, highlightthickness=0)
        draw_anu_logo(lcv, 13, 13, s=9.5, fg=TEXT)
        lcv.pack(side="left", padx=(2, 8))
        tk.Label(hdr, text="Anu Settings", fg=TEXT, bg=SET_BG, font=("Segoe UI Semibold", 12)).pack(side="left")
        tk.Label(hdr, text="●", fg=GREEN, bg=SET_BG, font=("Segoe UI", 9)).pack(side="left", padx=8)
        tk.Button(hdr, text="✕", command=self.toggle_settings, bg=SET_BG, fg=SUB,
                  activebackground=SET_CARD, activeforeground=TEXT, relief="flat",
                  font=("Segoe UI", 11), width=3, cursor="hand2", bd=0).pack(side="right")

        # Body: left sidebar + scrollable right page
        body = tk.Frame(container, bg=SET_BG)
        body.pack(fill="both", expand=True, padx=10, pady=(0, 10))

        side = tk.Frame(body, bg=SET_SIDE, width=188)
        side.pack(side="left", fill="y", padx=(4, 12), pady=4)
        side.pack_propagate(False)

        right_wrap = tk.Frame(body, bg=SET_BG)
        right_wrap.pack(side="left", fill="both", expand=True, padx=(0, 6), pady=4)

        scroll_cv = tk.Canvas(right_wrap, bg=SET_BG, highlightthickness=0, bd=0)
        scroll_bar = ttk.Scrollbar(right_wrap, orient="vertical", command=scroll_cv.yview)
        self._s_content = tk.Frame(scroll_cv, bg=SET_BG)
        self._s_content.bind(
            "<Configure>",
            lambda _e: scroll_cv.configure(scrollregion=scroll_cv.bbox("all"))
        )
        self._s_win_id = scroll_cv.create_window((0, 0), window=self._s_content, anchor="nw")
        scroll_cv.bind(
            "<Configure>",
            lambda e: scroll_cv.itemconfigure(self._s_win_id, width=e.width - 6)
        )
        scroll_cv.configure(yscrollcommand=scroll_bar.set)
        scroll_cv.pack(side="left", fill="both", expand=True)
        scroll_bar.pack(side="right", fill="y")
        self._s_scroll_cv = scroll_cv
        win.bind("<MouseWheel>", lambda e: scroll_cv.yview_scroll(int(-1 * (e.delta / 120)), "units"))

        self._s_nav: dict[str, tk.Button] = {}
        self._s_pages: dict[str, tk.Frame] = {}

        tabs = [
            ("general", "⚙  General"),
            ("apis", "🔑  APIs & Models"),
            ("env", "📄  .env"),
            ("voice", "🎙  Voice & Audio"),
            ("appearance", "🎨  Appearance"),
            ("hotkeys", "⌨  Hotkeys"),
            ("permissions", "🛡  Permissions"),
            ("about", "ⓘ  About"),
        ]
        for key, label in tabs:
            b = tk.Button(
                side, text=label, command=lambda k=key: self._switch_settings_tab(k),
                bg=SET_SIDE, fg=SUB, activebackground=SET_ACTIVE, activeforeground=TEXT,
                relief="flat", font=("Segoe UI", 9), anchor="w", padx=14, pady=9, cursor="hand2", bd=0
            )
            b.pack(fill="x", pady=1)
            self._s_nav[key] = b

        self._build_settings_general()
        self._build_settings_apis()
        self._build_settings_env()
        self._build_settings_voice()
        self._build_settings_appearance()
        self._build_settings_hotkeys()
        self._build_settings_permissions()
        self._build_settings_about()
        self._switch_settings_tab(self._settings_tab)

    def _switch_settings_tab(self, name: str) -> None:
        self._settings_tab = name
        for p in self._s_pages.values():
            p.pack_forget()
        self._s_pages[name].pack(fill="both", expand=True)
        for k, b in self._s_nav.items():
            active = (k == name)
            b.configure(bg=SET_ACTIVE if active else SET_SIDE, fg=TEXT if active else SUB)
        if hasattr(self, "_s_scroll_cv"):
            self._s_scroll_cv.yview_moveto(0)

    def _setting_row(self, parent, label: str, value: bool, on_change) -> ToggleSwitch:
        row = tk.Frame(parent, bg=SET_BG)
        row.pack(fill="x", pady=6)
        tk.Label(row, text=label, fg=TEXT, bg=SET_BG, font=("Segoe UI", 9)).pack(side="left")
        sw = ToggleSwitch(row, value=value, on_change=on_change, bg=SET_BG, on_color=self.accent, off_color="#cbd5e1")
        sw.pack(side="right")
        return sw

    def _build_settings_general(self) -> None:
        p = tk.Frame(self._s_content, bg=SET_BG)
        self._s_pages["general"] = p

        tk.Label(p, text="Voice Settings", fg=SUB, bg=SET_BG, font=("Segoe UI", 8)).pack(anchor="w", pady=(2, 4))
        mic_names = [label for _, label in self._mic_choices]
        cur_idx = next((i for i, (dev, _) in enumerate(self._mic_choices) if dev == self.ctrl.mic_device), 0)
        self._mic_var = tk.StringVar(value=mic_names[cur_idx])
        cb = ttk.Combobox(p, textvariable=self._mic_var, values=mic_names, state="readonly")
        cb.pack(fill="x", pady=(0, 6))
        cb.bind("<<ComboboxSelected>>", self._on_mic_select)

        self._sw_wake = self._setting_row(p, 'Wake Word ("Hey Anu")', self.ctrl.wake_word_enabled,
                                          lambda v: self.ctrl.set_pref("wake_word", v))
        self._sw_hf = self._setting_row(p, "Hands-Free Mode (Continuous)", self.ctrl.hands_free,
                                        lambda v: self.ctrl.toggle_hands_free(v))
        self._sw_mem = self._setting_row(p, "Auto-Memory (Local SQLite)", self.ctrl.auto_memory,
                                         lambda v: self.ctrl.set_pref("auto_memory", v))
        tk.Frame(p, bg=PILL_LINE, height=1).pack(fill="x", pady=6)

        tk.Label(p, text="Appearance", fg=SUB, bg=SET_BG, font=("Segoe UI", 8)).pack(anchor="w", pady=(2, 2))
        self._setting_row(p, "Always On Top", self.ctrl.always_on_top,
                          lambda v: self.ctrl.set_pref("always_on_top", v))
        tk.Frame(p, bg=PILL_LINE, height=1).pack(fill="x", pady=6)

        tk.Label(p, text="Startup", fg=SUB, bg=SET_BG, font=("Segoe UI", 8)).pack(anchor="w", pady=(2, 2))
        self._setting_row(p, "Launch on Startup", self.ctrl.autostart,
                          lambda v: self.ctrl.set_pref("autostart", v))

    def _build_settings_apis(self) -> None:
        p = tk.Frame(self._s_content, bg=SET_BG)
        self._s_pages["apis"] = p

        hdr_row = tk.Frame(p, bg=SET_BG)
        hdr_row.pack(fill="x", pady=(2, 2))
        tk.Label(hdr_row, text="All AI Models & Free APIs", fg=TEXT, bg=SET_BG, font=("Segoe UI Semibold", 10)).pack(side="left")
        RoundedButton(
            hdr_row, text="Save Changes", command=self._on_save_all_changes,
            bg=self.accent, hover_bg="#2563eb", active_bg="#1e40af", fg="#ffffff",
            border=self.accent, parent_bg=SET_BG, radius=12, padx=14, pady=3, width=110, height=28
        ).pack(side="right")

        tk.Label(p, text="Select or type any model for any provider below, then click 'Save Changes' to apply & save to .env.",
                 fg=SUB, bg=SET_BG, font=("Segoe UI", 8), wraplength=490, justify="left").pack(anchor="w", pady=(0, 6))

        act_row = tk.Frame(p, bg=SET_BG)
        act_row.pack(fill="x", pady=(0, 4))
        tk.Label(act_row, text="Active Provider:", fg=SUB, bg=SET_BG, font=("Segoe UI Semibold", 8)).pack(side="left", padx=(0, 6))
        prov_ids = list(FREE_PROVIDERS.keys())
        self._active_prov_var = tk.StringVar(value=self.ctrl.active_provider)
        pcb = ttk.Combobox(act_row, textvariable=self._active_prov_var, values=prov_ids, state="readonly", width=16)
        pcb.pack(side="left")

        self._api_status_lbl = tk.Label(
            p,
            text=f"Active: {FREE_PROVIDERS.get(self.ctrl.active_provider, {}).get('label', self.ctrl.active_provider)}",
            fg=self.accent, bg=SET_BG, font=("Segoe UI Semibold", 8),
        )
        self._api_status_lbl.pack(anchor="w", pady=(0, 4))

        self._setting_row(p, "Auto-Fallback to Next API on 429 / Error", self.ctrl.auto_fallback,
                          lambda v: self.ctrl.set_pref("auto_fallback", v))

        self._api_key_vars: dict[str, tk.StringVar] = {}
        self._api_model_vars: dict[str, tk.StringVar] = {}
        self._api_dots: dict[str, tk.Label] = {}
        self._custom_url_var = tk.StringVar(value=(self.ctrl.settings.custom_base_url if self.ctrl.settings else ""))

        for pid, meta in FREE_PROVIDERS.items():
            card = tk.Frame(p, bg=SET_CARD, padx=10, pady=8, highlightbackground=PILL_LINE, highlightthickness=1)
            card.pack(fill="x", pady=4)

            top = tk.Frame(card, bg=SET_CARD)
            top.pack(fill="x")
            has_key = bool(self.ctrl.settings and self.ctrl.settings.get_api_key(pid))
            is_cur = (pid == self.ctrl.active_provider)
            dot = tk.Label(top, text="●" if has_key else "○", fg=GREEN if has_key else MUTED, bg=SET_CARD, font=("Segoe UI", 9))
            dot.pack(side="left", padx=(0, 5))
            self._api_dots[pid] = dot
            tk.Label(top, text=meta["label"], fg=TEXT, bg=SET_CARD, font=("Segoe UI Semibold", 9)).pack(side="left")
            if is_cur:
                tk.Label(top, text="ACTIVE", fg=self.accent, bg=SET_ACTIVE, font=("Segoe UI Semibold", 7), padx=6, pady=1).pack(side="left", padx=6)
            tk.Button(top, text="Get Free Key ↗", command=lambda u=meta["signup_url"]: open_url_in_browser(u, "brave"),
                      bg=SET_CARD, fg=self.accent, relief="flat", font=("Segoe UI Semibold", 8), cursor="hand2", bd=0).pack(side="right")

            tk.Label(card, text=meta["note"], fg=SUB, bg=SET_CARD, font=("Segoe UI", 7)).pack(anchor="w", pady=(1, 4))

            row = tk.Frame(card, bg=SET_CARD)
            row.pack(fill="x")
            kv = tk.StringVar(value="")
            self._api_key_vars[pid] = kv
            ent = tk.Entry(row, textvariable=kv, show="•", bg=PILL_BG, fg=TEXT, relief="flat",
                           font=("Segoe UI", 8), highlightbackground=PILL_LINE, highlightthickness=1)
            ent.pack(side="left", fill="x", expand=True, ipady=3)

            mv = tk.StringVar(value=(self.ctrl.settings.get_model(pid) if self.ctrl.settings else meta["default_model"]) or meta["default_model"])
            self._api_model_vars[pid] = mv
            mcb = ttk.Combobox(row, textvariable=mv, values=meta["fast_models"], width=24)
            mcb.pack(side="left", padx=(5, 4))

            RoundedButton(
                row, text="Save", command=lambda k=pid: self._on_save_api(k),
                bg=SET_ACTIVE, hover_bg="#c4daf7", active_bg="#b3cff5", fg=TEXT,
                border=PILL_LINE, parent_bg=SET_CARD, radius=10, padx=8, pady=1, width=48, height=24
            ).pack(side="left", padx=2)
            RoundedButton(
                row, text="Use", command=lambda k=pid: self._on_use_api(k),
                bg=self.accent, hover_bg="#2563eb", active_bg="#1e40af", fg="#ffffff",
                border=self.accent, parent_bg=SET_CARD, radius=10, padx=8, pady=1, width=44, height=24
            ).pack(side="left", padx=(2, 0))

            if pid == "custom":
                urow = tk.Frame(card, bg=SET_CARD)
                urow.pack(fill="x", pady=(4, 0))
                tk.Label(urow, text="Base URL:", fg=SUB, bg=SET_CARD, font=("Segoe UI", 7)).pack(side="left", padx=(0, 4))
                tk.Entry(urow, textvariable=self._custom_url_var, bg=PILL_BG, fg=TEXT, relief="flat",
                         font=("Segoe UI", 8), highlightbackground=PILL_LINE, highlightthickness=1).pack(side="left", fill="x", expand=True, ipady=2)

        foot = tk.Frame(p, bg=SET_BG)
        foot.pack(fill="x", pady=(10, 4))
        RoundedButton(
            foot, text="Save Changes", command=self._on_save_all_changes,
            bg=self.accent, hover_bg="#2563eb", active_bg="#1e40af", fg="#ffffff",
            border=self.accent, parent_bg=SET_BG, radius=12, padx=16, pady=4, width=124, height=30
        ).pack(side="right")

    def _on_save_all_changes(self) -> None:
        updates: dict[str, dict[str, str]] = {}
        for pid in FREE_PROVIDERS:
            updates[pid] = {
                "api_key": self._api_key_vars[pid].get().strip(),
                "model": self._api_model_vars[pid].get().strip(),
                "base_url": self._custom_url_var.get().strip() if pid == "custom" else "",
            }
        chosen_prov = self._active_prov_var.get().strip() if hasattr(self, "_active_prov_var") else self.ctrl.active_provider
        self._api_status_lbl.configure(text="Applying changes...", fg=SUB)
        def _bg():
            ok, msg = self.ctrl.save_all_providers(updates, active_provider=chosen_prov)
            self.ctrl.events.put(("api_status", ok, msg))
        import threading as _th
        _th.Thread(target=_bg, daemon=True, name="anu-api-save").start()

    def _on_save_api(self, pid: str) -> None:
        key = self._api_key_vars[pid].get().strip()
        model = self._api_model_vars[pid].get().strip()
        burl = self._custom_url_var.get().strip() if pid == "custom" else ""
        msg = self.ctrl.save_provider_key(pid, key, base_url=burl, model=model)
        self._api_key_vars[pid].set("")
        if self.ctrl.settings and self.ctrl.settings.get_api_key(pid):
            self._api_dots[pid].configure(text="●", fg=GREEN)
        self._api_status_lbl.configure(text=msg, fg=GREEN)

    def _on_use_api(self, pid: str) -> None:
        key = self._api_key_vars[pid].get().strip()
        if key:
            self._on_save_api(pid)
        model = self._api_model_vars[pid].get().strip()
        self._api_status_lbl.configure(text=f"Switching to {pid}...", fg=SUB)
        def _bg():
            ok, msg = self.ctrl.switch_provider(pid, model=model or None)
            self.ctrl.events.put(("api_status", ok, msg))
        import threading as _th
        _th.Thread(target=_bg, daemon=True, name="anu-api-switch").start()

    def _build_settings_env(self) -> None:
        from .config import ENV_PATH

        p = tk.Frame(self._s_content, bg=SET_BG)
        self._s_pages["env"] = p

        hdr = tk.Frame(p, bg=SET_BG)
        hdr.pack(fill="x", pady=(2, 2))
        tk.Label(hdr, text="Environment (.env)", fg=TEXT, bg=SET_BG, font=("Segoe UI Semibold", 10)).pack(side="left")
        RoundedButton(
            hdr, text="Save .env", command=self._on_save_env_file,
            bg=self.accent, hover_bg="#2563eb", active_bg="#1e40af", fg="#ffffff",
            border=self.accent, parent_bg=SET_BG, radius=12, padx=14, pady=3, width=96, height=28
        ).pack(side="right")
        RoundedButton(
            hdr, text="Reload", command=self._load_env_editor,
            bg=SET_ACTIVE, hover_bg="#c4daf7", active_bg="#b3cff5", fg=TEXT,
            border=PILL_LINE, parent_bg=SET_BG, radius=12, padx=10, pady=3, width=72, height=28
        ).pack(side="right", padx=(0, 6))

        tk.Label(p, text=f"File: {ENV_PATH}", fg=MUTED, bg=SET_BG, font=("Segoe UI", 8), anchor="w").pack(fill="x", pady=(0, 4))
        self._env_status_lbl = tk.Label(p, text="", fg=GREEN, bg=SET_BG, font=("Segoe UI Semibold", 8), anchor="w")
        self._env_status_lbl.pack(fill="x", pady=(0, 6))

        add_card = tk.Frame(p, bg=SET_CARD, padx=10, pady=8, highlightbackground=PILL_LINE, highlightthickness=1)
        add_card.pack(fill="x", pady=(0, 8))
        tk.Label(add_card, text="Add or Update Key", fg=TEXT, bg=SET_CARD, font=("Segoe UI Semibold", 9)).pack(anchor="w", pady=(0, 4))

        row = tk.Frame(add_card, bg=SET_CARD)
        row.pack(fill="x")
        self._env_key_var = tk.StringVar(value="")
        self._env_val_var = tk.StringVar(value="")
        tk.Label(row, text="Key", fg=SUB, bg=SET_CARD, font=("Segoe UI", 8)).pack(side="left", padx=(0, 4))
        k_ent = tk.Entry(row, textvariable=self._env_key_var, width=20, bg=PILL_BG, fg=TEXT, relief="flat",
                         font=("Consolas", 9), highlightbackground=PILL_LINE, highlightthickness=1)
        k_ent.pack(side="left", ipady=3, padx=(0, 8))
        tk.Label(row, text="Value", fg=SUB, bg=SET_CARD, font=("Segoe UI", 8)).pack(side="left", padx=(0, 4))
        v_ent = tk.Entry(row, textvariable=self._env_val_var, bg=PILL_BG, fg=TEXT, relief="flat",
                         font=("Consolas", 9), highlightbackground=PILL_LINE, highlightthickness=1)
        v_ent.pack(side="left", fill="x", expand=True, ipady=3, padx=(0, 8))
        RoundedButton(
            row, text="Add & Save", command=self._on_add_env_key,
            bg=self.accent, hover_bg="#2563eb", active_bg="#1e40af", fg="#ffffff",
            border=self.accent, parent_bg=SET_CARD, radius=10, padx=10, pady=2, width=88, height=26
        ).pack(side="right")

        ed_wrap = tk.Frame(p, bg=PILL_BG, highlightbackground=PILL_LINE, highlightthickness=1)
        ed_wrap.pack(fill="both", expand=True, pady=(0, 6))
        yscroll = ttk.Scrollbar(ed_wrap, orient="vertical")
        yscroll.pack(side="right", fill="y")
        self._env_text = tk.Text(
            ed_wrap, bg=PILL_BG, fg=TEXT, insertbackground=self.accent, relief="flat",
            font=("Consolas", 9), wrap="none", height=16, bd=0, padx=8, pady=6,
            yscrollcommand=yscroll.set
        )
        self._env_text.pack(side="left", fill="both", expand=True)
        yscroll.configure(command=self._env_text.yview)
        self._load_env_editor()

    def _load_env_editor(self) -> None:
        from .config import ENV_PATH
        content = ENV_PATH.read_text(encoding="utf-8") if ENV_PATH.exists() else ""
        self._env_text.delete("1.0", "end")
        self._env_text.insert("1.0", content)
        if hasattr(self, "_env_status_lbl"):
            self._env_status_lbl.configure(text=f"Loaded {ENV_PATH.name}", fg=SUB)

    def _on_add_env_key(self) -> None:
        import re as _re
        key = self._env_key_var.get().strip()
        if not _re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            self._env_status_lbl.configure(text="Invalid key name (use letters, digits, _).", fg=RED)
            return
        val = self._env_val_var.get().replace("\r", "").replace("\n", "").replace("\x00", "").strip()
        lines = self._env_text.get("1.0", "end-1c").splitlines()
        updated = False
        new_lines: list[str] = []
        for line in lines:
            if line.strip().startswith(f"{key}="):
                new_lines.append(f"{key}={val}")
                updated = True
            else:
                new_lines.append(line)
        if not updated:
            new_lines.append(f"{key}={val}")
        self._env_text.delete("1.0", "end")
        self._env_text.insert("1.0", "\n".join(new_lines) + "\n")
        self._env_key_var.set("")
        self._env_val_var.set("")
        self._on_save_env_file()

    def _on_save_env_file(self) -> None:
        from .config import ENV_PATH, Settings, save_env_text
        raw = self._env_text.get("1.0", "end-1c")
        try:
            save_env_text(raw, ENV_PATH)
            self.ctrl.settings = Settings()
            line_count = len([ln for ln in raw.splitlines() if ln.strip()])
            self._env_status_lbl.configure(text=f"Saved {ENV_PATH.name} ({line_count} active lines)", fg=GREEN)
        except Exception as e:
            self._env_status_lbl.configure(text=f"Save failed: {str(e)[:80]}", fg=RED)

    def _build_settings_voice(self) -> None:
        p = tk.Frame(self._s_content, bg=SET_BG)
        self._s_pages["voice"] = p

        tk.Label(p, text="Language (Hindi / Hinglish / English)", fg=SUB, bg=SET_BG, font=("Segoe UI", 8)).pack(anchor="w", pady=(2, 3))
        lang_labels = [l for l, _ in LANGUAGE_CHOICES]
        cur_lang = next((l for l, code in LANGUAGE_CHOICES if code == self.ctrl.language), lang_labels[0])
        self._lang_var = tk.StringVar(value=cur_lang)
        lcb = ttk.Combobox(p, textvariable=self._lang_var, values=lang_labels, state="readonly")
        lcb.pack(fill="x", pady=(0, 6))
        lcb.bind("<<ComboboxSelected>>", lambda _e: self.ctrl.set_pref(
            "language", next(code for l, code in LANGUAGE_CHOICES if l == self._lang_var.get())))

        tk.Label(p, text="Voice (Verified Hindi, Hinglish & Soft Female)", fg=SUB, bg=SET_BG, font=("Segoe UI", 8)).pack(anchor="w", pady=(2, 3))
        vrow = tk.Frame(p, bg=SET_BG)
        vrow.pack(fill="x", pady=(0, 4))
        vlabels = [v[0] for v in VOICE_PRESETS]
        cur_v = next((v[0] for v in VOICE_PRESETS if v[1] == self.ctrl.tts_voice), vlabels[0])
        self._voice_var = tk.StringVar(value=cur_v)
        vcb = ttk.Combobox(vrow, textvariable=self._voice_var, values=vlabels, state="readonly", width=32)
        vcb.pack(side="left", fill="x", expand=True)
        vcb.bind("<<ComboboxSelected>>", self._on_voice_select)
        tk.Button(vrow, text="▶ Preview", command=lambda: self.ctrl.preview_voice(),
                  bg=SET_CARD, fg=self.accent, relief="flat", font=("Segoe UI Semibold", 8), padx=10, pady=3, cursor="hand2").pack(side="left", padx=(6, 0))

        tk.Label(
            p,
            text="Verified live: 4 Gemini v1beta TTS voices (Aoede, Kore, Zephyr, Vindemiatrix; auto-fallback on 429) + 11 free Edge-TTS Hindi/Hinglish voices. Note: Gemini Helium is a text model without TTS audio output.",
            fg=MUTED, bg=SET_BG, font=("Segoe UI", 7), wraplength=490, justify="left",
        ).pack(anchor="w", pady=(0, 6))

        srow = tk.Frame(p, bg=SET_BG)
        srow.pack(fill="x", pady=(2, 4))
        tk.Label(srow, text="Speaking Speed:", fg=SUB, bg=SET_BG, font=("Segoe UI", 8)).pack(side="left")
        spd_labels = [lbl for lbl, _, _ in SPEED_PRESETS]
        cur_spd = next((lbl for lbl, val, _ in SPEED_PRESETS if abs(val - self.ctrl.tts_speed) < 0.05), spd_labels[-1])
        self._speed_var = tk.StringVar(value=cur_spd)
        scb = ttk.Combobox(srow, textvariable=self._speed_var, values=spd_labels, state="readonly", width=22)
        scb.pack(side="left", padx=6)
        scb.bind("<<ComboboxSelected>>", lambda _e: self.ctrl.set_pref(
            "tts_speed", next(val for lbl, val, _ in SPEED_PRESETS if lbl == self._speed_var.get())))

        # Pitch & Volume sliders (live, no restart)
        prow = tk.Frame(p, bg=SET_BG)
        prow.pack(fill="x", pady=(2, 2))
        tk.Label(prow, text="Pitch (Hz):", fg=SUB, bg=SET_BG, font=("Segoe UI", 8), width=12, anchor="w").pack(side="left")
        self._pitch_scale = tk.Scale(
            prow, from_=-12, to=16, resolution=1, orient="horizontal",
            bg=SET_BG, fg=TEXT, troughcolor=SET_CARD, highlightthickness=0, bd=0,
            command=lambda val: self.ctrl.set_pref("tts_pitch_hz", int(float(val))),
        )
        self._pitch_scale.set(self.ctrl.tts_pitch_hz)
        self._pitch_scale.pack(side="left", fill="x", expand=True)

        volrow = tk.Frame(p, bg=SET_BG)
        volrow.pack(fill="x", pady=(0, 6))
        tk.Label(volrow, text="Voice Volume:", fg=SUB, bg=SET_BG, font=("Segoe UI", 8), width=12, anchor="w").pack(side="left")
        self._vol_scale = tk.Scale(
            volrow, from_=10, to=100, resolution=5, orient="horizontal",
            bg=SET_BG, fg=TEXT, troughcolor=SET_CARD, highlightthickness=0, bd=0,
            command=lambda val: self.ctrl.set_pref("tts_volume", int(float(val))),
        )
        self._vol_scale.set(self.ctrl.tts_volume)
        self._vol_scale.pack(side="left", fill="x", expand=True)

        # Compact Voice Library with per-voice Preview & Use buttons
        tk.Label(p, text="Quick Voice Previews (Hindi / Hinglish / Multilingual / Soft Female)",
                 fg=SUB, bg=SET_BG, font=("Segoe UI Semibold", 8)).pack(anchor="w", pady=(4, 2))
        vlib = tk.Frame(p, bg=SET_BG)
        vlib.pack(fill="x", pady=(0, 6))
        self._voice_use_btns: dict[str, tk.Button] = {}
        for label, vid, _p, _r in VOICE_PRESETS:
            row_v = tk.Frame(vlib, bg=SET_CARD, padx=8, pady=4, highlightbackground=PILL_LINE, highlightthickness=1)
            row_v.pack(fill="x", pady=2)
            tk.Label(row_v, text=label, fg=TEXT, bg=SET_CARD, font=("Segoe UI", 8), anchor="w").pack(side="left", fill="x", expand=True)
            ub = tk.Button(row_v, text="Use", command=lambda v=vid, l=label: self._pick_voice_from_list(v, l),
                           bg=self.accent if vid == self.ctrl.tts_voice else SET_ACTIVE,
                           fg="#ffffff" if vid == self.ctrl.tts_voice else TEXT,
                           relief="flat", font=("Segoe UI Semibold", 7), padx=8, pady=2, cursor="hand2")
            ub.pack(side="right", padx=(4, 0))
            self._voice_use_btns[vid] = ub
            tk.Button(row_v, text="▶", command=lambda v=vid: self.ctrl.preview_voice(voice_id=v),
                      bg=PILL_BG, fg=self.accent, relief="flat", font=("Segoe UI Semibold", 8), width=3, pady=1, cursor="hand2").pack(side="right")

        wrow = tk.Frame(p, bg=SET_BG)
        wrow.pack(fill="x", pady=(2, 4))
        tk.Label(wrow, text="Whisper Model:", fg=SUB, bg=SET_BG, font=("Segoe UI", 8)).pack(side="left")
        self._whisper_var = tk.StringVar(value=self.ctrl.whisper_model)
        wcb = ttk.Combobox(wrow, textvariable=self._whisper_var, values=WHISPER_CHOICES, state="readonly", width=10)
        wcb.pack(side="left", padx=6)
        wcb.bind("<<ComboboxSelected>>", lambda _e: self.ctrl.set_pref("whisper_model", self._whisper_var.get()))
        tk.Button(wrow, text="Test Mic", command=self.ctrl.test_mic,
                  bg=SET_CARD, fg=self.accent, relief="flat", font=("Segoe UI Semibold", 8), padx=10, pady=3, cursor="hand2").pack(side="right")

        self._mic_test_lbl = tk.Label(p, text="", fg=SUB, bg=SET_BG, font=("Segoe UI", 8), anchor="w")
        self._mic_test_lbl.pack(fill="x", pady=(0, 2))

        self._sw_mute = self._setting_row(
            p, "Mute Microphone (Ctrl + Space + M)", self.ctrl.mic_muted,
            lambda v: self.ctrl.toggle_mute(v),
        )
        self._setting_row(p, "Voice Output (TTS)", self.ctrl.voice_out,
                          lambda v: self.ctrl.set_pref("voice_out", v))
        self._setting_row(p, "Background Noise Cancellation", self.ctrl.noise_cancellation,
                          lambda v: self.ctrl.set_pref("noise_cancellation", v))
        self._setting_row(p, "Barge-In (Headphones)", self.ctrl.barge_in,
                          lambda v: self.ctrl.set_pref("barge_in", v))

    def _build_settings_appearance(self) -> None:
        p = tk.Frame(self._s_content, bg=SET_BG)
        self._s_pages["appearance"] = p

        tk.Label(p, text="UI Style", fg=SUB, bg=SET_BG, font=("Segoe UI", 8)).pack(anchor="w", pady=(2, 4))
        srow = tk.Frame(p, bg=SET_BG)
        srow.pack(fill="x", pady=(0, 8))
        for skey, smeta in UI_STYLES.items():
            tk.Button(
                srow, text=smeta["label"], command=lambda k=skey: self.ctrl.set_pref("ui_style", k),
                bg=self.accent if self.ctrl.ui_style == skey else SET_CARD,
                fg="#ffffff" if self.ctrl.ui_style == skey else TEXT,
                relief="flat", font=("Segoe UI Semibold", 8), padx=10, pady=5, cursor="hand2"
            ).pack(side="left", padx=(0, 6))

        tk.Label(p, text="Glass Opacity", fg=SUB, bg=SET_BG, font=("Segoe UI", 8)).pack(anchor="w", pady=(2, 2))
        op = tk.Scale(
            p, from_=0.78, to=1.0, resolution=0.02, orient="horizontal",
            bg=SET_BG, fg=TEXT, troughcolor=SET_CARD, highlightthickness=0, bd=0,
            command=lambda val: self.ctrl.set_pref("opacity", float(val))
        )
        op.set(self.ctrl.opacity)
        op.pack(fill="x", pady=(0, 8))

        tk.Label(p, text="Accent Glow", fg=SUB, bg=SET_BG, font=("Segoe UI", 8)).pack(anchor="w", pady=(2, 4))
        trow = tk.Frame(p, bg=SET_BG)
        trow.pack(fill="x", pady=(0, 8))
        for key, label in [("blue", "Electric Blue"), ("purple", "Blue-Purple"), ("pink", "Soft Pink")]:
            tk.Button(trow, text=label, command=lambda k=key: self.ctrl.set_pref("accent_theme", k),
                      bg=SET_CARD, fg=THEMES[key]["accent"], relief="flat", font=("Segoe UI Semibold", 8),
                      padx=10, pady=5, cursor="hand2").pack(side="left", padx=(0, 6))

        tk.Label(p, text="Position", fg=SUB, bg=SET_BG, font=("Segoe UI", 8)).pack(anchor="w", pady=(2, 4))
        prow = tk.Frame(p, bg=SET_BG)
        prow.pack(fill="x", pady=(0, 6))
        for pos, label in [("top", "Top Center"), ("bottom", "Bottom Center")]:
            tk.Button(prow, text=label, command=lambda v=pos: self.ctrl.set_pref("position", v),
                      bg=SET_CARD, fg=TEXT, relief="flat", font=("Segoe UI Semibold", 8),
                      padx=12, pady=5, cursor="hand2").pack(side="left", padx=(0, 6))

        self._setting_row(p, "Always On Top", self.ctrl.always_on_top,
                          lambda v: self.ctrl.set_pref("always_on_top", v))

    def _build_settings_hotkeys(self) -> None:
        p = tk.Frame(self._s_content, bg=SET_BG)
        self._s_pages["hotkeys"] = p
        rows = [
            ('Say "Hey Anu"', "Auto-open mic & listen to task"),
            ("Double-click A logo", "Open / Close Settings"),
            ("Ctrl + ,", "Open / Close Settings"),
            ("Esc", "Cancel / Stop current action"),
            ("Enter", "Send prompt"),
            ("Ctrl + M", "Start / Stop Mic listening"),
            ("Ctrl + Space", "Toggle Hands-Free Mode"),
            ("Ctrl + Space + M", "Mute / Unmute Mic (Live Chat)"),
            ("Ctrl + Shift + M", "Open compact Music bar"),
        ]
        for key, desc in rows:
            r = tk.Frame(p, bg=SET_CARD, padx=10, pady=6)
            r.pack(fill="x", pady=3)
            tk.Label(r, text=key, fg=self.accent, bg=SET_CARD, font=("Segoe UI Semibold", 8), width=18, anchor="w").pack(side="left")
            tk.Label(r, text=desc, fg=TEXT, bg=SET_CARD, font=("Segoe UI", 8)).pack(side="left")

    def _build_settings_permissions(self) -> None:
        p = tk.Frame(self._s_content, bg=SET_BG)
        self._s_pages["permissions"] = p

        self._setting_row(p, "Auto-Approve All Apps & Actions", self.ctrl.auto_approve,
                          lambda v: self.ctrl.set_pref("auto_approve", v))
        tk.Label(
            p,
            text="When enabled, Anu opens any installed app and performs screen/media actions without asking every time. Destructive commands (rm, del, format) and .env/.ssh files remain blocked.",
            fg=SUB, bg=SET_BG, font=("Segoe UI", 8), wraplength=330, justify="left"
        ).pack(anchor="w", pady=(2, 10))

        self._setting_row(p, "Share button names", self.ctrl.share_button_names,
                          lambda v: self.ctrl.set_pref("share_button_names", v))
        tk.Label(
            p,
            text="Helps your AI find things (like WhatsApp chats on the left side). Names can include private text.",
            fg=SUB, bg=SET_BG, font=("Segoe UI", 8), wraplength=330, justify="left"
        ).pack(anchor="w", pady=(2, 10))

        tk.Label(p, text="Allowed Folders", fg=SUB, bg=SET_BG, font=("Segoe UI", 8)).pack(anchor="w")
        dirs = "\n".join(f"• {d}" for d in (self.ctrl.settings.allowed_dirs if self.ctrl.settings else []))
        tk.Label(p, text=dirs or "(loading...)", fg=MUTED, bg=SET_BG, font=("Segoe UI", 8), justify="left").pack(anchor="w", pady=(4, 0))

    def _build_settings_about(self) -> None:
        p = tk.Frame(self._s_content, bg=SET_BG)
        self._s_pages["about"] = p

        tk.Label(p, text="Anu — Autonomous AI Desktop Agent", fg=TEXT, bg=SET_BG, font=("Segoe UI Semibold", 10)).pack(anchor="w", pady=(4, 2))
        tk.Label(p, text="Floating glassmorphism interface powered by Gemini + local Whisper STT + Edge TTS.",
                 fg=SUB, bg=SET_BG, font=("Segoe UI", 8), wraplength=330, justify="left").pack(anchor="w", pady=(0, 10))

        tk.Label(p, text="Gemini Model", fg=SUB, bg=SET_BG, font=("Segoe UI", 8)).pack(anchor="w", pady=(2, 3))
        cur_m = self.ctrl.settings.gemini_model if self.ctrl.settings else MODEL_CHOICES[0]
        self._model_var = tk.StringVar(value=cur_m)
        mcb = ttk.Combobox(p, textvariable=self._model_var, values=MODEL_CHOICES, state="readonly")
        mcb.pack(fill="x", pady=(0, 10))
        mcb.bind("<<ComboboxSelected>>", lambda _e: self.ctrl.set_pref("gemini_model", self._model_var.get()))

        tk.Button(p, text="Setup & Animated Tour", command=self._open_setup_wizard,
                  bg=SET_ACTIVE, fg=self.accent, relief="flat", font=("Segoe UI Semibold", 8), padx=12, pady=5, cursor="hand2").pack(anchor="w", pady=(0, 8))
        tk.Button(p, text="Open Music Bar", command=lambda: (self.toggle_settings(), self.ctrl.open_music_mode()),
                  bg=SET_CARD, fg=TEXT, relief="flat", font=("Segoe UI Semibold", 8), padx=12, pady=5, cursor="hand2").pack(anchor="w", pady=(0, 8))
        tk.Button(p, text="Quit Anu", command=self.close,
                  bg="#fee2e2", fg="#dc2626", relief="flat", font=("Segoe UI Semibold", 8), padx=12, pady=5, cursor="hand2").pack(anchor="w")

    def _open_setup_wizard(self) -> None:
        self.toggle_settings()
        import subprocess
        if getattr(sys, "frozen", False):
            subprocess.Popen([sys.executable, "--setup"])
        else:
            from .config import ROOT
            subprocess.Popen([sys.executable, str(ROOT / "main.py"), "--setup"])

    def _on_mic_select(self, _e=None) -> None:
        chosen = self._mic_var.get()
        dev = next((d for d, lbl in self._mic_choices if lbl == chosen), None)
        self.ctrl.set_pref("mic_device", dev)

    def _sync_voice_buttons(self) -> None:
        for v_id, btn in getattr(self, "_voice_use_btns", {}).items():
            try:
                active = (v_id == self.ctrl.tts_voice)
                btn.configure(bg=self.accent if active else SET_ACTIVE, fg="#ffffff" if active else TEXT)
            except Exception:
                pass

    def _on_voice_select(self, _e=None) -> None:
        chosen = self._voice_var.get()
        vid = next((v[1] for v in VOICE_PRESETS if v[0] == chosen), VOICE_PRESETS[0][1])
        self.ctrl.set_pref("tts_voice", vid)
        self._sync_voice_buttons()
        self.ctrl.preview_voice(voice_id=vid)

    def _pick_voice_from_list(self, vid: str, label: str) -> None:
        self._voice_var.set(label)
        self.ctrl.set_pref("tts_voice", vid)
        self._sync_voice_buttons()
        self.ctrl.preview_voice(voice_id=vid)

    # ------------------------------------------------------------------ Event Queue
    def _drain_events(self) -> None:
        if self.ctrl._closing:
            return
        import time as _t
        latest_level = None
        latest_live_cap = None
        while True:
            try:
                ev = self.ctrl.events.get_nowait()
            except queue.Empty:
                break
            kind = ev[0]
            if kind == "level":
                latest_level = ev[1]
            elif kind == "live_caption":
                latest_live_cap = ev[1]
            elif kind == "api_status":
                _, ok, msg = ev
                if self._settings_win and self._settings_win.winfo_exists():
                    for pid in FREE_PROVIDERS:
                        if pid in self._api_key_vars:
                            self._api_key_vars[pid].set("")
                        if pid in self._api_dots and self.ctrl.settings and self.ctrl.settings.get_api_key(pid):
                            self._api_dots[pid].configure(text="●", fg=GREEN)
                    if hasattr(self, "_api_status_lbl"):
                        self._api_status_lbl.configure(text=msg, fg=GREEN if ok else RED)
                if ok:
                    self._render_state("completed", sub=msg)
            elif kind == "prefs":
                self._apply_appearance()
                if self._settings_win and self._settings_win.winfo_exists():
                    if hasattr(self, "_sw_hf"):
                        self._sw_hf.set(self.ctrl.hands_free)
                    if hasattr(self, "_sw_wake"):
                        self._sw_wake.set(self.ctrl.wake_word_enabled)
                    if hasattr(self, "_sw_mem"):
                        self._sw_mem.set(self.ctrl.auto_memory)
                    if hasattr(self, "_speed_var"):
                        cur_spd = next(
                            (lbl for lbl, val, _ in SPEED_PRESETS if abs(val - self.ctrl.tts_speed) < 0.05),
                            SPEED_PRESETS[-1][0],
                        )
                        self._speed_var.set(cur_spd)
                    if hasattr(self, "_lang_var"):
                        cur_l = next((l for l, c in LANGUAGE_CHOICES if c == self.ctrl.language), LANGUAGE_CHOICES[0][0])
                        self._lang_var.set(cur_l)
                    if hasattr(self, "_voice_var"):
                        cur_v = next((v[0] for v in VOICE_PRESETS if v[1] == self.ctrl.tts_voice), VOICE_PRESETS[0][0])
                        self._voice_var.set(cur_v)
                        self._sync_voice_buttons()
            elif kind == "ready":
                self._apply_appearance()
                self._render_state("idle")
                self.ctrl.speak("Hey! Anu is here for you.")
            elif kind == "init_error":
                self._render_state("error", caption=ev[1][:64], sub=ev[1])
            elif kind == "state":
                if ev[1] in ("listening", "understanding", "working"):
                    self._user_minimized = False
                    if self.root.state() in ("withdrawn", "iconic"):
                        self.root.deiconify()
                self._render_state(ev[1], caption=ev[2] if len(ev) > 2 else "")
            elif kind == "working":
                self._render_state("working", caption=ev[2], sub=ev[1])
            elif kind == "completed":
                latest_live_cap = None
                self._render_state("completed", sub=ev[1])
            elif kind == "error":
                latest_live_cap = None
                self._render_state("error", caption=ev[1], sub=ev[1])
            elif kind == "music":
                _, title, sub, playing = ev
                self.music_title.configure(text=title)
                self.music_sub.configure(text=sub)
                self.play_btn.configure(text="⏸" if playing else "▶")
                self._render_state("music")
            elif kind == "screen_activity":
                _, cursor_active, step_txt = ev
                self.status_dot_cv.itemconfigure(
                    self.status_dot_id,
                    fill=self.accent if cursor_active else ("#f59e0b" if self.ctrl.mic_muted else GREEN),
                )
                if cursor_active and step_txt:
                    self._show_caption(step_txt, dot_color=self.accent)
            elif kind == "email_draft":
                self._open_email_composer(ev[1])
            elif kind == "global_escape":
                self._on_escape()
            elif kind == "global_enter":
                self._on_enter_end_convo()
            elif kind == "toggle_hands_free":
                self.ctrl.toggle_hands_free()
            elif kind == "toggle_mute":
                self.ctrl.toggle_mute()
            elif kind == "mute_state":
                muted = bool(ev[1])
                self.status_dot_cv.itemconfigure(self.status_dot_id, fill="#f59e0b" if muted else GREEN)
                if self._settings_win and self._settings_win.winfo_exists() and hasattr(self, "_sw_mute"):
                    self._sw_mute.set(muted)
                if hasattr(self, "cap_mute_btn"):
                    self.cap_mute_btn._text = "Muted" if muted else "Mute"
                    self.cap_mute_btn.configure_colors(
                        bg="#fee2e2" if muted else SET_CARD,
                        fg="#dc2626" if muted else SUB,
                        hover_bg="#fecaca" if muted else SET_ACTIVE,
                    )
            elif kind == "mic_permission":
                _, status, detail = ev
                if status == "denied":
                    self._show_mic_permission_banner(detail)
                elif status == "unavailable":
                    self._show_caption(detail, dot_color=RED)
            elif kind == "caption":
                self._show_caption(ev[1], dot_color=self.accent)
            elif kind == "stt_partial":
                txt = (ev[1] or "").strip()
                norm = " ".join(txt.lower().split())
                if txt and norm != self._last_partial_norm:
                    self._last_partial_norm = norm
                    self._last_user_speech = txt
                    self._show_caption(txt, dot_color=GREEN, tag="partial", speaker="You")
            elif kind == "stt_final":
                txt = (ev[1] or "").strip()
                if txt:
                    self._last_user_speech = txt.split("  ·  ")[0].strip()
                    self._last_partial_norm = " ".join(self._last_user_speech.lower().split())
                    self._show_caption(txt, dot_color=self.accent, tag="read", speaker="You")
            elif kind == "minimize_ui":
                self._user_minimized = True
                self.cap_win.withdraw()
                self.root.withdraw()
            elif kind == "speak_chunk":
                self._start_word_highlight(ev[1], ev[2])
            elif kind == "mic_test":
                if self._settings_win and self._settings_win.winfo_exists() and hasattr(self, "_mic_test_lbl"):
                    self._mic_test_lbl.configure(text=ev[1])
            elif kind == "reminder":
                self._render_state("completed", sub=ev[1])
                self.ctrl.speak(ev[1])
            elif kind == "gate_ask":
                self._show_gate(ev[1], ev[2])
        if latest_level is not None:
            self.mic_wave.set_level(latest_level)
            if self.state == "listening":
                self.mic_wave.step(mode="mic")
        if latest_live_cap is not None and (_t.monotonic() - self._last_cap_draw >= 0.08):
            self._last_cap_draw = _t.monotonic()
            self._full_reply_text = latest_live_cap
            self._show_caption(latest_live_cap, dot_color=self.accent, highlight_mode=bool(self._hl_timer), speaker="Anu")
        poll_ms = 16 if self.state == "listening" else (24 if self.state in ("understanding", "working") else 45)
        self.root.after(poll_ms, self._drain_events)

    def close(self) -> None:
        if self._esc_listener is not None:
            try:
                self._esc_listener.stop()
            except Exception:
                pass
            self._esc_listener = None
        self.ctrl.shutdown()
        if self._settings_win and self._settings_win.winfo_exists():
            self._settings_win.destroy()
        self.cap_win.destroy()
        self.root.destroy()

    def _keep_on_top(self) -> None:
        if self.ctrl._closing:
            return
        if self.ctrl.always_on_top and not self._user_minimized:
            try:
                if self.root.state() in ("withdrawn", "iconic"):
                    self.root.deiconify()
                # Clamp back onto visible screen if dragged off-edge or monitor changed
                sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
                x, y = self.root.winfo_x(), self.root.winfo_y()
                nx = max(4, min(x, sw - self.pill_w - 4))
                ny = max(4, min(y, sh - self.pill_h - 4))
                if nx != x or ny != y:
                    self.root.geometry(f"+{nx}+{ny}")
                force_hwnd_topmost(self.root)
                if self.cap_win.winfo_viewable():
                    force_hwnd_topmost(self.cap_win)
                if self._settings_win and self._settings_win.winfo_exists():
                    force_hwnd_topmost(self._settings_win)
            except Exception:
                pass
        self.root.after(1200, self._keep_on_top)

    def _periodic_trim(self) -> None:
        if self.ctrl._closing:
            return
        self.root.after(120000, self._periodic_trim)

    def run(self) -> int:
        self.root.mainloop()
        return 0


def run_topbar(settings=None) -> int:
    from .startup import acquire_single_instance
    if not acquire_single_instance():
        return 0
    return AnuFloatingUI(settings).run()


if __name__ == "__main__":
    raise SystemExit(run_topbar())
