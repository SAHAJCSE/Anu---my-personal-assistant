"""Centralized deterministic command router & execution engine (zero LLM round-trip).

Pipeline:
  IntentRouter -> CommandParser -> CommandValidator -> SystemController -> StateVerifier -> ResponseGenerator
"""
from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import system_control as sc
from .music_service import music_service
from .tab_control import BrowserTarget, browser_tab_shortcut, close_captured_tab
from .telemetry import new_request_id, tracker
from .tools.desktop import find_browser_exe, open_url_in_browser

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# Fast URI/exe launcher table (avoids directory scanning and AI calls)
_FAST_LAUNCH: dict[str, tuple[str, str]] = {
    "settings": ("uri", "ms-settings:"),
    "windows settings": ("uri", "ms-settings:"),
    "bluetooth settings": ("uri", "ms-settings:bluetooth"),
    "wifi settings": ("uri", "ms-settings:network-wifi"),
    "wi-fi settings": ("uri", "ms-settings:network-wifi"),
    "network settings": ("uri", "ms-settings:network-status"),
    "sound settings": ("uri", "ms-settings:sound"),
    "display settings": ("uri", "ms-settings:display"),
    "notifications settings": ("uri", "ms-settings:notifications"),
    "task manager": ("exe", "taskmgr.exe"),
    "file explorer": ("exe", "explorer.exe"),
    "explorer": ("exe", "explorer.exe"),
    "files": ("exe", "explorer.exe"),
    "calculator": ("exe", "calc.exe"),
    "calc": ("exe", "calc.exe"),
    "notepad": ("exe", "notepad.exe"),
    "paint": ("exe", "mspaint.exe"),
    "terminal": ("exe", "wt.exe"),
    "cmd": ("exe", "cmd.exe"),
    "powershell": ("exe", "powershell.exe"),
    "chrome": ("browser", "chrome"),
    "google chrome": ("browser", "chrome"),
    "brave": ("browser", "brave"),
    "brave browser": ("browser", "brave"),
    "edge": ("browser", "msedge"),
    "microsoft edge": ("browser", "msedge"),
    "youtube": ("url", "https://www.youtube.com"),
    "leetcode": ("url", "https://leetcode.com"),
    "github": ("url", "https://github.com"),
    "chatgpt": ("url", "https://chatgpt.com"),
    "spotify": ("url", "https://open.spotify.com"),
    "gmail": ("url", "https://mail.google.com"),
    "downloads": ("folder", str(Path.home() / "Downloads")),
    "documents": ("folder", str(Path.home() / "Documents")),
    "desktop": ("folder", str(Path.home() / "OneDrive" / "Documents" / "Desktop")),
}

_LAUNCH_CACHE: dict[str, str] = {}


@dataclass
class Command:
    intent: str
    mode: str = "action"  # "absolute" | "relative" | "query" | "action" | "state"
    target: int | None = None
    delta: int | None = None
    enabled: bool | None = None
    query: str = ""
    raw: str = ""
    confidence: float = 1.0
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"intent": self.intent, "mode": self.mode}
        if self.target is not None:
            out["target"] = self.target
        if self.delta is not None:
            out["delta"] = self.delta
        if self.enabled is not None:
            out["action"] = "enable" if self.enabled else "disable"
        if self.query:
            out["query"] = self.query
        return out


@dataclass
class ExecutionResult:
    ok: bool
    intent: str
    message: str
    caption: str = ""
    kind: str = "completed"  # "completed" | "error" | "music" | "minimize_ui"
    data: dict[str, Any] = field(default_factory=dict)


def _strip_wake_prefix(text: str) -> str:
    s = " ".join((text or "").strip().split())
    s = re.sub(
        r"^(?:hii+|hi|hey+|hello|ok|yo|oye|arey|abee?|suno?|listen|bhai|yaar|chalo)\s+anu[,:\s-]*",
        "",
        s,
        flags=re.I,
    )
    s = re.sub(r"^anu[,:\s-]+", "", s, flags=re.I)
    return s.strip(" .!?")


