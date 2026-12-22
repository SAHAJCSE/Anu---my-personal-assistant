"""Reusable rounded glassmorphism Canvas widgets for the Anu desktop UI."""
from __future__ import annotations

import ctypes
import math
import sys
import tkinter as tk
from typing import Callable


def hex_to_colorref(h: str) -> int:
    h = h.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return r | (g << 8) | (b << 16)


def apply_smooth_window(win: tk.Misc, border_hex: str = "") -> None:
    """Apply native Windows 11 DWM rounded corners (borderless by default)."""
    if not sys.platform.startswith("win"):
        return
    try:
        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
        dwmapi = ctypes.windll.dwmapi
        # DWMWA_WINDOW_CORNER_PREFERENCE = 33, DWMWCP_ROUND = 2
        pref = ctypes.c_int(2)
        dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(pref), ctypes.sizeof(pref))
        # DWMWA_BORDER_COLOR = 34; 0xFFFFFFFE = DWMWA_COLOR_NONE (borderless)
        col_val = hex_to_colorref(border_hex) if border_hex and border_hex.lower() != "none" else 0xFFFFFFFE
        col = ctypes.c_uint(col_val)
        dwmapi.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(col), ctypes.sizeof(col))
    except Exception:
        pass


def force_hwnd_topmost(win: tk.Misc) -> None:
    """Reliably keep a borderless Tk window pinned on top of Windows without stealing focus."""
    if not sys.platform.startswith("win"):
        return
    try:
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
        if not hwnd:
            return
        # HWND_TOPMOST = -1; SWP_NOSIZE|SWP_NOMOVE|SWP_NOACTIVATE|SWP_SHOWWINDOW = 0x0053
        ctypes.windll.user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010 | 0x0040)
    except Exception:
        pass


class _ACCENT_POLICY(ctypes.Structure):
    _fields_ = [
        ("AccentState", ctypes.c_uint),
        ("AccentFlags", ctypes.c_uint),
        ("GradientColor", ctypes.c_uint),
        ("AnimationId", ctypes.c_uint),
    ]


class _WINDOWCOMPOSITIONATTRIBDATA(ctypes.Structure):
    _fields_ = [
        ("Attribute", ctypes.c_int),
        ("Data", ctypes.POINTER(_ACCENT_POLICY)),
        ("SizeOfData", ctypes.c_size_t),
    ]


class _MARGINS(ctypes.Structure):
    _fields_ = [
        ("cxLeftWidth", ctypes.c_int),
        ("cxRightWidth", ctypes.c_int),
        ("cyTopHeight", ctypes.c_int),
        ("cyBottomHeight", ctypes.c_int),
    ]


def _hex_to_abgr(tint_hex: str, alpha: int = 0xBA) -> int:
    h = tint_hex.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    a = max(0, min(255, int(alpha)))
    return (a << 24) | (b << 16) | (g << 8) | r


