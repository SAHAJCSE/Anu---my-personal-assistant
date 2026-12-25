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
from typing import TYPE_CHECKING, Any

from .telemetry import new_request_id, tracker

if TYPE_CHECKING:
    from .tab_control import BrowserTarget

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
    "vs code": ("vscode", "code"),
    "vscode": ("vscode", "code"),
    "visual studio code": ("vscode", "code"),
    "code": ("vscode", "code"),
    "work": ("vscode", "code"),
    "work mode": ("vscode", "code"),
    "coding": ("vscode", "code"),
    "coding mode": ("vscode", "code"),
    "word": ("exe", "winword.exe"),
    "microsoft word": ("exe", "winword.exe"),
    "excel": ("exe", "excel.exe"),
    "microsoft excel": ("exe", "excel.exe"),
    "powerpoint": ("exe", "powerpnt.exe"),
    "outlook": ("exe", "outlook.exe"),
    "snipping tool": ("exe", "snippingtool.exe"),
    "control panel": ("exe", "control.exe"),
    "device manager": ("uri", "devmgmt.msc"),
    "camera": ("uri", "microsoft.windows.camera:"),
    "clock": ("uri", "ms-clock:"),
    "store": ("uri", "ms-windows-store:"),
    "microsoft store": ("uri", "ms-windows-store:"),
    "youtube": ("url", "https://www.youtube.com"),
    "yt": ("url", "https://www.youtube.com"),
    "leetcode": ("url", "https://leetcode.com"),
    "lc": ("url", "https://leetcode.com"),
    "gfg": ("url", "https://www.geeksforgeeks.org"),
    "geeksforgeeks": ("url", "https://www.geeksforgeeks.org"),
    "gfg potd": ("url", "https://www.geeksforgeeks.org/problem-of-the-day"),
    "codechef": ("url", "https://www.codechef.com"),
    "code chef": ("url", "https://www.codechef.com"),
    "codeforces": ("url", "https://codeforces.com"),
    "code forces": ("url", "https://codeforces.com"),
    "hackerrank": ("url", "https://www.hackerrank.com"),
    "striver": ("url", "https://takeuforward.org"),
    "takeuforward": ("url", "https://takeuforward.org"),
    "github": ("url", "https://github.com"),
    "chatgpt": ("url", "https://chatgpt.com"),
    "claude": ("url", "https://claude.ai/new"),
    "ai studio": ("url", "https://aistudio.google.com/apps"),
    "aistudio": ("url", "https://aistudio.google.com/apps"),
    "google ai studio": ("url", "https://aistudio.google.com/apps"),
    "portfolio": ("url", "https://sahaj67.vercel.app/"),
    "my portfolio": ("url", "https://sahaj67.vercel.app/"),
    "sahaj portfolio": ("url", "https://sahaj67.vercel.app/"),
    "duwarka portfolio": ("url", "https://duwarkadev.vercel.app/"),
    "dwarka portfolio": ("url", "https://duwarkadev.vercel.app/"),
    "duwarkadev": ("url", "https://duwarkadev.vercel.app/"),
    "duwarka": ("url", "https://duwarkadev.vercel.app/"),
    "fintrack": ("url", "https://fintrackai-g9-fee-project.vercel.app/"),
    "fintrack ai": ("url", "https://fintrackai-g9-fee-project.vercel.app/"),
    "rival": ("url", "https://fintrackai-g9-fee-project.vercel.app/"),
    "my rival": ("url", "https://fintrackai-g9-fee-project.vercel.app/"),
    "rival github": ("url", "https://github.com/chiragkhurana7777"),
    "my rival github": ("url", "https://github.com/chiragkhurana7777"),
    "chirag github": ("url", "https://github.com/chiragkhurana7777"),
    "gemini": ("url", "https://gemini.google.com"),
    "spotify": ("url", "https://open.spotify.com"),
    "gmail": ("url", "https://mail.google.com"),
    "google calendar": ("url", "https://calendar.google.com"),
    "gcalendar": ("url", "https://calendar.google.com"),
    "google drive": ("url", "https://drive.google.com"),
    "gdrive": ("url", "https://drive.google.com"),
    "microsoft to do": ("uwp", "Microsoft.Todos_8wekyb3d8bbwe!App"),
    "ms todo": ("uwp", "Microsoft.Todos_8wekyb3d8bbwe!App"),
    "to do": ("uwp", "Microsoft.Todos_8wekyb3d8bbwe!App"),
    "linkedin": ("url", "https://www.linkedin.com"),
    "stackoverflow": ("url", "https://stackoverflow.com"),
    "instagram": ("url", "https://www.instagram.com"),
    "twitter": ("url", "https://x.com"),
    "reddit": ("url", "https://www.reddit.com"),
    "notion": ("url", "https://www.notion.so"),
    "amazon": ("url", "https://www.amazon.in"),
    "amazon.in": ("url", "https://www.amazon.in"),
    "drive": ("url", "https://drive.google.com"),
    "calendar": ("url", "https://calendar.google.com"),
    "downloads": ("folder", str(Path.home() / "Downloads")),
    "documents": ("folder", str(Path.home() / "Documents")),
    "desktop": ("folder", str(Path.home() / "OneDrive" / "Documents" / "Desktop")),
    "pictures": ("folder", str(Path.home() / "Pictures")),
    "photos": ("folder", str(Path.home() / "Pictures")),
    "music": ("folder", str(Path.home() / "Music")),
    "videos": ("folder", str(Path.home() / "Videos")),
}

_LAUNCH_CACHE: dict[str, str] = {}
_LOCAL_APP_INDEX: dict[str, tuple[str, str]] | None = None


def warm_local_app_index() -> dict[str, tuple[str, str]]:
    """Build an in-memory index of installed Windows apps (Start Apps + Start Menu .lnk) in <15ms."""
    global _LOCAL_APP_INDEX
    if _LOCAL_APP_INDEX is not None:
        return _LOCAL_APP_INDEX
    idx: dict[str, tuple[str, str]] = {}
    # 1. Known common app executables (instant, zero disk scan)
    local_app = os.environ.get("LOCALAPPDATA", "")
    roaming_app = os.environ.get("APPDATA", "")
    prog_files = os.environ.get("ProgramFiles", r"C:\Program Files")
    known_bins = {
        "vs code": [
            str(Path(local_app) / r"Programs\Microsoft VS Code\Code.exe"),
            str(Path(prog_files) / r"Microsoft VS Code\Code.exe"),
        ],
        "discord": [str(Path(local_app) / r"Discord\Update.exe")],
        "whatsapp": [str(Path(local_app) / r"WhatsApp\WhatsApp.exe")],
        "telegram": [str(Path(roaming_app) / r"Telegram Desktop\Telegram.exe")],
        "vlc": [str(Path(prog_files) / r"VideoLAN\VLC\vlc.exe")],
        "obs": [str(Path(prog_files) / r"obs-studio\bin\64bit\obs64.exe")],
        "zoom": [str(Path(roaming_app) / r"Zoom\bin\Zoom.exe")],
        "postman": [str(Path(local_app) / r"Postman\Postman.exe")],
    }
    for name, paths in known_bins.items():
        for p in paths:
            if p and Path(p).exists():
                idx[name] = ("exe", p)
                break

    # 2. Cached Start Apps JSON (UWP/Store apps like WhatsApp, Spotify, etc.)
    cache_file = Path(__file__).resolve().parent.parent / "data" / "start_apps_cache.json"
    if cache_file.exists():
        try:
            import json
            for item in json.loads(cache_file.read_text(encoding="utf-8")):
                n = (item.get("name") or "").strip().lower()
                aid = (item.get("id") or "").strip()
                if n and aid and n not in idx and "uninstall" not in n:
                    idx[n] = ("uwp", aid)
        except Exception:
            pass

    # 3. Start Menu .lnk shortcuts (single shallow/rglob pass, cached forever in RAM)
    if os.name == "nt":
        for base in (
            Path(roaming_app) / r"Microsoft\Windows\Start Menu\Programs",
            Path(os.environ.get("PROGRAMDATA", "")) / r"Microsoft\Windows\Start Menu\Programs",
        ):
            if not base.exists():
                continue
            try:
                for lnk in base.rglob("*.lnk"):
                    stem = lnk.stem.strip().lower()
                    if stem and "uninstall" not in stem and stem not in idx:
                        idx[stem] = ("lnk", str(lnk))
            except Exception:
                pass

    _LOCAL_APP_INDEX = idx
    # Pre-cache browser & VS Code exe paths so first launch is <5ms (no lazy desktop import)
    for b_key, cands in (
        ("chrome", (
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            str(Path(local_app) / r"Google\Chrome\Application\chrome.exe"),
        )),
        ("brave", (
            r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
            r"C:\Program Files (x86)\BraveSoftware\Brave-Browser\Application\brave.exe",
            str(Path(local_app) / r"BraveSoftware\Brave-Browser\Application\brave.exe"),
        )),
        ("msedge", (
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        )),
        ("vscode", (
            str(Path(local_app) / r"Programs\Microsoft VS Code\Code.exe"),
            str(Path(prog_files) / r"Microsoft VS Code\Code.exe"),
        )),
    ):
        if b_key not in _LAUNCH_CACHE:
            for c in cands:
                if c and Path(c).exists():
                    _LAUNCH_CACHE[b_key] = c
                    break
    return idx


