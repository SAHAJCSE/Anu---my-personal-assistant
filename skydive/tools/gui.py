"""Screen vision + reliable Windows desktop, window, browser, search & media tools."""
from __future__ import annotations

import ctypes
import io
import shutil
import subprocess
import sys
import time
import urllib.parse
import webbrowser

from . import tool
from .desktop import open_url_in_browser

_DPI_SET = False
_LAST_SCREEN: tuple[int, int, int, int] | None = None  # (screen_w, screen_h, img_w, img_h)

_SW_MAXIMIZE = 3
_SW_MINIMIZE = 6
_SW_RESTORE = 9
_WM_CLOSE = 0x0010

_KEY_ALIASES = {
    "control": "ctrl",
    "windows": "win",
    "super": "win",
    "return": "enter",
    "esc": "escape",
    "spacebar": "space",
    "pgdn": "pagedown",
    "pgup": "pageup",
    "del": "delete",
    "back": "backspace",
}

_SEARCH_URLS = {
    "google": "https://www.google.com/search?q={q}",
    "youtube": "https://www.youtube.com/results?search_query={q}",
    "spotify": "https://open.spotify.com/search/{q}",
    "github": "https://github.com/search?q={q}",
    "bing": "https://www.bing.com/search?q={q}",
    "wikipedia": "https://en.wikipedia.org/wiki/Special:Search?search={q}",
    "amazon": "https://www.amazon.in/s?k={q}",
}


def _ensure_dpi_aware() -> None:
    global _DPI_SET
    if _DPI_SET or not sys.platform.startswith("win"):
        return
    _DPI_SET = True
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _window_title(hwnd: int) -> str:
    user32 = ctypes.windll.user32
    n = user32.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value.strip()


def _active_window_title() -> str:
    if not sys.platform.startswith("win"):
        return ""
    try:
        hwnd = ctypes.windll.user32.GetForegroundWindow()
        return _window_title(hwnd) if hwnd else ""
    except Exception:
        return ""


def _list_windows() -> list[tuple[int, str]]:
    """Return visible top-level application windows as (hwnd, title), never including Anu itself."""
    if not sys.platform.startswith("win"):
        return []
    import os
    my_pid = os.getpid()
    user32 = ctypes.windll.user32
    ignore = {"anu", "program manager", "windows input experience", "msctfime ui", "default ime"}
    found: list[tuple[int, str]] = []
    EnumProc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def _cb(hwnd, _lp):
        if user32.IsWindowVisible(hwnd):
            pid = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value == my_pid:
                return True
            title = _window_title(hwnd)
            if title and title.lower() not in ignore:
                found.append((int(hwnd), title))
        return True

    user32.EnumWindows(EnumProc(_cb), 0)
    return found


def _find_window(title: str) -> tuple[int, str] | None:
    needle = (title or "").strip().lower()
    if not needle:
        return None
    user32 = ctypes.windll.user32
    if needle in ("current", "active", "this"):
        hwnd = user32.GetForegroundWindow()
        if hwnd:
            t = _window_title(hwnd)
            if t and t.lower() != "anu":
                return int(hwnd), t
        wins = _list_windows()
        return wins[0] if wins else None

    wins = _list_windows()
    exact = [w for w in wins if w[1].lower() == needle]
    if exact:
        return exact[0]
    partial = [w for w in wins if needle in w[1].lower()]
    if partial:
        return partial[0]
    return None


def _force_foreground(hwnd: int) -> None:
    """Reliably bring a window to foreground on Windows 10/11 from a background app."""
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, _SW_RESTORE)
        time.sleep(0.08)
    # Brief Alt key tap unlocks Windows foreground lock restriction
    fg = user32.GetForegroundWindow()
    cur_tid = kernel32.GetCurrentThreadId()
    fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
    tgt_tid = user32.GetWindowThreadProcessId(hwnd, None)
    try:
        if fg_tid and fg_tid != cur_tid:
            user32.AttachThreadInput(fg_tid, cur_tid, True)
        if tgt_tid and tgt_tid != cur_tid:
            user32.AttachThreadInput(tgt_tid, cur_tid, True)
        user32.keybd_event(0x12, 0, 0, 0)  # Alt down
        user32.keybd_event(0x12, 0, 2, 0)  # Alt up
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
    finally:
        if fg_tid and fg_tid != cur_tid:
            user32.AttachThreadInput(fg_tid, cur_tid, False)
        if tgt_tid and tgt_tid != cur_tid:
            user32.AttachThreadInput(tgt_tid, cur_tid, False)


