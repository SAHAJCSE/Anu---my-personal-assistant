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


def lerp_hex(c1: str, c2: str, t: float) -> str:
    """Smoothly interpolate between two #RRGGBB colors (clamped t in [0, 1])."""
    t = max(0.0, min(1.0, float(t)))
    h1, h2 = c1.lstrip("#"), c2.lstrip("#")
    if len(h1) != 6 or len(h2) != 6:
        return c2 if t >= 0.5 else c1
    r = int(round(int(h1[0:2], 16) + (int(h2[0:2], 16) - int(h1[0:2], 16)) * t))
    g = int(round(int(h1[2:4], 16) + (int(h2[2:4], 16) - int(h1[2:4], 16)) * t))
    b = int(round(int(h1[4:6], 16) + (int(h2[4:6], 16) - int(h1[4:6], 16)) * t))
    return f"#{max(0, min(255, r)):02x}{max(0, min(255, g)):02x}{max(0, min(255, b)):02x}"


def ease_out_cubic(t: float) -> float:
    t = max(0.0, min(1.0, float(t)))
    inv = 1.0 - t
    return 1.0 - inv * inv * inv


def attach_spring_motion(
    cv: tk.Canvas,
    draw_fn: Callable[[float, float, float], None],
    on_click: Callable[[], None] | None = None,
    fps_ms: int = 16,
) -> Callable[[], None]:
    """Attach 60 FPS smooth hover, press-squish, and click-ripple transitions to any Canvas widget."""
    state = {"ht": 0.0, "ht_tgt": 0.0, "pt": 0.0, "pt_tgt": 0.0, "rt": 0.0, "tid": None}

    def _cancel() -> None:
        tid = state["tid"]
        if tid:
            try:
                cv.after_cancel(tid)
            except Exception:
                pass
            state["tid"] = None

    def _tick() -> None:
        state["tid"] = None
        try:
            if not cv.winfo_exists():
                return
        except Exception:
            return
        state["ht"] += (state["ht_tgt"] - state["ht"]) * 0.28
        state["pt"] += (state["pt_tgt"] - state["pt"]) * 0.42
        if state["rt"] > 0.0:
            state["rt"] = max(0.0, state["rt"] - 0.08)
        draw_fn(state["ht"], state["pt"], state["rt"])
        active = (
            abs(state["ht_tgt"] - state["ht"]) > 0.015
            or abs(state["pt_tgt"] - state["pt"]) > 0.015
            or state["rt"] > 0.01
        )
        if active:
            state["tid"] = cv.after(fps_ms, _tick)
        else:
            state["ht"] = state["ht_tgt"]
            state["pt"] = state["pt_tgt"]
            if state["rt"] <= 0.01:
                state["rt"] = 0.0
            draw_fn(state["ht"], state["pt"], state["rt"])

    def _kick() -> None:
        if state["tid"] is None:
            state["tid"] = cv.after(fps_ms, _tick)

    def _enter(_e=None) -> None:
        state["ht_tgt"] = 1.0
        _kick()

    def _leave(_e=None) -> None:
        state["ht_tgt"] = 0.0
        state["pt_tgt"] = 0.0
        _kick()

    def _press(_e=None) -> None:
        state["pt_tgt"] = 1.0
        _kick()

    def _release(e=None) -> None:
        was_down = state["pt_tgt"] > 0.5
        state["pt_tgt"] = 0.0
        state["rt"] = 1.0
        _kick()
        if was_down and on_click:
            try:
                w, h = int(cv.cget("width")), int(cv.cget("height"))
                inside = e is None or (0 <= e.x <= w and 0 <= e.y <= h)
            except Exception:
                inside = True
            if inside:
                on_click()

    cv.bind("<Enter>", _enter)
    cv.bind("<Leave>", _leave)
    cv.bind("<ButtonPress-1>", _press)
    cv.bind("<ButtonRelease-1>", _release)
    cv.bind("<Destroy>", lambda _e: _cancel())
    draw_fn(0.0, 0.0, 0.0)
    return _kick


