"""Tests for Gmail duplicate-tab fix, Workspace integrations (Gmail/Calendar/Drive/ToDo), history viewer, and upgraded UI."""
from __future__ import annotations

import json
import subprocess
import sys
import threading
from pathlib import Path
from unittest.mock import MagicMock, patch

from skydive import providers, tools
from skydive.agent import Agent
from skydive.command_router import CommandEngine
from skydive.config import Settings
from skydive.context import Context
from skydive.controller import AgentController
from skydive.integrations import IntegrationsManager
from skydive.memory import Memory
from skydive.permissions import Gate
from skydive.tools import desktop as desktop_tools


def test_open_url_in_browser_prevents_duplicate_gmail_tabs(monkeypatch):
    desktop_tools._RECENT_URL_OPENS.clear()
    monkeypatch.setattr(desktop_tools, "find_browser_exe", lambda b="brave": r"C:\Brave\brave.exe")
    monkeypatch.setattr("skydive.tab_control.focus_existing_url_tab", lambda url: None)
    monkeypatch.setattr(sys, "platform", "win32")

    with patch("subprocess.Popen") as mock_popen:
        r1 = desktop_tools.open_url_in_browser("https://mail.google.com", "brave", cooldown=6.0)
        r2 = desktop_tools.open_url_in_browser("https://mail.google.com/", "brave", cooldown=6.0)
        r3 = desktop_tools.open_url_in_browser("https://mail.google.com", "brave", cooldown=6.0)
        r_cal = desktop_tools.open_url_in_browser("https://calendar.google.com", "brave", cooldown=6.0)

    assert mock_popen.call_count == 2  # Once for Gmail, once for Calendar (zero duplicate Gmail tabs!)
    assert "already opened" in r2 and "already opened" in r3
    assert "brave" in r1 and "brave" in r_cal


def test_open_url_reuses_existing_gmail_tab_on_windows(monkeypatch):
    desktop_tools._RECENT_URL_OPENS.clear()
    monkeypatch.setattr(sys, "platform", "win32")
    with (
        patch("skydive.tab_control.focus_existing_url_tab", return_value={"ok": True, "browser": "brave", "tab_title": "Inbox - Gmail"}),
        patch("subprocess.Popen") as mock_popen,
    ):
        res = desktop_tools.open_url_in_browser("https://mail.google.com", "brave")
    assert "focused existing tab" in res
    mock_popen.assert_not_called()


def test_agent_deduplicates_repeated_open_site_calls_in_turn(tmp_path: Path):
    tools.load_all()
    calls_made = []

    class MultiOpenProv:
        name = "fake"
        def __init__(self): self.n = 0
        def trim(self, n): pass
        def add_user(self, t): pass
        def add_tool_results(self, r): pass
        def complete(self, sys, schemas, on_text):
            self.n += 1
            if self.n == 1:
                return providers.Turn(text="", calls=[
                    providers.ToolCall("1", "open_site", {"name": "gmail"}),
                    providers.ToolCall("2", "open_site", {"name": "gmail"}),
                    providers.ToolCall("3", "open_site", {"name": "gmail"}),
                ])
            return providers.Turn(text="Opened Gmail.", calls=[])

    s = Settings(config_dir=tmp_path, allowed_dirs=[tmp_path])
    ctx = Context(memory=Memory(":memory:"), gate=Gate(auto_approve=True), settings=s)
    ag = Agent(ctx, provider=MultiOpenProv())
    with patch("skydive.tools.run", side_effect=lambda n, c, a: (calls_made.append((n, a)), "Opened gmail")[1]):
        out = ag.chat("open gmail")
    assert out == "Opened Gmail."
    assert len(calls_made) == 1


def test_command_engine_open_gmail_uses_dedup_launcher(monkeypatch):
    desktop_tools._RECENT_URL_OPENS.clear()
    monkeypatch.setattr(desktop_tools, "find_browser_exe", lambda b="brave": r"C:\Brave\brave.exe")
    monkeypatch.setattr("skydive.tab_control.focus_existing_url_tab", lambda url: None)
    monkeypatch.setattr(sys, "platform", "win32")

    eng = CommandEngine(default_browser="brave")
    with patch("subprocess.Popen") as mock_popen:
        res1 = eng.try_execute("open gmail")
        res2 = eng.try_execute("open gmail")
    assert res1 is not None and res1.ok and "Gmail" in res1.message
    assert res2 is not None and res2.ok
    assert mock_popen.call_count == 1


