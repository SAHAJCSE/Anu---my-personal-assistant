"""Tests for captions-only mode, fast cloud STT, vision attachment, Esc x2 interrupt, glass opacity, and low-RAM startup."""
from __future__ import annotations

import copy
import json
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from skydive import providers, tools
from skydive.agent import Agent
from skydive.config import Settings
from skydive.context import Context
from skydive.controller import AgentController
from skydive.memory import Memory
from skydive.permissions import Gate
from skydive.providers import GeminiProvider, OpenAICompatProvider, supports_vision
from skydive.voice import transcribe_gemini_rest, transcribe_groq_whisper


# ------------------------------------------------------------------ 1. Vision Support & Low-RAM Media Pruning
@pytest.mark.parametrize(
    "prov, model, exp",
    [
        ("gemini", "gemini-3.5-flash-lite", True),
        ("gemini", "gemini-2.5-flash", True),
        ("groq", "meta-llama/llama-4-scout-17b-16e-instruct", True),
        ("groq", "llama-3.1-8b-instant", False),
        ("groq", "llama-3.3-70b-versatile", False),
        ("cerebras", "llama3.1-8b", False),
        ("deepseek", "deepseek-chat", False),
        ("openrouter", "google/gemini-2.0-flash-exp:free", True),
        ("openrouter", "meta-llama/llama-3.3-70b-instruct:free", False),
        ("custom", "gpt-4o-mini", True),
    ],
)
def test_supports_vision(prov: str, model: str, exp: bool):
    assert supports_vision(prov, model) is exp


def test_agent_attaches_screen_and_prunes_media_after_turn(tmp_path: Path):
    tools.load_all()
    p = OpenAICompatProvider("groq", "k", "meta-llama/llama-4-scout-17b-16e-instruct", "https://api.groq.com/openai/v1")

    captured_payloads = []

    class FakeResp:
        ok = True
        status_code = 200
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def iter_lines(self, decode_unicode=True):
            yield 'data: ' + json.dumps({"choices": [{"delta": {"content": "I see VS Code."}}]})
            yield 'data: [DONE]'

    def fake_post(url, headers=None, json=None, stream=None, timeout=None):
        captured_payloads.append(copy.deepcopy(json))
        return FakeResp()

    s = Settings(config_dir=tmp_path, allowed_dirs=[tmp_path])
    ctx = Context(memory=Memory(":memory:"), gate=Gate(auto_approve=True), settings=s)
    ag = Agent(ctx, provider=p)

    with patch("requests.post", side_effect=fake_post):
        out = ag.chat("what is on my screen?", attachments=[(b"fakejpeg", "image/jpeg")])

    assert out == "I see VS Code."
    # First turn sent the image attachment directly on the user message
    user_msg = captured_payloads[0]["messages"][1]
    assert isinstance(user_msg["content"], list)
    assert any(part.get("type") == "image_url" for part in user_msg["content"])
    # After turn completes, raw base64 image bytes are pruned from history to save RAM
    assert isinstance(p.history[0]["content"], str)
    assert "image_url" not in str(p.history[0]["content"])


def test_agent_cancel_ev_aborts_tool_loop(tmp_path: Path):
    tools.load_all()
    ev = threading.Event()
    calls = []

    class FakeProv:
        name = "fake"
        def trim(self, n): pass
        def add_user(self, t): pass
        def add_tool_results(self, r): pass
        def complete(self, system, schemas, on_text):
            calls.append(1)
            ev.set()  # user cancels right as first response comes back
            return providers.Turn(text="", calls=[providers.ToolCall("c1", "list_open_windows", {})])

    s = Settings(config_dir=tmp_path, allowed_dirs=[tmp_path])
    ctx = Context(memory=Memory(":memory:"), gate=Gate(auto_approve=True), settings=s)
    ag = Agent(ctx, provider=FakeProv())
    with patch("skydive.tools.run", side_effect=AssertionError("Tool should not run after cancel_ev")):
        ag.chat("check windows", cancel_ev=ev)
    assert len(calls) == 1