def _find_local_app_spec(target: str) -> tuple[str, str] | None:
    """Resolve an app name locally without any LLM or PowerShell call."""
    key = target.lower().strip()
    if not key or any(bad in key for bad in ("&&", "||", ";", "|", ">", "<", "`", "$(")):
        return None
    if key in _FAST_LAUNCH:
        return _FAST_LAUNCH[key]
    idx = warm_local_app_index()
    if key in idx:
        return idx[key]
    # Exact word / substring match on cached local apps
    matches = [(k, v) for k, v in idx.items() if key in k]
    if matches:
        matches.sort(key=lambda kv: len(kv[0]))
        return matches[0][1]
    import shutil
    exe = shutil.which(key)
    if exe:
        return ("exe", exe)
    return None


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


_RE_WAKE_PREFIX = re.compile(
    r"^(?:hii+|hi|hey+|hello|ok|yo|oye|arey|abee?|suno?|listen|bhai|yaar|chalo)\s+anu[,:\s-]*",
    re.I,
)
_RE_ANU_PREFIX = re.compile(r"^anu[,:\s-]+", re.I)
_RE_POLITE_PREFIX = re.compile(r"^(?:(?:please|pls|kindly|can\s+you|could\s+you|would\s+you|just)\s+)+", re.I)
_RE_POLITE_SUFFIX = re.compile(r"\s+(?:please|pls|now|right\s+now|for\s+me|bro|yaar)$", re.I)
_RE_APP_SUFFIX = re.compile(r"\s+(?:please|pls|now|right\s+now|for\s+me|bro|yaar|kar\s+do|karo)$", re.I)
_RE_LEADING_ARTICLE = re.compile(r"^(?:the|my|a|an)\s+", re.I)


def _strip_wake_prefix(text: str) -> str:
    s = " ".join((text or "").strip().split())
    s = _RE_WAKE_PREFIX.sub("", s)
    s = _RE_ANU_PREFIX.sub("", s)
    s = _RE_POLITE_PREFIX.sub("", s)
    s = _RE_POLITE_SUFFIX.sub("", s)
    return s.strip(" .!?")


_RE_TRAILING_TAB_SITE = re.compile(r"\s+(?:tab|website|site)$", re.I)
_RE_MULTI_SPLIT = re.compile(
    r"\s*(?:,\s*(?:and\s+)?(?:then\s+)?|\band\s+then\b|\bafter\s+that\b|\baur\s+phir\b|\buske\s+baad\b|\bthen\b|\band\b|\baur\b|\bphir\b)\s*",
    re.I,
)
_RE_OPEN_VERB = re.compile(r"^(?:open|launch|start)\s+", re.I)
_RE_OPEN_HI_VERB = re.compile(r"\s+(?:kholo|khol de|open kar(?:o| do)?)$", re.I)
_RE_SLEEP = re.compile(
    r"(?:put\s+(?:my\s+|the\s+)?(?:laptop|pc|computer|system)\s+to\s+sleep"
    r"|sleep(?:\s+(?:my\s+|the\s+)?(?:laptop|pc|computer|system))?(?:\s+mode)?"
    r"|(?:laptop|pc|computer|system)\s+(?:ko\s+)?(?:sleep(?:\s+(?:kar(?:o| do)?|mode\s+(?:me|mein)\s+(?:daal|dal)\s*(?:do|de)?))?|sula\s*(?:do|de)))"
)
_RE_LOCK = re.compile(
    r"(?:lock(?:\s+(?:my\s+|the\s+)?(?:laptop|pc|computer|screen|system))?|(?:laptop|pc|screen)\s+lock(?:\s+kar(?:o| do)?)?)"
)
SHUTDOWN_PIN = "6767"
_RE_SHUTDOWN_PIN = re.compile(r"(?:\b6767\b|\b67\s+67\b|\bsix\s+seven\s+six\s+seven\b)", re.I)
_RE_SHUTDOWN = re.compile(
    r"(?:shut\s*down|power\s*off|turn\s*off)(?:\s+(?:my\s+|the\s+)?(?:laptop|pc|computer|system))?"
    r"|(?:laptop|pc|computer|system)\s+(?:ko\s+)?(?:shut\s*down|band|off)\s*(?:kar(?:o| do)?)"
    r"|pc\s+shut\s*down",
    re.I,
)
_RE_WHATSAPP_CHAT = re.compile(
    r"^(?:open|show|go\s+to)\s+(?:chat\s+with\s+)?(.+?)(?:'s)?\s+(?:chat\s+)?(?:in|on)\s+whatsapp$"
    r"|^whatsapp\s+(?:pe|par|mein|me|open)\s+(.+?)(?:\s+ka)?\s*(?:chat(?:\s+khol(?:o| de)?)?|khol(?:o| de))$",
    re.I,
)
_RE_WHATSAPP_SEARCH = re.compile(
    r"^(?:search\s+(?:my\s+chats\s+for\s+|for\s+)?(.+?)\s+(?:in|on)\s+whatsapp|search\s+whatsapp\s+(?:for\s+)?(.+))$",
    re.I,
)
_RE_WHATSAPP_SEND = re.compile(
    r"^(?:send\s+(?:a\s+)?(?:whatsapp\s+)?(?:message\s+to\s+|to\s+)?(.+?)\s+(?:a\s+message\s+)?(?:saying|that)\s+(.+?)"
    r"|whatsapp\s+(?:message\s+)?(.+?)\s+(?:saying|that)\s+(.+))$",
    re.I,
)
_RE_WHATSAPP_CALL = re.compile(
    r"^(video\s+)?call\s+(.+?)(?:\s+(?:on|in)\s+whatsapp)?$",
    re.I,
)
_RE_EMAIL_COMPOSE = re.compile(
    r"^(?:write|draft|compose|send)\s+(?:an?\s+|a\s+)?(?:professional\s+)?(?:email|mail)(?:\s+to\s+(.+?))?(?:\s+(?:about|asking|saying|for|that)\s+(.+))?$"
    r"|^email\s+(.+?)\s+(?:about|asking|saying|that)\s+(.+)$",
    re.I,
)
_RE_EMAIL_REFINE = re.compile(
    r"^(?:make\s+(?:this|the)\s+email\s+(shorter|more\s+professional|concise|polite)"
    r"|make\s+it\s+(shorter|more\s+professional|concise|polite)"
    r"|add\s+(?:a\s+)?subject(?:\s+(.+))?"
    r"|change\s+(?:the\s+)?recipient\s+to\s+(.+))$",
    re.I,
)
_RE_EMAIL_READ = re.compile(r"^read\s+(?:the\s+|this\s+)?email\s+(?:aloud|out\s+loud)$", re.I)
_RE_EMAIL_SAVE = re.compile(r"^(?:(?:just\s+)?draft\s+it|save\s+(?:this\s+|the\s+)?draft)$", re.I)
_RE_LANG_SWITCH = re.compile(
    r"(?:(?:speak|talk|reply|chat|respond|switch|change|set)(?:\s+(?:language|to))?(?:\s+(?:in|to))?\s+(hindi|english|hinglish)"
    r"|(hindi|english|hinglish)\s+(?:mode|language)"
    r"|(hindi|english|hinglish)\s+(?:mein|me)\s+(?:baat\s+kar(?:o|e)?|bolo|reply\s+kar(?:o|e)?))",
    re.I,
)
_RE_GEMINI_LIVE = re.compile(
    r"^(?:(?:start|open|launch|enable|turn\s+on|switch\s+to)\s+)?"
    r"(?:gemini\s+live(?:\s+voice(?:\s+to\s+voice)?)?|live\s+voice(?:\s+to\s+voice)?|voice\s+to\s+voice(?:\s+mode)?|live\s+talk)"
    r"(?:\s+mode)?(?:\s+(?:on|start|chalu)?\s*(?:kar(?:o| do)?|shuru\s+kar(?:o| do)?))?$",
    re.I,
)
_RE_MOUSE_COORDS_CLICK = re.compile(
    r"^(?:(double|right|left)\s+click(?:\s+at)?|click(?:\s+at)?)\s+(\d{1,5})\s*[,\s]\s*(\d{1,5})$"
    r"|^move\s+(?:cursor\s+|mouse\s+)?(?:to\s+)?(\d{1,5})\s*[,\s]\s*(\d{1,5})\s+and\s+(?:(double|right|left)\s+)?click$",
    re.I,
)
_RE_MOUSE_MOVE_COORDS = re.compile(
    r"^move\s+(?:the\s+)?(?:cursor|mouse)(?:\s+to)?\s+(\d{1,5})\s*[,\s]\s*(\d{1,5})$"
    r"|^move\s+to\s+(\d{1,5})\s*[,\s]\s*(\d{1,5})$",
    re.I,
)
_RE_MOUSE_MOVE_DIR = re.compile(
    r"^move\s+(?:the\s+)?(?:cursor|mouse)(?:\s+to(?:\s+the)?)?\s+(here|center|middle|top\s+left|top\s+right|bottom\s+left|bottom\s+right|left|right|up|down|top|bottom)$",
    re.I,
)
_RE_MOUSE_CLICK_HERE = re.compile(
    r"^(?:(double|right|left)\s+)?click(?:\s+(?:here|where\s+my\s+cursor\s+is|this\s+folder|on\s+(?:the\s+)?desktop))?$",
    re.I,
)
_RE_MOUSE_HOVER = re.compile(r"^hover(?:\s+over|\s+on)?\s+(?:the\s+)?(.+)$", re.I)
_RE_MOUSE_UI_CLICK = re.compile(
    r"^(?:(double|right|left)\s+)?click(?:\s+on)?\s+(?:the\s+)?(.+)$",
    re.I,
)
_RE_VISUAL_SCREEN_CUE = re.compile(
    r"(?:\b(?:see|look(?:\s+at)?|watch|check|inspect|read|scan|dekho|dekh)\s+(?:the\s+|my\s+)?screen\b"
    r"|\b(?:from|on|in)\s+(?:the\s+|my\s+)?(?:feed|screen|thumbnail|thumbnails)\b"
    r"|\b(?:thumbnail|top\s+right|top\s+left|bottom\s+right|bottom\s+left|right\s+side|left\s+side)\b)",
    re.I,
)
_ORDINAL_MAP = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "fourth": 4, "4th": 4, "fifth": 5, "5th": 5}