def test_integrations_gmail_calendar_drive_and_microsoft_todo(tmp_path: Path):
    tools.load_all()
    for tname in (
        "integration_status", "integration_open_window",
        "gmail_list_emails", "gmail_read_email",
        "calendar_list_events", "calendar_create_event",
        "drive_search_files", "drive_open_file",
        "todo_list_tasks", "todo_add_task", "todo_complete_task", "todo_open_app",
    ):
        assert tname in tools.REGISTRY

    s = Settings(data_dir=tmp_path, config_dir=tmp_path, allowed_dirs=[tmp_path])
    mem = Memory(":memory:")
    ctx = Context(memory=mem, gate=Gate(auto_approve=True), settings=s)

    # Local Microsoft To Do fallback works immediately before OAuth
    r_add = json.loads(tools.run("todo_add_task", ctx, {"title": "Finish ML lab"}))
    assert r_add["ok"] is True and r_add["local_id"]
    r_list = json.loads(tools.run("todo_list_tasks", ctx, {}))
    assert any(t["title"] == "Finish ML lab" for t in r_list["local_tasks"])
    r_done = json.loads(tools.run("todo_complete_task", ctx, {"title_or_id": "Finish ML"}))
    assert r_done["ok"] is True and r_done["local_done"] is True

    # Connected Google OAuth tokens + mocked Google REST endpoints
    mgr = IntegrationsManager(tmp_path)
    mgr.save_manual_token("gmail", access_token="tok_g", account="sahaj@gmail.com")
    mgr.save_manual_token("gcalendar", access_token="tok_c")
    mgr.save_manual_token("gdrive", access_token="tok_d")
    mgr.save_manual_token("ms_todo", access_token="tok_m")

    st = json.loads(tools.run("integration_status", ctx, {}))
    assert st["gmail"]["connected"] is True
    assert st["gcalendar"]["connected"] is True
    assert st["gdrive"]["connected"] is True
    assert st["ms_todo"]["connected"] is True

    def fake_get(url, headers=None, params=None, timeout=None):
        resp = MagicMock(ok=True, status_code=200)
        if "gmail/v1/users/me/messages/" in url:
            resp.json.return_value = {"id": "m1", "snippet": "Hi Sahaj", "payload": {"headers": [
                {"name": "From", "value": "alice@example.com"},
                {"name": "Subject", "value": "Project Sync"},
                {"name": "Date", "value": "2026-12-25"},
            ]}}
        elif "gmail/v1/users/me/messages" in url:
            resp.json.return_value = {"messages": [{"id": "m1"}]}
        elif "calendar/v3" in url:
            resp.json.return_value = {"items": [{"id": "e1", "summary": "Standup", "start": {"dateTime": "2026-12-26T10:00:00Z"}}]}
        elif "drive/v3/files" in url:
            resp.json.return_value = {"files": [{"id": "f1", "name": "Resume.pdf", "webViewLink": "https://drive.google.com/file/d/f1/view"}]}
        elif "graph.microsoft.com/v1.0/me/todo/lists/l1/tasks" in url:
            resp.json.return_value = {"value": [{"id": "t1", "title": "Buy coffee", "status": "notStarted"}]}
        elif "graph.microsoft.com/v1.0/me/todo/lists" in url:
            resp.json.return_value = {"value": [{"id": "l1", "wellknownListName": "defaultList", "displayName": "Tasks"}]}
        return resp

    with patch("requests.get", side_effect=fake_get):
        gm = json.loads(tools.run("gmail_list_emails", ctx, {"query": "is:unread"}))
        assert gm["ok"] is True and gm["messages"][0]["subject"] == "Project Sync"
        cal = json.loads(tools.run("calendar_list_events", ctx, {"days": 3}))
        assert cal["cloud_connected"] is True and cal["events"][0]["title"] == "Standup"
        drv = json.loads(tools.run("drive_search_files", ctx, {"query": "Resume"}))
        assert drv["ok"] is True and drv["files"][0]["name"] == "Resume.pdf"
        td = json.loads(tools.run("todo_list_tasks", ctx, {}))
        assert td["cloud_connected"] is True and td["cloud_tasks"][0]["title"] == "Buy coffee"