def apply_frosted_backdrop(win: tk.Misc, tint_hex: str = "#f8fbff", alpha: int = 0xB8) -> bool:
    """Apply native Windows 11 Acrylic / macOS-style frosted blur behind window background only.

    Uses DWMWA_SYSTEMBACKDROP_TYPE (Acrylic=3) + SetWindowCompositionAttribute (ACCENT_ENABLE_ACRYLICBLURBEHIND=4)
    with fallback to ACCENT_ENABLE_BLURBEHIND=3 on older Windows builds.
    """
    if not sys.platform.startswith("win"):
        return False
    try:
        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
        if not hwnd:
            return False

        # Extend DWM glass frame into the entire client area (background only).
        margins = _MARGINS(-1, -1, -1, -1)
        try:
            ctypes.windll.dwmapi.DwmExtendFrameIntoClientArea(hwnd, ctypes.byref(margins))
        except Exception:
            pass

        # Windows 11 native Acrylic backdrop (DWMWA_SYSTEMBACKDROP_TYPE = 38, DWMSBT_TRANSIENTWINDOW = 3)
        try:
            val = ctypes.c_int(3)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 38, ctypes.byref(val), ctypes.sizeof(val))
        except Exception:
            pass

        # Tinted frosted Acrylic blur via SetWindowCompositionAttribute (WCA_ACCENT_POLICY = 19)
        abgr = _hex_to_abgr(tint_hex, alpha=alpha)
        policy = _ACCENT_POLICY(4, 2, abgr, 0)  # ACCENT_ENABLE_ACRYLICBLURBEHIND
        data = _WINDOWCOMPOSITIONATTRIBDATA(19, ctypes.pointer(policy), ctypes.sizeof(policy))
        ok = bool(ctypes.windll.user32.SetWindowCompositionAttribute(hwnd, ctypes.byref(data)))
        if not ok:
            policy = _ACCENT_POLICY(3, 0, abgr, 0)  # Fallback: ACCENT_ENABLE_BLURBEHIND
            data = _WINDOWCOMPOSITIONATTRIBDATA(19, ctypes.pointer(policy), ctypes.sizeof(policy))
            ok = bool(ctypes.windll.user32.SetWindowCompositionAttribute(hwnd, ctypes.byref(data)))
        return ok
    except Exception:
        return False


