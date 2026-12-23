"""Automated tests for ANU 2.0 Real-Time Computer-Use Engine, WhatsApp Skill, and Email Intelligence."""
from __future__ import annotations

import threading
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from skydive import tools
from skydive.command_router import CommandEngine, CommandParser
from skydive.computer_use import (
    ActionExecutor,
    ApprovalManager,
    ComputerUseEngine,
    TaskStateManager,
    WindowManager,
)
from skydive.config import Settings
from skydive.email_agent import (
    EmailAgent,
    EmailDraft,
    GmailProvider,
    OutlookProvider,
    TokenStore,
    validate_attachments,
    validate_email_address,
)
from skydive.whatsapp_skill import WhatsAppSkill


def test_computer_use_batch_and_cancel():
    eng = ComputerUseEngine()
    ev = threading.Event()
    ev.set()
    r = eng.run_actions("Click test", [{"kind": "click", "x": 10, "y": 10}], cancel_ev=ev)
    assert r["ok"] is False
    assert r["results"][0]["error"] == "Cancelled."


def test_computer_use_manual_takeover_stops_batch():
    wm = WindowManager()
    tm = TaskStateManager()
    ex = ActionExecutor(wm, tm)
    ex._last_programmatic_pos = (100, 100)
    tm.start("t1", "Batch test")
    with patch("skydive.computer_use._IS_WIN", True), patch("skydive.mouse_engine.get_cursor_pos", return_value=(400, 400)):
        res = ex.execute_action({"kind": "click", "x": 120, "y": 120}, task_id="t1")
    assert res["ok"] is False
    assert res.get("manual_takeover") is True
    assert tm.active().status == "cancelled"


def test_computer_use_window_switching():
    wm = WindowManager()
    with patch("skydive.computer_use._IS_WIN", True), \
         patch("skydive.tools.gui._find_window", return_value=(1234, "WhatsApp")), \
         patch("skydive.tools.gui._force_foreground") as fg:
        ok, msg = wm.focus_window("whatsapp")
    assert ok is True
    assert "WhatsApp" in msg
    fg.assert_called_once_with(1234)


def test_approval_manager_blocks_without_approval():
    am = ApprovalManager(gate=None)
    ok, msg = am.authorize("Send message", explicit_approved=False)
    assert ok is False
    assert "Authorization required" in msg
    ok2, _ = am.authorize("Send message", explicit_approved=True)
    assert ok2 is True


def test_whatsapp_disambiguation_and_gates():
    wa = WhatsAppSkill()
    # Unapproved send & call MUST be blocked
    r_send = wa.send_message("Mom", "I'll call later", approved=False)
    assert r_send["ok"] is False and r_send["needs_approval"] is True

    r_call = wa.start_call("Dad", video=True, approved=False)
    assert r_call["ok"] is False and r_call["needs_approval"] is True

    # Disambiguation when two contacts match closely
    class Hit:
        def __init__(self, name, score):
            self.name, self.score, self.x, self.y = name, score, 10, 10

    with patch("skydive.whatsapp_skill._IS_WIN", True), \
         patch.object(wa, "ensure_ready", return_value=(999, "")), \
         patch("skydive.mouse_engine.scan_left_pane_elements", return_value=[Hit("Mom Home", 80), Hit("Mom Work", 75)]):
        r_dis = wa.open_chat("Mom", share_names=True, disambiguate=True)
    assert r_dis["ok"] is False
    assert r_dis.get("needs_disambiguation") is True
    assert r_dis["candidates"] == ["Mom Home", "Mom Work"]


