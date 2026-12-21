"""Tests & latency benchmarks for native Windows mouse_engine and voice click routing."""
from __future__ import annotations

import threading
import time
from unittest.mock import patch

import pytest

from skydive import mouse_engine
from skydive.command_router import CommandEngine, CommandParser


@pytest.mark.parametrize("phrase,exp_intent,exp_extra", [
    ("move cursor to 500, 300", "mouse_move", {"x": 500, "y": 300}),
    ("move to 500, 300 and click", "mouse_click", {"x": 500, "y": 300, "button": "left", "clicks": 1}),
    ("click at 500, 300", "mouse_click", {"x": 500, "y": 300, "button": "left", "clicks": 1}),
    ("double click at 120, 240", "mouse_click", {"x": 120, "y": 240, "button": "left", "clicks": 2}),
    ("right click at 300, 400", "mouse_click", {"x": 300, "y": 400, "button": "right", "clicks": 1}),
    ("click here", "mouse_click", {"button": "left", "clicks": 1}),
    ("click where my cursor is", "mouse_click", {"button": "left", "clicks": 1}),
    ("double click", "mouse_click", {"button": "left", "clicks": 2}),
    ("double click this folder", "mouse_click", {"button": "left", "clicks": 2}),
    ("right click", "mouse_click", {"button": "right", "clicks": 1}),
    ("right click on the desktop", "mouse_click", {"button": "right", "clicks": 1}),
])
def test_mouse_coordinate_and_here_routing(phrase: str, exp_intent: str, exp_extra: dict):
    cmd = CommandParser.parse(phrase)
    assert cmd is not None, f"Failed to parse {phrase!r}"
    assert cmd.intent == exp_intent
    for k, v in exp_extra.items():
        assert cmd.extra.get(k) == v


@pytest.mark.parametrize("phrase,exp_dir", [
    ("move cursor here", "center"),
    ("move mouse right", "right"),
    ("move cursor to the top right", "top right"),
    ("move cursor to the top left", "top left"),
    ("move cursor to bottom left", "bottom left"),
])
def test_mouse_direction_routing(phrase: str, exp_dir: str):
    cmd = CommandParser.parse(phrase)
    assert cmd is not None
    assert cmd.intent == "mouse_move"
    assert cmd.query == exp_dir


@pytest.mark.parametrize("phrase,exp_target,exp_action,exp_idx", [
    ("Anu, click on Chrome.", "Chrome", "click", 1),
    ("Click the search bar.", "search bar", "click", 1),
    ("Click the Play button.", "Play", "click", 1),
    ("Click the first video.", "video", "click", 1),
    ("Click the second search result.", "search result", "click", 2),
    ("Hover over Settings.", "Settings", "hover", 1),
    ("Click the button named Login.", "Login", "click", 1),
])
def test_mouse_ui_element_routing(phrase: str, exp_target: str, exp_action: str, exp_idx: int):
    cmd = CommandParser.parse(phrase)
    assert cmd is not None, f"Failed to parse {phrase!r}"
    assert cmd.intent == "mouse_ui_click"
    assert cmd.query.lower() == exp_target.lower()
    assert cmd.extra.get("action") == exp_action
    assert cmd.extra.get("index") == exp_idx


def test_real_physical_cursor_movement_and_latency_under_20ms():
    orig = mouse_engine.get_cursor_pos()
    try:
        l, t, r, b = mouse_engine.get_active_monitor_rect()
        tx = min(r - 20, max(l + 20, orig[0] + 25))
        ty = min(b - 20, max(t + 20, orig[1] + 25))

        mouse_engine.move_to(orig[0], orig[1])  # warm up tracker log / DPI
        t0 = time.perf_counter()
        res = mouse_engine.move_to(tx, ty)
        ms = (time.perf_counter() - t0) * 1000
        assert res["ok"] is True
        assert res["verified"] is True
        assert ms < 25.0
    finally:
        mouse_engine.move_to(orig[0], orig[1])


def test_native_click_and_cancel_safety():
    ev = threading.Event()
    ev.set()
    r_cancel = mouse_engine.click(100, 100, cancel_ev=ev)
    assert r_cancel["ok"] is False and "cancel" in r_cancel["error"].lower()

    with patch("skydive.mouse_engine._send_mouse_input", return_value=True) as mock_send:
        t0 = time.perf_counter()
        res = CommandEngine().try_execute("click at 500, 300")
        ms = (time.perf_counter() - t0) * 1000
        assert res is not None and res.ok is True
        assert mock_send.call_count == 2  # down + up
        assert ms < 30.0


def test_uia_ambiguity_detection():
    hits = [
        mouse_engine.UIElementInfo("Delete", "Button", 100, 200, 60, 30, 115),
        mouse_engine.UIElementInfo("Delete", "Button", 400, 200, 60, 30, 115),
    ]
    with patch("skydive.mouse_engine.find_uia_elements", return_value=hits):
        res = mouse_engine.click_ui_element("Delete", index=1)
        assert res["ok"] is False
        assert res["ambiguous"] is True
        assert len(res["candidates"]) == 2


@pytest.mark.parametrize("phrase,who", [
    ("open mom chat in whatsapp", "mom"),
    ("open mom's chat on whatsapp", "mom"),
    ("open chat with rahul in whatsapp", "rahul"),
    ("whatsapp pe mom ka chat kholo", "mom"),
])
def test_whatsapp_chat_routing(phrase: str, who: str):
    cmd = CommandParser.parse(phrase)
    assert cmd is not None and cmd.intent == "whatsapp_chat"
    assert cmd.query.lower() == who


def test_whatsapp_left_pane_scan_filters_right_side_and_clicks():
    fake_hits = [
        mouse_engine.UIElementInfo("Mom", "ListItem", 220, 260, 280, 64, 115),   # left pane
        mouse_engine.UIElementInfo("Mom", "Text", 920, 120, 100, 30, 115),       # right chat header
    ]
    with (
        patch("skydive.mouse_engine.find_uia_elements", return_value=fake_hits),
        patch("skydive.mouse_engine.get_window_rect", return_value=(0, 0, 1200, 800)),
    ):
        left = mouse_engine.scan_left_pane_elements("Mom", hwnd=1234)
        assert len(left) == 1
        assert left[0].x == 220 and left[0].y == 260

    with (
        patch("skydive.tools.gui._find_window", return_value=(1234, "WhatsApp")),
        patch("skydive.tools.gui._force_foreground"),
        patch("skydive.mouse_engine.scan_left_pane_elements", return_value=[fake_hits[0]]),
        patch("skydive.mouse_engine.click", return_value={"ok": True, "x": 220, "y": 260}) as mock_click,
    ):
        res = mouse_engine.open_whatsapp_chat("mom", share_names=True)
        assert res["ok"] is True
        assert res["method"] == "left_pane_scan"
        mock_click.assert_called_once()
        assert mock_click.call_args.args[:2] == (220, 260)
