"""Animated Frosted-Glass Setup & Interactive Onboarding Wizard for Anu AI."""
from __future__ import annotations

import math
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import ttk

from .config import ENV_PATH, ROOT, Settings, save_env_value
from .providers import FREE_PROVIDERS
from .startup import is_autostart_enabled, set_autostart
from .ui_widgets import (
    OrbCanvas,
    RoundedButton,
    ToggleSwitch,
    apply_smooth_window,
    draw_anu_logo,
    draw_round_rect,
)

FONT_DISPLAY = "Trebuchet MS"
FONT_BODY = "Segoe UI"
FONT_MONO = "Consolas"


def _dpi_aware() -> None:
    if sys.platform.startswith("win"):
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            try:
                import ctypes
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass

# Frosted blue-white glassmorphism palette inspired by the Anu AI design
BG = "#eaf2ff"
SIDE_BG = "#e2ecfd"
CARD = "#ffffff"
CARD_GLASS = "#f5f9ff"
CARD_SOFT = "#edf4ff"
TEXT = "#0f172a"
SUB = "#475569"
MUTED = "#64748b"
LINE = "#c7daf6"
ACCENT = "#2563eb"
ACCENT_HOVER = "#1d4ed8"
ACCENT_SOFT = "#dbeafe"
GREEN = "#16a34a"
RED = "#dc2626"

DEMO_SCENES = [
    {
        "title": "1. Speak Anytime with Ctrl+Space",
        "subtitle": "Press Ctrl+Space anywhere (or say 'Hey Anu') to activate live voice.",
        "badge": "LIVE TOUR",
        "pill_text": "Listening... \"Open WhatsApp\"",
        "detail": "Auto-ends on silence, Esc, Enter, or the Stop icon.",
        "color": "#2563eb",
    },
    {
        "title": "2. Instant App & Site Launching (<50 ms)",
        "subtitle": "Local commands bypass the LLM and launch apps & sites immediately.",
        "badge": "ZERO DELAY",
        "pill_text": "\"Open VS Code\"  ->  Code.exe",
        "detail": "Works for WhatsApp, Chrome, Brave, Spotify, GitHub, LeetCode & folders.",
        "color": "#0ea5e9",
    },
    {
        "title": "3. Dynamic Live Captions & Quick Controls",
        "subtitle": "Real-time captions grow with context. Right-click Anu anytime for Settings.",
        "badge": "SMART CONTROLS",
        "pill_text": "Ctrl+Space+M = Mute  |  Enter = End",
        "detail": "Routine opening tasks run silently so Anu never talks too much.",
        "color": "#6366f1",
    },
    {
        "title": "4. Real Mouse & PIN-Protected Power",
        "subtitle": "Click UI buttons by name or shut down safely with your 6767 PIN.",
        "badge": "SECURE POWER",
        "pill_text": "\"Shut down my PC 6767\"  ->  Win+X U U",
        "detail": "Unconfirmed shutdown prompts for 6767 in voice or text.",
        "color": "#16a34a",
    },
]


def create_desktop_shortcut(target_exe: Path | None = None) -> tuple[bool, str]:
    """Create a Windows Desktop shortcut (.lnk) for Anu AI."""
    try:
        desktop = Path.home() / "Desktop"
        if not desktop.exists():
            desktop = Path.home() / "OneDrive" / "Desktop"
        if not desktop.exists():
            return False, "Desktop folder not found."
        lnk = desktop / "Anu AI.lnk"
        if target_exe and target_exe.exists():
            target = str(target_exe)
            args = ""
            workdir = str(target_exe.parent)
        else:
            pyw = Path(sys.executable).with_name("pythonw.exe")
            target = str(pyw if pyw.exists() else sys.executable)
            args = f'"{ROOT / "main.py"}" --topbar'
            workdir = str(ROOT)
        ps = (
            "$ws = New-Object -ComObject WScript.Shell; "
            f"$s = $ws.CreateShortcut('{str(lnk).replace(chr(39), chr(39)*2)}'); "
            f"$s.TargetPath = '{target.replace(chr(39), chr(39)*2)}'); "
        )
        ps = (
            "$ws = New-Object -ComObject WScript.Shell; "
            f"$s = $ws.CreateShortcut('{str(lnk).replace(chr(39), chr(39)*2)}'); "
            f"$s.TargetPath = '{target.replace(chr(39), chr(39)*2)}'; "
            f"$s.Arguments = '{args.replace(chr(39), chr(39)*2)}'; "
            f"$s.WorkingDirectory = '{workdir.replace(chr(39), chr(39)*2)}'; "
            "$s.Description = 'Anu AI Personal Assistant'; "
            "$s.Save()"
        )
        r = subprocess.run(
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
            capture_output=True, text=True, timeout=8,
        )
        if r.returncode == 0:
            return True, f"Shortcut created on Desktop ({lnk.name})."
        return False, (r.stderr or "Could not create shortcut.").strip()[:80]
    except Exception as e:
        return False, str(e)[:80]