def test_memory_activity_log_and_history_entries_with_legacy_merge():
    m = Memory(":memory:")
    # Legacy user/assistant messages logged earlier
    m.log_message("user", "Add DSA task")
    m.log_message("assistant", "Added DSA task.")
    # Newer structured committed activity with actions and secret redaction
    m.log_activity(
        "Check Gmail using AIzaSyD_FakeSecretKeyValue1234567890123456",
        actions=["Checking Gmail inbox", "Reading Project Sync"],
        reply_msg="You have 1 email from Alice.",
        status="completed",
        provider="gemini-3.5-flash-lite",
    )
    entries = m.history_entries(limit=10)
    assert len(entries) == 2
    assert entries[0]["user_msg"] == "Add DSA task" and entries[0]["reply_msg"] == "Added DSA task."
    assert "[REDACTED]" in entries[1]["user_msg"]
    assert "AIzaSyD" not in entries[1]["user_msg"]
    assert entries[1]["actions"] == ["Checking Gmail inbox", "Reading Project Sync"]


def test_topbar_prominent_settings_history_viewer_and_upgraded_tabs(tmp_path: Path):
    script = "\n".join([
        "from pathlib import Path",
        "from unittest.mock import patch",
        "from skydive.config import Settings",
        "from skydive.controller import AgentController",
        "from skydive.memory import Memory",
        "from skydive.topbar import AnuFloatingUI",
        f"tmp = Path({str(tmp_path)!r})",
        "s = Settings(gemini_api_key='test-key', data_dir=tmp)",
        "with patch.object(AgentController, 'start'), patch.object(AnuFloatingUI, '_bind_hotkeys'):",
        "    ui = AnuFloatingUI(settings=s)",
        "try:",
        "    assert hasattr(ui, 'settings_btn') and hasattr(ui, 'history_btn') and hasattr(ui, 'live_idle_btn')",
        "    ui.ctrl.mem = Memory(':memory:')",
        "    ui.ctrl.mem.log_activity('Open Gmail', actions=['open_app: gmail'], reply_msg='Opened Gmail.', status='completed', provider='router')",
        "    ui.ctrl.mem.log_activity('Check calendar', actions=['Checking Calendar'], reply_msg='No events today.', status='completed', provider='gemini')",
        "    ui.toggle_history()",
        "    assert ui._history_win is not None and ui._history_win.winfo_exists()",
        "    assert 'Message 2 of 2' in ui._hist_pos_lbl.cget('text')",
        "    ui._hist_prev_step()",
        "    assert 'Message 1 of 2' in ui._hist_pos_lbl.cget('text')",
        "    assert 'Open Gmail' in ui._hist_user_lbl.cget('text')",
        "    assert 'open_app: gmail' in ui._hist_actions_lbl.cget('text')",
        "    ui._hist_next_step()",
        "    assert 'Message 2 of 2' in ui._hist_pos_lbl.cget('text')",
        "    ui.toggle_history()",
        "    assert ui._history_win is None",
        "    ui.toggle_settings()",
        "    assert ui._settings_win is not None and ui._settings_win.winfo_exists()",
        "    assert set(ui._nav_btns.keys()) == {'brain', 'live', 'integrations', 'glass', 'shortcuts'}",
        "    assert set(ui._int_status_lbls.keys()) == {'gmail', 'gcalendar', 'gdrive', 'ms_todo'}",
        "    ui._settings_switch_tab('integrations')",
        "    assert ui._settings_tab == 'integrations'",
        "    ui.toggle_settings()",
        "    assert ui._settings_win is None",
        "finally:",
        "    ui.close()",
    ])
    res = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=15)
    assert res.returncode == 0, res.stdout + "\n" + res.stderr


