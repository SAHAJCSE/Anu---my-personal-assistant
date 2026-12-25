"""Tests for visual screen-clicking routing, [0..1000] DPI-aware mapping, and bounded provider fallback."""
from __future__ import annotations

import threading
from pathlib import Path
from unittest.mock import patch

from skydive import mouse_engine, tools
from skydive.command_router import CommandParser
from skydive.config import Settings
from skydive.controller import AgentController
from skydive.providers import GeminiProvider
from skydive.tools import gui


def test_visual_screen_click_phrases_route_holistically_to_ai_vision():
    # Must NOT split into incomplete deterministic UIA click + naked "see the screen"
    for phrase in (
        "see the screen and click on second video from my feed",
        "look at the screen and click the god mode video",
        "click on second video from my feed",
        "click the thumbnail on the right side",
    ):
        cmds, followup = CommandParser.parse_multi(phrase)
        assert cmds == [] and followup == "", f"Should go to full vision agent: {phrase!r}"

    # Pure non-visual UI click still works via CommandParser.parse (backwards compatibility)
    cmd = CommandParser.parse("Click the first video.")
    assert cmd is not None and cmd.intent == "mouse_ui_click" and cmd.extra["index"] == 1


def test_uia_ordinal_miss_flags_needs_vision():
    only_one = [mouse_engine.UIElementInfo("Video", "Link", 100, 200, 80, 40, 115)]
    with patch("skydive.mouse_engine.find_uia_elements", return_value=only_one):
        res = mouse_engine.click_ui_element("video", index=2)
    assert res["ok"] is False
    assert res.get("needs_vision") is True


def test_normalized_1000_map_coords_with_150_percent_dpi_and_multi_monitor():
    # 1920x1080 primary monitor using [0..1000] normalized space
    gui._LAST_SCREEN = (0, 0, 1920, 1080, 1000, 1000)
    assert gui._map_coords(500, 500) == (960, 540)
    assert gui._map_coords(510, 390) == (979, 421)

    # Secondary monitor offset (-1920, 0)
    gui._LAST_SCREEN = (-1920, 0, 1920, 1080, 1000, 1000)
    assert gui._map_coords(500, 500) == (-960, 540)

    # Explicit >1000 raw pixel fallback still maps cleanly
    gui._LAST_SCREEN = (0, 0, 1920, 1080, 1000, 1000)
    assert gui._map_coords(1500, 400) == (1500, 400)


def test_capture_screen_sets_last_screen_and_click_at_maps_normalized_coords(tmp_path: Path):
    tools.load_all()
    gui._LAST_SCREEN = None

    s = Settings(gemini_api_key="AIza-test", data_dir=tmp_path)
    ctrl = AgentController(settings=s)
    ctrl.agent = type("FakeAgent", (), {"provider": type("P", (), {"name": "gemini", "model": "gemini-3.5-flash-lite"})()})()
    ctrl.see_screen_enabled = True

    atts = ctrl._capture_screen_for_brain()
    assert len(atts) == 1
    assert gui._LAST_SCREEN is not None
    assert gui._LAST_SCREEN[-2:] == (1000, 1000)

    # Simulated click_at with normalized center (500, 400) maps to 50% width, 40% height of real screen
    sw, sh = gui._LAST_SCREEN[2], gui._LAST_SCREEN[3]
    vx, vy = gui._LAST_SCREEN[0], gui._LAST_SCREEN[1]
    ctx = type("C", (), {"gate": type("G", (), {"confirm": lambda *a: True})(), "attachments": []})()
    with (
        patch("skydive.mouse_engine.click", side_effect=lambda x=None, y=None, **kw: {"ok": True, "x": x, "y": y}) as mock_click,
        patch("skydive.tools.gui._active_window_title", return_value="YouTube - Brave"),
    ):
        out = tools.run("click_at", ctx, {"x": 500, "y": 400})
    assert "Clicked left x1" in out
    exp_x = vx + int(round(500 * sw / 1000.0))
    exp_y = vy + int(round(400 * sh / 1000.0))
    assert mock_click.call_args.args[:2] == (exp_x, exp_y)


def test_auto_fallback_never_loops_infinitely_when_all_providers_fail(tmp_path: Path):
    s = Settings(gemini_api_key="AIza-test", groq_api_key="gsk-test", data_dir=tmp_path)
    ctrl = AgentController(settings=s)
    ctrl.active_provider = "gemini"
    ctrl.auto_fallback = True
    ctrl.see_screen_enabled = False

    class Err429(Exception):
        code = 429

    calls = []

    class FailAgent:
        provider = type("P", (), {"name": "gemini", "model": "gemini-3.5-flash-lite"})()
        def chat(self, text, on_text=None, on_tool=None, attachments=None, cancel_ev=None):
            calls.append(ctrl.active_provider)
            raise Err429("rate limited")

    ctrl.agent = FailAgent()

    def fake_switch(p, model=None):
        ctrl.active_provider = p
        ctrl.agent.provider.name = p
        return True, p

    done = threading.Event()
    with patch.object(ctrl, "switch_provider", side_effect=fake_switch):
        ctrl._run_agent(ctrl._turn_seq, "hello", done)

    assert done.is_set()
    # Tried gemini once, then groq once, then stopped cleanly with error (never ping-ponged!)
    assert calls == ["gemini", "groq"]
    evs = []
    while not ctrl.events.empty():
        evs.append(ctrl.events.get_nowait())
    assert any(e[0] == "error" for e in evs)