class AnimatedHeroCanvas(tk.Canvas):
    """Animated floating Anu pill preview with speech bubble & glowing orb."""

    def __init__(self, master, width: int = 580, height: int = 165):
        super().__init__(master, width=width, height=height, bg=CARD, highlightthickness=0)
        self.w = width
        self.h = height
        self.phase = 0.0
        self._running = True
        self._draw()

    def stop(self) -> None:
        self._running = False

    def _draw(self) -> None:
        if not self._running:
            return
        try:
            if not self.winfo_exists():
                return
        except Exception:
            return
        self.delete("all")
        self.phase += 0.11
        pulse = 0.5 + 0.5 * math.sin(self.phase * 1.4)

        # Soft frosted stage
        draw_round_rect(self, 2, 2, self.w - 2, self.h - 2, r=18, fill=CARD_SOFT, outline=LINE, width=1)

        # Floating speech prompt pill
        bw = 196
        bx1, bx2 = self.w // 2 - bw // 2, self.w // 2 + bw // 2
        draw_round_rect(self, bx1, 14, bx2, 42, r=14, fill=CARD, outline=LINE, width=1)
        self.create_text(self.w // 2, 28, text='Just say "Open YouTube"...', fill=TEXT, font=(FONT_DISPLAY, 9, "bold"))

        # Centered floating Anu pill mockup
        px1, py1, px2, py2 = 44, 64, self.w - 44, 128
        draw_round_rect(self, px1, py1, px2, py2, r=31, fill=CARD, outline=ACCENT, width=1.4)

        # Left mic icon circle
        self.create_oval(px1 + 14, py1 + 14, px1 + 50, py2 - 14, fill=CARD_SOFT, outline=LINE, width=1)
        self.create_text(px1 + 32, (py1 + py2) // 2, text="🎙", fill=TEXT, font=("Segoe UI", 11))

        # Center glowing orb
        cx, cy = self.w // 2, (py1 + py2) // 2
        r_outer = 20 + 4 * pulse
        self.create_oval(cx - r_outer, cy - r_outer, cx + r_outer, cy + r_outer, fill=ACCENT_SOFT, outline="")
        self.create_oval(cx - 14, cy - 14, cx + 14, cy + 14, fill=ACCENT, outline="")
        self.create_oval(cx - 6, cy - 8, cx + 2, cy, fill="#93c5fd", outline="")

        # Right search + send buttons
        self.create_oval(px2 - 90, py1 + 14, px2 - 54, py2 - 14, fill=CARD_SOFT, outline=LINE, width=1)
        self.create_text(px2 - 72, (py1 + py2) // 2, text="🔍", fill=TEXT, font=("Segoe UI", 10))
        self.create_oval(px2 - 48, py1 + 14, px2 - 12, py2 - 14, fill=ACCENT, outline="")
        self.create_text(px2 - 30, (py1 + py2) // 2, text="➤", fill="#ffffff", font=("Segoe UI", 10))

        self.after(45, self._draw)


class AnimatedDemoCanvas(tk.Canvas):
    """Smooth animated step-by-step visual walkthrough of how Anu works."""

    def __init__(self, master, width: int = 580, height: int = 235):
        super().__init__(master, width=width, height=height, bg=CARD, highlightthickness=0)
        self.w = width
        self.h = height
        self.scene_idx = 0
        self.phase = 0.0
        self._running = True
        self._draw()

    def set_scene(self, idx: int) -> None:
        self.scene_idx = max(0, min(len(DEMO_SCENES) - 1, idx))
        self.phase = 0.0

    def stop(self) -> None:
        self._running = False

    def _draw(self) -> None:
        if not self._running:
            return
        try:
            if not self.winfo_exists():
                return
        except Exception:
            return
        self.delete("all")
        sc = DEMO_SCENES[self.scene_idx]
        col = sc["color"]
        self.phase += 0.12

        draw_round_rect(self, 2, 2, self.w - 2, self.h - 2, r=18, fill=CARD_SOFT, outline=LINE, width=1)

        # Badge pill
        draw_round_rect(self, self.w // 2 - 58, 14, self.w // 2 + 58, 36, r=11, fill=CARD, outline=LINE, width=1)
        self.create_oval(self.w // 2 - 44, 21, self.w // 2 - 36, 29, fill=col, outline="")
        self.create_text(self.w // 2 + 6, 25, text=sc["badge"], fill=col, font=(FONT_DISPLAY, 8, "bold"))

        self.create_text(self.w // 2, 56, text=sc["title"], fill=TEXT, font=(FONT_DISPLAY, 12, "bold"))
        self.create_text(self.w // 2, 77, text=sc["subtitle"], fill=SUB, font=(FONT_BODY, 9))

        # Animated floating pill
        pulse = 0.5 + 0.5 * math.sin(self.phase * 1.4)
        px1, py1, px2, py2 = 38, 98, self.w - 38, 154
        draw_round_rect(self, px1, py1, px2, py2, r=27, fill=CARD, outline=col, width=1.4)

        r_glow = 14 + 3 * pulse
        self.create_oval(px1 + 28 - r_glow, 126 - r_glow, px1 + 28 + r_glow, 126 + r_glow, fill=ACCENT_SOFT, outline="")
        draw_anu_logo(self, px1 + 28, 126, s=9.5, fg=col)

        if self.scene_idx == 0:
            for i in range(10):
                bx = px1 + 60 + i * 9
                bh = 5 + 11 * abs(math.sin(self.phase * 1.8 + i * 0.55))
                self.create_line(bx, 126 - bh, bx, 126 + bh, fill=col, width=3, capstyle="round")
            self.create_text(px1 + 165, 126, text=sc["pill_text"], fill=TEXT, font=("Segoe UI Semibold", 10), anchor="w")
        elif self.scene_idx == 1:
            prog = (self.phase * 0.35) % 1.0
            bar_w = int(92 * prog)
            draw_round_rect(self, px1 + 56, 119, px1 + 148, 133, r=7, fill=CARD_SOFT, outline="")
            if bar_w > 8:
                draw_round_rect(self, px1 + 56, 119, px1 + 56 + bar_w, 133, r=7, fill=col, outline="")
            self.create_text(px1 + 162, 126, text=sc["pill_text"], fill=TEXT, font=("Segoe UI Semibold", 10), anchor="w")
        elif self.scene_idx == 2:
            self.create_text(px1 + 58, 126, text=sc["pill_text"], fill=TEXT, font=("Segoe UI Semibold", 10), anchor="w")
        else:
            draw_round_rect(self, px1 + 54, 114, px1 + 112, 138, r=10, fill="#dcfce7", outline="")
            self.create_text(px1 + 83, 126, text="PIN 6767", fill=GREEN, font=("Segoe UI Semibold", 8))
            self.create_text(px1 + 124, 126, text=sc["pill_text"], fill=TEXT, font=("Segoe UI Semibold", 10), anchor="w")

        self.create_text(self.w // 2, 178, text=sc["detail"], fill=MUTED, font=("Segoe UI", 9))

        # Numbered scene pills (1 2 3 4)
        for i in range(len(DEMO_SCENES)):
            nx = self.w // 2 - 54 + i * 36
            is_cur = (i == self.scene_idx)
            self.create_oval(nx - 11, 198, nx + 11, 220, fill=col if is_cur else CARD, outline=col if is_cur else LINE, width=1)
            self.create_text(nx, 209, text=str(i + 1), fill="#ffffff" if is_cur else SUB, font=("Segoe UI Semibold", 8))

        self.after(45, self._draw)


class AnuSetupWizard:
    """Professional 4-step frosted glassmorphism onboarding & setup GUI for Anu AI."""

    def __init__(self, on_launch=None, auto_play: bool = True):
        _dpi_aware()
        self.on_launch = on_launch
        self.auto_play = auto_play
        self.settings = Settings()
        self.step = 0
        self._closing = False
        self._demo_timer: str | None = None

        self.root = tk.Tk()
        self.root.title("Anu AI — Setup & Interactive Tour")
        self.root.configure(bg=BG)
        self.root.resizable(False, False)

        w, h = 900, 600
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        self.root.geometry(f"{w}x{h}+{(sw - w) // 2}+{(sh - h) // 2}")
        apply_smooth_window(self.root, LINE)
        self.root.protocol("WM_DELETE_WINDOW", self._close)

        self._build_chrome()
        self._build_steps()
        self._show_step(0)

    def _build_chrome(self) -> None:
        shell = tk.Frame(self.root, bg=BG)
        shell.pack(fill="both", expand=True)

        # ---- Left Frosted Sidebar
        side = tk.Frame(shell, bg=SIDE_BG, width=176, padx=14, pady=18)
        side.pack(side="left", fill="y")
        side.pack_propagate(False)

        logo_cv = tk.Canvas(side, width=54, height=54, bg=SIDE_BG, highlightthickness=0)
        draw_anu_logo(logo_cv, 27, 27, s=19, fg=ACCENT)
        logo_cv.pack(pady=(6, 4))
        tk.Label(side, text="Anu AI", fg=TEXT, bg=SIDE_BG, font=(FONT_DISPLAY, 14, "bold")).pack()
        tk.Label(side, text="Your Personal AI Assistant", fg=MUTED, bg=SIDE_BG, font=(FONT_BODY, 8)).pack(pady=(0, 18))

        self._nav_btns: list[RoundedButton] = []
        nav_items = [
            ("✨  Welcome", 0),
            ("▶  Tour", 1),
            ("⚙  Setup", 2),
            ("✓  Ready!", 3),
        ]
        for label, idx in nav_items:
            b = RoundedButton(
                side, text=label, command=lambda i=idx: self._show_step(i),
                bg=SIDE_BG, hover_bg="#d7e6fc", active_bg="#c7daf6", fg=SUB,
                border="", parent_bg=SIDE_BG, radius=14, padx=12, pady=4, width=146, height=34
            )
            b.pack(pady=4)
            self._nav_btns.append(b)

        tk.Frame(side, bg=LINE, height=1).pack(fill="x", side="bottom", pady=(0, 10))
        tk.Label(side, text="ⓘ  v2.0  •  Windows", fg=MUTED, bg=SIDE_BG, font=("Segoe UI", 8)).pack(side="bottom", pady=(0, 8))

        # ---- Main Content Area
        right = tk.Frame(shell, bg=BG, padx=20, pady=14)
        right.pack(side="left", fill="both", expand=True)

        # Top Numbered Stepper
        top_bar = tk.Frame(right, bg=BG)
        top_bar.pack(fill="x", pady=(0, 10))
        self.stepper_cv = tk.Canvas(top_bar, width=420, height=48, bg=BG, highlightthickness=0)
        self.stepper_cv.pack(side="left")
        self.step_badge = tk.Label(
            top_bar, text="Step 1 of 4", fg=ACCENT, bg=CARD, font=("Segoe UI Semibold", 8),
            padx=12, pady=4, highlightbackground=LINE, highlightthickness=1
        )
        self.step_badge.pack(side="right", pady=8)

        self.stage = tk.Frame(right, bg=BG)
        self.stage.pack(fill="both", expand=True)

        # Bottom Navigation Bar
        foot = tk.Frame(right, bg=BG, pady=8)
        foot.pack(fill="x", side="bottom")

        self.back_btn = RoundedButton(
            foot, text="← Back", command=lambda: self._show_step(self.step - 1),
            bg=CARD, hover_bg=CARD_SOFT, active_bg="#dbeafe", fg=TEXT,
            border=LINE, parent_bg=BG, radius=16, padx=16, pady=4, width=106, height=36
        )
        self.back_btn.pack(side="left")

        self._foot_orb = OrbCanvas(foot, size=28, bg=BG, c1=ACCENT, c2="#60a5fa")
        self._foot_orb.pack(side="left", expand=True)

        self.next_btn = RoundedButton(
            foot, text="Next →", command=self._on_next,
            bg=ACCENT, hover_bg=ACCENT_HOVER, active_bg="#1e40af", fg="#ffffff",
            border=ACCENT, parent_bg=BG, radius=16, padx=18, pady=4, width=148, height=36
        )
        self.next_btn.pack(side="right")

    def _draw_stepper(self) -> None:
        cv = self.stepper_cv
        cv.delete("all")
        labels = ["Welcome", "Tour", "Setup", "Ready!"]
        xs = [42, 148, 254, 360]
        # Connector lines
        for i in range(len(xs) - 1):
            done = i < self.step
            cv.create_line(xs[i] + 14, 16, xs[i + 1] - 14, 16, fill=ACCENT if done else LINE, width=2)
        for i, (x, lbl) in enumerate(zip(xs, labels)):
            done = i < self.step
            cur = i == self.step
            fill = ACCENT if (done or cur) else CARD
            outline = ACCENT if (done or cur) else LINE
            cv.create_oval(x - 13, 3, x + 13, 29, fill=fill, outline=outline, width=1.5)
            txt = "✓" if done else str(i + 1)
            cv.create_text(x, 16, text=txt, fill="#ffffff" if (done or cur) else MUTED, font=("Segoe UI Semibold", 9))
            cv.create_text(x, 40, text=lbl, fill=ACCENT if cur else SUB, font=("Segoe UI Semibold" if cur else "Segoe UI", 8))

    def _build_steps(self) -> None:
        self.pages: list[tk.Frame] = []

        # ---- Step 0: Welcome (Frosted Glass Hero + 3 Feature Cards)
        p0 = tk.Frame(self.stage, bg=CARD, padx=18, pady=14, highlightbackground=LINE, highlightthickness=1)
        self.pages.append(p0)

        hrow = tk.Frame(p0, bg=CARD)
        hrow.pack(fill="x", pady=(0, 8))
        badge = tk.Canvas(hrow, width=32, height=32, bg=CARD, highlightthickness=0)
        badge.create_oval(2, 2, 30, 30, fill=ACCENT, outline="")
        badge.create_polygon(13, 10, 23, 16, 13, 22, fill="#ffffff", outline="")
        badge.pack(side="left", padx=(0, 10))
        hcol = tk.Frame(hrow, bg=CARD)
        hcol.pack(side="left")
        tk.Label(hcol, text="Meet Anu — Your AI Assistant", fg=TEXT, bg=CARD, font=(FONT_DISPLAY, 14, "bold")).pack(anchor="w")
        tk.Label(hcol, text="A faster, smarter and more helpful companion on your desktop.", fg=SUB, bg=CARD, font=(FONT_BODY, 9)).pack(anchor="w")

        self.hero_canvas = AnimatedHeroCanvas(p0, width=574, height=150)
        self.hero_canvas.pack(pady=(4, 12))

        cards_row = tk.Frame(p0, bg=CARD)
        cards_row.pack(fill="x")
        feats = [
            ("⚡", "Instant Execution", "Opens apps, websites\nand folders in < 50 ms."),
            ("🎙", "Natural Voice & Captions", "Speak naturally with\ndynamic live captions."),
            ("🛡", "Safe & Private", "Your data stays local\nwith 6767 PIN security."),
        ]
        for i, (ico, title, desc) in enumerate(feats):
            c = tk.Frame(cards_row, bg=CARD_GLASS, padx=12, pady=12, highlightbackground=LINE, highlightthickness=1)
            c.pack(side="left", fill="both", expand=True, padx=(0 if i == 0 else 8, 0))
            tk.Label(c, text=ico, fg=ACCENT, bg=CARD_GLASS, font=("Segoe UI", 14)).pack()
            tk.Label(c, text=title, fg=TEXT, bg=CARD_GLASS, font=("Segoe UI Semibold", 9)).pack(pady=(4, 2))
            tk.Label(c, text=desc, fg=SUB, bg=CARD_GLASS, font=("Segoe UI", 8), justify="center").pack()

        # ---- Step 1: Tour (Animated How Anu Works)
        p1 = tk.Frame(self.stage, bg=CARD, padx=18, pady=14, highlightbackground=LINE, highlightthickness=1)
        self.pages.append(p1)

        tk.Label(p1, text="How Anu Works — Interactive Tour", fg=TEXT, bg=CARD, font=(FONT_DISPLAY, 14, "bold")).pack(anchor="w")
        tk.Label(p1, text="Click any step below or watch the live animated walkthrough.", fg=SUB, bg=CARD, font=("Segoe UI", 9)).pack(anchor="w", pady=(0, 8))

        self.demo_canvas = AnimatedDemoCanvas(p1, width=574, height=232)
        self.demo_canvas.pack(pady=(2, 12))

        nav_row = tk.Frame(p1, bg=CARD)
        nav_row.pack(fill="x")
        self._scene_btns: list[RoundedButton] = []
        for idx, lbl in enumerate(["1. Voice", "2. Fast Launch", "3. Captions", "4. Secure Power"]):
            b = RoundedButton(
                nav_row, text=lbl, command=lambda i=idx: self._select_scene(i),
                bg=CARD_SOFT, hover_bg=ACCENT_SOFT, active_bg="#bfdbfe", fg=TEXT,
                border=LINE, parent_bg=CARD, radius=13, padx=8, pady=3, width=134, height=32
            )
            b.pack(side="left", padx=(0 if idx == 0 else 10, 0))
            self._scene_btns.append(b)

        # ---- Step 2: Setup (Configure Anu)
        p2 = tk.Frame(self.stage, bg=CARD, padx=18, pady=14, highlightbackground=LINE, highlightthickness=1)
        self.pages.append(p2)

        tk.Label(p2, text="Configure Anu", fg=TEXT, bg=CARD, font=(FONT_DISPLAY, 14, "bold")).pack(anchor="w")
        tk.Label(p2, text="Settings are saved atomically to your local .env file.", fg=SUB, bg=CARD, font=("Segoe UI", 9)).pack(anchor="w", pady=(0, 10))

        cfg_card = tk.Frame(p2, bg=CARD_GLASS, padx=16, pady=12, highlightbackground=LINE, highlightthickness=1)
        cfg_card.pack(fill="x", pady=(0, 10))

        r1 = tk.Frame(cfg_card, bg=CARD_GLASS)
        r1.pack(fill="x", pady=5)
        tk.Label(r1, text="AI Provider", fg=TEXT, bg=CARD_GLASS, font=("Segoe UI Semibold", 9), width=16, anchor="w").pack(side="left")
        self.prov_var = tk.StringVar(value=self.settings.provider or "gemini")
        ttk.Combobox(r1, textvariable=self.prov_var, values=list(FREE_PROVIDERS.keys()), state="readonly", width=18).pack(side="left")
        tk.Label(r1, text="(Recommended: gemini)", fg=MUTED, bg=CARD_GLASS, font=("Segoe UI", 8)).pack(side="left", padx=8)

        r2 = tk.Frame(cfg_card, bg=CARD_GLASS)
        r2.pack(fill="x", pady=6)
        tk.Label(r2, text="API Key", fg=TEXT, bg=CARD_GLASS, font=("Segoe UI Semibold", 9), width=16, anchor="w").pack(side="left")
        self.key_var = tk.StringVar(value="")
        tk.Entry(r2, textvariable=self.key_var, show="•", bg=CARD, fg=TEXT, relief="flat",
                 font=("Segoe UI", 9), highlightbackground=LINE, highlightthickness=1).pack(side="left", fill="x", expand=True, ipady=4)
        has_key = bool(self.settings.get_api_key(self.prov_var.get()))
        self.key_hint = tk.Label(r2, text="✓ Configured" if has_key else "Enter key",
                                 fg=GREEN if has_key else MUTED, bg=CARD_GLASS, font=("Segoe UI Semibold", 8))
        self.key_hint.pack(side="left", padx=(8, 0))

        r3 = tk.Frame(cfg_card, bg=CARD_GLASS)
        r3.pack(fill="x", pady=5)
        tk.Label(r3, text="Voice Language", fg=TEXT, bg=CARD_GLASS, font=("Segoe UI Semibold", 9), width=16, anchor="w").pack(side="left")
        self.lang_var = tk.StringVar(value=(self.settings.language or "hinglish").title())
        ttk.Combobox(r3, textvariable=self.lang_var, values=["Hinglish", "English", "Hindi"], state="readonly", width=18).pack(side="left")

        opt_card = tk.Frame(p2, bg=CARD_GLASS, padx=16, pady=10, highlightbackground=LINE, highlightthickness=1)
        opt_card.pack(fill="x", pady=(0, 10))

        self.autostart_val = is_autostart_enabled()
        self.shortcut_val = True

        ar = tk.Frame(opt_card, bg=CARD_GLASS)
        ar.pack(fill="x", pady=4)
        tk.Label(ar, text="Launch Anu on Windows Startup", fg=TEXT, bg=CARD_GLASS, font=("Segoe UI", 9)).pack(side="left")
        ToggleSwitch(ar, value=self.autostart_val, on_change=lambda v: setattr(self, "autostart_val", v),
                     bg=CARD_GLASS, on_color=ACCENT, off_color=LINE).pack(side="right")

        sr = tk.Frame(opt_card, bg=CARD_GLASS)
        sr.pack(fill="x", pady=4)
        tk.Label(sr, text="Create Desktop Shortcut (Anu AI)", fg=TEXT, bg=CARD_GLASS, font=("Segoe UI", 9)).pack(side="left")
        ToggleSwitch(sr, value=self.shortcut_val, on_change=lambda v: setattr(self, "shortcut_val", v),
                     bg=CARD_GLASS, on_color=ACCENT, off_color=LINE).pack(side="right")

        mic_row = tk.Frame(p2, bg=CARD)
        mic_row.pack(fill="x")
        RoundedButton(
            mic_row, text="🎙  Check Microphone", command=self._check_mic,
            bg=CARD_SOFT, hover_bg=ACCENT_SOFT, active_bg="#bfdbfe", fg=TEXT,
            border=LINE, parent_bg=CARD, radius=14, padx=14, pady=3, width=164, height=32
        ).pack(side="left")
        self.mic_lbl = tk.Label(mic_row, text="", fg=SUB, bg=CARD, font=("Segoe UI", 8))
        self.mic_lbl.pack(side="left", padx=10)

        # ---- Step 3: Ready!
        p3 = tk.Frame(self.stage, bg=CARD, padx=22, pady=20, highlightbackground=LINE, highlightthickness=1)
        self.pages.append(p3)

        chk = tk.Canvas(p3, width=52, height=52, bg=CARD, highlightthickness=0)
        chk.create_oval(2, 2, 50, 50, fill=GREEN, outline="")
        chk.create_line(15, 26, 23, 34, 37, 18, fill="#ffffff", width=3.5, capstyle="round", joinstyle="round")
        chk.pack(pady=(6, 10))

        tk.Label(p3, text="Anu AI is Ready!", fg=TEXT, bg=CARD, font=(FONT_DISPLAY, 15, "bold")).pack()
        self.ready_sub = tk.Label(p3, text="Setup saved to .env.", fg=SUB, bg=CARD, font=("Segoe UI", 9))
        self.ready_sub.pack(pady=(4, 14))

        tips = (
            "Ctrl+Space       — Start live voice (auto-ends on silence)\n"
            "Esc / Stop (■)   — End voice immediately\n"
            "Enter (mid-convo)— End active live voice conversation\n"
            "Ctrl+Space+M     — Mute / Unmute microphone\n"
            "Right-click Anu  — Open Settings & .env editor"
        )
        tk.Label(p3, text=tips, fg=TEXT, bg=CARD_GLASS, font=("Consolas", 9),
                 padx=18, pady=14, justify="left", highlightbackground=LINE, highlightthickness=1).pack(fill="x")

    def _check_mic(self) -> None:
        self.mic_lbl.configure(text="Checking...", fg=SUB)
        def _bg():
            try:
                import sounddevice as sd
                dev = sd.query_devices(kind="input")
                name = str(dev.get("name", "Default Mic"))[:36]
                self.root.after(0, lambda: self.mic_lbl.configure(text=f"✓ Ready: {name}", fg=GREEN))
            except Exception as e:
                self.root.after(0, lambda: self.mic_lbl.configure(text=f"Unavailable: {str(e)[:45]}", fg=RED))
        threading.Thread(target=_bg, daemon=True).start()

    def _select_scene(self, idx: int) -> None:
        self.demo_canvas.set_scene(idx)
        for i, b in enumerate(self._scene_btns):
            b.configure_colors(
                bg=ACCENT if i == idx else CARD_SOFT,
                fg="#ffffff" if i == idx else TEXT,
                hover_bg=ACCENT_HOVER if i == idx else ACCENT_SOFT,
            )

    def _schedule_demo_cycle(self) -> None:
        if self._demo_timer:
            try:
                self.root.after_cancel(self._demo_timer)
            except Exception:
                pass
            self._demo_timer = None
        if not self.auto_play or self._closing or self.step != 1:
            return
        def _tick():
            self._demo_timer = None
            if self._closing or self.step != 1:
                return
            self._select_scene((self.demo_canvas.scene_idx + 1) % len(DEMO_SCENES))
            self._schedule_demo_cycle()
        self._demo_timer = self.root.after(4200, _tick)

    def _show_step(self, idx: int) -> None:
        self.step = max(0, min(len(self.pages) - 1, idx))
        for p in self.pages:
            p.pack_forget()
        self.pages[self.step].pack(fill="both", expand=True)

        self._draw_stepper()
        self.step_badge.configure(text=f"Step {self.step + 1} of {len(self.pages)}")

        for i, b in enumerate(self._nav_btns):
            active = i == self.step
            b.configure_colors(
                bg=ACCENT if active else SIDE_BG,
                fg="#ffffff" if active else SUB,
                hover_bg=ACCENT_HOVER if active else "#d7e6fc",
            )

        self.back_btn.configure_colors(fg=TEXT if self.step > 0 else MUTED)
        if self.step == len(self.pages) - 1:
            self.next_btn._text = "Launch Anu →"
            self.next_btn.configure_colors(bg=GREEN, hover_bg="#15803d", fg="#ffffff")
        elif self.step == 2:
            self.next_btn._text = "Save & Finish →"
            self.next_btn.configure_colors(bg=ACCENT, hover_bg=ACCENT_HOVER, fg="#ffffff")
        else:
            self.next_btn._text = "Next →"
            self.next_btn.configure_colors(bg=ACCENT, hover_bg=ACCENT_HOVER, fg="#ffffff")

        if self.step == 1:
            self._select_scene(self.demo_canvas.scene_idx)
            self._schedule_demo_cycle()

    def _apply_setup(self) -> None:
        prov = self.prov_var.get().strip().lower() or "gemini"
        lang = self.lang_var.get().strip().lower() or "hinglish"
        key = self.key_var.get().strip()

        save_env_value("SKYDIVE_PROVIDER", prov, ENV_PATH)
        save_env_value("SKYDIVE_LANGUAGE", lang, ENV_PATH)
        if key:
            self.settings.set_api_key(prov, key, persist=True)
        set_autostart(self.autostart_val)

        notes = [f"Provider: {prov}", f"Language: {lang.title()}"]
        if self.shortcut_val:
            exe_path = Path(sys.executable) if getattr(sys, "frozen", False) else None
            ok, msg = create_desktop_shortcut(exe_path)
            notes.append("Desktop shortcut created" if ok else msg)
        self.ready_sub.configure(text="  •  ".join(notes))

    def _on_next(self) -> None:
        if self.step == 2:
            self._apply_setup()
            self._show_step(3)
        elif self.step < len(self.pages) - 1:
            self._show_step(self.step + 1)
        else:
            self._launch_app()

    def _launch_app(self) -> None:
        self._close()
        if self.on_launch:
            self.on_launch()

    def _close(self) -> None:
        self._closing = True
        if self._demo_timer:
            try:
                self.root.after_cancel(self._demo_timer)
            except Exception:
                pass
        for cv in (getattr(self, "hero_canvas", None), getattr(self, "demo_canvas", None)):
            if cv is not None:
                try:
                    cv.stop()
                except Exception:
                    pass
        try:
            self.root.destroy()
        except Exception:
            pass

    def run(self) -> int:
        def _pulse():
            if self._closing:
                return
            self._foot_orb.step()
            self.root.after(55, _pulse)
        self.root.after(55, _pulse)
        self.root.mainloop()
        return 0


def run_setup_wizard(launch_after: bool = True) -> int:
    launched = {"ok": False}

    def _on_launch():
        launched["ok"] = True

    wiz = AnuSetupWizard(on_launch=_on_launch)
    wiz.run()
    if launch_after and launched["ok"]:
        from .topbar import run_topbar
        return run_topbar()
    return 0
