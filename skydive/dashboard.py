"""Futuristic fullscreen Cyber HUD Dashboard for Anu (Ctrl+Alt+H).

Lazily instantiated only when opened so app startup time and idle memory stay unaffected.
Uses sub-millisecond native Win32 telemetry (CPU, per-core 3D load history, RAM, Disk,
Network, Battery) and connects interactively to Voice, Live, Integrations, History,
and Settings.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
from collections import deque
from datetime import datetime
import math
import os
import shutil
import string
import sys
import time
import tkinter as tk
from typing import Any, Callable

from .ui_widgets import draw_round_rect, draw_siri_orb, ease_out_cubic, force_hwnd_topmost, lerp_hex

_IS_WIN = sys.platform.startswith("win")


class _MEMSTAT(ctypes.Structure):
    _fields_ = [
        ("dwLength", wt.DWORD),
        ("dwMemoryLoad", wt.DWORD),
        ("ullTotalPhys", ctypes.c_uint64),
        ("ullAvailPhys", ctypes.c_uint64),
        ("ullTotalPageFile", ctypes.c_uint64),
        ("ullAvailPageFile", ctypes.c_uint64),
        ("ullTotalVirtual", ctypes.c_uint64),
        ("ullAvailVirtual", ctypes.c_uint64),
        ("ullAvailExtendedVirtual", ctypes.c_uint64),
    ]


class _POWERSTAT(ctypes.Structure):
    _fields_ = [
        ("ACLineStatus", ctypes.c_byte),
        ("BatteryFlag", ctypes.c_byte),
        ("BatteryLifePercent", ctypes.c_byte),
        ("SystemStatusFlag", ctypes.c_byte),
        ("BatteryLifeTime", wt.DWORD),
        ("BatteryFullLifeTime", wt.DWORD),
    ]


class _SPPI(ctypes.Structure):
    _fields_ = [
        ("IdleTime", ctypes.c_int64),
        ("KernelTime", ctypes.c_int64),
        ("UserTime", ctypes.c_int64),
        ("DpcTime", ctypes.c_int64),
        ("InterruptTime", ctypes.c_int64),
        ("InterruptCount", wt.ULONG),
    ]


class SystemTelemetrySampler:
    """Fast non-blocking Windows system metrics sampler (<0.5ms per poll)."""

    def __init__(self, history_depth: int = 6):
        self.ncpu = max(1, min(32, int(os.cpu_count() or 8)))
        self._prev_sppi: list[tuple[int, int]] | None = None
        self._prev_net: tuple[int, int, float] | None = None
        self.core_history: deque[list[float]] = deque(maxlen=max(3, history_depth))
        for _ in range(max(3, history_depth)):
            self.core_history.append([0.0] * self.ncpu)

    def _read_win32_cores(self) -> list[float] | None:
        if not _IS_WIN:
            return None
        try:
            arr = (_SPPI * self.ncpu)()
            ret = wt.ULONG()
            st = ctypes.windll.ntdll.NtQuerySystemInformation(8, arr, ctypes.sizeof(arr), ctypes.byref(ret))
            if st != 0:
                return None
            count = min(self.ncpu, max(1, int(ret.value) // ctypes.sizeof(_SPPI)))
            cur = [(int(arr[i].IdleTime), int(arr[i].KernelTime) + int(arr[i].UserTime)) for i in range(count)]
            if self._prev_sppi is None or len(self._prev_sppi) != count:
                self._prev_sppi = cur
                return [12.0] * count
            loads: list[float] = []
            for (p_idle, p_tot), (c_idle, c_tot) in zip(self._prev_sppi, cur):
                d_tot = max(1, c_tot - p_tot)
                d_idle = max(0, c_idle - p_idle)
                busy = max(0.0, min(100.0, (1.0 - d_idle / d_tot) * 100.0))
                loads.append(busy)
            self._prev_sppi = cur
            return loads
        except Exception:
            return None

    def _read_ram(self) -> tuple[int, float, float]:
        if _IS_WIN:
            try:
                ms = _MEMSTAT(dwLength=ctypes.sizeof(_MEMSTAT))
                if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms)):
                    tot_gb = ms.ullTotalPhys / (1024 ** 3)
                    avail_gb = ms.ullAvailPhys / (1024 ** 3)
                    return int(ms.dwMemoryLoad), max(0.0, tot_gb - avail_gb), tot_gb
            except Exception:
                pass
        try:
            import psutil
            vm = psutil.virtual_memory()
            return int(round(vm.percent)), vm.used / (1024 ** 3), vm.total / (1024 ** 3)
        except Exception:
            return 0, 0.0, 0.0

    @staticmethod
    def _read_battery() -> tuple[int | None, bool]:
        if _IS_WIN:
            try:
                ps = _POWERSTAT()
                if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(ps)):
                    pct = int(ps.BatteryLifePercent)
                    ac = bool(ps.ACLineStatus == 1)
                    if 0 <= pct <= 100:
                        return pct, ac
                    return None, ac
            except Exception:
                pass
        try:
            import psutil
            b = psutil.sensors_battery()
            if b is not None:
                return int(round(b.percent)), bool(b.power_plugged)
        except Exception:
            pass
        return None, False

    def _read_net_kbps(self) -> tuple[float, float]:
        try:
            import psutil
            io = psutil.net_io_counters()
            now = time.monotonic()
            if self._prev_net is None:
                self._prev_net = (io.bytes_recv, io.bytes_sent, now)
                return 0.0, 0.0
            pr, ps, pt = self._prev_net
            dt = max(0.1, now - pt)
            down = max(0.0, (io.bytes_recv - pr) / 1024.0 / dt)
            up = max(0.0, (io.bytes_sent - ps) / 1024.0 / dt)
            self._prev_net = (io.bytes_recv, io.bytes_sent, now)
            return down, up
        except Exception:
            return 0.0, 0.0

    @staticmethod
    def _read_drives() -> list[dict[str, Any]]:
        drives: list[dict[str, Any]] = []
        if _IS_WIN:
            try:
                mask = int(ctypes.windll.kernel32.GetLogicalDrives())
                for i, letter in enumerate(string.ascii_uppercase):
                    if not (mask & (1 << i)):
                        continue
                    root = f"{letter}:\\"
                    if ctypes.windll.kernel32.GetDriveTypeW(root) == 3:  # DRIVE_FIXED
                        try:
                            du = shutil.disk_usage(root)
                            tot = max(1, du.total)
                            drives.append({
                                "name": f"{letter}:",
                                "free_gb": round(du.free / (1024 ** 3)),
                                "total_gb": round(tot / (1024 ** 3)),
                                "used_pct": int(round((tot - du.free) * 100.0 / tot)),
                            })
                        except OSError:
                            pass
            except Exception:
                pass
        if not drives:
            try:
                du = shutil.disk_usage(os.path.expanduser("~"))
                tot = max(1, du.total)
                drives.append({
                    "name": "C:" if _IS_WIN else "/",
                    "free_gb": round(du.free / (1024 ** 3)),
                    "total_gb": round(tot / (1024 ** 3)),
                    "used_pct": int(round((tot - du.free) * 100.0 / tot)),
                })
            except Exception:
                pass
        return drives[:4]

    def sample(self) -> dict[str, Any]:
        cores = self._read_win32_cores()
        if cores is None:
            try:
                import psutil
                cores = [float(v) for v in psutil.cpu_percent(percpu=True)]
            except Exception:
                cores = [0.0] * self.ncpu
        if cores:
            self.core_history.append(list(cores))
        cpu_pct = int(round(sum(cores) / max(1, len(cores)))) if cores else 0
        ram_pct, ram_used, ram_total = self._read_ram()
        bat_pct, ac_plugged = self._read_battery()
        down_kbps, up_kbps = self._read_net_kbps()
        drives = self._read_drives()
        return {
            "cpu_pct": max(0, min(100, cpu_pct)),
            "cores": cores,
            "core_history": list(self.core_history),
            "threads": len(cores),
            "ram_pct": max(0, min(100, ram_pct)),
            "ram_used_gb": ram_used,
            "ram_total_gb": ram_total,
            "drives": drives,
            "battery_pct": bat_pct,
            "ac_plugged": ac_plugged,
            "net_down_kbps": down_kbps,
            "net_up_kbps": up_kbps,
        }


def _fmt_rate(kbps: float) -> str:
    if kbps >= 1024.0:
        return f"{kbps / 1024.0:.1f} MB/s"
    return f"{int(round(kbps))} KB/s"


def _greeting_for_hour(hour: int) -> str:
    if hour < 12:
        return "Good morning"
    if hour < 17:
        return "Good afternoon"
    return "Good evening"


class CyberDashboardHUD:
    """Fullscreen translucent Cyberpunk/Jarvis HUD Dashboard toggled via Ctrl+Alt+H."""

    BG = "#070913"
    CARD_BG = "#0d1020"
    CARD_EDGE = "#a855f7"
    CARD_EDGE_SOFT = "#5b21b6"
    CYAN = "#38bdf8"
    PURPLE = "#c084fc"
    GOLD = "#fde047"
    TEXT = "#f8fafc"
    SUB = "#cbd5e1"
    MUTED = "#94a3b8"
    GREEN = "#22c55e"
    RED = "#ef4444"

    def __init__(
        self,
        master: tk.Misc,
        ctrl: Any,
        *,
        on_open_settings: Callable[[str], None] | None = None,
        on_open_history: Callable[[], None] | None = None,
        on_talk: Callable[[], None] | None = None,
    ):
        self.master = master
        self.ctrl = ctrl
        self._on_open_settings = on_open_settings
        self._on_open_history = on_open_history
        self._on_talk = on_talk

        self.sampler = SystemTelemetrySampler()
        self.visible = False
        self._stats_timer: str | None = None
        self._anim_timer: str | None = None
        self._eye_angle = 0.0
        self._orb_phase = 0.0
        self._orb_hover = 0.0
        self._orb_hover_tgt = 0.0
        self._orb_ripple = 0.0
        self._hover_idx: int = -1
        self._hover_key: str = ""
        self._dock_hover: dict[str, float] = {}
        self._fade_timer: str | None = None
        self._voice_rms = 0.0
        self._voice_state = "Ready"
        self._voice_sub = "Say command or press Ctrl+Shift+L"
        self._answer_title = "Today"
        self._answer_body = ""
        self._latest_stats: dict[str, Any] = {}
        self._type_open = False
        self._panel_vis = {
            "today": True,
            "system": True,
            "storage": True,
            "connectors": True,
        }
        self._click_regions: list[tuple[float, float, float, float, Callable[[], None]]] = []

        self.w = max(960, int(master.winfo_screenwidth() or 1920))
        self.h = max(600, int(master.winfo_screenheight() or 1080))

        self.win = tk.Toplevel(master)
        self.win.title("Anu — Command HUD")
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.configure(bg=self.BG)
        try:
            self.win.attributes("-alpha", 0.90)
        except Exception:
            pass
        self.win.geometry(f"{self.w}x{self.h}+0+0")

        self.cv = tk.Canvas(self.win, width=self.w, height=self.h, bg=self.BG, highlightthickness=0, bd=0)
        self.cv.pack(fill="both", expand=True)
        self.cv.bind("<Button-1>", self._on_canvas_click)
        self.cv.bind("<Motion>", self._on_canvas_motion)
        self.cv.bind("<Leave>", self._on_canvas_leave)
        self.win.bind("<Escape>", lambda _e: (self.hide(), "break")[1])

        # Optional inline quick command input overlay inside HUD when 'Type' dock button is clicked
        self._type_frame = tk.Frame(self.cv, bg="#11162a", highlightbackground=self.PURPLE, highlightthickness=1.5)
        self._type_var = tk.StringVar(value="")
        self._type_entry = tk.Entry(
            self._type_frame,
            textvariable=self._type_var,
            bg="#11162a",
            fg=self.TEXT,
            insertbackground=self.CYAN,
            relief="flat",
            font=("Segoe UI", 10),
            width=42,
        )
        self._type_entry.pack(side="left", padx=(12, 8), pady=6)
        self._type_entry.bind("<Return>", lambda _e: self._submit_inline_type())
        tk.Button(
            self._type_frame, text="Send", command=self._submit_inline_type,
            bg=self.CARD_EDGE, fg="#ffffff", relief="flat", font=("Segoe UI Semibold", 9),
            padx=12, pady=3, cursor="hand2", bd=0,
        ).pack(side="left", padx=(0, 8), pady=4)
        self._type_win_id: int | None = None

        self.win.withdraw()

    # ------------------------------------------------------------------ Visibility & Live Sync
    def is_visible(self) -> bool:
        try:
            return bool(self.visible and self.win.winfo_exists() and self.win.state() != "withdrawn")
        except Exception:
            return False

    def toggle(self) -> bool:
        if self.is_visible():
            self.hide()
            return False
        self.show()
        return True

    def show(self) -> None:
        self.visible = True
        self._latest_stats = self.sampler.sample()
        self._refresh_answer_from_history()
        try:
            self.win.attributes("-alpha", 0.30)
        except Exception:
            pass
        if not self.win.winfo_viewable():
            self.win.deiconify()
        try:
            self.win.update_idletasks()
            self.win.lift()
            self.win.focus_force()
        except Exception:
            pass
        force_hwnd_topmost(self.win)
        self._redraw_all()
        self._schedule_loops()
        self._animate_fade_in(step=1, total=7)

    def _animate_fade_in(self, step: int, total: int) -> None:
        if self._fade_timer:
            try:
                self.win.after_cancel(self._fade_timer)
            except Exception:
                pass
            self._fade_timer = None
        if not self.is_visible():
            return
        t = ease_out_cubic(step / float(total))
        try:
            self.win.attributes("-alpha", 0.30 + 0.63 * t)
        except Exception:
            pass
        if step < total:
            self._fade_timer = self.win.after(16, lambda: self._animate_fade_in(step + 1, total))

    def hide(self) -> None:
        self.visible = False
        self._type_open = False
        self._hide_inline_type()
        self._cancel_timers()
        try:
            if self.win.winfo_exists():
                self.win.withdraw()
        except Exception:
            pass

    def destroy(self) -> None:
        self.hide()
        try:
            if self.win.winfo_exists():
                self.win.destroy()
        except Exception:
            pass

    def feed_level(self, rms: float) -> None:
        try:
            self._voice_rms = max(0.0, min(1.0, float(rms)))
        except Exception:
            pass

    def update_live_caption(self, title: str, body: str, voice_status: str = "") -> None:
        if title:
            self._answer_title = title
        if body is not None:
            self._answer_body = body.strip()
        if voice_status:
            self._voice_state = voice_status
        if self.is_visible():
            self._redraw_all()

    def update_voice_status(self, state: str, sub: str = "") -> None:
        self._voice_state = state or "Ready"
        if sub:
            self._voice_sub = sub
        if self.is_visible():
            self._redraw_all()

    def refresh_integrations(self) -> None:
        if self.is_visible():
            self._redraw_all()

    def _refresh_answer_from_history(self) -> None:
        if self._answer_body:
            return
        try:
            entries = self.ctrl.get_history_entries(limit=1) if self.ctrl else []
            tasks = self.ctrl.mem.list_tasks(include_done=False) if (self.ctrl and self.ctrl.mem) else []
            if entries:
                ent = entries[-1]
                u = (ent.get("user_msg") or "").strip()
                r = (ent.get("reply_msg") or "").strip()
                self._answer_title = "Latest Commit"
                self._answer_body = f"You: {u[:88]}\nAnu: {r[:140]}" if u else r[:180]
            elif tasks:
                self._answer_title = "Today"
                self._answer_body = f"{len(tasks)} open task(s): {tasks[0]['title']}"
            else:
                self._answer_title = "Today"
                self._answer_body = "All systems online. Say a command or press Ctrl+Shift+L."
        except Exception:
            pass

    def _toggle_panel(self, key: str) -> None:
        self._panel_vis[key] = not self._panel_vis.get(key, True)
        self._redraw_all()

    def _toggle_inline_type(self) -> None:
        self._type_open = not self._type_open
        if self._type_open:
            cx, cy = self.w // 2, self.h - 116
            if self._type_win_id is None:
                self._type_win_id = self.cv.create_window(cx, cy, window=self._type_frame)
            else:
                self.cv.coords(self._type_win_id, cx, cy)
                self.cv.itemconfigure(self._type_win_id, state="normal")
            self._type_entry.focus_set()
        else:
            self._hide_inline_type()

    def _hide_inline_type(self) -> None:
        if self._type_win_id is not None:
            try:
                self.cv.itemconfigure(self._type_win_id, state="hidden")
            except Exception:
                pass

    def _submit_inline_type(self) -> None:
        txt = self._type_var.get().strip()
        if not txt:
            return
        self._type_var.set("")
        self._type_open = False
        self._hide_inline_type()
        self._answer_title = "Command Sent"
        self._answer_body = txt
        if self.ctrl:
            self.ctrl.submit_prompt(txt)
        if self.is_visible():
            self._redraw_all()

    def _orb_center(self) -> tuple[float, float]:
        ecx = self.w * 0.37 if self._panel_vis["today"] else self.w * 0.50
        ecy = self.h * 0.49
        return ecx, ecy

    def _on_canvas_motion(self, event) -> None:
        x, y = float(event.x), float(event.y)
        ecx, ecy = self._orb_center()
        on_orb = math.hypot(x - ecx, y - ecy) <= 105.0
        self._orb_hover_tgt = 1.0 if on_orb else 0.0

        hit_idx = -1
        for i in range(len(self._click_regions) - 1, -1, -1):
            x1, y1, x2, y2, _cb = self._click_regions[i]
            if x1 <= x <= x2 and y1 <= y <= y2:
                hit_idx = i
                break
        if hit_idx != self._hover_idx:
            self._hover_idx = hit_idx
        self.cv.configure(cursor="hand2" if (on_orb or hit_idx >= 0) else "")

    def _on_canvas_leave(self, _event=None) -> None:
        self._orb_hover_tgt = 0.0
        self._hover_idx = -1
        self._hover_key = ""
        self.cv.configure(cursor="")

    def _on_canvas_click(self, event) -> None:
        x, y = float(event.x), float(event.y)
        for x1, y1, x2, y2, cb in reversed(self._click_regions):
            if x1 <= x <= x2 and y1 <= y <= y2:
                cb()
                return
        ecx, ecy = self._orb_center()
        if math.hypot(x - ecx, y - ecy) <= 105.0:
            self._orb_ripple = 1.0
            if self._on_talk:
                self._on_talk()

    # ------------------------------------------------------------------ Loops & Drawing
    def _cancel_timers(self) -> None:
        for attr in ("_anim_timer", "_stats_timer", "_fade_timer"):
            tid = getattr(self, attr, None)
            if tid:
                try:
                    self.win.after_cancel(tid)
                except Exception:
                    pass
                setattr(self, attr, None)

    def _schedule_loops(self) -> None:
        self._cancel_timers()
        self._anim_timer = self.win.after(26, self._anim_tick)
        self._stats_timer = self.win.after(1000, self._stats_tick)

    def _anim_tick(self) -> None:
        self._anim_timer = None
        if not self.is_visible():
            return
        self._eye_angle = (self._eye_angle + 2.4) % 360.0
        vs = self._voice_state.lower()
        spd = 0.14 if ("live" in vs or "listen" in vs) else (0.18 if ("think" in vs or "work" in vs) else 0.07)
        self._orb_phase += spd + self._voice_rms * 0.16 + self._orb_hover * 0.05
        self._orb_hover += (self._orb_hover_tgt - self._orb_hover) * 0.24
        if self._orb_ripple > 0.0:
            self._orb_ripple = max(0.0, self._orb_ripple - 0.065)
        self._voice_rms *= 0.85
        self._draw_eye_and_voice_only()
        self._draw_bottom_dock_only()
        self._anim_timer = self.win.after(26, self._anim_tick)

    def _stats_tick(self) -> None:
        self._stats_timer = None
        if not self.is_visible():
            return
        self._latest_stats = self.sampler.sample()
        self._redraw_all()
        self._stats_timer = self.win.after(1000, self._stats_tick)

    def _chamfer_box(self, x1: float, y1: float, x2: float, y2: float, cut: float = 14,
                     fill: str = CARD_BG, outline: str = CARD_EDGE, width: float = 1.5, tags: str = "") -> int:
        pts = [
            x1 + cut, y1,
            x2 - cut, y1,
            x2, y1 + cut,
            x2, y2 - cut,
            x2 - cut, y2,
            x1 + cut, y2,
            x1, y2 - cut,
            x1, y1 + cut,
        ]
        return self.cv.create_polygon(pts, fill=fill, outline=outline, width=width, joinstyle="miter", tags=tags)

    def _draw_segmented_bar(self, x: float, y: float, w: float, pct: int, accent: str = PURPLE) -> None:
        segs = 20
        gap = 2.0
        sw = max(3.0, (w - (segs - 1) * gap) / segs)
        lit = int(round(max(0, min(100, pct)) * segs / 100.0))
        for i in range(segs):
            bx = x + i * (sw + gap)
            col = accent if i < lit else "#1f243d"
            self.cv.create_rectangle(bx, y, bx + sw, y + 7, fill=col, outline="")

    def _redraw_all(self) -> None:
        self.cv.delete("all")
        self._click_regions.clear()
        w, h = self.w, self.h
        st = self._latest_stats or self.sampler.sample()

        # 1. Outer Cyber Frame & Perimeter Glow
        pad = 12
        self._chamfer_box(pad, pad, w - pad, h - pad, cut=24, fill="", outline="#4c1d95", width=2.0)
        self._chamfer_box(pad + 4, pad + 4, w - pad - 4, h - pad - 4, cut=20, fill="", outline="#7e22ce", width=1.0)
        for sx in (pad + 1, w - pad - 1):
            self.cv.create_line(sx, h * 0.35, sx, h * 0.65, fill=self.CYAN, width=3)

        # 2. Top Edge Bar: Mic Status | Clock Crest | Battery & Close
        now = datetime.now()
        user_name = (getattr(self.ctrl, "user_name", None) or "SAHAJ").upper()

        # Left Voice hint pill
        draw_round_rect(self.cv, 84, 22, 248, 48, r=12, fill=self.CARD_BG, outline=self.CARD_EDGE_SOFT, width=1.2)
        self.cv.create_oval(96, 31, 104, 39, fill=self.GREEN, outline="")
        self.cv.create_text(112, 35, text="Ctrl+Shift+L · Live", fill=self.SUB, font=("Segoe UI Semibold", 8), anchor="w")
        self._click_regions.append((84, 22, 248, 48, lambda: self._on_talk() if self._on_talk else None))

        # Center ANU Clock Crest
        cx = w / 2.0
        self._chamfer_box(cx - 86, 12, cx + 86, 30, cut=7, fill="#14182e", outline=self.PURPLE, width=1.2)
        self.cv.create_text(cx, 21, text="A N U   H U D", fill=self.TEXT, font=("Segoe UI Semibold", 8))
        self._chamfer_box(cx - 104, 30, cx + 104, 88, cut=16, fill=self.CARD_BG, outline=self.PURPLE, width=1.6)
        self.cv.create_text(cx, 52, text=now.strftime("%I:%M %p").lstrip("0"), fill=self.TEXT, font=("Segoe UI Semibold", 18))
        self.cv.create_text(cx, 74, text=now.strftime("%A, %d %B"), fill=self.MUTED, font=("Segoe UI", 8))

        # Right Battery & Close pill
        bat = st.get("battery_pct")
        bat_txt = f"Battery {bat}%" + (" ⚡" if st.get("ac_plugged") else "") if bat is not None else "AC Power"
        draw_round_rect(self.cv, w - 252, 22, w - 108, 48, r=12, fill=self.CARD_BG, outline=self.CARD_EDGE_SOFT, width=1.2)
        self.cv.create_text(w - 180, 35, text=bat_txt, fill=self.SUB, font=("Segoe UI Semibold", 8))
        draw_round_rect(self.cv, w - 98, 22, w - 42, 48, r=12, fill="#281629", outline=self.RED, width=1.2)
        self.cv.create_text(w - 70, 35, text="✕ Esc", fill="#fca5a5", font=("Segoe UI Semibold", 8))
        self._click_regions.append((w - 98, 22, w - 42, 48, self.hide))

        # 3. Left Column Panels: SYSTEM STATUS, PROCESSOR CORES, VOICE ASSISTANT
        lx1, lx2 = 28, 336
        if self._panel_vis["system"]:
            self._draw_system_panel(lx1, 86, lx2, 274, st)
            self._draw_cores_panel(lx1, 290, lx2, 520, st)
        self._draw_voice_panel(lx1, h - 224, lx2, h - 94)

        # 4. Right Column Panels: STORAGE, ACCOUNTS / CONNECTORS
        rx1, rx2 = w - 336, w - 28
        if self._panel_vis["storage"]:
            self._draw_storage_panel(rx1, 86, rx2, 298, st)
        if self._panel_vis["connectors"]:
            self._draw_accounts_panel(rx1, 314, rx2, 536)

        # 5. Center Eye & Floating Answer / Today Card
        self._draw_eye_and_voice_only()
        if self._panel_vis["today"]:
            ax1 = max(lx2 + 178, w * 0.45)
            ax2 = min(rx1 - 24, ax1 + 310)
            ay1 = h * 0.42
            ay2 = ay1 + 148
            self._chamfer_box(ax1, ay1, ax2, ay2, cut=14, fill="#0e1326", outline=self.PURPLE, width=1.6)
            self.cv.create_text(ax1 + 14, ay1 + 16, text=f"▸  {self._answer_title}", fill=self.MUTED, font=("Segoe UI Semibold", 8), anchor="w")
            self.cv.create_text(ax2 - 14, ay1 + 16, text="✕", fill=self.MUTED, font=("Segoe UI", 9))
            self._click_regions.append((ax2 - 26, ay1 + 4, ax2 - 2, ay1 + 28, lambda: self._toggle_panel("today")))
            greet = f"{_greeting_for_hour(now.hour)}, {user_name}."
            self.cv.create_text(ax1 + 14, ay1 + 42, text=greet, fill=self.TEXT, font=("Segoe UI Semibold", 11), anchor="w")
            body = self._answer_body or now.strftime("%A, %d %B · All assistants ready.")
            self.cv.create_text(
                ax1 + 14, ay1 + 64,
                text=body[:190],
                fill=self.SUB, font=("Segoe UI", 8), width=max(160, ax2 - ax1 - 28), anchor="nw",
            )

        # 6. Bottom Floating Dock Bar
        self._draw_bottom_dock()

    def _draw_system_panel(self, x1: float, y1: float, x2: float, y2: float, st: dict[str, Any]) -> None:
        self._chamfer_box(x1, y1, x2, y2, cut=14, fill=self.CARD_BG, outline=self.PURPLE, width=1.4)
        self.cv.create_text(x1 + 14, y1 + 18, text="SYSTEM STATUS", fill=self.SUB, font=("Segoe UI Semibold", 8), anchor="w")
        self.cv.create_text(x2 - 14, y1 + 18, text="✕", fill=self.MUTED, font=("Segoe UI", 9))
        self._click_regions.append((x2 - 28, y1 + 4, x2 - 2, y1 + 30, lambda: self._toggle_panel("system")))

        bw = x2 - x1 - 30
        c_free = (st.get("drives") or [{}])[0].get("free_gb", 0)
        c_pct = (st.get("drives") or [{}])[0].get("used_pct", 0)
        rows = [
            ("Processor", f"{st.get('cpu_pct', 0)}%", st.get("cpu_pct", 0), self.PURPLE),
            ("Memory", f"{st.get('ram_pct', 0)}% · {st.get('ram_used_gb', 0):.1f}/{st.get('ram_total_gb', 0):.0f}G", st.get("ram_pct", 0), self.PURPLE),
            ("Drive C:", f"{c_free} GB free", c_pct, self.CYAN),
        ]
        yy = y1 + 40
        for lbl, val_txt, pct, col in rows:
            self.cv.create_text(x1 + 14, yy, text=lbl, fill=self.TEXT, font=("Segoe UI", 8), anchor="w")
            self.cv.create_text(x2 - 14, yy, text=val_txt, fill=self.SUB, font=("Segoe UI Semibold", 8), anchor="e")
            self._draw_segmented_bar(x1 + 14, yy + 10, bw, pct, accent=col)
            yy += 38

        self.cv.create_line(x1 + 14, y2 - 30, x2 - 14, y2 - 30, fill="#1f2542")
        self.cv.create_text(x1 + 14, y2 - 15, text=f"↓ Down {_fmt_rate(st.get('net_down_kbps', 0))}", fill=self.SUB, font=("Segoe UI", 8), anchor="w")
        self.cv.create_text(x2 - 14, y2 - 15, text=f"↑ Up {_fmt_rate(st.get('net_up_kbps', 0))}", fill=self.SUB, font=("Segoe UI", 8), anchor="e")

    def _draw_cores_panel(self, x1: float, y1: float, x2: float, y2: float, st: dict[str, Any]) -> None:
        self._chamfer_box(x1, y1, x2, y2, cut=14, fill=self.CARD_BG, outline=self.PURPLE, width=1.4)
        self.cv.create_text(x1 + 14, y1 + 18, text="PROCESSOR CORES", fill=self.SUB, font=("Segoe UI Semibold", 8), anchor="w")
        threads = st.get("threads") or len(st.get("cores") or []) or 8
        self.cv.create_text(x2 - 28, y1 + 18, text=f"{threads} threads", fill=self.MUTED, font=("Segoe UI", 8), anchor="e")

        hist: list[list[float]] = st.get("core_history") or [[10.0] * min(12, threads)]
        n_cols = min(12, len(hist[-1]) if hist[-1] else 8)
        n_rows = len(hist)
        base_x = x1 + 36
        base_y = y2 - 38
        col_dx = (x2 - x1 - 92) / max(1, n_cols)
        row_dx = 7.0
        row_dy = -10.5
        max_bar_h = 84.0

        # Isometric grid floor lines + perspective 3D load columns
        for r_idx, row_vals in enumerate(hist):
            ox = base_x + r_idx * row_dx
            oy = base_y + r_idx * row_dy
            for c_idx in range(n_cols):
                val = float(row_vals[c_idx]) if c_idx < len(row_vals) else 0.0
                bh = max(4.0, (val / 100.0) * max_bar_h)
                bx = ox + c_idx * col_dx
                bw = max(5.0, col_dx * 0.52)
                is_front = (r_idx == n_rows - 1)
                if val >= 75:
                    fill = self.GOLD if is_front else "#eab308"
                elif is_front:
                    fill = "#e879f9"
                else:
                    fill = "#7e22ce" if r_idx >= n_rows - 2 else "#4c1d95"
                self.cv.create_rectangle(
                    bx, oy - bh, bx + bw, oy,
                    fill=fill, outline="#c084fc" if is_front else "#581c87", width=0.8,
                )

        self.cv.create_text(
            x1 + 14, y2 - 14,
            text="Height is load, depth is last seconds",
            fill=self.MUTED, font=("Segoe UI", 7), anchor="w",
        )

    def _draw_voice_panel(self, x1: float, y1: float, x2: float, y2: float) -> None:
        self._chamfer_box(x1, y1, x2, y2, cut=14, fill=self.CARD_BG, outline=self.PURPLE, width=1.4)
        self.cv.create_text(x1 + 14, y1 + 18, text="VOICE ASSISTANT", fill=self.SUB, font=("Segoe UI Semibold", 8), anchor="w")
        # Voice mic orb (clickable to talk)
        ocx, ocy = x1 + 36, y1 + 56
        self.cv.create_oval(ocx - 18, ocy - 18, ocx + 18, ocy + 18, fill="#1a1536", outline=self.PURPLE, width=2, tags="hud_voice")
        self.cv.create_oval(ocx - 4, ocy - 8, ocx + 4, ocy + 2, outline=self.TEXT, width=1.6, tags="hud_voice")
        self.cv.create_arc(ocx - 6, ocy - 4, ocx + 6, ocy + 6, start=180, extent=180, style="arc", outline=self.TEXT, width=1.6, tags="hud_voice")
        self.cv.create_line(ocx, ocy + 6, ocx, ocy + 9, fill=self.TEXT, width=1.6, tags="hud_voice")
        self._click_regions.append((ocx - 20, ocy - 20, ocx + 20, ocy + 20, lambda: self._on_talk() if self._on_talk else None))

        # Status text lines
        self.cv.create_text(x1 + 14, y2 - 34, text=self._voice_state[:32], fill=self.TEXT, font=("Segoe UI Semibold", 9), anchor="w", tags="hud_voice")
        self.cv.create_text(x1 + 14, y2 - 16, text=self._voice_sub[:42], fill=self.MUTED, font=("Segoe UI", 8), anchor="w", tags="hud_voice")

    def _draw_storage_panel(self, x1: float, y1: float, x2: float, y2: float, st: dict[str, Any]) -> None:
        self._chamfer_box(x1, y1, x2, y2, cut=14, fill=self.CARD_BG, outline=self.PURPLE, width=1.4)
        drives = st.get("drives") or [{"name": "C:", "free_gb": 0, "total_gb": 100, "used_pct": 0}]
        d0 = drives[0]
        self.cv.create_text(x1 + 14, y1 + 18, text="STORAGE", fill=self.SUB, font=("Segoe UI Semibold", 8), anchor="w")
        self.cv.create_text(x2 - 28, y1 + 18, text=f"{d0['free_gb']} GB free", fill=self.MUTED, font=("Segoe UI", 8), anchor="e")
        self.cv.create_text(x2 - 14, y1 + 18, text="✕", fill=self.MUTED, font=("Segoe UI", 9))
        self._click_regions.append((x2 - 28, y1 + 4, x2 - 2, y1 + 30, lambda: self._toggle_panel("storage")))

        # Neon cylinder/prism drive tank in center
        tx = (x1 + x2) / 2.0
        tw, th = 34.0, 96.0
        ty1, ty2 = y1 + 44, y1 + 44 + th
        self.cv.create_rectangle(tx - tw / 2, ty1, tx + tw / 2, ty2, fill="#14182e", outline=self.PURPLE, width=1.5)
        fill_h = max(4.0, (d0["used_pct"] / 100.0) * th)
        self.cv.create_rectangle(tx - tw / 2 + 2, ty2 - fill_h, tx + tw / 2 - 2, ty2 - 2, fill="#9333ea", outline="")
        self.cv.create_line(tx - tw / 2 + 6, ty2 - fill_h + 3, tx - tw / 2 + 6, ty2 - 4, fill=self.PURPLE, width=2)
        self.cv.create_text(tx, ty2 + 18, text=d0["name"], fill=self.TEXT, font=("Segoe UI Semibold", 9))
        self.cv.create_text(tx, ty2 + 34, text=f"{d0['free_gb']} / {d0['total_gb']} GB", fill=self.MUTED, font=("Segoe UI", 8))

    def _draw_accounts_panel(self, x1: float, y1: float, x2: float, y2: float) -> None:
        self._chamfer_box(x1, y1, x2, y2, cut=14, fill=self.CARD_BG, outline=self.PURPLE, width=1.4)
        self.cv.create_text(x1 + 14, y1 + 18, text="ACCOUNTS & CONNECTORS", fill=self.SUB, font=("Segoe UI Semibold", 8), anchor="w")
        self.cv.create_text(x2 - 14, y1 + 18, text="✕", fill=self.MUTED, font=("Segoe UI", 9))
        self._click_regions.append((x2 - 28, y1 + 4, x2 - 2, y1 + 30, lambda: self._toggle_panel("connectors")))

        summary = self.ctrl.get_integration_status() if self.ctrl else {}
        gh_user = getattr(self.ctrl.settings, "github_user", "") if (self.ctrl and self.ctrl.settings) else ""
        gem_ok = bool(self.ctrl and self.ctrl.settings and self.ctrl.settings.gemini_api_key)

        items = [
            ("Calendar", summary.get("gcalendar", {}).get("connected", False), "Connected" if summary.get("gcalendar", {}).get("connected") else "Browser Ready", "gcalendar"),
            ("Drive", summary.get("gdrive", {}).get("connected", False), "Connected" if summary.get("gdrive", {}).get("connected") else "Browser Ready", "gdrive"),
            ("Gmail", summary.get("gmail", {}).get("connected", False), "Connected" if summary.get("gmail", {}).get("connected") else "Browser Ready", "gmail"),
            ("To Do", summary.get("ms_todo", {}).get("connected", False), "Cloud Sync" if summary.get("ms_todo", {}).get("connected") else "Local + App", "ms_todo"),
            ("GitHub", bool(gh_user), f"@{gh_user}" if gh_user else "Not set", "github"),
            ("AI Brain", gem_ok, (self.ctrl.live_model if self.ctrl else "gemini-4-live")[:14], "brain"),
        ]
        n_conn = sum(1 for _, ok, _, _ in items if ok)
        self.cv.create_text(x2 - 28, y1 + 18, text=f"{n_conn} of {len(items)} active", fill=self.MUTED, font=("Segoe UI", 8), anchor="e")

        col_w = (x2 - x1 - 36) / 2.0
        for idx, (label, ok, sub, sid) in enumerate(items):
            col = idx % 2
            row = idx // 2
            ix = x1 + 14 + col * (col_w + 8)
            iy = y1 + 42 + row * 54
            draw_round_rect(self.cv, ix, iy, ix + col_w, iy + 44, r=10, fill="#131830", outline="#2e2b59", width=1)
            self.cv.create_oval(ix + 10, iy + 14, ix + 24, iy + 28, outline=self.GREEN if ok else self.PURPLE, width=1.6)
            self.cv.create_text(ix + 32, iy + 15, text=label, fill=self.TEXT, font=("Segoe UI Semibold", 8), anchor="w")
            self.cv.create_text(ix + 32, iy + 31, text=sub, fill=self.GREEN if ok else self.MUTED, font=("Segoe UI", 7), anchor="w")

            def _click_item(s=sid):
                if s in ("gmail", "gcalendar", "gdrive", "ms_todo") and self.ctrl:
                    self.ctrl.open_integration_window(s, new_window=True)
                elif self._on_open_settings:
                    self._on_open_settings("integrations" if s != "brain" else "brain")

            self._click_regions.append((ix, iy, ix + col_w, iy + 44, _click_item))

    def _draw_eye_and_voice_only(self) -> None:
        self.cv.delete("hud_eye")
        self.cv.delete("hud_wave")
        ecx, ecy = self._orb_center()
        ang = self._eye_angle

        # Corner target brackets around Complex Siri Centerpiece Orb
        br = 128 + self._orb_hover * 6.0
        b_col = lerp_hex(self.PURPLE, self.CYAN, self._orb_hover * 0.7)
        for dx, dy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
            bx, by = ecx + dx * br, ecy + dy * br
            self.cv.create_line(bx - dx * 22, by, bx, by, bx, by - dy * 22, fill=b_col, width=1.6, tags="hud_eye")

        # Delicate outer orbital telemetry arcs framing the Siri fluid sphere
        self.cv.create_arc(ecx - 114, ecy - 114, ecx + 114, ecy + 114, start=ang, extent=70, style="arc", outline=self.PURPLE, width=1.6, tags="hud_eye")
        self.cv.create_arc(ecx - 114, ecy - 114, ecx + 114, ecy + 114, start=(ang + 180) % 360, extent=70, style="arc", outline=self.CYAN, width=1.6, tags="hud_eye")

        vs = self._voice_state.lower()
        orb_mode = "live" if ("live" in vs or "listen" in vs) else ("thinking" if ("think" in vs or "understand" in vs or "work" in vs) else "idle")
        draw_siri_orb(
            self.cv,
            ecx,
            ecy,
            radius=86.0,
            phase=self._orb_phase,
            mode=orb_mode,
            rms=self._voice_rms,
            hover=self._orb_hover,
            ripple=self._orb_ripple,
            c1=self.CYAN,
            c2=self.PURPLE,
            bg_core="#070c1e",
            tags="hud_eye",
        )

        # Reactive audio waveform inside bottom-left VOICE ASSISTANT card
        vx1, vy_mid = 94, self.h - 168
        for bi in range(22):
            bx = vx1 + bi * 9.5
            wave_h = 2.0 + self._voice_rms * 16.0 * (0.4 + 0.6 * abs(math.sin(ang * 0.15 + bi * 0.6)))
            self.cv.create_line(bx, vy_mid - wave_h, bx, vy_mid + wave_h, fill=self.CYAN if wave_h > 8 else self.PURPLE, width=2.2, capstyle="round", tags="hud_wave")

    def _dock_items(self):
        return [
            ("talk", "🎤", "Talk", False, lambda: self._on_talk() if self._on_talk else None),
            ("type", "⌨", "Type", self._type_open, self._toggle_inline_type),
            ("today", "📅", "Today", self._panel_vis["today"], lambda: self._toggle_panel("today")),
            ("system", "📈", "System", self._panel_vis["system"], lambda: self._toggle_panel("system")),
            ("storage", "💾", "Storage", self._panel_vis["storage"], lambda: self._toggle_panel("storage")),
            ("connectors", "🔗", "Connectors", self._panel_vis["connectors"], lambda: self._toggle_panel("connectors")),
            ("history", "📜", "History", False, lambda: (self.hide(), self._on_open_history() if self._on_open_history else None)),
            ("controls", "⚙", "Controls", False, lambda: (self.hide(), self._on_open_settings("brain") if self._on_open_settings else None)),
            ("close", "✕", "Close", False, self.hide),
        ]

    def _draw_bottom_dock_only(self) -> None:
        self.cv.delete("hud_dock_dyn")
        items = self._dock_items()
        n = len(items)
        step = 68.0
        dw = n * step + 34.0
        dh = 72.0
        dx1 = (self.w - dw) / 2.0
        dy1 = self.h - dh - 18.0
        dy2 = dy1 + dh
        start_x = dx1 + 17.0 + step / 2.0

        try:
            px, py = self.win.winfo_pointerx() - self.win.winfo_rootx(), self.win.winfo_pointery() - self.win.winfo_rooty()
        except Exception:
            px, py = -100, -100

        for i, (key, icon, label, active, _cb) in enumerate(items):
            bx = start_x + i * step
            by = dy1 + 27.0
            hovered = (bx - 26 <= px <= bx + 26) and (dy1 + 4 <= py <= dy2 - 4)
            cur_ht = self._dock_hover.get(key, 0.0)
            tgt_ht = 1.0 if hovered else 0.0
            ht = cur_ht + (tgt_ht - cur_ht) * 0.28
            self._dock_hover[key] = 0.0 if (not hovered and ht < 0.02) else ht

            rad = 18.0 + ht * 2.5
            fill_c = lerp_hex("#1a183b" if active else "#111428", "#2d1f54", ht)
            out_c = lerp_hex(self.TEXT if active else "#6b21a8", self.CYAN if active else self.PURPLE, ht)
            self.cv.create_oval(
                bx - rad, by - rad, bx + rad, by + rad,
                fill=fill_c, outline=out_c, width=1.8 + ht * 0.7, tags="hud_dock_dyn",
            )
            self.cv.create_text(bx, by - ht * 1.2, text=icon, fill=self.TEXT, font=("Segoe UI Emoji", 11), tags="hud_dock_dyn")
            lbl_col = lerp_hex(self.TEXT if active else self.SUB, "#ffffff", ht)
            self.cv.create_text(bx, dy1 + 56, text=label, fill=lbl_col, font=("Segoe UI Semibold", 8), tags="hud_dock_dyn")
            if active or ht > 0.15:
                bar_w = 12.0 if active else (8.0 * ht)
                bar_col = self.TEXT if active else lerp_hex("#6b21a8", self.CYAN, ht)
                self.cv.create_line(bx - bar_w, dy2 + 2, bx + bar_w, dy2 + 2, fill=bar_col, width=2.5, capstyle="round", tags="hud_dock_dyn")

    def _draw_bottom_dock(self) -> None:
        items = self._dock_items()
        n = len(items)
        step = 68.0
        dw = n * step + 34.0
        dh = 72.0
        dx1 = (self.w - dw) / 2.0
        dy1 = self.h - dh - 18.0
        dx2, dy2 = dx1 + dw, dy1 + dh

        # Outer glowing cyan side accents + translucent pill dock
        self.cv.create_line(dx1 - 12, dy1 + 14, dx1 - 12, dy2 - 14, fill=self.CYAN, width=3)
        self.cv.create_line(dx2 + 12, dy1 + 14, dx2 + 12, dy2 - 14, fill=self.CYAN, width=3)
        draw_round_rect(self.cv, dx1, dy1, dx2, dy2, r=32, fill="#0b0e1e", outline=self.PURPLE, width=1.8)

        start_x = dx1 + 17.0 + step / 2.0
        for i, (_key, _icon, _label, _active, cb) in enumerate(items):
            bx = start_x + i * step
            self._click_regions.append((bx - 26, dy1 + 4, bx + 26, dy2 - 4, cb))
        self._draw_bottom_dock_only()
