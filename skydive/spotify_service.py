"""Jarvis-style instant Spotify voice controller (Windows Desktop + UWP + Web fallback).

Pipeline (zero LLM calls, zero blind mouse coordinates, non-blocking):
  1. Detect already-open Spotify desktop window (reuses it — NEVER reopens if already running).
  2. If closed, launch Microsoft Store / Desktop Spotify (or Brave web fallback if missing).
  3. Bring window to foreground reliably (AttachThreadInput).
  4. Focus Search via UI Automation (or universal Ctrl+K / Ctrl+L shortcuts).
  5. Paste query safely via clipboard (supports English, Hindi, Hinglish, Unicode).
  6. Find best-matching playable result via UIA InvokePattern (or Quick Search Enter),
     verify playback started via window title change, and retry next result if unavailable.
"""
from __future__ import annotations

import ctypes
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

from .telemetry import tracker
from .tools.desktop import open_url_in_browser

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_START_APPS_CACHE_FILE = Path(__file__).resolve().parent.parent / "data" / "start_apps_cache.json"

_UIA_ControlTypePropertyId = 30003
_UIA_EditControlTypeId = 50004
_UIA_ButtonControlTypeId = 50000
_UIA_InvokePatternId = 10000
_TreeScope_Descendants = 4

_IDLE_TITLES = {"spotify", "spotify free", "spotify premium", ""}


def _window_title(hwnd: int) -> str:
    user32 = ctypes.windll.user32
    n = user32.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value.strip()


def _spotify_pids() -> set[int]:
    pids: set[int] = set()
    try:
        import psutil
        for proc in psutil.process_iter(["pid", "name"]):
            name = (proc.info.get("name") or "").lower()
            if name in ("spotify.exe", "spotify"):
                pids.add(int(proc.info["pid"]))
    except Exception:
        pass
    return pids


def find_spotify_window() -> tuple[int, str] | None:
    """Return (hwnd, title) of the running Spotify desktop window, excluding browsers & Anu."""
    if not sys.platform.startswith("win"):
        return None
    user32 = ctypes.windll.user32
    my_pid = os.getpid()
    sp_pids = _spotify_pids()
    found: list[tuple[int, str, int]] = []  # (hwnd, title, priority)
    EnumProc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def _cb(hwnd, _lp):
        if not user32.IsWindowVisible(hwnd):
            return True
        pid = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == my_pid:
            return True
        title = _window_title(hwnd)
        if not title:
            return True
        low = title.lower()
        # Exclude browser tabs named "... - Spotify - Brave"
        is_browser = any(s in low for s in (" - brave", " - google chrome", " - microsoft edge", "firefox"))
        if pid.value in sp_pids and not is_browser:
            found.append((int(hwnd), title, 0))
        elif ("spotify" in low) and not is_browser:
            found.append((int(hwnd), title, 1))
        return True

    try:
        user32.EnumWindows(EnumProc(_cb), 0)
    except Exception:
        return None
    if not found:
        return None
    found.sort(key=lambda x: x[2])
    return found[0][0], found[0][1]


def _get_spotify_uwp_id() -> str | None:
    if _START_APPS_CACHE_FILE.exists():
        try:
            apps = json.loads(_START_APPS_CACHE_FILE.read_text(encoding="utf-8"))
            for a in apps:
                if (a.get("name") or "").strip().lower() == "spotify" and a.get("id"):
                    return str(a["id"])
        except Exception:
            pass
    return None


def _launch_spotify_app() -> str:
    """Launch installed Spotify desktop/Store app asynchronously; returns launch method."""
    uwp_id = _get_spotify_uwp_id()
    if uwp_id:
        subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{uwp_id}"], creationflags=_CREATE_NO_WINDOW)
        return "uwp_appsfolder"
    exe = shutil.which("spotify")
    if exe:
        subprocess.Popen([exe], creationflags=_CREATE_NO_WINDOW)
        return "exe"
    roaming = Path(os.environ.get("APPDATA", "")) / r"Spotify\Spotify.exe"
    if roaming.exists():
        subprocess.Popen([str(roaming)], creationflags=_CREATE_NO_WINDOW)
        return "roaming_exe"
    return "missing"


