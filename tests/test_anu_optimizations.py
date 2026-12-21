"""Verification tests for ANU AI performance, voice, instant app launch, captions, and ESC."""
from __future__ import annotations

import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from skydive.command_router import CommandParser, warm_local_app_index
from skydive.controller import AgentController
from skydive.voice import audio_to_wav_bytes, check_mic_permission


def test_instant_app_launch_parsing_and_latency():
    warm_local_app_index()
    for phrase, expected_intent, expected_query in [
        ("Open Spotify", "spotify_open", ""),
        ("Open Chrome", "open_app", "chrome"),
        ("Open VS Code", "open_app", "vs code"),
        ("Open Notepad", "open_app", "notepad"),
        ("please open vs code", "open_app", "vs code"),
        ("can you open chrome", "open_app", "chrome"),
        ("chrome kholo", "open_app", "chrome"),
    ]:
        t0 = time.perf_counter()
        cmd = CommandParser.parse(phrase)
        elapsed_ms = (time.perf_counter() - t0) * 1000
        assert cmd is not None, f"Failed to parse {phrase!r}"
        assert cmd.intent == expected_intent
        if expected_query:
            assert cmd.query == expected_query
        assert elapsed_ms < 50.0


def test_compound_app_launch_with_followup_runs_app_first_and_llm_parallel():
    cmd = CommandParser.parse("open chrome and tell me a joke")
    assert cmd is not None
    assert cmd.intent == "open_app"
    assert cmd.query == "chrome"
    assert cmd.extra.get("followup") == "tell me a joke"

    ctrl = AgentController()
    ctrl.agent = MagicMock()
    ctrl.agent.chat.return_value = "Why did the programmer quit? No arrays!"
    started = []

    with (
        patch.object(ctrl.engine, "try_execute", side_effect=lambda txt, **kw: started.append(("app", txt)) or MagicMock(ok=True, kind="completed", message="Opened Chrome.")),
        patch("skydive.controller.threading.Thread") as mock_thread,
    ):
        ctrl.submit_prompt("open chrome and tell me a joke")
        # Two threads spawned: deterministic app launch + parallel LLM followup
        targets = [c.kwargs.get("name") for c in mock_thread.call_args_list]
        assert "anu-cmd" in targets
        assert "anu-chat" in targets


def test_mic_permission_states():
    # 1. Unavailable when no input devices
    fake_sd_none = SimpleNamespace(query_devices=lambda *a, **kw: [{"max_input_channels": 0}])
    with patch.dict("sys.modules", {"sounddevice": fake_sd_none}):
        status, detail = check_mic_permission()
        assert status == "unavailable"
        assert "text input" in detail.lower()

    # 2. Denied when InputStream raises access denied
    class _DeniedStream:
        def __init__(self, *a, **kw):
            raise RuntimeError("Access is denied by Windows privacy settings")

    fake_sd_denied = SimpleNamespace(
        query_devices=lambda *a, **kw: [{"max_input_channels": 1, "default_samplerate": 16000}] if not a and not kw else {"default_samplerate": 16000},
        InputStream=_DeniedStream,
    )
    with patch.dict("sys.modules", {"sounddevice": fake_sd_denied}):
        status, detail = check_mic_permission()
        assert status == "denied"
        assert "denied" in detail.lower()

    # 3. Granted when InputStream opens cleanly
    class _OkStream:
        def __init__(self, *a, **kw):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False

    fake_sd_ok = SimpleNamespace(
        query_devices=lambda *a, **kw: [{"max_input_channels": 1, "default_samplerate": 16000}] if not a and not kw else {"default_samplerate": 16000},
        InputStream=_OkStream,
    )
    with patch.dict("sys.modules", {"sounddevice": fake_sd_ok}):
        status, _ = check_mic_permission()
        assert status == "granted"


def test_listen_once_does_not_emit_placeholder_caption_and_stops_on_denied():
    ctrl = AgentController()
    assert ctrl.listen_caption() == ""

    with patch.object(ctrl, "refresh_mic_permission", return_value=("denied", "Microphone access is denied.")):
        ctrl.listen_once()
        events = []
        while not ctrl.events.empty():
            events.append(ctrl.events.get_nowait())
        assert any(ev[0] == "error" and "denied" in ev[1].lower() for ev in events)
        assert not ctrl.listening_once


def test_transcribe_final_audio_falls_back_to_local_whisper():
    import numpy as np
    ctrl = AgentController()
    ctrl._gemini_client = None
    ctrl.agent = None
    fake_listener = SimpleNamespace(transcribe=lambda pcm, lang_mode="hinglish": "open notepad")
    ctrl.listener = fake_listener

    wav = audio_to_wav_bytes(np.zeros(1600, dtype="float32"), 16000)
    with patch.object(ctrl, "ensure_listener", return_value=True):
        txt = ctrl._transcribe_final_audio(wav)
        assert txt == "open notepad"


def test_cancel_stops_listening_speaking_and_emits_idle():
    ctrl = AgentController()
    ctrl.listening_once = True
    ctrl.busy = True
    ctrl.speaker = SimpleNamespace(interrupt=MagicMock())

    ctrl.cancel()
    assert ctrl.listening_once is False
    assert ctrl.busy is False
    ctrl.speaker.interrupt.assert_called_once()
    ev = ctrl.events.get_nowait()
    assert ev[0] == "state" and ev[1] == "idle" and ev[2] == ""


def test_save_all_providers_saves_all_models_and_applies(tmp_path):
    from skydive.config import Settings
    s = Settings()
    s.gemini_api_key = "fake-gem"
    s.groq_api_key = "fake-groq"
    ctrl = AgentController(settings=s)
    ctrl.agent = MagicMock()

    with (
        patch.object(s, "set_api_key") as mock_set_key,
        patch.object(s, "set_model") as mock_set_model,
        patch("skydive.controller.make_provider", return_value=MagicMock(model="llama-3.1-8b-instant")),
    ):
        ok, msg = ctrl.save_all_providers(
            {
                "gemini": {"api_key": "", "model": "gemini-3.5-flash", "base_url": ""},
                "groq": {"api_key": "new-groq-key", "model": "llama-3.1-8b-instant", "base_url": ""},
            },
            active_provider="groq",
        )
        assert ok is True
        assert "groq" in msg.lower()
        assert ctrl.active_provider == "groq"
        mock_set_key.assert_any_call("groq", "new-groq-key", persist=True)
        mock_set_model.assert_any_call("gemini", "gemini-3.5-flash", persist=True)
        mock_set_model.assert_any_call("groq", "llama-3.1-8b-instant", persist=True)
