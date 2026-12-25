"""Target-locked Windows browser tab control using in-process IUIAutomation (comtypes).

Captures the exact browser window handle (hwnd) and tab title when the user starts speaking
or submits a command, then closes THAT exact tab via UI Automation InvokePattern on its
Close button — never blindly sending Ctrl+W to whichever tab happens to be focused later.
"""
from __future__ import annotations

import ctypes
import os
import re
import sys
import time
from dataclasses import dataclass
from typing import Any

from .telemetry import tracker

_BROWSER_SUFFIXES = (
    (" - Brave", "brave"),
    (" - Google Chrome", "chrome"),
    (" - Microsoft\u200b Edge", "edge"),
    (" - Microsoft Edge", "edge"),
    (" — Mozilla Firefox", "firefox"),
    (" - Mozilla Firefox", "firefox"),
)

_UIA_ControlTypePropertyId = 30003
_UIA_TabItemControlTypeId = 50019
_UIA_ButtonControlTypeId = 50000
_UIA_InvokePatternId = 10000
_UIA_SelectionItemPatternId = 10010
_TreeScope_Children = 2
_TreeScope_Descendants = 4

_REUSE_URL_HINTS: dict[str, tuple[str, ...]] = {
    "mail.google.com": ("gmail", "inbox -", "sent mail -", "drafts -"),
    "calendar.google.com": ("google calendar",),
    "drive.google.com": ("google drive", "my drive", "shared with me"),
    "to-do.live.com": ("microsoft to do", "to do"),
    "to-do.office.com": ("microsoft to do", "to do"),
    "todo.microsoft.com": ("microsoft to do", "to do"),
}


