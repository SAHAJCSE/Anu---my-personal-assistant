"""Unit tests for target-locked tab control, live STT caption plumbing, and 2x TTS speed control."""
from __future__ import annotations

import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from skydive import tab_control as tc
from skydive.command_router import CommandParser
from skydive.controller import AgentController, speed_to_edge_rate
from skydive.voice import Speaker


# ------------------------------------------------------------------ 1. Parser: tab & speed intents
@pytest.mark.parametrize(
    "text, expected_intent, expected_query",
    [
        ("close this tab", "close_tab", ""),
        ("Close the tab", "close_tab", ""),
        ("close tab", "close_tab", ""),
        ("ye tab band kar", "close_tab", ""),
        ("yeh tab ko band karo", "close_tab", ""),
        ("is tab ko band kar do", "close_tab", ""),
        ("tab band kar", "close_tab", ""),
        ("hey anu close this tab", "close_tab", ""),
        ("new tab", "tab_shortcut", "new_tab"),
        ("open new tab", "tab_shortcut", "new_tab"),
        ("naya tab kholo", "tab_shortcut", "new_tab"),
        ("reopen closed tab", "tab_shortcut", "reopen_tab"),
        ("next tab", "tab_shortcut", "next_tab"),
        ("previous tab", "tab_shortcut", "prev_tab"),
        ("refresh tab", "tab_shortcut", "refresh"),
        ("reload page", "tab_shortcut", "refresh"),
    ],
)
def test_parse_tab_commands(text: str, expected_intent: str, expected_query: str):
    cmd = CommandParser.parse(text)
    assert cmd is not None, f"Failed to parse: {text!r}"
    assert cmd.intent == expected_intent
    assert cmd.query == expected_query


@pytest.mark.parametrize(
    "text, expected_intent, expected_mode, expected_query, expected_delta",
    [
        ("speak faster", "adjust_speech_speed", "relative", "", 1),
        ("tez bolo", "adjust_speech_speed", "relative", "", 1),
        ("speak slower", "adjust_speech_speed", "relative", "", -1),
        ("dheere bolo", "adjust_speech_speed", "relative", "", -1),
        ("speak at double speed", "set_speech_speed", "absolute", "2.0", None),
        ("2x speed", "set_speech_speed", "absolute", "2.0", None),
        ("speak normally", "set_speech_speed", "absolute", "1.0", None),
        ("set speaking speed to 1.5x", "set_speech_speed", "absolute", "1.5", None),
        ("set speaking speed to 1.25", "set_speech_speed", "absolute", "1.25", None),
        ("set speech rate to 1.75x", "set_speech_speed", "absolute", "1.75", None),
    ],
)
def test_parse_speech_speed_commands(
    text: str, expected_intent: str, expected_mode: str, expected_query: str, expected_delta
):
    cmd = CommandParser.parse(text)
    assert cmd is not None, f"Failed to parse: {text!r}"
    assert cmd.intent == expected_intent
    assert cmd.mode == expected_mode
    assert cmd.query == expected_query
    assert cmd.delta == expected_delta