def draw_round_rect(canvas: tk.Canvas, x1: float, y1: float, x2: float, y2: float, r: float = 18, **kw) -> int:
    """Draw a mathematically crisp rounded rectangle using true circular corner arcs."""
    r = max(1.0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
    steps = 10
    pts: list[float] = []
    corners = [
        (x2 - r, y1 + r, -90, 0),
        (x2 - r, y2 - r, 0, 90),
        (x1 + r, y2 - r, 90, 180),
        (x1 + r, y1 + r, 180, 270),
    ]
    for cx, cy, a0, a1 in corners:
        for i in range(steps + 1):
            ang = math.radians(a0 + (a1 - a0) * i / steps)
            pts.extend((cx + r * math.cos(ang), cy + r * math.sin(ang)))
    return canvas.create_polygon(pts, smooth=False, **kw)


def draw_anu_logo(canvas: tk.Canvas, cx: float, cy: float, s: float = 11, fg: str = "#ffffff") -> None:
    """Draw the stylized white geometric 'A' emblem inspired by the reference image."""
    # Main sleek inverted-V stroke with slightly rounded apex feel
    outer = [
        cx, cy - s * 1.05,
        cx + s * 0.95, cy + s * 0.92,
        cx + s * 0.42, cy + s * 0.92,
        cx + s * 0.14, cy + s * 0.30,
        cx - s * 0.14, cy + s * 0.30,
        cx - s * 0.42, cy + s * 0.92,
        cx - s * 0.95, cy + s * 0.92,
    ]
    canvas.create_polygon(outer, fill=fg, outline="", tags="anu_logo")
    # Small floating triangle/dot accent in inner arch (like reference image)
    canvas.create_oval(
        cx - s * 0.17, cy + s * 0.48,
        cx + s * 0.17, cy + s * 0.82,
        fill=fg, outline="", tags="anu_logo"
    )
    # Dark inner cutout above the dot so the A arch reads crisply
    cut_bg = canvas.cget("bg")
    canvas.create_polygon(
        cx, cy - s * 0.36,
        cx + s * 0.24, cy + s * 0.18,
        cx - s * 0.24, cy + s * 0.18,
        fill=cut_bg, outline="", tags="anu_logo"
    )


class ToggleSwitch(tk.Canvas):
    """Smooth pill toggle switch (Win11 blue accent style)."""

    def __init__(self, parent, value: bool = False, on_change: Callable[[bool], None] | None = None,
                 bg: str = "#0e1a2e", on_color: str = "#2d9cff", off_color: str = "#2e3c54"):
        super().__init__(parent, width=42, height=22, bg=bg, highlightthickness=0, cursor="hand2")
        self._value = bool(value)
        self._on_change = on_change
        self._on_color = on_color
        self._off_color = off_color
        self._draw()
        self.bind("<Button-1>", self._toggle)

    def set(self, value: bool) -> None:
        self._value = bool(value)
        self._draw()

    def get(self) -> bool:
        return self._value

    def _toggle(self, _evt=None) -> None:
        self._value = not self._value
        self._draw()
        if self._on_change:
            self._on_change(self._value)

    def _draw(self) -> None:
        self.delete("all")
        fill = self._on_color if self._value else self._off_color
        draw_round_rect(self, 1, 1, 41, 21, r=10, fill=fill, outline="")
        cx = 30 if self._value else 12
        self.create_oval(cx - 7, 4, cx + 7, 18, fill="#f8fbff", outline="")


class WaveformCanvas(tk.Canvas):
    """Real-time audio-reactive bar waveform with asymmetric smoothing and zero flicker.

    Pre-allocates canvas line IDs once and updates coordinates in place (no delete('all') jitter).
    - In `mode='mic'`, bars follow ACTUAL microphone RMS/peak/FFT energy directly and fall flat
      when silent or when no fresh frame arrives within 160 ms (zero fake sine motion).
    - In `mode='music'`, bars respond to real audio frames when provided, or subtle breathing
      motion when playing external media without a direct sample tap.
    """

    def __init__(self, parent, width: int = 190, height: int = 28, bars: int = 24,
                 bg: str = "#0c172a", color: str = "#e6f2ff", accent: str = "#5aaeff"):
        super().__init__(parent, width=width, height=height, bg=bg, highlightthickness=0)
        self._width, self._height, self._bars = width, height, bars
        self._color, self._accent = color, accent
        self._phase = 0.0
        self._rms = 0.0
        self._cur = [0.0] * bars
        self._target = [0.0] * bars
        self._last_frame_ts = 0.0
        self._line_ids: list[int] = []
        self._init_bars()

    def _init_bars(self) -> None:
        self.delete("all")
        self._line_ids.clear()
        mid_y = self._height / 2
        gap = self._width / max(1, self._bars)
        bar_w = max(2.0, gap * 0.45)
        for i in range(self._bars):
            x = i * gap + gap / 2
            lid = self.create_line(x, mid_y - 1.5, x, mid_y + 1.5,
                                   width=bar_w, fill=self._color, capstyle="round")
            self._line_ids.append(lid)

    def set_level(self, level) -> None:
        """Accept either an AudioLevelFrame (preferred) or a raw scalar RMS float."""
        import time as _t
        now = _t.monotonic()
        self._last_frame_ts = now

        bands = getattr(level, "bands", None)
        if bands is not None:
            self._rms = float(getattr(level, "energy", 0.0))
            n = len(bands)
            if n == self._bars:
                self._target = [max(0.0, min(1.0, float(v))) for v in bands]
            else:
                self._target = [
                    max(0.0, min(1.0, float(bands[int(i * n / self._bars)])))
                    for i in range(self._bars)
                ]
            return

        # Scalar float RMS fallback (with soft compression & noise gate)
        raw = float(level)
        if raw < 0.0045:
            energy = 0.0
        else:
            energy = min(1.0, math.pow((raw - 0.0035) / 0.065, 0.6))
        self._rms = energy
        mid = (self._bars - 1) / 2
        self._target = [
            energy * max(0.22, 1.0 - (abs(i - mid) / max(1, mid)) * 0.78)
            for i in range(self._bars)
        ]

    def reset_idle(self) -> None:
        self._rms = 0.0
        self._target = [0.0] * self._bars

    def step(self, mode: str = "mic") -> None:
        import time as _t
        now = _t.monotonic()
        mid_y = self._height / 2
        gap = self._width / max(1, self._bars)
        bar_w = max(2.0, gap * 0.45)

        if mode == "mic":
            # Stale-frame guard: if mic stream paused/stopped >160ms ago, drop cleanly to rest
            if self._last_frame_ts == 0.0 or (now - self._last_frame_ts) > 0.16:
                self._target = [0.0] * self._bars
                self._rms = 0.0
            targets = self._target
            attack, release = 0.68, 0.28  # crisp rise, smooth natural fall
        else:
            # Music state: gentle visual pulse when external media has no sample tap
            self._phase += 0.16
            if self._last_frame_ts and (now - self._last_frame_ts) <= 0.2:
                targets = self._target
            else:
                targets = [
                    max(0.10, min(0.85, (0.28 + 0.42 * abs(math.sin(self._phase + i * 0.45))) * max(0.2, 1.0 - abs(i - (self._bars - 1) / 2) / max(1, self._bars / 2) * 0.8)))
                    for i in range(self._bars)
                ]
            attack, release = 0.40, 0.22

        for i in range(self._bars):
            tgt = targets[i]
            cur = self._cur[i]
            alpha = attack if tgt > cur else release
            nxt = cur + (tgt - cur) * alpha
            if nxt < 0.012:
                nxt = 0.0
            self._cur[i] = nxt

            half_h = 1.6 + nxt * (self._height * 0.44 - 1.6)
            x = i * gap + gap / 2
            dist = abs(i - (self._bars - 1) / 2) / max(1, self._bars / 2)
            col = self._accent if (mode == "music" and 0.35 < dist < 0.72) else (
                self._accent if (mode == "mic" and nxt > 0.55) else self._color
            )
            self.coords(self._line_ids[i], x, mid_y - half_h, x, mid_y + half_h)
            self.itemconfigure(self._line_ids[i], fill=col, width=bar_w)


class SpinnerCanvas(tk.Canvas):
    """Smooth rotating circular blue arc indicator for WORKING state."""

    def __init__(self, parent, size: int = 28, bg: str = "#0c172a", track: str = "#1c3356", arc: str = "#38a3ff"):
        super().__init__(parent, width=size, height=size, bg=bg, highlightthickness=0)
        self._s = size
        self._track, self._arc = track, arc
        self._angle = 0
        self.step()

    def step(self) -> None:
        self.delete("all")
        self._angle = (self._angle - 18) % 360
        pad = 3
        self.create_oval(pad, pad, self._s - pad, self._s - pad, outline=self._track, width=3)
        self.create_arc(pad, pad, self._s - pad, self._s - pad,
                        start=self._angle, extent=115, style="arc", outline=self._arc, width=3)


class OrbCanvas(tk.Canvas):
    """Subtle pulsing blue-purple orb for UNDERSTANDING state."""

    def __init__(self, parent, size: int = 28, bg: str = "#0c172a", c1: str = "#38a3ff", c2: str = "#8b5cf6"):
        super().__init__(parent, width=size, height=size, bg=bg, highlightthickness=0)
        self._s = size
        self._c1, self._c2 = c1, c2
        self._t = 0.0
        self.step()

    def step(self) -> None:
        self.delete("all")
        self._t += 0.22
        cx = cy = self._s / 2
        pulse = 0.5 + 0.5 * math.sin(self._t)
        r_out = 9 + pulse * 3.5
        r_in = 5 + pulse * 1.8
        self.create_oval(cx - r_out, cy - r_out, cx + r_out, cy + r_out, fill="", outline=self._c2, width=2)
        self.create_oval(cx - r_in, cy - r_in, cx + r_in, cy + r_in, fill=self._c1, outline="")


class RoundedButton(tk.Canvas):
    """Minimal rounded pill button with smooth hover/active state transitions."""

    def __init__(
        self,
        parent,
        text: str,
        command: Callable[[], None] | None = None,
        bg: str = "#eaf1fb",
        hover_bg: str = "#d9e8fb",
        active_bg: str = "#c4daf7",
        fg: str = "#0b224a",
        border: str = "#c4d6ef",
        parent_bg: str = "#f8fbff",
        radius: int = 12,
        padx: int = 12,
        pady: int = 5,
        font=("Segoe UI Semibold", 8),
        width: int | None = None,
        height: int | None = None,
    ):
        self._text = text
        self._cmd = command
        self._bg = bg
        self._hover_bg = hover_bg
        self._active_bg = active_bg
        self._fg = fg
        self._border = border
        self._radius = radius
        self._font = font
        self._hovered = False
        self._pressed = False

        est_w = width or max(52, len(text) * 7 + padx * 2)
        est_h = height or (24 + pady)
        super().__init__(parent, width=est_w, height=est_h, bg=parent_bg, highlightthickness=0, bd=0, cursor="hand2")
        self._btn_w = est_w
        self._btn_h = est_h
        self._draw()

        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)

    def configure_colors(self, bg: str | None = None, fg: str | None = None, hover_bg: str | None = None) -> None:
        if bg is not None:
            self._bg = bg
        if fg is not None:
            self._fg = fg
        if hover_bg is not None:
            self._hover_bg = hover_bg
        self._draw()

    def _draw(self) -> None:
        self.delete("all")
        fill = self._active_bg if self._pressed else (self._hover_bg if self._hovered else self._bg)
        draw_round_rect(self, 1, 1, self._btn_w - 1, self._btn_h - 1, r=self._radius, fill=fill, outline=self._border, width=1)
        self.create_text(self._btn_w / 2, self._btn_h / 2, text=self._text, fill=self._fg, font=self._font)

    def _on_enter(self, _e=None) -> None:
        self._hovered = True
        self._draw()

    def _on_leave(self, _e=None) -> None:
        self._hovered = False
        self._pressed = False
        self._draw()

    def _on_press(self, _e=None) -> None:
        self._pressed = True
        self._draw()

    def _on_release(self, event=None) -> None:
        was_pressed = self._pressed
        self._pressed = False
        self._draw()
        if was_pressed and self._cmd:
            if event is None or (0 <= event.x <= self._btn_w and 0 <= event.y <= self._btn_h):
                self._cmd()