def _parse_ui_target(raw_target: str) -> tuple[str, int]:
    t = (raw_target or "").strip(" .!?")
    t = re.sub(r"^(?:the|a|an)\s+", "", t, flags=re.I)
    idx = 1
    m_ord = re.match(r"^(first|1st|second|2nd|third|3rd|fourth|4th|fifth|5th)\s+(.+)$", t, flags=re.I)
    if m_ord:
        idx = _ORDINAL_MAP.get(m_ord.group(1).lower(), 1)
        t = m_ord.group(2).strip()
    m_named = re.match(r"^(?:button|link|icon|menu|item|field|bar|option)\s+(?:named|called)\s+(.+)$", t, flags=re.I)
    if m_named:
        t = m_named.group(1).strip()
    else:
        t = re.sub(r"\s+(?:button|link|icon)$", "", t, flags=re.I).strip()
    return t, idx
_WIN_SHORTCUT_RULES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(?:open\s+)?(?:system\s+performance|performance\s+monitor|cpu\s+usage|ram\s+usage|memory\s+usage|ctrl\s*\+\s*shift\s*\+\s*esc)"), "task_manager"),
    (re.compile(r"(?:show|go\s+to)\s+desktop|minimize\s+all(?:\s+windows)?|sab\s+(?:window\s+)?minimize(?:\s+kar(?:o| do)?)?"), "show_desktop"),
    (re.compile(r"(?:open\s+)?(?:quick\s+settings|action\s+center|control\s+center)"), "quick_settings"),
    (re.compile(r"(?:open|show)\s+notifications?"), "notifications"),
    (re.compile(r"(?:open\s+)?clipboard(?:\s+history)?"), "clipboard_history"),
    (re.compile(r"(?:take\s+(?:a\s+)?)?screen\s*shot(?:\s+lo|\s+le(?:\s+lo)?)?|snip\s+screen"), "screenshot_snip"),
    (re.compile(r"(?:take\s+(?:a\s+)?|full\s+|capture\s+)?(?:ss|full\s+screenshot)(?:\s+lo|\s+le(?:\s+lo)?)?"), "screenshot_clipboard"),
    (re.compile(r"paste(?:\s+(?:ss|screenshot|it))?|(?:ss|screenshot)\s+paste(?:\s+kar(?:o| do)?)?"), "paste"),
    (re.compile(r"(?:open\s+)?run\s+dialog"), "run_dialog"),
    (re.compile(r"(?:open\s+)?(?:windows\s+search|search\s+pc)"), "windows_search"),
    (re.compile(r"(?:open\s+)?emoji(?:\s+picker)?"), "emoji_picker"),
    (re.compile(r"(?:project\s+screen|extend\s+display|duplicate\s+screen)"), "project_screen"),
    (re.compile(r"(?:switch|next)\s+window|alt\s+tab"), "switch_window"),
    (re.compile(r"(?:next|agla)\s+desktop"), "next_desktop"),
    (re.compile(r"(?:previous|prev|pichla)\s+desktop"), "prev_desktop"),
]
_FREE_TEXT_INTENTS = frozenset({"play_music", "spotify_play", "memory_save", "memory_search", "memory_forget", "connect_wifi"})


def split_commands(text: str) -> list[str]:
    """Split into several commands only when every part is a known local command.

    Otherwise return the whole text, so the parser or the LLM sees all of it.
    """
    parts: list[str] = []
    opening = False
    for part in _RE_MULTI_SPLIT.split(_strip_wake_prefix(text)):
        part = part.strip(" .!?")
        if not part:
            continue
        if opening and CommandParser.parse(part) is None:
            cand = f"open {part}"
            if CommandParser.parse(cand) is not None:
                part = cand
        cmd = CommandParser.parse(part)
        if cmd is None:
            return [text]
        opening = cmd.intent in ("open_app", "spotify_open")
        parts.append(part)
    return parts if len(parts) > 1 else [text]


def _clean_app_target(target: str) -> str:
    t = _RE_LEADING_ARTICLE.sub("", (target or "").strip())
    t = _RE_APP_SUFFIX.sub("", t).strip()
    if t.lower() not in _NON_APP_OPEN_TARGETS:
        t = _RE_TRAILING_TAB_SITE.sub("", t).strip()
    return t


