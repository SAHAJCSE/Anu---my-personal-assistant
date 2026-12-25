"""Event-driven controller separating agent/voice/media execution from the Anu UI."""
from __future__ import annotations

import ctypes
import queue
import re
import sys
import threading
from typing import TYPE_CHECKING, Any

from .command_router import CommandEngine, warm_local_app_index
from .providers import FREE_PROVIDERS, make_provider, supports_vision
from .spotify_service import spotify_service
from .telemetry import new_request_id, tracker

if TYPE_CHECKING:
    from .tab_control import BrowserTarget

SPEED_PRESETS = [
    ("1.0× (Normal)", 1.0, "+0%"),
    ("1.1× (Smooth · Default)", 1.1, "+10%"),
    ("1.25×", 1.25, "+25%"),
    ("1.5×", 1.5, "+50%"),
    ("1.75×", 1.75, "+75%"),
    ("2.0× (Fast)", 2.0, "+100%"),
]
SPEED_STEPS = [1.0, 1.1, 1.25, 1.5, 1.75, 2.0]


def speed_to_edge_rate(speed: float) -> str:
    pct = max(0, min(150, int(round((speed - 1.0) * 100))))
    return f"+{pct}%"


def pitch_hz_to_edge(hz: int | float) -> str:
    v = max(-20, min(20, int(round(hz))))
    return f"+{v}Hz" if v >= 0 else f"{v}Hz"


# All 15 voices below were live-verified against Gemini v1beta TTS or Edge-TTS on 2026-12-21.
# Gemini Helium (gemini-helium / gemini-4-helium) is a text model without TTS audio output and is NOT listed here.
VOICE_PRESETS = [
    # --- Gemini v1beta Neural TTS (ultra-realistic, native Hinglish/Hindi-English switching; free-tier rate limit applies)
    ("Aoede · Gemini TTS (Warm Hinglish)", "gemini:Aoede", "+0Hz", "+100%"),
    ("Kore · Gemini TTS (Calm Soft Female)", "gemini:Kore", "+0Hz", "+100%"),
    ("Zephyr · Gemini TTS (Bright Friendly)", "gemini:Zephyr", "+0Hz", "+100%"),
    ("Vindemiatrix · Gemini TTS (Gentle Smooth)", "gemini:Vindemiatrix", "+0Hz", "+100%"),
    # --- Edge Neural TTS · Hindi & Indian Hinglish (Free, Unlimited, Low-Latency)
    ("Swara · Hindi (Natural Female, IN)", "hi-IN-SwaraNeural", "+0Hz", "+10%"),
    ("Ananya · Hindi/Hinglish (Soft Female, IN)", "hi-IN-AnanyaNeural", "+0Hz", "+10%"),
    ("Neerja Expressive · Hinglish (Warm, IN)", "en-IN-NeerjaExpressiveNeural", "+2Hz", "+10%"),
    ("Neerja · Hinglish (Clear, IN)", "en-IN-NeerjaNeural", "+3Hz", "+10%"),
    # --- Edge Neural TTS · Multilingual Hindi-English Switching (Free, Unlimited)
    ("Ava Multilingual · Smooth EN/HI Switch", "en-US-AvaMultilingualNeural", "+2Hz", "+10%"),
    ("Emma Multilingual · Soft EN/HI Switch", "en-US-EmmaMultilingualNeural", "+2Hz", "+10%"),
    # --- Edge Neural TTS · Soft Conversational Feminine (Free, Unlimited)
    ("Jenny · Sweet & Warm (US)", "en-US-JennyNeural", "+4Hz", "+100%"),
    ("Aria · Expressive Soft (US)", "en-US-AriaNeural", "+2Hz", "+100%"),
    ("Ana · Cute Girl (US)", "en-US-AnaNeural", "+4Hz", "+100%"),
    ("Sonia · Warm Clear (UK)", "en-GB-SoniaNeural", "+2Hz", "+100%"),
    ("Maisie · Cute Girl (UK)", "en-GB-MaisieNeural", "+2Hz", "+100%"),
    ("Libby · Gentle Friendly (UK)", "en-GB-LibbyNeural", "+2Hz", "+100%"),
]

VOICE_PREVIEW_SAMPLE = "Hi Sahaj! Aaj main tumhari help karungi, smoothly English aur Hindi dono mein baat kar sakti hoon."

MODEL_CHOICES = [
    "gemini-3.5-flash-lite",
    "gemini-2.5-flash-lite",
    "gemini-2.5-flash",
    "gemini-3.5-flash",
    "gemini-3.6-flash",
]
WHISPER_CHOICES = ["tiny", "base", "small"]
LANGUAGE_CHOICES = [
    ("Hinglish (Hindi + English)", "hinglish"),
    ("Hindi (हिंदी)", "hindi"),
    ("English Only", "english"),
]


def _clean_caption_text(text: str) -> str:
    import re
    s = re.sub(r"[*_`#]", "", text or "")
    s = re.sub(r"\s+", " ", s).strip()
    return s


def describe_tool_action(name: str, args: dict[str, Any] | None) -> tuple[str, str]:
    """Return (short_action_line, caption) for an actual tool call."""
    a = args or {}
    if name == "open_app":
        app = str(a.get("name", "app")).strip()
        return f"Opening {app}...", f"Opening {app}..."
    if name == "open_url":
        url = str(a.get("url", "")).lower()
        if "youtube" in url:
            return "Opening YouTube...", "Opening YouTube..."
        if "spotify" in url:
            return "Opening Spotify...", "Opening Spotify..."
        return "Opening browser...", "Opening link in browser..."
    if name == "see_screen":
        return "Looking at your screen...", "Capturing screen..."
    if name == "click_at":
        return f"Clicking at ({a.get('x', '?')}, {a.get('y', '?')})...", "Clicking button on screen..."
    if name == "type_text":
        txt = str(a.get("text", ""))[:24]
        return f"Typing \"{txt}\"...", f"Typing \"{txt}\"..."
    if name == "press_key":
        k = str(a.get("keys", ""))
        return f"Pressing {k}...", f"Pressing {k}..."
    if name == "scroll_screen":
        return "Scrolling screen...", "Scrolling..."
    if name == "focus_window":
        w = str(a.get("title", "window"))
        return f"Switching to {w}...", f"Focusing {w}..."
    if name == "minimize_window":
        w = str(a.get("title", "window"))
        return f"Minimizing {w}...", f"Minimizing {w}..."
    if name == "maximize_window":
        w = str(a.get("title", "window"))
        return f"Maximizing {w}...", f"Maximizing {w}..."
    if name == "restore_window":
        w = str(a.get("title", "window"))
        return f"Restoring {w}...", f"Restoring {w}..."
    if name == "close_window":
        w = str(a.get("title", "window"))
        return f"Closing {w}...", f"Closing {w}..."
    if name == "list_open_windows":
        return "Checking open windows...", "Checking open windows..."
    if name == "browser_action":
        act = str(a.get("action", "action")).replace("_", " ")
        if act == "close tab":
            return "Closing tab...", "Closing browser tab..."
        return f"Browser · {act}", f"Performing browser {act}..."
    if name == "search_web":
        q = str(a.get("query", "")).strip()
        s = str(a.get("site", "google")).capitalize()
        return f"Searching {s}...", f"Searching {s} for {q}..."
    if name == "open_site":
        site = str(a.get("name", "site")).strip()
        if "potd" in site.lower():
            return "Opening POTD...", "Opening today's Problem of the Day in Brave..."
        return f"Opening {site}...", f"Opening {site} in Brave..."
    if name == "play_youtube_music":
        q = str(a.get("query", "music")).strip()
        return f"Playing {q}...", f"Playing {q} from YouTube..."
    if name in ("set_volume", "increase_volume", "decrease_volume", "get_volume", "mute_volume", "unmute_volume"):
        val = a.get("value", a.get("amount", ""))
        return "Adjusting volume...", f"Volume {val}%..." if name == "set_volume" else f"Updating volume..."
    if name in ("set_brightness", "increase_brightness", "decrease_brightness", "get_brightness"):
        val = a.get("value", a.get("amount", ""))
        return "Adjusting brightness...", f"Brightness {val}%..." if name == "set_brightness" else "Updating brightness..."
    if name in ("set_wifi", "get_wifi_state"):
        return "Wi-Fi...", "Updating Wi-Fi state..."
    if name in ("set_bluetooth", "get_bluetooth_state"):
        return "Bluetooth...", "Updating Bluetooth state..."
    if name in ("set_dnd", "get_dnd_state"):
        return "Do Not Disturb...", "Updating Do Not Disturb..."
    if name == "media_control":
        act = str(a.get("action", "media")).replace("_", " ")
        return f"Media · {act}", f"Sending media command: {act}"
    if name == "run_command":
        cmd = str(a.get("command", ""))[:28]
        return f"Running {cmd}...", f"Running command: {cmd}"
    if name == "add_task":
        return "Adding task...", "Saving task..."
    if name == "set_reminder":
        return "Setting reminder...", "Setting reminder..."
    if name == "remember_fact":
        return "Saving memory...", "Remembering that..."
    if name == "calculate":
        expr = str(a.get("expression", "")).strip()
        return f"Calculating {expr}...", f"Calculating {expr}..."
    if name == "gmail_list_emails":
        return "Checking Gmail...", "Checking Gmail inbox..."
    if name == "gmail_read_email":
        return "Reading email...", "Reading Gmail message..."
    if name == "email_draft":
        return "Drafting email...", "Drafting email..."
    if name == "email_send":
        return "Sending email...", f"Sending email to {a.get('to', '')}..."
    if name == "calendar_list_events":
        return "Checking Calendar...", "Checking Google Calendar & reminders..."
    if name == "calendar_create_event":
        return "Adding event...", f"Creating Calendar event: {a.get('title', '')}..."
    if name == "drive_search_files":
        return "Searching Drive...", f"Searching Google Drive for {a.get('query', 'files')}..."
    if name == "drive_open_file":
        return "Opening Drive file...", f"Opening '{a.get('query', 'file')}' from Drive..."
    if name in ("todo_list_tasks", "todo_add_task", "todo_complete_task", "todo_open_app"):
        return "Microsoft To Do...", f"Updating Microsoft To Do..."
    if name == "integration_open_window":
        svc = str(a.get("service", "integration")).strip()
        return f"Opening {svc} window...", f"Opening {svc} in a separate window..."
    return f"Running {name}...", f"Working on {name.replace('_', ' ')}..."


def detect_media_window() -> tuple[str, str] | None:
    """Detect an active Spotify / YouTube / VLC media window title on Windows."""
    if not sys.platform.startswith("win"):
        return None
    user32 = ctypes.windll.user32
    found: list[tuple[str, str]] = []
    EnumProc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def _cb(hwnd, _lp):
        if user32.IsWindowVisible(hwnd):
            n = user32.GetWindowTextLengthW(hwnd)
            if n > 0:
                buf = ctypes.create_unicode_buffer(n + 1)
                user32.GetWindowTextW(hwnd, buf, n + 1)
                t = buf.value.strip()
                low = t.lower()
                if " - " in t and ("spotify" in low or "youtube" in low or "vlc" in low):
                    parts = t.split(" - ")
                    source = parts[-1].replace("Google Chrome", "YouTube").strip()[:26]
                    title = parts[0].strip()[:26]
                    if title and title.lower() not in ("spotify", "youtube"):
                        found.append((title, source or "Playing"))
                elif low.startswith("spotify") and "free" not in low:
                    pass
        return True

    try:
        user32.EnumWindows(EnumProc(_cb), 0)
    except Exception:
        return None
    return found[0] if found else None