def _map_coords(x: int, y: int) -> tuple[int, int]:
    """Map normalized [0..1000] (or raw image/screen) coordinates into DPI-aware physical pixels."""
    _ensure_dpi_aware()
    if _LAST_SCREEN:
        if len(_LAST_SCREEN) >= 6:
            vx, vy, sw, sh, iw, ih = _LAST_SCREEN[:6]
        else:
            vx, vy = 0, 0
            sw, sh, iw, ih = _LAST_SCREEN[:4]
    else:
        vx, vy = 0, 0
        try:
            u = ctypes.windll.user32
            sw = int(u.GetSystemMetrics(0)) or 1920
            sh = int(u.GetSystemMetrics(1)) or 1080
        except Exception:
            sw, sh = 1920, 1080
        iw, ih = 1000, 1000

    ix, iy = int(x), int(y)
    # If normalized 0..1000 was configured (iw==1000, ih==1000) but caller explicitly passed raw >1000 pixels:
    if iw == 1000 and ih == 1000 and (ix > 1000 or iy > 1000):
        sx, sy = vx + ix, vy + iy
    else:
        sx = vx + int(round(ix * sw / max(1, iw)))
        sy = vy + int(round(iy * sh / max(1, ih)))
    return max(vx + 2, min(vx + sw - 3, sx)), max(vy + 2, min(vy + sh - 3, sy))


def _norm_key(k: str) -> str:
    low = k.strip().lower()
    return _KEY_ALIASES.get(low, low)


def _normalize_scroll_clicks(clicks: int) -> int:
    """Convert small notch counts (e.g. -5) to Windows WHEEL_DELTA units (120 per notch)."""
    n = int(clicks)
    if n == 0:
        return 0
    if sys.platform.startswith("win") and abs(n) <= 20:
        return n * 120
    return n


@tool("list_open_windows", "List all currently open visible desktop windows on Windows.")
def list_open_windows(ctx) -> str:
    wins = _list_windows()
    if not wins:
        return "No visible application windows found."
    active = _active_window_title()
    lines = [f"- {t}" + (" [ACTIVE]" if t == active else "") for _, t in wins[:25]]
    return "Open windows:\n" + "\n".join(lines)


_SITE_SHORTCUTS = {
    "leetcode": "https://leetcode.com",
    "lc": "https://leetcode.com",
    "leetcode problemset": "https://leetcode.com/problemset/",
    "gfg": "https://www.geeksforgeeks.org",
    "geeksforgeeks": "https://www.geeksforgeeks.org",
    "gfg potd": "https://www.geeksforgeeks.org/problem-of-the-day",
    "github": "https://github.com",
    "youtube": "https://www.youtube.com",
    "yt": "https://www.youtube.com",
    "chatgpt": "https://chatgpt.com",
    "spotify": "https://open.spotify.com",
    "gmail": "https://mail.google.com",
    "mail": "https://mail.google.com",
    "google calendar": "https://calendar.google.com",
    "gcalendar": "https://calendar.google.com",
    "calendar": "https://calendar.google.com",
    "google drive": "https://drive.google.com",
    "gdrive": "https://drive.google.com",
    "drive": "https://drive.google.com",
    "microsoft to do": "https://to-do.live.com",
    "ms todo": "https://to-do.live.com",
    "to do": "https://to-do.live.com",
    "linkedin": "https://www.linkedin.com",
    "claude": "https://claude.ai/new",
    "ai studio": "https://aistudio.google.com/apps",
    "aistudio": "https://aistudio.google.com/apps",
    "portfolio": "https://sahaj67.vercel.app/",
    "my portfolio": "https://sahaj67.vercel.app/",
    "duwarka portfolio": "https://duwarkadev.vercel.app/",
    "duwarkadev": "https://duwarkadev.vercel.app/",
    "fintrack": "https://fintrackai-g9-fee-project.vercel.app/",
    "my rival": "https://fintrackai-g9-fee-project.vercel.app/",
    "my rival github": "https://github.com/chiragkhurana7777",
    "gemini": "https://gemini.google.com",
    "stackoverflow": "https://stackoverflow.com",
    "codeforces": "https://codeforces.com",
    "codechef": "https://www.codechef.com",
    "hackerrank": "https://www.hackerrank.com",
    "striver": "https://takeuforward.org",
    "takeuforward": "https://takeuforward.org",
    "tuf": "https://takeuforward.org",
    "instagram": "https://www.instagram.com",
    "twitter": "https://x.com",
    "x": "https://x.com",
    "reddit": "https://www.reddit.com",
    "notion": "https://www.notion.so",
    "vercel": "https://vercel.com",
    "supabase": "https://supabase.com/dashboard",
    "drive": "https://drive.google.com",
    "calendar": "https://calendar.google.com",
    "saiyara": "https://www.youtube.com/watch?v=BSJa1UytM8w&list=RDBSJa1UytM8w&start_radio=1",
    "fav": "https://www.youtube.com/watch?v=BSJa1UytM8w&list=RDBSJa1UytM8w&start_radio=1",
}