def test_tab_command_parse_latency_under_100ms():
    samples = []
    for _ in range(50):
        t0 = time.perf_counter()
        cmd = CommandParser.parse("close this tab")
        samples.append((time.perf_counter() - t0) * 1000)
        assert cmd is not None and cmd.intent == "close_tab"
    assert max(samples) < 100.0
    assert sorted(samples)[len(samples) // 2] < 5.0


# ------------------------------------------------------------------ 2. Browser title & Chromium suffix cleanup
@pytest.mark.parametrize(
    "title, exp_tab, exp_browser",
    [
        ("LeetCode - Brave", "LeetCode", "brave"),
        ("YouTube - Google Chrome", "YouTube", "chrome"),
        ("GitHub - Microsoft Edge", "GitHub", "edge"),
        ("Docs - Microsoft\u200b Edge", "Docs", "edge"),
        ("MDN — Mozilla Firefox", "MDN", "firefox"),
        ("Visual Studio Code", "", ""),
    ],
)
def test_split_browser_title(title: str, exp_tab: str, exp_browser: str):
    assert tc._split_browser_title(title) == (exp_tab, exp_browser)


@pytest.mark.parametrize(
    "raw, exp",
    [
        ("Believer - YouTube - Audio playing - Memory usage - 443 MB", "Believer - YouTube"),
        ("Lo-Fi Beats - Audio muted", "Lo-Fi Beats"),
        ("LeetCode - Memory usage - 120.5 MB", "LeetCode"),
        ("PR #42 - Part of group Work", "PR #42"),
        ("Simple Tab", "Simple Tab"),
    ],
)
def test_clean_uia_tab_name(raw: str, exp: str):
    assert tc._clean_uia_tab_name(raw) == exp


# ------------------------------------------------------------------ 3. Target-locked close protection
def test_close_captured_tab_refuses_ctrl_w_when_tab_changed():
    tgt = tc.BrowserTarget(
        hwnd=12345,
        window_title="Old Tab - Brave",
        browser="brave",
        tab_title="Old Tab",
        captured_at=time.monotonic(),
    )
    fake_user32 = SimpleNamespace(IsWindow=lambda h: True)
    fake_windll = SimpleNamespace(user32=fake_user32)
    fake_pg = SimpleNamespace(hotkey=MagicMock())

    with (
        patch.dict("sys.modules", {"pyautogui": fake_pg}),
        patch.object(tc.ctypes, "windll", fake_windll),
        patch.object(tc, "_window_title", return_value="New Tab - Brave"),
        patch("comtypes.CoInitialize"),
        patch("comtypes.CoUninitialize"),
        patch("comtypes.client.GetModule", side_effect=RuntimeError("UIA unavailable")),
    ):
        res = tc.close_captured_tab(target=tgt)

    assert res["ok"] is False
    assert "changed before closing" in res["error"].lower()
    fake_pg.hotkey.assert_not_called()


def test_close_captured_tab_uses_verified_ctrl_w_only_when_exact_tab_matches():
    tgt = tc.BrowserTarget(
        hwnd=12345,
        window_title="Target Tab - Brave",
        browser="brave",
        tab_title="Target Tab",
        captured_at=time.monotonic(),
    )
    fake_user32 = SimpleNamespace(IsWindow=lambda h: True)
    fake_windll = SimpleNamespace(user32=fake_user32)
    fake_pg = SimpleNamespace(hotkey=MagicMock())

    with (
        patch.dict("sys.modules", {"pyautogui": fake_pg}),
        patch.object(tc.ctypes, "windll", fake_windll),
        patch.object(tc, "_window_title", return_value="Target Tab - Brave"),
        patch("comtypes.CoInitialize"),
        patch("comtypes.CoUninitialize"),
        patch("comtypes.client.GetModule", side_effect=RuntimeError("UIA unavailable")),
        patch("skydive.tools.gui._force_foreground") as mock_fg,
        patch("time.sleep"),
    ):
        res = tc.close_captured_tab(target=tgt)

    assert res["ok"] is True
    assert res["method"] == "verified_ctrl_w"
    mock_fg.assert_called_once_with(12345)
    fake_pg.hotkey.assert_called_once_with("ctrl", "w")


def test_close_captured_tab_invokes_uia_close_even_if_user_switched_tabs():
    tgt = tc.BrowserTarget(
        hwnd=12345,
        window_title="Original Tab - Brave",
        browser="brave",
        tab_title="Original Tab",
        captured_at=time.monotonic(),
    )
    fake_user32 = SimpleNamespace(IsWindow=lambda h: True)
    fake_windll = SimpleNamespace(user32=fake_user32)
    fake_tab_el = MagicMock()
    fake_pg = SimpleNamespace(hotkey=MagicMock())

    with (
        patch.dict("sys.modules", {"pyautogui": fake_pg}),
        patch.object(tc.ctypes, "windll", fake_windll),
        patch.object(tc, "_window_title", return_value="Different Focused Tab - Brave"),
        patch("comtypes.CoInitialize"),
        patch("comtypes.CoUninitialize"),
        patch("comtypes.client.GetModule", return_value=SimpleNamespace(IUIAutomation=object)),
        patch("comtypes.client.CreateObject", return_value=MagicMock()),
        patch.object(tc, "_match_tab_element", return_value=fake_tab_el),
        patch.object(tc, "_invoke_tab_close_button", return_value=True) as mock_inv,
    ):
        res = tc.close_captured_tab(target=tgt)

    assert res["ok"] is True
    assert res["method"] == "uia_exact"
    mock_inv.assert_called_once()
    fake_pg.hotkey.assert_not_called()


def test_match_tab_element_avoids_short_prefix_false_positive():
    class _FakeTab:
        def __init__(self, name: str):
            self.CurrentName = name

    class _FakeArr:
        def __init__(self, items):
            self._items = items
            self.Length = len(items)

        def GetElement(self, i):
            return self._items[i]

    uia = MagicMock()
    uia.ElementFromHandle.return_value.FindAll.return_value = _FakeArr([
        _FakeTab("YouTube - Music"),
        _FakeTab("GitHub"),
    ])
    # Exact target is "YouTube" (short title) -> must NOT wrongly match "YouTube - Music"
    assert tc._match_tab_element(uia, None, 123, "YouTube") is None
    # Exact match works
    assert tc._match_tab_element(uia, None, 123, "GitHub").CurrentName == "GitHub"


# ------------------------------------------------------------------ 4. TTS Speed Control (live, no restart)
@pytest.mark.parametrize(
    "speed, expected_rate",
    [
        (1.0, "+0%"),
        (1.25, "+25%"),
        (1.5, "+50%"),
        (1.75, "+75%"),
        (2.0, "+100%"),
    ],
)
def test_speed_to_edge_rate(speed: float, expected_rate: str):
    assert speed_to_edge_rate(speed) == expected_rate


def test_controller_set_pref_tts_speed_updates_speaker_live():
    ctrl = AgentController()
    fake_speaker = SimpleNamespace(rate="+100%", voice="en-IN-NeerjaNeural", pitch="+12Hz", interrupt=MagicMock())
    fake_mem = MagicMock()
    fake_settings = SimpleNamespace(tts_rate="+100%")
    ctrl.speaker = fake_speaker
    ctrl.mem = fake_mem
    ctrl.settings = fake_settings

    ctrl.set_pref("tts_speed", 1.5)
    assert ctrl.tts_speed == 1.5
    assert fake_speaker.rate == "+50%"
    assert fake_settings.tts_rate == "+50%"
    fake_mem.set_meta.assert_called_with("tts_speed", "1.5")

    # Switching voice preserves chosen speed
    ctrl.set_pref("tts_voice", "en-US-AnaNeural")
    assert fake_speaker.rate == "+50%"


def test_speaker_rate_to_pyttsx3_scales():
    s = Speaker.__new__(Speaker)
    s.rate = "+0%"
    assert s._rate_to_pyttsx3() == 180
    s.rate = "+50%"
    assert s._rate_to_pyttsx3() == 270
    s.rate = "+100%"
    assert s._rate_to_pyttsx3() == 360


@pytest.mark.parametrize(
    "text, exp_action",
    [
        ("full screen", "fullscreen_auto"),
        ("full screen karo", "fullscreen_auto"),
        ("bada screen", "fullscreen_auto"),
        ("video full screen", "fullscreen_video"),
        ("browser full screen", "fullscreen_browser"),
        ("exit full screen", "exit_fullscreen"),
        ("full screen band karo", "exit_fullscreen"),
        ("pause video", "play_pause_video"),
        ("mute video", "mute_video"),
        ("captions on", "captions_toggle"),
        ("subtitles band karo", "captions_toggle"),
        ("theater mode", "theater_mode"),
        ("mini player", "miniplayer"),
        ("10 second aage", "seek_forward"),
        ("10 second piche", "seek_backward"),
        ("go back", "back"),
        ("peeche jao", "back"),
        ("go forward", "forward"),
        ("zoom in", "zoom_in"),
        ("zoom out", "zoom_out"),
        ("reset zoom", "zoom_reset"),
        ("bookmark this page", "bookmark"),
        ("open history", "history"),
        ("incognito kholo", "incognito"),
        ("scroll bottom", "scroll_bottom"),
        ("upar jao", "scroll_top"),
        ("hard refresh", "hard_refresh"),
        ("devtools", "devtools"),
    ],
)
def test_parse_browser_and_video_shortcuts(text: str, exp_action: str):
    cmd = CommandParser.parse(text)
    assert cmd is not None, f"Failed to parse: {text!r}"
    assert cmd.intent == "tab_shortcut"
    assert cmd.query == exp_action


def test_fullscreen_auto_presses_f_on_youtube_and_f11_on_normal_page():
    fake_pg = SimpleNamespace(press=MagicMock(), hotkey=MagicMock())
    yt = tc.BrowserTarget(hwnd=1, window_title="Believer - YouTube - Brave", browser="brave", tab_title="Believer - YouTube", captured_at=0.0)
    lc = tc.BrowserTarget(hwnd=2, window_title="LeetCode - Brave", browser="brave", tab_title="LeetCode", captured_at=0.0)
    with (
        patch.dict("sys.modules", {"pyautogui": fake_pg}),
        patch("skydive.tools.gui._force_foreground"),
        patch("time.sleep"),
    ):
        r1 = tc.browser_tab_shortcut("fullscreen_auto", target=yt)
        r2 = tc.browser_tab_shortcut("fullscreen_auto", target=lc)
    assert r1["action"] == "fullscreen_video"
    assert r2["action"] == "fullscreen_browser"
    fake_pg.press.assert_any_call("f")
    fake_pg.press.assert_any_call("f11")