# ------------------------------------------------------------------ 2. Gemini REST Streaming & Zero google-genai Import
def test_gemini_rest_provider_streams_and_prunes_without_sdk():
    events = [
        {"candidates": [{"content": {"parts": [{"text": "Hello "}]}}]},
        {"candidates": [{"content": {"parts": [{"text": "Sahaj!"}]}}]},
    ]

    class FakeResp:
        ok = True
        status_code = 200
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def iter_lines(self, decode_unicode=True):
            for ev in events:
                yield "data: " + json.dumps(ev)

    p = GeminiProvider("test-key", "gemini-3.5-flash-lite")
    assert p.client is None and p.types is None
    p.add_user("hi")
    p.add_attachments([(b"imgbytes", "image/jpeg")])
    assert len(p.history[-1].parts) == 2

    got = []
    with patch("requests.post", return_value=FakeResp()) as mock_post:
        turn = p.complete("sys", [], got.append)

    assert turn.text == "Hello Sahaj!"
    assert got == ["Hello ", "Sahaj!"]
    assert "x-goog-api-key" in mock_post.call_args.kwargs["headers"]
    p.prune_ephemeral_media()
    assert all(getattr(part, "inline_data", None) is None for part in p.history[0].parts)


# ------------------------------------------------------------------ 3. Fast Cloud STT (Groq Whisper Turbo + Gemini REST)
def test_fast_cloud_stt_groq_and_gemini_rest():
    ok_groq = MagicMock(ok=True, status_code=200)
    ok_groq.json.return_value = {"text": "open chrome"}
    with patch("requests.post", return_value=ok_groq) as mock_post:
        txt = transcribe_groq_whisper(b"RIFF....", "gsk_test", lang_mode="hinglish")
    assert txt == "open chrome"
    assert mock_post.call_args.kwargs["data"]["model"] == "whisper-large-v3-turbo"

    ok_gem = MagicMock(ok=True, status_code=200)
    ok_gem.json.return_value = {"candidates": [{"content": {"parts": [{"text": "kya haal hai"}]}}]}
    with patch("requests.post", return_value=ok_gem):
        txt2 = transcribe_gemini_rest(b"RIFF....", "AIza_test", model="gemini-3.5-flash-lite")
    assert txt2 == "kya haal hai"


def test_controller_captions_only_and_no_tts_or_whisper_on_warmup(tmp_path: Path):
    s = Settings(gemini_api_key="test-key", groq_api_key="gsk_test", data_dir=tmp_path)
    ctrl = AgentController(settings=s)
    with (
        patch("skydive.controller.warm_local_app_index"),
        patch("skydive.voice.check_mic_permission", return_value=("granted", "ok")),
    ):
        ctrl._warmup()
    assert ctrl.voice_out is False
    assert ctrl.speaker is None
    assert ctrl.listener is None
    assert ctrl.wake_word_enabled is False
    assert ctrl.see_screen_enabled is True
    # speak() is a silent no-op in captions-only mode
    ctrl.speak("hello")
    ctrl.shutdown()


# ------------------------------------------------------------------ 4. Topbar UI: Esc x2, Cross Cancel, Glass Opacity & Simple Settings
def test_topbar_double_esc_glass_opacity_settings_and_cancel(tmp_path: Path):
    import subprocess
    script = "\n".join([
        "from pathlib import Path",
        "from unittest.mock import patch",
        "import pytest",
        "from skydive.config import Settings",
        "from skydive.controller import AgentController",
        "from skydive.topbar import AnuFloatingUI",
        f"tmp = Path({str(tmp_path)!r})",
        "s = Settings(gemini_api_key='test-key', groq_api_key='gsk_test', data_dir=tmp)",
        "with patch.object(AgentController, 'start'), patch.object(AnuFloatingUI, '_bind_hotkeys'):",
        "    ui = AnuFloatingUI(settings=s)",
        "try:",
        "    ui.ctrl.busy = True",
        "    ui.ctrl.listening_once = True",
        "    ui._render_state('working', caption='Running...', sub='Processing...')",
        "    assert ui._on_escape(now=10.00) is False and ui.ctrl.busy is True",
        "    assert ui._on_escape(now=10.02) is False and ui.ctrl.busy is True",
        "    assert ui._on_escape(now=11.00) is False and ui.ctrl.busy is True",
        "    assert ui._on_escape(now=11.30) is True and ui.ctrl.busy is False and ui.ctrl.listening_once is False",
        "    ui.ctrl.set_pref('ui_style', 'liquid_glass')",
        "    ui.ctrl.set_pref('opacity', 0.30)",
        "    assert ui.ctrl.opacity == pytest.approx(0.30)",
        "    with patch('skydive.topbar.apply_frosted_backdrop') as mock_frost:",
        "        ui._apply_appearance()",
        "        low_alpha = mock_frost.call_args_list[0].kwargs['alpha']",
        "    ui.ctrl.set_pref('opacity', 0.95)",
        "    with patch('skydive.topbar.apply_frosted_backdrop') as mock_frost2:",
        "        ui._apply_appearance()",
        "        high_alpha = mock_frost2.call_args_list[0].kwargs['alpha']",
        "    assert high_alpha > low_alpha",
        "    ui.toggle_settings()",
        "    assert ui._settings_win is not None and ui._settings_win.winfo_exists()",
        "    assert hasattr(ui, '_q_prov_var') and hasattr(ui, '_q_model_var') and hasattr(ui, '_q_key_var') and hasattr(ui, '_op_scale')",
        "    ui.toggle_settings()",
        "    assert ui._settings_win is None",
        "    ui.ctrl.busy = True",
        "    ui.ctrl.listening_once = True",
        "    ui._render_state('working', caption='Testing cancel', sub='Working...')",
        "    ui._cancel_task()",
        "    assert ui.ctrl.busy is False and ui.ctrl.listening_once is False",
        "    ui._render_state('understanding', caption='Thinking...')",
        "    assert ui.state == 'understanding' and hasattr(ui, 'think_sub')",
        "    ui.ctrl.events.put(('music', 'Believer', 'YouTube', True, \"Done Sahaj, playing 'Believer' on YouTube.\"))",
        "    ui._drain_events()",
        "    assert ui.state == 'music' and 'Done Sahaj' in ui._full_reply_text",
        "    ui.ctrl.events.put(('stt_partial', 'Listening...'))",
        "    ui._drain_events()",
        "    assert 'Done Sahaj' in ui._full_reply_text",
        "finally:",
        "    ui.close()",
    ])
    res = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=15)
    assert res.returncode == 0, res.stdout + "\n" + res.stderr