def fetch_leetcode_potd() -> tuple[str, str]:
    """Return (title, full_url) for today's LeetCode Problem of the Day."""
    try:
        import requests
        r = requests.post(
            "https://leetcode.com/graphql",
            json={"query": "{ activeDailyCodingChallengeQuestion { link question { title } } }"},
            headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"},
            timeout=4,
        )
        q = r.json()["data"]["activeDailyCodingChallengeQuestion"]
        link = str(q.get("link") or "")
        title = str(q.get("question", {}).get("title") or "LeetCode POTD")[:120]
        if not link.startswith("/") or link.startswith("//") or any(c in link for c in ("\r", "\n", "\\")):
            return "LeetCode Problemset", "https://leetcode.com/problemset/"
        return title, f"https://leetcode.com{link}"
    except Exception:
        return "LeetCode Problemset", "https://leetcode.com/problemset/"


def _draw_coord_ruler(img):
    """Draw lightweight 0..1000 normalized coordinate ticks along top/left edges so Gemini clicks accurately."""
    from PIL import ImageDraw
    draw = ImageDraw.Draw(img)
    w, h = img.size
    for val in (0, 200, 400, 600, 800, 1000):
        x = min(w - 1, int(round(val * w / 1000.0)))
        draw.line([(x, 0), (x, 12)], fill=(255, 60, 60), width=1)
        if 0 < val < 1000:
            draw.rectangle([x + 2, 1, min(w - 1, x + 32), 13], fill=(0, 0, 0))
            draw.text((x + 4, 2), str(val), fill=(255, 255, 100))
    for val in (0, 200, 400, 600, 800, 1000):
        y = min(h - 1, int(round(val * h / 1000.0)))
        draw.line([(0, y), (12, y)], fill=(255, 60, 60), width=1)
        if 0 < val < 1000:
            draw.rectangle([1, y + 2, 30, min(h - 1, y + 14)], fill=(0, 0, 0))
            draw.text((3, y + 3), str(val), fill=(255, 255, 100))
    return img


@tool("see_screen", "Capture a live screenshot with 0..1000 normalized coordinate ticks for accurate click_at clicking.")
def see_screen(ctx) -> str:
    global _LAST_SCREEN
    _ensure_dpi_aware()
    try:
        import mss
        from PIL import Image
    except ImportError as e:
        return f"ERROR: missing screen capture dependency ({e}). Run: pip install mss pillow"

    with mss.MSS() as sct:
        mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
        shot = sct.grab(mon)
        img = Image.frombytes("RGB", shot.size, shot.rgb)

    vx, vy = int(mon.get("left", 0)), int(mon.get("top", 0))
    sw, sh = img.size
    max_w = 1280
    if sw > max_w:
        nh = int(round(sh * max_w / sw))
        img = img.resize((max_w, nh), Image.Resampling.BILINEAR)
    _LAST_SCREEN = (vx, vy, sw, sh, 1000, 1000)
    img = _draw_coord_ruler(img)

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=68)
    ctx.attachments.append((buf.getvalue(), "image/jpeg"))
    active = _active_window_title() or "unknown"
    wins = ", ".join(t[:32] for _, t in _list_windows()[:8])
    return (
        f"Screenshot captured (normalized coordinate grid 0..1000 horizontally and vertically, "
        f"screen {sw}x{sh} px). ACTIVE WINDOW: '{active}'. Open windows: [{wins}]. "
        f"Pass click_at(x, y) using NORMALIZED 0..1000 coordinates (0=left/top edge, 1000=right/bottom edge)."
    )