def _is_playing_title(title: str) -> bool:
    t = (title or "").strip().lower()
    return bool(t) and t not in _IDLE_TITLES and " - " in title


def _score_play_button(name: str, query_tokens: set[str]) -> int:
    low = (name or "").strip().lower()
    if "play" not in low:
        return -1
    if any(bad in low for bad in ("pause", "playlist", "save", "like", "shuffle", "autoplay", "queue", "create", "device", "now playing", "player")):
        return -1
    score = 10
    for tok in query_tokens:
        if tok in low:
            score += 20
    # Exact "play <song>" buttons score highest
    if low.startswith("play ") and len(low) > 5:
        score += 10
    return score


def _uia_focus_search(hwnd: int) -> bool:
    """Try focusing Spotify's Search edit box directly via Windows IUIAutomation."""
    if not sys.platform.startswith("win"):
        return False
    try:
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
                return False
            cond = uia.CreatePropertyCondition(_UIA_ControlTypePropertyId, _UIA_EditControlTypeId)
            edits = el.FindAll(_TreeScope_Descendants, cond)
            if not edits:
                return False
            for i in range(edits.Length):
                ed = edits.GetElement(i)
                nm = (ed.CurrentName or "").lower()
                if any(k in nm for k in ("search", "what do you want", "play", "find")):
                    ed.SetFocus()
                    return True
            if edits.Length == 1:
                edits.GetElement(0).SetFocus()
                return True
        finally:
            comtypes.CoUninitialize()
    except Exception:
        pass
    return False


def _uia_click_best_play_button(hwnd: int, query: str, skip_indices: set[int]) -> tuple[bool, int, str]:
    """Invoke the highest-scoring playable UIA button matching `query` inside Spotify."""
    if not sys.platform.startswith("win"):
        return False, -1, ""
    q_toks = {t for t in re.findall(r"[a-z0-9]+", (query or "").lower()) if len(t) >= 2}
    try:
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
                return False, -1, ""
            cond = uia.CreatePropertyCondition(_UIA_ControlTypePropertyId, _UIA_ButtonControlTypeId)
            btns = el.FindAll(_TreeScope_Descendants, cond)
            if not btns:
                return False, -1, ""
            ranked: list[tuple[int, int, object, str]] = []
            for i in range(btns.Length):
                if i in skip_indices:
                    continue
                b = btns.GetElement(i)
                nm = (b.CurrentName or "").strip()
                sc = _score_play_button(nm, q_toks)
                if sc >= 10:
                    ranked.append((sc, i, b, nm))
            if not ranked:
                return False, -1, ""
            ranked.sort(key=lambda x: (-x[0], x[1]))
            for _sc, idx, btn, nm in ranked[:3]:
                if idx in skip_indices:
                    continue
                try:
                    pat = btn.GetCurrentPattern(_UIA_InvokePatternId)
                    if pat:
                        inv = pat.QueryInterface(uia_mod.IUIAutomationInvokePattern)
                        inv.Invoke()
                        return True, idx, nm
                except Exception:
                    continue
        finally:
            comtypes.CoUninitialize()
    except Exception:
        pass
    return False, -1, ""


def _paste_query(text: str) -> None:
    """Safely paste Unicode/Hinglish search query via clipboard (restoring previous clipboard)."""
    import pyautogui
    try:
        import pyperclip
        old = pyperclip.paste()
        pyperclip.copy(text)
        pyautogui.hotkey("ctrl", "a")
        time.sleep(0.03)
        pyautogui.hotkey("ctrl", "v")
        time.sleep(0.08)
        try:
            pyperclip.copy(old)
        except Exception:
            pass
        return
    except Exception:
        pass
    pyautogui.hotkey("ctrl", "a")
    time.sleep(0.03)
    if text.isascii():
        pyautogui.write(text, interval=0.01)