class CommandParser:
    """Deterministic English + Hinglish command parser."""

    @staticmethod
    def parse(raw_text: str) -> Command | None:
        cleaned = _strip_wake_prefix(raw_text)
        if not cleaned:
            return None
        low = cleaned.lower()
        # Normalize common synonyms
        norm = low.replace("wi fi", "wifi").replace("wi-fi", "wifi").replace("per cent", "percent")

        # -------------------------------------------------- 0. Local Tab Control (highest priority, target-locked!)
        if re.fullmatch(
            r"(?:close\s+(?:this|the|current|active)?\s*tab|(?:is|ye|yeh)\s+tab\s+(?:ko\s+)?band(?:\s+kar(?:o| do)?)?|tab\s+band(?:\s+kar(?:o| do)?)?)",
            norm,
        ):
            return Command(intent="close_tab", mode="action", raw=raw_text)
        if re.fullmatch(r"(?:open\s+)?new\s+tab|naya\s+tab(?:\s+khol(?:o| do)?)?", norm):
            return Command(intent="tab_shortcut", mode="action", query="new_tab", raw=raw_text)
        if re.fullmatch(r"(?:reopen|undo\s+close|restore)\s+(?:closed\s+)?tab", norm):
            return Command(intent="tab_shortcut", mode="action", query="reopen_tab", raw=raw_text)
        if re.fullmatch(r"(?:next|switch)\s+tab|agla\s+tab", norm):
            return Command(intent="tab_shortcut", mode="action", query="next_tab", raw=raw_text)
        if re.fullmatch(r"(?:previous|prev|last)\s+tab|pichla\s+tab", norm):
            return Command(intent="tab_shortcut", mode="action", query="prev_tab", raw=raw_text)
        if re.fullmatch(r"(?:refresh|reload)(?:\s+(?:this|the|current)?\s*tab|\s+page)?", norm):
            return Command(intent="tab_shortcut", mode="action", query="refresh", raw=raw_text)

        # -------------------------------------------------- 0b. TTS Speaking Speed
        if re.fullmatch(r"(?:speak\s+at\s+)?double\s+speed|speak\s+2x|2x\s+speed", norm):
            return Command(intent="set_speech_speed", mode="absolute", query="2.0", raw=raw_text)
        if re.fullmatch(r"speak\s+normally|normal\s+(?:speaking\s+)?speed|speak\s+1x|1x\s+speed", norm):
            return Command(intent="set_speech_speed", mode="absolute", query="1.0", raw=raw_text)
        if re.fullmatch(r"speak\s+faster|talk\s+faster|speed\s+up\s+(?:voice|speech)|tez\s+bolo", norm):
            return Command(intent="adjust_speech_speed", mode="relative", delta=1, raw=raw_text)
        if re.fullmatch(r"speak\s+slower|talk\s+slower|slow\s+down\s+(?:voice|speech)|dheere\s+bolo", norm):
            return Command(intent="adjust_speech_speed", mode="relative", delta=-1, raw=raw_text)
        m = re.search(r"(?:set\s+)?(?:speaking|speech|voice|tts)\s+(?:speed|rate)\s+(?:to\s+)?(1\.0|1\.25|1\.5|1\.75|2\.0|1|2)\s*x?", norm)
        if m:
            spd = float(m.group(1))
            return Command(intent="set_speech_speed", mode="absolute", query=f"{spd:.2f}".rstrip("0").rstrip(".") if spd not in (1.0, 2.0) else f"{spd:.1f}", raw=raw_text)

        # -------------------------------------------------- 0c. Local Long-Term Memory Commands
        m = re.match(r"remember\s+(?:that\s+)?(.+)", cleaned, flags=re.I)
        if m and len(m.group(1).strip()) >= 4:
            return Command(intent="memory_save", mode="action", query=m.group(1).strip(), raw=raw_text)
        m = re.match(r"(?:what\s+do\s+you\s+remember\s+about|recall|search\s+(?:my\s+)?memor(?:y|ies)\s+(?:about|for))\s+(.+)", cleaned, flags=re.I)
        if m:
            return Command(intent="memory_search", mode="query", query=m.group(1).strip(" ?."), raw=raw_text)
        if re.fullmatch(r"(?:show|list|view)\s+(?:my\s+)?(?:saved\s+)?memor(?:y|ies)|what\s+do\s+you\s+remember", norm):
            return Command(intent="memory_list", mode="query", raw=raw_text)
        if re.fullmatch(r"export\s+(?:my\s+)?memor(?:y|ies)|backup\s+(?:my\s+)?memor(?:y|ies)", norm):
            return Command(intent="memory_export", mode="action", raw=raw_text)
        if re.fullmatch(r"(?:disable|turn\s+off|pause)\s+(?:auto\s+)?memory", norm):
            return Command(intent="memory_toggle", mode="state", enabled=False, raw=raw_text)
        if re.fullmatch(r"(?:enable|turn\s+on|resume)\s+(?:auto\s+)?memory", norm):
            return Command(intent="memory_toggle", mode="state", enabled=True, raw=raw_text)
        m = re.match(r"forget\s+(?:my\s+|that\s+)?(.+)", cleaned, flags=re.I)
        if m and len(m.group(1).strip()) >= 3:
            return Command(intent="memory_forget", mode="action", query=m.group(1).strip(" ."), raw=raw_text)

        # -------------------------------------------------- 1. Volume
        if re.search(r"\b(what(?:'s| is).*volume|current volume|volume kitna|kitna volume)\b", norm):
            return Command(intent="get_volume", mode="query", raw=raw_text)
        if re.fullmatch(r"(?:unmute|unmute volume|unmute sound|sound on|awaz chalu(?: kar(?:o| do)?)?)", norm):
            return Command(intent="unmute_volume", mode="state", enabled=False, raw=raw_text)
        if re.fullmatch(r"(?:mute|mute volume|mute sound|awaz band(?: kar(?:o| do)?)?)", norm):
            return Command(intent="mute_volume", mode="state", enabled=True, raw=raw_text)

        # Relative volume (must run before absolute!)
        m = re.search(
            r"(?:increase|raise|turn up|boost|badha(?:o| do)?)\s+(?:the\s+)?(?:volume|sound|awaz)(?:\s+(?:by|ko))?\s*(\d{1,3})|"
            r"(?:volume|sound|awaz)\s+(?:up\s+)?(?:by\s+)?(\d{1,3})\s*(?:%|percent)?\s*(?:up|badha(?:o| do)?|zyada)",
            norm,
        )
        if m:
            amt = int(next(g for g in m.groups() if g is not None))
            return Command(intent="adjust_volume", mode="relative", delta=abs(amt), raw=raw_text)

        m = re.search(
            r"(?:decrease|lower|reduce|turn down|kam)\s+(?:the\s+)?(?:volume|sound|awaz)(?:\s+(?:by|ko))?\s*(\d{1,3})|"
            r"(?:volume|sound|awaz)\s+(?:down\s+)?(?:by\s+)?(\d{1,3})\s*(?:%|percent)?\s*(?:down|kam(?:\s+kar(?:o| do)?)?)",
            norm,
        )
        if m:
            amt = int(next(g for g in m.groups() if g is not None))
            return Command(intent="adjust_volume", mode="relative", delta=-abs(amt), raw=raw_text)

        # Simple relative without explicit number
        if re.fullmatch(r"(?:increase|turn up|raise)\s+(?:the\s+)?(?:volume|sound)|volume up|awaz badhao", norm):
            return Command(intent="adjust_volume", mode="relative", delta=10, raw=raw_text)
        if re.fullmatch(r"(?:decrease|turn down|lower)\s+(?:the\s+)?(?:volume|sound)|volume down|awaz kam karo", norm):
            return Command(intent="adjust_volume", mode="relative", delta=-10, raw=raw_text)

        # Absolute volume ("set volume to 100", "set sound to 30", "volume 40", "volume 100 kar do")
        if re.search(r"\b(?:volume|sound|awaz)\b", norm) and re.search(r"\b(max|maximum|full)\b", norm):
            return Command(intent="set_volume", mode="absolute", target=100, raw=raw_text)
        if re.search(r"\b(?:volume|sound|awaz)\b", norm) and re.search(r"\b(min|minimum|zero)\b", norm):
            return Command(intent="set_volume", mode="absolute", target=0, raw=raw_text)
        m = re.search(
            r"(?:set|make|keep|put)?\s*(?:the\s+)?(?:master\s+)?(?:system\s+)?(?:volume|sound|awaz)\s+(?:to\s+|at\s+|ko\s+)?(\d{1,3})(?:\s*(?:%|percent))?(?:\s*(?:kar(?:o| do)?|par|pe))?",
            norm,
        )
        if m and not re.search(r"\b(by|increase|decrease|raise|lower|up|down|badhao|kam)\b", norm):
            return Command(intent="set_volume", mode="absolute", target=int(m.group(1)), raw=raw_text)

        # -------------------------------------------------- 2. Brightness
        if re.search(r"\b(what(?:'s| is).*brightness|current brightness|brightness kitni|kitni brightness)\b", norm):
            return Command(intent="get_brightness", mode="query", raw=raw_text)

        m = re.search(
            r"(?:increase|raise|turn up|boost)\s+(?:the\s+)?brightness(?:\s+by)?\s*(\d{1,3})|"
            r"brightness\s+(?:up\s+)?(?:by\s+)?(\d{1,3})\s*(?:%|percent)?\s*(?:up|badha(?:o| do)?)",
            norm,
        )
        if m:
            amt = int(next(g for g in m.groups() if g is not None))
            return Command(intent="adjust_brightness", mode="relative", delta=abs(amt), raw=raw_text)

        m = re.search(
            r"(?:decrease|lower|reduce|turn down|dim)\s+(?:the\s+)?brightness(?:\s+by)?\s*(\d{1,3})|"
            r"brightness\s+(?:down\s+)?(?:by\s+)?(\d{1,3})\s*(?:%|percent)?\s*(?:down|kam(?:\s+kar(?:o| do)?)?)",
            norm,
        )
        if m:
            amt = int(next(g for g in m.groups() if g is not None))
            return Command(intent="adjust_brightness", mode="relative", delta=-abs(amt), raw=raw_text)

        if re.search(r"\bbrightness\b", norm) and re.search(r"\b(max|maximum|full)\b", norm):
            return Command(intent="set_brightness", mode="absolute", target=100, raw=raw_text)
        if re.search(r"\bbrightness\b", norm) and re.search(r"\b(min|minimum|zero|lowest)\b", norm):
            return Command(intent="set_brightness", mode="absolute", target=0, raw=raw_text)
        m = re.search(
            r"(?:set|make|keep|put)?\s*(?:the\s+)?(?:screen\s+)?brightness\s+(?:to\s+|at\s+|ko\s+)?(\d{1,3})(?:\s*(?:%|percent))?(?:\s*(?:kar(?:o| do)?|par|pe))?",
            norm,
        )
        if m and not re.search(r"\b(by|increase|decrease|raise|lower|up|down|badhao|kam)\b", norm):
            return Command(intent="set_brightness", mode="absolute", target=int(m.group(1)), raw=raw_text)

        # -------------------------------------------------- 3. Wi-Fi
        if re.search(r"\bwifi\s+settings\b", norm):
            return Command(intent="open_app", query="wifi settings", raw=raw_text)
        if re.search(r"\b(is\s+wifi\s+(?:on|enabled|off|connected)|wifi\s+status|wifi\s+on\s+hai)\b", norm):
            return Command(intent="get_wifi", mode="query", raw=raw_text)
        m = re.search(r"\bconnect\s+(?:to\s+)?(?:wifi\s+)?(.+)", cleaned, flags=re.I)
        if m and "bluetooth" not in norm:
            return Command(intent="connect_wifi", mode="action", query=m.group(1).strip(), raw=raw_text)
        if re.search(r"\b(turn\s+on\s+wifi|turn\s+wifi\s+on|enable\s+wifi|wifi\s+on(?:\s+kar(?:o| do)?)?|wifi\s+chalu(?:\s+kar(?:o| do)?)?|wifi\s+khol(?:o| do)?)\b", norm):
            return Command(intent="wifi", mode="state", enabled=True, raw=raw_text)
        if re.search(r"\b(turn\s+off\s+wifi|turn\s+wifi\s+off|disable\s+wifi|wifi\s+off(?:\s+kar(?:o| do)?)?|wifi\s+band(?:\s+kar(?:o| do)?)?)\b", norm):
            return Command(intent="wifi", mode="state", enabled=False, raw=raw_text)

        # -------------------------------------------------- 4. Bluetooth
        if re.search(r"\bbluetooth\s+settings\b", norm):
            return Command(intent="open_app", query="bluetooth settings", raw=raw_text)
        if re.search(r"\b(is\s+bluetooth\s+(?:on|enabled|off)|bluetooth\s+status|bluetooth\s+on\s+hai)\b", norm):
            return Command(intent="get_bluetooth", mode="query", raw=raw_text)
        if re.search(r"\b(turn\s+on\s+bluetooth|turn\s+bluetooth\s+on|enable\s+bluetooth|bluetooth\s+on(?:\s+kar(?:o| do)?)?|bluetooth\s+chalu(?:\s+kar(?:o| do)?)?)\b", norm):
            return Command(intent="bluetooth", mode="state", enabled=True, raw=raw_text)
        if re.search(r"\b(turn\s+off\s+bluetooth|turn\s+bluetooth\s+off|disable\s+bluetooth|bluetooth\s+off(?:\s+kar(?:o| do)?)?|bluetooth\s+band(?:\s+kar(?:o| do)?)?)\b", norm):
            return Command(intent="bluetooth", mode="state", enabled=False, raw=raw_text)

        # -------------------------------------------------- 5. Do Not Disturb / Notifications
        if re.search(r"\b(is\s+(?:do\s+not\s+disturb|dnd)\s+(?:on|enabled|off)|(?:dnd|do\s+not\s+disturb)\s+status)\b", norm):
            return Command(intent="get_dnd", mode="query", raw=raw_text)
        if re.search(r"\b(enable\s+(?:do\s+not\s+disturb|dnd)|turn\s+on\s+(?:do\s+not\s+disturb|dnd)|(?:do\s+not\s+disturb|dnd)\s+on(?:\s+kar(?:o| do)?)?|(?:do\s+not\s+disturb|dnd)\s+chalu(?:\s+kar(?:o| do)?)?|turn\s+off\s+notifications|disable\s+notifications)\b", norm):
            return Command(intent="dnd", mode="state", enabled=True, raw=raw_text)
        if re.search(r"\b(disable\s+(?:do\s+not\s+disturb|dnd)|turn\s+off\s+(?:do\s+not\s+disturb|dnd)|(?:do\s+not\s+disturb|dnd)\s+off(?:\s+kar(?:o| do)?)?|(?:do\s+not\s+disturb|dnd)\s+band(?:\s+kar(?:o| do)?)?|turn\s+on\s+notifications|enable\s+notifications)\b", norm):
            return Command(intent="dnd", mode="state", enabled=False, raw=raw_text)

        # -------------------------------------------------- 6. Minimize Anu
        if re.fullmatch(r"(?:minimize|hide|collapse)\s+(?:anu|yourself|bar|pill)", norm):
            return Command(intent="minimize_anu", mode="action", raw=raw_text)

        # -------------------------------------------------- 7. Media playback shortcuts
        if re.fullmatch(r"(?:pause|pause music|pause song|resume|resume music|stop music|stop song)", norm):
            act = "stop" if "stop" in norm else "pause_resume"
            return Command(intent="media_control", mode="action", query=act, raw=raw_text)
        if re.fullmatch(r"(?:next song|next track|skip song|play next|play the next result)", norm):
            return Command(intent="media_control", mode="action", query="next", raw=raw_text)
        if re.fullmatch(r"(?:play the first result|play first result|play first one|play it)", norm):
            return Command(intent="play_music", mode="action", query="__first_cached__", raw=raw_text)

        # -------------------------------------------------- 8. Zero-Confirmation YouTube Music
        # e.g. "search on youtube and play believer", "youtube pe believer laga de", "play arijit singh songs"
        m = re.search(r"(?:search\s+(?:on\s+)?youtube\s+(?:and\s+)?play|play\s+on\s+youtube)\s+(.+)", cleaned, flags=re.I)
        if m:
            return Command(intent="play_music", mode="action", query=m.group(1).strip(), raw=raw_text)
        m = re.search(r"youtube\s+(?:pe|par|on)\s+(.+?)\s*(?:laga(?:\s+de|\s+do)?|chala(?:\s+o|\s+de|\s+do)?|baja(?:\s+o|\s+de|\s+do)?|play(?:\s+kar(?:o| do)?)?)$", cleaned, flags=re.I)
        if m:
            q = m.group(1).strip()
            if q.lower() in ("song", "songs", "gaana", "music"):
                q = "trending Hindi songs"
            return Command(intent="play_music", mode="action", query=q, raw=raw_text)
        m = re.match(r"play\s+(?:the\s+first\s+song\s+by\s+|song\s+|music\s+)?(.+)", cleaned, flags=re.I)
        if m:
            q = m.group(1).strip()
            if q.lower() not in ("the button", "button", "pause", "video", "game", "this"):
                return Command(intent="play_music", mode="action", query=q, raw=raw_text)
        if re.fullmatch(r"(?:gaana|song|music)\s+(?:bajao|chala(?:o| de| do)|laga(?:o| de| do))", norm):
            return Command(intent="play_music", mode="action", query="trending Hindi songs", raw=raw_text)

        # -------------------------------------------------- 9. Fast App / Settings / Folder Launcher
        m = re.fullmatch(r"(?:open|launch|start)\s+(.+?)(?:\s+app)?", norm)
        if m:
            target = m.group(1).strip()
            if target in _FAST_LAUNCH:
                return Command(intent="open_app", mode="action", query=target, raw=raw_text)

        m = re.fullmatch(r"(.+?)\s+(?:kholo|khol de|open kar(?:o| do)?)", norm)
        if m:
            target = m.group(1).strip()
            if target in _FAST_LAUNCH:
                return Command(intent="open_app", mode="action", query=target, raw=raw_text)

        return None


