"""ANU 2.0 Reusable WhatsApp Desktop Automation Skill.

Supports:
- Launching & waiting for WhatsApp Desktop
- Searching chats/messages ("Search or start a new chat")
- Contact disambiguation & chat open verification
- Authorization-gated message sending ("Type a message")
- Authorization-gated voice & video calling
"""
from __future__ import annotations

import ctypes
import subprocess
import sys
import threading
import time
from typing import Any

from . import mouse_engine
from .computer_use import WindowManager
from .telemetry import tracker

_IS_WIN = sys.platform.startswith("win")
_WA_APP_ID = r"shell:AppsFolder\5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App"


class WhatsAppSkill:
    """High-reliability WhatsApp Desktop automation with explicit send/call authorization."""

    def __init__(self, windows: WindowManager | None = None):
        self.windows = windows or WindowManager()

    def ensure_ready(self, cancel_ev: threading.Event | None = None) -> tuple[int, str]:
        if cancel_ev and cancel_ev.is_set():
            return 0, "Cancelled."
        hit = self.windows.find_window("whatsapp")
        if not hit and _IS_WIN:
            try:
                subprocess.Popen(
                    ["explorer.exe", _WA_APP_ID],
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except Exception:
                pass
            hit = self.windows.wait_for_window("whatsapp", timeout_sec=4.0, cancel_ev=cancel_ev)
        if not hit:
            return 0, "WhatsApp window did not open."
        hwnd, _title = hit
        self.windows.focus_window(hwnd)
        time.sleep(0.06)
        return hwnd, ""

    @staticmethod
    def _paste_text(text: str) -> None:
        if not _IS_WIN:
            return
        try:
            import pyperclip
            pyperclip.copy(text)
            u = ctypes.windll.user32
            _VK_CTRL, _VK_V, _UP = 0x11, 0x56, 0x0002
            u.keybd_event(_VK_CTRL, 0, 0, 0)
            u.keybd_event(_VK_V, 0, 0, 0)
            u.keybd_event(_VK_V, 0, _UP, 0)
            u.keybd_event(_VK_CTRL, 0, _UP, 0)
            return
        except Exception:
            pass
        import pyautogui
        pyautogui.write(text, interval=0.005)

    @staticmethod
    def _press_key(vk: int) -> None:
        if not _IS_WIN:
            return
        u = ctypes.windll.user32
        u.keybd_event(vk, 0, 0, 0)
        u.keybd_event(vk, 0, 0x0002, 0)

    def search_chats(self, query: str, share_names: bool = True,
                     cancel_ev: threading.Event | None = None) -> dict[str, Any]:
        """Focus 'Search or start a new chat', enter query, and list matching left-pane chats."""
        q = " ".join((query or "").strip().split())
        if not q:
            return {"ok": False, "error": "Missing search query."}
        with tracker.measure("whatsapp.search"):
            hwnd, err = self.ensure_ready(cancel_ev=cancel_ev)
            if not hwnd:
                return {"ok": False, "error": err}
            if not _IS_WIN:
                return {"ok": True, "query": q, "matches": [q]}

            # Prefer clicking the accessible 'Search or start a new chat' box, else Ctrl+F
            search_res = mouse_engine.click_ui_element(
                "Search or start a new chat", hwnd=hwnd, cancel_ev=cancel_ev
            )
            if not search_res.get("ok"):
                u = ctypes.windll.user32
                u.keybd_event(0x11, 0, 0, 0)
                u.keybd_event(0x46, 0, 0, 0)
                u.keybd_event(0x46, 0, 0x0002, 0)
                u.keybd_event(0x11, 0, 0x0002, 0)
            time.sleep(0.08)
            # Clear existing search text (Ctrl+A) and paste new query
            u = ctypes.windll.user32
            u.keybd_event(0x11, 0, 0, 0)
            u.keybd_event(0x41, 0, 0, 0)
            u.keybd_event(0x41, 0, 0x0002, 0)
            u.keybd_event(0x11, 0, 0x0002, 0)
            time.sleep(0.03)
            self._paste_text(q)
            time.sleep(0.28)

            matches = []
            if share_names:
                hits = mouse_engine.scan_left_pane_elements(q, hwnd=hwnd, left_ratio=0.45, top_offset=90)
                matches = [{"name": h.name, "x": h.x, "y": h.y, "score": h.score} for h in hits[:5]]
            return {"ok": True, "query": q, "matches": matches}

    def open_chat(self, contact: str, share_names: bool = True, disambiguate: bool = True,
                  cancel_ev: threading.Event | None = None) -> dict[str, Any]:
        """Open a contact's WhatsApp chat with disambiguation and header verification."""
        name = " ".join((contact or "").strip().split())
        if not name:
            return {"ok": False, "error": "Missing contact name."}

        if share_names and disambiguate and _IS_WIN:
            hwnd, err = self.ensure_ready(cancel_ev=cancel_ev)
            if not hwnd:
                return {"ok": False, "error": err}
            hits = mouse_engine.scan_left_pane_elements(name, hwnd=hwnd, left_ratio=0.45, top_offset=60)
            distinct = []
            seen_low = set()
            for h in hits:
                low = h.name.lower().strip()
                if low not in seen_low and h.score >= 50:
                    seen_low.add(low)
                    distinct.append(h)
            if len(distinct) > 1 and distinct[0].score < 100 and (distinct[0].score - distinct[1].score) <= 10:
                return {
                    "ok": False,
                    "needs_disambiguation": True,
                    "candidates": [d.name for d in distinct[:4]],
                    "error": f"Multiple contacts match '{name}': {', '.join(d.name for d in distinct[:4])}. Which one?",
                }

        res = mouse_engine.open_whatsapp_chat(name, share_names=share_names, cancel_ev=cancel_ev)
        if res.get("ok") and _IS_WIN and share_names:
            # Verify chat header reflects target contact
            hwnd_hit = self.windows.find_window("whatsapp")
            if hwnd_hit:
                header_hits = mouse_engine.find_uia_elements(name, hwnd=hwnd_hit[0], max_nodes=120, timeout_sec=0.18)
                res["verified"] = bool(header_hits)
        return res

    def send_message(self, contact: str, message: str, *, approved: bool = False,
                     share_names: bool = True, cancel_ev: threading.Event | None = None) -> dict[str, Any]:
        """Compose and optionally send a WhatsApp message. NEVER sends unless approved=True."""
        who = " ".join((contact or "").strip().split())
        msg = (message or "").strip()
        if not who or not msg:
            return {"ok": False, "error": "Both contact and message are required."}
        if not approved:
            return {
                "ok": False,
                "needs_approval": True,
                "action": "whatsapp_send",
                "contact": who,
                "message": msg,
                "error": f"Confirm sending WhatsApp message to {who}: \"{msg}\"",
            }

        chat_res = self.open_chat(who, share_names=share_names, disambiguate=True, cancel_ev=cancel_ev)
        if not chat_res.get("ok"):
            return chat_res

        if not _IS_WIN:
            return {"ok": True, "contact": who, "message": msg, "sent": True}

        hwnd_hit = self.windows.find_window("whatsapp")
        hwnd = hwnd_hit[0] if hwnd_hit else None
        # Focus 'Type a message' box via UIA
        box_res = mouse_engine.click_ui_element("Type a message", hwnd=hwnd, cancel_ev=cancel_ev)
        if not box_res.get("ok") and hwnd:
            # Click right-pane bottom message input area safely
            rect = mouse_engine._get_window_rect(hwnd)
            if rect:
                l, t, r, b = rect
                mouse_engine.click(int(l + (r - l) * 0.68), max(t + 60, b - 42), cancel_ev=cancel_ev)
        time.sleep(0.06)
        self._paste_text(msg)
        time.sleep(0.05)
        self._press_key(0x0D)  # Enter to send
        return {"ok": True, "contact": who, "message": msg, "sent": True, "verified": chat_res.get("verified", True)}

    def start_call(self, contact: str, *, video: bool = False, approved: bool = False,
                   share_names: bool = True, cancel_ev: threading.Event | None = None) -> dict[str, Any]:
        """Initiate a WhatsApp voice or video call. NEVER calls unless approved=True."""
        who = " ".join((contact or "").strip().split())
        if not who:
            return {"ok": False, "error": "Missing contact name."}
        call_kind = "video call" if video else "voice call"
        if not approved:
            return {
                "ok": False,
                "needs_approval": True,
                "action": "whatsapp_call",
                "contact": who,
                "video": video,
                "error": f"Confirm starting WhatsApp {call_kind} with {who}?",
            }

        chat_res = self.open_chat(who, share_names=share_names, disambiguate=True, cancel_ev=cancel_ev)
        if not chat_res.get("ok"):
            return chat_res
        if not _IS_WIN:
            return {"ok": True, "contact": who, "video": video, "calling": True}

        hwnd_hit = self.windows.find_window("whatsapp")
        hwnd = hwnd_hit[0] if hwnd_hit else None
        btn_query = "Video call" if video else "Voice call"
        btn_res = mouse_engine.click_ui_element(btn_query, hwnd=hwnd, cancel_ev=cancel_ev)
        if not btn_res.get("ok") and not video:
            btn_res = mouse_engine.click_ui_element("Call", hwnd=hwnd, cancel_ev=cancel_ev)
        if not btn_res.get("ok"):
            return {"ok": False, "error": f"Could not find {btn_query} button for {who}."}
        return {"ok": True, "contact": who, "video": video, "calling": True}
