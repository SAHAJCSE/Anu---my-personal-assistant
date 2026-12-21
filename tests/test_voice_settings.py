"""Tests for verified dual-engine voice settings (Gemini v1beta TTS + Edge-TTS Hindi/Hinglish)."""
from __future__ import annotations

import os
import tempfile
import wave
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from skydive.controller import AgentController, VOICE_PRESETS, pitch_hz_to_edge
from skydive.voice import Speaker


def test_voice_presets_are_verified_no_fake_helium_voices():
    ids = [vid for _, vid, _, _ in VOICE_PRESETS]
    assert len(ids) == 16
    assert not any("helium" in v.lower() for v in ids)
    assert "gemini:Aoede" in ids
    assert "gemini:Kore" in ids
    assert "gemini:Zephyr" in ids
    assert "gemini:Vindemiatrix" in ids
    assert "hi-IN-SwaraNeural" in ids
    assert "hi-IN-AnanyaNeural" in ids
    assert "en-IN-NeerjaExpressiveNeural" in ids
    assert "en-US-AvaMultilingualNeural" in ids
    assert "en-US-EmmaMultilingualNeural" in ids


@pytest.mark.parametrize("hz, expected", [(-12, "-12Hz"), (0, "+0Hz"), (4, "+4Hz"), (16, "+16Hz"), (99, "+20Hz"), (-99, "-20Hz")])
def test_pitch_hz_to_edge(hz: int, expected: str):
    assert pitch_hz_to_edge(hz) == expected


def test_controller_live_voice_pitch_volume_speed_switching():
    ctrl = AgentController()
    fake_ch = MagicMock()
    fake_speaker = SimpleNamespace(
        voice="en-IN-NeerjaExpressiveNeural",
        pitch="+4Hz",
        rate="+100%",
        volume=1.0,
        interrupt=MagicMock(),
        set_volume=lambda v: setattr(fake_speaker, "volume", max(0.0, min(1.0, v))),
        preview=MagicMock(),
    )
    fake_mem = MagicMock()
    fake_settings = SimpleNamespace(tts_pitch="+4Hz", tts_rate="+100%")
    ctrl.speaker = fake_speaker
    ctrl.mem = fake_mem
    ctrl.settings = fake_settings

    ctrl.set_pref("tts_pitch_hz", -6)
    assert ctrl.tts_pitch_hz == -6 and fake_speaker.pitch == "-6Hz"

    ctrl.set_pref("tts_volume", 65)
    assert ctrl.tts_volume == 65 and fake_speaker.volume == 0.65

    ctrl.set_pref("tts_speed", 1.25)
    assert ctrl.tts_speed == 1.25 and fake_speaker.rate == "+25%"

    ctrl.set_pref("tts_voice", "gemini:Aoede")
    assert fake_speaker.voice == "gemini:Aoede"
    assert fake_speaker.pitch == "-6Hz"
    assert fake_speaker.rate == "+25%"
    assert fake_speaker.volume == 0.65

    ctrl.preview_voice("hi-IN-SwaraNeural")
    fake_speaker.preview.assert_called_once()
    args, kw = fake_speaker.preview.call_args
    assert kw["voice"] == "hi-IN-SwaraNeural"
    assert kw["pitch"] == "-6Hz"
    assert kw["rate"] == "+25%"
    assert kw["volume"] == 0.65


def test_speaker_gemini_tts_writes_valid_24khz_wav():
    s = Speaker.__new__(Speaker)
    s.gemini_api_key = "dummy"
    fake_pcm = b"\x00\x01" * 4800
    fake_resp = SimpleNamespace(
        candidates=[SimpleNamespace(content=SimpleNamespace(parts=[
            SimpleNamespace(inline_data=SimpleNamespace(mime_type="audio/L16;codec=pcm;rate=24000", data=fake_pcm))
        ]))]
    )
    fake_client = MagicMock()
    fake_client.models.generate_content.return_value = fake_resp
    s._gemini_client = fake_client

    fd, path = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    try:
        assert s._gemini_tts_save_wav("Hi Sahaj! Ready ho?", "Aoede", path, rate="+100%") is True
        with wave.open(path, "rb") as wf:
            assert wf.getnchannels() == 1
            assert wf.getsampwidth() == 2
            assert wf.getframerate() == 24000
            assert wf.getnframes() == 4800
    finally:
        if os.path.exists(path):
            os.remove(path)