def draw_siri_orb(
    canvas: tk.Canvas,
    cx: float,
    cy: float,
    radius: float,
    phase: float,
    *,
    mode: str = "idle",
    rms: float = 0.0,
    hover: float = 0.0,
    ripple: float = 0.0,
    c1: str = "#38bdf8",
    c2: str = "#a855f7",
    bg_core: str = "#070c1e",
    tags: str = "",
) -> None:
    """Render an iridescent multi-ribbon Siri-like plasma sphere with reactive fluid waves."""
    r = max(8.0, float(radius))
    rms = max(0.0, min(1.0, float(rms)))
    hover = max(0.0, min(1.0, float(hover)))
    ripple = max(0.0, min(1.0, float(ripple)))
    is_think = mode in ("thinking", "understanding", "working")
    is_live = mode in ("live", "listening")

    energy = rms * 1.15 if is_live else (0.55 + 0.20 * math.sin(phase * 1.8) if is_think else 0.16 + hover * 0.28)
    breath = 1.0 + hover * 0.06 + rms * 0.08 + 0.025 * math.sin(phase * 0.9)
    rr = r * breath

    # 1. Soft atmospheric outer halos
    rim_blend = lerp_hex(c1, "#f472b6", 0.5 + 0.5 * math.sin(phase * 0.7))
    halo_tint = lerp_hex("#1e293b", lerp_hex(c1, c2, 0.5), 0.35 + hover * 0.40 + rms * 0.25)
    canvas.create_oval(
        cx - rr * 1.12, cy - rr * 1.12, cx + rr * 1.12, cy + rr * 1.12,
        fill="", outline=halo_tint, width=max(1.0, r * 0.07), tags=tags,
    )

    # 2. Dark glass sphere container with iridescent rim
    canvas.create_oval(
        cx - rr, cy - rr, cx + rr, cy + rr,
        fill=bg_core, outline=rim_blend, width=max(1.2, r * 0.075), tags=tags,
    )

    # 3. Interlocking Fourier plasma ribbons (organic Siri wave mesh)
    pts_count = 24 if r >= 26 else 14
    spline_n = 16 if r >= 26 else 10
    ribbons = [
        # (base_scale, amp_scale, speed_mult, freq_a, freq_b, ox, oy, fill_col, edge_col)
        (0.76, 0.13 + energy * 0.14, 1.00, 2, 3, 0.10, -0.06, "#1d4ed8", c1),
        (0.68, 0.15 + energy * 0.16, -1.35, 3, 2, -0.10, 0.08, "#7c3aed", c2),
        (0.58, 0.14 + energy * 0.17, 1.75, 2, 5, 0.07, 0.09, "#be185d", "#f472b6"),
        (0.47, 0.12 + energy * 0.15, -2.10, 3, 4, -0.06, -0.07, "#0e7490", "#22d3ee"),
    ]
    for base_sc, amp_sc, spd, fa, fb, ox_k, oy_k, fill_c, edge_c in ribbons:
        ph = phase * spd
        dx = rr * ox_k * math.cos(ph * 0.8)
        dy = rr * oy_k * math.sin(ph * 0.9)
        poly_pts: list[float] = []
        for k in range(pts_count):
            th = (2.0 * math.pi * k) / pts_count
            wobble = (
                amp_sc * math.sin(fa * th + ph)
                + amp_sc * 0.65 * math.cos(fb * th - ph * 1.2)
            )
            rad = rr * max(0.18, min(0.91, base_sc + wobble))
            poly_pts.extend((cx + dx + rad * math.cos(th), cy + dy + rad * math.sin(th)))
        canvas.create_polygon(
            poly_pts, smooth=True, splinesteps=spline_n,
            fill=lerp_hex(fill_c, edge_c, 0.25 + hover * 0.25 + energy * 0.2),
            outline=edge_c, width=max(0.8, r * 0.032), tags=tags,
        )

    # 4. Luminous swirling core & energy figure-8 crest
    core_r = rr * (0.23 + energy * 0.12)
    core_cx = cx + rr * 0.06 * math.cos(phase * 1.6)
    core_cy = cy + rr * 0.06 * math.sin(phase * 1.6)
    core_col = lerp_hex("#67e8f9", "#ffffff", min(1.0, 0.35 + energy * 0.55 + hover * 0.25))
    canvas.create_oval(
        core_cx - core_r * 1.35, core_cy - core_r * 1.35,
        core_cx + core_r * 1.35, core_cy + core_r * 1.35,
        fill=lerp_hex(c1, "#c084fc", 0.4), outline="", tags=tags,
    )
    canvas.create_oval(
        core_cx - core_r, core_cy - core_r,
        core_cx + core_r, core_cy + core_r,
        fill=core_col, outline="", tags=tags,
    )

    # 5. Orbital plasma arcs + comet spark when active/thinking/hovering
    if is_think or is_live or hover > 0.15:
        arc_r = rr * 0.86
        deg = math.degrees(phase * (2.6 if is_think else 1.5)) % 360.0
        canvas.create_arc(
            cx - arc_r, cy - arc_r, cx + arc_r, cy + arc_r,
            start=deg, extent=95, style="arc", outline="#e0f2fe", width=max(1.0, r * 0.045), tags=tags,
        )
        canvas.create_arc(
            cx - arc_r * 0.88, cy - arc_r * 0.88, cx + arc_r * 0.88, cy + arc_r * 0.88,
            start=(-deg * 1.4) % 360.0, extent=80, style="arc", outline="#f472b6", width=max(1.0, r * 0.04), tags=tags,
        )
        if r >= 18:
            sa = math.radians(-deg)
            sx, sy = cx + arc_r * math.cos(sa), cy - arc_r * math.sin(sa)
            sr = max(1.6, r * 0.055)
            canvas.create_oval(sx - sr, sy - sr, sx + sr, sy + sr, fill="#ffffff", outline=c1, width=1, tags=tags)

    # 6. Subtle upper-left glass specular crescent highlight
    spec_r = rr * 0.78
    canvas.create_arc(
        cx - spec_r, cy - spec_r, cx + spec_r, cy + spec_r,
        start=105, extent=55, style="arc", outline="#e2e8f0", width=max(1.0, r * 0.035), tags=tags,
    )

    # 7. Expanding click shockwave ripple
    if ripple > 0.02:
        rp = 1.0 - ripple
        r_wave = rr * (0.95 + rp * 0.45)
        w_col = lerp_hex(c1, bg_core, rp * 0.85)
        canvas.create_oval(
            cx - r_wave, cy - r_wave, cx + r_wave, cy + r_wave,
            fill="", outline=w_col, width=max(1.0, (1.0 - rp) * 2.5), tags=tags,
        )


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