def test_whatsapp_and_email_command_routing():
    assert CommandParser.parse("search my chats for the PDF in whatsapp").intent == "whatsapp_search"
    c_send = CommandParser.parse("send Mom a message saying I'll call later")
    assert c_send.intent == "whatsapp_send" and c_send.query == "Mom" and "call later" in c_send.extra["message"]

    c_call = CommandParser.parse("video call Dad")
    assert c_call.intent == "whatsapp_call" and c_call.query == "Dad" and c_call.extra["video"] is True

    c_em = CommandParser.parse("write an email to professor@uni.edu asking for an assignment extension")
    assert c_em.intent == "email_compose" and c_em.extra["to"] == "professor@uni.edu"

    assert CommandParser.parse("make this email shorter").intent == "email_refine"
    assert CommandParser.parse("read the email aloud").intent == "email_read"
    assert CommandParser.parse("just draft it").intent == "email_save_draft"

    # Send & call NEVER auto-execute without confirmation
    r = CommandEngine().try_execute("send Mom a message saying hi")
    assert r.kind == "whatsapp_confirm"


def test_email_composition_refinement_and_attachment_security(tmp_path: Path):
    allowed = tmp_path / "docs"
    allowed.mkdir()
    good_file = allowed / "resume.pdf"
    good_file.write_bytes(b"%PDF-1.4")
    secret_file = allowed / ".env"
    secret_file.write_text("SECRET=123", encoding="utf-8")

    assert validate_email_address("prof@example.edu") is True
    assert validate_email_address("not-an-email") is False

    ok_paths, err = validate_attachments([good_file], [allowed])
    assert err == "" and ok_paths == [good_file.resolve()]

    bad_paths, bad_err = validate_attachments([secret_file], [allowed])
    assert bad_paths == [] and "blocked" in bad_err.lower()

    ag = EmailAgent(tmp_path, [allowed])
    draft, d_err = ag.draft_from_prompt("asking for an assignment extension", to="prof@example.edu", attachments=[good_file])
    assert d_err == "" and draft is not None
    assert "Extension" in draft.subject

    ag.refine_draft(draft, "add subject Sick Leave Extension")
    assert draft.subject == "Sick Leave Extension"
    ag.refine_draft(draft, "change the recipient to dean@example.edu")
    assert draft.to == "dean@example.edu"
    ag.refine_draft(draft, "make it shorter")
    assert len(draft.body.splitlines()) <= 5


def test_gmail_and_outlook_draft_send_and_token_security(tmp_path: Path):
    ts = TokenStore(tmp_path)
    ts.save("gmail", {"access_token": "tok_gmail_secret"})
    ts.save("outlook", {"access_token": "tok_outlook_secret"})
    assert ts.load("gmail")["access_token"] == "tok_gmail_secret"

    ag = EmailAgent(tmp_path, [tmp_path])
    draft = EmailDraft(to="user@example.com", subject="Hello", body="Test body", provider="gmail")

    # Never send without approved=True
    unapproved = ag.send_draft(draft, approved=False)
    assert unapproved["ok"] is False and unapproved["needs_approval"] is True
    assert "tok_gmail_secret" not in draft.preview_text()

    fake_resp = MagicMock(ok=True)
    fake_resp.json.return_value = {"id": "msg_123"}
    with patch("skydive.email_agent.requests.post", return_value=fake_resp) as post:
        r_g_draft = ag.save_draft(draft)
        assert r_g_draft["ok"] is True and r_g_draft["draft_id"] == "msg_123"
        r_g_send = ag.send_draft(draft, approved=True)
        assert r_g_send["ok"] is True and draft.status == "sent"

        draft.provider = "outlook"
        r_o_draft = ag.save_draft(draft)
        assert r_o_draft["ok"] is True and r_o_draft["provider"] == "outlook"
        r_o_send = ag.send_draft(draft, approved=True)
        assert r_o_send["ok"] is True and draft.status == "sent"
        assert post.call_count == 4

    ts.clear("gmail")
    assert ts.load("gmail") == {}


def test_tools_registry_includes_whatsapp_and_email():
    tools.load_all()
    for name in ("whatsapp_search", "whatsapp_open_chat", "whatsapp_send_message", "whatsapp_call", "email_draft", "email_send"):
        assert name in tools.REGISTRY