class EqBarsCanvas(tk.Canvas):
    """Dynamic Island 4-bar animated green equalizer (BAR_DELAYS = [0, 0.18, 0.09, 0.27])."""

    BAR_DELAYS = (0.0, 0.18, 0.09, 0.27)
    KEYFRAMES = (0.4, 1.0, 0.55, 0.9, 0.4)

    def __init__(self, parent, width: int = 20, height: int = 16, bg: str = "#010203", color: str = "#22c55e"):
        super().__init__(parent, width=width, height=height, bg=bg, highlightthickness=0, bd=0)
        self._eq_w = width
        self._eq_h = height
        self._color = color
        self._lines: list[int] = []
        gap = width / 4.0
        for i in range(4):
            x = i * gap + gap / 2.0
            lid = self.create_line(x, height - 2, x, height - 2 - height * 0.5, width=2.5, fill=color, capstyle="round")
            self._lines.append(lid)

    def step(self, playing: bool = True) -> None:
        import time as _t
        now = _t.monotonic()
        gap = self._eq_w / 4.0
        for i, delay in enumerate(self.BAR_DELAYS):
            if not playing:
                scale = 0.35
            else:
                phase = ((now - delay) % 1.1) / 1.1
                pos = phase * (len(self.KEYFRAMES) - 1)
                idx = int(pos)
                frac = pos - idx
                k0 = self.KEYFRAMES[idx]
                k1 = self.KEYFRAMES[min(idx + 1, len(self.KEYFRAMES) - 1)]
                scale = k0 + (k1 - k0) * frac
            x = i * gap + gap / 2.0
            top_y = max(2.0, (self._eq_h - 2.0) - (self._eq_h - 4.0) * scale)
            self.coords(self._lines[i], x, self._eq_h - 2.0, x, top_y)