def apply_rounded_region(
    win: tk.Misc,
    radius_px: int | None = None,
    width: int | None = None,
    height: int | None = None,
) -> bool:
    """Clip a borderless Win32 window and its DWM acrylic backdrop to a smooth rounded capsule."""
    if not sys.platform.startswith("win"):
        return False
    try:
        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
        if not hwnd:
            return False
        w = int(width if width is not None else win.winfo_width())
        h = int(height if height is not None else win.winfo_height())
        if w <= 2 or h <= 2:
            return False
        diam = max(2, min(w, h, (int(radius_px) * 2) if radius_px is not None else min(w, h)))
        hrgn = ctypes.windll.gdi32.CreateRoundRectRgn(0, 0, w + 1, h + 1, diam, diam)
        if not hrgn:
            return False
        if not ctypes.windll.user32.SetWindowRgn(hwnd, hrgn, True):
            ctypes.windll.gdi32.DeleteObject(hrgn)
            return False
        return True
    except Exception:
        return False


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
    steps = max(20, min(36, int(round(r * 1.1))))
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
    """Smooth counter-rotating dual-arc neon spinner for WORKING state."""

    def __init__(self, parent, size: int = 34, bg: str = "#0c172a", track: str = "#1c3356", arc: str = "#38bdf8"):
        super().__init__(parent, width=size, height=size, bg=bg, highlightthickness=0)
        self._s = size
        self._track, self._arc = track, arc
        self._angle = 0.0
        self.step()

    def step(self) -> None:
        self.delete("all")
        self._angle = (self._angle - 14.0) % 360.0
        pad = 3.5
        cx = cy = self._s / 2.0
        self.create_oval(pad, pad, self._s - pad, self._s - pad, outline=self._track, width=2.6)
        self.create_arc(
            pad, pad, self._s - pad, self._s - pad,
            start=self._angle, extent=125, style="arc", outline=self._arc, width=3.0,
        )
        in_pad = pad + 4.5
        self.create_arc(
            in_pad, in_pad, self._s - in_pad, self._s - in_pad,
            start=(-self._angle * 1.45) % 360.0, extent=95, style="arc", outline="#c084fc", width=2.0,
        )
        pr = 3.2 + 0.8 * math.sin(math.radians(self._angle * 2.0))
        self.create_oval(cx - pr, cy - pr, cx + pr, cy + pr, fill="#e0f2fe", outline=self._arc, width=1.0)


