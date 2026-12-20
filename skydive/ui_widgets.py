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


def apply_smooth_window(win: tk.Misc, border_hex: str = "#b8d0ef") -> None:
    """Apply native Windows 11 DWM rounded corners & smooth anti-aliased border."""
    if not sys.platform.startswith("win"):
        return
    try:
        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
        dwmapi = ctypes.windll.dwmapi
        # DWMWA_WINDOW_CORNER_PREFERENCE = 33, DWMWCP_ROUND = 2
        pref = ctypes.c_int(2)
        dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(pref), ctypes.sizeof(pref))
        # DWMWA_BORDER_COLOR = 34
        col = ctypes.c_int(hex_to_colorref(border_hex))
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
    """Animated vertical bar waveform (drives off live mic RMS or gentle music motion)."""

    def __init__(self, parent, width: int = 190, height: int = 28, bars: int = 24,
                 bg: str = "#0c172a", color: str = "#e6f2ff", accent: str = "#5aaeff"):
        super().__init__(parent, width=width, height=height, bg=bg, highlightthickness=0)
        self._width, self._height, self._bars = width, height, bars
        self._color, self._accent = color, accent
        self._phase = 0.0
        self._rms = 0.0
        self._draw_bars()

    def set_level(self, rms: float) -> None:
        self._rms = max(0.0, min(1.0, rms * 18.0))

    def step(self, mode: str = "mic") -> None:
        self._phase += 0.28 if mode == "mic" else 0.16
        self._rms *= 0.88
        self._draw_bars(mode=mode)

    def _draw_bars(self, mode: str = "mic") -> None:
        self.delete("all")
        mid_y = self._height / 2
        gap = self._width / max(1, self._bars)
        bar_w = max(2.0, gap * 0.45)
        for i in range(self._bars):
            dist = abs(i - (self._bars - 1) / 2) / max(1, self._bars / 2)
            envelope = max(0.18, 1.0 - dist * 0.85)
            wave = 0.45 + 0.55 * abs(math.sin(self._phase + i * 0.52))
            if mode == "mic":
                amp = max(0.14, min(1.0, (0.22 + self._rms * 0.95) * wave * envelope))
            else:
                amp = max(0.16, min(0.95, (0.35 + 0.55 * wave) * envelope))
            half_h = max(1.5, amp * (self._height * 0.44))
            x = i * gap + (gap - bar_w) / 2
            col = self._accent if (0.35 < dist < 0.72 and mode == "music") else self._color
            self.create_line(x + bar_w / 2, mid_y - half_h, x + bar_w / 2, mid_y + half_h,
                             width=bar_w, fill=col, capstyle="round")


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
