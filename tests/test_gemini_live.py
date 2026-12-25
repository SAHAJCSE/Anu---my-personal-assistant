"""Tests for Gemini Live native bidirectional voice-to-voice feature."""
from __future__ import annotations

import asyncio
import struct
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from skydive import tools
from skydive.command_router import CommandParser
from skydive.config import Settings
from skydive.context import Context
from skydive.controller import AgentController
from skydive.gemini_live import (
    GEMINI_LIVE_MODELS,
    GEMINI_LIVE_VOICES,
    GeminiLiveSession,
    _pcm_rms,
    _resample_pcm16,
    _scale_pcm16,
    tool_schemas_to_genai,
)
from skydive.memory import Memory
from skydive.permissions import Gate


def _tone_pcm16(amplitude: int, n_samples: int = 320) -> bytes:
    return struct.pack(f"<{n_samples}h", *([amplitude, -amplitude] * (n_samples // 2)))


def test_live_constants_audio_helpers_and_tool_schemas():
    assert GEMINI_LIVE_MODELS[0] == "gemini-4-live"
    assert "gemini-3.8-live" in GEMINI_LIVE_MODELS
    assert any(vid == "Aoede" for _, vid in GEMINI_LIVE_VOICES)

    loud = _tone_pcm16(12000)
    quiet = _tone_pcm16(40)
    assert _pcm_rms(loud) > _pcm_rms(quiet)
    assert _pcm_rms(b"") == 0.0

    # 48kHz -> 16kHz downsamples 3:1
    pcm48 = _tone_pcm16(4000, n_samples=480)
    pcm16 = _resample_pcm16(pcm48, 48000, 16000)
    assert len(pcm16) == 160 * 2

    muted = _scale_pcm16(loud, 0.0)
    assert muted == b"\x00" * len(loud)

    tools.load_all()
    fake_types = SimpleNamespace(
        FunctionDeclaration=lambda **kw: kw,
        Tool=lambda function_declarations: {"decls": function_declarations},
    )
    converted = tool_schemas_to_genai(tools.schemas(), fake_types)
    assert len(converted) == 1 and len(converted[0]["decls"]) == len(tools.REGISTRY)


def test_echo_safe_barge_in_gating_and_playback_buffer():
    sess = GeminiLiveSession(api_key="test-key", barge_in=True)
    # Not speaking yet: even normal soft voice (0.015) passes
    assert sess._should_forward_mic_pcm(0.015) is True

    # Speaking active: speaker bleed (0.025) is gated, strong direct barge-in (0.12) passes
    sess.enqueue_playback(_tone_pcm16(5000, 600))
    assert sess.is_playing_audio() is True
    assert sess._should_forward_mic_pcm(0.025) is False
    assert sess._should_forward_mic_pcm(0.12) is True

    # barge_in=False blocks all mic frames while speaking
    sess.barge_in = False
    assert sess._should_forward_mic_pcm(0.25) is False

    # clear_playback resets buffer immediately
    sess.clear_playback()
    assert len(sess._out_buf) == 0

    # Muted blocks everything
    sess.set_muted(True)
    sess.barge_in = True
    assert sess._should_forward_mic_pcm(0.5) is False


def test_gemini_live_session_fallback_tools_transcription_and_interrupt(tmp_path: Path):
    tools.load_all()
    s = Settings(gemini_api_key="AIza-test", config_dir=tmp_path, allowed_dirs=[tmp_path])
    ctx = Context(memory=Memory(":memory:"), gate=Gate(auto_approve=True), settings=s)

    events: list[tuple] = []
    sent_media = []
    sent_tool_resps = []
    connect_models = []

    class FakeSession:
        def __init__(self, sess_ref):
            self._ref = sess_ref
            self._turn = 0

        async def send_realtime_input(self, **kw):
            if kw.get("media") is not None:
                sent_media.append(kw["media"])

        async def send_client_content(self, **kw):
            pass

        async def send_tool_response(self, function_responses=None):
            sent_tool_resps.extend(function_responses or [])

        async def receive(self):
            self._turn += 1
            if self._turn == 1:
                # Emit user transcript, tool call, then tool output audio + transcript, then interrupt!
                yield SimpleNamespace(
                    tool_call=SimpleNamespace(function_calls=[
                        SimpleNamespace(id="c1", name="calculate", args={"expression": "6 * 7"})
                    ]),
                    server_content=None,
                )
                yield SimpleNamespace(
                    tool_call=None,
                    server_content=SimpleNamespace(
                        interrupted=False,
                        input_transcription=SimpleNamespace(text="what is six times seven"),
                        model_turn=None,
                        output_transcription=None,
                        turn_complete=False,
                    ),
                )
                yield SimpleNamespace(
                    tool_call=None,
                    server_content=SimpleNamespace(
                        interrupted=False,
                        input_transcription=None,
                        model_turn=SimpleNamespace(parts=[
                            SimpleNamespace(inline_data=SimpleNamespace(data=_tone_pcm16(2000, 320)), text=None, thought=False)
                        ]),
                        output_transcription=SimpleNamespace(text="Forty two, Sahaj."),
                        turn_complete=True,
                    ),
                )
            elif self._turn == 2:
                # Simulate user interrupting next reply
                yield SimpleNamespace(
                    tool_call=None,
                    server_content=SimpleNamespace(
                        interrupted=True,
                        input_transcription=None,
                        model_turn=None,
                        output_transcription=None,
                        turn_complete=False,
                    ),
                )
                self._ref.stop()

    class FakeConnectCM:
        def __init__(self, model, sess_ref):
            self.model = model
            self.sess_ref = sess_ref

        async def __aenter__(self):
            connect_models.append(self.model)
            if self.model == "gemini-4-live":
                raise RuntimeError("1008 temporary model error")
            return FakeSession(self.sess_ref)

        async def __aexit__(self, *a):
            return False

    sess = GeminiLiveSession(
        api_key="AIza-test",
        ctx=ctx,
        model="gemini-4-live",
        voice="Kore",
        see_screen=True,
        on_event=lambda *a: events.append(a),
    )

    fake_client = SimpleNamespace(
        aio=SimpleNamespace(
            live=SimpleNamespace(connect=lambda model, config: FakeConnectCM(model, sess))
        )
    )

    with (
        patch("google.genai.Client", return_value=fake_client),
        patch.object(sess, "_open_audio_streams"),
        patch.object(sess, "_close_audio_streams"),
        patch("skydive.gemini_live.capture_live_screen_jpeg", return_value=b"\xff\xd8\xff\xe0jpeg"),
    ):
        asyncio.run(sess._run_async())

    # Fell back cleanly from gemini-4-live -> gemini-3.8-live
    assert connect_models == ["gemini-4-live", "gemini-3.8-live"]
    # Captured screen JPEG and sent over live media
    assert len(sent_media) == 1
    # Executed calculate("6 * 7") tool and returned "42"
    assert len(sent_tool_resps) == 1 and "42" in str(sent_tool_resps[0].response)
    # Emitted connected, user final transcript, live caption, and cleared playback on interrupt
    assert any(e[0] == "live_connected" and e[1] == "gemini-3.8-live" for e in events)
    assert any(e[0] == "stt_final" and "six times seven" in e[1] for e in events)
    assert any(e[0] == "live_caption" and "Forty two" in e[1] for e in events)
    assert len(sess._out_buf) == 0


def test_command_router_gemini_live_intent():
    for phrase in ("start gemini live", "gemini live", "voice to voice", "live voice mode", "live talk"):
        cmd = CommandParser.parse(phrase)
        assert cmd is not None and cmd.intent == "gemini_live", f"Failed for {phrase}"
    # Unrelated "open gemini" still routes cleanly to web launcher, not live voice
    cmd_web = CommandParser.parse("open gemini")
    assert cmd_web is not None and cmd_web.intent != "gemini_live"


def test_controller_live_voice_lifecycle_and_prefs(tmp_path: Path):
    s = Settings(gemini_api_key="AIza-test", data_dir=tmp_path)
    ctrl = AgentController(settings=s)
    ctrl.mem = Memory(":memory:")
    ctrl.mic_status = "granted"

    started = []
    stopped = []

    class StubLive:
        def __init__(self, **kw):
            self.kw = kw
            self.mic_muted = False
            self.see_screen = kw.get("see_screen", True)
        def start(self):
            started.append(self.kw["model"])
        def stop(self):
            stopped.append(True)
        def set_muted(self, m):
            self.mic_muted = m
        def set_volume(self, v):
            self.vol = v
        def send_text(self, txt):
            self.sent = txt

    with patch("skydive.config.save_env_value"):
        ctrl.set_pref("live_model", "gemini-3.8-live")
        ctrl.set_pref("live_voice", "Zephyr")
        ctrl.set_pref("live_volume", 80)
    assert ctrl.mem.get_meta("live_model") == "gemini-3.8-live"
    assert ctrl.mem.get_meta("live_voice") == "Zephyr"
    assert ctrl.mem.get_meta("live_volume") == "80"

    with patch("skydive.gemini_live.GeminiLiveSession", StubLive):
        ctrl.start_live_voice()
        assert ctrl.live_active is True
        assert started == ["gemini-3.8-live"]
        assert ctrl.live_session.kw["voice"] == "Zephyr"
        assert ctrl.live_session.kw["volume"] == pytest.approx(0.80)

        ctrl.toggle_mute(True)
        assert ctrl.live_session.mic_muted is True

        assert ctrl.send_live_text("hello live") is True
        assert ctrl.live_session.sent == "hello live"

        ctrl.stop_live_voice()
        assert ctrl.live_active is False
        assert stopped == [True]

    # When live_mode_default is True, listen_once launches Live instead of single-turn record
    ctrl.set_pref("live_mode", True)
    with patch.object(ctrl, "start_live_voice") as mock_live:
        ctrl.listen_once()
        assert mock_live.call_count == 1
    ctrl.shutdown()


def test_topbar_live_state_ui_controls_and_settings(tmp_path: Path):
    script = "\n".join([
        "from pathlib import Path",
        "from unittest.mock import patch",
        "from skydive.config import Settings",
        "from skydive.controller import AgentController",
        "from skydive.topbar import AnuFloatingUI",
        f"tmp = Path({str(tmp_path)!r})",
        "s = Settings(gemini_api_key='test-key', data_dir=tmp)",
        "with patch.object(AgentController, 'start'), patch.object(AnuFloatingUI, '_bind_hotkeys'):",
        "    ui = AnuFloatingUI(settings=s)",
        "try:",
        "    assert hasattr(ui, 'live_idle_btn')",
        "    ui.ctrl.live_active = True",
        "    ui.ctrl.events.put(('state', 'live', 'Live · gemini-4-live'))",
        "    ui._drain_events()",
        "    assert ui.state == 'live' and hasattr(ui, 'live_wave') and hasattr(ui, 'live_mute_btn')",
        "    ui.ctrl.events.put(('live_status', 'Speaking · gemini-4-live', 'Hey Sahaj!'))",
        "    ui._drain_events()",
        "    assert 'Speaking' in ui.live_sub.cget('text')",
        "    ui.toggle_settings()",
        "    assert hasattr(ui, '_live_model_var') and hasattr(ui, '_live_voice_var') and hasattr(ui, '_live_vol_scale')",
        "    ui.toggle_settings()",
        "    with patch.object(ui.ctrl, 'stop_live_voice', wraps=ui.ctrl.stop_live_voice) as mock_stop:",
        "        ui._cancel_task()",
        "        assert mock_stop.called",
        "finally:",
        "    ui.close()",
    ])
    res = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=15)
    assert res.returncode == 0, res.stdout + "\n" + res.stderr