def test_open_amazon_and_search_iphone_17_routes_once_to_amazon(monkeypatch):
    from skydive.command_router import CommandParser
    desktop_tools._RECENT_URL_OPENS.clear()
    monkeypatch.setattr(desktop_tools, "find_browser_exe", lambda b="brave": r"C:\Brave\brave.exe")
    monkeypatch.setattr("skydive.tab_control.focus_existing_url_tab", lambda url: None)
    monkeypatch.setattr(sys, "platform", "win32")

    cmds, followup = CommandParser.parse_multi("Open Amazon and search for iPhone 17.")
    assert followup == ""
    assert len(cmds) == 1
    assert cmds[0].intent == "web_search"
    assert cmds[0].query == "iPhone 17"
    assert cmds[0].extra["site"] == "amazon"

    eng = CommandEngine(default_browser="brave")
    with patch("subprocess.Popen") as mock_popen:
        res1 = eng.try_execute("Open Amazon and search for iPhone 17.")
        res2 = eng.try_execute("Open Amazon and search for iPhone 17.")

    assert res1 is not None and res1.ok and "Amazon" in res1.message and "iPhone 17" in res1.message
    assert res2 is not None and res2.ok
    assert mock_popen.call_count == 1
    assert "amazon.in/s?k=iPhone+17" in mock_popen.call_args[0][0][1]


def test_open_chrome_prevents_15x_launch_loop_across_router_tool_agent_and_live(tmp_path: Path, monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from skydive.gemini_live import GeminiLiveSession

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(desktop_tools, "find_browser_exe", lambda b="chrome": r"C:\Chrome\chrome.exe")

    # 1. CommandEngine 15x rapid loop -> only ONE Chrome Popen
    desktop_tools._RECENT_APP_OPENS.clear()
    eng = CommandEngine(default_browser="brave")
    with (
        patch("skydive.tools.desktop.focus_existing_app_window", return_value=None),
        patch("skydive.command_router.subprocess.Popen") as mock_router_popen,
    ):
        for _ in range(15):
            r = eng.try_execute("open chrome")
            assert r is not None and r.ok
    assert mock_router_popen.call_count == 1

    # 2. Focusing already-open Chrome window launches ZERO extra processes
    desktop_tools._RECENT_APP_OPENS.clear()
    with (
        patch("skydive.tools.desktop.focus_existing_app_window", return_value="New Tab - Google Chrome"),
        patch("skydive.command_router.subprocess.Popen") as mock_focus_popen,
    ):
        r = eng.try_execute("open chrome")
        assert r is not None and r.ok and "Focused" in r.message
    mock_focus_popen.assert_not_called()

    # 3. Desktop open_app tool 15x loop across Chrome aliases -> only ONE Chrome launch
    desktop_tools._RECENT_APP_OPENS.clear()
    s = Settings(config_dir=tmp_path, allowed_dirs=[tmp_path])
    ctx = Context(memory=Memory(":memory:"), gate=Gate(auto_approve=True), settings=s)
    with (
        patch("skydive.tools.desktop.focus_existing_app_window", return_value=None),
        patch("skydive.tools.desktop.subprocess.Popen") as mock_tool_popen,
    ):
        for alias in ("Chrome", "Google Chrome", "chrome.exe", "chrome") * 4:
            desktop_tools.open_app(ctx, alias)
    assert mock_tool_popen.call_count == 1

    # 4. Agent._run_loop with buggy LLM retrying Chrome aliases 12x -> executes ONCE and stops early
    class LoopChromeProv:
        name = "fake"
        def __init__(self): self.calls = 0
        def trim(self, n): pass
        def add_user(self, t): pass
        def add_tool_results(self, r): pass
        def complete(self, sys, schemas, on_text):
            self.calls += 1
            names = ["Chrome", "Google Chrome", "chrome.exe"]
            return providers.Turn(text="", calls=[providers.ToolCall(str(self.calls), "open_app", {"name": names[self.calls % 3]})])

    prov = LoopChromeProv()
    ag = Agent(ctx, provider=prov)
    run_calls = []
    with patch("skydive.tools.run", side_effect=lambda n, c, a: (run_calls.append(a["name"]), "Launched Chrome")[1]):
        out = ag.chat("open chrome")
    assert len(run_calls) == 1
    assert prov.calls == 3  # 1st executes, 2 dup retries break early instead of looping 12x!
    assert "Launched Chrome" in out

    # 5. GeminiLiveSession _run_tool_calls across separate consecutive batches -> only ONE call
    live = GeminiLiveSession(api_key="k", ctx=ctx)
    live_calls = []

    class FakeSess:
        async def send_tool_response(self, **kw): pass

    fake_types = SimpleNamespace(FunctionResponse=lambda **kw: kw)

    async def _run():
        with patch("skydive.tools.run", side_effect=lambda n, c, a: (live_calls.append((n, a)), "Launched Chrome")[1]):
            await live._run_tool_calls(FakeSess(), [SimpleNamespace(id="1", name="open_app", args={"name": "Chrome"})], fake_types, asyncio.get_running_loop())
            await live._run_tool_calls(FakeSess(), [SimpleNamespace(id="2", name="open_app", args={"name": "Google Chrome"})], fake_types, asyncio.get_running_loop())

    asyncio.run(_run())
    assert len(live_calls) == 1



def test_topbar_rounded_borders_all_styles_and_morph(tmp_path: Path):
    script = "\n".join([
        "import ctypes, sys",
        "from pathlib import Path",
        "from unittest.mock import patch",
        "from skydive.config import Settings",
        "from skydive.controller import AgentController",
        "from skydive.topbar import AnuFloatingUI, UI_STYLES",
        "for name, st in UI_STYLES.items():",
        "    assert st.get('rim_outer'), f'{name} missing rim_outer'",
        "    assert st.get('rim_inner'), f'{name} missing rim_inner'",
        f"tmp = Path({str(tmp_path)!r})",
        "s = Settings(gemini_api_key='test-key', data_dir=tmp)",
        "with patch.object(AgentController, 'start'), patch.object(AnuFloatingUI, '_bind_hotkeys'):",
        "    ui = AnuFloatingUI(settings=s)",
        "try:",
        "    for style_key in UI_STYLES:",
        "        ui.ctrl.ui_style = style_key",
        "        ui._apply_appearance()",
        "        bg_ids = ui.pill_canvas.find_withtag('pill_bg')",
        "        assert len(bg_ids) >= 2",
        "        outline_col = ui.pill_canvas.itemcget(bg_ids[0], 'outline')",
        "        outline_w = float(ui.pill_canvas.itemcget(bg_ids[0], 'width'))",
        "        assert outline_col == UI_STYLES[style_key]['rim_outer']",
        "        assert outline_w >= 1.5",
        "        pts = ui.pill_canvas.coords(bg_ids[0])",
        "        assert len(pts) >= 160  # Smooth curved corners (>=20 steps x 4 corners x 2 coords)",
        "    # Morph pill to another size and verify rounded canvas border + Win32 region stay valid",
        "    ui._morph_step(492, 68, step=6, total=6)",
        "    assert (ui.pill_w, ui.pill_h) == (492, 68)",
        "    if sys.platform.startswith('win'):",
        "        hwnd = ctypes.windll.user32.GetParent(ui.root.winfo_id()) or ui.root.winfo_id()",
        "        hrgn = ctypes.windll.gdi32.CreateRectRgn(0, 0, 0, 0)",
        "        rgn_type = ctypes.windll.user32.GetWindowRgn(hwnd, hrgn)",
        "        ctypes.windll.gdi32.DeleteObject(hrgn)",
        "        assert rgn_type > 0  # Non-null rounded Win32 capsule region",
        "finally:",
        "    ui.close()",
    ])
    res = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=15)
    assert res.returncode == 0, res.stdout + "\n" + res.stderr