class CommandValidator:
    @staticmethod
    def validate(cmd: Command) -> tuple[bool, str]:
        if cmd.intent in ("set_volume", "set_brightness"):
            if cmd.target is None:
                return False, "Missing target value (0-100)."
            cmd.target = max(0, min(100, int(cmd.target)))
        elif cmd.intent in ("adjust_volume", "adjust_brightness"):
            if cmd.delta is None:
                return False, "Missing adjustment amount."
            cmd.delta = max(-100, min(100, int(cmd.delta)))
        elif cmd.intent == "play_music":
            if not cmd.query:
                return False, "Missing song or artist name."
        elif cmd.intent in ("wifi", "bluetooth", "dnd"):
            if cmd.enabled is None:
                return False, "Missing explicit on/off state."
        return True, ""


def _fast_launch_app(name: str, default_browser: str = "brave", req_id: str = "") -> ExecutionResult:
    key = name.lower().strip()
    spec = _FAST_LAUNCH.get(key)
    if not spec:
        return ExecutionResult(False, "open_app", f"Unknown quick app '{name}'.", kind="error")
    kind, val = spec
    with tracker.measure("app.launch", req_id=req_id, extra={"app": key}):
        try:
            if kind == "uri":
                os.startfile(val)  # type: ignore[attr-defined]
            elif kind == "folder":
                p = Path(val)
                if not p.exists() and key == "desktop":
                    p = Path.home() / "Desktop"
                os.startfile(str(p))  # type: ignore[attr-defined]
            elif kind == "url":
                open_url_in_browser(val, default_browser)
            elif kind == "browser":
                exe = _LAUNCH_CACHE.get(val) or find_browser_exe(val)
                if exe:
                    _LAUNCH_CACHE[val] = exe
                    subprocess.Popen([exe])
                else:
                    subprocess.Popen(["cmd", "/c", "start", "", val], creationflags=_CREATE_NO_WINDOW)
            else:
                exe = _LAUNCH_CACHE.get(val)
                if not exe:
                    import shutil
                    exe = shutil.which(val) or val
                    _LAUNCH_CACHE[val] = exe
                subprocess.Popen([exe])
            nice = key.title()
            return ExecutionResult(True, "open_app", f"Opened {nice}.", caption=f"Opened {nice}", data={"app": key})
        except Exception as e:
            return ExecutionResult(False, "open_app", f"Couldn't open {name}: {e}", kind="error")