def test_controller_run_agent_attaches_screen_and_falls_back_on_400(tmp_path: Path):
    s = Settings(gemini_api_key="test-key", data_dir=tmp_path)
    ctrl = AgentController(settings=s)
    calls = []

    class Bad400(Exception):
        code = 400

    class FakeAgent:
        provider = SimpleNamespace(name="custom", model="gpt-4o-mini")
        def chat(self, text, on_text=None, on_tool=None, attachments=None, cancel_ev=None):
            calls.append(attachments)
            if attachments:
                raise Bad400("image not supported")
            return "Answered without image"

    ctrl.agent = FakeAgent()
    ctrl.active_provider = "custom"
    ctrl.see_screen_enabled = True
    done = threading.Event()
    with patch.object(ctrl, "_capture_screen_for_brain", return_value=[(b"jpg", "image/jpeg")]):
        ctrl._run_agent(ctrl._turn_seq, "explain this", done)

    assert done.is_set()
    assert len(calls) == 2
    assert calls[0] == [(b"jpg", "image/jpeg")]
    assert calls[1] is None
    events = []
    while not ctrl.events.empty():
        events.append(ctrl.events.get_nowait())
    assert any(ev[0] == "completed" and "Answered without image" in ev[1] for ev in events)


def test_low_ram_fast_startup_no_heavy_tts_or_whisper_imports():
    import subprocess
    code = "\n".join([
        "import sys, time",
        "from unittest.mock import patch",
        "t0 = time.perf_counter()",
        "from skydive.config import settings",
        "from skydive.controller import AgentController",
        "c = AgentController(settings=settings)",
        "with patch('skydive.voice.check_mic_permission', return_value=('granted', 'ok')):",
        "    c._warmup()",
        "dt = (time.perf_counter() - t0) * 1000",
        "heavy = [m for m in ('pygame', 'edge_tts', 'pyttsx3', 'faster_whisper', 'ctranslate2', 'google.genai') if m in sys.modules]",
        "c.shutdown()",
        "print(f'MS={dt:.1f}|HEAVY={heavy}')",
        "assert not heavy, f'Unexpected heavy imports: {heavy}'",
        "assert dt < 2000.0, f'Warmup too slow: {dt:.1f}ms'",
    ])
    res = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=15)
    assert res.returncode == 0, res.stdout + "\n" + res.stderr