class OrbCanvas(tk.Canvas):
    """Complex multi-ribbon Siri-like plasma orb with audio reactivity, hover bloom, and click ripple."""

    def __init__(
        self,
        parent,
        size: int = 34,
        bg: str = "#0c172a",
        c1: str = "#38bdf8",
        c2: str = "#8b5cf6",
        mode: str = "thinking",
        command: Callable[[], None] | None = None,
    ):
        super().__init__(parent, width=size, height=size, bg=bg, highlightthickness=0, cursor="hand2" if command else "")
        self._s = size
        self._bg = bg
        self._c1, self._c2 = c1, c2
        self._mode = mode
        self._cmd = command
        self._t = 0.0
        self._rms = 0.0
        self._rms_tgt = 0.0
        self._hover = 0.0
        self._hover_tgt = 0.0
        self._ripple = 0.0
        self._press_xy: tuple[int, int] | None = None
        self._anim_id: str | None = None

        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Destroy>", lambda _e: self._stop_local_anim())
        self.step()

    def _stop_local_anim(self) -> None:
        if self._anim_id:
            try:
                self.after_cancel(self._anim_id)
            except Exception:
                pass
            self._anim_id = None

    def _kick_local_anim(self) -> None:
        if self._anim_id is None:
            self._anim_id = self.after(18, self._local_tick)

    def _local_tick(self) -> None:
        self._anim_id = None
        try:
            if not self.winfo_exists():
                return
        except Exception:
            return
        self.step()
        if abs(self._hover_tgt - self._hover) > 0.02 or self._ripple > 0.02:
            self._anim_id = self.after(18, self._local_tick)

    def _on_enter(self, _e=None) -> None:
        self._hover_tgt = 1.0
        self._kick_local_anim()

    def _on_leave(self, _e=None) -> None:
        self._hover_tgt = 0.0
        self._kick_local_anim()

    def _on_press(self, event=None) -> None:
        if event is not None:
            self._press_xy = (event.x, event.y)
        self._ripple = 1.0
        self._kick_local_anim()

    def _on_release(self, event=None) -> None:
        if self._cmd and event is not None:
            px, py = self._press_xy or (event.x, event.y)
            if abs(event.x - px) < 6 and abs(event.y - py) < 6:
                self._cmd()
        self._press_xy = None

    def set_level(self, level) -> None:
        if hasattr(level, "energy"):
            val = float(getattr(level, "energy", 0.0))
        else:
            raw = float(level)
            val = 0.0 if raw < 0.004 else min(1.0, math.pow((raw - 0.003) / 0.06, 0.58))
        self._rms_tgt = max(0.0, min(1.0, val))

    def set_mode(self, mode: str) -> None:
        self._mode = mode

    def trigger_ripple(self) -> None:
        self._ripple = 1.0
        self._kick_local_anim()

    def step(self) -> None:
        try:
            if not self.winfo_exists():
                return
        except Exception:
            return
        self.delete("all")
        dt = 0.24 if self._mode in ("thinking", "understanding", "working") else (0.19 if self._mode in ("live", "listening") else 0.09)
        self._t += dt + self._rms * 0.22 + self._hover * 0.08
        self._rms += (self._rms_tgt - self._rms) * 0.42
        self._rms_tgt *= 0.86
        self._hover += (self._hover_tgt - self._hover) * 0.26
        if self._ripple > 0.0:
            self._ripple = max(0.0, self._ripple - 0.075)
        cx = cy = self._s / 2.0
        draw_siri_orb(
            self,
            cx,
            cy,
            radius=self._s * 0.38,
            phase=self._t,
            mode=self._mode,
            rms=self._rms,
            hover=self._hover,
            ripple=self._ripple,
            c1=self._c1,
            c2=self._c2,
            bg_core="#070d1f",
        )


