"""Anu — Minimal, futuristic, glassmorphism floating Windows desktop AI assistant UI.

All agent/memory/voice/media execution lives in skydive.controller.AgentController.
This module renders the floating pill, detached caption pill, and hidden Settings window.
"""
from __future__ import annotations

import ctypes
import os
import queue
import sys
import time
import tkinter as tk
from tkinter import ttk

from .controller import LANGUAGE_CHOICES, AgentController
from .gemini_live import GEMINI_LIVE_MODELS, GEMINI_LIVE_VOICES
from .providers import FREE_PROVIDERS
from .ui_widgets import (
    EqBarsCanvas,
    OrbCanvas,
    RoundedButton,
    ScreenScannerOverlay,
    SpinnerCanvas,
    ToggleSwitch,
    WaveformCanvas,
    apply_frosted_backdrop,
    apply_rounded_region,
    apply_smooth_window,
    attach_spring_motion,
    draw_anu_logo,
    draw_round_rect,
    ease_out_cubic,
    force_hwnd_topmost,
    lerp_hex,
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
        "rim_outer": "#94a3b8",
        "rim_inner": "#475569",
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
        "rim_outer": "#334155",
        "rim_inner": "#1e293b",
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
        "rim_outer": "#cbd5e1",
        "rim_inner": "#e2e8f0",
        "cap_bg": "#ffffff",
        "cap_alpha": 0.96,
        "fg": "#0f172a",
        "sub": "#475569",
        "wave": "#1e293b",
    },
}