@tool("click_at", "Move the mouse to normalized screen coordinates (x, y in 0..1000, where (0,0) is top-left and (1000,1000) is bottom-right) and click.",
      {"x": {"type": "integer"}, "y": {"type": "integer"},
       "button": {"type": "string", "enum": ["left", "right", "middle"]},
       "clicks": {"type": "integer"}}, ["x", "y"])
def click_at(ctx, x: int, y: int, button: str = "left", clicks: int = 1) -> str:
    _ensure_dpi_aware()
    from .. import mouse_engine

    sx, sy = _map_coords(x, y)
    clicks = max(1, min(3, int(clicks)))
    if not ctx.gate.confirm("gui_click", f"{button}-click at ({sx}, {sy})"):
        return "DENIED by user"
    res = mouse_engine.click(sx, sy, button=button, clicks=clicks)
    if not res.get("ok"):
        return f"ERROR: {res.get('error', 'mouse click failed')}"
    time.sleep(0.06)
    return f"Clicked {button} x{clicks} at ({res['x']}, {res['y']}) [norm {x},{y}] on '{_active_window_title()}'"


@tool("click_ui_element", "Find and physically click a visible UI element by accessible name (button, link, search box, menu item) using Windows UI Automation without needing a screenshot.",
      {"name": {"type": "string"},
       "action": {"type": "string", "enum": ["click", "double_click", "right_click", "hover"]},
       "index": {"type": "integer"}}, ["name"])
def click_ui_element(ctx, name: str, action: str = "click", index: int = 1) -> str:
    _ensure_dpi_aware()
    from .. import mouse_engine

    if not ctx.gate.confirm("gui_click", f"{action} '{name}'"):
        return "DENIED by user"
    res = mouse_engine.click_ui_element(name, action=action, index=index)
    if not res.get("ok"):
        return f"ERROR: {res.get('error', 'element not found')}"
    return f"Performed {action} on '{res.get('element', name)}' ({res.get('control_type', 'Control')}) at ({res['x']}, {res['y']})"


@tool("type_text", "Type text into the currently focused input box (optionally pressing Enter).",
      {"text": {"type": "string"}, "press_enter": {"type": "boolean"}}, ["text"])
def type_text(ctx, text: str, press_enter: bool = False) -> str:
    _ensure_dpi_aware()
    try:
        import pyautogui
    except ImportError:
        return "ERROR: pyautogui is not installed"

    preview = text if len(text) <= 40 else text[:37] + "..."
    if not ctx.gate.confirm("gui_type", f"type {preview!r}"):
        return "DENIED by user"
    if text.isascii():
        pyautogui.write(text, interval=0.01)
    else:
        try:
            import pyperclip
            old = pyperclip.paste()
            pyperclip.copy(text)
            pyautogui.hotkey("ctrl", "v")
            time.sleep(0.1)
            pyperclip.copy(old)
        except Exception:
            # Safe clipboard injection-free fallback: pass text via stdin, NEVER as -Command args!
            subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 "$t = [Console]::In.ReadToEnd(); Set-Clipboard -Value $t"],
                input=text, text=True, encoding="utf-8", check=False, timeout=10,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            pyautogui.hotkey("ctrl", "v")
    if press_enter:
        pyautogui.press("enter")
    return f"Typed {len(text)} chars" + (" + Enter" if press_enter else "")


@tool("press_key", "Press a key or hotkey combo (e.g. 'space', 'enter', 'ctrl+t', 'ctrl+w', 'ctrl+l', 'alt+tab', 'end', 'home').",
      {"keys": {"type": "string"}}, ["keys"])
def press_key(ctx, keys: str) -> str:
    _ensure_dpi_aware()
    try:
        import pyautogui
    except ImportError:
        return "ERROR: pyautogui is not installed"

    parts = [_norm_key(p) for p in keys.split("+") if p.strip()]
    if not parts:
        return "ERROR: empty keys"
    if not ctx.gate.confirm("gui_key", f"press '{keys}'"):
        return "DENIED by user"
    if len(parts) == 1:
        pyautogui.press(parts[0])
    else:
        pyautogui.hotkey(*parts)
    return f"Pressed {keys}"