def send_media_key(action: str) -> None:
    if not sys.platform.startswith("win"):
        return
    vk_map = {
        "play_pause": 0xB3,
        "next": 0xB0,
        "previous": 0xB1,
        "mute": 0xAD,
        "volume_up": 0xAF,
        "volume_down": 0xAE,
    }
    vk = vk_map.get(action)
    if vk:
        user32 = ctypes.windll.user32
        user32.keybd_event(vk, 0, 0, 0)
        user32.keybd_event(vk, 0, 2, 0)


_SILENT_ACTION_INTENTS = frozenset({
    "open_app", "open_url", "open_site", "open_folder", "whatsapp_chat",
    "close_tab", "tab_shortcut", "win_shortcut", "volume", "brightness",
    "wifi", "bluetooth", "dnd", "mouse_move", "mouse_click", "mouse_scroll",
    "sleep_pc", "lock_pc", "shutdown_pc", "camera_photo", "youtube_subscribe",
})

_RE_SCREEN_SCAN_TRIGGER = re.compile(
    r"\b(?:see|look(?:\s+at)?|watch|check|inspect|read|scan|dekho|dekh)\s+(?:the\s+|my\s+)?screen\b"
    r"|\b(?:on|from)\s+(?:the\s+|my\s+)?(?:screen|feed)\b"
    r"|\bscreenshot\b",
    re.I,
)