def test_gemini_rest_preserves_thought_signature_on_function_call_turns():
    import json
    from unittest.mock import MagicMock

    t1_events = [
        {
            "candidates": [{
                "content": {
                    "parts": [{
                        "functionCall": {"id": "c1", "name": "click_at", "args": {"x": 510, "y": 390}},
                        "thoughtSignature": "sig_abc123",
                    }]
                }
            }]
        }
    ]
    t2_events = [
        {"candidates": [{"content": {"parts": [{"text": "Done!"}]}}]}
    ]
    seen_payloads = []

    class FakeResp:
        ok = True
        status_code = 200
        def __init__(self, evs): self._evs = evs
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def iter_lines(self, decode_unicode=True):
            for ev in self._evs:
                yield "data: " + json.dumps(ev)

    def fake_post(url, headers=None, json=None, stream=None, timeout=None):
        seen_payloads.append(json)
        return FakeResp(t1_events if len(seen_payloads) == 1 else t2_events)

    p = GeminiProvider("k", "gemini-3.5-flash-lite")
    p.add_user("click second video")
    with patch("requests.post", side_effect=fake_post):
        t1 = p.complete("sys", [], None)
        assert len(t1.calls) == 1 and t1.calls[0].name == "click_at"
        p.add_tool_results([(t1.calls[0], "Clicked", False)])
        t2 = p.complete("sys", [], None)

    assert t2.text == "Done!"
    # Model turn echoed back in Turn 2 payload MUST contain thoughtSignature on functionCall part
    model_parts = seen_payloads[1]["contents"][1]["parts"]
    assert model_parts[0]["thoughtSignature"] == "sig_abc123"

    # Thought-only truncated turn must NOT leave empty reply in history
    thought_only = [{"candidates": [{"content": {"parts": [{"text": "thinking...", "thought": True}]}}]}]
    p2 = GeminiProvider("k", "gemini-3.5-flash-lite", max_tokens=2048)
    p2.add_user("hi")
    with patch("requests.post", return_value=FakeResp(thought_only)):
        res = p2.complete("sys", [], None)
    assert "empty response" in res.text
    assert p2.history == []


def test_controller_emits_screen_scan_and_target_lock_events(tmp_path: Path):
    gui._LAST_SCREEN = (0, 0, 1920, 1080, 1000, 1000)
    s = Settings(gemini_api_key="AIza-test", data_dir=tmp_path)
    ctrl = AgentController(settings=s)
    ctrl.see_screen_enabled = True

    class ClickAgent:
        provider = type("P", (), {"name": "gemini", "model": "gemini-3.5-flash-lite"})()
        def chat(self, text, on_text=None, on_tool=None, attachments=None, cancel_ev=None):
            if on_tool:
                on_tool("see_screen", {})
                on_tool("click_at", {"x": 500, "y": 400})
            return "Clicked second video."

    ctrl.agent = ClickAgent()
    done = threading.Event()
    with patch.object(ctrl, "_capture_screen_for_brain", return_value=[(b"jpg", "image/jpeg")]):
        ctrl._run_agent(ctrl._turn_seq, "see the screen and click on second video from my feed", done)

    assert done.is_set()
    evs = []
    while not ctrl.events.empty():
        evs.append(ctrl.events.get_nowait())
    assert any(e[0] == "scan_screen" and e[1] == "start" for e in evs)
    assert any(e[0] == "scan_target" and e[1] == 960 and e[2] == 432 for e in evs)

    ctrl.cancel()
    after_cancel = []
    while not ctrl.events.empty():
        after_cancel.append(ctrl.events.get_nowait())
    assert any(e[0] == "scan_screen" and e[1] == "stop" for e in after_cancel)


def test_topbar_screen_scanner_overlay_lifecycle(tmp_path: Path):
    import subprocess
    import sys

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
        "    assert ui._scan_overlay is None",
        "    ui.ctrl.events.put(('scan_screen', 'start', 'ANU VISION · SCANNING'))",
        "    ui._drain_events()",
        "    assert ui._scan_overlay is not None and ui._scan_overlay._active is True",
        "    assert bool(ui._scan_overlay.win.winfo_viewable()) is True",
        "    ui.ctrl.events.put(('scan_target', 960, 432, 'TARGET LOCKED'))",
        "    ui._drain_events()",
        "    assert ui._scan_overlay._active is False and ui._scan_overlay._target_pos is not None",
        "    ui.ctrl.events.put(('completed', 'Clicked second video.'))",
        "    ui._drain_events()",
        "    # Target reticle stays briefly on completed; idle/cancel clears immediately",
        "    assert ui._scan_overlay._target_pos is not None",
        "    ui.ctrl.events.put(('scan_screen', 'stop', ''))",
        "    ui._drain_events()",
        "    assert bool(ui._scan_overlay.win.winfo_viewable()) is False",
        "finally:",
        "    ui.close()",
    ])
    res = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=15)
    assert res.returncode == 0, res.stdout + "\n" + res.stderr



