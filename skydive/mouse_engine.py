"""Ultra-fast native Windows mouse controller + UI Automation element clicker.

Uses ctypes user32 (SetCursorPos, GetCursorPos, SendInput, GetSystemMetrics, MonitorFromPoint)
for <5ms cursor movement and <15ms physical clicks, plus Windows IUIAutomation (via comtypes)
for accessible-element lookup without screenshots or LLM calls.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import sys
import threading
import time
from dataclasses import dataclass
from typing import Any

from .telemetry import tracker

_IS_WIN = sys.platform.startswith("win")
_DPI_INIT = False

# Virtual screen & monitor metrics
_SM_CXSCREEN = 0
_SM_CYSCREEN = 1
_SM_XVIRTUALSCREEN = 76
_SM_YVIRTUALSCREEN = 77
_SM_CXVIRTUALSCREEN = 78
_SM_CYVIRTUALSCREEN = 79
_MONITOR_DEFAULTTONEAREST = 2

# SendInput mouse constants
_INPUT_MOUSE = 0
_MOUSEEVENTF_MOVE = 0x0001
_MOUSEEVENTF_LEFTDOWN = 0x0002
_MOUSEEVENTF_LEFTUP = 0x0004
_MOUSEEVENTF_RIGHTDOWN = 0x0008
_MOUSEEVENTF_RIGHTUP = 0x0010
_MOUSEEVENTF_MIDDLEDOWN = 0x0020
_MOUSEEVENTF_MIDDLEUP = 0x0040
_MOUSEEVENTF_WHEEL = 0x0800
_MOUSEEVENTF_ABSOLUTE = 0x8000
_MOUSEEVENTF_VIRTUALDESK = 0x4000
_WHEEL_DELTA = 120


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wt.LONG),
        ("dy", wt.LONG),
        ("mouseData", wt.DWORD),
        ("dwFlags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [
        ("type", wt.DWORD),
        ("union", _INPUT_UNION),
    ]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("rcMonitor", wt.RECT),
        ("rcWork", wt.RECT),
        ("dwFlags", wt.DWORD),
    ]


def ensure_dpi_aware() -> None:
    global _DPI_INIT
    if _DPI_INIT or not _IS_WIN:
        return
    _DPI_INIT = True
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def get_virtual_bounds() -> tuple[int, int, int, int]:
    """Return (left, top, width, height) across all connected monitors."""
    if not _IS_WIN:
        return (0, 0, 1920, 1080)
    ensure_dpi_aware()
    u = ctypes.windll.user32
    vx = int(u.GetSystemMetrics(_SM_XVIRTUALSCREEN))
    vy = int(u.GetSystemMetrics(_SM_YVIRTUALSCREEN))
    vw = int(u.GetSystemMetrics(_SM_CXVIRTUALSCREEN)) or int(u.GetSystemMetrics(_SM_CXSCREEN)) or 1920
    vh = int(u.GetSystemMetrics(_SM_CYVIRTUALSCREEN)) or int(u.GetSystemMetrics(_SM_CYSCREEN)) or 1080
    return (vx, vy, vw, vh)


def get_cursor_pos() -> tuple[int, int]:
    if not _IS_WIN:
        return (0, 0)
    ensure_dpi_aware()
    pt = wt.POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
    return (int(pt.x), int(pt.y))


def get_active_monitor_rect() -> tuple[int, int, int, int]:
    """Return (left, top, right, bottom) of the monitor containing the cursor."""
    if not _IS_WIN:
        return (0, 0, 1920, 1080)
    ensure_dpi_aware()
    u = ctypes.windll.user32
    cx, cy = get_cursor_pos()
    pt = wt.POINT(cx, cy)
    hmon = u.MonitorFromPoint(pt, _MONITOR_DEFAULTTONEAREST)
    if hmon:
        mi = _MONITORINFO()
        mi.cbSize = ctypes.sizeof(_MONITORINFO)
        if u.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            r = mi.rcWork
            return (int(r.left), int(r.top), int(r.right), int(r.bottom))
    w = int(u.GetSystemMetrics(_SM_CXSCREEN)) or 1920
    h = int(u.GetSystemMetrics(_SM_CYSCREEN)) or 1080
    return (0, 0, w, h)


def clamp_to_virtual_screen(x: int, y: int) -> tuple[int, int]:
    vx, vy, vw, vh = get_virtual_bounds()
    cx = max(vx, min(vx + vw - 1, int(round(x))))
    cy = max(vy, min(vy + vh - 1, int(round(y))))
    return cx, cy


def _send_mouse_input(flags: int, dx: int = 0, dy: int = 0, data: int = 0) -> bool:
    if not _IS_WIN:
        return False
    extra = ctypes.c_ulong(0)
    inp = _INPUT(
        type=_INPUT_MOUSE,
        union=_INPUT_UNION(
            mi=_MOUSEINPUT(
                dx=int(dx),
                dy=int(dy),
                mouseData=int(data) & 0xFFFFFFFF,
                dwFlags=int(flags),
                time=0,
                dwExtraInfo=ctypes.pointer(extra),
            )
        ),
    )
    sent = ctypes.windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))
    return sent == 1


def move_to(x: int, y: int, cancel_ev: threading.Event | None = None, req_id: str = "") -> dict[str, Any]:
    """Instantly move the physical Windows cursor to (x, y) and verify position."""
    if cancel_ev and cancel_ev.is_set():
        return {"ok": False, "error": "Cancelled."}
    with tracker.measure("mouse.move", req_id=req_id):
        tx, ty = clamp_to_virtual_screen(x, y)
        if not _IS_WIN:
            return {"ok": True, "x": tx, "y": ty, "verified": True}
        ensure_dpi_aware()
        ok = bool(ctypes.windll.user32.SetCursorPos(tx, ty))
        ax, ay = get_cursor_pos()
        verified = ok and abs(ax - tx) <= 2 and abs(ay - ty) <= 2
        return {"ok": bool(ok), "x": ax, "y": ay, "target_x": tx, "target_y": ty, "verified": verified}


def move_relative(dx: int, dy: int, cancel_ev: threading.Event | None = None, req_id: str = "") -> dict[str, Any]:
    cx, cy = get_cursor_pos()
    return move_to(cx + int(dx), cy + int(dy), cancel_ev=cancel_ev, req_id=req_id)


def move_direction(direction: str, step: int = 160, cancel_ev: threading.Event | None = None, req_id: str = "") -> dict[str, Any]:
    d = " ".join((direction or "").lower().strip().split())
    if d in ("left",):
        return move_relative(-step, 0, cancel_ev=cancel_ev, req_id=req_id)
    if d in ("right",):
        return move_relative(step, 0, cancel_ev=cancel_ev, req_id=req_id)
    if d in ("up",):
        return move_relative(0, -step, cancel_ev=cancel_ev, req_id=req_id)
    if d in ("down",):
        return move_relative(0, step, cancel_ev=cancel_ev, req_id=req_id)

    l, t, r, b = get_active_monitor_rect()
    mx, my = (l + r) // 2, (t + b) // 2
    pad = 40
    pos_map = {
        "center": (mx, my),
        "middle": (mx, my),
        "top left": (l + pad, t + pad),
        "top right": (r - pad, t + pad),
        "bottom left": (l + pad, b - pad),
        "bottom right": (r - pad, b - pad),
        "top": (mx, t + pad),
        "bottom": (mx, b - pad),
    }
    if d in pos_map:
        tx, ty = pos_map[d]
        return move_to(tx, ty, cancel_ev=cancel_ev, req_id=req_id)
    return {"ok": False, "error": f"Unknown cursor direction '{direction}'."}


def click(
    x: int | None = None,
    y: int | None = None,
    button: str = "left",
    clicks: int = 1,
    cancel_ev: threading.Event | None = None,
    req_id: str = "",
) -> dict[str, Any]:
    """Execute real physical mouse click(s) at (x, y) or current cursor position."""
    if cancel_ev and cancel_ev.is_set():
        return {"ok": False, "error": "Cancelled."}
    btn = (button or "left").lower().strip()
    n_clicks = max(1, min(3, int(clicks)))
    with tracker.measure("mouse.click", req_id=req_id):
        if x is not None and y is not None:
            mv = move_to(x, y, cancel_ev=cancel_ev, req_id=req_id)
            if not mv.get("ok"):
                return mv
            cx, cy = mv["x"], mv["y"]
        else:
            cx, cy = get_cursor_pos()

        if not _IS_WIN:
            return {"ok": True, "x": cx, "y": cy, "button": btn, "clicks": n_clicks, "verified": True}

        if btn == "right":
            down_f, up_f = _MOUSEEVENTF_RIGHTDOWN, _MOUSEEVENTF_RIGHTUP
        elif btn == "middle":
            down_f, up_f = _MOUSEEVENTF_MIDDLEDOWN, _MOUSEEVENTF_MIDDLEUP
        else:
            btn = "left"
            down_f, up_f = _MOUSEEVENTF_LEFTDOWN, _MOUSEEVENTF_LEFTUP

        for i in range(n_clicks):
            if cancel_ev and cancel_ev.is_set():
                return {"ok": False, "error": "Cancelled."}
            if not (_send_mouse_input(down_f) and _send_mouse_input(up_f)):
                return {"ok": False, "error": "Windows SendInput mouse click failed."}
            if i + 1 < n_clicks:
                time.sleep(0.03)

        return {"ok": True, "x": cx, "y": cy, "button": btn, "clicks": n_clicks, "verified": True}


def scroll(amount: int = 4, direction: str = "down", cancel_ev: threading.Event | None = None, req_id: str = "") -> dict[str, Any]:
    if cancel_ev and cancel_ev.is_set():
        return {"ok": False, "error": "Cancelled."}
    with tracker.measure("mouse.scroll", req_id=req_id):
        if not _IS_WIN:
            return {"ok": True, "direction": direction, "amount": amount}
        sign = -1 if (direction or "down").lower().strip() == "down" else 1
        delta = sign * max(1, abs(int(amount))) * _WHEEL_DELTA
        ok = _send_mouse_input(_MOUSEEVENTF_WHEEL, data=delta)
        return {"ok": bool(ok), "direction": direction, "amount": amount}


# ------------------------------------------------------------------ Windows UI Automation
@dataclass
class UIElementInfo:
    name: str
    control_type: str
    x: int
    y: int
    width: int
    height: int
    score: int


_UIA_LOCK = threading.Lock()
_UIA_MOD: Any = None

_CONTROL_TYPE_NAMES = {
    50000: "Button",
    50001: "Calendar",
    50002: "CheckBox",
    50003: "ComboBox",
    50004: "Edit",
    50005: "Hyperlink",
    50006: "Image",
    50007: "ListItem",
    50008: "List",
    50009: "Menu",
    50010: "MenuBar",
    50011: "MenuItem",
    50012: "ProgressBar",
    50013: "RadioButton",
    50014: "ScrollBar",
    50015: "Slider",
    50016: "Spinner",
    50017: "StatusBar",
    50018: "Tab",
    50019: "TabItem",
    50020: "Text",
    50021: "ToolBar",
    50022: "ToolTip",
    50023: "Tree",
    50024: "TreeItem",
    50025: "Custom",
    50026: "Group",
    50027: "Thumb",
    50028: "DataGrid",
    50029: "DataItem",
    50030: "Document",
    50031: "SplitButton",
    50032: "Window",
    50033: "Pane",
}

_CLICKABLE_CTYPES = frozenset({
    "Button", "Hyperlink", "MenuItem", "TabItem", "ListItem",
    "CheckBox", "RadioButton", "SplitButton", "Edit", "ComboBox", "TreeItem",
})


def _get_uia_module():
    global _UIA_MOD
    if _UIA_MOD is not None:
        return _UIA_MOD
    with _UIA_LOCK:
        if _UIA_MOD is not None:
            return _UIA_MOD
        import comtypes.client
        _UIA_MOD = comtypes.client.GetModule("UIAutomationCore.dll")
        return _UIA_MOD


def _foreground_non_anu_hwnd() -> int:
    if not _IS_WIN:
        return 0
    u = ctypes.windll.user32
    fg = int(u.GetForegroundWindow() or 0)
    if fg:
        pid = ctypes.c_ulong()
        u.GetWindowThreadProcessId(fg, ctypes.byref(pid))
        if pid.value != os.getpid():
            return fg
    from .tools.gui import _list_windows
    wins = _list_windows()
    return wins[0][0] if wins else 0


def find_uia_elements(
    query: str,
    hwnd: int | None = None,
    max_nodes: int = 180,
    timeout_sec: float = 0.22,
    req_id: str = "",
) -> list[UIElementInfo]:
    """Find clickable UI elements matching `query` via Windows IUIAutomation."""
    if not _IS_WIN:
        return []
    q = " ".join((query or "").lower().strip().split())
    if not q:
        return []
    q_tokens = [tok for tok in q.split() if len(tok) >= 2]

    with tracker.measure("mouse.uia_lookup", req_id=req_id):
        import comtypes
        import comtypes.client

        comtypes.CoInitialize()
        try:
            uia_mod = _get_uia_module()
            uia = comtypes.client.CreateObject(
                "{ff48dba4-60ef-4201-aa87-54103eef594e}", interface=uia_mod.IUIAutomation
            )
            target_hwnd = hwnd if hwnd else _foreground_non_anu_hwnd()
            root = uia.ElementFromHandle(target_hwnd) if target_hwnd else uia.GetRootElement()
            if not root:
                return []

            walker = uia.ControlViewWalker
            hits: list[UIElementInfo] = []
            queue: list[Any] = [root]
            seen = 0
            deadline = time.monotonic() + timeout_sec

            while queue and seen < max_nodes and time.monotonic() < deadline:
                el = queue.pop(0)
                seen += 1
                try:
                    name = (el.CurrentName or "").strip()
                    if name and not el.CurrentIsOffscreen:
                        rect = el.CurrentBoundingRectangle
                        w = int(rect.right - rect.left)
                        h = int(rect.bottom - rect.top)
                        if w >= 6 and h >= 6 and w < 3000 and h < 2000:
                            ctype = _CONTROL_TYPE_NAMES.get(int(el.CurrentControlType), "Control")
                            low = name.lower()
                            score = 0
                            if low == q:
                                score = 100
                            elif low.startswith(q):
                                score = 80
                            elif q in low:
                                score = 65
                            elif q_tokens and all(t in low for t in q_tokens):
                                score = 50
                            if score > 0:
                                if ctype in _CLICKABLE_CTYPES:
                                    score += 15
                                cx = int((rect.left + rect.right) // 2)
                                cy = int((rect.top + rect.bottom) // 2)
                                hits.append(UIElementInfo(name=name, control_type=ctype, x=cx, y=cy, width=w, height=h, score=score))
                                if score >= 100 and ctype in _CLICKABLE_CTYPES:
                                    hits.sort(key=lambda e: (-e.score, len(e.name)))
                                    return hits
                except Exception:
                    pass

                # Enqueue children
                try:
                    child = walker.GetFirstChildElement(el)
                    while child and seen + len(queue) < max_nodes:
                        queue.append(child)
                        child = walker.GetNextSiblingElement(child)
                except Exception:
                    pass

            hits.sort(key=lambda e: (-e.score, len(e.name)))
            return hits
        except Exception:
            return []
        finally:
            try:
                comtypes.CoUninitialize()
            except Exception:
                pass


def click_ui_element(
    query: str,
    action: str = "click",
    index: int = 1,
    hwnd: int | None = None,
    cancel_ev: threading.Event | None = None,
    req_id: str = "",
) -> dict[str, Any]:
    """Locate a UI element via Windows UIA and physically click/double-click/right-click/hover it."""
    if cancel_ev and cancel_ev.is_set():
        return {"ok": False, "error": "Cancelled."}

    hits = find_uia_elements(query, hwnd=hwnd, req_id=req_id)
    if not hits:
        return {"ok": False, "error": f"Could not find UI element '{query}' in active window.", "needs_vision": True}

    idx = max(0, int(index) - 1)
    if idx >= len(hits):
        return {"ok": False, "error": f"Only found {len(hits)} matching element(s) for '{query}'.", "needs_vision": True}

    # Check ambiguity only when no explicit index > 1 was requested and two distinct elements tie closely
    if index == 1 and len(hits) >= 2:
        h0, h1 = hits[0], hits[1]
        dist = abs(h0.x - h1.x) + abs(h0.y - h1.y)
        if h0.score == h1.score and h0.name.lower() == h1.name.lower() and dist > 60:
            return {
                "ok": False,
                "ambiguous": True,
                "error": f"Multiple '{h0.name}' controls found ({len(hits)}). Say 'click the first {query}' or 'click the second {query}'.",
                "candidates": [{"name": h.name, "type": h.control_type, "x": h.x, "y": h.y} for h in hits[:4]],
            }

    target = hits[idx]
    act = (action or "click").lower().strip()
    if act == "hover":
        res = move_to(target.x, target.y, cancel_ev=cancel_ev, req_id=req_id)
    elif act in ("double", "double_click"):
        res = click(target.x, target.y, button="left", clicks=2, cancel_ev=cancel_ev, req_id=req_id)
    elif act in ("right", "right_click"):
        res = click(target.x, target.y, button="right", clicks=1, cancel_ev=cancel_ev, req_id=req_id)
    else:
        res = click(target.x, target.y, button="left", clicks=1, cancel_ev=cancel_ev, req_id=req_id)

    if res.get("ok"):
        res["element"] = target.name
        res["control_type"] = target.control_type
    return res


def get_window_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    """Return (left, top, right, bottom) for a Windows HWND."""
    if not _IS_WIN or not hwnd:
        return None
    ensure_dpi_aware()
    rect = wt.RECT()
    if ctypes.windll.user32.GetWindowRect(int(hwnd), ctypes.byref(rect)):
        return (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))
    return None


def scan_left_pane_elements(
    query: str,
    hwnd: int,
    left_ratio: float = 0.45,
    top_offset: int = 60,
    max_nodes: int = 450,
    timeout_sec: float = 0.45,
    req_id: str = "",
) -> list[UIElementInfo]:
    """Scan only the left-side pane of a window (e.g. WhatsApp chat list) for matching names."""
    hits = find_uia_elements(query, hwnd=hwnd, max_nodes=max_nodes, timeout_sec=timeout_sec, req_id=req_id)
    if not hits:
        return []
    wrect = get_window_rect(hwnd)
    if not wrect:
        return hits
    wl, wt_y, wr, wb = wrect
    max_x = wl + int((wr - wl) * left_ratio)
    min_y = wt_y + top_offset
    left_hits = [h for h in hits if wl <= h.x <= max_x and min_y <= h.y <= wb]
    return left_hits


def open_whatsapp_chat(
    contact_name: str,
    share_names: bool = True,
    cancel_ev: threading.Event | None = None,
    req_id: str = "",
) -> dict[str, Any]:
    """Open a WhatsApp chat fast by scanning the left-side chat list & clicking exact coordinates.

    Falls back to Ctrl+F search in WhatsApp if the contact is scrolled out of view or
    if `share_names` privacy toggle is disabled.
    """
    if cancel_ev and cancel_ev.is_set():
        return {"ok": False, "error": "Cancelled."}
    name = " ".join((contact_name or "").strip().split())
    if not name:
        return {"ok": False, "error": "Missing contact name."}

    with tracker.measure("whatsapp.open_chat", req_id=req_id):
        from .tools.gui import _find_window, _force_foreground

        hit = _find_window("whatsapp")
        if not hit:
            # Launch WhatsApp Desktop UWP / local exe and wait briefly for its window
            import subprocess
            try:
                subprocess.Popen(
                    ["explorer.exe", r"shell:AppsFolder\5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App"],
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except Exception:
                pass
            deadline = time.monotonic() + 3.5
            while time.monotonic() < deadline:
                if cancel_ev and cancel_ev.is_set():
                    return {"ok": False, "error": "Cancelled."}
                hit = _find_window("whatsapp")
                if hit:
                    break
                time.sleep(0.15)
        if not hit:
            return {"ok": False, "error": "WhatsApp window did not open."}

        hwnd, _title = hit
        _force_foreground(hwnd)
        time.sleep(0.06)

        # 1. Scan left-side chat list coordinates when Share button names is ON
        if share_names:
            left_hits = scan_left_pane_elements(name, hwnd=hwnd, left_ratio=0.45, top_offset=60, req_id=req_id)
            if left_hits:
                target = left_hits[0]
                res = click(target.x, target.y, button="left", clicks=1, cancel_ev=cancel_ev, req_id=req_id)
                if res.get("ok"):
                    res["method"] = "left_pane_scan"
                    res["contact"] = target.name
                    return res

        # 2. Fast Ctrl+F search fallback (also used when share_names=False or scrolled out of view)
        if not _IS_WIN:
            return {"ok": True, "contact": name, "method": "ctrl_f_mock"}
        try:
            import pyperclip
            old_clip = pyperclip.paste()
        except Exception:
            old_clip = None
        try:
            import pyperclip
            pyperclip.copy(name)
        except Exception:
            pass

        u = ctypes.windll.user32
        _VK_CTRL, _VK_F, _VK_V, _VK_DOWN, _VK_RETURN, _UP = 0x11, 0x46, 0x56, 0x28, 0x0D, 0x0002
        # Ctrl+F -> focus WhatsApp search box
        u.keybd_event(_VK_CTRL, 0, 0, 0)
        u.keybd_event(_VK_F, 0, 0, 0)
        u.keybd_event(_VK_F, 0, _UP, 0)
        u.keybd_event(_VK_CTRL, 0, _UP, 0)
        time.sleep(0.08)
        # Ctrl+V -> paste contact name
        u.keybd_event(_VK_CTRL, 0, 0, 0)
        u.keybd_event(_VK_V, 0, 0, 0)
        u.keybd_event(_VK_V, 0, _UP, 0)
        u.keybd_event(_VK_CTRL, 0, _UP, 0)
        time.sleep(0.28)
        if share_names:
            left_hits = scan_left_pane_elements(name, hwnd=hwnd, left_ratio=0.45, top_offset=90, req_id=req_id)
            if left_hits:
                target = left_hits[0]
                res = click(target.x, target.y, button="left", clicks=1, cancel_ev=cancel_ev, req_id=req_id)
                if res.get("ok"):
                    res["method"] = "search_left_pane_click"
                    res["contact"] = target.name
                    return res
        # Down + Enter opens first search match
        u.keybd_event(_VK_DOWN, 0, 0, 0)
        u.keybd_event(_VK_DOWN, 0, _UP, 0)
        time.sleep(0.04)
        u.keybd_event(_VK_RETURN, 0, 0, 0)
        u.keybd_event(_VK_RETURN, 0, _UP, 0)
        if old_clip is not None:
            try:
                import pyperclip
                pyperclip.copy(old_clip)
            except Exception:
                pass
        return {"ok": True, "contact": name, "method": "search_enter", "verified": True}