@tool("scroll_screen", "Scroll up (positive clicks, e.g. 5) or down (negative clicks, e.g. -5), optionally at (x, y).",
      {"clicks": {"type": "integer"}, "x": {"type": "integer"}, "y": {"type": "integer"}}, ["clicks"])
def scroll_screen(ctx, clicks: int, x: int | None = None, y: int | None = None) -> str:
    _ensure_dpi_aware()
    try:
        import pyautogui
    except ImportError:
        return "ERROR: pyautogui is not installed"

    amount = _normalize_scroll_clicks(clicks)
    if x is not None and y is not None:
        sx, sy = _map_coords(x, y)
        pyautogui.moveTo(sx, sy, duration=0.08)
        pyautogui.scroll(amount, x=sx, y=sy)
    else:
        pyautogui.scroll(amount)
    return f"Scrolled {'up' if clicks > 0 else 'down'} ({amount} wheel units)"


@tool("media_control", "Control media playback globally (play_pause, next, previous, mute, volume_up, volume_down).",
      {"action": {"type": "string", "enum": ["play_pause", "next", "previous", "mute", "volume_up", "volume_down"]}},
      ["action"])
def media_control(ctx, action: str) -> str:
    vk_map = {
        "play_pause": 0xB3,
        "next": 0xB0,
        "previous": 0xB1,
        "mute": 0xAD,
        "volume_up": 0xAF,
        "volume_down": 0xAE,
    }
    vk = vk_map.get(action.lower())
    if not vk:
        return f"ERROR: unknown media action '{action}'"
    if not ctx.gate.confirm(f"media:{action}", f"media {action}"):
        return "DENIED by user"
    if sys.platform.startswith("win"):
        user32 = ctypes.windll.user32
        user32.keybd_event(vk, 0, 0, 0)
        user32.keybd_event(vk, 0, 2, 0)
        return f"Sent media key: {action}"
    return "ERROR: media_control is only supported on Windows"


@tool("focus_window", "Bring an open window matching title (or 'current') to the front.",
      {"title": {"type": "string"}}, ["title"])
def focus_window(ctx, title: str) -> str:
    if not sys.platform.startswith("win"):
        return "ERROR: focus_window is only supported on Windows"
    match = _find_window(title)
    if not match:
        return f"ERROR: no visible window matching '{title}'"
    hwnd, full_title = match
    if not ctx.gate.confirm("focus_window", f"focus window '{full_title}'"):
        return "DENIED by user"
    _force_foreground(hwnd)
    return f"Focused window: {full_title}"


@tool("minimize_window", "Minimize a window by title (or 'current' for active window, or 'all' to show desktop).",
      {"title": {"type": "string"}}, ["title"])
def minimize_window(ctx, title: str) -> str:
    if not sys.platform.startswith("win"):
        return "ERROR: minimize_window is only supported on Windows"
    if title.strip().lower() in ("all", "desktop", "everything"):
        if not ctx.gate.confirm("minimize_window", "minimize all windows"):
            return "DENIED by user"
        import pyautogui
        pyautogui.hotkey("win", "d")
        return "Minimized all windows (show desktop)"
    match = _find_window(title)
    if not match:
        return f"ERROR: no visible window matching '{title}'"
    hwnd, full_title = match
    if not ctx.gate.confirm("minimize_window", f"minimize '{full_title}'"):
        return "DENIED by user"
    ctypes.windll.user32.ShowWindow(hwnd, _SW_MINIMIZE)
    return f"Minimized window: {full_title}"


@tool("maximize_window", "Maximize a window by title (or 'current' for active window).",
      {"title": {"type": "string"}}, ["title"])
def maximize_window(ctx, title: str) -> str:
    if not sys.platform.startswith("win"):
        return "ERROR: maximize_window is only supported on Windows"
    match = _find_window(title)
    if not match:
        return f"ERROR: no visible window matching '{title}'"
    hwnd, full_title = match
    if not ctx.gate.confirm("maximize_window", f"maximize '{full_title}'"):
        return "DENIED by user"
    _force_foreground(hwnd)
    ctypes.windll.user32.ShowWindow(hwnd, _SW_MAXIMIZE)
    return f"Maximized window: {full_title}"


@tool("restore_window", "Restore a minimized/maximized window by title and bring it to front.",
      {"title": {"type": "string"}}, ["title"])