# Fast-path app launch regexes (pre-compiled so first parse is <1ms)
_RE_FAST_OPEN_SIMPLE = re.compile(r"^(?:open|launch|start)\s+([a-z0-9 ._-]{2,36}?)(?:\s+app)?$")
_RE_FAST_OPEN_COMP = re.compile(r"^(?:open|launch|start)\s+([a-z0-9 ._-]{2,36}?)(?:\s+app)?\s+(?:and|aur|,|then)\s+(.+)$")
_RE_FAST_OPEN_HI = re.compile(r"^([a-z0-9 ._-]{2,36}?)\s+(?:kholo|khol de|open kar(?:o| do)?)$")
_NON_APP_OPEN_TARGETS = frozenset({
    "new tab", "tab", "history", "browser history", "downloads tab", "browser downloads",
    "incognito", "private tab", "private window", "dev tools", "devtools", "inspect",
    "inspect element",
})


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

        # Ultra-fast path for simple app launching (<0.2ms, zero regex-compile overhead)
        if not re.search(r"\b(?:and|aur|then)\b|,", norm):
            m_fast = _RE_FAST_OPEN_SIMPLE.match(norm)
            if m_fast:
                target = _clean_app_target(m_fast.group(1))
                if target and target not in _NON_APP_OPEN_TARGETS and not target.startswith("spotify "):
                    if target == "spotify":
                        return Command(intent="spotify_open", mode="action", raw=raw_text)
                    if _find_local_app_spec(target) is not None:
                        return Command(intent="open_app", mode="action", query="vs code" if target in ("work", "work mode", "coding", "coding mode") else target, raw=raw_text)

        if norm in ("work", "work mode", "start work", "open work", "coding mode", "kaam shuru karo", "kaam karo"):
            return Command(intent="open_app", mode="action", query="vs code", raw=raw_text)

        m_wa = _RE_WHATSAPP_CHAT.match(cleaned)
        if m_wa:
            who = (m_wa.group(1) or m_wa.group(2) or "").strip(" .!?")
            if who:
                return Command(intent="whatsapp_chat", mode="action", query=who, raw=raw_text)

        m_ws = _RE_WHATSAPP_SEARCH.match(cleaned)
        if m_ws:
            q = (m_ws.group(1) or m_ws.group(2) or "").strip(" .!?")
            if q:
                return Command(intent="whatsapp_search", mode="action", query=q, raw=raw_text)

        m_wsend = _RE_WHATSAPP_SEND.match(cleaned)
        if m_wsend:
            who = (m_wsend.group(1) or m_wsend.group(3) or "").strip(" .!?")
            msg = (m_wsend.group(2) or m_wsend.group(4) or "").strip()
            if who and msg:
                return Command(intent="whatsapp_send", mode="action", query=who, extra={"message": msg}, raw=raw_text)

        m_wcall = _RE_WHATSAPP_CALL.match(cleaned)
        if m_wcall:
            is_vid = bool(m_wcall.group(1))
            who = (m_wcall.group(2) or "").strip(" .!?")
            if who and "@" not in who:
                return Command(intent="whatsapp_call", mode="action", query=who, extra={"video": is_vid}, raw=raw_text)

        if _RE_EMAIL_READ.fullmatch(norm):
            return Command(intent="email_read", mode="state", raw=raw_text)
        if _RE_EMAIL_SAVE.fullmatch(norm):
            return Command(intent="email_save_draft", mode="action", raw=raw_text)
        m_er = _RE_EMAIL_REFINE.match(cleaned)
        if m_er:
            return Command(intent="email_refine", mode="state", query=cleaned, raw=raw_text)
        m_ec = _RE_EMAIL_COMPOSE.match(cleaned)
        if m_ec:
            who = (m_ec.group(1) or m_ec.group(3) or "").strip(" .!?")
            instr = (m_ec.group(2) or m_ec.group(4) or cleaned).strip()
            return Command(intent="email_compose", mode="state", query=instr, extra={"to": who}, raw=raw_text)

        m_fast_hi = _RE_FAST_OPEN_HI.match(norm)
        if m_fast_hi:
            target = _clean_app_target(m_fast_hi.group(1))
            if target and target not in _NON_APP_OPEN_TARGETS and "spotify" not in target:
                if _find_local_app_spec(target) is not None:
                    return Command(intent="open_app", mode="action", query=target, raw=raw_text)
            elif target == "spotify":
                return Command(intent="spotify_open", mode="action", raw=raw_text)

        # -------------------------------------------------- 0. Power & Local Tab Control (highest priority)
        if _RE_SLEEP.fullmatch(norm):
            return Command(intent="sleep_pc", raw=raw_text)
        if _RE_LOCK.fullmatch(norm):
            return Command(intent="lock_pc", raw=raw_text)
        has_shutdown_pin = bool(_RE_SHUTDOWN_PIN.search(norm))
        norm_no_pin = _RE_SHUTDOWN_PIN.sub("", norm).strip(" ,.!?")
        if _RE_SHUTDOWN.fullmatch(norm_no_pin):
            return Command(intent="shutdown_pc", mode="action", query=SHUTDOWN_PIN if has_shutdown_pin else "", raw=raw_text)
        m_lang = _RE_LANG_SWITCH.fullmatch(norm)
        if m_lang:
            lang = next(g for g in m_lang.groups() if g is not None).lower()
            return Command(intent="set_language", mode="state", query=lang, raw=raw_text)
        if _RE_GEMINI_LIVE.fullmatch(norm):
            return Command(intent="gemini_live", mode="state", raw=raw_text)

        # -------------------------------------------------- 0a. Ultra-Fast Mouse Movement & Clicking
        m_mc = _RE_MOUSE_COORDS_CLICK.match(norm)
        if m_mc:
            g = m_mc.groups()
            if g[1] is not None:
                btn_kind = (g[0] or "left").lower()
                x, y = int(g[1]), int(g[2])
            else:
                btn_kind = (g[5] or "left").lower()
                x, y = int(g[3]), int(g[4])
            clicks = 2 if btn_kind == "double" else 1
            button = "right" if btn_kind == "right" else "left"
            return Command(intent="mouse_click", mode="action", raw=raw_text, extra={"x": x, "y": y, "button": button, "clicks": clicks})

        m_mm = _RE_MOUSE_MOVE_COORDS.match(norm)
        if m_mm:
            g = m_mm.groups()
            x, y = (int(g[0]), int(g[1])) if g[0] is not None else (int(g[2]), int(g[3]))
            return Command(intent="mouse_move", mode="action", raw=raw_text, extra={"x": x, "y": y})

        m_md = _RE_MOUSE_MOVE_DIR.match(norm)
        if m_md:
            d = "center" if m_md.group(1).lower() == "here" else m_md.group(1).lower()
            return Command(intent="mouse_move", mode="action", query=d, raw=raw_text)

        m_ch = _RE_MOUSE_CLICK_HERE.match(norm)
        if m_ch:
            btn_kind = (m_ch.group(1) or "left").lower()
            clicks = 2 if btn_kind == "double" else 1
            button = "right" if btn_kind == "right" else "left"
            return Command(intent="mouse_click", mode="action", raw=raw_text, extra={"button": button, "clicks": clicks})

        m_hv = _RE_MOUSE_HOVER.match(cleaned)
        if m_hv:
            tgt, idx = _parse_ui_target(m_hv.group(1))
            if tgt:
                return Command(intent="mouse_ui_click", mode="action", query=tgt, raw=raw_text, extra={"action": "hover", "index": idx})

        m_uc = _RE_MOUSE_UI_CLICK.match(cleaned)
        if m_uc:
            btn_kind = (m_uc.group(1) or "left").lower()
            tgt, idx = _parse_ui_target(m_uc.group(2))
            if tgt:
                if tgt.lower() in ("photo", "picture", "pic", "selfie"):
                    return Command(intent="camera_photo", mode="action", raw=raw_text)
                act = "double_click" if btn_kind == "double" else ("right_click" if btn_kind == "right" else "click")
                return Command(intent="mouse_ui_click", mode="action", query=tgt, raw=raw_text, extra={"action": act, "index": idx})

        # -------------------------------------------------- 0b. Camera Photo & YouTube Channel / Subscribe
        if re.fullmatch(r"(?:take\s+(?:a\s+)?|capture\s+|click\s+)?(?:photo|picture|pic|selfie)(?:\s+(?:khich(?:o| lo)|lo|le(?:\s+lo)?))?", norm):
            return Command(intent="camera_photo", mode="action", raw=raw_text)

        if re.fullmatch(r"(?:subscribe(?:\s+(?:them|this|the|channel|to\s+them|to\s+this))?|channel\s+subscribe(?:\s+kar(?:o| do)?)?)", norm):
            return Command(intent="yt_subscribe", mode="action", raw=raw_text)

        m_yt_sub = re.match(
            r"^(?:open|launch)\s+(?:yt|youtube)\s+([a-z0-9_ .@-]{2,40}?)\s+(?:and\s+)?subscribe(?:\s+them|\s+channel)?$",
            cleaned,
            flags=re.I,
        )
        if m_yt_sub:
            ch = m_yt_sub.group(1).strip()
            return Command(intent="yt_channel", mode="action", query=ch, raw=raw_text, extra={"subscribe": True})

        m_yt_ch = re.match(
            r"^(?:open|launch)\s+(?:yt|youtube)\s+([a-z0-9_ .@-]{2,40})$",
            cleaned,
            flags=re.I,
        )
        if m_yt_ch:
            ch = m_yt_ch.group(1).strip()
            if ch.lower() not in ("tab", "app", "website", "site", "home"):
                return Command(intent="yt_channel", mode="action", query=ch, raw=raw_text, extra={"subscribe": False})
        for rx, sc_name in _WIN_SHORTCUT_RULES:
            if rx.fullmatch(norm):
                return Command(intent="win_shortcut", mode="action", query=sc_name, raw=raw_text)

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
        if re.fullmatch(r"(?:hard|force)\s+(?:refresh|reload)", norm):
            return Command(intent="tab_shortcut", mode="action", query="hard_refresh", raw=raw_text)
        if re.fullmatch(r"(?:refresh|reload)(?:\s+(?:this|the|current)?\s*tab|\s+page)?", norm):
            return Command(intent="tab_shortcut", mode="action", query="refresh", raw=raw_text)
        # Fullscreen & basic video/browser shortcuts (English + Hinglish)
        if re.fullmatch(r"(?:exit|close|leave|quit|stop)\s+browser\s+full\s*screen", norm):
            return Command(intent="tab_shortcut", mode="action", query="fullscreen_browser", raw=raw_text)
        if re.fullmatch(r"(?:exit|close|leave|quit|stop)\s+full\s*screen|full\s*screen\s+(?:band|off|hat(?:ao|a do)|exit)(?:\s+kar(?:o| do)?)?|normal\s+screen|unfull\s*screen|chh?ota\s+screen", norm):
            return Command(intent="tab_shortcut", mode="action", query="exit_fullscreen", raw=raw_text)
        if re.fullmatch(r"(?:browser\s+full\s*screen|press\s+f11|f11)", norm):
            return Command(intent="tab_shortcut", mode="action", query="fullscreen_browser", raw=raw_text)
        if re.fullmatch(r"(?:video\s+full\s*screen|full\s*screen\s+video|press\s+f)", norm):
            return Command(intent="tab_shortcut", mode="action", query="fullscreen_video", raw=raw_text)
        if re.fullmatch(r"(?:make\s+(?:it\s+)?|go\s+)?full\s*screen(?:\s+kar(?:o| do)?)?|bada\s+screen(?:\s+kar(?:o| do)?)?", norm):
            return Command(intent="tab_shortcut", mode="action", query="fullscreen_auto", raw=raw_text)
        if re.fullmatch(r"(?:pause|resume|play\s*/?\s*pause)\s+(?:the\s+)?video|video\s+(?:pause|resume|roko)(?:\s+kar(?:o| do)?)?", norm):
            return Command(intent="tab_shortcut", mode="action", query="play_pause_video", raw=raw_text)
        if re.fullmatch(r"(?:mute|unmute)\s+(?:the\s+)?video|video\s+(?:mute|unmute)(?:\s+kar(?:o| do)?)?", norm):
            return Command(intent="tab_shortcut", mode="action", query="mute_video", raw=raw_text)
        if re.fullmatch(r"(?:toggle\s+|turn\s+on\s+|turn\s+off\s+)?(?:captions|subtitles|cc)(?:\s+(?:on|off|chalu|band))?(?:\s+kar(?:o| do)?)?", norm):
            return Command(intent="tab_shortcut", mode="action", query="captions_toggle", raw=raw_text)
        if re.fullmatch(r"(?:theater|theatre)\s+mode(?:\s+kar(?:o| do)?)?", norm):
            return Command(intent="tab_shortcut", mode="action", query="theater_mode", raw=raw_text)
        if re.fullmatch(r"mini\s*player(?:\s+kar(?:o| do)?)?|picture\s+in\s+picture", norm):
            return Command(intent="tab_shortcut", mode="action", query="miniplayer", raw=raw_text)
        if re.fullmatch(r"(?:skip|forward|seek\s+forward)(?:\s+10\s*s(?:ec(?:onds?)?)?)?|10\s*second(?:s)?\s+(?:aage|forward)(?:\s+kar(?:o| do)?)?", norm):
            return Command(intent="tab_shortcut", mode="action", query="seek_forward", raw=raw_text)
        if re.fullmatch(r"(?:rewind|backward|seek\s+back(?:ward)?)(?:\s+10\s*s(?:ec(?:onds?)?)?)?|10\s*second(?:s)?\s+(?:pich+e|pe+che|back)(?:\s+kar(?:o| do)?)?", norm):
            return Command(intent="tab_shortcut", mode="action", query="seek_backward", raw=raw_text)
        if re.fullmatch(r"(?:go\s+)?back(?:\s+page)?|pich+e\s+jao|pe+che\s+jao", norm):
            return Command(intent="tab_shortcut", mode="action", query="back", raw=raw_text)
        if re.fullmatch(r"(?:go\s+)?forward(?:\s+page)?|aage\s+jao", norm):
            return Command(intent="tab_shortcut", mode="action", query="forward", raw=raw_text)
        if re.fullmatch(r"(?:focus\s+)?(?:address|url|search)\s+bar", norm):
            return Command(intent="tab_shortcut", mode="action", query="address_bar", raw=raw_text)
        if re.fullmatch(r"zoom\s+in|page\s+bada\s+kar(?:o| do)?|text\s+bada\s+kar(?:o| do)?", norm):
            return Command(intent="tab_shortcut", mode="action", query="zoom_in", raw=raw_text)
        if re.fullmatch(r"zoom\s+out|page\s+chh?ota\s+kar(?:o| do)?|text\s+chh?ota\s+kar(?:o| do)?", norm):
            return Command(intent="tab_shortcut", mode="action", query="zoom_out", raw=raw_text)
        if re.fullmatch(r"(?:reset|normal|default)\s+zoom", norm):
            return Command(intent="tab_shortcut", mode="action", query="zoom_reset", raw=raw_text)
        if re.fullmatch(r"bookmark(?:\s+(?:this\s+)?page|\s+tab|\s+kar(?:o| do)?)?", norm):
            return Command(intent="tab_shortcut", mode="action", query="bookmark", raw=raw_text)
        if re.fullmatch(r"(?:open\s+|show\s+)?(?:browser\s+)?history|history\s+khol(?:o| de)", norm):
            return Command(intent="tab_shortcut", mode="action", query="history", raw=raw_text)
        if re.fullmatch(r"(?:open\s+|show\s+)?(?:browser\s+downloads|downloads\s+tab)", norm):
            return Command(intent="tab_shortcut", mode="action", query="downloads_tab", raw=raw_text)
        if re.fullmatch(r"(?:open\s+)?(?:incognito|private\s+(?:tab|window))|incognito\s+khol(?:o| de)", norm):
            return Command(intent="tab_shortcut", mode="action", query="incognito", raw=raw_text)
        if re.fullmatch(r"(?:open\s+)?(?:dev\s*tools|inspect(?:\s+element)?)", norm):
            return Command(intent="tab_shortcut", mode="action", query="devtools", raw=raw_text)
        if re.fullmatch(r"(?:scroll\s+(?:to\s+)?top|go\s+to\s+top|upar\s+jao|sabse\s+upar)", norm):
            return Command(intent="tab_shortcut", mode="action", query="scroll_top", raw=raw_text)
        if re.fullmatch(r"(?:scroll\s+(?:to\s+)?(?:bottom|footer)|go\s+to\s+(?:bottom|footer)|ne+che\s+jao|nich+e\s+jao|sabse\s+ne+che)", norm):
            return Command(intent="tab_shortcut", mode="action", query="scroll_bottom", raw=raw_text)
        if re.fullmatch(r"(?:scroll\s+down|page\s+down|thoda\s+ne+che)", norm):
            return Command(intent="tab_shortcut", mode="action", query="page_down", raw=raw_text)
        if re.fullmatch(r"(?:scroll\s+up|page\s+up|thoda\s+upar)", norm):
            return Command(intent="tab_shortcut", mode="action", query="page_up", raw=raw_text)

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

        # -------------------------------------------------- 1. Volume & Mic Mute
        if re.fullmatch(r"(?:mute\s+(?:the\s+)?mic(?:rophone)?|mic\s+(?:mute|off)(?:\s+kar(?:o| do)?)?)", norm):
            return Command(intent="mute_mic", mode="state", enabled=True, raw=raw_text)
        if re.fullmatch(r"(?:unmute\s+(?:the\s+)?mic(?:rophone)?|mic\s+(?:unmute|on)(?:\s+kar(?:o| do)?)?)", norm):
            return Command(intent="mute_mic", mode="state", enabled=False, raw=raw_text)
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

        # -------------------------------------------------- 7b. Jarvis-Style Spotify Voice Control (Zero LLM)
        m = re.match(
            r"(?:open|launch|start)\s+spotify\s+(?:and|&|then|,)?\s*(?:play|search\s+(?:and\s+)?play|put\s+on)\s+(.+)",
            cleaned,
            flags=re.I,
        )
        if m:
            return Command(intent="spotify_play", mode="action", query=m.group(1).strip(" .!?"), raw=raw_text)
        m = re.match(
            r"spotify\s+(?:kholo|khol\s+de|open\s+kar(?:o| do)?)\s+(?:aur|and|,)?\s*(?:play\s+)?(.+?)(?:\s+(?:chalao|chala\s+de|chala\s+do|laga\s+de|laga\s+do|bajao|play\s+kar(?:o| do)?))?$",
            cleaned,
            flags=re.I,
        )
        if m and m.group(1).strip():
            return Command(intent="spotify_play", mode="action", query=m.group(1).strip(" .!?"), raw=raw_text)
        m = re.search(
            r"(?:search\s+(?:on\s+)?spotify\s+(?:for\s+|and\s+play\s+)?|play\s+on\s+spotify\s+)(.+)",
            cleaned,
            flags=re.I,
        )
        if m:
            q = re.sub(r"\s+and\s+play$", "", m.group(1).strip(" .!?"), flags=re.I).strip()
            return Command(intent="spotify_play", mode="action", query=q, raw=raw_text)
        m = re.match(r"play\s+(.+?)\s+(?:on|in)\s+spotify$", cleaned, flags=re.I)
        if m:
            return Command(intent="spotify_play", mode="action", query=m.group(1).strip(" .!?"), raw=raw_text)
        m = re.match(
            r"spotify\s+(?:pe|par)\s+(.+?)\s*(?:laga(?:\s+de|\s+do|o)?|chala(?:o|\s+de|\s+do)?|baja(?:o|\s+de|\s+do)?|play(?:\s+kar(?:o| do)?)?)$",
            cleaned,
            flags=re.I,
        )
        if m:
            return Command(intent="spotify_play", mode="action", query=m.group(1).strip(" .!?"), raw=raw_text)
        if re.fullmatch(r"(?:open|launch|start|focus|show)\s+spotify|spotify\s+khol(?:o| de)", norm):
            return Command(intent="spotify_open", mode="action", raw=raw_text)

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

        # -------------------------------------------------- 8b. Direct Open Site & Search (Zero LLM / Single Tab)
        m_site_search = re.match(
            r"^(?:open|launch|go\s+to|visit)\s+(amazon|youtube|yt|github|wikipedia|wiki|google|bing|chatgpt|spotify)"
            r"(?:\.(?:com|in|org))?\s+(?:and|&|then|,)?\s*(?:search(?:\s+for)?|find|look\s+up)\s+(.+)$",
            cleaned,
            flags=re.I,
        )
        if m_site_search:
            raw_site = m_site_search.group(1).lower()
            site_key = {"yt": "youtube", "wiki": "wikipedia"}.get(raw_site, raw_site)
            q_s = m_site_search.group(2).strip(" .!?")
            if q_s:
                return Command(intent="web_search", mode="action", query=q_s, raw=raw_text, extra={"site": site_key})

        # -------------------------------------------------- 9. Fast App / Settings / Folder Launcher (with optional parallel followup)
        m_comp = re.match(
            r"^(?:open|launch|start)\s+([a-z0-9 ._-]{2,36}?)(?:\s+app)?\s+(?:and|aur|,|then)\s+(.+)$",
            norm,
        )
        if m_comp:
            target = m_comp.group(1).strip()
            followup = m_comp.group(2).strip()
            if target == "spotify":
                return Command(intent="spotify_open", mode="action", raw=raw_text, extra={"followup": followup})
            if _find_local_app_spec(target) is not None:
                return Command(intent="open_app", mode="action", query=target, raw=raw_text, extra={"followup": followup})

        m = re.fullmatch(r"(?:open|launch|start)\s+(.+?)(?:\s+app)?", norm)
        if m:
            target = m.group(1).strip()
            if _find_local_app_spec(target) is not None:
                return Command(intent="open_app", mode="action", query=target, raw=raw_text)

        m = re.fullmatch(r"(.+?)\s+(?:kholo|khol de|open kar(?:o| do)?)", norm)
        if m:
            target = m.group(1).strip()
            if target == "spotify":
                return Command(intent="spotify_open", mode="action", raw=raw_text)
            if _find_local_app_spec(target) is not None:
                return Command(intent="open_app", mode="action", query=target, raw=raw_text)

        # -------------------------------------------------- 10. Fast Scroll, Window Control & Web Search (Zero LLM)
        if re.fullmatch(r"scroll\s+(down|up)(?:\s+(?:a\s+bit|more|page))?", norm):
            dir_s = "up" if "up" in norm else "down"
            return Command(intent="mouse_scroll", mode="action", query=dir_s, raw=raw_text)

        m_win = re.fullmatch(r"(focus|switch\s+to|minimize|maximize|restore|close)\s+(?:the\s+)?(.+?)(?:\s+window|\s+app)?", norm)
        if m_win:
            act_w = m_win.group(1).split()[0]
            tgt_w = m_win.group(2).strip()
            if tgt_w not in ("tab", "this tab", "current tab", "anu", "yourself"):
                return Command(intent="window_action", mode="action", query=tgt_w, raw=raw_text, extra={"action": act_w})

        m_site_on = re.match(
            r"^(?:search\s+(?:for\s+)?(.+?)\s+(?:on|in)\s+(amazon|github|wikipedia|wiki|bing|chatgpt)"
            r"|(amazon|github|wikipedia|wiki|bing)\s+(?:pe|par|search(?:\s+for)?)\s+(.+))$",
            cleaned,
            flags=re.I,
        )
        if m_site_on:
            if m_site_on.group(1):
                q_s = m_site_on.group(1).strip(" .!?")
                raw_site = m_site_on.group(2).lower()
            else:
                raw_site = m_site_on.group(3).lower()
                q_s = re.sub(r"\s+(?:search\s+kar(?:o| do)?|search)$", "", (m_site_on.group(4) or ""), flags=re.I).strip(" .!?")
            site_key = {"wiki": "wikipedia"}.get(raw_site, raw_site)
            if q_s:
                return Command(intent="web_search", mode="action", query=q_s, raw=raw_text, extra={"site": site_key})

        m_yt = re.match(r"^(?:search\s+(?:for\s+)?(.+?)\s+on\s+youtube|youtube\s+(?:pe|par|search)\s+(.+))$", cleaned, flags=re.I)
        if m_yt:
            q = (m_yt.group(1) or m_yt.group(2) or "").strip(" .!?")
            if q:
                return Command(intent="web_search", mode="action", query=q, raw=raw_text, extra={"site": "youtube"})

        m_gg = re.match(r"^(?:search\s+(?:for\s+)?(.+?)(?:\s+on\s+google)?|google\s+(?:for\s+)?(.+))$", cleaned, flags=re.I)
        if m_gg:
            q = (m_gg.group(1) or m_gg.group(2) or "").strip(" .!?")
            if q and not q.lower().startswith(("my memory", "memories", "spotify", "on spotify")):
                return Command(intent="web_search", mode="action", query=q, raw=raw_text, extra={"site": "google"})

        return None

    @staticmethod
    def parse_multi(raw_text: str) -> tuple[list[Command], str]:
        """Parse single or multi-task commands (e.g. 'open gfg and code chef and codeforces and youtube tab').

        Returns (commands, remaining_llm_followup).
        """
        cleaned = _strip_wake_prefix(raw_text)
        if not cleaned:
            return [], ""

        # Holistic visual-screen instructions (e.g. "see the screen and click on second video from my feed")
        # must NEVER be split or hijacked by UIA name matching; route straight to the vision agent.
        if _RE_VISUAL_SCREEN_CUE.search(cleaned):
            return [], ""

        # Fast path when there are no conjunctions
        if not _RE_MULTI_SPLIT.search(cleaned):
            single = CommandParser.parse(raw_text)
            if single is None:
                return [], ""
            fu = str((single.extra or {}).get("followup") or "").strip()
            return [single], fu

        # Check if it's a single holistic intent (e.g. 'open spotify and play X' or 'open amazon and search X')
        single = CommandParser.parse(raw_text)
        if single is not None and single.intent in ("spotify_play", "play_music", "memory_save", "memory_search", "web_search"):
            return [single], ""

        parts = [p.strip(" .!?") for p in _RE_MULTI_SPLIT.split(cleaned) if p.strip(" .!?")]
        if len(parts) <= 1:
            if single is None:
                return [], ""
            fu = str((single.extra or {}).get("followup") or "").strip()
            return [single], fu

        cmds: list[Command] = []
        followups: list[str] = []
        inherit_open = False
        for part in parts:
            c = CommandParser.parse(part)
            if c is not None and not (c.extra or {}).get("followup"):
                cmds.append(c)
                if c.intent in ("open_app", "spotify_open") or _RE_OPEN_VERB.match(part) or _RE_OPEN_HI_VERB.search(part):
                    inherit_open = True
                continue
            if inherit_open:
                c_open = CommandParser.parse(f"open {part}")
                if c_open is not None and c_open.intent in ("open_app", "spotify_open"):
                    cmds.append(c_open)
                    continue
            followups.append(part)

        if not cmds:
            if single is not None:
                fu = str((single.extra or {}).get("followup") or "").strip()
                return [single], fu
            return [], ""

        return cmds, " and ".join(followups).strip()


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


