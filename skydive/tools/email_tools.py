"""LLM tools for Anu Email Intelligence (Gmail & Outlook)."""
from __future__ import annotations

import json

from ..email_agent import EmailAgent
from . import tool

_EMAIL_AGENTS: dict[str, EmailAgent] = {}


def _get_email_agent(ctx) -> EmailAgent:
    key = str(ctx.settings.data_dir)
    if key not in _EMAIL_AGENTS:
        _EMAIL_AGENTS[key] = EmailAgent(ctx.settings.data_dir, ctx.settings.allowed_dirs)
    return _EMAIL_AGENTS[key]


@tool(
    "email_draft",
    "Draft a professional email (or reply) and save it in Gmail or Outlook without sending.",
    {
        "instruction": {"type": "string", "description": "What the email should say."},
        "to": {"type": "string", "description": "Recipient email address (leave empty if unknown)."},
        "cc": {"type": "string", "description": "Optional CC recipients."},
        "bcc": {"type": "string", "description": "Optional BCC recipients."},
        "provider": {"type": "string", "description": "'gmail' or 'outlook'."},
        "save_now": {"type": "boolean", "description": "True to save draft immediately in provider."},
    },
    ["instruction"],
)
def email_draft(ctx, instruction: str, to: str = "", cc: str = "", bcc: str = "",
                provider: str = "gmail", save_now: bool = False) -> str:
    ag = _get_email_agent(ctx)
    draft, err = ag.draft_from_prompt(instruction, to=to, cc=cc, bcc=bcc, provider=provider)
    if err or draft is None:
        return f"ERROR: {err}"
    res: dict = {"ok": True, "preview": draft.preview_text(), "to": draft.to, "subject": draft.subject}
    if save_now:
        res["save_result"] = ag.save_draft(draft)
    return json.dumps(res)


@tool(
    "email_send",
    "Send the drafted email via Gmail or Outlook ONLY after explicit user confirmation.",
    {
        "to": {"type": "string", "description": "Recipient email address."},
        "subject": {"type": "string", "description": "Email subject."},
        "body": {"type": "string", "description": "Email body text."},
        "provider": {"type": "string", "description": "'gmail' or 'outlook'."},
    },
    ["to", "subject", "body"],
)
def email_send(ctx, to: str, subject: str, body: str, provider: str = "gmail") -> str:
    ag = _get_email_agent(ctx)
    draft, err = ag.draft_from_prompt(body, to=to, provider=provider)
    if err or draft is None:
        return f"ERROR: {err}"
    draft.subject = subject
    draft.body = body
    if not ctx.gate.confirm(f"Send {provider.title()} email to {to} (Subject: {subject})?"):
        return "DENIED: User cancelled email send."
    return json.dumps(ag.send_draft(draft, approved=True))