def test_open_amazon_and_search_iphone_17_routes_once_to_amazon(monkeypatch):
    from skydive.command_router import CommandParser
    desktop_tools._RECENT_URL_OPENS.clear()
    monkeypatch.setattr(desktop_tools, "find_browser_exe", lambda b="brave": r"C:\Brave\brave.exe")
    monkeypatch.setattr("skydive.tab_control.focus_existing_url_tab", lambda url: None)
    monkeypatch.setattr(sys, "platform", "win32")

    cmds, followup = CommandParser.parse_multi("Open Amazon and search for iPhone 17.")
    assert followup == ""
    assert len(cmds) == 1
    assert cmds[0].intent == "web_search"
    assert cmds[0].query == "iPhone 17"
    assert cmds[0].extra["site"] == "amazon"

    eng = CommandEngine(default_browser="brave")
    with patch("subprocess.Popen") as mock_popen:
        res1 = eng.try_execute("Open Amazon and search for iPhone 17.")
        res2 = eng.try_execute("Open Amazon and search for iPhone 17.")

    assert res1 is not None and res1.ok and "Amazon" in res1.message and "iPhone 17" in res1.message
    assert res2 is not None and res2.ok
    assert mock_popen.call_count == 1
    assert "amazon.in/s?k=iPhone+17" in mock_popen.call_args[0][0][1]