def restore_window(ctx, title: str) -> str:
    if not sys.platform.startswith("win"):
        return "ERROR: restore_window is only supported on Windows"
    match = _find_window(title)
    if not match:
        return f"ERROR: no visible window matching '{title}'"
    hwnd, full_title = match
    if not ctx.gate.confirm("restore_window", f"restore '{full_title}'"):
        return "DENIED by user"
    ctypes.windll.user32.ShowWindow(hwnd, _SW_RESTORE)
    _force_foreground(hwnd)
    return f"Restored window: {full_title}"


@tool("close_window", "Cleanly close an open app window by title (or 'current' for active window).",
      {"title": {"type": "string"}}, ["title"])
def close_window(ctx, title: str) -> str:
    if not sys.platform.startswith("win"):
        return "ERROR: close_window is only supported on Windows"
    needle = (title or "").strip().lower()
    if needle not in ("current", "active", "this") and len(needle) < 2:
        return f"ERROR: window title '{title}' is too short/ambiguous to close safely"
    if needle not in ("current", "active", "this"):
        wins = _list_windows()
        exact = [w for w in wins if w[1].lower() == needle]
        partial = [w for w in wins if needle in w[1].lower()]
        if not exact and len(partial) > 1:
            names = ", ".join(w[1][:30] for w in partial[:4])
            return f"ERROR: ambiguous window title '{title}' (matches: {names}) - be more specific"
    match = _find_window(title)
    if not match:
        return f"ERROR: no visible window matching '{title}'"
    hwnd, full_title = match
    if not ctx.gate.confirm("close_window", f"close window '{full_title}'"):
        return "DENIED by user"
    ctypes.windll.user32.PostMessageW(hwnd, _WM_CLOSE, 0, 0)
    return f"Closed window: {full_title}"


@tool("browser_action",
      "Perform instant browser tab, navigation, zoom & video player actions (new_tab, close_tab, reopen_tab, next_tab, prev_tab, refresh, hard_refresh, back, forward, address_bar, page_down, page_up, scroll_top, scroll_bottom, find, bookmark, history, downloads_tab, incognito, devtools, zoom_in, zoom_out, zoom_reset, fullscreen_video [f], fullscreen_browser [f11], exit_fullscreen [esc], play_pause_video [k], mute_video [m], captions_toggle [c], theater_mode [t], miniplayer [i], seek_forward [l], seek_backward [j]).",
      {"action": {"type": "string", "enum": [
          "new_tab", "close_tab", "reopen_tab", "next_tab", "prev_tab",
          "refresh", "hard_refresh", "back", "forward", "address_bar",
          "page_down", "page_up", "scroll_top", "scroll_bottom", "find",
          "bookmark", "history", "downloads_tab", "incognito", "devtools",
          "zoom_in", "zoom_out", "zoom_reset",
          "fullscreen_video", "fullscreen_browser", "exit_fullscreen",
          "play_pause_video", "mute_video", "captions_toggle", "theater_mode",
          "miniplayer", "seek_forward", "seek_backward",
      ]},
       "window": {"type": "string"}},
      ["action"])
def browser_action(ctx, action: str, window: str = "") -> str:
    _ensure_dpi_aware()
    import pyautogui

    key_map = {
        "new_tab": ("ctrl", "t"),
        "close_tab": ("ctrl", "w"),
        "reopen_tab": ("ctrl", "shift", "t"),
        "next_tab": ("ctrl", "tab"),
        "prev_tab": ("ctrl", "shift", "tab"),
        "refresh": ("f5",),
        "hard_refresh": ("ctrl", "shift", "r"),
        "back": ("alt", "left"),
        "forward": ("alt", "right"),
        "address_bar": ("ctrl", "l"),
        "page_down": ("pagedown",),
        "page_up": ("pageup",),
        "scroll_top": ("ctrl", "home"),
        "scroll_bottom": ("ctrl", "end"),
        "find": ("ctrl", "f"),
        "bookmark": ("ctrl", "d"),
        "history": ("ctrl", "h"),
        "downloads_tab": ("ctrl", "j"),
        "incognito": ("ctrl", "shift", "n"),
        "devtools": ("ctrl", "shift", "i"),
        "zoom_in": ("ctrl", "="),
        "zoom_out": ("ctrl", "-"),
        "zoom_reset": ("ctrl", "0"),
        "fullscreen_video": ("f",),
        "fullscreen_browser": ("f11",),
        "exit_fullscreen": ("escape",),
        "play_pause_video": ("k",),
        "mute_video": ("m",),
        "captions_toggle": ("c",),
        "theater_mode": ("t",),
        "miniplayer": ("i",),
        "seek_forward": ("l",),
        "seek_backward": ("j",),
    }
    combo = key_map.get(action.lower())
    if not combo:
        return f"ERROR: unknown browser action '{action}'"
    if not ctx.gate.confirm(f"browser:{action}", f"browser action '{action}'"):
        return "DENIED by user"

    target = None
    if window:
        target = _find_window(window)
    else:
        for hint in ("brave", "chrome", "edge", "firefox"):
            target = _find_window(hint)
            if target:
                break
    if target:
        _force_foreground(target[0])
        time.sleep(0.12)
    if len(combo) == 1:
        pyautogui.press(combo[0])
    else:
        pyautogui.hotkey(*combo)
    return f"Performed browser action '{action}'" + (f" on '{target[1]}'" if target else "")


