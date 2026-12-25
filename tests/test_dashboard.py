"""Tests for the Ctrl+Alt+H Cyber HUD Dashboard and live system telemetry sampler."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from skydive.dashboard import SystemTelemetrySampler


def test_system_telemetry_sampler_metrics():
    sampler = SystemTelemetrySampler(history_depth=6)
    first = sampler.sample()
    second = sampler.sample()

    for st in (first, second):
        assert 0 <= st["cpu_pct"] <= 100
        assert isinstance(st["cores"], list) and len(st["cores"]) >= 1
        assert st["threads"] == len(st["cores"])
        assert 0 <= st["ram_pct"] <= 100
        assert st["ram_total_gb"] > 0
        assert isinstance(st["drives"], list) and len(st["drives"]) >= 1
        d0 = st["drives"][0]
        assert {"name", "total_gb", "free_gb", "used_pct"} <= set(d0.keys())
        assert st["net_down_kbps"] >= 0.0 and st["net_up_kbps"] >= 0.0

    assert len(second["core_history"]) >= 2


def test_dashboard_lazy_import_on_startup(tmp_path: Path):
    script = "\n".join([
        "import sys",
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
        "    assert ui._dashboard is None",
        "    assert 'skydive.dashboard' not in sys.modules",
        "finally:",
        "    ui.close()",
    ])
    res = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=15)
    assert res.returncode == 0, res.stdout + "\n" + res.stderr


def test_ctrl_alt_h_toggles_cyber_hud_and_interactions(tmp_path: Path):
    script = "\n".join([
        "from pathlib import Path",
        "from unittest.mock import patch",
        "from skydive.config import Settings",
        "from skydive.controller import AgentController",
        "from skydive.memory import Memory",
        "from skydive.topbar import AnuFloatingUI",
        f"tmp = Path({str(tmp_path)!r})",
        "s = Settings(gemini_api_key='test-key', data_dir=tmp)",
        "with patch.object(AgentController, 'start'), patch.object(AnuFloatingUI, '_start_win32_hotkey_hook'):",
        "    ui = AnuFloatingUI(settings=s)",
        "try:",
        "    ui.ctrl.mem = Memory(':memory:')",
        "    ui.ctrl.mem.log_activity('Open Drive', actions=['open_site: gdrive'], reply_msg='Opened Google Drive.', status='completed', provider='gemini')",
        "    # Verify Ctrl+Alt+H binding is registered globally in Tk",
        "    assert bool(ui.root.bind_all('<Control-Alt-h>'))",
        "    assert ui._dashboard is None",
        "    # Open Cyber HUD Dashboard",
        "    ui.toggle_dashboard()",
        "    hud = ui._dashboard",
        "    assert hud is not None and hud.is_visible()",
        "    # Verify panels toggle cleanly via dock callbacks",
        "    for key in ('system', 'storage', 'connectors', 'today'):",
        "        before = hud._panel_vis[key]",
        "        hud._toggle_panel(key)",
        "        assert hud._panel_vis[key] is (not before)",
        "        hud._toggle_panel(key)",
        "        assert hud._panel_vis[key] is before",
        "    # Feed live level, state, caption, and integration refresh",
        "    hud.feed_level(0.72)",
        "    hud.update_voice_status('live', 'Gemini Live')",
        "    hud.update_live_caption('Answer', 'Opened Google Drive.', 'Ready')",
        "    hud.refresh_integrations()",
        "    # Test inline Type box submits prompt through controller",
        "    submitted = []",
        "    with patch.object(ui.ctrl, 'submit_prompt', side_effect=lambda txt, **kw: submitted.append(txt)):",
        "        hud._toggle_inline_type()",
        "        hud._type_var.set('check my calendar')",
        "        hud._submit_inline_type()",
        "    assert submitted == ['check my calendar']",
        "    # Opening settings tab from HUD sets active tab cleanly",
        "    ui._open_settings_tab('integrations')",
        "    assert ui._settings_tab == 'integrations'",
        "    assert ui._settings_win is not None and ui._settings_win.winfo_exists()",
        "    ui.toggle_settings()",
        "    # Event queue toggle_dashboard hides HUD",
        "    ui.ctrl.events.put(('toggle_dashboard',))",
        "    ui._drain_events()",
        "    assert not hud.is_visible()",
        "    # Re-open and test _cancel_task hides HUD",
        "    ui.toggle_dashboard()",
        "    assert hud.is_visible()",
        "    ui._cancel_task()",
        "    assert not hud.is_visible()",
        "finally:",
        "    ui.close()",
    ])
    res = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=20)
    assert res.returncode == 0, res.stdout + "\n" + res.stderr


def test_complex_siri_orb_and_smooth_hover_click_transitions(tmp_path: Path):
    script = "\n".join([
        "from pathlib import Path",
        "from unittest.mock import patch",
        "from skydive.config import Settings",
        "from skydive.controller import AgentController",
        "from skydive.topbar import AnuFloatingUI",
        "from skydive.ui_widgets import OrbCanvas, RoundedButton, ease_out_cubic, lerp_hex",
        "assert lerp_hex('#000000', '#ffffff', 0.5) in ('#808080', '#7f7f7f')",
        "assert 0.8 < ease_out_cubic(0.5) < 0.9",
        f"tmp = Path({str(tmp_path)!r})",
        "s = Settings(gemini_api_key='test-key', data_dir=tmp)",
        "with patch.object(AgentController, 'start'), patch.object(AnuFloatingUI, '_bind_hotkeys'):",
        "    ui = AnuFloatingUI(settings=s)",
        "try:",
        "    # Topbar keeps the clean static Anu logo in the left header (no constantly moving idle orb)",
        "    assert not hasattr(ui, 'siri_orb')",
        "    assert bool(ui.logo_cv.find_withtag('anu_logo'))",
        "    # Active Live and Thinking states build complex multi-ribbon Siri orbs",
        "    ui._render_state('live', caption='Live ready')",
        "    assert hasattr(ui, 'live_orb') and isinstance(ui.live_orb, OrbCanvas)",
        "    assert len(ui.live_orb.find_all()) >= 6  # halo + sphere + 4 plasma ribbons + core",
        "    ui.live_orb.trigger_ripple()",
        "    assert ui.live_orb._ripple == 1.0",
        "    ui.live_orb.set_level(0.8)",
        "    ui.live_orb.step()",
        "    ui._render_state('understanding', caption='Thinking...')",
        "    assert isinstance(ui.think_orb, OrbCanvas) and len(ui.think_orb.find_all()) >= 7",
        "    # Pill hover glow transitions smoothly",
        "    ui._on_pill_enter()",
        "    ui._step_pill_hover()",
        "    assert ui._pill_hover_t > 0.0",
        "    # Cubic ease-out morph transition steps cleanly",
        "    ui._morph_pill(492, 68)",
        "    ui._morph_step(492, 68, step=6, total=12)",
        "    assert 460 <= ui.pill_w <= 560",
        "    ui._morph_step(492, 68, step=12, total=12)",
        "    assert (ui.pill_w, ui.pill_h) == (492, 68)",
        "    # RoundedButton hover/click interpolation triggers command smoothly",
        "    clicks = []",
        "    btn = RoundedButton(ui.root, text='Go', command=lambda: clicks.append(1))",
        "    btn._on_enter()",
        "    btn._step_anim()",
        "    assert btn._ht > 0.0",
        "    btn._on_press()",
        "    btn._step_anim()",
        "    assert btn._pt > 0.0",
        "    btn._on_release()",
        "    assert clicks == [1]",
        "    # Cyber HUD renders complex Siri orb centerpiece & dock hover dynamics",
        "    ui.toggle_dashboard()",
        "    hud = ui._dashboard",
        "    hud.feed_level(0.75)",
        "    hud._orb_ripple = 0.8",
        "    hud._anim_tick()",
        "    assert len(hud.cv.find_withtag('hud_eye')) >= 8",
        "    assert len(hud.cv.find_withtag('hud_dock_dyn')) >= 18",
        "    hud.hide()",
        "finally:",
        "    ui.close()",
    ])
    res = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=20)
    assert res.returncode == 0, res.stdout + "\n" + res.stderr