def test_open_chrome_prevents_15x_launch_loop_across_router_tool_agent_and_live(tmp_path: Path, monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from skydive.gemini_live import GeminiLiveSession

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(desktop_tools, "find_browser_exe", lambda b="chrome": r"C:\Chrome\chrome.exe")

    # 1. CommandEngine 15x rapid loop -> only ONE Chrome Popen
    desktop_tools._RECENT_APP_OPENS.clear()
    eng = CommandEngine(default_browser="brave")
    with (
        patch("skydive.tools.desktop.focus_existing_app_window", return_value=None),
        patch("skydive.command_router.subprocess.Popen") as mock_router_popen,
    ):
        for _ in range(15):
            r = eng.try_execute("open chrome")
            assert r is not None and r.ok
    assert mock_router_popen.call_count == 1

    # 2. Focusing already-open Chrome window launches ZERO extra processes
    desktop_tools._RECENT_APP_OPENS.clear()
    with (
        patch("skydive.tools.desktop.focus_existing_app_window", return_value="New Tab - Google Chrome"),
        patch("skydive.command_router.subprocess.Popen") as mock_focus_popen,
    ):
        r = eng.try_execute("open chrome")
        assert r is not None and r.ok and "Focused" in r.message
    mock_focus_popen.assert_not_called()

    # 3. Desktop open_app tool 15x loop across Chrome aliases -> only ONE Chrome launch
    desktop_tools._RECENT_APP_OPENS.clear()
    s = Settings(config_dir=tmp_path, allowed_dirs=[tmp_path])
    ctx = Context(memory=Memory(":memory:"), gate=Gate(auto_approve=True), settings=s)
    with (
        patch("skydive.tools.desktop.focus_existing_app_window", return_value=None),
        patch("skydive.tools.desktop.subprocess.Popen") as mock_tool_popen,
    ):
        for alias in ("Chrome", "Google Chrome", "chrome.exe", "chrome") * 4:
            desktop_tools.open_app(ctx, alias)
    assert mock_tool_popen.call_count == 1

    # 4. Agent._run_loop with buggy LLM retrying Chrome aliases 12x -> executes ONCE and stops early
    class LoopChromeProv:
        name = "fake"
        def __init__(self): self.calls = 0
        def trim(self, n): pass
        def add_user(self, t): pass
        def add_tool_results(self, r): pass
        def complete(self, sys, schemas, on_text):
            self.calls += 1
            names = ["Chrome", "Google Chrome", "chrome.exe"]
            return providers.Turn(text="", calls=[providers.ToolCall(str(self.calls), "open_app", {"name": names[self.calls % 3]})])

    prov = LoopChromeProv()
    ag = Agent(ctx, provider=prov)
    run_calls = []
    with patch("skydive.tools.run", side_effect=lambda n, c, a: (run_calls.append(a["name"]), "Launched Chrome")[1]):
        out = ag.chat("open chrome")
    assert len(run_calls) == 1
    assert prov.calls == 3  # 1st executes, 2 dup retries break early instead of looping 12x!
    assert "Launched Chrome" in out

    # 5. GeminiLiveSession _run_tool_calls across separate consecutive batches -> only ONE call
    live = GeminiLiveSession(api_key="k", ctx=ctx)
    live_calls = []

    class FakeSess:
        async def send_tool_response(self, **kw): pass

    fake_types = SimpleNamespace(FunctionResponse=lambda **kw: kw)

    async def _run():
        with patch("skydive.tools.run", side_effect=lambda n, c, a: (live_calls.append((n, a)), "Launched Chrome")[1]):
            await live._run_tool_calls(FakeSess(), [SimpleNamespace(id="1", name="open_app", args={"name": "Chrome"})], fake_types, asyncio.get_running_loop())
            await live._run_tool_calls(FakeSess(), [SimpleNamespace(id="2", name="open_app", args={"name": "Google Chrome"})], fake_types, asyncio.get_running_loop())

    asyncio.run(_run())
    assert len(live_calls) == 1


