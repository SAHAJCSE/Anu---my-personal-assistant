"""Tests for Jarvis-style Spotify voice control and Hands-Free silence/phantom-task fix."""
from __future__ import annotations

import threading
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from skydive import spotify_service as ss
from skydive.command_router import CommandParser
from skydive.controller import AgentController


# ------------------------------------------------------------------ 1. Spotify Intent Routing (Zero LLM)
@pytest.mark.parametrize(
    "text, exp_intent, exp_query",
    [
        ("Open Spotify and play Saiyaara", "spotify_play", "Saiyaara"),
        ("Open Spotify and play Arijit Singh songs", "spotify_play", "Arijit Singh songs"),
        ("Play Saiyaara on Spotify", "spotify_play", "Saiyaara"),
        ("Search Spotify for Believer and play", "spotify_play", "Believer"),
        ("Spotify pe Saiyaara chalao", "spotify_play", "Saiyaara"),
        ("Spotify par Arijit Singh laga do", "spotify_play", "Arijit Singh"),
        ("Spotify kholo aur Saiyaara chalao", "spotify_play", "Saiyaara"),
        ("Open Spotify", "spotify_open", ""),
        ("Spotify kholo", "spotify_open", ""),
        ("Pause music", "media_control", "pause_resume"),
        ("Next song", "media_control", "next"),
    ],
)
def test_spotify_intent_routing(text: str, exp_intent: str, exp_query: str):
    cmd = CommandParser.parse(text)
    assert cmd is not None, f"Failed to parse: {text!r}"
    assert cmd.intent == exp_intent
    assert cmd.query.lower() == exp_query.lower()


def test_spotify_play_button_scoring():
    q = {"saiyaara"}
    assert ss._score_play_button("Play Saiyaara", q) > ss._score_play_button("Play random track", q)
    assert ss._score_play_button("Pause Saiyaara", q) == -1
    assert ss._score_play_button("Add to playlist", q) == -1
    assert ss._score_play_button("Like", q) == -1


def test_spotify_open_or_focus_reuses_existing_window():
    svc = ss.SpotifyService()
    with (
        patch.object(ss, "find_spotify_window", return_value=(999, "Spotify Free")),
        patch("skydive.tools.gui._force_foreground") as mock_fg,
        patch.object(ss, "_launch_spotify_app") as mock_launch,
    ):
        r = svc.open_or_focus()
    assert r["ok"] is True
    assert r["reused_window"] is True
    mock_fg.assert_called_once_with(999)
    mock_launch.assert_not_called()


def test_spotify_play_searches_and_plays_without_confirmation():
    svc = ss.SpotifyService()
    fake_pg = SimpleNamespace(hotkey=MagicMock(), press=MagicMock(), write=MagicMock())
    titles = iter(["Arijit Singh - Saiyaara"])
    with (
        patch.dict("sys.modules", {"pyautogui": fake_pg}),
        patch.object(ss, "find_spotify_window", return_value=(888, "Spotify Free")),
        patch("skydive.tools.gui._force_foreground"),
        patch.object(ss, "_uia_focus_search", return_value=False),
        patch.object(ss, "_paste_query") as mock_paste,
        patch.object(ss, "_window_title", side_effect=lambda h: next(titles, "Arijit Singh - Saiyaara")),
        patch("time.sleep"),
    ):
        res = svc.play("Saiyaara")

    assert res["ok"] is True
    assert res["reused_window"] is True
    assert res["method"] == "quick_search_enter"
    assert "Saiyaara" in res["title"]
    mock_paste.assert_called_with("Saiyaara")
    fake_pg.hotkey.assert_any_call("ctrl", "k")


def test_spotify_submit_prompt_runs_non_blocking_without_setting_busy():
    ctrl = AgentController()
    done_ev = threading.Event()
    with patch("skydive.controller.spotify_service.play", return_value={"ok": True, "title": "Saiyaara"}) as mock_play:
        ctrl.submit_prompt("Open Spotify and play Saiyaara", done_ev=done_ev)
        # Hands-Free done_ev must be released IMMEDIATELY so mic keeps listening!
        assert done_ev.is_set() is True
        assert ctrl.busy is False
        # Wait briefly for async thread to invoke spotify_service.play
        import time
        for _ in range(20):
            if mock_play.called:
                break
            time.sleep(0.02)
        mock_play.assert_called_once()


# ------------------------------------------------------------------ 2. Hands-Free Silence / Phantom Task Fix
@pytest.mark.parametrize(
    "noise",
    ["", "   ", "NO_SPEECH", "no speech", "silence", "hmm", "uh", "um", "you", "thank you", "thanks for watching", "...", "!"],
)
def test_silence_or_noise_transcript_filter(noise: str):
    assert AgentController._is_silence_or_noise_transcript(noise) is True


@pytest.mark.parametrize(
    "speech",
    ["Open Spotify and play Saiyaara", "close this tab", "volume 80", "Java prep continue karo"],
)
def test_valid_speech_not_filtered(speech: str):
    assert AgentController._is_silence_or_noise_transcript(speech) is False


def test_hands_free_silence_never_calls_submit_audio_or_repeats_task():
    ctrl = AgentController()
    ctrl.submit_audio = MagicMock()
    ctrl.submit_prompt = MagicMock()
    done_ev = threading.Event()

    # 1. Tiny noise blip (<14,400 bytes) -> dropped immediately without even calling STT
    ctrl._transcribe_final_audio = MagicMock()
    ctrl._handle_recorded_utterance(b"\x00" * 4000, target=None, done_ev=done_ev, is_hands_free=True)
    assert done_ev.is_set()
    ctrl._transcribe_final_audio.assert_not_called()
    ctrl.submit_audio.assert_not_called()
    ctrl.submit_prompt.assert_not_called()

    # 2. Longer silence/room noise -> STT returns "" -> MUST NOT call submit_audio()!
    done_ev2 = threading.Event()
    ctrl._transcribe_final_audio = MagicMock(return_value="")
    ctrl._handle_recorded_utterance(b"\x00" * 32000, target=None, done_ev=done_ev2, is_hands_free=True)
    assert done_ev2.is_set()
    ctrl.submit_audio.assert_not_called()
    ctrl.submit_prompt.assert_not_called()