ISLAND_SIZES = {
    "idle": (558, 62),
    "listening": (476, 66),
    "live": (492, 66),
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
        self._history_win: tk.Toplevel | None = None
        self._email_win: tk.Toplevel | None = None
        self._scan_overlay: ScreenScannerOverlay | None = None
        self._dashboard = None
        self._settings_tab = "brain"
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
        self._esc_first_ts = 0.0
        self._last_esc_cancel_ts = 0.0
        self._last_enter_ts = 0.0
        self._raise_timers: list[str] = []
        self._pill_hover_t = 0.0
        self._pill_hover_tgt = 0.0
        self._pill_hover_timer: str | None = None
        self._cap_anim_timer: str | None = None
        self._cap_target_alpha = 0.86
        self._morph_start = ISLAND_SIZES["idle"]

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
        apply_rounded_region(self.root, width=self.pill_w, height=self.pill_h)
        self._render_state("idle")
        self.ctrl.start()

        self._drain_timer: str | None = self.root.after(30, self._drain_events)
        self._keep_top_timer: str | None = self.root.after(1200, self._keep_on_top)
        self._trim_timer: str | None = self.root.after(60000, self._periodic_trim)

    # ------------------------------------------------------------------ Pill construction
    def _build_pill(self) -> None:
        self.pill_canvas = tk.Canvas(
            self.root, width=self.pill_w, height=self.pill_h,
            bg=CHROMA, highlightthickness=0, bd=0
        )
        self.pill_canvas.pack(fill="both", expand=True)
        self._draw_pill_bg()

        # Left header: clean static Anu logo + online status dot + subtle divider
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

        # Pill-wide hover glow transitions for rounded border luminance
        self.root.bind("<Enter>", self._on_pill_enter, add="+")
        self.root.bind("<Leave>", self._on_pill_leave, add="+")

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

    def _on_pill_enter(self, _e=None) -> None:
        self._pill_hover_tgt = 1.0
        self._kick_pill_hover()

    def _on_pill_leave(self, _e=None) -> None:
        # Stay lit while pointer is inside a child widget of self.root
        try:
            px, py = self.root.winfo_pointerxy()
            rx, ry = self.root.winfo_rootx(), self.root.winfo_rooty()
            inside = (rx <= px <= rx + self.pill_w) and (ry <= py <= ry + self.pill_h)
            if inside:
                return
        except Exception:
            pass
        self._pill_hover_tgt = 0.0
        self._kick_pill_hover()

    def _kick_pill_hover(self) -> None:
        if self._pill_hover_timer is None:
            self._pill_hover_timer = self.root.after(16, self._step_pill_hover)

    def _step_pill_hover(self) -> None:
        self._pill_hover_timer = None
        if self.ctrl._closing:
            return
        self._pill_hover_t += (self._pill_hover_tgt - self._pill_hover_t) * 0.24
        self._draw_pill_bg()
        if abs(self._pill_hover_tgt - self._pill_hover_t) > 0.02:
            self._pill_hover_timer = self.root.after(16, self._step_pill_hover)
        else:
            self._pill_hover_t = self._pill_hover_tgt
            self._draw_pill_bg()

    def _draw_pill_bg(self) -> None:
        self.pill_canvas.delete("pill_bg")
        r = max(18.0, (self.pill_h - 3.0) / 2.0)
        st = UI_STYLES.get(self.ctrl.ui_style, UI_STYLES["liquid_glass"])
        base_out = st.get("rim_outer", "") or PILL_LINE
        base_in = st.get("rim_inner", "")
        ht = max(0.0, min(1.0, self._pill_hover_t))
        active_tint = self.accent if self.state in ("listening", "live", "working") else (
            "#a855f7" if self.state == "understanding" else lerp_hex(base_out, self.accent, ht * 0.85)
        )
        rim_out = lerp_hex(base_out, active_tint, max(ht * 0.85, 0.45 if self.state != "idle" else 0.0))
        rim_w = 1.8 + ht * 0.4
        draw_round_rect(
            self.pill_canvas, 1.5, 1.5, self.pill_w - 1.5, self.pill_h - 1.5, r=r,
            fill=self._pill_fill, outline=rim_out, width=rim_w, tags="pill_bg",
        )
        if base_in:
            rim_in = lerp_hex(base_in, "#94a3b8", ht * 0.55)
            draw_round_rect(
                self.pill_canvas, 3.0, 3.0, self.pill_w - 3.0, self.pill_h - 3.0, r=max(16.0, r - 1.5),
                fill="", outline=rim_in, width=1.0, tags="pill_bg",
            )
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
        self._morph_start = (self.pill_w, self.pill_h)
        self._morph_step(target_w, target_h, step=1, total=12)

    def _morph_step(self, target_w: int, target_h: int, step: int, total: int) -> None:
        self._morph_timer = None
        if self.ctrl._closing:
            return
        if step >= total:
            nw, nh = target_w, target_h
        else:
            t = ease_out_cubic(step / float(max(1, total)))
            sw0, sh0 = getattr(self, "_morph_start", (self.pill_w, self.pill_h))
            nw = int(round(sw0 + (target_w - sw0) * t))
            nh = int(round(sh0 + (target_h - sh0) * t))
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
            apply_rounded_region(self.root, width=nw, height=nh)
            if self.cap_win.winfo_viewable():
                self._position_caption(self.cap_win.winfo_width(), self.cap_win.winfo_height())
        except Exception:
            pass

        if nw != target_w or nh != target_h:
            self._morph_timer = self.root.after(14, lambda: self._morph_step(target_w, target_h, step + 1, total))

    def _build_state_frames(self) -> None:
        self.state_frames: dict[str, tk.Frame] = {}
        self._build_idle_frame()

    def _ensure_state_frame(self, state: str) -> tk.Frame:
        if state in self.state_frames:
            return self.state_frames[state]
        builders = {
            "idle": self._build_idle_frame,
            "listening": self._build_listening_frame,
            "live": self._build_live_frame,
            "understanding": self._build_understanding_frame,
            "working": self._build_working_frame,
            "completed": self._build_completed_frame,
            "error": self._build_error_frame,
            "music": self._build_music_frame,
        }
        fn = builders.get(state)
        if fn:
            fn()
        return self.state_frames[state]

    def _build_idle_frame(self) -> None:
        # ---- 1. IDLE: mic, Live button, input, send, visible History & Settings buttons
        f_idle = tk.Frame(self.body, bg=PILL_BG)
        self.state_frames["idle"] = f_idle

        mic_btn = self._circle_btn(f_idle, kind="mic", cmd=self._on_mic_click, bg=PILL_INNER)
        mic_btn.pack(side="left", padx=(2, 5))

        self.live_idle_btn = self._live_pill_btn(f_idle, self._on_live_click)
        self.live_idle_btn.pack(side="left", padx=(0, 6))

        inp_cv = tk.Canvas(f_idle, width=242, height=38, bg=PILL_BG, highlightthickness=0)
        draw_round_rect(inp_cv, 1, 1, 241, 37, r=18, fill=PILL_INNER, outline=PILL_LINE, width=1.2)
        self.entry_var = tk.StringVar(value=PLACEHOLDER)
        self.entry = tk.Entry(
            inp_cv, textvariable=self.entry_var, bg=PILL_INNER, fg=MUTED,
            insertbackground=self.accent, relief="flat", font=("Segoe UI", 10), bd=0
        )
        inp_cv.create_window(121, 19, window=self.entry, width=216, height=24)
        inp_cv.pack(side="left", padx=(0, 6))

        self.entry.bind("<FocusIn>", self._clear_placeholder)
        self.entry.bind("<FocusOut>", self._restore_placeholder)
        self.entry.bind("<Return>", lambda _e: self._on_send())

        send_btn = self._circle_btn(f_idle, kind="send", cmd=self._on_send, bg=PILL_INNER)
        send_btn.pack(side="left", padx=(0, 5))

        self.history_btn = self._circle_btn(f_idle, kind="history", cmd=self.toggle_history, bg=PILL_INNER)
        self.history_btn.pack(side="left", padx=(0, 4))

        self.settings_btn = self._circle_btn(f_idle, kind="settings", cmd=self.toggle_settings, bg=PILL_INNER, ring=PILL_LINE)
        self.settings_btn.pack(side="left")

    def _build_live_frame(self) -> None:
        # ---- LIVE: Gemini Live bidirectional voice-to-voice session
        f_live = tk.Frame(self.body, bg=PILL_BG)
        self.state_frames["live"] = f_live

        self.live_orb = OrbCanvas(
            f_live, size=40, bg=PILL_BG, c1=self.accent, c2="#c084fc", mode="live",
        )
        self.live_orb.pack(side="left", padx=(2, 6))

        lcol = tk.Frame(f_live, bg=PILL_BG, width=118)
        lcol.pack(side="left", fill="y", pady=8)
        lcol.pack_propagate(False)
        tk.Label(lcol, text="Gemini Live", fg=TEXT, bg=PILL_BG, font=("Segoe UI Semibold", 9), anchor="w").pack(fill="x")
        self.live_sub = tk.Label(lcol, text="Connecting...", fg=self.accent, bg=PILL_BG, font=("Segoe UI", 7), anchor="w")
        self.live_sub.pack(fill="x")

        st = UI_STYLES.get(self.ctrl.ui_style, UI_STYLES["liquid_glass"])
        self.live_wave = WaveformCanvas(f_live, width=118, height=32, bars=18, bg=PILL_BG, color=st["wave"], accent=self.accent)
        self.live_wave.pack(side="left", padx=(4, 6))

        self.live_mute_btn = tk.Button(
            f_live, text="🎙", command=self.ctrl.toggle_mute,
            bg=PILL_INNER, fg=TEXT, activebackground=SET_ACTIVE, activeforeground=TEXT,
            relief="flat", font=("Segoe UI", 9), width=3, cursor="hand2", bd=0, highlightthickness=0,
        )
        self.live_mute_btn.pack(side="left", padx=(0, 4))

        self._esc_pill(f_live, self._cancel_task).pack(side="right", padx=(0, 4))
        self._cancel_cross_btn(f_live, self._cancel_task).pack(side="right", padx=(0, 4))

    def _build_listening_frame(self) -> None:
        # ---- 2. LISTENING: glowing mic + live audio waveform + Escx2 + Cancel Cross
        f_listen = tk.Frame(self.body, bg=PILL_BG)
        self.state_frames["listening"] = f_listen

        self.listen_mic = self._circle_btn(f_listen, kind="mic", cmd=self.ctrl.cancel, bg="#172d4d", ring=self.accent)
        self.listen_mic.pack(side="left", padx=(2, 10))

        st = UI_STYLES.get(self.ctrl.ui_style, UI_STYLES["liquid_glass"])
        self.mic_wave = WaveformCanvas(f_listen, width=250, height=36, bars=28, bg=PILL_BG, color=st["wave"], accent=self.accent)
        self.mic_wave.pack(side="left", padx=(0, 8))

        self._esc_pill(f_listen, self._cancel_task).pack(side="right", padx=(0, 4))
        self._cancel_cross_btn(f_listen, self._cancel_task).pack(side="right", padx=(0, 4))

    def _build_understanding_frame(self) -> None:
        # ---- 3. THINKING / UNDERSTANDING: complex Siri orb animation + live step + Escx2 + Cancel Cross
        f_think = tk.Frame(self.body, bg=PILL_BG)
        self.state_frames["understanding"] = f_think

        self.think_orb = OrbCanvas(f_think, size=40, bg=PILL_BG, c1=self.accent, c2="#a855f7", mode="thinking")
        self.think_orb.pack(side="left", padx=(4, 10))

        tcol = tk.Frame(f_think, bg=PILL_BG)
        tcol.pack(side="left", fill="x", expand=True)
        tk.Label(tcol, text="Thinking...", fg=TEXT, bg=PILL_BG, font=("Segoe UI Semibold", 10), anchor="w").pack(fill="x")
        self.think_sub = tk.Label(tcol, text="Understanding...", fg=SUB, bg=PILL_BG, font=("Segoe UI", 8), anchor="w")
        self.think_sub.pack(fill="x")

        self._esc_pill(f_think, self._cancel_task).pack(side="right", padx=(0, 4))
        self._cancel_cross_btn(f_think, self._cancel_task).pack(side="right", padx=(0, 4))

    def _build_working_frame(self) -> None:
        # ---- 4. WORKING: spinning circular indicator + action title/detail + Escx2 + Cancel Cross
        f_work = tk.Frame(self.body, bg=PILL_BG)
        self.state_frames["working"] = f_work

        self.spinner = SpinnerCanvas(f_work, size=34, bg=PILL_BG, track="#334155", arc=self.accent)
        self.spinner.pack(side="left", padx=(6, 12))

        wcol = tk.Frame(f_work, bg=PILL_BG)
        wcol.pack(side="left", fill="x", expand=True)
        tk.Label(wcol, text="Working...", fg=TEXT, bg=PILL_BG, font=("Segoe UI Semibold", 10), anchor="w").pack(fill="x")
        self.work_sub = tk.Label(wcol, text="Processing...", fg=SUB, bg=PILL_BG, font=("Segoe UI", 8), anchor="w")
        self.work_sub.pack(fill="x")

        self._esc_pill(f_work, self._cancel_task).pack(side="right", padx=(0, 4))
        self._cancel_cross_btn(f_work, self._cancel_task).pack(side="right", padx=(0, 4))

    def _build_completed_frame(self) -> None:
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

    def _build_error_frame(self) -> None:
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

    def _build_music_frame(self) -> None:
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
        self._icon_close(f_music, lambda: self._render_state("idle")).pack(side="right", padx=(0, 4))

    def _live_pill_btn(self, parent, cmd) -> tk.Canvas:
        """Compact glowing Live voice-to-voice launcher pill button with smooth hover & click ripple."""
        cv = tk.Canvas(parent, width=52, height=34, bg=PILL_BG, highlightthickness=0, cursor="hand2")

        def _draw(ht: float, pt: float, rt: float) -> None:
            cv.delete("all")
            ins = 1.5 + pt * 1.2
            fill_c = lerp_hex("#162c46", self.accent, ht * 0.85)
            fill_c = lerp_hex(fill_c, "#1d4ed8", pt * 0.45)
            out_c = lerp_hex(self.accent, "#ffffff", ht * 0.45 + rt * 0.4)
            draw_round_rect(cv, ins, ins, 52 - ins, 34 - ins, r=15.0, fill=fill_c, outline=out_c, width=1.3 + ht * 0.6)
            dot_c = lerp_hex(self.accent, "#ffffff", max(ht, pt))
            dr = 3.0 + ht * 0.7
            cv.create_oval(10.5 - dr, 17 - dr, 10.5 + dr, 17 + dr, fill=dot_c, outline="")
            cv.create_text(33, 17 + pt * 0.5, text="Live", fill="#ffffff" if ht > 0.35 else TEXT, font=("Segoe UI Semibold", 8))
            if rt > 0.05:
                grow = (1.0 - rt) * 5.0
                r_col = lerp_hex(self.accent, PILL_BG, 1.0 - rt)
                draw_round_rect(cv, max(0.5, 1.5 - grow * 0.3), max(0.5, 1.5 - grow * 0.3),
                                min(51.5, 50.5 + grow * 0.3), min(33.5, 32.5 + grow * 0.3),
                                r=16.0, fill="", outline=r_col, width=1.1)

        attach_spring_motion(cv, _draw, on_click=cmd)
        return cv

    def _circle_btn(self, parent, kind: str, cmd, bg: str = PILL_INNER, ring: str = "") -> tk.Canvas:
        import math as _m
        size = 34 if kind in ("history", "settings", "mic", "send") else 36
        cv = tk.Canvas(parent, width=size, height=size, bg=PILL_BG, highlightthickness=0, cursor="hand2")
        cx = cy = size / 2.0

        def _draw(ht: float, pt: float, rt: float) -> None:
            cv.delete("all")
            ins = 2.0 + pt * 1.3
            c_fill = lerp_hex(bg, SET_ACTIVE, ht * 0.9)
            c_fill = lerp_hex(c_fill, "#334155", pt * 0.5)
            base_ring = ring or bg
            c_ring = lerp_hex(base_ring, self.accent, max(ht * 0.85, rt * 0.9))
            cv.create_oval(ins, ins, size - ins, size - ins, fill=c_fill, outline=c_ring, width=1.2 + ht * 0.8)
            if rt > 0.05:
                rw = (size * 0.44) * (1.0 + (1.0 - rt) * 0.14)
                rc = lerp_hex(self.accent, PILL_BG, 1.0 - rt)
                cv.create_oval(cx - rw, cy - rw, cx + rw, cy + rw, fill="", outline=rc, width=1.2)

            sc = 1.0 + ht * 0.08 - pt * 0.06
            fg_ic = lerp_hex(TEXT, "#f0f9ff", ht * 0.6)
            if kind == "mic":
                cv.create_oval(cx - 3.2 * sc, cy - 8 * sc, cx + 3.2 * sc, cy + 2.5 * sc, outline=fg_ic, width=1.7)
                cv.create_arc(cx - 5.5 * sc, cy - 4.5 * sc, cx + 5.5 * sc, cy + 6 * sc, start=180, extent=180, style="arc", outline=fg_ic, width=1.7)
                cv.create_line(cx, cy + 6 * sc, cx, cy + 9 * sc, fill=fg_ic, width=1.7)
                cv.create_line(cx - 3 * sc, cy + 9 * sc, cx + 3 * sc, cy + 9 * sc, fill=fg_ic, width=1.7)
            elif kind == "history":
                cv.create_arc(cx - 6.5 * sc, cy - 6.5 * sc, cx + 6.5 * sc, cy + 6.5 * sc, start=35 + ht * 22, extent=275, style="arc", outline=fg_ic, width=1.7)
                cv.create_polygon(cx + 3.5 * sc, cy - 7 * sc, cx + 7.5 * sc, cy - 4.5 * sc, cx + 3.5 * sc, cy - 2.5 * sc, fill=fg_ic, outline="")
                cv.create_line(cx, cy - 3.5 * sc, cx, cy + 0.5 * sc, cx + 3 * sc, cy + 2.5 * sc, fill=fg_ic, width=1.6, capstyle="round")
            elif kind == "settings":
                rot = ht * 35.0
                for i in range(6):
                    ang = _m.radians(i * 60 + rot)
                    x1, y1 = cx + 5.2 * sc * _m.cos(ang), cy + 5.2 * sc * _m.sin(ang)
                    x2, y2 = cx + 8.0 * sc * _m.cos(ang), cy + 8.0 * sc * _m.sin(ang)
                    cv.create_line(x1, y1, x2, y2, fill=fg_ic, width=2.2, capstyle="round")
                cv.create_oval(cx - 5.5 * sc, cy - 5.5 * sc, cx + 5.5 * sc, cy + 5.5 * sc, outline=fg_ic, fill=c_fill, width=1.8)
                cv.create_oval(cx - 2.1 * sc, cy - 2.1 * sc, cx + 2.1 * sc, cy + 2.1 * sc, fill=self.accent, outline="")
            else:
                cv.create_polygon(cx - 6 * sc, cy, cx + 7 * sc, cy - 6.5 * sc, cx + 2.5 * sc, cy + 7.5 * sc, cx - 0.5 * sc, cy + 1.5 * sc, fill=fg_ic, outline="")

        attach_spring_motion(cv, _draw, on_click=cmd)
        return cv

    def _esc_pill(self, parent, cmd) -> tk.Canvas:
        cv = tk.Canvas(parent, width=48, height=28, bg=PILL_BG, highlightthickness=0, cursor="hand2")

        def _draw(ht: float, pt: float, rt: float) -> None:
            cv.delete("all")
            ins = 1.0 + pt * 1.1
            fill_c = lerp_hex(PILL_INNER, SET_ACTIVE, ht)
            out_c = lerp_hex(PILL_LINE, self.accent, max(ht * 0.7, rt))
            draw_round_rect(cv, ins, ins, 48 - ins, 28 - ins, r=12.0, fill=fill_c, outline=out_c, width=1.0 + ht * 0.4)
            cv.create_text(24, 14 + pt * 0.4, text="Esc×2", fill=lerp_hex(SUB, "#ffffff", ht), font=("Segoe UI Semibold", 8))

        attach_spring_motion(cv, _draw, on_click=cmd)
        return cv

    def _cancel_cross_btn(self, parent, cmd) -> tk.Canvas:
        """Crisp red-accent circular cancel cross (✕) icon with spring hover & ripple."""
        cv = tk.Canvas(parent, width=28, height=28, bg=PILL_BG, highlightthickness=0, cursor="hand2")

        def _draw(ht: float, pt: float, rt: float) -> None:
            cv.delete("all")
            ins = 2.0 + pt * 1.2
            fill_c = lerp_hex("#3b1d26", RED, max(ht, pt))
            out_c = lerp_hex("#ef4444", "#fca5a5", max(ht * 0.5, rt * 0.8))
            cv.create_oval(ins, ins, 28 - ins, 28 - ins, fill=fill_c, outline=out_c, width=1.2 + ht * 0.5)
            fg_x = lerp_hex("#fca5a5", "#ffffff", max(ht, pt))
            s = 4.5 + ht * 0.4 - pt * 0.3
            cv.create_line(14 - s, 14 - s, 14 + s, 14 + s, fill=fg_x, width=2.2, capstyle="round")
            cv.create_line(14 + s, 14 - s, 14 - s, 14 + s, fill=fg_x, width=2.2, capstyle="round")

        attach_spring_motion(cv, _draw, on_click=cmd)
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
        apply_smooth_window(self.cap_win, PILL_LINE)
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
        self.cap_close_btn = tk.Button(
            self.cap_card, text="✕", command=self._dismiss_caption,
            bg=CAPTION_BG, fg=SUB, activebackground=SET_CARD, activeforeground=TEXT,
            relief="flat", font=("Segoe UI", 9), width=2, cursor="hand2", bd=0,
        )
        self.cap_close_btn.pack(side="right", padx=(6, 0), anchor="n", pady=1)
        self.cap_mute_btn.pack(side="right", padx=(10, 0), anchor="n", pady=2)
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
            command=self._open_win_mic_settings,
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
        was_vis = bool(self.cap_win.winfo_viewable())
        if not was_vis:
            self._animate_caption_entrance(w, h)
        else:
            self._position_caption(w, h)
        force_hwnd_topmost(self.cap_win)

    def _animate_caption_entrance(self, w: int, h: int) -> None:
        if self._cap_anim_timer:
            try:
                self.root.after_cancel(self._cap_anim_timer)
            except Exception:
                pass
            self._cap_anim_timer = None
        tgt_a = max(0.35, min(0.98, float(self._cap_target_alpha)))
        px, py = self.root.winfo_x(), self.root.winfo_y()
        cx = max(4, px + (self.pill_w - w) // 2)
        base_cy = max(4, (py - h - 8) if self.ctrl.position == "bottom" else (py + self.pill_h + 6))
        self.cap_win.geometry(f"{w}x{h}+{cx}+{base_cy + 10}")
        try:
            self.cap_win.attributes("-alpha", tgt_a * 0.35)
        except Exception:
            pass
        if not self.cap_win.winfo_viewable():
            self.cap_win.deiconify()

        def _step(k: int) -> None:
            self._cap_anim_timer = None
            if self.ctrl._closing or not self.cap_win.winfo_viewable():
                return
            t = ease_out_cubic(k / 6.0)
            dy = int(round(10 * (1.0 - t)))
            self.cap_win.geometry(f"{w}x{h}+{cx}+{max(4, base_cy + dy)}")
            try:
                self.cap_win.attributes("-alpha", tgt_a * (0.35 + 0.65 * t))
            except Exception:
                pass
            if k < 6:
                self._cap_anim_timer = self.root.after(14, lambda: _step(k + 1))

        self._cap_anim_timer = self.root.after(14, lambda: _step(1))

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
    def _ensure_scan_overlay(self) -> ScreenScannerOverlay:
        if self._scan_overlay is None:
            self._scan_overlay = ScreenScannerOverlay(self.root, accent=self.accent)
        return self._scan_overlay

    def _stop_scan_overlay(self, keep_target: bool = False) -> None:
        ov = self._scan_overlay
        if ov is None:
            return
        if keep_target and getattr(ov, "_target_pos", None) is not None and not ov._active:
            return
        ov.stop()

    def _render_state(self, state: str, caption: str = "", sub: str = "", dot_color: str = "") -> None:
        if self._done_timer:
            self.root.after_cancel(self._done_timer)
            self._done_timer = None

        self.state = state
        tw, th = ISLAND_SIZES.get(state, ISLAND_SIZES["idle"])
        self._morph_pill(tw, th)
        frame = self._ensure_state_frame(state)
        for f in self.state_frames.values():
            f.pack_forget()
        frame.pack(fill="both", expand=True)

        # Status dot color
        dot_map = {
            "idle": GREEN,
            "listening": GREEN,
            "live": self.accent,
            "understanding": "#a78bfa",
            "working": self.accent,
            "completed": GREEN,
            "error": RED,
            "music": GREEN,
        }
        self.status_dot_cv.itemconfigure(self.status_dot_id, fill=dot_map.get(state, GREEN))
        self._draw_pill_bg()

        if state == "idle":
            self._stop_scan_overlay(keep_target=False)
            if caption != "__keep__" and not self._gate_active:
                self.cap_win.withdraw()
        elif state == "live":
            self._stop_highlight()
            self._caption_text = ""
            self._last_user_speech = ""
            self._full_reply_text = ""
            if hasattr(self, "live_sub"):
                self.live_sub.configure(text=(caption or f"Live · {self.ctrl.live_model}")[:28])
            if hasattr(self, "live_mute_btn"):
                muted = self.ctrl.mic_muted
                self.live_mute_btn.configure(
                    text="🔇" if muted else "🎙",
                    bg="#3b1d26" if muted else PILL_INNER,
                    fg="#fca5a5" if muted else TEXT,
                )
            if not self._gate_active:
                self.cap_win.withdraw()
        elif state == "listening":
            self._stop_highlight()
            self._last_partial_norm = ""
            if caption == "__keep__":
                pass
            else:
                # Clear stale captions when starting a fresh listening turn; show nothing until speech arrives.
                self._caption_text = ""
                self._last_user_speech = ""
                self._full_reply_text = ""
                if caption and caption.strip():
                    self._show_caption(caption.strip(), dot_color=GREEN)
                elif not self._gate_active:
                    self.cap_win.withdraw()
        elif state == "understanding":
            sub_txt = (caption if caption and caption != "__keep__" else "") or "Analyzing your request..."
            if hasattr(self, "think_sub"):
                self.think_sub.configure(text=sub_txt[:48])
            if caption and caption != "__keep__":
                self._show_caption(caption, dot_color="#a78bfa", tag="partial", speaker="Anu" if self._last_user_speech else "")
        elif state == "working":
            sub_txt = (sub or caption or "Working...") if caption != "__keep__" else (sub or "Working...")
            self.work_sub.configure(text=sub_txt[:54])
            if caption and caption != "__keep__":
                self._show_caption(caption, dot_color=self.accent, speaker="Anu" if self._last_user_speech else "")
                self._schedule_raise_overlay()
        elif state == "completed":
            self._stop_scan_overlay(keep_target=True)
            full = (sub or "").strip()
            self._full_reply_text = full
            self.done_sub.configure(text=(full[:46] + ("..." if len(full) > 46 else "")) or "Done")
            if full:
                self._show_caption(full, dot_color=GREEN, highlight_mode=False, speaker="Anu")
                self._schedule_raise_overlay()
            hold_ms = min(45000, max(10000, 6000 + len(full) * 60))
            self._done_timer = self.root.after(hold_ms, self._maybe_return_idle)
        elif state == "error":
            self._stop_scan_overlay(keep_target=False)
            self.err_sub.configure(text=(sub or "Please try again.")[:52])
            if caption:
                self._show_caption(caption[:64], dot_color=RED)
            else:
                self.cap_win.withdraw()
        elif state == "music":
            if hasattr(self, "music_eq"):
                self.music_eq.step(playing=self.ctrl.music_playing)
            cap_msg = (caption or "").strip()
            if cap_msg and cap_msg != "__keep__":
                self._full_reply_text = cap_msg
                self._show_caption(cap_msg, dot_color=GREEN, highlight_mode=False, speaker="Anu")
                self._schedule_raise_overlay()
            elif self._full_reply_text:
                self._show_caption(self._full_reply_text, dot_color=GREEN, highlight_mode=False, speaker="Anu")
                self._schedule_raise_overlay()
            else:
                self._show_music_wave()

        if self._anim_timer is None and (
            state in ("listening", "live", "understanding", "working")
            or (state == "music" and self.ctrl.music_playing)
        ):
            self._animate()

    def _maybe_return_idle(self) -> None:
        if self.state != "completed":
            return
        self._stop_highlight()
        self._render_state("idle")

    def _on_live_click(self) -> None:
        self.ctrl.toggle_live_voice()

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
            delay = 30  # ~33 FPS synchronized with mic frames
        elif self.state == "live":
            if hasattr(self, "live_orb"):
                self.live_orb.step()
            self.live_wave.step(mode="mic")
            delay = 30
        elif self.state == "understanding":
            self.think_orb.step()
            delay = 28
        elif self.state == "working":
            self.spinner.step()
            delay = 30
        elif self.state == "music" and self.ctrl.music_playing:
            if hasattr(self, "music_eq"):
                self.music_eq.step(playing=True)
            self.music_wave.step(mode="music")
            delay = 38
        else:
            return
        self._anim_timer = self.root.after(delay, self._animate)

    # ------------------------------------------------------------------ Hotkeys & Drag
    def _cancel_task(self) -> None:
        """Immediately cancel current listening/brain/tool task or close settings/history/caption."""
        self._stop_scan_overlay(keep_target=False)
        if self._dashboard and self._dashboard.is_visible():
            self._dashboard.hide()
        if self._settings_win and self._settings_win.winfo_exists():
            self._settings_win.destroy()
            self._settings_win = None
        if self._history_win and self._history_win.winfo_exists():
            self._history_win.destroy()
            self._history_win = None
        self._dismiss_caption()
        self.ctrl.end_voice_conversation()

    def _on_escape(self, now: float | None = None) -> bool:
        """Require Esc x2 (double-tap within 0.75s) to cancel the current task safely."""
        t = time.monotonic() if now is None else float(now)
        if t - self._last_esc_cancel_ts < 0.25:
            return False
        if self._esc_first_ts > 0.0 and 0.05 <= (t - self._esc_first_ts) <= 0.75:
            self._esc_first_ts = 0.0
            self._last_esc_cancel_ts = t
            self._cancel_task()
            return True
        self._esc_first_ts = t
        if self.state == "working" and hasattr(self, "work_sub"):
            try:
                self.work_sub.configure(text="Press Esc again to cancel")
            except Exception:
                pass
        return False

    def _on_enter_end_convo(self, event=None) -> None:
        if event is not None and getattr(event, "widget", None) is self.entry and self.state == "idle":
            return
        try:
            if self.root.focus_get() is self.entry and self.state == "idle":
                return
        except Exception:
            pass
        if not (
            self.ctrl.listening_once
            or self.ctrl.hands_free
            or self.ctrl.live_active
            or self.state in ("listening", "live", "understanding", "working")
        ):
            return
        now = time.monotonic()
        if now - self._last_enter_ts < 0.20:
            return
        self._last_enter_ts = now
        self._cancel_task()

    def _bind_hotkeys(self) -> None:
        self.root.bind_all("<Escape>", lambda _e: self._on_escape())
        self.root.bind_all("<Return>", self._on_enter_end_convo)
        self.root.bind_all("<KP_Enter>", self._on_enter_end_convo)
        self.root.bind_all("<Control-comma>", lambda _e: self.toggle_settings())
        self.root.bind_all("<Control-h>", lambda _e: self.toggle_history())
        self.root.bind_all("<Control-H>", lambda _e: self.toggle_history())
        self.root.bind_all("<Control-Alt-h>", lambda _e: self.toggle_dashboard())
        self.root.bind_all("<Control-Alt-H>", lambda _e: self.toggle_dashboard())
        self.root.bind("<Control-m>", lambda _e: self.ctrl.listen_once())
        self.root.bind("<Control-M>", lambda _e: self.ctrl.open_music_mode())
        self.root.bind_all("<Control-Shift-L>", lambda _e: self.ctrl.toggle_live_voice())
        self.root.bind_all("<Control-Shift-l>", lambda _e: self.ctrl.toggle_live_voice())
        self.root.after(120, self._start_win32_hotkey_hook)

    def _start_global_esc_hook(self) -> None:
        self._start_win32_hotkey_hook()

    def _start_win32_hotkey_hook(self) -> None:
        """Zero-dependency native Windows global hotkey listener (works without pynput or window focus)."""
        if not sys.platform.startswith("win"):
            self._esc_listener = None
            return
        import threading as _th

        user32 = ctypes.windll.user32
        my_pid = os.getpid()
        VK_CONTROL, VK_SHIFT, VK_MENU, VK_SPACE, VK_M, VK_L, VK_H, VK_ESCAPE, VK_RETURN = 0x11, 0x10, 0x12, 0x20, 0x4D, 0x4C, 0x48, 0x1B, 0x0D

        def _down(vk: int) -> bool:
            return bool(user32.GetAsyncKeyState(vk) & 0x8000)

        def _is_anu_focused() -> bool:
            try:
                fg = user32.GetForegroundWindow()
                if not fg:
                    return False
                pid = ctypes.c_ulong()
                user32.GetWindowThreadProcessId(fg, ctypes.byref(pid))
                return pid.value == my_pid
            except Exception:
                return False

        def _poll() -> None:
            prev_hf = False
            prev_live = False
            prev_dash = False
            prev_mute = False
            prev_esc = False
            prev_enter = False
            last_hf_ts = 0.0
            last_live_ts = 0.0
            last_dash_ts = 0.0
            last_mute_ts = 0.0
            while not self.ctrl._closing:
                ctrl = _down(VK_CONTROL)
                shift = _down(VK_SHIFT)
                alt = _down(VK_MENU)
                space = _down(VK_SPACE)
                m = _down(VK_M)
                l_key = _down(VK_L)
                h_key = _down(VK_H)
                esc = _down(VK_ESCAPE)
                enter = _down(VK_RETURN)
                now = time.monotonic()

                live_combo = ctrl and shift and l_key
                if live_combo and not prev_live and (now - last_live_ts >= 0.40):
                    last_live_ts = now
                    self.ctrl.events.put(("toggle_live_voice",))
                prev_live = live_combo

                dash_combo = ctrl and alt and h_key
                if dash_combo and not prev_dash and not _is_anu_focused() and (now - last_dash_ts >= 0.40):
                    last_dash_ts = now
                    self.ctrl.events.put(("toggle_dashboard",))
                prev_dash = dash_combo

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

                if enter and not prev_enter and not _is_anu_focused():
                    if (
                        self.ctrl.listening_once
                        or self.ctrl.hands_free
                        or self.ctrl.live_active
                        or self.state in ("listening", "live", "understanding", "working")
                    ):
                        self.ctrl.events.put(("global_enter",))
                prev_enter = enter

                if esc and not prev_esc and not _is_anu_focused():
                    settings_open = bool(self._settings_win and self._settings_win.winfo_exists())
                    hist_open = bool(self._history_win and self._history_win.winfo_exists())
                    dash_open = bool(self._dashboard and self._dashboard.is_visible())
                    cap_open = bool(self.cap_win.winfo_viewable())
                    if (
                        self.ctrl.listening_once
                        or self.ctrl.hands_free
                        or self.ctrl.live_active
                        or self.ctrl.busy
                        or settings_open
                        or hist_open
                        or dash_open
                        or self._gate_active
                        or cap_open
                        or self.state != "idle"
                    ):
                        self.ctrl.events.put(("global_escape",))
                prev_esc = esc

                time.sleep(0.025)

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
        op = max(0.20, min(1.0, float(self.ctrl.opacity)))

        self.root.attributes("-topmost", self.ctrl.always_on_top)
        self.cap_win.attributes("-topmost", self.ctrl.always_on_top)

        if self.ctrl.ui_style == "liquid_glass":
            norm = (op - 0.20) / 0.80
            glass_alpha = max(0x04, min(0xC8, int(round(0x04 + norm * (0xB8 - 0x04)))))
            cap_glass_alpha = max(0x18, min(0xE4, int(round(0x18 + norm * (0xDC - 0x18)))))
            pill_alpha = max(0.28, min(1.0, 0.20 + op * 0.80))
            cap_alpha = max(0.32, min(0.98, 0.22 + op * 0.76))
        else:
            glass_alpha = max(0x28, min(0xE8, int(round(op * st["backdrop_alpha"]))))
            cap_glass_alpha = min(0xEC, glass_alpha + 0x14)
            pill_alpha = max(0.25, min(1.0, op))
            cap_alpha = max(0.28, min(0.98, op * st["cap_alpha"]))

        self._cap_target_alpha = cap_alpha
        apply_frosted_backdrop(self.root, st["backdrop_tint"], alpha=glass_alpha)
        apply_frosted_backdrop(self.cap_win, st["cap_bg"], alpha=cap_glass_alpha)
        try:
            self.root.attributes("-alpha", pill_alpha)
            self.cap_win.attributes("-alpha", cap_alpha)
            for w in (self.cap_win, self.cap_card, self.cap_dot_cv, self.cap_text, self.cap_close_btn, self.cap_mute_btn):
                w.configure(bg=st["cap_bg"])
            self.cap_close_btn.configure(fg=st["sub"])
            self.cap_text.tag_config("read", foreground=st["fg"], font=("Segoe UI", 10))
            self.cap_text.tag_config("unread", foreground=st["sub"], font=("Segoe UI", 10))
        except Exception:
            pass
        if self._settings_win and self._settings_win.winfo_exists():
            apply_frosted_backdrop(self._settings_win, SET_BG, alpha=min(0xE4, max(0x70, glass_alpha + 0x40)))
            try:
                self._settings_win.attributes("-alpha", max(0.55, min(1.0, 0.45 + op * 0.55)))
            except Exception:
                pass
        self._draw_pill_bg()
        if self._scan_overlay is not None:
            self._scan_overlay.set_accent(self.accent)
        if hasattr(self, "live_orb"):
            self.live_orb._c1 = self.accent
        if hasattr(self, "think_orb"):
            self.think_orb._c1 = self.accent
        if hasattr(self, "spinner"):
            self.spinner._arc = self.accent
        if hasattr(self, "mic_wave"):
            self.mic_wave._accent = self.accent
            self.mic_wave._color = st["wave"]
        if hasattr(self, "live_wave"):
            self.live_wave._accent = self.accent
            self.live_wave._color = st["wave"]
        if hasattr(self, "music_wave"):
            self.music_wave._accent = self.accent
            self.music_wave._color = st["wave"]
        self.entry.configure(insertbackground=self.accent)
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        x = max(8, (sw - self.pill_w) // 2)
        y = (sh - self.pill_h - 60) if self.ctrl.position == "bottom" else 10
        self.root.geometry(f"{self.pill_w}x{self.pill_h}+{x}+{y}")
        apply_smooth_window(self.cap_win, st.get("rim_outer", "") or PILL_LINE)
        apply_rounded_region(self.root, width=self.pill_w, height=self.pill_h)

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
        self._last_user_speech = text
        self._last_partial_norm = " ".join(text.lower().split())
        self._full_reply_text = ""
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

    def toggle_history(self) -> None:
        if self._history_win and self._history_win.winfo_exists():
            self._history_win.destroy()
            self._history_win = None
            return
        self._open_history()

    def _open_history(self) -> None:
        win = tk.Toplevel(self.root)
        self._history_win = win
        win.title("Anu — History")
        win.overrideredirect(True)
        win.attributes("-topmost", self.ctrl.always_on_top)
        win.configure(bg=CHROMA)
        try:
            win.wm_attributes("-transparentcolor", CHROMA)
        except Exception:
            pass
        op = max(0.20, min(1.0, float(self.ctrl.opacity)))
        try:
            win.attributes("-alpha", max(0.65, min(1.0, 0.45 + op * 0.55)))
        except Exception:
            pass

        hw, hh = 560, 500
        px, py = self.root.winfo_x(), self.root.winfo_y()
        scr_w, scr_h = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        hh = min(hh, max(380, scr_h - 90))
        hx = max(12, min(px + (self.pill_w - hw) // 2, scr_w - hw - 12))
        hy = max(12, py + self.pill_h + 12)
        if hy + hh > scr_h - 32:
            hy = max(12, py - hh - 12)
        win.geometry(f"{hw}x{hh}+{hx}+{hy}")
        apply_smooth_window(win, self.glow)
        apply_frosted_backdrop(win, SET_BG, alpha=0xCC)

        container = tk.Frame(win, bg=SET_BG, highlightbackground=PILL_LINE, highlightthickness=1)
        container.pack(fill="both", expand=True)

        # Header
        hdr = tk.Frame(container, bg=SET_BG, height=44)
        hdr.pack(fill="x", padx=14, pady=(8, 4))
        lcv = tk.Canvas(hdr, width=22, height=22, bg=SET_BG, highlightthickness=0)
        draw_anu_logo(lcv, 11, 11, s=8, fg=TEXT)
        lcv.pack(side="left", padx=(0, 8))
        t_lbl = tk.Label(hdr, text="Committed History", fg=TEXT, bg=SET_BG, font=("Segoe UI Semibold", 11))
        t_lbl.pack(side="left")
        self._hist_count_badge = tk.Label(hdr, text="0 items", fg=self.accent, bg=SET_CARD, font=("Segoe UI Semibold", 8), padx=8, pady=2)
        self._hist_count_badge.pack(side="left", padx=(10, 0))
        tk.Button(
            hdr, text="✕", command=self.toggle_history, bg=SET_BG, fg=SUB,
            activebackground=SET_CARD, activeforeground=TEXT, relief="flat",
            font=("Segoe UI", 10), width=3, cursor="hand2", bd=0,
        ).pack(side="right")

        drag_off = [0, 0]
        for hw_w in (hdr, lcv, t_lbl):
            hw_w.bind("<ButtonPress-1>", lambda e: drag_off.__setitem__(0, e.x_root - win.winfo_x()) or drag_off.__setitem__(1, e.y_root - win.winfo_y()))
            hw_w.bind("<B1-Motion>", lambda e: win.geometry(f"+{e.x_root - drag_off[0]}+{e.y_root - drag_off[1]}"))

        # Stepper controls: one-by-one navigation
        nav = tk.Frame(container, bg=SET_CARD, padx=10, pady=7, highlightbackground=PILL_LINE, highlightthickness=1)
        nav.pack(fill="x", padx=14, pady=(2, 8))
        self._hist_entries: list[dict] = []
        self._hist_idx = -1

        def _render_entry() -> None:
            n = len(self._hist_entries)
            self._hist_count_badge.configure(text=f"{n} committed")
            if n == 0:
                self._hist_pos_lbl.configure(text="No committed history yet")
                self._hist_status_lbl.configure(text="EMPTY", fg=MUTED)
                self._hist_meta_lbl.configure(text="")
                self._hist_user_lbl.configure(text="Run any voice or text task to see committed messages and executed actions here.")
                self._hist_actions_lbl.configure(text="—")
                self._hist_reply_txt.configure(state="normal")
                self._hist_reply_txt.delete("1.0", "end")
                self._hist_reply_txt.configure(state="disabled")
                return
            self._hist_idx = max(0, min(n - 1, self._hist_idx))
            ent = self._hist_entries[self._hist_idx]
            self._hist_pos_lbl.configure(text=f"Message {self._hist_idx + 1} of {n}")
            st = (ent.get("status") or "completed").upper()
            st_col = RED if st == "ERROR" else (GREEN if st == "COMPLETED" else self.accent)
            self._hist_status_lbl.configure(text=f"● {st}", fg=st_col)
            prov = ent.get("provider") or "assistant"
            self._hist_meta_lbl.configure(text=f"{ent.get('time_str', '')}  ·  {prov}")
            self._hist_user_lbl.configure(text=ent.get("user_msg") or "(none)")
            acts = ent.get("actions") or []
            self._hist_actions_lbl.configure(
                text="\n".join(f"✓  {a}" for a in acts) if acts else "• Direct response (no desktop tool called)",
                fg="#7dd3fc" if acts else MUTED,
            )
            self._hist_reply_txt.configure(state="normal")
            self._hist_reply_txt.delete("1.0", "end")
            self._hist_reply_txt.insert("1.0", ent.get("reply_msg") or "(action executed cleanly)")
            self._hist_reply_txt.configure(state="disabled")
            self._hist_list.selection_clear(0, "end")
            self._hist_list.selection_set(self._hist_idx)
            self._hist_list.see(self._hist_idx)

        def _reload(jump_latest: bool = True) -> None:
            self._hist_entries = self.ctrl.get_history_entries(limit=100)
            self._hist_list.delete(0, "end")
            for idx, e in enumerate(self._hist_entries, 1):
                tm = str(e.get("time_str") or "")[11:16]
                u_s = " ".join((e.get("user_msg") or "").split())[:44]
                n_act = len(e.get("actions") or [])
                tag = f"  [{n_act} action{'s' if n_act != 1 else ''}]" if n_act else ""
                self._hist_list.insert("end", f"#{idx} [{tm}] {u_s}{tag}")
            if jump_latest or self._hist_idx < 0:
                self._hist_idx = max(0, len(self._hist_entries) - 1)
            _render_entry()

        def _prev(_e=None) -> None:
            if self._hist_entries and self._hist_idx > 0:
                self._hist_idx -= 1
                _render_entry()

        def _next(_e=None) -> None:
            if self._hist_entries and self._hist_idx < len(self._hist_entries) - 1:
                self._hist_idx += 1
                _render_entry()

        self._hist_prev_btn = RoundedButton(
            nav, text="◀ Prev", command=_prev,
            bg=SET_ACTIVE, hover_bg=self.accent, active_bg="#1d4ed8", fg=TEXT,
            border=PILL_LINE, parent_bg=SET_CARD, radius=9, padx=8, pady=2, width=72, height=26,
        )
        self._hist_prev_btn.pack(side="left")
        self._hist_pos_lbl = tk.Label(nav, text="0 / 0", fg=TEXT, bg=SET_CARD, font=("Segoe UI Semibold", 9))
        self._hist_pos_lbl.pack(side="left", fill="x", expand=True)
        RoundedButton(
            nav, text="Refresh", command=lambda: _reload(True),
            bg=PILL_INNER, hover_bg=SET_ACTIVE, active_bg="#334155", fg=SUB,
            border=PILL_LINE, parent_bg=SET_CARD, radius=9, padx=8, pady=2, width=64, height=26,
        ).pack(side="right", padx=(6, 0))
        RoundedButton(
            nav, text="Latest ⟫", command=lambda: (_reload(True)),
            bg=PILL_INNER, hover_bg=self.accent, active_bg="#1d4ed8", fg=self.accent,
            border=PILL_LINE, parent_bg=SET_CARD, radius=9, padx=8, pady=2, width=68, height=26,
        ).pack(side="right", padx=(6, 0))
        self._hist_next_btn = RoundedButton(
            nav, text="Next ▶", command=_next,
            bg=SET_ACTIVE, hover_bg=self.accent, active_bg="#1d4ed8", fg=TEXT,
            border=PILL_LINE, parent_bg=SET_CARD, radius=9, padx=8, pady=2, width=72, height=26,
        )
        self._hist_next_btn.pack(side="right")

        # Detail card for currently selected committed message
        detail = tk.Frame(container, bg=SET_CARD, padx=12, pady=10, highlightbackground=PILL_LINE, highlightthickness=1)
        detail.pack(fill="both", expand=True, padx=14, pady=(0, 8))

        d_top = tk.Frame(detail, bg=SET_CARD)
        d_top.pack(fill="x", pady=(0, 6))
        self._hist_status_lbl = tk.Label(d_top, text="● COMPLETED", fg=GREEN, bg=SET_CARD, font=("Segoe UI Semibold", 8))
        self._hist_status_lbl.pack(side="left")
        self._hist_meta_lbl = tk.Label(d_top, text="", fg=MUTED, bg=SET_CARD, font=("Segoe UI", 8))
        self._hist_meta_lbl.pack(side="right")

        tk.Label(detail, text="YOU ASKED", fg=self.accent, bg=SET_CARD, font=("Segoe UI Semibold", 7), anchor="w").pack(fill="x")
        self._hist_user_lbl = tk.Label(
            detail, text="", fg=TEXT, bg=PILL_INNER, font=("Segoe UI Semibold", 9),
            wraplength=490, justify="left", anchor="w", padx=8, pady=6,
        )
        self._hist_user_lbl.pack(fill="x", pady=(2, 8))

        tk.Label(detail, text="WHAT WAS DONE", fg="#38bdf8", bg=SET_CARD, font=("Segoe UI Semibold", 7), anchor="w").pack(fill="x")
        self._hist_actions_lbl = tk.Label(
            detail, text="", fg="#7dd3fc", bg=PILL_INNER, font=("Segoe UI", 8),
            wraplength=490, justify="left", anchor="w", padx=8, pady=6,
        )
        self._hist_actions_lbl.pack(fill="x", pady=(2, 8))

        tk.Label(detail, text="COMMITTED REPLY", fg=GREEN, bg=SET_CARD, font=("Segoe UI Semibold", 7), anchor="w").pack(fill="x")
        self._hist_reply_txt = tk.Text(
            detail, bg=PILL_INNER, fg=TEXT, relief="flat", font=("Segoe UI", 9),
            wrap="word", height=4, padx=8, pady=6, highlightthickness=0, bd=0, state="disabled",
        )
        self._hist_reply_txt.pack(fill="both", expand=True, pady=(2, 4))

        # Compact scrollable timeline index
        self._hist_list = tk.Listbox(
            container, height=4, bg=SET_SIDE, fg=SUB, selectbackground=self.accent,
            selectforeground="#ffffff", relief="flat", font=("Segoe UI", 8),
            highlightthickness=1, highlightbackground=PILL_LINE, bd=0, activestyle="none",
        )
        self._hist_list.pack(fill="x", padx=14, pady=(0, 6))

        def _on_pick(_e=None) -> None:
            sel = self._hist_list.curselection()
            if sel:
                self._hist_idx = int(sel[0])
                _render_entry()

        self._hist_list.bind("<<ListboxSelect>>", _on_pick)
        win.bind("<Left>", _prev)
        win.bind("<Right>", _next)

        def _rerun() -> None:
            if not self._hist_entries:
                return
            msg = (self._hist_entries[self._hist_idx].get("user_msg") or "").strip()
            if msg and not msg.startswith(("[", "(")):
                self.toggle_history()
                self.ctrl.submit_prompt(msg)

        foot = tk.Frame(container, bg=SET_BG, padx=14, pady=6)
        foot.pack(fill="x")
        RoundedButton(
            foot, text="Re-run Command", command=_rerun,
            bg=self.accent, hover_bg="#2563eb", active_bg="#1e40af", fg="#ffffff",
            border=self.accent, parent_bg=SET_BG, radius=10, padx=12, pady=2, width=116, height=26,
        ).pack(side="left")
        RoundedButton(
            foot, text="Close", command=self.toggle_history,
            bg=SET_CARD, hover_bg=SET_ACTIVE, active_bg="#334155", fg=SUB,
            border=PILL_LINE, parent_bg=SET_BG, radius=10, padx=12, pady=2, width=70, height=26,
        ).pack(side="right")

        self._hist_prev_step = _prev
        self._hist_next_step = _next
        _reload(jump_latest=True)

    def _ensure_dashboard(self):
        if self._dashboard is None:
            from .dashboard import CyberDashboardHUD
            self._dashboard = CyberDashboardHUD(
                self.root,
                self.ctrl,
                on_open_settings=self._open_settings_tab,
                on_open_history=self.toggle_history,
                on_talk=self.ctrl.toggle_live_voice,
            )
        return self._dashboard

    def toggle_dashboard(self) -> None:
        hud = self._ensure_dashboard()
        hud.toggle()
        if not hud.is_visible() and self.ctrl.always_on_top and not self._user_minimized:
            self._schedule_raise_overlay()

    def _open_settings_tab(self, tab_key: str = "brain") -> None:
        self._settings_tab = tab_key
        if self._settings_win and self._settings_win.winfo_exists():
            self._settings_win.destroy()
            self._settings_win = None
        self._open_settings()

    def toggle_settings(self) -> None:
        if self._settings_win and self._settings_win.winfo_exists():
            self._settings_win.destroy()
            self._settings_win = None
            return
        self._open_settings()

    def _open_settings(self) -> None:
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
        op = max(0.20, min(1.0, float(self.ctrl.opacity)))
        try:
            win.attributes("-alpha", max(0.60, min(1.0, 0.45 + op * 0.55)))
        except Exception:
            pass

        sw, sh = 696, 548
        px, py = self.root.winfo_x(), self.root.winfo_y()
        scr_w, scr_h = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        sh = min(sh, max(440, scr_h - 84))
        sx = max(12, min(px + (self.pill_w - sw) // 2, scr_w - sw - 12))
        sy = max(12, py + self.pill_h + 12)
        if sy + sh > scr_h - 32:
            sy = max(12, py - sh - 12)
        win.geometry(f"{sw}x{sh}+{sx}+{sy}")
        apply_smooth_window(win, self.glow)
        apply_frosted_backdrop(win, SET_BG, alpha=0xCC)

        container = tk.Frame(win, bg=SET_BG, highlightbackground=PILL_LINE, highlightthickness=1)
        container.pack(fill="both", expand=True)

        # Two-pane layout: Left Navigation Rail + Right Main Area
        rail = tk.Frame(container, bg=SET_SIDE, width=162)
        rail.pack(side="left", fill="y")
        rail.pack_propagate(False)

        right_col = tk.Frame(container, bg=SET_BG)
        right_col.pack(side="left", fill="both", expand=True)

        # Rail Header (draggable)
        rhdr = tk.Frame(rail, bg=SET_SIDE, padx=12, pady=12)
        rhdr.pack(fill="x")
        lcv = tk.Canvas(rhdr, width=26, height=26, bg=SET_SIDE, highlightthickness=0)
        draw_anu_logo(lcv, 13, 13, s=9.5, fg=TEXT)
        lcv.pack(side="left", padx=(0, 8))
        title_lbl = tk.Label(rhdr, text="Anu Settings", fg=TEXT, bg=SET_SIDE, font=("Segoe UI Semibold", 10))
        title_lbl.pack(side="left")

        # Right Top Bar (draggable + close button)
        hdr = tk.Frame(right_col, bg=SET_BG, height=40)
        hdr.pack(fill="x", padx=14, pady=(8, 2))
        self._set_section_title = tk.Label(hdr, text="Brain & API", fg=TEXT, bg=SET_BG, font=("Segoe UI Semibold", 11))
        self._set_section_title.pack(side="left")
        tk.Label(hdr, text="● Online", fg=GREEN, bg=SET_BG, font=("Segoe UI Semibold", 8)).pack(side="left", padx=10)
        tk.Button(
            hdr, text="✕", command=self.toggle_settings, bg=SET_BG, fg=SUB,
            activebackground=SET_CARD, activeforeground=TEXT, relief="flat",
            font=("Segoe UI", 10), width=3, cursor="hand2", bd=0,
        ).pack(side="right")

        drag_off = [0, 0]

        def _s_drag_start(e):
            drag_off[0] = e.x_root - win.winfo_x()
            drag_off[1] = e.y_root - win.winfo_y()

        def _s_drag_move(e):
            win.geometry(f"+{e.x_root - drag_off[0]}+{e.y_root - drag_off[1]}")

        for hw in (rhdr, lcv, title_lbl, hdr, self._set_section_title):
            hw.bind("<ButtonPress-1>", _s_drag_start)
            hw.bind("<B1-Motion>", _s_drag_move)

        # Scrollable Right Content Host
        body_wrap = tk.Frame(right_col, bg=SET_BG)
        body_wrap.pack(fill="both", expand=True, padx=12, pady=(2, 2))
        scroll_cv = tk.Canvas(body_wrap, bg=SET_BG, highlightthickness=0, bd=0)
        scroll_cv.pack(side="left", fill="both", expand=True)
        panel_host = tk.Frame(scroll_cv, bg=SET_BG)
        panel_host.bind("<Configure>", lambda _e: scroll_cv.configure(scrollregion=scroll_cv.bbox("all")))
        win_id = scroll_cv.create_window((0, 0), window=panel_host, anchor="nw")
        scroll_cv.bind("<Configure>", lambda e: scroll_cv.itemconfigure(win_id, width=e.width))
        win.bind("<MouseWheel>", lambda e: scroll_cv.yview_scroll(int(-1 * (e.delta / 120)), "units"))

        tabs: dict[str, tk.Frame] = {
            k: tk.Frame(panel_host, bg=SET_BG)
            for k in ("brain", "live", "integrations", "glass", "shortcuts")
        }
        tab_titles = {
            "brain": "Brain & API",
            "live": "Gemini Live Voice",
            "integrations": "Integrations Hub",
            "glass": "Glass & Appearance",
            "shortcuts": "Shortcuts & Diagnostics",
        }
        self._nav_btns: dict[str, tk.Button] = {}

        def _switch_tab(tab_key: str) -> None:
            self._settings_tab = tab_key
            for tk_name, frm in tabs.items():
                frm.pack_forget()
            tabs[tab_key].pack(fill="both", expand=True)
            self._set_section_title.configure(text=tab_titles.get(tab_key, "Settings"))
            for k, btn in self._nav_btns.items():
                active = k == tab_key
                btn.configure(bg=SET_ACTIVE if active else SET_SIDE, fg="#ffffff" if active else SUB)
            scroll_cv.yview_moveto(0.0)

        nav_items = [
            ("brain", "⚡  Brain & API"),
            ("live", "🎙  Gemini Live"),
            ("integrations", "🔗  Integrations"),
            ("glass", "✨  Glass & UI"),
            ("shortcuts", "⌨  Shortcuts"),
        ]
        for k, label in nav_items:
            b = tk.Button(
                rail, text=label, command=lambda key=k: _switch_tab(key),
                bg=SET_SIDE, fg=SUB, activebackground=SET_ACTIVE, activeforeground=TEXT,
                relief="flat", font=("Segoe UI Semibold", 9), anchor="w", padx=14, pady=9, cursor="hand2", bd=0,
            )
            b.pack(fill="x", padx=8, pady=2)
            self._nav_btns[k] = b

        # Rail Bottom Actions: History + Exit Anu
        rail_foot = tk.Frame(rail, bg=SET_SIDE, padx=10, pady=10)
        rail_foot.pack(side="bottom", fill="x")
        RoundedButton(
            rail_foot, text="📜 History", command=self.toggle_history,
            bg=SET_CARD, hover_bg=SET_ACTIVE, active_bg="#334155", fg=self.accent,
            border=PILL_LINE, parent_bg=SET_SIDE, radius=10, padx=10, pady=2, width=138, height=28,
        ).pack(pady=(0, 6))
        RoundedButton(
            rail_foot, text="Exit Anu", command=self.close,
            bg="#3b1d26", hover_bg=RED, active_bg="#dc2626", fg="#fca5a5",
            border=RED, parent_bg=SET_SIDE, radius=10, padx=10, pady=2, width=138, height=28,
        ).pack()

        # ================= TAB 1: BRAIN & API =================
        t_brain = tabs["brain"]
        api_card = tk.Frame(t_brain, bg=SET_CARD, padx=14, pady=12, highlightbackground=PILL_LINE, highlightthickness=1)
        api_card.pack(fill="x", pady=(2, 10))

        api_hdr = tk.Frame(api_card, bg=SET_CARD)
        api_hdr.pack(fill="x", pady=(0, 8))
        tk.Label(api_hdr, text="Active Intelligence Provider", fg=TEXT, bg=SET_CARD, font=("Segoe UI Semibold", 9)).pack(side="left")
        self._q_key_badge = tk.Label(api_hdr, text="", fg=GREEN, bg=SET_CARD, font=("Segoe UI Semibold", 8))
        self._q_key_badge.pack(side="right")

        r1 = tk.Frame(api_card, bg=SET_CARD)
        r1.pack(fill="x", pady=(0, 6))
        tk.Label(r1, text="Provider", fg=SUB, bg=SET_CARD, font=("Segoe UI", 8), width=10, anchor="w").pack(side="left")
        prov_ids = list(FREE_PROVIDERS.keys())
        self._q_prov_var = tk.StringVar(value=self.ctrl.active_provider)
        pcb = ttk.Combobox(r1, textvariable=self._q_prov_var, values=prov_ids, state="readonly", width=13)
        pcb.pack(side="left", padx=(0, 10))

        tk.Label(r1, text="Language", fg=SUB, bg=SET_CARD, font=("Segoe UI", 8)).pack(side="left", padx=(0, 6))
        lang_labels = [l for l, _ in LANGUAGE_CHOICES]
        cur_lang = next((l for l, c in LANGUAGE_CHOICES if c == self.ctrl.language), lang_labels[0])
        self._lang_var = tk.StringVar(value=cur_lang)
        lcb = ttk.Combobox(r1, textvariable=self._lang_var, values=lang_labels, state="readonly", width=18)
        lcb.pack(side="left", fill="x", expand=True)
        lcb.bind("<<ComboboxSelected>>", lambda _e: self.ctrl.set_pref(
            "language", next(c for l, c in LANGUAGE_CHOICES if l == self._lang_var.get())))

        r2 = tk.Frame(api_card, bg=SET_CARD)
        r2.pack(fill="x", pady=(0, 6))
        tk.Label(r2, text="Model", fg=SUB, bg=SET_CARD, font=("Segoe UI", 8), width=10, anchor="w").pack(side="left")
        cur_meta = FREE_PROVIDERS.get(self.ctrl.active_provider, FREE_PROVIDERS["gemini"])
        cur_model = (
            (self.ctrl.settings.get_model(self.ctrl.active_provider) if self.ctrl.settings else "")
            or cur_meta["default_model"]
        )
        self._q_model_var = tk.StringVar(value=cur_model)
        self._q_model_cb = ttk.Combobox(r2, textvariable=self._q_model_var, values=cur_meta["fast_models"])
        self._q_model_cb.pack(side="left", fill="x", expand=True)

        r3 = tk.Frame(api_card, bg=SET_CARD)
        r3.pack(fill="x", pady=(0, 6))
        tk.Label(r3, text="API Key", fg=SUB, bg=SET_CARD, font=("Segoe UI", 8), width=10, anchor="w").pack(side="left")
        self._q_key_var = tk.StringVar(value="")
        tk.Entry(
            r3, textvariable=self._q_key_var, show="•", bg=PILL_BG, fg=TEXT,
            insertbackground=self.accent, relief="flat", font=("Segoe UI", 8),
            highlightbackground=PILL_LINE, highlightthickness=1,
        ).pack(side="left", fill="x", expand=True, ipady=4, padx=(0, 8))
        RoundedButton(
            r3, text="Save & Use", command=self._on_quick_save_api,
            bg=self.accent, hover_bg="#2563eb", active_bg="#1e40af", fg="#ffffff",
            border=self.accent, parent_bg=SET_CARD, radius=10, padx=10, pady=2, width=88, height=26,
        ).pack(side="right")

        self._q_url_row = tk.Frame(api_card, bg=SET_CARD)
        self._q_url_var = tk.StringVar(value=(self.ctrl.settings.custom_base_url if self.ctrl.settings else ""))
        tk.Label(self._q_url_row, text="Base URL", fg=SUB, bg=SET_CARD, font=("Segoe UI", 8), width=10, anchor="w").pack(side="left")
        tk.Entry(
            self._q_url_row, textvariable=self._q_url_var, bg=PILL_BG, fg=TEXT,
            insertbackground=self.accent, relief="flat", font=("Segoe UI", 8),
            highlightbackground=PILL_LINE, highlightthickness=1,
        ).pack(side="left", fill="x", expand=True, ipady=3)

        def _sync_provider_fields(_e=None):
            pid = self._q_prov_var.get().strip() or "gemini"
            meta = FREE_PROVIDERS.get(pid, FREE_PROVIDERS["gemini"])
            self._q_model_cb.configure(values=meta["fast_models"])
            mdl = (self.ctrl.settings.get_model(pid) if self.ctrl.settings else "") or meta["default_model"]
            self._q_model_var.set(mdl)
            self._q_key_var.set("")
            has_k = bool(self.ctrl.settings and self.ctrl.settings.get_api_key(pid))
            self._q_key_badge.configure(
                text="● Key Saved" if (has_k or pid == "ollama") else "○ Enter Key",
                fg=GREEN if (has_k or pid == "ollama") else MUTED,
            )
            if pid == "custom":
                self._q_url_row.pack(fill="x", pady=(2, 6))
            else:
                self._q_url_row.pack_forget()

        pcb.bind("<<ComboboxSelected>>", _sync_provider_fields)
        _sync_provider_fields()

        togs = tk.Frame(api_card, bg=SET_CARD)
        togs.pack(fill="x", pady=(4, 0))
        tk.Label(togs, text="See Screen", fg=SUB, bg=SET_CARD, font=("Segoe UI", 8)).pack(side="left")
        ToggleSwitch(
            togs, value=self.ctrl.see_screen_enabled,
            on_change=lambda v: self.ctrl.set_pref("see_screen", v),
            bg=SET_CARD, on_color=self.accent, off_color="#475569",
        ).pack(side="left", padx=(6, 18))
        tk.Label(togs, text="Auto-Fallback", fg=SUB, bg=SET_CARD, font=("Segoe UI", 8)).pack(side="left")
        ToggleSwitch(
            togs, value=self.ctrl.auto_fallback,
            on_change=lambda v: self.ctrl.set_pref("auto_fallback", v),
            bg=SET_CARD, on_color=self.accent, off_color="#475569",
        ).pack(side="left", padx=(6, 0))

        # ================= TAB 2: GEMINI LIVE VOICE =================
        t_live = tabs["live"]
        live_card = tk.Frame(t_live, bg=SET_CARD, padx=14, pady=12, highlightbackground=PILL_LINE, highlightthickness=1)
        live_card.pack(fill="x", pady=(2, 10))
        lhdr = tk.Frame(live_card, bg=SET_CARD)
        lhdr.pack(fill="x", pady=(0, 8))
        tk.Label(lhdr, text="Gemini Live (Real-Time Voice-to-Voice)", fg=TEXT, bg=SET_CARD, font=("Segoe UI Semibold", 9)).pack(side="left")
        RoundedButton(
            lhdr, text="Stop Live" if self.ctrl.live_active else "Start Live",
            command=self.ctrl.toggle_live_voice,
            bg=RED if self.ctrl.live_active else self.accent,
            hover_bg="#dc2626" if self.ctrl.live_active else "#2563eb",
            active_bg="#991b1b" if self.ctrl.live_active else "#1e40af",
            fg="#ffffff", border=RED if self.ctrl.live_active else self.accent,
            parent_bg=SET_CARD, radius=10, padx=10, pady=2, width=86, height=26,
        ).pack(side="right")

        lr1 = tk.Frame(live_card, bg=SET_CARD)
        lr1.pack(fill="x", pady=(0, 6))
        tk.Label(lr1, text="Live Model", fg=SUB, bg=SET_CARD, font=("Segoe UI", 8), width=10, anchor="w").pack(side="left")
        self._live_model_var = tk.StringVar(value=self.ctrl.live_model)
        lmcb = ttk.Combobox(lr1, textvariable=self._live_model_var, values=GEMINI_LIVE_MODELS, width=30)
        lmcb.pack(side="left", fill="x", expand=True)
        lmcb.bind("<<ComboboxSelected>>", lambda _e: self.ctrl.set_pref("live_model", self._live_model_var.get()))

        lr2 = tk.Frame(live_card, bg=SET_CARD)
        lr2.pack(fill="x", pady=(0, 6))
        tk.Label(lr2, text="Voice", fg=SUB, bg=SET_CARD, font=("Segoe UI", 8), width=10, anchor="w").pack(side="left")
        cur_v_lbl = next((lbl for lbl, vid in GEMINI_LIVE_VOICES if vid == self.ctrl.live_voice), GEMINI_LIVE_VOICES[0][0])
        self._live_voice_var = tk.StringVar(value=cur_v_lbl)
        lvcb = ttk.Combobox(lr2, textvariable=self._live_voice_var, values=[l for l, _ in GEMINI_LIVE_VOICES], state="readonly", width=30)
        lvcb.pack(side="left", fill="x", expand=True)
        lvcb.bind("<<ComboboxSelected>>", lambda _e: self.ctrl.set_pref(
            "live_voice", next(vid for l, vid in GEMINI_LIVE_VOICES if l == self._live_voice_var.get())))

        lr3 = tk.Frame(live_card, bg=SET_CARD)
        lr3.pack(fill="x", pady=(2, 4))
        tk.Label(lr3, text="Mic → Live", fg=SUB, bg=SET_CARD, font=("Segoe UI", 8)).pack(side="left")
        ToggleSwitch(
            lr3, value=self.ctrl.live_mode_default,
            on_change=lambda v: self.ctrl.set_pref("live_mode", v),
            bg=SET_CARD, on_color=self.accent, off_color="#475569",
        ).pack(side="left", padx=(6, 16))
        tk.Label(lr3, text="Volume", fg=SUB, bg=SET_CARD, font=("Segoe UI", 8)).pack(side="left")
        self._live_vol_scale = tk.Scale(
            lr3, from_=0, to=100, resolution=5, orient="horizontal", showvalue=False,
            bg=SET_CARD, fg=TEXT, troughcolor=PILL_BG, activebackground=self.accent,
            highlightthickness=0, bd=0,
            command=lambda val: self.ctrl.set_pref("live_volume", float(val)),
        )
        self._live_vol_scale.set(self.ctrl.live_volume)
        self._live_vol_scale.pack(side="left", fill="x", expand=True, padx=(6, 0))

        tk.Label(
            t_live,
            text="Tip: During Gemini Live you can speak naturally, interrupt mid-sentence, inspect the screen, and manage Gmail, Calendar, Drive & To Do.",
            fg=MUTED, bg=SET_BG, font=("Segoe UI", 8), wraplength=480, justify="left", anchor="w",
        ).pack(fill="x", padx=2)

        # ================= TAB 3: INTEGRATIONS HUB =================
        t_int = tabs["integrations"]
        mgr = self.ctrl.get_integrations_manager()
        g_cid, g_csec = mgr.get_google_client()
        m_cid = mgr.get_ms_client_id()

        oauth_card = tk.Frame(t_int, bg=SET_CARD, padx=12, pady=10, highlightbackground=PILL_LINE, highlightthickness=1)
        oauth_card.pack(fill="x", pady=(2, 8))
        ohdr = tk.Frame(oauth_card, bg=SET_CARD)
        ohdr.pack(fill="x", pady=(0, 6))
        tk.Label(ohdr, text="OAuth Setup (Google & Microsoft)", fg=TEXT, bg=SET_CARD, font=("Segoe UI Semibold", 9)).pack(side="left")
        RoundedButton(
            ohdr, text="Connect All Google", command=lambda: self.ctrl.connect_integration_async("google_all"),
            bg=self.accent, hover_bg="#2563eb", active_bg="#1e40af", fg="#ffffff",
            border=self.accent, parent_bg=SET_CARD, radius=9, padx=10, pady=2, width=124, height=24,
        ).pack(side="right")

        or1 = tk.Frame(oauth_card, bg=SET_CARD)
        or1.pack(fill="x", pady=(0, 4))
        tk.Label(or1, text="Google Client ID", fg=SUB, bg=SET_CARD, font=("Segoe UI", 8), width=14, anchor="w").pack(side="left")
        self._int_g_cid = tk.StringVar(value=g_cid)
        tk.Entry(or1, textvariable=self._int_g_cid, bg=PILL_BG, fg=TEXT, insertbackground=self.accent, relief="flat", font=("Segoe UI", 8), highlightbackground=PILL_LINE, highlightthickness=1).pack(side="left", fill="x", expand=True, ipady=2)

        or2 = tk.Frame(oauth_card, bg=SET_CARD)
        or2.pack(fill="x", pady=(0, 4))
        tk.Label(or2, text="Google Secret", fg=SUB, bg=SET_CARD, font=("Segoe UI", 8), width=14, anchor="w").pack(side="left")
        self._int_g_sec = tk.StringVar(value=g_csec)
        tk.Entry(or2, textvariable=self._int_g_sec, show="•", bg=PILL_BG, fg=TEXT, insertbackground=self.accent, relief="flat", font=("Segoe UI", 8), highlightbackground=PILL_LINE, highlightthickness=1).pack(side="left", fill="x", expand=True, ipady=2)

        or3 = tk.Frame(oauth_card, bg=SET_CARD)
        or3.pack(fill="x")
        tk.Label(or3, text="MS App Client ID", fg=SUB, bg=SET_CARD, font=("Segoe UI", 8), width=14, anchor="w").pack(side="left")
        self._int_ms_cid = tk.StringVar(value=m_cid)
        tk.Entry(or3, textvariable=self._int_ms_cid, bg=PILL_BG, fg=TEXT, insertbackground=self.accent, relief="flat", font=("Segoe UI", 8), highlightbackground=PILL_LINE, highlightthickness=1).pack(side="left", fill="x", expand=True, ipady=2, padx=(0, 6))

        def _save_int_cfg():
            mgr.save_google_client(self._int_g_cid.get(), self._int_g_sec.get())
            mgr.save_ms_client_id(self._int_ms_cid.get())
            if hasattr(self, "_api_status_lbl"):
                self._api_status_lbl.configure(text="Saved OAuth client configuration.", fg=GREEN)

        RoundedButton(
            or3, text="Save IDs", command=_save_int_cfg,
            bg=SET_ACTIVE, hover_bg=self.accent, active_bg="#1d4ed8", fg=TEXT,
            border=PILL_LINE, parent_bg=SET_CARD, radius=8, padx=8, pady=2, width=68, height=22,
        ).pack(side="right")

        self._int_status_lbls: dict[str, tk.Label] = {}
        for sid in ("gmail", "gcalendar", "gdrive", "ms_todo"):
            card = tk.Frame(t_int, bg=SET_CARD, padx=12, pady=8, highlightbackground=PILL_LINE, highlightthickness=1)
            card.pack(fill="x", pady=(0, 6))
            row = tk.Frame(card, bg=SET_CARD)
            row.pack(fill="x")
            info = mgr.status_summary()[sid]
            tk.Label(row, text=info["label"], fg=TEXT, bg=SET_CARD, font=("Segoe UI Semibold", 9), anchor="w").pack(side="left")
            st_lbl = tk.Label(
                row,
                text=f"● {info['mode']}",
                fg=GREEN if info["connected"] else (self.accent if sid == "ms_todo" else MUTED),
                bg=SET_CARD,
                font=("Segoe UI Semibold", 8),
            )
            st_lbl.pack(side="left", padx=(10, 0))
            self._int_status_lbls[sid] = st_lbl

            RoundedButton(
                row, text="Disconnect" if info["connected"] else "Connect",
                command=(lambda s=sid, c=info["connected"]: self.ctrl.disconnect_integration(s) if c else self.ctrl.connect_integration_async(s)),
                bg=PILL_INNER, hover_bg=self.accent, active_bg="#1e40af", fg=TEXT,
                border=PILL_LINE, parent_bg=SET_CARD, radius=8, padx=8, pady=2, width=82, height=24,
            ).pack(side="right", padx=(6, 0))
            RoundedButton(
                row, text="Open Window",
                command=lambda s=sid: self.ctrl.open_integration_window(s, new_window=True),
                bg=SET_ACTIVE, hover_bg=self.accent, active_bg="#1e40af", fg=TEXT,
                border=PILL_LINE, parent_bg=SET_CARD, radius=8, padx=8, pady=2, width=92, height=24,
            ).pack(side="right")
            tk.Label(card, text=info["desc"], fg=MUTED, bg=SET_CARD, font=("Segoe UI", 8), anchor="w").pack(fill="x", pady=(2, 0))

        # ================= TAB 4: GLASS & APPEARANCE =================
        t_glass = tabs["glass"]
        app_card = tk.Frame(t_glass, bg=SET_CARD, padx=14, pady=12, highlightbackground=PILL_LINE, highlightthickness=1)
        app_card.pack(fill="x", pady=(2, 10))
        tk.Label(app_card, text="Theme & Transparency", fg=TEXT, bg=SET_CARD, font=("Segoe UI Semibold", 9)).pack(anchor="w", pady=(0, 8))

        srow = tk.Frame(app_card, bg=SET_CARD)
        srow.pack(fill="x", pady=(0, 8))
        self._style_btns: dict[str, tk.Button] = {}
        for skey, smeta in UI_STYLES.items():
            b = tk.Button(
                srow, text=smeta["label"], command=lambda k=skey: self.ctrl.set_pref("ui_style", k),
                bg=self.accent if self.ctrl.ui_style == skey else SET_ACTIVE,
                fg="#ffffff" if self.ctrl.ui_style == skey else SUB,
                relief="flat", font=("Segoe UI Semibold", 8), padx=12, pady=5, cursor="hand2", bd=0,
            )
            b.pack(side="left", padx=(0, 8))
            self._style_btns[skey] = b

        op_row = tk.Frame(app_card, bg=SET_CARD)
        op_row.pack(fill="x", pady=(0, 8))
        tk.Label(op_row, text="Transparency", fg=SUB, bg=SET_CARD, font=("Segoe UI", 8), width=11, anchor="w").pack(side="left")
        self._op_pct_lbl = tk.Label(op_row, text=f"{int(round(op * 100))}%", fg=TEXT, bg=SET_CARD, font=("Segoe UI Semibold", 8), width=5, anchor="e")
        self._op_pct_lbl.pack(side="right")

        def _on_opacity_change(val: str) -> None:
            v = float(val)
            if hasattr(self, "_op_pct_lbl"):
                self._op_pct_lbl.configure(text=f"{int(round(v * 100))}%")
            self.ctrl.set_pref("opacity", v)

        self._op_scale = tk.Scale(
            op_row, from_=0.20, to=1.0, resolution=0.02, orient="horizontal", showvalue=False,
            bg=SET_CARD, fg=TEXT, troughcolor=PILL_BG, activebackground=self.accent,
            highlightthickness=0, bd=0, command=_on_opacity_change,
        )
        self._op_scale.set(op)
        self._op_scale.pack(side="left", fill="x", expand=True, padx=(2, 6))

        trow = tk.Frame(app_card, bg=SET_CARD)
        trow.pack(fill="x", pady=(0, 8))
        tk.Label(trow, text="Accent", fg=SUB, bg=SET_CARD, font=("Segoe UI", 8)).pack(side="left", padx=(0, 8))
        for key, label in [("blue", "Blue"), ("purple", "Purple"), ("pink", "Pink")]:
            tk.Button(
                trow, text=label, command=lambda k=key: self.ctrl.set_pref("accent_theme", k),
                bg=PILL_BG, fg=THEMES[key]["accent"], relief="flat", font=("Segoe UI Semibold", 8),
                padx=10, pady=4, cursor="hand2", bd=0,
            ).pack(side="left", padx=(0, 6))
        for pos, label in [("top", "Top"), ("bottom", "Bottom")]:
            tk.Button(
                trow, text=label, command=lambda v=pos: self.ctrl.set_pref("position", v),
                bg=PILL_BG, fg=TEXT, relief="flat", font=("Segoe UI", 8),
                padx=10, pady=4, cursor="hand2", bd=0,
            ).pack(side="right", padx=(4, 0))

        at_row = tk.Frame(app_card, bg=SET_CARD)
        at_row.pack(fill="x")
        tk.Label(at_row, text="Always On Top", fg=SUB, bg=SET_CARD, font=("Segoe UI", 8)).pack(side="left")
        ToggleSwitch(
            at_row, value=self.ctrl.always_on_top,
            on_change=lambda v: self.ctrl.set_pref("always_on_top", v),
            bg=SET_CARD, on_color=self.accent, off_color="#475569",
        ).pack(side="left", padx=(6, 18))
        tk.Label(at_row, text="Windows Startup", fg=SUB, bg=SET_CARD, font=("Segoe UI", 8)).pack(side="left")
        ToggleSwitch(
            at_row, value=self.ctrl.autostart,
            on_change=lambda v: self.ctrl.set_pref("autostart", v),
            bg=SET_CARD, on_color=self.accent, off_color="#475569",
        ).pack(side="left", padx=(6, 0))

        # ================= TAB 5: SHORTCUTS =================
        t_sc = tabs["shortcuts"]
        sc_card = tk.Frame(t_sc, bg=SET_CARD, padx=14, pady=12, highlightbackground=PILL_LINE, highlightthickness=1)
        sc_card.pack(fill="x", pady=(2, 8))
        tk.Label(sc_card, text="Keyboard Shortcuts", fg=TEXT, bg=SET_CARD, font=("Segoe UI Semibold", 9)).pack(anchor="w", pady=(0, 8))
        shortcuts = [
            ("Ctrl + Alt + H", "Detailed Cyber HUD dashboard"),
            ("Ctrl + Shift + L", "Gemini Live voice-to-voice"),
            ("Ctrl + M", "Single voice listen"),
            ("Ctrl + Space", "Fast hands-free voice"),
            ("Ctrl + Space + M", "Mute / unmute mic"),
            ("Ctrl + H", "Open committed history viewer"),
            ("Esc × 2  /  ✕", "Cancel task / close panels"),
            ("Ctrl + ,", "Open / close Settings"),
        ]
        for k, d in shortcuts:
            row_s = tk.Frame(sc_card, bg=SET_CARD)
            row_s.pack(fill="x", pady=3)
            tk.Label(row_s, text=k, fg=self.accent, bg=PILL_BG, font=("Segoe UI Semibold", 8), padx=8, pady=3, width=18, anchor="w").pack(side="left")
            tk.Label(row_s, text=f"  {d}", fg=SUB, bg=SET_CARD, font=("Segoe UI", 8), anchor="w").pack(side="left")

        # Footer across right pane
        foot = tk.Frame(right_col, bg=SET_BG, padx=14, pady=8)
        foot.pack(fill="x", side="bottom")
        lbl_text = f"Active: {cur_meta['label']} · {cur_model}"
        self._api_status_lbl = tk.Label(foot, text=lbl_text, fg=self.accent, bg=SET_BG, font=("Segoe UI Semibold", 8), anchor="w")
        self._api_status_lbl.pack(side="left", fill="x", expand=True)

        self._settings_switch_tab = _switch_tab
        _switch_tab(self._settings_tab if self._settings_tab in tabs else "brain")

    def _on_quick_save_api(self) -> None:
        pid = (self._q_prov_var.get() if hasattr(self, "_q_prov_var") else self.ctrl.active_provider).strip()
        model = (self._q_model_var.get() if hasattr(self, "_q_model_var") else "").strip()
        key = (self._q_key_var.get() if hasattr(self, "_q_key_var") else "").strip()
        burl = (self._q_url_var.get() if hasattr(self, "_q_url_var") else "").strip() if pid == "custom" else ""
        if hasattr(self, "_api_status_lbl"):
            self._api_status_lbl.configure(text=f"Applying {pid}...", fg=SUB)

        def _bg():
            if key or burl or model:
                self.ctrl.save_provider_key(pid, key, base_url=burl, model=model)
            ok, msg = self.ctrl.switch_provider(pid, model=model or None)
            self.ctrl.events.put(("api_status", ok, msg))

        import threading as _th
        _th.Thread(target=_bg, daemon=True, name="anu-api-switch").start()

    # ------------------------------------------------------------------ Event Queue
    def _drain_events(self) -> None:
        if self.ctrl._closing:
            return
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
            elif kind == "integrations_updated":
                if self._dashboard is not None:
                    self._dashboard.refresh_integrations()
                if self._settings_win and self._settings_win.winfo_exists() and hasattr(self, "_int_status_lbls"):
                    summary = self.ctrl.get_integration_status()
                    for sid, lbl in self._int_status_lbls.items():
                        info = summary.get(sid, {})
                        lbl.configure(
                            text=f"● {info.get('mode', '')}",
                            fg=GREEN if info.get("connected") else (self.accent if sid == "ms_todo" else MUTED),
                        )
            elif kind == "integration_auth_status":
                _, ok, msg = ev
                if self._settings_win and self._settings_win.winfo_exists() and hasattr(self, "_api_status_lbl"):
                    self._api_status_lbl.configure(text=msg, fg=GREEN if ok else RED)
            elif kind == "api_status":
                _, ok, msg = ev
                if self._settings_win and self._settings_win.winfo_exists():
                    if hasattr(self, "_q_key_var"):
                        self._q_key_var.set("")
                    if hasattr(self, "_q_key_badge") and hasattr(self, "_q_prov_var"):
                        pid = self._q_prov_var.get().strip()
                        has_k = bool(self.ctrl.settings and self.ctrl.settings.get_api_key(pid))
                        self._q_key_badge.configure(
                            text="● Key Saved" if (has_k or pid == "ollama") else "○ Enter Key",
                            fg=GREEN if (has_k or pid == "ollama") else MUTED,
                        )
                    if hasattr(self, "_api_status_lbl"):
                        self._api_status_lbl.configure(text=msg, fg=GREEN if ok else RED)
                if ok:
                    self._render_state("completed", sub=msg)
            elif kind == "prefs":
                self._apply_appearance()
                if self._settings_win and self._settings_win.winfo_exists():
                    if hasattr(self, "_lang_var"):
                        cur_l = next((l for l, c in LANGUAGE_CHOICES if c == self.ctrl.language), LANGUAGE_CHOICES[0][0])
                        self._lang_var.set(cur_l)
                    if hasattr(self, "_live_model_var"):
                        self._live_model_var.set(self.ctrl.live_model)
                    if hasattr(self, "_live_voice_var"):
                        cur_v = next((l for l, vid in GEMINI_LIVE_VOICES if vid == self.ctrl.live_voice), GEMINI_LIVE_VOICES[0][0])
                        self._live_voice_var.set(cur_v)
                    if hasattr(self, "_style_btns"):
                        for skey, btn in self._style_btns.items():
                            active = skey == self.ctrl.ui_style
                            btn.configure(bg=self.accent if active else SET_ACTIVE, fg="#ffffff" if active else SUB)
            elif kind == "ready":
                self._apply_appearance()
                self._render_state("idle")
            elif kind == "init_error":
                self._render_state("error", caption=ev[1][:64], sub=ev[1])
            elif kind == "state":
                if ev[1] in ("listening", "live", "understanding", "working"):
                    self._user_minimized = False
                    if self.root.state() in ("withdrawn", "iconic"):
                        self.root.deiconify()
                self._render_state(ev[1], caption=ev[2] if len(ev) > 2 else "")
                if self._dashboard and self._dashboard.is_visible():
                    self._dashboard.update_voice_status(ev[1], ev[2] if len(ev) > 2 else "")
            elif kind == "live_status":
                status_txt = ev[1] if len(ev) > 1 else ""
                cap_txt = ev[2] if len(ev) > 2 else ""
                if self.state != "live" and self.ctrl.live_active:
                    self._render_state("live", caption=status_txt)
                elif hasattr(self, "live_sub") and status_txt:
                    self.live_sub.configure(text=status_txt[:28])
                if cap_txt:
                    self._show_caption(cap_txt, dot_color=self.accent, speaker="Anu")
                if self._dashboard and self._dashboard.is_visible():
                    self._dashboard.update_voice_status("live", status_txt)
                    if cap_txt:
                        self._dashboard.update_live_caption("Anu Live", cap_txt, status_txt)
            elif kind == "toggle_live_voice":
                self.ctrl.toggle_live_voice()
            elif kind == "toggle_dashboard":
                self.toggle_dashboard()
            elif kind == "scan_screen":
                act = ev[1] if len(ev) > 1 else "start"
                lbl = ev[2] if len(ev) > 2 else "ANU VISION · SCANNING"
                if act == "start":
                    self._ensure_scan_overlay().start_scan(lbl)
                    self._raise_overlay()
                elif act == "stop_soft":
                    self._stop_scan_overlay(keep_target=True)
                else:
                    self._stop_scan_overlay(keep_target=False)
            elif kind == "scan_target":
                sx, sy = int(ev[1]), int(ev[2])
                lbl = ev[3] if len(ev) > 3 else "TARGET LOCKED"
                self._ensure_scan_overlay().show_target(sx, sy, label=lbl)
                self._raise_overlay()
            elif kind == "working":
                self._render_state("working", caption=ev[2], sub=ev[1])
                if self._dashboard and self._dashboard.is_visible():
                    self._dashboard.update_live_caption(ev[1] or "Working", ev[2], "Working...")
            elif kind == "completed":
                latest_live_cap = None
                self._render_state("completed", sub=ev[1])
                if self._dashboard and self._dashboard.is_visible():
                    self._dashboard.update_live_caption("Answer", ev[1], "Ready")
            elif kind == "error":
                latest_live_cap = None
                self._render_state("error", caption=ev[1], sub=ev[1])
                if self._dashboard and self._dashboard.is_visible():
                    self._dashboard.update_live_caption("Error", ev[1], "Ready")
            elif kind == "music":
                title, sub, playing = ev[1], ev[2], ev[3]
                done_cap = ev[4] if len(ev) > 4 else ""
                self._ensure_state_frame("music")
                self.music_title.configure(text=title)
                self.music_sub.configure(text=sub)
                self.play_btn.configure(text="⏸" if playing else "▶")
                self._render_state("music", caption=done_cap)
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
                if hasattr(self, "live_mute_btn"):
                    self.live_mute_btn.configure(
                        text="🔇" if muted else "🎙",
                        bg="#3b1d26" if muted else PILL_INNER,
                        fg="#fca5a5" if muted else TEXT,
                    )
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
                if txt == "Listening..." and self._full_reply_text and self.state in ("completed", "music"):
                    continue
                norm = " ".join(txt.lower().split())
                if txt and norm != self._last_partial_norm:
                    self._last_partial_norm = norm
                    self._last_user_speech = txt
                    self._show_caption(txt, dot_color=GREEN, tag="partial", speaker="You")
                if txt and self._dashboard and self._dashboard.is_visible():
                    self._dashboard.update_voice_status("listening", txt[:42])
            elif kind == "stt_final":
                txt = (ev[1] or "").strip()
                if txt:
                    self._last_user_speech = txt.split("  ·  ")[0].strip()
                    self._last_partial_norm = " ".join(self._last_user_speech.lower().split())
                    self._full_reply_text = ""
                    self._show_caption(txt, dot_color=self.accent, tag="read", speaker="You")
                    if self._dashboard and self._dashboard.is_visible():
                        self._dashboard.update_live_caption("You", txt, "Thinking...")
            elif kind == "minimize_ui":
                self._user_minimized = True
                self.cap_win.withdraw()
                self.root.withdraw()
            elif kind == "speak_chunk":
                pass
            elif kind == "mic_test":
                pass
            elif kind == "reminder":
                self._render_state("completed", sub=ev[1])
            elif kind == "gate_ask":
                self._show_gate(ev[1], ev[2])
        if latest_level is not None:
            if hasattr(self, "mic_wave") and self.state == "listening":
                self.mic_wave.set_level(latest_level)
                self.mic_wave.step(mode="mic")
            elif hasattr(self, "live_wave") and self.state == "live":
                if hasattr(self, "live_orb"):
                    self.live_orb.set_level(latest_level)
                    self.live_orb.step()
                self.live_wave.set_level(latest_level)
                self.live_wave.step(mode="mic")
            if self._dashboard and self._dashboard.is_visible():
                self._dashboard.feed_level(latest_level)
        if latest_live_cap is not None and (time.monotonic() - self._last_cap_draw >= 0.06):
            self._last_cap_draw = time.monotonic()
            self._full_reply_text = latest_live_cap
            self._show_caption(latest_live_cap, dot_color=self.accent, highlight_mode=False, speaker="Anu")
            if self._dashboard and self._dashboard.is_visible():
                self._dashboard.update_live_caption("Answer", latest_live_cap)
        poll_ms = 16 if self.state in ("listening", "live") else (24 if self.state in ("understanding", "working") else 60)
        self._drain_timer = self.root.after(poll_ms, self._drain_events)

    def close(self) -> None:
        if self._esc_listener is not None:
            try:
                self._esc_listener.stop()
            except Exception:
                pass
            self._esc_listener = None
        self.ctrl.shutdown()
        for tid in (
            self._done_timer,
            self._anim_timer,
            self._morph_timer,
            self._hl_timer,
            getattr(self, "_drain_timer", None),
            getattr(self, "_keep_top_timer", None),
            getattr(self, "_trim_timer", None),
            getattr(self, "_pill_hover_timer", None),
            getattr(self, "_cap_anim_timer", None),
            *getattr(self, "_raise_timers", []),
        ):
            if tid:
                try:
                    self.root.after_cancel(tid)
                except Exception:
                    pass
        self._done_timer = self._anim_timer = self._morph_timer = self._hl_timer = None
        self._drain_timer = self._keep_top_timer = self._trim_timer = None
        self._pill_hover_timer = self._cap_anim_timer = None
        if self._settings_win and self._settings_win.winfo_exists():
            self._settings_win.destroy()
        if self._history_win and self._history_win.winfo_exists():
            self._history_win.destroy()
        if self._dashboard is not None:
            try:
                self._dashboard.destroy()
            except Exception:
                pass
            self._dashboard = None
        if self._scan_overlay is not None:
            self._scan_overlay.destroy()
            self._scan_overlay = None
        self.cap_win.destroy()
        self.root.destroy()

    def _raise_overlay(self) -> None:
        if self.ctrl._closing or self._user_minimized or not self.ctrl.always_on_top:
            return
        if self._dashboard and self._dashboard.is_visible():
            return
        try:
            force_hwnd_topmost(self.root)
            if self.cap_win.winfo_viewable():
                force_hwnd_topmost(self.cap_win)
        except Exception:
            pass

    def _schedule_raise_overlay(self) -> None:
        if self.ctrl._closing:
            return
        for tid in self._raise_timers:
            try:
                self.root.after_cancel(tid)
            except Exception:
                pass
        self._raise_timers = [
            self.root.after(160, self._raise_overlay),
            self.root.after(500, self._raise_overlay),
        ]

    def _keep_on_top(self) -> None:
        if self.ctrl._closing:
            return
        if self.ctrl.always_on_top and not self._user_minimized:
            try:
                dash_vis = bool(self._dashboard and self._dashboard.is_visible())
                if not dash_vis:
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
                if self._history_win and self._history_win.winfo_exists():
                    force_hwnd_topmost(self._history_win)
            except Exception:
                pass
        self._keep_top_timer = self.root.after(1200, self._keep_on_top)

    def _periodic_trim(self) -> None:
        if self.ctrl._closing:
            return
        try:
            from .startup import trim_working_set
            trim_working_set()
        except Exception:
            pass
        self._trim_timer = self.root.after(60000, self._periodic_trim)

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