class AgentController:
    """Owns all background execution and emits UI events onto `events` queue."""

    def __init__(self, settings=None):
        self.settings = settings
        self.events: queue.Queue = queue.Queue()

        self.agent = None
        self.mem = None
        self.gate = None
        self.ctx = None
        self.sched = None
        self.speaker = None
        self.listener = None
        self._listener_lock = threading.Lock()

        self.busy = False
        self._pending_shutdown = False
        self.hands_free = False
        self.listening_once = False
        self.mic_muted = False
        self.wake_word_enabled = False
        self.music_playing = False
        self.voice_out = False
        self.barge_in = False
        self.noise_cancellation = True
        self.see_screen_enabled = True
        self.share_button_names = True
        self.auto_approve = True
        self.auto_memory = True
        self.language = "hinglish"
        self.whisper_model = "tiny"
        self.tts_voice = "en-IN-NeerjaExpressiveNeural"
        self.tts_speed = 1.1
        self.tts_pitch_hz = 2
        self.tts_volume = 100
        self.live_session = None
        self.live_active = False
        self.live_model = (getattr(settings, "live_model", "gemini-4-live") if settings else "gemini-4-live") or "gemini-4-live"
        self.live_voice = (getattr(settings, "live_voice", "Aoede") if settings else "Aoede") or "Aoede"
        self.live_mode_default = bool(getattr(settings, "live_mode", False)) if settings else False
        self.live_volume = 100
        self.mic_device: int | None = None
        self.mic_status: str = "unknown"  # "unknown" | "granted" | "denied" | "unavailable"
        self.mic_detail: str = ""
        self._captured_target: BrowserTarget | None = None
        self._partial_lock = threading.Lock()
        self._partial_latest: bytes | None = None
        self._partial_busy = False
        self._partial_gen = 0
        self.opacity = 0.85
        self.always_on_top = True
        self.position = "top"
        self.accent_theme = "blue"
        self.ui_style = "liquid_glass"
        self.active_provider = "gemini"
        self.auto_fallback = True
        self.autostart = False
        self.last_prompt = ""
        self.user_name = "Sahaj"
        self._gemini_client = None
        self._provider_cache: dict[str, Any] = {}
        self.engine = CommandEngine(default_browser="brave")

        self._closing = False
        self._cancel_ev = threading.Event()
        self._hf_stop = threading.Event()
        self._wake_stop = threading.Event()
        self._mic_lock = threading.Lock()
        self._pending_prompts: list[tuple[str, threading.Event | None]] = []
        self._pending_gate: tuple[threading.Event, dict] | None = None
        self._turn_seq = 0
        self._email_agent = None
        self._current_email_draft = None
        self.computer_use = None
        self._integrations = None
        self._recent_launch_lock = threading.Lock()
        self._recent_launch_cmds: dict[str, float] = {}

    def get_computer_use(self):
        if self.computer_use is None:
            from .computer_use import ComputerUseEngine
            self.computer_use = ComputerUseEngine(
                gate=self.gate,
                on_state_change=lambda st: self._emit("screen_activity", st.cursor_active, st.current_step),
            )
        return self.computer_use

    def get_integrations_manager(self):
        if self._integrations is None:
            from .integrations import IntegrationsManager
            d_dir = self.settings.data_dir if self.settings else Path("data")
            self._integrations = IntegrationsManager(d_dir)
        return self._integrations

    def get_integration_status(self) -> dict[str, dict[str, Any]]:
        return self.get_integrations_manager().status_summary()

    def get_history_entries(self, limit: int = 80) -> list[dict[str, Any]]:
        if self.mem is None:
            return []
        try:
            return self.mem.history_entries(limit=limit)
        except Exception:
            return []

    def _log_turn_activity(
        self,
        user_msg: str,
        actions: list[str] | None = None,
        reply_msg: str = "",
        status: str = "completed",
        provider: str = "",
    ) -> None:
        if self.mem is None or not user_msg:
            return
        try:
            self.mem.log_activity(user_msg, actions=actions, reply_msg=reply_msg, status=status, provider=provider)
        except Exception:
            pass

    def open_integration_window(self, service: str, new_window: bool = True) -> dict[str, Any]:
        pref = getattr(self.settings, "default_browser", "brave") if self.settings else "brave"
        res = self.get_integrations_manager().open_in_window(service, browser=pref, new_window=new_window)
        if res.get("ok"):
            self._log_turn_activity(
                f"Open {res.get('label', service)} window",
                actions=[f"Opened {res.get('label', service)} ({res.get('window', '')})"],
                reply_msg=f"Opened {res.get('label', service)}.",
                status="completed",
                provider="integrations",
            )
        return res

    def disconnect_integration(self, service: str) -> bool:
        ok = self.get_integrations_manager().disconnect(service)
        self._emit("integrations_updated")
        return ok

    def connect_integration_async(self, service: str) -> None:
        def _bg():
            mgr = self.get_integrations_manager()
            if service == "ms_todo":
                r = mgr.connect_microsoft_todo()
            elif service == "google_all":
                r = mgr.connect_google_services(["gmail", "gcalendar", "gdrive"])
            else:
                r = mgr.connect_google_services([service])
            self._emit("integrations_updated")
            self._emit("integration_auth_status", bool(r.get("ok")), str(r.get("message") or r.get("error") or ""))
        threading.Thread(target=_bg, daemon=True, name="anu-oauth").start()

    def get_email_agent(self):
        if self._email_agent is None:
            from .email_agent import EmailAgent
            d_dir = self.settings.data_dir if self.settings else Path("data")
            a_dirs = self.settings.allowed_dirs if self.settings else []
            self._email_agent = EmailAgent(d_dir, a_dirs)
        return self._email_agent

    def start(self) -> None:
        threading.Thread(target=self._warmup, daemon=True, name="anu-warmup").start()

    def _emit(self, kind: str, *payload) -> None:
        self.events.put((kind, *payload))

    # ------------------------------------------------------------------ Background warmup
    def _warmup(self) -> None:
        try:
            from .config import settings as default_settings
            from .memory import Memory
            from .permissions import Gate
            from .context import Context
            from .scheduler import ReminderScheduler
            from .agent import Agent
            from .music_service import music_service
            from .startup import is_autostart_enabled, trim_working_set

            self.autostart = is_autostart_enabled()
            music_service.set_state_callback(
                lambda title, artist, playing: (
                    self._emit("live_status", f"Playing {title}...", self._format_done_caption(f"Playing '{title}' on YouTube."))
                    if self.live_active
                    else self._emit("music", title, artist, playing)
                )
            )

            if self.settings is None:
                self.settings = default_settings
            mem = Memory(self.settings.db_path)
            self._seed_projects(mem)
            self.mem = mem
            try:
                import yaml
                prof_p = self.settings.config_dir / "profile.yaml"
                if prof_p.exists():
                    prof = yaml.safe_load(prof_p.read_text(encoding="utf-8")) or {}
                    self.user_name = str(prof.get("name") or "Sahaj").strip()
            except Exception:
                pass

            # Load persisted preferences (captions-only, low-RAM fast profile)
            self.auto_approve = (mem.get_meta("approvals") or self.settings.approvals) == "off"
            self.auto_memory = mem.engine.is_auto_memory_enabled() if hasattr(mem, "engine") else True
            self.language = (mem.get_meta("language") or getattr(self.settings, "language", "hinglish")).lower()
            if self.language not in ("english", "hinglish", "hindi"):
                self.language = "hinglish"
            self.settings.language = self.language
            self.whisper_model = mem.get_meta("whisper_model") or "tiny"
            if self.whisper_model not in WHISPER_CHOICES:
                self.whisper_model = "tiny"
            self.noise_cancellation = (mem.get_meta("noise_cancellation") != "0")
            self.see_screen_enabled = (mem.get_meta("see_screen") != "0")
            self.share_button_names = (mem.get_meta("share_button_names") != "0")
            self.engine.share_button_names = self.share_button_names
            # Voice-to-voice output is removed: answers appear directly in captions.
            self.voice_out = False
            self.speaker = None
            self.wake_word_enabled = False
            self.hands_free = False
            self.live_model = mem.get_meta("live_model") or getattr(self.settings, "live_model", "gemini-4-live") or "gemini-4-live"
            self.live_voice = mem.get_meta("live_voice") or getattr(self.settings, "live_voice", "Aoede") or "Aoede"
            self.live_mode_default = (mem.get_meta("live_mode") == "1") if mem.get_meta("live_mode") is not None else bool(getattr(self.settings, "live_mode", False))
            lv_raw = mem.get_meta("live_volume")
            if lv_raw and lv_raw.isdigit():
                self.live_volume = max(0, min(100, int(lv_raw)))
            saved_model = mem.get_meta("gemini_model")
            if saved_model:
                self.settings.gemini_model = saved_model
            self.always_on_top = (mem.get_meta("always_on_top") != "0")
            self.auto_fallback = (mem.get_meta("auto_fallback") != "0")
            saved_prov = (mem.get_meta("provider") or self.settings.provider or "gemini").lower()
            if saved_prov not in FREE_PROVIDERS or not self.settings.get_api_key(saved_prov):
                saved_prov = next((p for p in FREE_PROVIDERS if self.settings.get_api_key(p)), "gemini")
            self.active_provider = saved_prov
            self.settings.provider = saved_prov
            self.position = mem.get_meta("position") or "top"
            self.accent_theme = mem.get_meta("accent_theme") or "blue"
            saved_style = (mem.get_meta("ui_style") or "liquid_glass").lower()
            self.ui_style = saved_style if saved_style in ("liquid_glass", "mac_island", "white_minimal") else "liquid_glass"
            op = mem.get_meta("opacity")
            if op:
                try:
                    self.opacity = max(0.20, min(1.0, float(op)))
                except ValueError:
                    pass
            md = mem.get_meta("mic_device")
            if md and md.isdigit():
                self.mic_device = int(md)

            self.gate = Gate(ask=self._gate_ask, auto_approve=self.auto_approve)
            self.ctx = Context(
                memory=mem,
                gate=self.gate,
                settings=self.settings,
                notify=lambda m: self._emit("reminder", m),
            )
            self._emit("prefs")

            self.agent = Agent(self.ctx, provider=make_provider(self.settings, self.active_provider))
            self.sched = ReminderScheduler(mem, lambda m: self._emit("reminder", m))
            self.sched.start()

            self._emit("ready")

            if self._pending_prompts:
                pending = list(self._pending_prompts)
                self._pending_prompts.clear()
                for text, ev in pending:
                    self.submit_prompt(text, ev)
        except Exception as e:
            self._emit("init_error", str(e))
            return

        # Pre-warm local app index for <50ms app launching, check mic, and pre-warm Gemini TLS.
        warm_local_app_index()
        if self.settings and self.settings.gemini_api_key:
            threading.Thread(target=self._prewarm_http, daemon=True, name="anu-tls-prewarm").start()
        from .voice import check_mic_permission
        self.mic_status, self.mic_detail = check_mic_permission(self.mic_device)
        self._emit("mic_permission", self.mic_status, self.mic_detail)
        if self.mic_status == "granted":
            self._emit("mic_ready", "cloud-stt")
        trim_working_set()

    def _prewarm_http(self) -> None:
        try:
            from .providers import _get_http_session
            sess = _get_http_session()
            if self.settings and self.settings.gemini_api_key:
                sess.get(
                    "https://generativelanguage.googleapis.com/v1beta/models",
                    headers={"x-goog-api-key": self.settings.gemini_api_key},
                    timeout=4,
                )
        except Exception:
            pass

    def _format_done_caption(self, msg: str) -> str:
        s = (msg or "").strip()
        if not s:
            return f"Done {self.user_name}." if self.user_name else "Done."
        if not self.user_name or s.lower().startswith(("done", "here", "sorry", "error", "cancelled")):
            return s
        body = s[0].lower() + s[1:] if len(s) > 1 and not s[:2].isupper() else s
        return f"Done {self.user_name}, {body}"

    def _seed_projects(self, mem) -> None:
        if mem.get_meta("seeded"):
            return
        import yaml
        p = self.settings.config_dir / "seed_projects.yaml"
        if p.exists():
            for item in yaml.safe_load(p.read_text(encoding="utf-8")) or []:
                mem.upsert_project(item["name"], item.get("kind"), item.get("status"), item.get("notes"))
        mem.set_meta("seeded", "1")

    def _gate_ask(self, description: str, allow_always: bool) -> str:
        ev = threading.Event()
        holder = {"ans": "n"}
        self._pending_gate = (ev, holder)
        self._emit("gate_ask", description, allow_always)
        ev.wait()
        self._pending_gate = None
        return holder["ans"]

    def answer_gate(self, ans: str) -> None:
        if self._pending_gate:
            ev, holder = self._pending_gate
            holder["ans"] = ans
            ev.set()

    # ------------------------------------------------------------------ Voice & Mic
    def ensure_listener(self, silent: bool = False) -> bool:
        with self._listener_lock:
            if self.listener is not None and getattr(self.listener, "model_size", None) == self.whisper_model:
                return True
            if not silent:
                self._emit("caption", f"Loading {self.whisper_model} speech model...")
            try:
                from .voice import Listener
                self.listener = Listener(self.whisper_model)
                self._emit("mic_ready", self.whisper_model)
                return True
            except Exception as e:
                if not silent:
                    self._emit("error", f"Mic unavailable: {e}")
                return False

    def speak(self, text: str) -> None:
        # Voice-to-voice output removed: answers are rendered directly in captions.
        return

    def preview_voice(self, voice_id: str | None = None, text: str | None = None) -> None:
        if not self.speaker:
            return
        vid = voice_id or self.tts_voice
        self.speaker.preview(
            text or VOICE_PREVIEW_SAMPLE,
            voice=vid,
            pitch=pitch_hz_to_edge(self.tts_pitch_hz),
            rate=speed_to_edge_rate(self.tts_speed),
            volume=self.tts_volume / 100.0,
        )

    def listen_caption(self) -> str:
        return ""

    def refresh_mic_permission(self) -> tuple[str, str]:
        from .voice import check_mic_permission
        self.mic_status, self.mic_detail = check_mic_permission(self.mic_device)
        self._emit("mic_permission", self.mic_status, self.mic_detail)
        return self.mic_status, self.mic_detail

    def toggle_mute(self, force: bool | None = None) -> bool:
        """Mute or unmute microphone + speech output (Ctrl+Space+M)."""
        target = (not self.mic_muted) if force is None else bool(force)
        if target == self.mic_muted:
            return self.mic_muted
        self.mic_muted = target
        if self.live_session is not None and self.live_active:
            try:
                self.live_session.set_muted(self.mic_muted)
            except Exception:
                pass
            self._emit("mute_state", self.mic_muted)
            self._emit("live_status", "Mic Muted" if self.mic_muted else f"Live · {self.live_model}", "")
            return self.mic_muted
        if self.mic_muted:
            self.listening_once = False
            self._hf_stop.set()
            self._wake_stop.set()
            if self.speaker:
                self.speaker.interrupt()
            if not self.busy:
                self._emit("state", "idle", "")
            self._emit("mute_state", True)
            self._emit("caption", "Mic muted (Ctrl+Space+M to unmute)")
        else:
            self._emit("mute_state", False)
            self._emit("caption", "Mic unmuted")
            if self.hands_free and not self._closing and self.mic_status == "granted":
                self._hf_stop.clear()
                threading.Thread(target=self._hands_free_worker, daemon=True, name="anu-handsfree").start()
            elif self.wake_word_enabled and not self._closing and self.mic_status == "granted":
                self._start_wake_listener()
        return self.mic_muted

    def start_live_voice(self) -> None:
        """Start bidirectional Gemini Live voice-to-voice conversation."""
        if self.live_active and self.live_session is not None:
            return
        gem_key = (self.settings.gemini_api_key if self.settings else "") or ""
        if not gem_key:
            self._emit("error", "Add a Gemini API key in Settings for Gemini Live.")
            return
        if self.mic_status != "granted":
            status, detail = self.refresh_mic_permission()
            if status != "granted":
                self._emit("error", detail)
                return

        self._cancel_ev.set()
        self._hf_stop.set()
        self._wake_stop.set()
        self.listening_once = False
        self.hands_free = False
        self.busy = False
        if self.speaker:
            self.speaker.interrupt()

        from .gemini_live import GeminiLiveSession

        sess = GeminiLiveSession(
            api_key=gem_key,
            ctx=self.ctx,
            model=self.live_model,
            voice=self.live_voice,
            volume=self.live_volume / 100.0,
            barge_in=True,
            see_screen=self.see_screen_enabled,
            mic_device=self.mic_device,
            on_event=self._on_live_event,
        )
        sess.mic_muted = self.mic_muted
        self.live_session = sess
        self.live_active = True
        self._emit("state", "live", f"Connecting · {self.live_model}...")
        sess.start()

    def stop_live_voice(self, silent: bool = False) -> None:
        """Stop an active Gemini Live voice-to-voice session."""
        was_active = self.live_active or self.live_session is not None
        self.live_active = False
        sess = self.live_session
        self.live_session = None
        if sess is not None:
            try:
                sess.stop()
            except Exception:
                pass
        if was_active and not silent and not self._closing:
            self._emit("state", "idle", "")

    def toggle_live_voice(self, force: bool | None = None) -> None:
        target = (not self.live_active) if force is None else bool(force)
        if target:
            self.start_live_voice()
        else:
            self.stop_live_voice()

    def send_live_text(self, text: str) -> bool:
        if self.live_active and self.live_session is not None:
            self.live_session.send_text(text)
            return True
        return False

    def _on_live_event(self, kind: str, *payload) -> None:
        if self._closing:
            return
        if kind == "live_connected":
            mdl = payload[0] if payload else self.live_model
            self._emit("live_status", f"Live · {mdl}", "Speak naturally...")
            return
        if kind == "live_status":
            self._emit("live_status", payload[0] if payload else "", payload[1] if len(payload) > 1 else "")
            return
        if kind == "live_error":
            self.live_active = False
            self.live_session = None
            self._emit("error", payload[0] if payload else "Gemini Live failed.")
            return
        if kind == "live_ended":
            if self.live_active:
                self.live_active = False
                self.live_session = None
                self._emit("state", "idle", "")
            return
        self._emit(kind, *payload)

    def listen_once(self) -> None:
        if self.live_active:
            self.stop_live_voice()
            return
        if self.live_mode_default and self.settings and self.settings.gemini_api_key:
            self.start_live_voice()
            return
        if self.mic_muted:
            self._emit("caption", "Mic is muted (press Ctrl+Space+M to unmute).")
            return
        if self.hands_free:
            # Keep Hands-Free alive! Just interrupt current speech so mic listens immediately.
            if self.speaker:
                self.speaker.interrupt()
            self._cancel_ev.set()
            self.busy = False
            self._emit("state", "listening", "")
            return
        if self.busy:
            self.cancel()
            return
        if self.listening_once:
            self._hf_stop.set()
            self.listening_once = False
            self._emit("state", "idle", "")
            return
        if self.mic_status != "granted":
            status, detail = self.refresh_mic_permission()
            if status != "granted":
                self._emit("error", detail)
                return
        # Stop wake-word listener immediately so it releases the mic without 2-4s lock contention.
        self._wake_stop.set()
        self.listening_once = True
        self._hf_stop.clear()
        if self.speaker:
            self.speaker.interrupt()
        self._emit("state", "listening", "")
        threading.Thread(target=self._single_listen_worker, daemon=True, name="anu-listen").start()

    def _snapshot_target(self) -> None:
        """Capture exact active browser hwnd & tab title at the instant speech begins."""
        from .tab_control import capture_active_target
        self._captured_target = capture_active_target()

    def _on_speech_onset(self) -> None:
        """Snapshot active window and show live listening caption immediately when speech starts."""
        self._snapshot_target()
        self._emit("stt_partial", "Listening...")

    def _submit_partial_audio(self, wav_bytes: bytes) -> None:
        """Single-slot non-blocking live partial STT caption worker (drops stale chunks)."""
        with self._partial_lock:
            self._partial_latest = wav_bytes
            gen = self._partial_gen
            if self._partial_busy:
                return
            self._partial_busy = True
        threading.Thread(target=self._partial_worker, args=(gen,), daemon=True, name="anu-stt-partial").start()

    def _partial_worker(self, start_gen: int) -> None:
        from .voice import transcribe_gemini_rest, transcribe_groq_whisper
        while True:
            with self._partial_lock:
                wav = self._partial_latest
                self._partial_latest = None
                gen = self._partial_gen
                if wav is None or self._closing:
                    self._partial_busy = False
                    return
                if gen != start_gen:
                    # A new utterance started while we were blocked in network I/O; adopt latest gen.
                    start_gen = gen
            try:
                txt = ""
                groq_key = self.settings.groq_api_key if self.settings else ""
                gem_key = self.settings.gemini_api_key if self.settings else ""
                if groq_key:
                    txt = transcribe_groq_whisper(wav, groq_key, lang_mode=self.language, timeout=4.0)
                elif self.listener is not None:
                    import io, wave, numpy as np
                    with wave.open(io.BytesIO(wav), "rb") as wf:
                        pcm = np.frombuffer(wf.readframes(wf.getnframes()), dtype="<i2").astype("float32") / 32767.0
                    txt = self.listener.transcribe(pcm, lang_mode=self.language)
                elif gem_key:
                    mdl = (self.settings.gemini_model if self.settings else "") or "gemini-3.5-flash-lite"
                    txt = transcribe_gemini_rest(wav, gem_key, model=mdl, lang_mode=self.language, partial=True, timeout=5.0)
                if self._is_silence_or_noise_transcript(txt):
                    continue
                if txt and gen == self._partial_gen and (self.listening_once or self.hands_free) and not self._closing:
                    self._emit("stt_partial", txt)
            except Exception:
                pass

    @staticmethod
    def _is_silence_or_noise_transcript(txt: str) -> bool:
        s = (txt or "").strip().lower().strip(" .,!?;:\"'`~-")
        if not s or len(s) < 2:
            return True
        if s in (
            "no_speech", "no speech", "silence", "none", "n/a", "inaudible",
            "<noise>", "[noise]", "(noise)", "<silence>", "[silence]", "(silence)",
            "<inaudible>", "[inaudible]", "(inaudible)",
            "uh", "um", "hmm", "hm", "ah", "oh", "eh", "shh", "you",
            "thank you", "thanks for watching", "subtitle", "music", "applause",
            "background noise", "static", "breathing", "cough",
        ):
            return True
        if not any(ch.isalnum() for ch in s):
            return True
        return False

    def _transcribe_final_audio(self, wav_bytes: bytes) -> str:
        from .voice import is_groq_stt_available, transcribe_gemini_rest, transcribe_groq_whisper

        # 1. Fastest cloud STT (0 MB local model RAM, ~150-300ms): Groq Whisper Turbo (skipped if blocked/403)
        groq_key = self.settings.groq_api_key if self.settings else ""
        if is_groq_stt_available(groq_key):
            try:
                with tracker.measure("asr.final"):
                    txt = transcribe_groq_whisper(wav_bytes, groq_key, lang_mode=self.language)
                if not self._is_silence_or_noise_transcript(txt):
                    return txt
            except Exception:
                pass

        # 2. Direct Gemini Transcribe REST STT (~635ms warm, 0 MB extra RAM)
        gem_key = self.settings.gemini_api_key if self.settings else ""
        if gem_key:
            try:
                mdl = (self.settings.gemini_model if self.settings else "") or "gemini-3.5-flash-lite"
                with tracker.measure("asr.final"):
                    txt = transcribe_gemini_rest(wav_bytes, gem_key, model=mdl, lang_mode=self.language, partial=False)
                if not self._is_silence_or_noise_transcript(txt):
                    return txt
            except Exception:
                pass

        # 3. Injected Gemini SDK client (if passed in tests)
        gc_client = self._gemini_client or (getattr(self.agent.provider, "client", None) if self.agent else None)
        if gc_client is not None:
            try:
                from google.genai import types
                lang_note = (
                    "Hindi (Devanagari script)" if self.language == "hindi"
                    else ("English" if self.language == "english" else "the exact language spoken (auto-detect Hindi, English, Hinglish, etc.)")
                )
                with tracker.measure("asr.final"):
                    mdl = (self.settings.gemini_model if self.settings else "") or "gemini-3.5-flash-lite"
                    r = gc_client.models.generate_content(
                        model=mdl,
                        contents=[types.Content(role="user", parts=[
                            types.Part.from_bytes(data=wav_bytes, mime_type="audio/wav"),
                            types.Part(text=(
                                f"Auto-detect the user's spoken language and transcribe ONLY clear human speech directed at the assistant in {lang_note}. "
                                "If there is silence, fan/room noise, breathing, coughing, clicks, background chatter, or no clear words, "
                                "reply EXACTLY: NO_SPEECH. Never guess or repeat previous requests."
                            )),
                        ])],
                        config=types.GenerateContentConfig(max_output_tokens=48),
                    )
                txt = (r.text or "").strip().strip('"\'')
                if not self._is_silence_or_noise_transcript(txt):
                    return txt
            except Exception:
                pass

        # 4. Lazy local Whisper fallback ONLY when cloud STT is unavailable/offline
        if self.listener is not None or self.ensure_listener(silent=True):
            if self.listener is not None:
                try:
                    import io, wave, numpy as np
                    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
                        pcm = np.frombuffer(wf.readframes(wf.getnframes()), dtype="<i2").astype("float32") / 32767.0
                    with tracker.measure("asr.final"):
                        txt = self.listener.transcribe(pcm, lang_mode=self.language)
                    return "" if self._is_silence_or_noise_transcript(txt) else txt
                except Exception:
                    return ""
        return ""

    def _handle_recorded_utterance(self, wav_bytes: bytes, target: BrowserTarget | None,
                                   done_ev: threading.Event | None = None,
                                   is_hands_free: bool = False) -> None:
        """Show finalized transcript immediately, drop silence/noise safely (NEVER repeat previous tasks!)."""
        with self._partial_lock:
            self._partial_gen += 1
            self._partial_latest = None
        # Ignore ultra-short noise clicks/blips (<0.45s PCM WAV = ~14,400 bytes)
        if not wav_bytes or len(wav_bytes) < 14400:
            if done_ev:
                done_ev.set()
            if not is_hands_free:
                self._emit("state", "idle", "")
            return
        # Show Thinking UI immediately as recording finishes (0 ms dead air while STT runs!)
        self._emit("state", "understanding", "Thinking...")
        transcript = self._transcribe_final_audio(wav_bytes)
        if self._hf_stop.is_set() or self._closing:
            if done_ev:
                done_ev.set()
            return
        if transcript:
            cmd = self.engine.route(transcript)
            if cmd is not None:
                self._emit("stt_final", f"{transcript}  ·  Command recognized")
                self.submit_prompt(transcript, done_ev=done_ev, target=target, preserve_caption=True)
                return
            self._emit("stt_final", transcript)
            self.submit_prompt(transcript, done_ev=done_ev, target=target, preserve_caption=True)
            return
        # CRITICAL FIX: Silence / noise MUST NEVER fall through to submit_audio()!
        # Previously, calling submit_audio() on silence caused Gemini to hallucinate or re-run previous tasks.
        if done_ev:
            done_ev.set()
        if not is_hands_free:
            self._emit("state", "idle", "")

    def _single_listen_worker(self) -> None:
        from .voice import audio_to_wav_bytes, is_groq_stt_available, play_chime, record_utterance
        self._snapshot_target()
        with self._partial_lock:
            self._partial_gen += 1
            self._partial_latest = None
        threading.Thread(target=play_chime, args=("start",), daemon=True).start()
        try:
            groq_ok = bool(self.settings and is_groq_stt_available(self.settings.groq_api_key))
            with self._mic_lock:
                audio = record_utterance(
                    wait_start=7.5,
                    silence=0.28,
                    max_seconds=22.0,
                    stop_ev=self._hf_stop,
                    on_level=lambda r: self._emit("level", r),
                    on_speech_start=self._on_speech_onset,
                    on_partial_audio=self._submit_partial_audio if groq_ok else None,
                    partial_interval=0.50,
                    device=self.mic_device,
                    noise_cancel=self.noise_cancellation,
                )
            if self._hf_stop.is_set() or self._closing:
                return
            if audio is None:
                self._emit("state", "idle", "")
                return
            wav_bytes = audio_to_wav_bytes(audio)
            self._handle_recorded_utterance(wav_bytes, target=self._captured_target, is_hands_free=False)
        except Exception as e:
            msg = str(e)
            if any(k in msg.lower() for k in ("access", "denied", "permission", "privacy")):
                self.mic_status = "denied"
                self.mic_detail = "Microphone access is denied. Enable it in Windows Settings → Privacy → Microphone."
                self._emit("mic_permission", self.mic_status, self.mic_detail)
                self._emit("error", self.mic_detail)
            else:
                self._emit("error", f"Mic error: {msg}")
        finally:
            self.listening_once = False
            if self.wake_word_enabled and not self.hands_free and not self._closing and self.mic_status == "granted":
                self._start_wake_listener()

    def toggle_hands_free(self, force: bool | None = None) -> None:
        target = (not self.hands_free) if force is None else force
        if target == self.hands_free:
            return
        self.hands_free = target
        if self.mem:
            self.mem.set_meta("hands_free", "1" if self.hands_free else "0")
        self._emit("prefs")
        if not self.hands_free:
            self._hf_stop.set()
            if self.speaker:
                self.speaker.interrupt()
            if not self.busy:
                self._emit("state", "idle", "")
            if self.wake_word_enabled and not self._closing:
                self._start_wake_listener()
            return
        # Stop wake listener cleanly so it never fights Hands-Free for the microphone
        self._wake_stop.set()
        self._hf_stop.clear()
        if self.speaker:
            self.speaker.interrupt()
        self._emit("state", "listening", "")
        threading.Thread(target=self._hands_free_worker, daemon=True, name="anu-handsfree").start()

    def _hands_free_worker(self) -> None:
        from .voice import audio_to_wav_bytes, is_groq_stt_available, play_chime, record_utterance

        threading.Thread(target=play_chime, args=("start",), daemon=True).start()

        shown_listening = True
        had_completed = False
        err_streak = 0
        while self.hands_free and not self._hf_stop.is_set() and not self._closing:
            if self.mic_muted or self.busy or (self.speaker and self.speaker.is_speaking()):
                shown_listening = False
                self._hf_stop.wait(0.10)
                continue
            if not shown_listening:
                self._emit("state", "listening", "__keep__" if had_completed else "")
                shown_listening = True
            try:
                groq_ok = bool(self.settings and is_groq_stt_available(self.settings.groq_api_key))
                with self._mic_lock:
                    audio = record_utterance(
                        wait_start=4.0,
                        silence=0.28,
                        max_seconds=22.0,
                        stop_ev=self._hf_stop,
                        on_level=lambda r: self._emit("level", r),
                        on_speech_start=self._on_speech_onset,
                        on_partial_audio=self._submit_partial_audio if groq_ok else None,
                        partial_interval=0.50,
                        device=self.mic_device,
                        noise_cancel=self.noise_cancellation,
                    )
                err_streak = 0
            except Exception as e:
                # Never kill Hands-Free on a transient Windows PortAudio/driver hiccup — retry cleanly.
                err_streak += 1
                shown_listening = False
                if err_streak >= 3:
                    self._emit("caption", f"Mic busy, retrying... ({str(e)[:40]})")
                self._hf_stop.wait(0.6)
                continue
            if not self.hands_free or self._hf_stop.is_set() or self._closing:
                break
            if audio is None:
                # Auto-end live voice when no sound is heard
                self.hands_free = False
                if self.mem:
                    self.mem.set_meta("hands_free", "0")
                self._emit("prefs")
                self._emit("state", "idle", "__keep__" if had_completed else "")
                if self.wake_word_enabled and not self._closing and self.mic_status == "granted":
                    self._start_wake_listener()
                break

            shown_listening = False
            wav_bytes = audio_to_wav_bytes(audio)
            done_ev = threading.Event()
            self._handle_recorded_utterance(wav_bytes, target=self._captured_target, done_ev=done_ev, is_hands_free=True)
            done_ev.wait()
            had_completed = True
            if self.speaker:
                self.speaker.wait()

    def test_mic(self) -> None:
        def _run():
            from .voice import audio_to_wav_bytes, record_utterance
            self._emit("mic_test", "Speak now (3s)...")
            try:
                audio = record_utterance(
                    wait_start=4.0,
                    silence=0.65,
                    max_seconds=5.0,
                    on_level=lambda r: self._emit("level", r),
                    device=self.mic_device,
                )
                if audio is None:
                    self._emit("mic_test", "No speech detected (check mic volume/mute).")
                    return
                wav_bytes = audio_to_wav_bytes(audio)
                txt = self._transcribe_final_audio(wav_bytes)
                if txt:
                    self._emit("mic_test", f"Heard: {txt!r}")
                else:
                    self._emit("mic_test", f"Mic OK! Captured {len(wav_bytes)} bytes.")
            except Exception as e:
                self._emit("mic_test", f"Mic error: {e}")
        threading.Thread(target=_run, daemon=True, name="anu-mictest").start()

    # ------------------------------------------------------------------ Agent Execution
    def submit_audio(self, wav_bytes: bytes, done_ev: threading.Event | None = None) -> None:
        if self.agent is None:
            self._emit("state", "understanding", "Starting Anu...")
            if done_ev:
                done_ev.set()
            return
        if self.speaker:
            self.speaker.interrupt()
        self._cancel_ev.clear()
        self._turn_seq += 1
        seq = self._turn_seq
        self.busy = True
        self._emit("state", "understanding", "Understanding your voice...")
        threading.Thread(target=self._run_agent_audio, args=(seq, wav_bytes, done_ev), daemon=True, name="anu-voice-chat").start()

    # ------------------------------------------------------------------ "Hey Anu" Wake Word
    def _start_wake_listener(self) -> None:
        self._wake_stop.clear()
        threading.Thread(target=self._wake_worker, daemon=True, name="anu-wake").start()

    def _wake_worker(self) -> None:
        from google.genai import types
        from .voice import audio_to_wav_bytes, play_chime, record_utterance

        wake_list = [w for w in (getattr(self.settings, "wake_words", None) or []) if len(w.split()) >= 2]
        if not wake_list:
            wake_list = ["hey anu", "hi anu", "oye anu", "abee anu", "sun anu"]
        wake_phrases = ", ".join(repr(w) for w in wake_list)
        prompt = (
            "You are a wake-word detector for an assistant named 'Anu'. "
            f"Valid wake phrases include: {wake_phrases} (including elongated forms like 'hii anu', 'heyy anu', 'hi anu'). "
            "IGNORE songs, music, YouTube videos, TV, coughing, background chatter, or words that merely sound similar (like 'a new', 'and you', 'menu', 'I know'). "
            "If the speaker is NOT clearly and intentionally calling Anu directly, reply EXACTLY: IGNORE. "
            "If they clearly called a wake phrase with NO task/command after it, reply EXACTLY: WAKE. "
            "If they clearly called a wake phrase AND gave a complete command right after it, reply EXACTLY: CMD: <command>. "
            "When in doubt, reply IGNORE."
        )
        while self.wake_word_enabled and not self._wake_stop.is_set() and not self._closing:
            speaking = bool(self.speaker and self.speaker.is_speaking())
            if self.mic_muted or self.busy or self.hands_free or self.listening_once or speaking or self.agent is None:
                self._wake_stop.wait(0.20)
                continue
            try:
                if not self._mic_lock.acquire(blocking=False):
                    self._wake_stop.wait(0.25)
                    continue
                try:
                    audio = record_utterance(
                        wait_start=1.2,
                        silence=0.40,
                        max_seconds=3.2,
                        threshold=None,  # adaptive mic threshold so normal-volume "hii anu" wakes reliably
                        stop_ev=self._wake_stop,
                        device=self.mic_device,
                    )
                finally:
                    self._mic_lock.release()
            except Exception:
                self._wake_stop.wait(0.8)
                continue
            if self._wake_stop.is_set() or self._closing or self.busy or self.hands_free or self.listening_once:
                continue
            if audio is None or len(audio) < 6400:  # ignore <0.4s clicks/blips
                continue
            try:
                wav = audio_to_wav_bytes(audio)
                gc_client = self._gemini_client or getattr(self.agent.provider, "client", None)
                if gc_client is None:
                    self._wake_stop.wait(1.0)
                    continue
                r = gc_client.models.generate_content(
                    model="gemini-3.5-flash-lite",
                    contents=[types.Content(role="user", parts=[
                        types.Part.from_bytes(data=wav, mime_type="audio/wav"),
                        types.Part(text=prompt),
                    ])],
                    config=types.GenerateContentConfig(max_output_tokens=20),
                )
                ans = (r.text or "").strip()
                up = ans.upper()
                if self._wake_stop.is_set() or self._closing or self.busy or self.hands_free or self.listening_once:
                    continue
                if up.startswith("WAKE"):
                    play_chime("start")
                    self._emit("state", "listening", self.listen_caption())
                    self.listen_once()
                elif up.startswith("CMD:"):
                    cmd = ans[4:].strip()
                    if len(cmd) >= 4:
                        play_chime("start")
                        self._emit("state", "listening", f"Heard: {cmd}")
                        self._wake_stop.wait(0.85)
                        self.submit_prompt(cmd)
            except Exception:
                self._wake_stop.wait(0.8)

    def _run_agent_audio(self, seq: int, wav_bytes: bytes, done_ev: threading.Event | None,
                         tried_providers: set[str] | None = None) -> None:
        used_media = False
        live_buf = ""
        tool_actions: list[str] = []
        try:
            def on_delta(d: str) -> None:
                nonlocal live_buf
                if seq != self._turn_seq or self._cancel_ev.is_set():
                    return
                if "NO_SPEECH" in d:
                    return
                live_buf += d
                clean = _clean_caption_text(live_buf)
                if clean:
                    self._emit("live_caption", clean)

            def on_tool(name: str, args: dict) -> None:
                nonlocal used_media
                if seq != self._turn_seq or self._cancel_ev.is_set():
                    return
                if name == "media_control":
                    used_media = True
                self._emit_tool_scan_events(name, args)
                action, caption = describe_tool_action(name, args)
                tool_actions.append(action.rstrip("."))
                self._emit("working", action, caption)

            reply = self.agent.chat_audio(wav_bytes, mime_type="audio/wav", on_text=on_delta, on_tool=on_tool, cancel_ev=self._cancel_ev)
            if seq != self._turn_seq or self._cancel_ev.is_set():
                return
            if not reply or reply.strip() == "NO_SPEECH":
                if not self.hands_free:
                    self._emit("state", "idle", "")
                return
            full_clean = _clean_caption_text(reply)
            self._log_turn_activity("[voice message]", actions=tool_actions, reply_msg=full_clean, status="completed", provider=self.active_provider)
            if used_media:
                info = detect_media_window() or ("Playing Media", "Media Control")
                self.music_playing = True
                self._emit("music", info[0], info[1], True)
            else:
                self._emit("completed", full_clean or "Your request is completed.")
        except Exception as e:
            code = getattr(e, "code", None)
            tried = set(tried_providers or ())
            tried.add(self.active_provider)
            if self.auto_fallback and code in (429, 500, 502, 503, 404) and seq == self._turn_seq and not self._cancel_ev.is_set():
                nxt = self._next_configured_provider(exclude=tried)
                if nxt:
                    self._emit("caption", f"{self.active_provider} busy — switching to {nxt}...")
                    self.switch_provider(nxt)
                    self._run_agent_audio(seq, wav_bytes, done_ev, tried_providers=tried)
                    return
            if seq == self._turn_seq and not self._cancel_ev.is_set():
                from .memory import redact_secrets
                msg = f"{type(e).__name__}: {redact_secrets(str(e))[:140]}"
                self._emit("error", msg)
        finally:
            if seq == self._turn_seq:
                self.busy = False
            if done_ev:
                done_ev.set()
    def submit_prompt(self, text: str, done_ev: threading.Event | None = None,
                      target: BrowserTarget | None = None, preserve_caption: bool = False) -> None:
        text = text.strip()
        if not text:
            if done_ev:
                done_ev.set()
            return
        if self._pending_shutdown:
            from .command_router import _RE_SHUTDOWN_PIN
            self._pending_shutdown = False
            if _RE_SHUTDOWN_PIN.search(text):
                text = "shut down my pc 6767"
            elif text.strip().lower() in ("no", "cancel", "stop", "nahi", "mat karo", "abort"):
                msg = "Shutdown cancelled."
                self._emit("completed", msg)
                self.speak(msg)
                if done_ev:
                    done_ev.set()
                return
        self.last_prompt = text
        rid = new_request_id()

        # Module 5/8: Fast deterministic command router runs FIRST (zero LLM round-trip!).
        cmds, followup = self.engine.route_multi(text)
        if cmds:
            cap_target = target
            if cap_target is None and any(c.intent in ("close_tab", "tab_shortcut") for c in cmds):
                from .tab_control import capture_active_target
                cap_target = capture_active_target()

            if len(cmds) == 1:
                cmd = cmds[0]
                if not followup and cmd.intent in ("open_app", "spotify_open", "web_search"):
                    d_key = f"{cmd.intent}:{cmd.query.strip().lower()}:{(cmd.extra or {}).get('site', '')}"
                    now_ts = time.monotonic()
                    with self._recent_launch_lock:
                        last_ts = self._recent_launch_cmds.get(d_key, 0.0)
                        if (now_ts - last_ts) < 2.0:
                            if done_ev:
                                done_ev.set()
                            return
                        self._recent_launch_cmds[d_key] = now_ts
                if cmd.intent == "shutdown_pc" and cmd.query != "6767":
                    self._pending_shutdown = True
                    msg = "Confirm shutdown: say or type 6767."
                    self._emit("caption", msg)
                    self.speak(msg)
                    if done_ev:
                        done_ev.set()
                    return
                if cmd.intent == "gemini_live":
                    if done_ev and not followup:
                        done_ev.set()
                    self.start_live_voice()
                    return
                if cmd.intent in ("spotify_play", "spotify_open"):
                    if done_ev and not followup:
                        done_ev.set()
                    self._emit("caption", f"Spotify: {cmd.query or 'Opening'}...")
                    threading.Thread(
                        target=self._run_spotify_async, args=(cmd.intent, cmd.query, rid),
                        daemon=True, name="anu-spotify",
                    ).start()
                    if followup:
                        self.submit_prompt(followup, done_ev=done_ev, target=cap_target, preserve_caption=True)
                    return
                if self.speaker:
                    self.speaker.interrupt()
                self._cancel_ev.clear()
                self._turn_seq += 1
                seq = self._turn_seq
                self.busy = True
                if cmd.intent == "play_music":
                    self._emit("working", "Opening YouTube...", f"Opening YouTube for '{cmd.query}'...")
                else:
                    step_label = f"{cmd.intent.replace('_', ' ').title()}..."
                    self._emit("working", step_label, "__keep__" if preserve_caption else step_label)
                threading.Thread(
                    target=self._run_deterministic, args=(seq, text, rid, cap_target, None if followup else done_ev, bool(followup)),
                    daemon=True, name="anu-cmd",
                ).start()
                if followup:
                    self._start_llm_followup(followup, done_ev=done_ev, preserve_caption=True)
                return

            # Multi-task deterministic batch (e.g. "open gfg and code chef and codeforces and youtube tab")
            if self.speaker:
                self.speaker.interrupt()
            self._cancel_ev.clear()
            self._turn_seq += 1
            seq = self._turn_seq
            self.busy = True
            self._emit("state", "working", "__keep__" if preserve_caption else f"Running {len(cmds)} tasks...")
            threading.Thread(
                target=self._run_deterministic_batch,
                args=(seq, cmds, rid, cap_target, None if followup else done_ev, bool(followup)),
                daemon=True, name="anu-cmd",
            ).start()
            if followup:
                self._start_llm_followup(followup, done_ev=done_ev, preserve_caption=True)
            return

        if self.agent is None:
            self._pending_prompts.append((text, done_ev))
            self._emit("state", "understanding", "__keep__" if preserve_caption else "Starting Anu...")
            return

        if self.speaker:
            self.speaker.interrupt()
        self._cancel_ev.clear()
        self._turn_seq += 1
        seq = self._turn_seq
        self.busy = True
        self._emit("state", "understanding", "Thinking...")
        threading.Thread(target=self._run_agent, args=(seq, text, done_ev), daemon=True, name="anu-chat").start()

    def _run_spotify_async(self, intent: str, query: str, rid: str) -> None:
        try:
            if intent == "spotify_open":
                r = spotify_service.open_or_focus(req_id=rid, wait_for_window=False)
                if r.get("ok"):
                    msg = self._format_done_caption("Focused Spotify." if r.get("reused_window") else "Opened Spotify.")
                    self._emit("completed", msg)
                else:
                    self._emit("error", r.get("error", "Could not open Spotify."))
                return
            r = spotify_service.play(
                query,
                req_id=rid,
                default_browser="brave",
                on_status=lambda m: self._emit("working", m, m),
            )
            if r.get("ok"):
                title = r.get("title", query)
                self.music_playing = True
                done_txt = self._format_done_caption(f"Playing '{title}' on Spotify.")
                self._emit("music", title, "Spotify", True, done_txt)
            else:
                msg = r.get("error", "Could not play on Spotify.")
                if msg != "Cancelled.":
                    self._emit("error", msg)
        except Exception as e:
            from .memory import redact_secrets
            self._emit("error", f"Spotify error: {redact_secrets(str(e))[:100]}")

    def _start_llm_followup(self, text: str, done_ev: threading.Event | None = None,
                            preserve_caption: bool = True) -> None:
        if self.agent is None:
            self._pending_prompts.append((text, done_ev))
            return
        self._turn_seq += 1
        seq = self._turn_seq
        self.busy = True
        self._emit("state", "understanding", "__keep__" if preserve_caption else "Understanding your request...")
        threading.Thread(target=self._run_agent, args=(seq, text, done_ev), daemon=True, name="anu-chat").start()

    def _run_deterministic_batch(self, seq: int, cmds: list, rid: str, target: BrowserTarget | None,
                                 done_ev: threading.Event | None, has_followup: bool = False) -> None:
        messages: list[str] = []
        any_ok = False
        try:
            with tracker.measure("total.command_to_action", req_id=rid):
                for cmd in cmds:
                    if self._cancel_ev.is_set() or (not has_followup and seq != self._turn_seq):
                        return
                    if cmd.intent == "whatsapp_chat":
                        cmd.extra["share_names"] = self.share_button_names
                    res = self.engine.try_execute_command(cmd, req_id=rid, target=target, cancel_ev=self._cancel_ev)
                    if res.ok:
                        any_ok = True
                    if res.message:
                        messages.append(res.message)
            if self._cancel_ev.is_set() or (not has_followup and seq != self._turn_seq):
                return
            summary = " ".join(messages) if messages else "Done."
            if any_ok:
                done_msg = self._format_done_caption(summary)
                self._log_turn_activity(
                    " + ".join(c.raw or c.intent for c in cmds),
                    actions=[f"{c.intent}: {c.query}".strip(": ") for c in cmds],
                    reply_msg=done_msg,
                    status="completed",
                    provider="router",
                )
                self._emit("completed", done_msg)
            else:
                self._log_turn_activity(
                    " + ".join(c.raw or c.intent for c in cmds),
                    actions=[c.intent for c in cmds],
                    reply_msg=summary,
                    status="error",
                    provider="router",
                )
                self._emit("error", summary)
                self.speak(summary)
        except Exception as e:
            if not self._cancel_ev.is_set():
                from .memory import redact_secrets
                self._emit("error", f"{type(e).__name__}: {redact_secrets(str(e))[:120]}")
        finally:
            if not has_followup and seq == self._turn_seq:
                self.busy = False
            if done_ev:
                done_ev.set()

    def _run_deterministic(self, seq: int, text: str, rid: str, target: BrowserTarget | None,
                           done_ev: threading.Event | None, has_followup: bool = False) -> None:
        try:
            def _on_step(msg: str) -> None:
                if not self._cancel_ev.is_set() and (has_followup or seq == self._turn_seq):
                    self._emit("working", msg, msg)

            with tracker.measure("total.command_to_action", req_id=rid):
                try:
                    res = self.engine.try_execute(
                        text, req_id=rid, target=target, cancel_ev=self._cancel_ev, on_status=_on_step
                    )
                except TypeError:
                    res = self.engine.try_execute(text, req_id=rid, target=target, cancel_ev=self._cancel_ev)
            if self._cancel_ev.is_set() or (not has_followup and seq != self._turn_seq) or res is None:
                return
            if not res.ok and res.data.get("needs_vision") and self.agent is not None and not has_followup:
                self._emit("state", "understanding", "Looking at screen...")
                self._run_agent(seq, text, done_ev)
                return
            if res.kind == "mute_mic":
                self.toggle_mute(bool(res.data.get("muted", True)))
                return
            if res.kind == "language":
                lang = str(res.data.get("language") or "hinglish").lower()
                self.set_pref("language", lang)
                msg_map = {
                    "hindi": "ठीक है, अब मैं हिंदी में बात करूँगी।",
                    "english": "Got it, I'll speak and caption in English now.",
                    "hinglish": "Theek hai, ab main Hinglish mein baat karungi.",
                }
                msg = msg_map.get(lang, msg_map["hinglish"])
                self._emit("completed", msg)
                self.speak(msg)
                return
            if res.kind == "gemini_live":
                self.start_live_voice()
                return
            if res.kind == "memory":
                self._handle_memory_command(res.intent, res.data)
                return
            if res.kind == "speech_speed":
                mode = res.data.get("mode")
                if mode == "absolute":
                    spd = float(res.data.get("value") or 2.0)
                else:
                    delta = int(res.data.get("delta") or 1)
                    idx = min(range(len(SPEED_STEPS)), key=lambda i: abs(SPEED_STEPS[i] - self.tts_speed))
                    spd = SPEED_STEPS[max(0, min(len(SPEED_STEPS) - 1, idx + delta))]
                self.set_pref("tts_speed", spd)
                msg = f"Speaking speed set to {spd:g}x."
                self._emit("completed", msg)
                self.speak(msg)
                return
            if res.kind == "minimize_ui":
                self._emit("minimize_ui")
                self.speak(res.message)
                return
            if res.kind == "music":
                title = res.data.get("title", "YouTube Music")
                artist = res.data.get("channel", "Playing")
                playing = not res.data.get("paused", False) and res.intent != "media_control" or (res.intent == "media_control" and not res.data.get("paused", True))
                self.music_playing = bool(playing)
                done_txt = self._format_done_caption(res.message or f"Playing '{title}' on YouTube.")
                self._emit("music", title, artist, self.music_playing, done_txt)
                return
            if res.kind == "whatsapp_confirm":
                from .whatsapp_skill import WhatsAppSkill
                wa = WhatsAppSkill()
                data = res.data or {}
                ok_auth = self.confirm_ui(res.message, allow_always=False)
                if not ok_auth:
                    msg = "Cancelled WhatsApp action."
                    self._emit("completed", msg)
                    self.speak(msg)
                    return
                if res.intent == "whatsapp_send":
                    r = wa.send_message(
                        data.get("contact", ""), data.get("message", ""),
                        approved=True, share_names=self.share_button_names, cancel_ev=self._cancel_ev,
                    )
                else:
                    r = wa.start_call(
                        data.get("contact", ""), video=bool(data.get("video")),
                        approved=True, share_names=self.share_button_names, cancel_ev=self._cancel_ev,
                    )
                if r.get("ok"):
                    msg = f"Done: {data.get('contact', '')}."
                    self._emit("completed", msg)
                else:
                    msg = r.get("error", "WhatsApp action failed.")
                    self._emit("error", msg)
                    self.speak(msg)
                return
            if res.kind in ("email_compose", "email_refine", "email_read", "email_save_draft"):
                self._handle_email_command(res.kind, res.data or {})
                return
            if res.ok:
                done_msg = self._format_done_caption(res.message)
                self._log_turn_activity(
                    text,
                    actions=[f"{res.intent}: {res.query}".strip(": ")],
                    reply_msg=done_msg,
                    status="completed",
                    provider="router",
                )
                self._emit("completed", done_msg)
                if res.intent not in _SILENT_ACTION_INTENTS:
                    self.speak(res.message)
            else:
                self._log_turn_activity(text, actions=[res.intent], reply_msg=res.message, status="error", provider="router")
                self._emit("error", res.message)
                self.speak(res.message)
        except Exception as e:
            if seq == self._turn_seq and not self._cancel_ev.is_set():
                from .memory import redact_secrets
                self._emit("error", f"{type(e).__name__}: {redact_secrets(str(e))[:120]}")
        finally:
            if seq == self._turn_seq:
                self.busy = False
            if done_ev:
                done_ev.set()

    def _handle_memory_command(self, intent: str, data: dict[str, Any]) -> None:
        if not self.mem or not hasattr(self.mem, "engine"):
            self._emit("error", "Local memory is not ready yet.")
            return
        eng = self.mem.engine
        q = str(data.get("query") or "").strip()
        try:
            if intent == "memory_save":
                r = eng.save(content=q, importance=0.82, confidence=0.92, source="voice_or_text")
                st = "Already remembered" if r["status"] == "duplicate" else ("Updated memory" if r["status"] == "updated" else "Saved to memory")
                msg = f"{st}: {q}."
                self._emit("completed", msg)
                self.speak(msg)
            elif intent == "memory_search":
                hits = eng.retrieve(query=q, limit=5, update_access=True)
                if not hits:
                    msg = f"I don't have anything saved about {q} yet."
                else:
                    msg = "Here's what I remember: " + "; ".join(h["content"] for h in hits[:3]) + "."
                self._emit("completed", msg)
                self.speak(msg)
            elif intent == "memory_list":
                rows = eng.list_active(limit=6)
                if not rows:
                    msg = "Your local memory is empty right now."
                else:
                    msg = f"You have {sum(eng.categories().values())} memories. Top: " + "; ".join(r["content"] for r in rows[:3]) + "."
                self._emit("completed", msg)
                self.speak(msg)
            elif intent == "memory_export":
                out = self.settings.data_dir / "backups" / "anu_memories_export.json"
                r = eng.export_json(out)
                msg = f"Exported {r['exported_count']} memories to {out.name}."
                self._emit("completed", msg)
                self.speak(msg)
            elif intent == "memory_toggle":
                en = bool(data.get("enabled", True))
                self.set_pref("auto_memory", en)
                msg = f"Automatic memory {'enabled' if en else 'disabled'}."
                self._emit("completed", msg)
                self.speak(msg)
            elif intent == "memory_forget":
                hits = eng.retrieve(query=q, limit=3, update_access=False)
                if not hits or hits[0].get("similarity", 0.0) < 0.20:
                    msg = f"I couldn't find a clear memory matching '{q}' to forget."
                    self._emit("error", msg)
                    self.speak(msg)
                    return
                victim = hits[0]
                d = eng.delete(victim["id"])
                if d.get("ok") and d.get("verified"):
                    msg = f"Deleted and verified: {victim['content']}."
                    self._emit("completed", msg)
                else:
                    msg = d.get("error", "Could not verify deletion.")
                    self._emit("error", msg)
                self.speak(msg)
        except Exception as e:
            from .memory import redact_secrets
            msg = f"Memory error: {redact_secrets(str(e))[:100]}"
            self._emit("error", msg)
            self.speak(msg)

    def _email_llm_fn(self, prompt: str) -> str:
        if self.agent is None:
            return ""
        try:
            turn = self.agent.provider.complete("You are a concise, accurate email drafting assistant.", [], None, max_tokens=320)
            return turn.text
        except Exception:
            return ""

    def _handle_email_command(self, kind: str, data: dict[str, Any]) -> None:
        from .email_agent import validate_email_address
        ag = self.get_email_agent()
        if kind == "email_compose":
            raw_to = str(data.get("to") or "").strip()
            to_addr = raw_to if validate_email_address(raw_to) else ""
            instr = str(data.get("query") or "").strip()
            if raw_to and not to_addr:
                instr = f"To {raw_to}: {instr}".strip()
            draft, err = ag.draft_from_prompt(instr, to=to_addr, provider="gmail")
            if err or draft is None:
                self._emit("error", err or "Could not draft email.")
                return
            self._current_email_draft = draft
            self._emit("email_draft", draft)
            msg = "Email draft ready. Review and approve to send."
            self._emit("completed", msg)
            self.speak(msg)
        elif kind == "email_refine":
            if self._current_email_draft is None:
                self._emit("error", "No active email draft to update.")
                return
            draft = ag.refine_draft(self._current_email_draft, str(data.get("query") or ""))
            self._current_email_draft = draft
            self._emit("email_draft", draft)
            self._emit("completed", "Updated email draft.")
        elif kind == "email_read":
            if self._current_email_draft is None:
                self._emit("caption", "No email draft is open right now.")
                return
            d = self._current_email_draft
            self._emit("completed", f"Subject: {d.subject} — {d.body}")
        elif kind == "email_save_draft":
            if self._current_email_draft is None:
                self._emit("error", "No email draft to save.")
                return
            r = ag.save_draft(self._current_email_draft)
            msg = r.get("message") or r.get("error") or "Draft saved."
            self._emit("completed" if r.get("ok") else "error", msg)
            self.speak(msg)

    def save_email_draft(self, draft) -> dict[str, Any]:
        self._current_email_draft = draft
        return self.get_email_agent().save_draft(draft)

    def approve_send_email(self, draft) -> dict[str, Any]:
        self._current_email_draft = draft
        return self.get_email_agent().send_draft(draft, approved=True)

    def retry_last(self) -> None:
        if self.last_prompt and not self.busy:
            self.submit_prompt(self.last_prompt)

    def cancel(self) -> None:
        self._cancel_ev.set()
        self._pending_shutdown = False
        self.listening_once = False
        if self.live_active or self.live_session is not None:
            self.stop_live_voice(silent=True)
        with self._partial_lock:
            self._partial_gen += 1
            self._partial_latest = None
        if not self.hands_free:
            self._hf_stop.set()
        if self._pending_gate:
            self.answer_gate("n")
        if self.speaker:
            self.speaker.interrupt()
        spotify_service.cancel()
        self.busy = False
        self._turn_seq += 1
        self._emit("state", "idle", "")
        self._emit("scan_screen", "stop", "")
        if self.wake_word_enabled and not self.hands_free and not self._closing and self.mic_status == "granted":
            self._start_wake_listener()

    def end_voice_conversation(self) -> None:
        """Immediately end an active live voice conversation (single-turn or hands-free)."""
        if self.hands_free:
            self.hands_free = False
            if self.mem:
                self.mem.set_meta("hands_free", "0")
            self._emit("prefs")
        self._hf_stop.set()
        self.cancel()

    def _capture_screen_for_brain(self) -> list[tuple[bytes, str]]:
        """Capture a crisp normalized-grid JPEG screenshot when the active model supports vision."""
        if not self.see_screen_enabled or self.agent is None:
            return []
        prov = getattr(self.agent.provider, "name", self.active_provider)
        model = getattr(self.agent.provider, "model", "") or (
            self.settings.get_model(prov) if self.settings else ""
        )
        if not supports_vision(prov, model):
            return []
        try:
            import io
            import mss
            from PIL import Image
            from .tools import gui as _gui

            _gui._ensure_dpi_aware()
            with mss.MSS() as sct:
                mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
                shot = sct.grab(mon)
                img = Image.frombytes("RGB", shot.size, shot.rgb)
            vx, vy = int(mon.get("left", 0)), int(mon.get("top", 0))
            sw, sh = img.size
            if img.width > 1280:
                nh = max(1, int(round(img.height * 1280 / img.width)))
                img = img.resize((1280, nh), Image.Resampling.BILINEAR)
            _gui._LAST_SCREEN = (vx, vy, sw, sh, 1000, 1000)
            img = _gui._draw_coord_ruler(img)
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=62)
            return [(buf.getvalue(), "image/jpeg")]
        except Exception:
            return []

    def _emit_tool_scan_events(self, name: str, args: dict[str, Any] | None) -> None:
        """Show HUD scanner overlay for see_screen or target-lock reticle for visual click_at."""
        a = args or {}
        if name == "see_screen":
            self._emit("scan_screen", "start", "ANU VISION · SCANNING")
        elif name == "click_at" and "x" in a and "y" in a:
            try:
                from .tools import gui as _gui
                sx, sy = _gui._map_coords(int(a["x"]), int(a["y"]))
                self._emit("scan_target", sx, sy, "TARGET LOCKED")
            except Exception:
                pass

    def _run_agent(self, seq: int, text: str, done_ev: threading.Event | None,
                   tried_providers: set[str] | None = None) -> None:
        used_media = False
        live_buf = ""
        tool_actions: list[str] = []
        if self.see_screen_enabled and _RE_SCREEN_SCAN_TRIGGER.search(text or ""):
            self._emit("scan_screen", "start", "ANU VISION · SCANNING")
        screen_att = self._capture_screen_for_brain()
        try:
            def on_delta(d: str) -> None:
                nonlocal live_buf
                if seq != self._turn_seq or self._cancel_ev.is_set():
                    return
                live_buf += d
                clean = _clean_caption_text(live_buf)
                if clean:
                    self._emit("live_caption", clean)

            def on_tool(name: str, args: dict) -> None:
                nonlocal used_media
                if seq != self._turn_seq or self._cancel_ev.is_set():
                    return
                if name == "media_control":
                    used_media = True
                self._emit_tool_scan_events(name, args)
                action, caption = describe_tool_action(name, args)
                tool_actions.append(action.rstrip("."))
                self._emit("working", action, caption)

            try:
                reply = self.agent.chat(
                    text, on_text=on_delta, on_tool=on_tool,
                    attachments=screen_att or None, cancel_ev=self._cancel_ev,
                )
            except TypeError:
                # Backwards-compatible fallback for mocked/simple Agent doubles in unit tests
                reply = self.agent.chat(text, on_text=on_delta, on_tool=on_tool)
            except Exception as img_err:
                if (
                    screen_att
                    and getattr(img_err, "code", None) == 400
                    and not self._cancel_ev.is_set()
                    and "thought_signature" not in str(img_err).lower()
                ):
                    reply = self.agent.chat(text, on_text=on_delta, on_tool=on_tool, cancel_ev=self._cancel_ev)
                else:
                    raise
            if seq != self._turn_seq or self._cancel_ev.is_set():
                return
            full_clean = _clean_caption_text(reply)
            self._log_turn_activity(
                text,
                actions=tool_actions,
                reply_msg=full_clean or "Your request is completed.",
                status="completed",
                provider=self.active_provider,
            )
            if used_media:
                info = detect_media_window() or ("Playing Media", "Media Control")
                self.music_playing = True
                self._emit("music", info[0], info[1], True)
            else:
                self._emit("completed", full_clean or "Your request is completed.")
        except Exception as e:
            code = getattr(e, "code", None)
            tried = set(tried_providers or ())
            tried.add(self.active_provider)
            if self.auto_fallback and code in (429, 500, 502, 503, 404) and seq == self._turn_seq and not self._cancel_ev.is_set():
                nxt = self._next_configured_provider(exclude=tried)
                if nxt:
                    self._emit("caption", f"{self.active_provider} busy — switching to {nxt}...")
                    self.switch_provider(nxt)
                    self._run_agent(seq, text, done_ev, tried_providers=tried)
                    return
            if seq == self._turn_seq and not self._cancel_ev.is_set():
                from .memory import redact_secrets
                msg = f"{type(e).__name__}: {redact_secrets(str(e))[:140]}"
                self._emit("error", msg)
        finally:
            if seq == self._turn_seq:
                self.busy = False
            if done_ev:
                done_ev.set()

    # ------------------------------------------------------------------ Media Controls
    def media_action(self, action: str) -> None:
        from .music_service import music_service
        if music_service.is_playing():
            if action == "play_pause":
                r = music_service.pause_resume()
                self.music_playing = not r.get("paused", False)
                return
            if action == "next":
                threading.Thread(target=music_service.next_result, daemon=True, name="anu-yt-next").start()
                return
            if action == "mute":
                send_media_key("mute")
                return
            if action == "previous":
                send_media_key("previous")
                return
        send_media_key(action)
        if action == "play_pause":
            self.music_playing = not self.music_playing
        info = detect_media_window() or ("Media Playback", "Desktop Audio")
        self._emit("music", info[0], info[1], self.music_playing)

    def open_music_mode(self) -> None:
        info = detect_media_window() or ("Lo-Fi Vibes", "Media Ready")
        self._emit("music", info[0], info[1], self.music_playing)

    # ------------------------------------------------------------------ Preferences
    def set_pref(self, key: str, value: Any) -> None:
        if key == "auto_approve":
            self.auto_approve = bool(value)
            if self.gate:
                self.gate.auto_approve = self.auto_approve
            if self.mem:
                self.mem.set_meta("approvals", "off" if self.auto_approve else "ask")
            if self.auto_approve and self._pending_gate:
                self.answer_gate("y")
        elif key == "auto_memory":
            self.auto_memory = bool(value)
            if self.mem and hasattr(self.mem, "engine"):
                self.mem.engine.set_auto_memory(self.auto_memory)
        elif key == "language":
            raw_l = str(value).lower().strip()
            val = raw_l if raw_l in ("english", "hindi", "hinglish") else "hinglish"
            self.language = val
            if self.settings:
                self.settings.language = val
            if self.mem:
                self.mem.set_meta("language", val)
            # Auto-pair TTS voice to language when current voice is single-language
            is_multilingual = self.tts_voice.startswith("gemini:") or "Multilingual" in self.tts_voice
            if not is_multilingual:
                if val == "hindi" and not self.tts_voice.startswith("hi-IN-"):
                    self.set_pref("tts_voice", "hi-IN-SwaraNeural")
                    return
                if val in ("english", "hinglish") and self.tts_voice.startswith("hi-IN-"):
                    self.set_pref("tts_voice", "en-IN-NeerjaExpressiveNeural")
                    return
        elif key == "tts_voice":
            self.tts_voice = str(value)
            if self.speaker:
                self.speaker.interrupt()
                self.speaker.voice = self.tts_voice
                self.speaker.pitch = pitch_hz_to_edge(self.tts_pitch_hz)
                self.speaker.rate = speed_to_edge_rate(self.tts_speed)
                if hasattr(self.speaker, "set_volume"):
                    self.speaker.set_volume(self.tts_volume / 100.0)
            if self.mem:
                self.mem.set_meta("tts_voice", self.tts_voice)
        elif key == "tts_pitch_hz":
            self.tts_pitch_hz = max(-16, min(16, int(round(float(value)))))
            pitch_str = pitch_hz_to_edge(self.tts_pitch_hz)
            if self.speaker:
                self.speaker.pitch = pitch_str
            if self.settings:
                self.settings.tts_pitch = pitch_str
            if self.mem:
                self.mem.set_meta("tts_pitch_hz", str(self.tts_pitch_hz))
        elif key == "tts_volume":
            self.tts_volume = max(0, min(100, int(round(float(value)))))
            if self.speaker:
                if hasattr(self.speaker, "set_volume"):
                    self.speaker.set_volume(self.tts_volume / 100.0)
            if self.mem:
                self.mem.set_meta("tts_volume", str(self.tts_volume))
        elif key == "tts_speed":
            spd = float(value)
            spd = min(SPEED_STEPS, key=lambda s: abs(s - spd))
            self.tts_speed = spd
            rate_str = speed_to_edge_rate(spd)
            if self.speaker:
                self.speaker.rate = rate_str
            if self.settings:
                self.settings.tts_rate = rate_str
            if self.mem:
                self.mem.set_meta("tts_speed", f"{spd:g}")
        elif key == "whisper_model":
            self.whisper_model = str(value)
            if self.mem:
                self.mem.set_meta("whisper_model", self.whisper_model)
            threading.Thread(target=self.ensure_listener, daemon=True).start()
        elif key == "mic_device":
            self.mic_device = value if isinstance(value, int) else None
            if self.mem:
                self.mem.set_meta("mic_device", "" if self.mic_device is None else str(self.mic_device))
        elif key == "voice_out":
            self.voice_out = bool(value)
            if not self.voice_out and self.speaker:
                self.speaker.interrupt()
            if self.mem:
                self.mem.set_meta("voice_out", "1" if self.voice_out else "0")
        elif key == "barge_in":
            self.barge_in = bool(value)
            if self.mem:
                self.mem.set_meta("barge_in", "1" if self.barge_in else "0")
        elif key == "noise_cancellation":
            self.noise_cancellation = bool(value)
            if self.mem:
                self.mem.set_meta("noise_cancellation", "1" if self.noise_cancellation else "0")
        elif key == "share_button_names":
            self.share_button_names = bool(value)
            self.engine.share_button_names = self.share_button_names
            if self.mem:
                self.mem.set_meta("share_button_names", "1" if self.share_button_names else "0")
        elif key == "always_on_top":
            self.always_on_top = bool(value)
            if self.mem:
                self.mem.set_meta("always_on_top", "1" if self.always_on_top else "0")
        elif key == "opacity":
            self.opacity = max(0.20, min(1.0, float(value)))
            if self.mem:
                self.mem.set_meta("opacity", f"{self.opacity:.2f}")
        elif key == "see_screen":
            self.see_screen_enabled = bool(value)
            if self.live_session is not None:
                self.live_session.see_screen = self.see_screen_enabled
            if self.mem:
                self.mem.set_meta("see_screen", "1" if self.see_screen_enabled else "0")
        elif key == "live_model":
            m = str(value).strip() or "gemini-4-live"
            self.live_model = m
            if self.settings:
                self.settings.live_model = m
                from .config import save_env_value
                save_env_value("SKYDIVE_LIVE_MODEL", m)
            if self.mem:
                self.mem.set_meta("live_model", m)
        elif key == "live_voice":
            v = str(value).strip() or "Aoede"
            self.live_voice = v
            if self.settings:
                self.settings.live_voice = v
                from .config import save_env_value
                save_env_value("SKYDIVE_LIVE_VOICE", v)
            if self.mem:
                self.mem.set_meta("live_voice", v)
        elif key == "live_mode":
            self.live_mode_default = bool(value)
            if self.settings:
                self.settings.live_mode = self.live_mode_default
            if self.mem:
                self.mem.set_meta("live_mode", "1" if self.live_mode_default else "0")
        elif key == "live_volume":
            self.live_volume = max(0, min(100, int(round(float(value)))))
            if self.live_session is not None:
                self.live_session.set_volume(self.live_volume / 100.0)
            if self.mem:
                self.mem.set_meta("live_volume", str(self.live_volume))
        elif key == "position":
            self.position = "bottom" if value == "bottom" else "top"
            if self.mem:
                self.mem.set_meta("position", self.position)
        elif key == "accent_theme":
            self.accent_theme = str(value)
            if self.mem:
                self.mem.set_meta("accent_theme", self.accent_theme)
        elif key == "ui_style":
            st = str(value).lower().strip()
            self.ui_style = st if st in ("liquid_glass", "mac_island", "white_minimal") else "liquid_glass"
            if self.mem:
                self.mem.set_meta("ui_style", self.ui_style)
        elif key == "autostart":
            from .startup import set_autostart
            self.autostart = set_autostart(bool(value))
        elif key == "wake_word":
            self.wake_word_enabled = bool(value)
            if self.mem:
                self.mem.set_meta("wake_word", "1" if self.wake_word_enabled else "0")
            if self.wake_word_enabled:
                self._start_wake_listener()
            else:
                self._wake_stop.set()
        elif key == "gemini_model":
            m = str(value).strip() or MODEL_CHOICES[0]
            if self.agent and getattr(self.agent.provider, "name", "") == "gemini":
                self.agent.provider.model = m
            if self.settings:
                self.settings.set_model("gemini", m, persist=True)
            if self.mem:
                self.mem.set_meta("gemini_model", m)
        elif key == "auto_fallback":
            self.auto_fallback = bool(value)
            if self.mem:
                self.mem.set_meta("auto_fallback", "1" if self.auto_fallback else "0")
        self._emit("prefs")

    @staticmethod
    def _is_ollama_running() -> bool:
        import socket
        try:
            with socket.create_connection(("127.0.0.1", 11434), timeout=0.05):
                return True
        except OSError:
            return False

    def _next_configured_provider(self, exclude: set[str] | None = None) -> str | None:
        skip = set(exclude or ())
        skip.add(self.active_provider)
        order = []
        for p in FREE_PROVIDERS:
            if p in skip or not self.settings:
                continue
            if p == "ollama":
                if self._is_ollama_running():
                    order.append(p)
                continue
            if self.settings.get_api_key(p):
                order.append(p)
        return order[0] if order else None

    def save_provider_key(self, provider: str, api_key: str, base_url: str = "", model: str = "") -> str:
        p = provider.lower().strip()
        if not self.settings or p not in FREE_PROVIDERS:
            return "Unknown provider"
        if api_key.strip():
            self.settings.set_api_key(p, api_key.strip(), persist=True)
        if p == "custom" and base_url.strip():
            self.settings.custom_base_url = base_url.strip()
            from .config import save_env_value
            save_env_value("CUSTOM_BASE_URL", base_url.strip())
        if model.strip():
            self.settings.set_model(p, model.strip(), persist=True)
        if p == "gemini" and api_key.strip():
            self._gemini_client = None
        self._emit("prefs")
        return f"Saved {FREE_PROVIDERS[p]['label']} key!"

    def save_all_providers(
        self,
        updates: dict[str, dict[str, str]],
        active_provider: str | None = None,
    ) -> tuple[bool, str]:
        """Save keys, models, and custom base_url for all providers and apply live."""
        if not self.settings:
            return False, "Settings not initialized."
        from .config import save_env_value

        changed_models: list[str] = []
        for pid, cfg in updates.items():
            p = pid.lower().strip()
            if p not in FREE_PROVIDERS:
                continue
            key = (cfg.get("api_key") or "").strip()
            model = (cfg.get("model") or "").strip()
            burl = (cfg.get("base_url") or "").strip()
            if key:
                self.settings.set_api_key(p, key, persist=True)
                if p == "gemini":
                    self._gemini_client = None
            if p == "custom" and burl:
                self.settings.custom_base_url = burl
                save_env_value("CUSTOM_BASE_URL", burl)
            if model:
                self.settings.set_model(p, model, persist=True)
                if p == "gemini" and self.mem:
                    self.mem.set_meta("gemini_model", model)
                changed_models.append(f"{p}:{model}")

        target_prov = (active_provider or self.active_provider or "gemini").lower().strip()
        if target_prov in FREE_PROVIDERS and self.settings.get_api_key(target_prov):
            ok, msg = self.switch_provider(target_prov, model=self.settings.get_model(target_prov))
            if not ok:
                return False, msg
            return True, f"Saved all changes · Active: {msg}"

        # Even if active provider key isn't set yet, update live model if agent exists
        if self.agent and self.active_provider in updates:
            m = (updates[self.active_provider].get("model") or "").strip()
            if m:
                self.agent.provider.model = m
        self._emit("prefs")
        return True, f"Saved changes for {len(changed_models)} model(s)."

    def switch_provider(self, provider: str, model: str | None = None) -> tuple[bool, str]:
        p = provider.lower().strip()
        if not self.settings or p not in FREE_PROVIDERS:
            return False, f"Unknown provider '{provider}'"
        try:
            new_model = model or self.settings.get_model(p) or FREE_PROVIDERS[p]["default_model"]
            if self.agent and getattr(self.agent.provider, "name", "") == p:
                prov = self.agent.provider
                prov.model = new_model
            elif p in self._provider_cache:
                prov = self._provider_cache[p]
                prov.model = new_model
            else:
                prov = make_provider(self.settings, p, model_override=new_model)
                self._provider_cache[p] = prov
            self.active_provider = p
            self.settings.provider = p
            self.settings.set_model(p, new_model, persist=True)
            if self.mem:
                self.mem.set_meta("provider", p)
            if self.agent:
                self.agent.provider = prov
            self._emit("prefs")
            return True, f"Switched to {FREE_PROVIDERS[p]['label']} ({new_model})"
        except Exception as e:
            return False, str(e)

    def shutdown(self) -> None:
        self._closing = True
        self._cancel_ev.set()
        self._hf_stop.set()
        self._wake_stop.set()
        self.hands_free = False
        self.stop_live_voice(silent=True)
        try:
            from .music_service import music_service
            music_service.stop()
        except Exception:
            pass
        spotify_service.cancel()
        if self._pending_gate:
            self.answer_gate("n")
        if self.speaker:
            self.speaker.interrupt()
        if self.sched:
            self.sched.stop()
        if self.mem and hasattr(self.mem, "engine"):
            self.mem.engine.stop()