# ------------------------------------------------------------------ 5. YouTube Step-by-Step UX, Thinking UI, Done Sahaj Captions & Fast Live STT
def test_youtube_song_shows_full_open_search_play_steps_and_done_caption(tmp_path: Path):
    from skydive.music_service import YouTubeMusicService
    svc = YouTubeMusicService()
    steps: list[str] = []
    opened: list[tuple[str, str]] = []

    with (
        patch("skydive.music_service.open_url_in_browser", side_effect=lambda u, b="brave": opened.append((u, b)) or b),
        patch.object(svc, "search", return_value=[{
            "id": "7wtfhZwyrcc",
            "title": "Imagine Dragons - Believer",
            "channel": "ImagineDragons",
            "watch_url": "https://www.youtube.com/watch?v=7wtfhZwyrcc",
        }]),
        patch.object(svc, "_open_or_navigate_youtube", side_effect=lambda u, default_browser="brave", reuse_search_tab=False: opened.append((u, default_browser))),
    ):
        res = svc.play_query("believer", default_browser="brave", on_status=steps.append)

    assert res["ok"] is True
    assert res["mode"] == "browser_youtube"
    assert len(steps) == 3
    assert "opening youtube" in steps[0].lower()
    assert "searching youtube" in steps[1].lower()
    assert "playing" in steps[2].lower()
    assert opened[0][0].startswith("https://www.youtube.com/results?search_query=believer")
    assert opened[1][0] == "https://www.youtube.com/watch?v=7wtfhZwyrcc"

    # Controller formats personalized Done Sahaj caption & keeps music caption intact
    ctrl = AgentController(settings=Settings(gemini_api_key="test-key", data_dir=tmp_path))
    ctrl.user_name = "Sahaj"
    assert ctrl._format_done_caption("Opened YouTube.") == "Done Sahaj, opened YouTube."
    assert ctrl._format_done_caption("Playing Believer.") == "Done Sahaj, playing Believer."
    done_ev = threading.Event()
    with patch("skydive.music_service.music_service.play_query", side_effect=lambda q, **kw: (kw["on_status"]("Opening YouTube..."), kw["on_status"]("Searching YouTube for 'believer'..."), {"ok": True, "title": "Believer", "channel": "ImagineDragons"})[-1]):
        ctrl._run_deterministic(ctrl._turn_seq, "play believer", "r1", None, done_ev)
    assert done_ev.is_set()
    events = []
    while not ctrl.events.empty():
        events.append(ctrl.events.get_nowait())
    assert any(ev[0] == "working" and "Opening YouTube" in ev[1] for ev in events)
    assert any(ev[0] == "working" and "Searching YouTube" in ev[1] for ev in events)
    assert any(ev[0] == "music" and len(ev) == 5 and "Done Sahaj" in ev[4] for ev in events)


def test_instant_mic_thinking_ui_and_groq_403_cooldown(tmp_path: Path):
    from skydive import voice as v

    # 1. Groq 403 triggers cooldown so subsequent calls skip immediately without network delay
    v._GROQ_STT_BLOCKED_UNTIL = 0.0
    v._GROQ_STT_KEY = ""
    bad_403 = MagicMock(ok=False, status_code=403)
    with patch("requests.post", return_value=bad_403) as mock_post:
        assert v.transcribe_groq_whisper(b"RIFF....", "gsk_blocked") == ""
        assert v.transcribe_groq_whisper(b"RIFF....", "gsk_blocked") == ""
    assert mock_post.call_count == 1  # second call skipped instantly via cooldown!
    v._GROQ_STT_BLOCKED_UNTIL = 0.0

    # 2. <noise> filtered cleanly
    assert AgentController._is_silence_or_noise_transcript("<noise>") is True

    # 3. listen_once skips synchronous refresh_mic_permission when already granted
    ctrl = AgentController(settings=Settings(gemini_api_key="test-key", data_dir=tmp_path))
    ctrl.mic_status = "granted"
    with (
        patch.object(ctrl, "refresh_mic_permission", side_effect=AssertionError("Should skip blocking probe when granted")),
        patch("skydive.controller.threading.Thread"),
    ):
        ctrl.listen_once()
    assert ctrl.listening_once is True

    # 4. _handle_recorded_utterance immediately emits Thinking ("understanding") before STT runs
    while not ctrl.events.empty():
        ctrl.events.get_nowait()
    done = threading.Event()
    with patch.object(ctrl, "_transcribe_final_audio", return_value="open youtube"), \
         patch.object(ctrl, "submit_prompt"):
        ctrl._handle_recorded_utterance(b"0" * 20000, target=None, done_ev=done)
    events = []
    while not ctrl.events.empty():
        events.append(ctrl.events.get_nowait())
    assert events[0][0] == "state" and events[0][1] == "understanding" and "Thinking" in events[0][2]