_APP_DISPLAY_NAMES = {
    "yt": "YouTube",
    "youtube": "YouTube",
    "lc": "LeetCode",
    "leetcode": "LeetCode",
    "gfg": "GeeksforGeeks",
    "geeksforgeeks": "GeeksforGeeks",
    "vs code": "VS Code",
    "vscode": "VS Code",
    "code": "VS Code",
    "chatgpt": "ChatGPT",
    "github": "GitHub",
    "aistudio": "AI Studio",
    "ai studio": "AI Studio",
    "gmail": "Gmail",
    "calendar": "Google Calendar",
    "google calendar": "Google Calendar",
    "drive": "Google Drive",
    "google drive": "Google Drive",
    "microsoft to do": "Microsoft To Do",
    "ms todo": "Microsoft To Do",
    "to do": "Microsoft To Do",
}


def _fast_launch_app(name: str, default_browser: str = "brave", req_id: str = "") -> ExecutionResult:
    key = name.lower().strip()
    spec = _find_local_app_spec(key)
    if not spec:
        return ExecutionResult(False, "open_app", f"Unknown quick app '{name}'.", kind="error")
    kind, val = spec
    nice = _APP_DISPLAY_NAMES.get(key, key.title())
    with tracker.measure("app.launch", req_id=req_id, extra={"app": key}):
        try:
            if kind == "url":
                from .tools.desktop import open_url_in_browser
                open_url_in_browser(val, default_browser)
                return ExecutionResult(True, "open_app", f"Opened {nice}.", caption=f"Opened {nice}", data={"app": key})

            from .tools.desktop import acquire_app_launch_slot, focus_existing_app_window
            slot_key = val if kind == "browser" else key
            allowed, canon = acquire_app_launch_slot(slot_key, cooldown=6.0)
            if not allowed:
                return ExecutionResult(
                    True, "open_app", f"{nice} already opened.", caption=f"{nice} already open",
                    data={"app": canon or key, "deduped": True},
                )

            if kind == "browser":
                focused = focus_existing_app_window(canon or val)
                if focused:
                    return ExecutionResult(
                        True, "open_app", f"Focused {nice}.", caption=f"Focused {nice}",
                        data={"app": canon or key, "reused": True},
                    )
                exe = _LAUNCH_CACHE.get(val)
                if not exe:
                    from .tools.desktop import find_browser_exe
                    exe = find_browser_exe(val)
                if exe:
                    _LAUNCH_CACHE[val] = exe
                    subprocess.Popen([exe])
                else:
                    subprocess.Popen(["cmd", "/c", "start", "", val], creationflags=_CREATE_NO_WINDOW)
            elif kind == "uri":
                os.startfile(val)  # type: ignore[attr-defined]
            elif kind == "lnk":
                os.startfile(val)  # type: ignore[attr-defined]
            elif kind == "uwp":
                subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{val}"], creationflags=_CREATE_NO_WINDOW)
            elif kind == "folder":
                p = Path(val)
                if not p.exists() and key == "desktop":
                    p = Path.home() / "Desktop"
                os.startfile(str(p))  # type: ignore[attr-defined]
            elif kind == "vscode":
                exe = _LAUNCH_CACHE.get("vscode")
                if not exe:
                    import shutil
                    local_app = os.environ.get("LOCALAPPDATA", "")
                    prog_files = os.environ.get("ProgramFiles", r"C:\Program Files")
                    for cand in (
                        str(Path(local_app) / r"Programs\Microsoft VS Code\Code.exe"),
                        str(Path(prog_files) / r"Microsoft VS Code\Code.exe"),
                        shutil.which("code"),
                    ):
                        if cand and Path(cand).exists():
                            exe = str(cand)
                            break
                    if exe:
                        _LAUNCH_CACHE["vscode"] = exe
                if exe:
                    subprocess.Popen([exe], creationflags=_CREATE_NO_WINDOW)
                else:
                    subprocess.Popen(["cmd", "/c", "start", "", "code"], creationflags=_CREATE_NO_WINDOW)
            else:
                exe = _LAUNCH_CACHE.get(val)
                if not exe:
                    import shutil
                    exe = shutil.which(val) or val
                    _LAUNCH_CACHE[val] = exe
                subprocess.Popen([exe])
            nice = _APP_DISPLAY_NAMES.get(key, key.title())
            return ExecutionResult(True, "open_app", f"Opened {nice}.", caption=f"Opened {nice}", data={"app": key})
        except Exception as e:
            return ExecutionResult(False, "open_app", f"Couldn't open {name}: {e}", kind="error")