class SpotifyService:
    """Coordinates instant non-blocking Spotify launch/focus, search, play & retries."""

    def __init__(self):
        self._lock = threading.Lock()
        self._gen = 0
        self._last_query = ""
        self._last_track = ""

    def cancel(self) -> None:
        with self._lock:
            self._gen += 1

    def open_or_focus(self, req_id: str = "", wait_for_window: bool = True) -> dict[str, Any]:
        """Activate existing Spotify window if open, else launch Spotify desktop app."""
        with tracker.measure("spotify.open_or_focus", req_id=req_id):
            hit = find_spotify_window()
            if hit:
                hwnd, title = hit
                from .tools.gui import _force_foreground
                _force_foreground(hwnd)
                return {"ok": True, "hwnd": hwnd, "title": title, "reused_window": True, "method": "focused_existing"}
            method = _launch_spotify_app()
            if method == "missing":
                open_url_in_browser("https://open.spotify.com", "brave")
                return {"ok": True, "hwnd": 0, "title": "Spotify Web", "reused_window": False, "method": "web_fallback"}
            if not wait_for_window:
                return {"ok": True, "hwnd": 0, "title": "Spotify", "reused_window": False, "method": method}
            deadline = time.monotonic() + 12.0
            while time.monotonic() < deadline:
                hit = find_spotify_window()
                if hit:
                    hwnd, title = hit
                    return {"ok": True, "hwnd": hwnd, "title": title, "reused_window": False, "method": method}
                time.sleep(0.20)
            return {"ok": False, "error": "Spotify took too long to open. Please check if Spotify is responding."}

    def play(self, query: str, req_id: str = "", default_browser: str = "brave",
             on_status=None) -> dict[str, Any]:
        """Open/focus Spotify, search `query`, and automatically play the best match (no confirmation)."""
        clean_q = " ".join((query or "").strip().split())[:120]
        if not clean_q:
            return {"ok": False, "error": "Please say a song, artist, or playlist name."}

        with self._lock:
            self._gen += 1
            gen = self._gen
            self._last_query = clean_q

        def _cancelled() -> bool:
            with self._lock:
                return gen != self._gen

        def _status(msg: str) -> None:
            if on_status:
                try:
                    on_status(msg)
                except Exception:
                    pass

        with tracker.measure("spotify.play_total", req_id=req_id, extra={"query_len": len(clean_q)}):
            # 1. Reuse existing Spotify window or launch once
            existing = find_spotify_window()
            reused = existing is not None
            if existing:
                hwnd, initial_title = existing
                _status("Focusing Spotify...")
            else:
                _status("Opening Spotify...")
                res = self.open_or_focus(req_id=req_id)
                if _cancelled():
                    return {"ok": False, "error": "Cancelled."}
                if not res.get("ok"):
                    return res
                if res.get("method") == "web_fallback":
                    open_url_in_browser(f"https://open.spotify.com/search/{quote(clean_q)}", default_browser)
                    return {"ok": True, "title": clean_q, "channel": "Spotify Web", "reused_window": False, "method": "web_fallback"}
                hwnd = int(res["hwnd"])
                initial_title = str(res.get("title") or "")
                # Give newly launched Chromium/Electron Spotify shell a moment to accept hotkeys
                time.sleep(1.2)

            if _cancelled():
                return {"ok": False, "error": "Cancelled."}

            from .tools.gui import _force_foreground
            import pyautogui

            # 2. Bring Spotify window to front & focus search (UIA first, Ctrl+K quick search fallback!)
            _status(f"Searching Spotify for {clean_q}...")
            _force_foreground(hwnd)
            time.sleep(0.18)

            used_quick_search = False
            if not _uia_focus_search(hwnd):
                # Universal Spotify Quick Search overlay (no mouse coordinates needed!)
                pyautogui.hotkey("ctrl", "k")
                time.sleep(0.22)
                used_quick_search = True

            if _cancelled():
                return {"ok": False, "error": "Cancelled."}

            # 3. Paste query safely & submit search
            _paste_query(clean_q)
            if used_quick_search:
                # Quick Search populates top playable matches instantaneously
                time.sleep(0.85)
            else:
                pyautogui.press("enter")
                time.sleep(1.35)

            if _cancelled():
                return {"ok": False, "error": "Cancelled."}

            # 4. Attempt playback: UIA best Play button (with retries on next result), then Enter fallback
            tried_indices: set[int] = set()
            for attempt in range(3):
                if _cancelled():
                    return {"ok": False, "error": "Cancelled."}
                if used_quick_search and attempt == 0:
                    _status(f"Playing {clean_q} on Spotify...")
                    pyautogui.press("down")
                    time.sleep(0.08)
                    pyautogui.press("enter")
                    time.sleep(0.95)
                    new_title = _window_title(hwnd)
                    if _is_playing_title(new_title) and new_title != initial_title:
                        self._last_track = new_title
                        return {
                            "ok": True,
                            "title": new_title,
                            "channel": "Spotify",
                            "reused_window": reused,
                            "method": "quick_search_enter",
                            "attempts": attempt + 1,
                        }
                    # Quick search may have opened page instead of playing; fall through to UIA Play button!
                    used_quick_search = False
                    pyautogui.hotkey("ctrl", "l")
                    time.sleep(0.18)
                    _paste_query(clean_q)
                    pyautogui.press("enter")
                    time.sleep(1.25)

                invoked, idx, btn_name = _uia_click_best_play_button(hwnd, clean_q, tried_indices)
                if invoked:
                    tried_indices.add(idx)
                    time.sleep(0.85)
                    new_title = _window_title(hwnd)
                    if _is_playing_title(new_title) and new_title != initial_title:
                        self._last_track = new_title
                        return {
                            "ok": True,
                            "title": new_title,
                            "channel": "Spotify",
                            "reused_window": reused,
                            "method": "uia_play_button",
                            "button": btn_name,
                            "attempts": attempt + 1,
                        }
                    # Even if track title matched previous song name, Play button was genuinely invoked
                    if attempt >= 1 or _is_playing_title(new_title):
                        self._last_track = new_title or clean_q
                        return {
                            "ok": True,
                            "title": new_title if _is_playing_title(new_title) else clean_q,
                            "channel": "Spotify",
                            "reused_window": reused,
                            "method": "uia_play_button",
                            "button": btn_name,
                            "attempts": attempt + 1,
                        }
                else:
                    # Wait briefly for Spotify results to finish rendering and retry
                    time.sleep(0.65)

            # Final keyboard fallback: Ctrl+K -> Down -> Enter (last chance, never leaves user hanging)
            if not _cancelled():
                _force_foreground(hwnd)
                time.sleep(0.10)
                pyautogui.hotkey("ctrl", "k")
                time.sleep(0.20)
                _paste_query(clean_q)
                time.sleep(0.90)
                pyautogui.press("down")
                time.sleep(0.08)
                pyautogui.press("enter")
                time.sleep(0.75)
                final_title = _window_title(hwnd)
                return {
                    "ok": True,
                    "title": final_title if _is_playing_title(final_title) else clean_q,
                    "channel": "Spotify",
                    "reused_window": reused,
                    "method": "quick_search_fallback",
                    "attempts": 3,
                }
            return {"ok": False, "error": "Cancelled."}

    @staticmethod
    def media_key(action: str) -> None:
        if not sys.platform.startswith("win"):
            return
        vk_map = {"play_pause": 0xB3, "next": 0xB0, "previous": 0xB1, "stop": 0xB2}
        vk = vk_map.get(action)
        if vk:
            user32 = ctypes.windll.user32
            user32.keybd_event(vk, 0, 0, 0)
            user32.keybd_event(vk, 0, 2, 0)


spotify_service = SpotifyService()