SiriOrbCanvas = OrbCanvas


class RoundedButton(tk.Canvas):
    """Minimal rounded pill button with smooth 60 FPS hover/active color & ripple transitions."""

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
        self._ht = 0.0
        self._pt = 0.0
        self._rt = 0.0
        self._anim_tid: str | None = None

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
        self.bind("<Destroy>", lambda _e: self._stop_anim())

    def _stop_anim(self) -> None:
        if self._anim_tid:
            try:
                self.after_cancel(self._anim_tid)
            except Exception:
                pass
            self._anim_tid = None

    def _kick_anim(self) -> None:
        if self._anim_tid is None:
            self._anim_tid = self.after(16, self._step_anim)

    def _step_anim(self) -> None:
        self._anim_tid = None
        try:
            if not self.winfo_exists():
                return
        except Exception:
            return
        ht_tgt = 1.0 if self._hovered else 0.0
        pt_tgt = 1.0 if self._pressed else 0.0
        self._ht += (ht_tgt - self._ht) * 0.28
        self._pt += (pt_tgt - self._pt) * 0.45
        if self._rt > 0.0:
            self._rt = max(0.0, self._rt - 0.09)
        self._draw()
        if abs(ht_tgt - self._ht) > 0.02 or abs(pt_tgt - self._pt) > 0.02 or self._rt > 0.02:
            self._anim_tid = self.after(16, self._step_anim)
        else:
            self._ht = ht_tgt
            self._pt = pt_tgt
            self._rt = 0.0
            self._draw()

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
        base_col = lerp_hex(self._bg, self._hover_bg, self._ht)
        fill = lerp_hex(base_col, self._active_bg, self._pt)
        b_col = lerp_hex(self._border, "#38bdf8", self._ht * 0.45 + self._rt * 0.35)
        inset = 1.0 + self._pt * 1.1
        draw_round_rect(
            self,
            inset,
            inset,
            self._btn_w - inset,
            self._btn_h - inset,
            r=max(4.0, self._radius - self._pt),
            fill=fill,
            outline=b_col,
            width=1.0 + self._ht * 0.5,
        )
        self.create_text(self._btn_w / 2, self._btn_h / 2 + self._pt * 0.5, text=self._text, fill=self._fg, font=self._font)

    def _on_enter(self, _e=None) -> None:
        self._hovered = True
        self._kick_anim()

    def _on_leave(self, _e=None) -> None:
        self._hovered = False
        self._pressed = False
        self._kick_anim()

    def _on_press(self, _e=None) -> None:
        self._pressed = True
        self._kick_anim()

    def _on_release(self, event=None) -> None:
        was_pressed = self._pressed
        self._pressed = False
        self._rt = 1.0
        self._kick_anim()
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