class CommandEngine:
    """Executes parsed deterministic commands immediately with state verification & telemetry."""

    def __init__(self, default_browser: str = "brave", share_button_names: bool = True):
        self.default_browser = default_browser
        self.share_button_names = share_button_names

    def route(self, text: str) -> Command | None:
        t0_req = new_request_id()
        with tracker.measure("intent.route", req_id=t0_req):
            cmd = CommandParser.parse(text)
            if cmd and cmd.intent not in _FREE_TEXT_INTENTS and len(_RE_MULTI_SPLIT.split(text.strip(" ,.!?"))) > 1:
                return None
            return cmd

    def route_multi(self, text: str) -> tuple[list[Command], str]:
        t0_req = new_request_id()
        with tracker.measure("intent.route_multi", req_id=t0_req):
            return CommandParser.parse_multi(text)

    def try_execute_command(self, cmd: Command, req_id: str = "", target: BrowserTarget | None = None,
                            cancel_ev: Any = None, on_status: Any = None) -> ExecutionResult:
        rid = req_id or new_request_id()
        ok, why = CommandValidator.validate(cmd)
        if not ok:
            return ExecutionResult(False, cmd.intent, why, caption=why, kind="error")
        with tracker.measure("command.exec", req_id=rid, extra=cmd.to_dict()):
            return self._execute(cmd, rid, target=target, cancel_ev=cancel_ev, on_status=on_status)

    def try_execute(self, text: str, req_id: str = "", target: BrowserTarget | None = None,
                    cancel_ev: Any = None, on_status: Any = None) -> ExecutionResult | None:
        rid = req_id or new_request_id()
        with tracker.measure("intent.route", req_id=rid):
            cmd = CommandParser.parse(text)
        if cmd is None:
            return None

        ok, why = CommandValidator.validate(cmd)
        if not ok:
            return ExecutionResult(False, cmd.intent, why, caption=why, kind="error")

        with tracker.measure("command.exec", req_id=rid, extra=cmd.to_dict()):
            return self._execute(cmd, rid, target=target, cancel_ev=cancel_ev, on_status=on_status)

    def _execute(self, cmd: Command, rid: str, target: BrowserTarget | None = None,
                 cancel_ev: Any = None, on_status: Any = None) -> ExecutionResult:
        intent = cmd.intent

        if intent in ("sleep_pc", "lock_pc"):
            from . import power
            getattr(power, intent)()
            msg = "Going to sleep." if intent == "sleep_pc" else "Locked."
            return ExecutionResult(True, intent, msg)

        if intent == "shutdown_pc":
            if cmd.query != SHUTDOWN_PIN:
                msg = "Say or type '6767' (or 'shut down my pc 6767') to confirm shutdown."
                return ExecutionResult(False, intent, msg, caption=msg, kind="caption")
            from . import power
            power.shutdown_pc()
            return ExecutionResult(True, intent, "Shutting down PC.")

        if intent == "win_shortcut":
            from . import power
            ok, msg = power.run_win_shortcut(cmd.query)
            return ExecutionResult(ok, intent, msg, caption=msg, kind="completed" if ok else "error")

        if intent == "camera_photo":
            from . import mouse_engine, power
            r = mouse_engine.click_ui_element("Take photo", cancel_ev=cancel_ev, req_id=rid)
            if not r.get("ok"):
                r = mouse_engine.click_ui_element("Take Photo", cancel_ev=cancel_ev, req_id=rid)
            if not r.get("ok"):
                power.run_win_shortcut("camera_shutter")
            return ExecutionResult(True, intent, "Clicked photo.", data=r)

        if intent == "yt_channel":
            import time as _t
            ch = cmd.query.strip().lstrip("@")
            slug = ch.replace(" ", "")
            url = f"https://www.youtube.com/@{slug}" if " " not in ch else f"https://www.youtube.com/results?search_query={ch.replace(' ', '+')}"
            from .tools.desktop import open_url_in_browser
            open_url_in_browser(url, self.default_browser)
            if (cmd.extra or {}).get("subscribe"):
                _t.sleep(2.2)
                from . import mouse_engine
                sr = mouse_engine.click_ui_element("Subscribe", cancel_ev=cancel_ev, req_id=rid)
                if sr.get("ok"):
                    return ExecutionResult(True, intent, f"Opened YouTube @{slug} and subscribed.", data=sr)
                return ExecutionResult(True, intent, f"Opened YouTube @{slug}. Click Subscribe on the page.", data=sr)
            return ExecutionResult(True, intent, f"Opened YouTube @{slug}.")

        if intent == "yt_subscribe":
            from . import mouse_engine
            r = mouse_engine.click_ui_element("Subscribe", cancel_ev=cancel_ev, req_id=rid)
            if not r.get("ok"):
                return ExecutionResult(False, intent, r.get("error", "Could not find Subscribe button."), kind="error", data=r)
            return ExecutionResult(True, intent, "Subscribed!", data=r)

        if intent == "whatsapp_chat":
            from .whatsapp_skill import WhatsAppSkill
            share_names = bool((cmd.extra or {}).get("share_names", self.share_button_names))
            r = WhatsAppSkill().open_chat(cmd.query, share_names=share_names, cancel_ev=cancel_ev)
            if not r.get("ok"):
                return ExecutionResult(False, intent, r.get("error", f"Could not open {cmd.query}'s WhatsApp chat."), kind="error", data=r)
            who = r.get("contact", cmd.query)
            return ExecutionResult(True, intent, f"Opened {who} chat in WhatsApp.", data=r)

        if intent == "whatsapp_search":
            from .whatsapp_skill import WhatsAppSkill
            share_names = bool((cmd.extra or {}).get("share_names", self.share_button_names))
            r = WhatsAppSkill().search_chats(cmd.query, share_names=share_names, cancel_ev=cancel_ev)
            if not r.get("ok"):
                return ExecutionResult(False, intent, r.get("error", "WhatsApp search failed."), kind="error", data=r)
            matches = [m.get("name", "") for m in (r.get("matches") or []) if m.get("name")]
            msg = f"Found in WhatsApp: {', '.join(matches[:3])}." if matches else f"Searched WhatsApp for {cmd.query}."
            return ExecutionResult(True, intent, msg, data=r)

        if intent in ("whatsapp_send", "whatsapp_call"):
            # Always require explicit confirmation in controller/Gate — never auto-send or auto-call!
            ex = cmd.extra or {}
            if intent == "whatsapp_send":
                msg = f"Confirm sending WhatsApp message to {cmd.query}: \"{ex.get('message', '')}\""
            else:
                kind = "video call" if ex.get("video") else "voice call"
                msg = f"Confirm starting WhatsApp {kind} with {cmd.query}?"
            return ExecutionResult(True, intent, msg, kind="whatsapp_confirm", data={"contact": cmd.query, **ex})

        if intent in ("email_compose", "email_refine", "email_read", "email_save_draft"):
            ex = cmd.extra or {}
            return ExecutionResult(True, intent, cmd.query or intent, kind=intent, data={"query": cmd.query, **ex})

        if intent == "set_language":
            return ExecutionResult(
                True, intent, f"Switching language to {cmd.query}.",
                kind="language",
                data={"language": cmd.query},
            )
        if intent == "gemini_live":
            return ExecutionResult(
                True, intent, "Starting Gemini Live voice-to-voice.",
                kind="gemini_live",
                data={},
            )

        # --- Native Windows Mouse Movement & Clicking (zero LLM!)
        if intent == "mouse_move":
            from . import mouse_engine
            ex = cmd.extra or {}
            if "x" in ex and "y" in ex:
                r = mouse_engine.move_to(ex["x"], ex["y"], cancel_ev=cancel_ev, req_id=rid)
            else:
                r = mouse_engine.move_direction(cmd.query, cancel_ev=cancel_ev, req_id=rid)
            if not r.get("ok"):
                return ExecutionResult(False, intent, r.get("error", "Mouse move failed."), kind="error", data=r)
            return ExecutionResult(True, intent, f"Moved cursor to ({r['x']}, {r['y']}).", data=r)

        if intent == "mouse_click":
            from . import mouse_engine
            ex = cmd.extra or {}
            r = mouse_engine.click(
                x=ex.get("x"),
                y=ex.get("y"),
                button=ex.get("button", "left"),
                clicks=ex.get("clicks", 1),
                cancel_ev=cancel_ev,
                req_id=rid,
            )
            if not r.get("ok"):
                return ExecutionResult(False, intent, r.get("error", "Click failed."), kind="error", data=r)
            kind_lbl = "Double-clicked" if ex.get("clicks", 1) == 2 else ("Right-clicked" if ex.get("button") == "right" else "Clicked")
            return ExecutionResult(True, intent, f"{kind_lbl} at ({r['x']}, {r['y']}).", data=r)

        if intent == "mouse_ui_click":
            from . import mouse_engine
            ex = cmd.extra or {}
            act = ex.get("action", "click")
            idx = int(ex.get("index", 1))
            r = mouse_engine.click_ui_element(cmd.query, action=act, index=idx, cancel_ev=cancel_ev, req_id=rid)
            if not r.get("ok") and cmd.query.lower() in ("search bar", "address bar", "url bar"):
                from .tab_control import browser_tab_shortcut
                br = browser_tab_shortcut("address_bar", target=target, req_id=rid)
                if br.get("ok"):
                    return ExecutionResult(True, intent, "Focused search bar.", data=br)
            if not r.get("ok"):
                return ExecutionResult(False, intent, r.get("error", f"Could not find '{cmd.query}'."), kind="error", data=r)
            return ExecutionResult(True, intent, f"Clicked {r.get('element', cmd.query)}.", data=r)

        # --- Target-locked Browser Tab Control (zero LLM, never closes wrong tab!)
        if intent == "close_tab":
            from .tab_control import close_captured_tab
            r = close_captured_tab(target=target, req_id=rid)
            if not r.get("ok"):
                return ExecutionResult(False, intent, r.get("error", "Could not close tab."), kind="error", data=r)
            tab_name = r.get("tab_title", "tab")
            short = tab_name[:34] + ("..." if len(tab_name) > 34 else "")
            return ExecutionResult(True, intent, f"Closed {short}.", caption=f"Closed tab: {short}", data=r)

        if intent == "tab_shortcut":
            from .tab_control import browser_tab_shortcut
            r = browser_tab_shortcut(cmd.query, target=target, req_id=rid)
            if not r.get("ok"):
                return ExecutionResult(False, intent, r.get("error", "Tab action failed."), kind="error", data=r)
            nice = cmd.query.replace("_", " ").title()
            return ExecutionResult(True, intent, f"Done: {nice}.", caption=f"{nice} ({r.get('browser', 'browser')})", data=r)

        # --- Fast Scroll, Window Control & Web Search (Zero LLM)
        if intent == "mouse_scroll":
            from . import mouse_engine
            r = mouse_engine.scroll(5, cmd.query or "down", cancel_ev=cancel_ev, req_id=rid)
            return ExecutionResult(bool(r.get("ok")), intent, f"Scrolled {cmd.query}.", data=r)

        if intent == "window_action":
            act_w = (cmd.extra or {}).get("action", "focus")
            from .tools import gui as _gui
            hit = _gui._find_window(cmd.query)
            if not hit:
                return ExecutionResult(False, intent, f"No open window matching '{cmd.query}'.", kind="error")
            hwnd, title = hit
            import ctypes as _ct
            u = _ct.windll.user32
            if act_w in ("focus", "switch"):
                _gui._force_foreground(hwnd)
                return ExecutionResult(True, intent, f"Focused {title}.")
            if act_w == "minimize":
                u.ShowWindow(hwnd, _gui._SW_MINIMIZE)
                return ExecutionResult(True, intent, f"Minimized {title}.")
            if act_w == "maximize":
                u.ShowWindow(hwnd, _gui._SW_MAXIMIZE)
                return ExecutionResult(True, intent, f"Maximized {title}.")
            if act_w == "restore":
                u.ShowWindow(hwnd, _gui._SW_RESTORE)
                return ExecutionResult(True, intent, f"Restored {title}.")
            if act_w == "close":
                u.PostMessageW(hwnd, _gui._WM_CLOSE, 0, 0)
                return ExecutionResult(True, intent, f"Closed {title}.")

        if intent == "web_search":
            import urllib.parse as _up
            from .tools.desktop import open_url_in_browser
            from .tools.gui import _SEARCH_URLS
            site = (cmd.extra or {}).get("site", "google").lower().strip()
            if site == "chatgpt":
                url = "https://chatgpt.com"
            else:
                tmpl = _SEARCH_URLS.get(site, _SEARCH_URLS["google"])
                url = tmpl.format(q=_up.quote_plus(cmd.query))
            open_url_in_browser(url, self.default_browser)
            return ExecutionResult(True, intent, f"Searching {site.title()} for {cmd.query}.")

        if intent == "mute_mic":
            return ExecutionResult(
                True, intent, "Mic muted." if cmd.enabled else "Mic unmuted.",
                kind="mute_mic", data={"muted": bool(cmd.enabled)},
            )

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
        if intent in ("get_volume", "set_volume", "adjust_volume", "mute_volume", "unmute_volume",
                      "get_brightness", "set_brightness", "adjust_brightness",
                      "get_wifi", "wifi", "connect_wifi",
                      "get_bluetooth", "bluetooth",
                      "get_dnd", "dnd"):
            from . import system_control as sc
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

        # --- Jarvis-Style Spotify (async window reuse, UIA/Quick Search, no confirmation!)
        if intent == "spotify_open":
            from .spotify_service import spotify_service
            r = spotify_service.open_or_focus(req_id=rid, wait_for_window=False)
            if not r.get("ok"):
                return ExecutionResult(False, intent, r.get("error", "Could not open Spotify."), kind="error", data=r)
            msg = "Focused Spotify." if r.get("reused_window") else "Opened Spotify."
            return ExecutionResult(True, intent, msg, caption=msg, data=r)

        if intent == "spotify_play":
            from .spotify_service import spotify_service
            r = spotify_service.play(cmd.query, req_id=rid, default_browser=self.default_browser)
            if not r.get("ok"):
                return ExecutionResult(False, intent, r.get("error", "Could not play on Spotify."), kind="error", data=r)
            title = r.get("title", cmd.query)
            return ExecutionResult(
                True, intent, f"Playing {title} on Spotify.", caption=f"Spotify · {title}", kind="music", data=r
            )

        # --- Zero-confirmation YouTube music
        if intent == "play_music":
            from .music_service import music_service
            if cmd.query == "__first_cached__":
                r = music_service.next_result(rid, self.default_browser) if music_service.is_playing() else {"ok": False, "error": "Say a song name to play."}
            else:
                r = music_service.play_query(
                    cmd.query,
                    req_id=rid,
                    default_browser=self.default_browser,
                    on_status=on_status,
                    cancel_ev=cancel_ev,
                    emit_state=(on_status is None),
                )
            if not r.get("ok"):
                return ExecutionResult(False, intent, r.get("error", "Could not play music."), kind="error", data=r)
            title = r.get("title", cmd.query)
            return ExecutionResult(True, intent, f"Playing {title}.", caption=f"Playing {title}", kind="music", data=r)

        if intent == "media_control":
            from .music_service import music_service
            from .spotify_service import spotify_service
            if cmd.query == "stop":
                music_service.stop()
                spotify_service.media_key("stop")
                return ExecutionResult(True, intent, "Music stopped.")
            if cmd.query == "next":
                if music_service.is_playing():
                    r = music_service.next_result(rid, self.default_browser)
                    if r.get("ok"):
                        return ExecutionResult(True, intent, f"Playing {r['title']}.", kind="music", data=r)
                spotify_service.media_key("next")
                return ExecutionResult(True, intent, "Skipped to next song.")
            if music_service.is_playing():
                r = music_service.pause_resume()
                if r.get("ok"):
                    st = "Paused" if r.get("paused") else "Resumed"
                    return ExecutionResult(True, intent, f"{st} {r.get('title', 'music')}.", kind="music", data=r)
            spotify_service.media_key("play_pause")
            return ExecutionResult(True, intent, "Toggled playback.")

        # --- Fast App Launch
        if intent == "open_app":
            return _fast_launch_app(cmd.query, default_browser=self.default_browser, req_id=rid)

        # --- Minimize Anu
        if intent == "minimize_anu":
            return ExecutionResult(True, intent, "Hiding Anu.", kind="minimize_ui")

        return ExecutionResult(False, intent, f"Unhandled intent '{intent}'.", kind="error")