def focus_existing_url_tab(url: str) -> dict[str, Any] | None:
    """If an existing browser tab matches a root app URL (Gmail/Calendar/Drive/ToDo), focus it instead of opening duplicates."""
    if not sys.platform.startswith("win"):
        return None
    from urllib.parse import urlparse
    parsed = urlparse((url or "").strip())
    host = (parsed.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    hints = _REUSE_URL_HINTS.get(host)
    if not hints:
        return None
    # Do not reuse if opening an explicit compose/deep view
    if parsed.query or (parsed.path and parsed.path not in ("/", "/mail/", "/mail/u/0/", "/u/0/", "/drive/my-drive")):
        return None

    user32 = ctypes.windll.user32
    my_pid = os.getpid()
    browser_wins: list[tuple[int, str, str]] = []
    EnumProc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def _cb(hwnd, _lp):
        if user32.IsWindowVisible(hwnd):
            pid = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value != my_pid:
                title = _window_title(hwnd)
                _, bname = _split_browser_title(title)
                if bname:
                    browser_wins.append((int(hwnd), title, bname))
        return True

    user32.EnumWindows(EnumProc(_cb), 0)
    if not browser_wins:
        return None

    # 1. Fast win-title check if that tab is already active in any browser window
    for hwnd, title, bname in browser_wins:
        low = title.lower()
        if any(h in low for h in hints):
            from .tools.gui import _force_foreground
            _force_foreground(hwnd)
            return {"ok": True, "browser": bname, "tab_title": title, "hwnd": hwnd}

    # 2. UIA scan across open browser TabItems (Brave / Chrome / Edge)
    for hwnd, _title, bname in browser_wins[:3]:
        if bname not in ("brave", "chrome", "edge"):
            continue
        import comtypes
        import comtypes.client
        comtypes.CoInitialize()
        try:
            uia_mod = comtypes.client.GetModule("UIAutomationCore.dll")
            uia = comtypes.client.CreateObject(
                "{ff48dba4-60ef-4201-aa87-54103eef594e}", interface=uia_mod.IUIAutomation
            )
            el = uia.ElementFromHandle(hwnd)
            if not el:
                continue
            cond = uia.CreatePropertyCondition(_UIA_ControlTypePropertyId, _UIA_TabItemControlTypeId)
            tabs = el.FindAll(_TreeScope_Descendants, cond)
            if not tabs:
                continue
            for i in range(tabs.Length):
                tab = tabs.GetElement(i)
                tname = _clean_uia_tab_name(tab.CurrentName)
                tlow = tname.lower()
                if any(h in tlow for h in hints):
                    try:
                        pat = tab.GetCurrentPattern(_UIA_SelectionItemPatternId)
                        if pat:
                            pat.QueryInterface(uia_mod.IUIAutomationSelectionItemPattern).Select()
                    except Exception:
                        pass
                    from .tools.gui import _force_foreground
                    _force_foreground(hwnd)
                    return {"ok": True, "browser": bname, "tab_title": tname, "hwnd": hwnd}
        except Exception:
            pass
        finally:
            try:
                comtypes.CoUninitialize()
            except Exception:
                pass
    return None


@dataclass(frozen=True)
class BrowserTarget:
    hwnd: int
    window_title: str
    browser: str
    tab_title: str
    captured_at: float


def _window_title(hwnd: int) -> str:
    user32 = ctypes.windll.user32
    n = user32.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value.strip()


def _split_browser_title(title: str) -> tuple[str, str]:
    """Return (clean_tab_title, browser_name) or ('', '') if not a recognized browser window."""
    for suffix, bname in _BROWSER_SUFFIXES:
        if title.endswith(suffix):
            return title[: -len(suffix)].strip(), bname
    return "", ""


def _clean_uia_tab_name(name: str) -> str:
    """Strip Chromium accessibility suffixes like ' - Audio playing - Memory usage - 443 MB'."""
    s = (name or "").strip()
    s = re.sub(r"\s*-\s*Memory usage\s*-\s*[\d.,]+\s*[KMGT]?B\s*$", "", s, flags=re.I)
    s = re.sub(r"\s*-\s*Audio (?:playing|muted)\s*$", "", s, flags=re.I)
    s = re.sub(r"\s*-\s*Part of group\s+.*$", "", s, flags=re.I)
    return s.strip()


def _find_browser_hwnd() -> tuple[int, str, str, str] | None:
    """Return (hwnd, window_title, browser, tab_title) preferring foreground, else topmost browser."""
    if not sys.platform.startswith("win"):
        return None
    user32 = ctypes.windll.user32
    my_pid = os.getpid()

    # 1. Active foreground window if it's a browser
    fg = user32.GetForegroundWindow()
    if fg:
        pid = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(fg, ctypes.byref(pid))
        if pid.value != my_pid:
            title = _window_title(fg)
            tab_t, bname = _split_browser_title(title)
            if bname:
                return int(fg), title, bname, tab_t

    # 2. Topmost visible browser window in Win32 Z-order (handles clicks on Anu's pill!)
    found: list[tuple[int, str, str, str]] = []
    EnumProc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def _cb(hwnd, _lp):
        if user32.IsWindowVisible(hwnd):
            pid = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value != my_pid:
                title = _window_title(hwnd)
                tab_t, bname = _split_browser_title(title)
                if bname:
                    found.append((int(hwnd), title, bname, tab_t))
                    return False  # stop at topmost match
        return True

    user32.EnumWindows(EnumProc(_cb), 0)
    return found[0] if found else None


def capture_active_target() -> BrowserTarget | None:
    """Snapshot the exact target browser window & active tab identity immediately (<0.3ms)."""
    hit = _find_browser_hwnd()
    if not hit:
        return None
    hwnd, win_title, bname, tab_title = hit
    return BrowserTarget(
        hwnd=hwnd,
        window_title=win_title,
        browser=bname,
        tab_title=tab_title,
        captured_at=time.monotonic(),
    )


def _match_tab_element(uia, uia_mod, hwnd: int, target_title: str):
    """Find the exact UIA TabItem matching target_title inside hwnd (never guessing when ambiguous)."""
    el = uia.ElementFromHandle(hwnd)
    if not el:
        return None
    cond = uia.CreatePropertyCondition(_UIA_ControlTypePropertyId, _UIA_TabItemControlTypeId)
    tabs = el.FindAll(_TreeScope_Descendants, cond)
    if not tabs or tabs.Length == 0:
        return None

    want = _clean_uia_tab_name(target_title).lower()
    exact = []
    partial = []
    for i in range(tabs.Length):
        tab = tabs.GetElement(i)
        name_clean = _clean_uia_tab_name(tab.CurrentName).lower()
        if not name_clean:
            continue
        if name_clean == want:
            exact.append(tab)
        elif want and min(len(want), len(name_clean)) >= 24 and (
            name_clean.startswith(want[:32]) or want.startswith(name_clean[:32])
        ):
            partial.append(tab)

    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        return exact[0]  # identical duplicate title in same window
    if len(partial) == 1:
        return partial[0]
    return None


def _invoke_tab_close_button(uia, uia_mod, tab_el) -> bool:
    bcond = uia.CreatePropertyCondition(_UIA_ControlTypePropertyId, _UIA_ButtonControlTypeId)
    btns = tab_el.FindAll(_TreeScope_Children, bcond)
    if not btns:
        return False
    for i in range(btns.Length):
        b = btns.GetElement(i)
        bname = (b.CurrentName or "").strip().lower()
        if "close" in bname:
            pat = b.GetCurrentPattern(_UIA_InvokePatternId)
            if pat:
                inv = pat.QueryInterface(uia_mod.IUIAutomationInvokePattern)
                inv.Invoke()
                return True
    return False


def close_captured_tab(target: BrowserTarget | None = None, req_id: str = "") -> dict[str, Any]:
    """Close ONLY the originally captured browser tab. Never blindly sends Ctrl+W to a new tab."""
    if not sys.platform.startswith("win"):
        return {"ok": False, "error": "Tab control is only supported on Windows."}

    with tracker.measure("tab.close_targeted", req_id=req_id):
        tgt = target or capture_active_target()
        if tgt is None:
            return {"ok": False, "error": "No browser window found to close a tab from."}
        if not ctypes.windll.user32.IsWindow(tgt.hwnd):
            return {"ok": False, "error": "That browser window is already closed."}

        # 1. Preferred: exact UI Automation tab match + Invoke Close button (works even if user switched tabs!)
        uia_err = ""
        if tgt.browser in ("brave", "chrome", "edge"):
            import comtypes
            import comtypes.client
            comtypes.CoInitialize()
            try:
                uia_mod = comtypes.client.GetModule("UIAutomationCore.dll")
                uia = comtypes.client.CreateObject(
                    "{ff48dba4-60ef-4201-aa87-54103eef594e}", interface=uia_mod.IUIAutomation
                )
                tab_el = _match_tab_element(uia, uia_mod, tgt.hwnd, tgt.tab_title)
                if tab_el is not None:
                    if _invoke_tab_close_button(uia, uia_mod, tab_el):
                        return {
                            "ok": True,
                            "method": "uia_exact",
                            "browser": tgt.browser,
                            "tab_title": tgt.tab_title,
                            "hwnd": tgt.hwnd,
                        }
                    uia_err = "Close button not exposed on tab element"
                else:
                    uia_err = f"Original tab '{tgt.tab_title[:40]}' not found in window"
            except Exception as e:
                uia_err = f"{type(e).__name__}: {e}"
            finally:
                try:
                    comtypes.CoUninitialize()
                except Exception:
                    pass

        # 2. Safe fallback: Ctrl+W ONLY if the exact same hwnd STILL has the exact same active tab title!
        cur_title = _window_title(tgt.hwnd)
        cur_tab, _ = _split_browser_title(cur_title)
        if _clean_uia_tab_name(cur_tab).lower() == _clean_uia_tab_name(tgt.tab_title).lower():
            from .tools.gui import _force_foreground
            import pyautogui
            _force_foreground(tgt.hwnd)
            time.sleep(0.05)
            # Re-verify one final time right before keystroke
            cur_tab2, _ = _split_browser_title(_window_title(tgt.hwnd))
            if _clean_uia_tab_name(cur_tab2).lower() == _clean_uia_tab_name(tgt.tab_title).lower():
                pyautogui.hotkey("ctrl", "w")
                return {
                    "ok": True,
                    "method": "verified_ctrl_w",
                    "browser": tgt.browser,
                    "tab_title": tgt.tab_title,
                    "hwnd": tgt.hwnd,
                }

        # 3. Refuse to close a different tab!
        return {
            "ok": False,
            "error": (
                f"Active tab changed before closing (expected '{tgt.tab_title[:36]}'). "
                "Did not close another tab — please say 'close this tab' again."
            ),
            "detail": uia_err,
        }


_VIDEO_SITES = ("youtube", "netflix", "hotstar", "prime video", "twitch", "vimeo", "jiocinema", "sony liv", "mx player", "dailymotion")


def is_video_tab(target: BrowserTarget | None) -> bool:
    if not target:
        return False
    low = (target.tab_title or "").lower()
    return any(s in low for s in _VIDEO_SITES)


def browser_tab_shortcut(action: str, target: BrowserTarget | None = None, req_id: str = "") -> dict[str, Any]:
    """Run safe instant browser tab, navigation & video shortcuts on the target hwnd."""
    if not sys.platform.startswith("win"):
        return {"ok": False, "error": "Tab control is only supported on Windows."}
    combos = {
        "new_tab": ("ctrl", "t"),
        "reopen_tab": ("ctrl", "shift", "t"),
        "next_tab": ("ctrl", "tab"),
        "prev_tab": ("ctrl", "shift", "tab"),
        "refresh": ("f5",),
        "hard_refresh": ("ctrl", "shift", "r"),
        "back": ("alt", "left"),
        "forward": ("alt", "right"),
        "address_bar": ("ctrl", "l"),
        "find": ("ctrl", "f"),
        "bookmark": ("ctrl", "d"),
        "history": ("ctrl", "h"),
        "downloads_tab": ("ctrl", "j"),
        "incognito": ("ctrl", "shift", "n"),
        "devtools": ("ctrl", "shift", "i"),
        "zoom_in": ("ctrl", "="),
        "zoom_out": ("ctrl", "-"),
        "zoom_reset": ("ctrl", "0"),
        "page_down": ("pagedown",),
        "page_up": ("pageup",),
        "scroll_top": ("ctrl", "home"),
        "scroll_bottom": ("ctrl", "end"),
        # Video & Fullscreen controls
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
    with tracker.measure(f"tab.{action}", req_id=req_id):
        tgt = target or capture_active_target()
        if tgt is None:
            return {"ok": False, "error": "No open browser window found."}
        eff_action = action
        if action == "fullscreen_auto":
            eff_action = "fullscreen_video" if is_video_tab(tgt) else "fullscreen_browser"
        combo = combos.get(eff_action)
        if not combo:
            return {"ok": False, "error": f"Unknown tab action '{action}'."}
        from .tools.gui import _force_foreground
        import pyautogui
        _force_foreground(tgt.hwnd)
        time.sleep(0.05)
        if len(combo) == 1:
            pyautogui.press(combo[0])
        else:
            pyautogui.hotkey(*combo)
        return {"ok": True, "action": eff_action, "browser": tgt.browser, "hwnd": tgt.hwnd}