class ScreenScannerOverlay:
    """Click-through, capture-excluded futuristic HUD scanner overlay while Anu inspects or targets the screen."""

    CHROMA = "#010203"

    def __init__(self, master: tk.Misc, accent: str = "#38bdf8"):
        self._master = master
        self._accent = accent
        self._dim = "#1e3a5f"
        self._glow = "#7dd3fc"
        self._active = False
        self._sweep_timer: str | None = None
        self._hide_timer: str | None = None
        self._target_timer: str | None = None
        self._phase = 0.0
        self._vx = 0
        self._vy = 0
        self._w = max(640, int(master.winfo_screenwidth() or 1920))
        self._h = max(360, int(master.winfo_screenheight() or 1080))
        self._target_pos: tuple[int, int] | None = None
        self._target_step = 0

        self.win = tk.Toplevel(master)
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.configure(bg=self.CHROMA)
        try:
            self.win.wm_attributes("-transparentcolor", self.CHROMA)
        except Exception:
            pass
        try:
            self.win.attributes("-alpha", 0.90)
        except Exception:
            pass
        self.win.geometry(f"{self._w}x{self._h}+{self._vx}+{self._vy}")

        self.canvas = tk.Canvas(
            self.win, width=self._w, height=self._h, bg=self.CHROMA, highlightthickness=0, bd=0
        )
        self.canvas.pack(fill="both", expand=True)

        self._beam_halo: int | None = None
        self._beam_core: int | None = None
        self._beam_trail: int | None = None
        self._badge_bg: int | None = None
        self._badge_dot: int | None = None
        self._badge_txt: int | None = None
        self._hud_ids: list[int] = []
        self._target_ids: list[int] = []

        self._build_static_hud()
        self.win.update_idletasks()
        self._apply_win32_overlay_flags()
        self.win.withdraw()

    def _apply_win32_overlay_flags(self) -> None:
        if not sys.platform.startswith("win"):
            return
        try:
            u = ctypes.windll.user32
            hwnd = u.GetParent(self.win.winfo_id()) or self.win.winfo_id()
            if not hwnd:
                return
            # WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
            ex = u.GetWindowLongW(hwnd, -20)
            u.SetWindowLongW(hwnd, -20, ex | 0x00080000 | 0x00000020 | 0x00000080 | 0x08000000)
            # Exclude HUD from screenshots (WDA_EXCLUDEFROMCAPTURE = 0x11) so AI captures clean screen underneath
            u.SetWindowDisplayAffinity(hwnd, 0x00000011)
        except Exception:
            pass

    def set_accent(self, accent: str) -> None:
        new_acc = accent or "#38bdf8"
        if new_acc == self._accent:
            return
        self._accent = new_acc
        self._build_static_hud()

    def _build_static_hud(self) -> None:
        self.canvas.delete("all")
        self._hud_ids.clear()
        self._target_ids.clear()
        w, h = self._w, self._h
        pad = 12
        arm = 44

        # Subtle outer HUD border
        self._hud_ids.append(
            self.canvas.create_rectangle(pad, pad, w - pad, h - pad, outline="#162d4d", width=1)
        )

        # 4 glowing Jarvis-style corner L-brackets
        corners = [
            (pad, pad, 1, 1),
            (w - pad, pad, -1, 1),
            (pad, h - pad, 1, -1),
            (w - pad, h - pad, -1, -1),
        ]
        for cx, cy, dx, dy in corners:
            self._hud_ids.append(
                self.canvas.create_line(
                    cx + dx * arm, cy, cx, cy, cx, cy + dy * arm,
                    fill=self._accent, width=3, capstyle="round", joinstyle="round",
                )
            )
            in_x, in_y = cx + dx * 6, cy + dy * 6
            self._hud_ids.append(
                self.canvas.create_line(
                    in_x + dx * 18, in_y, in_x, in_y, in_x, in_y + dy * 18,
                    fill=self._glow, width=1.5, capstyle="round", joinstyle="round",
                )
            )

        # Edge radar ticks along left/right margins
        for step in range(1, 5):
            ty = int(h * step / 5)
            self._hud_ids.append(self.canvas.create_line(pad, ty, pad + 14, ty, fill=self._accent, width=1.5))
            self._hud_ids.append(self.canvas.create_line(w - pad - 14, ty, w - pad, ty, fill=self._accent, width=1.5))

        # Pre-allocated sweep laser lines (updated in-place for zero flicker)
        self._beam_trail = self.canvas.create_rectangle(
            pad + 2, 0, w - pad - 2, 18, fill=self._accent, stipple="gray25", outline=""
        )
        self._beam_halo = self.canvas.create_line(pad + 2, 0, w - pad - 2, 0, fill=self._glow, width=4)
        self._beam_core = self.canvas.create_line(pad + 2, 0, w - pad - 2, 0, fill=self._accent, width=2)

        # Compact HUD badge at bottom-left (avoids overlapping Anu topbar/captions)
        bx1, by1, bx2, by2 = 24, h - 54, 246, h - 22
        self._badge_bg = draw_round_rect(
            self.canvas, bx1, by1, bx2, by2, r=14, fill="#0b1526", outline=self._accent, width=1.2
        )
        self._badge_dot = self.canvas.create_oval(bx1 + 12, by1 + 11, bx1 + 22, by1 + 21, fill=self._accent, outline="")
        self._badge_txt = self.canvas.create_text(
            bx1 + 32, (by1 + by2) / 2, text="ANU VISION · SCANNING",
            fill="#e2e8f0", font=("Segoe UI Semibold", 8), anchor="w",
        )

    def start_scan(self, label: str = "ANU VISION · SCANNING") -> None:
        self._cancel_timers()
        self._clear_target()
        self._active = True
        self._phase = 0.0
        if self._badge_txt is not None:
            self.canvas.itemconfigure(self._badge_txt, text=(label or "ANU VISION · SCANNING")[:32].upper())
        if not self.win.winfo_viewable():
            self.win.deiconify()
        self._apply_win32_overlay_flags()
        force_hwnd_topmost(self.win)
        self._step_scan()

    def show_target(self, sx: int, sy: int, label: str = "TARGET LOCKED", hold_ms: int = 850) -> None:
        """Flash an animated crosshair target reticle at physical (sx, sy) and auto-hide cleanly."""
        self._cancel_timers()
        self._active = False
        if not self.win.winfo_viewable():
            self.win.deiconify()
        self._apply_win32_overlay_flags()
        force_hwnd_topmost(self.win)
        if self._badge_txt is not None:
            self.canvas.itemconfigure(self._badge_txt, text=(label or "TARGET LOCKED")[:32].upper())
        lx = max(24, min(self._w - 24, int(sx) - self._vx))
        ly = max(24, min(self._h - 24, int(sy) - self._vy))
        self._target_pos = (lx, ly)
        self._target_step = 0
        self._animate_target()
        self._hide_timer = self.win.after(max(300, int(hold_ms)), self.stop)

    def stop(self) -> None:
        self._active = False
        self._cancel_timers()
        self._clear_target()
        try:
            if self.win.winfo_exists():
                self.win.withdraw()
        except Exception:
            pass

    def destroy(self) -> None:
        self.stop()
        try:
            if self.win.winfo_exists():
                self.win.destroy()
        except Exception:
            pass

    def _cancel_timers(self) -> None:
        for attr in ("_sweep_timer", "_hide_timer", "_target_timer"):
            tid = getattr(self, attr, None)
            if tid:
                try:
                    self.win.after_cancel(tid)
                except Exception:
                    pass
                setattr(self, attr, None)

    def _clear_target(self) -> None:
        for item_id in self._target_ids:
            try:
                self.canvas.delete(item_id)
            except Exception:
                pass
        self._target_ids.clear()
        self._target_pos = None

    def _step_scan(self) -> None:
        self._sweep_timer = None
        if not self._active:
            return
        self._phase = (self._phase + 0.032) % 2.0
        pos = self._phase if self._phase <= 1.0 else (2.0 - self._phase)
        y = 18.0 + pos * max(40.0, self._h - 36.0)
        pad = 14
        trail_top = max(14.0, y - 22.0) if self._phase <= 1.0 else min(self._h - 14.0, y)
        trail_bot = min(self._h - 14.0, y) if self._phase <= 1.0 else min(self._h - 14.0, y + 22.0)
        if self._beam_trail is not None:
            self.canvas.coords(self._beam_trail, pad, trail_top, self._w - pad, trail_bot)
        if self._beam_halo is not None:
            self.canvas.coords(self._beam_halo, pad, y, self._w - pad, y)
        if self._beam_core is not None:
            self.canvas.coords(self._beam_core, pad, y, self._w - pad, y)
        self._sweep_timer = self.win.after(18, self._step_scan)

    def _animate_target(self) -> None:
        self._target_timer = None
        if self._target_pos is None:
            return
        for item_id in self._target_ids:
            try:
                self.canvas.delete(item_id)
            except Exception:
                pass
        self._target_ids.clear()

        lx, ly = self._target_pos
        prog = min(1.0, self._target_step / 8.0)
        r = max(16.0, 38.0 - prog * 20.0)
        self._target_ids.append(
            self.canvas.create_oval(lx - r, ly - r, lx + r, ly + r, outline=self._accent, width=2.4)
        )
        self._target_ids.append(
            self.canvas.create_oval(lx - 5, ly - 5, lx + 5, ly + 5, fill=self._glow, outline="")
        )
        gap, arm = r + 3, 10
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            self._target_ids.append(
                self.canvas.create_line(
                    lx + dx * gap, ly + dy * gap, lx + dx * (gap + arm), ly + dy * (gap + arm),
                    fill=self._accent, width=2, capstyle="round",
                )
            )
        if self._target_step < 8:
            self._target_step += 1
            self._target_timer = self.win.after(20, self._animate_target)