@tool("open_site",
      "Open a known website or shortcut in a new Brave tab (e.g. 'leetcode', 'potd', 'leetcode potd', 'gfg', 'gfg potd', 'github', 'youtube', 'chatgpt', 'spotify', 'gmail', 'linkedin', 'striver', 'codeforces', or any domain like 'example.com').",
      {"name": {"type": "string"}, "browser": {"type": "string"}},
      ["name"])
def open_site(ctx, name: str, browser: str = "") -> str:
    raw = (name or "").strip().lower()
    if not raw:
        return "ERROR: site name is empty"
    pref = (browser or getattr(ctx.settings, "default_browser", "brave")).strip().lower()

    # Smart POTD detection: checks active window if user just says "potd"
    if raw in ("potd", "daily", "daily problem", "problem of the day", "today problem", "leetcode potd", "lc potd"):
        active = _active_window_title().lower()
        if "geeksforgeeks" in active or "gfg" in active:
            url, label = "https://www.geeksforgeeks.org/problem-of-the-day", "GeeksforGeeks POTD"
        else:
            title, url = fetch_leetcode_potd()
            label = f"LeetCode POTD: {title}"
    elif raw in _SITE_SHORTCUTS:
        url, label = _SITE_SHORTCUTS[raw], raw
    elif "." in raw and " " not in raw:
        import re as _re
        if ":" in raw.split("/", 1)[0] and not raw.startswith(("http://", "https://")):
            return f"ERROR: unsafe URL scheme in '{name}'"
        candidate = raw if raw.startswith(("http://", "https://")) else f"https://{raw}"
        parsed = urllib.parse.urlparse(candidate)
        host = (parsed.hostname or "").lower()
        if (
            parsed.scheme not in ("http", "https")
            or not host
            or not _re.fullmatch(r"[a-z0-9.-]+", host)
            or any(c in candidate for c in ("\r", "\n", "\\"))
        ):
            return f"ERROR: unsafe or invalid URL '{name}'"
        url = candidate
        label = url
    else:
        url = f"https://www.google.com/search?q={urllib.parse.quote_plus(name.strip())}"
        label = f"Google search '{name.strip()}'"

    if not ctx.gate.confirm("open_site", f"open {label} in {pref}"):
        return "DENIED by user"
    used = open_url_in_browser(url, pref)
    return f"Opened {label} ({url}) in {used}"


@tool("search_web",
      "Open a search directly in a new tab of the default browser (Brave) (site: google, youtube, spotify, github, bing, wikipedia, amazon, or chatgpt).",
      {"query": {"type": "string"},
       "site": {"type": "string", "enum": ["google", "youtube", "spotify", "github", "bing", "wikipedia", "amazon", "chatgpt"]},
       "browser": {"type": "string"}},
      ["query"])
def search_web(ctx, query: str, site: str = "google", browser: str = "") -> str:
    s = (site or "google").lower().strip()
    if s == "chatgpt":
        url = "https://chatgpt.com"
    else:
        tmpl = _SEARCH_URLS.get(s, _SEARCH_URLS["google"])
        url = tmpl.format(q=urllib.parse.quote_plus(query.strip()))
    pref = (browser or getattr(ctx.settings, "default_browser", "brave")).strip().lower()
    if not ctx.gate.confirm("search_web", f"search {s} for '{query}' in {pref}"):
        return "DENIED by user"
    used = open_url_in_browser(url, pref)
    return f"Opened {s} search for '{query}' in {used}"