class CommandEngine:
    """Executes parsed deterministic commands immediately with state verification & telemetry."""

    def __init__(self, default_browser: str = "brave"):
        self.default_browser = default_browser

    def route(self, text: str) -> Command | None:
        t0_req = new_request_id()
        with tracker.measure("intent.route", req_id=t0_req):
            return CommandParser.parse(text)

    def try_execute(self, text: str, req_id: str = "", target: BrowserTarget | None = None) -> ExecutionResult | None:
        rid = req_id or new_request_id()
        with tracker.measure("intent.route", req_id=rid):
            cmd = CommandParser.parse(text)
        if cmd is None:
            return None

        ok, why = CommandValidator.validate(cmd)
        if not ok:
            return ExecutionResult(False, cmd.intent, why, caption=why, kind="error")

        with tracker.measure("command.exec", req_id=rid, extra=cmd.to_dict()):
            return self._execute(cmd, rid, target=target)

    def _execute(self, cmd: Command, rid: str, target: BrowserTarget | None = None) -> ExecutionResult:
        intent = cmd.intent

        # --- Target-locked Browser Tab Control (zero LLM, never closes wrong tab!)
        if intent == "close_tab":
            r = close_captured_tab(target=target, req_id=rid)
            if not r.get("ok"):
                return ExecutionResult(False, intent, r.get("error", "Could not close tab."), kind="error", data=r)
            tab_name = r.get("tab_title", "tab")
            short = tab_name[:34] + ("..." if len(tab_name) > 34 else "")
            return ExecutionResult(True, intent, f"Closed {short}.", caption=f"Closed tab: {short}", data=r)

        if intent == "tab_shortcut":
            r = browser_tab_shortcut(cmd.query, target=target, req_id=rid)
            if not r.get("ok"):
                return ExecutionResult(False, intent, r.get("error", "Tab action failed."), kind="error", data=r)
            nice = cmd.query.replace("_", " ").title()
            return ExecutionResult(True, intent, f"Done: {nice}.", caption=f"{nice} ({r.get('browser', 'browser')})", data=r)

        # --- TTS Speed Control (handled live by controller)
        if intent in ("set_speech_speed", "adjust_speech_speed"):
            return ExecutionResult(
                True, intent, "Updating speaking speed.",
                kind="speech_speed",
                data={"mode": cmd.mode, "value": cmd.query, "delta": cmd.delta},
            )

        # --- Local Memory Commands (handled live by controller with MemoryEngine)
        if intent in ("memory_save", "memory_search", "memory_list", "memory_export", "memory_toggle", "memory_forget"):
            return ExecutionResult(
                True, intent, "Updating memory.",
                kind="memory",
                data={"query": cmd.query, "enabled": cmd.enabled},
            )

        # --- Volume
        if intent == "get_volume":
            r = sc.get_volume(rid)
            if not r.get("ok"):
                return ExecutionResult(False, intent, r.get("error", "Failed to read volume."), kind="error", data=r)
            m_txt = " (muted)" if r.get("muted") else ""
            return ExecutionResult(True, intent, f"Volume is at {r['level']} percent{m_txt}.", data=r)
        if intent == "set_volume":
            r = sc.set_volume(cmd.target or 0, rid)
            if not r.get("ok"):
                return ExecutionResult(False, intent, r.get("error", "Failed to set volume."), kind="error", data=r)
            return ExecutionResult(True, intent, f"Volume set to {r['level']} percent.", data=r)
        if intent == "adjust_volume":
            d = cmd.delta or 0
            r = sc.increase_volume(d, rid) if d >= 0 else sc.decrease_volume(-d, rid)
            if not r.get("ok"):
                return ExecutionResult(False, intent, r.get("error", "Failed to adjust volume."), kind="error", data=r)
            return ExecutionResult(True, intent, f"Volume set to {r['level']} percent.", data=r)
        if intent == "mute_volume":
            r = sc.mute_volume(rid)
            if not r.get("ok"):
                return ExecutionResult(False, intent, r.get("error", "Failed to mute."), kind="error", data=r)
            return ExecutionResult(True, intent, "Volume muted.", data=r)
        if intent == "unmute_volume":
            r = sc.unmute_volume(rid)
            if not r.get("ok"):
                return ExecutionResult(False, intent, r.get("error", "Failed to unmute."), kind="error", data=r)
            return ExecutionResult(True, intent, f"Volume unmuted at {r['level']} percent.", data=r)

        # --- Brightness
        if intent == "get_brightness":
            r = sc.get_brightness(rid)
            if not r.get("ok"):
                return ExecutionResult(False, intent, r.get("error", "Failed to read brightness."), kind="error", data=r)
            return ExecutionResult(True, intent, f"Brightness is at {r['level']} percent.", data=r)
        if intent == "set_brightness":
            r = sc.set_brightness(cmd.target or 0, rid)
            if not r.get("ok"):
                return ExecutionResult(False, intent, r.get("error", "Failed to set brightness."), kind="error", data=r)
            return ExecutionResult(True, intent, f"Brightness set to {r['level']} percent.", data=r)
        if intent == "adjust_brightness":
            d = cmd.delta or 0
            r = sc.increase_brightness(d, rid) if d >= 0 else sc.decrease_brightness(-d, rid)
            if not r.get("ok"):
                return ExecutionResult(False, intent, r.get("error", "Failed to adjust brightness."), kind="error", data=r)
            return ExecutionResult(True, intent, f"Brightness set to {r['level']} percent.", data=r)

        # --- Wi-Fi
        if intent == "get_wifi":
            r = sc.get_wifi_state(rid)
            if not r.get("ok"):
                return ExecutionResult(False, intent, r.get("error", "Failed to check Wi-Fi."), kind="error", data=r)
            return ExecutionResult(True, intent, f"Wi-Fi is currently {r['state']}.", data=r)
        if intent == "wifi":
            r = sc.set_wifi(bool(cmd.enabled), rid)
            if not r.get("ok"):
                return ExecutionResult(False, intent, r.get("error", "Failed to change Wi-Fi."), kind="error", data=r)
            return ExecutionResult(True, intent, f"Wi-Fi is now {r['state']}.", data=r)
        if intent == "connect_wifi":
            r = sc.connect_wifi(cmd.query, rid)
            if not r.get("ok"):
                return ExecutionResult(False, intent, r.get("error", "Could not connect to Wi-Fi."), kind="error", data=r)
            return ExecutionResult(True, intent, f"Connecting to {cmd.query}.", data=r)

        # --- Bluetooth
        if intent == "get_bluetooth":
            r = sc.get_bluetooth_state(rid)
            if not r.get("ok"):
                return ExecutionResult(False, intent, r.get("error", "Failed to check Bluetooth."), kind="error", data=r)
            return ExecutionResult(True, intent, f"Bluetooth is currently {r['state']}.", data=r)
        if intent == "bluetooth":
            r = sc.set_bluetooth(bool(cmd.enabled), rid)
            if not r.get("ok"):
                return ExecutionResult(False, intent, r.get("error", "Failed to change Bluetooth."), kind="error", data=r)
            return ExecutionResult(True, intent, f"Bluetooth is now {r['state']}.", data=r)

        # --- Do Not Disturb
        if intent == "get_dnd":
            r = sc.get_dnd_state(rid)
            if not r.get("ok"):
                return ExecutionResult(False, intent, r.get("error", "Failed to check Do Not Disturb."), kind="error", data=r)
            return ExecutionResult(True, intent, f"Do Not Disturb is {r['state']}.", data=r)
        if intent == "dnd":
            r = sc.set_dnd(bool(cmd.enabled), rid)
            if not r.get("ok"):
                return ExecutionResult(False, intent, r.get("error", "Failed to change Do Not Disturb."), kind="error", data=r)
            return ExecutionResult(True, intent, f"Do Not Disturb turned {r['state']}.", data=r)

        # --- Zero-confirmation YouTube music
        if intent == "play_music":
            if cmd.query == "__first_cached__":
                r = music_service.next_result(rid, self.default_browser) if music_service.is_playing() else {"ok": False, "error": "Say a song name to play."}
            else:
                r = music_service.play_query(cmd.query, req_id=rid, default_browser=self.default_browser)
            if not r.get("ok"):
                return ExecutionResult(False, intent, r.get("error", "Could not play music."), kind="error", data=r)
            title = r.get("title", cmd.query)
            return ExecutionResult(True, intent, f"Playing {title}.", caption=f"Playing {title}", kind="music", data=r)

        if intent == "media_control":
            if cmd.query == "stop":
                music_service.stop()
                return ExecutionResult(True, intent, "Music stopped.")
            if cmd.query == "next":
                r = music_service.next_result(rid, self.default_browser)
                if r.get("ok"):
                    return ExecutionResult(True, intent, f"Playing {r['title']}.", kind="music", data=r)
                return ExecutionResult(False, intent, r.get("error", "No next song."), kind="error")
            r = music_service.pause_resume()
            if r.get("ok"):
                st = "Paused" if r.get("paused") else "Resumed"
                return ExecutionResult(True, intent, f"{st} {r.get('title', 'music')}.", kind="music", data=r)
            return ExecutionResult(False, intent, r.get("error", "Nothing playing."), kind="error")

        # --- Fast App Launch
        if intent == "open_app":
            return _fast_launch_app(cmd.query, default_browser=self.default_browser, req_id=rid)

        # --- Minimize Anu
        if intent == "minimize_anu":
            return ExecutionResult(True, intent, "Hiding Anu.", kind="minimize_ui")

        return ExecutionResult(False, intent, f"Unhandled intent '{intent}'.", kind="error")
